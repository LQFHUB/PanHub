# SPDX-License-Identifier: GPL-3.0-or-later
"""115 驱动离线测试：限流客户端、扫码状态机、签到与目录/元数据/直链。"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from panhub.core import (
    AssetStore,
    AuthCredential,
    AuthSession,
    CheckinResult,
    CloudFile,
    ProviderError,
    ProviderRiskControlError,
)
from panhub.providers.p115 import (
    P115CheckinService,
    P115ClientManager,
    P115Provider,
    P115QRLoginManager,
    build_cookie,
    format_checkin_message,
    mask_cookie,
    normalize_cookie_fields,
    parse_cookie_fields,
    validate_cookie,
    validate_cookie_credential,
)
from panhub.providers.p115 import client as client_module
from panhub.providers.p115.client import (
    MockTransport,
    P115RateLimitedClient,
    TransportResponse,
    get_sdk_status,
    is_risk_control_response,
)


def _fake_cookie(uid: str = "100000001", cid: str = "cid-offline-0001", seid: str = "seid-offline-0002") -> str:
    return build_cookie(uid, cid, seid)


def _session(account_id: str = "acc1", cookie: str | None = None) -> AuthSession:
    credential = AuthCredential(provider="p115", account_id=account_id, cookie=cookie or _fake_cookie())
    return AuthSession(
        provider="p115",
        account_id=account_id,
        authenticated=True,
        user_id="100000001",
        credential=credential,
    )


# ---------------------------------------------------------------------------
# SDK 降级与限流客户端
# ---------------------------------------------------------------------------
def test_sdk_status_graceful_degradation(monkeypatch):
    monkeypatch.setattr(client_module, "P115_SDK_AVAILABLE", False)
    monkeypatch.setattr(client_module, "SDK_IMPORT_ERROR", "ModuleNotFoundError: offline")
    no_transport = get_sdk_status(transport_available=False)
    assert no_transport["sdk_available"] is False
    assert no_transport["available"] is False
    assert no_transport["degraded"] is True
    assert no_transport["mode"] == "unavailable"

    fallback = get_sdk_status(transport_available=True)
    assert fallback["mode"] == "http_fallback"
    assert fallback["available"] is True
    assert fallback["degraded"] is True

    monkeypatch.setattr(client_module, "P115_SDK_AVAILABLE", True)
    sdk = get_sdk_status(transport_available=False)
    assert sdk["mode"] == "sdk"
    assert sdk["degraded"] is False


def test_client_without_transport_degrades_gracefully(monkeypatch):
    monkeypatch.setattr(client_module, "HTTPX_AVAILABLE", False)
    client = P115RateLimitedClient("acc1", cookie="x=1", min_interval=0, max_retries=0)
    assert client.degraded is True
    assert client.transport_available is False
    status = client.status()
    assert status["mode"] == "unavailable"
    assert status["transport"] is None
    with pytest.raises(ProviderError, match="115 客户端不可用"):
        client.call("files")
    client.close()


def test_rate_limited_client_min_interval_and_bucket():
    sleeps: list[float] = []
    transport = MockTransport(default={"state": True, "data": {"ok": 1}})
    client = P115RateLimitedClient(
        "acc1",
        transport=transport,
        min_interval=0.5,
        bucket_capacity=1,
        refill_rate=1.0,
        max_retries=0,
        sleep=sleeps.append,
        rng=__import__("random").Random(1),
    )
    assert client.call("files").get("state") is True
    assert client.call("files").get("state") is True
    # 第一次消耗令牌；第二次需等待最小间隔/令牌补充
    assert sleeps and all(delay > 0 for delay in sleeps)
    assert client.stats["requests"] == 2
    assert len(transport.calls) == 2
    # Cookie 头在设置后透传
    client.set_cookie("UID=a; CID=b; SEID=c")
    client.call("files")
    assert transport.calls[-1]["headers"]["Cookie"] == "UID=a; CID=b; SEID=c"
    assert "User-Agent" in transport.calls[-1]["headers"]
    client.close()


def test_rate_limited_client_risk_control_and_429_retry():
    sleeps: list[float] = []
    state = {"calls": 0}

    def handler(method, url, **kwargs):
        state["calls"] += 1
        if state["calls"] <= 2:
            return {"state": False, "errno": 990001, "message": "风控频繁，请稍后再试"}
        return {"state": True, "data": {"file_id": "f1"}}

    client = P115RateLimitedClient(
        "acc1",
        transport=MockTransport(handler),
        min_interval=0,
        bucket_capacity=10,
        max_retries=2,
        backoff_base=0.1,
        backoff_max=1.0,
        jitter=0.0,
        sleep=sleeps.append,
    )
    result = client.call("files")
    assert result["state"] is True
    assert client.stats["requests"] == 3
    assert client.stats["risk_controls"] == 2
    assert client.stats["retries"] == 2
    assert sleeps == [0.1, 0.2]  # 指数退避

    # 持续风控 -> 最终抛出 ProviderRiskControlError
    always_risk = P115RateLimitedClient(
        "acc2",
        transport=MockTransport(default={"state": False, "errno": 990001, "message": "风控"}),
        min_interval=0,
        max_retries=1,
        jitter=0.0,
        sleep=lambda _d: None,
    )
    with pytest.raises(ProviderRiskControlError) as excinfo:
        always_risk.call("files")
    assert excinfo.value.code == 990001

    # HTTP 429 与 Retry-After 支持
    attempts = {"n": 0}

    def handler_429(method, url, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return TransportResponse(status_code=429, data={}, headers={"retry-after": "0.5"})
        return TransportResponse(status_code=200, data={"state": True, "data": {}})

    retry_sleeps: list[float] = []
    limited = P115RateLimitedClient(
        "acc3",
        transport=MockTransport(handler_429),
        min_interval=0,
        max_retries=1,
        jitter=0.0,
        sleep=retry_sleeps.append,
    )
    assert limited.call("files")["state"] is True
    assert retry_sleeps == [0.5]
    assert limited.stats["risk_controls"] == 1

    assert is_risk_control_response({"state": False, "message": "rate limit exceeded"}) is True
    assert is_risk_control_response({"state": True, "data": {}}) is False
    assert is_risk_control_response("not-a-dict") is False


def test_rate_limited_client_network_error_retries_then_raises():
    sleeps: list[float] = []
    attempts = {"n": 0}

    def flaky(method, url, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise ConnectionError("offline")
        return {"state": True, "data": {"ok": True}}

    client = P115RateLimitedClient(
        "acc1",
        transport=MockTransport(flaky),
        min_interval=0,
        max_retries=1,
        backoff_base=0.05,
        jitter=0.0,
        sleep=sleeps.append,
    )
    assert client.call("files")["state"] is True
    assert client.stats["retries"] == 1
    assert sleeps == [0.05]

    failing = P115RateLimitedClient(
        "acc2",
        transport=MockTransport(lambda *a, **k: (_ for _ in ()).throw(TimeoutError("timeout"))),
        min_interval=0,
        max_retries=0,
        sleep=lambda _d: None,
    )
    with pytest.raises(ProviderError, match="网络请求失败"):
        failing.call("files")

    server_err = P115RateLimitedClient(
        "acc3",
        transport=MockTransport(default=TransportResponse(status_code=503, data={})),
        min_interval=0,
        max_retries=0,
        sleep=lambda _d: None,
    )
    with pytest.raises(ProviderError, match="服务端异常"):
        server_err.call("files")


def test_client_with_injected_callable_transport():
    seen = []

    def transport(method, url, *, params=None, data=None, headers=None, timeout=None):
        seen.append((method, url, params))
        return {"state": True, "data": {"ok": True}}

    client = P115RateLimitedClient("acc1", transport=transport, min_interval=0, max_retries=0)
    assert client.post("users/checkin", data={"aid": 1})["state"] is True
    assert seen[0][0] == "POST"
    assert seen[0][1].endswith("/users/checkin")
    assert client.transport_available is True


# ---------------------------------------------------------------------------
# 每账号单例管理器
# ---------------------------------------------------------------------------
def test_client_manager_singleton_thread_safe_and_close():
    manager = P115ClientManager(default_kwargs={"min_interval": 0, "max_retries": 0})
    transport = MockTransport(default={"state": True})
    c1 = manager.get_client("acc1", "UID=a", transport=transport)
    c1_again = manager.get_client("acc1", "UID=a")
    assert c1 is c1_again
    assert c1.cookie == "UID=a"
    assert manager.get_client("acc2", "UID=b") is not c1
    assert manager.list_accounts() == ["acc1", "acc2"]
    assert len(manager) == 2

    # Cookie 更新复用同一实例
    c1_updated = manager.get_client("acc1", "UID=updated")
    assert c1_updated is c1
    assert c1.cookie == "UID=updated"

    # 并发获取同一账号仍返回同一实例
    manager2 = P115ClientManager(default_kwargs={"min_interval": 0, "max_retries": 0, "transport": transport})
    results: list[Any] = []

    def worker():
        results.append(manager2.get_client("same"))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({id(x) for x in results}) == 1
    assert manager2.remove_client("same") is True
    assert manager2.remove_client("same") is False
    assert manager2.close_client("missing") is False
    manager2.get_client("a")
    manager2.close_all()
    assert len(manager2) == 0

    assert manager.remove_client("acc1") is True
    assert manager.remove_client("acc2") is True
    assert len(manager) == 0


# ---------------------------------------------------------------------------
# Cookie 导入 / 校验 / 脱敏
# ---------------------------------------------------------------------------
def test_cookie_parse_validate_mask_and_credential():
    cookie = "UID=123456789; CID=cid-value-123; SEID=seid-value-456; KID=kid1"
    fields = parse_cookie_fields(cookie)
    assert fields["UID"] == "123456789"
    normalized = normalize_cookie_fields("uid=123456789;cid=cid-value-123;seid=seid-value-456;uuid=u1")
    assert normalized["UID"] == "123456789"
    assert normalized["UUID"] == "u1"

    ok, parsed, error = validate_cookie(cookie)
    assert ok is True and error == ""
    assert parsed["CID"] == "cid-value-123"

    for bad, keyword in ((None, "为空"), ("", "为空"), ("UID=only", "CID"), ("UID=1; CID=2", "SEID")):
        ok, _fields, error = validate_cookie(bad)
        assert ok is False
        assert keyword in error

    masked = mask_cookie(cookie)
    assert "123456789" not in masked
    assert "cid-value-123" not in masked
    assert "seid-value-456" not in masked
    assert masked.startswith("UID=")
    assert "***" in masked
    assert mask_cookie("") == ""
    assert mask_cookie("short") == "***"

    credential = AuthCredential(provider="p115", account_id="acc1", cookie=cookie)
    session = validate_cookie_credential(credential)
    assert session.authenticated is True
    assert session.user_id == "123456789"
    assert session.credential is credential

    invalid_session = validate_cookie_credential(AuthCredential(provider="p115", account_id="acc1", cookie="bad"))
    assert invalid_session.authenticated is False
    assert invalid_session.credential is None


# ---------------------------------------------------------------------------
# 扫码登录状态机
# ---------------------------------------------------------------------------
def test_qr_login_local_state_machine_and_terminal_states():
    now = [1000.0]
    manager = P115QRLoginManager(offline=True, clock=lambda: now[0], ttl_seconds=30)
    session = manager.generate_qr(account_id="acc1")
    assert session.status == "pending"
    assert session.qr_content
    assert session.expires_at == 1030
    assert manager.active_count() == 1

    scanned = manager.mark_scanned(session.session_id)
    assert scanned.status == "scanned"
    confirmed = manager.confirm(session.session_id, _fake_cookie())
    assert confirmed.status == "confirmed"
    assert confirmed.credential is not None
    assert confirmed.credential.account_id == "acc1"
    assert confirmed.credential.cookie == _fake_cookie()
    with pytest.raises(ValueError):
        manager.mark_scanned(session.session_id)  # 终态不可回退
    assert manager.poll_local_refresh(session.session_id).status == "confirmed"

    # 取消 / 过期 / 失败
    s2 = manager.generate_qr()
    assert manager.cancel(s2.session_id).status == "canceled"
    s3 = manager.generate_qr()
    assert manager.fail(s3.session_id, "boom").status == "failed"
    s4 = manager.generate_qr()
    assert manager.expire(s4.session_id).status == "expired"
    assert manager.active_count() == 0

    # TTL 过期在 poll 时自动转换
    s5 = manager.generate_qr(ttl_seconds=5)
    now[0] += 10
    expired = manager.poll_qr(s5.session_id)
    assert expired.status == "expired"
    # 清理宽限期后移除
    assert manager.cleanup_expired() == 0
    now[0] += manager.cleanup_grace_seconds + 10
    assert manager.cleanup_expired() >= 1
    assert manager.get_session(s5.session_id) is None

    # 不存在会话
    missing = manager.poll_qr("nope")
    assert missing.status == "failed"
    assert manager.get_session("nope") is None
    # 无效 Cookie 确认 -> failed
    s6 = manager.generate_qr()
    manager.mark_scanned(s6.session_id)
    failed = manager.confirm(s6.session_id, "UID=only")
    assert failed.status == "failed"
    manager.clear()
    assert manager.active_count() == 0


def test_qr_login_upstream_poll_transitions():
    calls: list[tuple[str, dict[str, Any]]] = []
    statuses = [
        {"state": True, "data": {"status": 1, "message": "已扫码"}},
        {"state": True, "data": {"status": 2, "uid": "100000001", "cid": "cid-x", "seid": "seid-y"}},
    ]

    class FakeClient:
        def call(self, endpoint, **kwargs):
            calls.append((endpoint, kwargs))
            if "qrcode/token" in endpoint:
                return {"state": True, "data": {"uid": "qr-uid-1", "qrcode": "https://115.invalid/qr/1", "time": 60}}
            return statuses.pop(0)

    manager = P115QRLoginManager(client=FakeClient())
    session = manager.generate_qr(account_id="acc1")
    assert session.qr_content == "https://115.invalid/qr/1"
    assert any("qrcode/token" in ep for ep, _ in calls)

    first = manager.poll_qr(session.session_id, account_id="acc1")
    assert first.status == "scanned"
    second = manager.poll_qr(session.session_id, account_id="acc1")
    assert second.status == "confirmed"
    assert second.credential is not None
    assert "CID=cid-x" in second.credential.cookie
    # 已终态时不再调用上游
    before = len(calls)
    assert manager.poll_qr(session.session_id).status == "confirmed"
    assert len(calls) == before

    # 上游返回 -1 过期 / -2 取消 / 未知失败
    for code, expected in ((-1, "expired"), (-2, "canceled"), (99, "failed")):
        client = type("C", (), {"call": lambda self, ep, code=code, **kw: (
            {"state": True, "data": {"uid": "u"}} if "token" in ep else {"state": True, "data": {"status": code}}
        )})()
        mgr = P115QRLoginManager(client=client)
        s = mgr.generate_qr()
        assert mgr.poll_qr(s.session_id).status == expected


def test_qr_login_poll_exception_marks_failed():
    class BrokenClient:
        def call(self, endpoint, **kwargs):
            if "token" in endpoint:
                return {"state": True, "data": {"uid": "u", "qrcode": "qr"}}
            raise ConnectionError("network down")

    manager = P115QRLoginManager(client=BrokenClient())
    session = manager.generate_qr()
    result = manager.poll_qr(session.session_id)
    assert result.status == "failed"
    assert "轮询扫码状态失败" in (result.message or "")


# ---------------------------------------------------------------------------
# 签到与通知
# ---------------------------------------------------------------------------
def test_checkin_daily_dedup_persistence_and_message(tmp_path: Path):
    store = AssetStore(tmp_path / "checkin.db")
    store.initialize()
    clock = [1700000000.0]  # 本地日期固定
    notifications: list[str] = []
    calls = []

    def checkin_fn(account_id, client=None, session=None, cookie=None):
        calls.append(account_id)
        return {"state": True, "data": {"reward_name": "100MB 空间", "points": 15, "message": "签到成功"}}

    service = P115CheckinService(
        store=store,
        clock=lambda: clock[0],
        notify=notifications.append,
        checkin_fn=checkin_fn,
    )
    first = service.perform_checkin("acc1", account_name="主账号", today="2025-01-01")
    assert first.success is True
    assert first.reward == "100MB 空间"
    assert first.points_delta == 15
    assert len(calls) == 1
    assert len(notifications) == 1
    message = notifications[0]
    assert "PanHub 115 签到" in message
    assert "主账号" in message
    assert "成功" in message
    assert "100MB 空间" in message
    assert "+15" in message
    assert service.already_checked("acc1", today="2025-01-01") is True

    # 同一自然日第二次跳过，不重复调用上游
    second = service.perform_checkin("acc1", today="2025-01-01")
    assert second.success is True
    assert "跳过" in second.message
    assert len(calls) == 1
    assert len(notifications) == 1

    # 持久化到 SQLite
    stored = store.get_checkin_state("acc1", "2025-01-01")
    assert stored is not None and stored["success"] is True
    assert stored["result"]["reward"] == "100MB 空间"

    # 新服务实例也能识别已签到
    service2 = P115CheckinService(store=store, clock=lambda: clock[0], checkin_fn=checkin_fn)
    third = service2.perform_checkin("acc1", today="2025-01-01")
    assert "跳过" in third.message
    assert len(calls) == 1

    # 次日可再次签到
    clock[0] += 86400
    next_day = service.perform_checkin("acc1", today="2025-01-02", notify=False)
    assert next_day.success is True
    assert len(calls) == 2

    # 消息格式化失败分支
    failed = CheckinResult(account_id="acc1", success=False, message="风控", checked_at=1700000000)
    text = format_checkin_message(failed, "主账号")
    assert "失败" in text and "风控" in text
    assert "PanHub 115 签到" in text
    store.close()


def test_checkin_failure_paths_and_auth_guard():
    notifications: list[str] = []

    def checkin_fn(**kwargs):
        return {"state": False, "message": "服务器开小差了"}

    service = P115CheckinService(notify=notifications.append, checkin_fn=checkin_fn)
    result = service.perform_checkin("acc1", today="2025-02-01")
    assert result.success is False
    assert "服务器开小差了" in result.message
    assert notifications and "失败" in notifications[0]
    # 失败不记为已签到，可重试
    assert service.already_checked("acc1", today="2025-02-01") is False

    # 上游明确提示今日已签到 -> 幂等成功
    already_service = P115CheckinService(checkin_fn=lambda **k: {"state": False, "message": "今日已签到"})
    already = already_service.perform_checkin("acc1", today="2025-02-01", notify=False)
    assert already.success is True
    assert "今日已签到" in already.message

    # 未认证会话无 client
    unauth = AuthSession(provider="p115", account_id="acc2", authenticated=False)
    service2 = P115CheckinService(notify=lambda _m: (_ for _ in ()).throw(RuntimeError("notify down")))
    res = service2.perform_checkin("acc2", session=unauth, today="2025-02-01")
    assert res.success is False
    assert "未认证" in res.message

    # 无客户端无回调
    res2 = P115CheckinService().perform_checkin("acc3", today="2025-02-01")
    assert res2.success is False
    assert "未执行" in res2.message

    # 注入 client.call 正常与异常
    class GoodClient:
        def __init__(self):
            self.calls = 0

        def call(self, endpoint, **kwargs):
            assert "points_sign" in endpoint
            self.calls += 1
            if str(kwargs.get("method", "GET")).upper() == "GET":
                return {"state": True, "data": {"is_sign_today": 0}}
            return {"state": True, "data": {"reward": "1天会员", "points": 5}}

    res3 = P115CheckinService().perform_checkin(
        "acc4", client=GoodClient(), cookie=_fake_cookie("100000009"), today="2025-02-02"
    )
    assert res3.success is True
    assert res3.reward == "1天会员"
    assert res3.points_delta == 5

    class ErrorClient:
        def call(self, endpoint, **kwargs):
            raise ProviderError("boom")

    res4 = P115CheckinService().perform_checkin("acc5", client=ErrorClient(), today="2025-02-02")
    assert res4.success is False
    assert "ProviderError" in res4.message

    # 非自然日（同账号不同日期）不冲突
    svc = P115CheckinService(checkin_fn=lambda **k: {"state": True, "data": {}})
    assert svc.perform_checkin("acc6", today="2025-03-01").success is True
    assert svc.already_checked("acc6", today="2025-03-01") is True
    assert svc.already_checked("acc6", today="2025-03-02") is False
    svc.reset_memory()
    assert svc.already_checked("acc6", today="2025-03-01") is False


# ---------------------------------------------------------------------------
# P115Provider
# ---------------------------------------------------------------------------
class FakeProviderClient:
    """按 endpoint 返回静态离线响应的可注入客户端。"""

    def __init__(self, responses: dict[str, Any]):
        self.responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.cookie = None

    def set_cookie(self, cookie):
        self.cookie = cookie

    def call(self, endpoint, **kwargs):
        self.calls.append((endpoint, kwargs))
        value = self.responses.get(endpoint, {"state": True, "data": {}})
        if callable(value):
            return value(kwargs)
        return value

    def status(self):
        return get_sdk_status(True)

    def close(self):
        pass


def _make_provider(responses: dict[str, Any] | None = None, **kwargs) -> tuple[P115Provider, FakeProviderClient]:
    client = FakeProviderClient(responses or {})
    provider = P115Provider(account_id="acc1", client=client, **kwargs)
    return provider, client


def test_p115_provider_capabilities_and_auth():
    provider, client = _make_provider()
    caps = provider.capabilities()
    assert caps.qr_login and caps.cookie_auth and caps.checkin and caps.direct_link
    assert caps.incremental_changes is True
    assert caps.transfer is True and caps.delete_to_recycle is True
    assert caps.link_ua_required is True

    session = provider.validate_auth(AuthCredential(provider="p115", account_id="acc1", cookie=_fake_cookie()))
    assert session.authenticated is True
    assert provider.cookie == _fake_cookie()
    assert client.cookie == _fake_cookie()

    with pytest.raises(ProviderError):
        provider.transfer(session, {})
    dry = provider.delete_to_recycle(session, ["f1"], dry_run=True)
    assert dry.success is True and dry.deleted_ids == ["f1"] and dry.failed == {}
    assert provider.sdk_status()["mode"] in ("sdk", "http_fallback", "unavailable")
    provider.close()
    assert client.cookie is not None


def test_p115_provider_account_info_and_directory():
    responses = {
        "?ct=ajax&ac=nav": {
            "state": True,
            "data": {
                "user_id": "10001", "user_name": "离线用户", "vip": 1,
            },
        },
        "files/index_info": {
            "state": True,
            "data": {
                "space_info": {"all_total": {"size": 2048}, "all_use": {"size": 512}},
            },
        },
        "files": lambda kwargs: {
            "state": True,
            "count": 3 if kwargs["params"]["offset"] == 0 else 3,
            "data": [
                {"fid": "f1", "fn": "movie.mkv", "s": 100, "pc": "pc1", "sha": "sha1"},
                {"cid": "d1", "fn": "tv", "is_dir": True},
            ] if kwargs["params"]["offset"] == 0 else [
                {"fid": "f2", "fn": "ep01.mp4", "s": 50},
            ],
        },
        "files/get_info": lambda kwargs: (
            {"state": True, "data": {"fid": "f9", "fn": "info.mkv", "s": 9, "pc": "pc9"}}
            if str(kwargs.get("params", {}).get("file_id")) == "f9"
            else {"state": True, "data": {"cid": "dir-1", "fn": "电影", "is_dir": True}}
        ),
        "files/getid": {"state": True, "id": "dir-1"},
    }
    provider, client = _make_provider(responses)
    session = _session()
    info = provider.get_account_info(session)
    assert info.account_id == "acc1"
    assert info.nickname == "离线用户"
    assert info.vip is True
    assert info.space_used == 512
    assert info.space_total == 2048
    assert info.uid == "10001"

    page1 = provider.list_dir(session, "0", limit=2)
    assert len(page1.items) == 2
    assert page1.items[0].file_id == "f1"
    assert page1.items[0].name == "movie.mkv"
    assert page1.items[0].size == 100
    assert page1.items[0].sha1 == "sha1"
    assert page1.items[0].pickcode == "pc1"
    assert page1.items[1].is_dir is True
    assert page1.next_cursor == "2"
    page2 = provider.list_dir(session, "0", cursor="2", limit=2)
    assert page2.items[0].file_id == "f2"
    assert page2.next_cursor is None

    stat = provider.stat(session, "f9")
    assert stat is not None and stat.file_id == "f9" and stat.name == "info.mkv"

    found = provider.find_by_path(session, "影视/电影")
    assert found is not None and found.file_id == "dir-1" and found.is_dir is True
    assert found.path == "/影视/电影"
    assert any(call[0] == "files/getid" for call in client.calls)
    assert not any(call[0] == "files/find_by_path" for call in client.calls)
    # 失败响应返回 None
    provider2, _ = _make_provider({"files/get_info": {"state": False, "message": "not found"}})
    assert provider2.stat(session, "missing") is None
    with pytest.raises(ProviderError):
        provider._call("users/info", session=AuthSession(provider="p115", account_id="acc1", authenticated=False))


def test_p115_provider_direct_link_and_list_changes():
    responses = {
        "android/2.0/ufile/download": {
            "state": True,
            "data": {"url": "https://offline.invalid/d/1", "expires_at": 1999999999},
        },
        "behavior/detail": {
            "state": True,
            "data": {
                "count": 2,
                "next_page": False,
                "list": [
                    {"id": "e1", "type": 14, "file_id": "f1", "file_name": "new.mkv",
                     "file_size": 123, "update_time": 2000},
                    {"id": "e2", "type": 22, "file_id": "f2", "file_name": "old.mkv",
                     "create_time": 1500},
                ],
            },
        },
    }
    provider, client = _make_provider(responses)
    session = _session()
    cloud_file = CloudFile(provider="p115", file_id="f1", parent_id=None, name="movie.mkv",
                           is_dir=False, pickcode="pc1")
    link = provider.get_direct_link(session, cloud_file, user_agent="CustomUA")
    assert link.url == "https://offline.invalid/d/1"
    assert link.expires_at == 1999999999
    assert link.user_agent == "CustomUA"
    assert link.headers["User-Agent"] == "CustomUA"
    assert "Cookie" not in link.headers
    assert link.requires_proxy is False
    assert link.cookies == {}
    assert client.calls[-1][0] == "android/2.0/ufile/download"
    assert client.calls[-1][1]["base_url"] == "https://proapi.115.com"
    assert client.calls[-1][1]["method"] == "POST"
    assert client.calls[-1][1]["headers"]["User-Agent"] == "CustomUA"

    # 未返回 URL 抛 ProviderError
    bad_provider, _ = _make_provider({"android/2.0/ufile/download": {"state": True, "data": {}}})
    with pytest.raises(ProviderError, match="未返回下载地址"):
        bad_provider.get_direct_link(session, cloud_file)

    changes = provider.list_changes(session, since=1000, cursor=None)
    assert len(changes.items) == 2
    assert changes.items[0].event_type == "create"
    assert changes.items[0].file_id == "f1"
    assert changes.items[0].name == "new.mkv"
    assert changes.items[0].occurred_at == 2000
    assert changes.items[0].event_id == "e1"
    assert changes.items[1].event_type == "delete"
    assert changes.items[1].file_id == "f2"
    assert changes.next_cursor == "2000"
    assert changes.has_more is False
    assert changes.latest_time == 2000

    # 未认证会话必须拒绝
    with pytest.raises(Exception):
        provider.list_changes(AuthSession(provider="p115", account_id="acc1", authenticated=False))


def test_p115_provider_qr_and_checkin_integration():
    qr_calls = {"n": 0}

    class QRClient:
        def call(self, endpoint, **kwargs):
            if "token" in endpoint:
                return {"state": True, "data": {"uid": "u1", "qrcode": "qr://1"}}
            qr_calls["n"] += 1
            if qr_calls["n"] == 1:
                return {"state": True, "data": {"status": 1}}
            return {"state": True, "data": {"status": 2, "uid": "1", "cid": "c", "seid": "s"}}

    provider = P115Provider(account_id="acc1", client=QRClient())
    session = provider.generate_qr()
    assert session.status == "pending"
    assert provider.poll_qr(session.session_id).status == "scanned"
    confirmed = provider.poll_qr(session.session_id)
    assert confirmed.status == "confirmed"
    assert provider.cookie

    # checkin 走注入客户端（GET 查询状态 -> POST 携带签名签到）
    def _checkin_response(kwargs):
        if str(kwargs.get("method", "GET")).upper() == "GET":
            return {"state": True, "data": {"is_sign_today": 0, "continuous_day": 2}}
        return {"state": True, "data": {"reward": "r", "points": 1}}

    client = FakeProviderClient({"android/2.0/user/points_sign": _checkin_response})
    checkin_provider = P115Provider(account_id="acc2", client=client)
    result = checkin_provider.checkin(_session("acc2"))
    assert result.success is True
    assert result.reward == "r"
    unauth = checkin_provider.checkin(AuthSession(provider="p115", account_id="acc2", authenticated=False))
    assert unauth.success is False
