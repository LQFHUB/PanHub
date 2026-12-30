# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub v0.4.0：115 签到新协议、账号信息、目录浏览与 TMDB 宿主复用离线测试。"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import panhub as panhub_module
import panhub.search.discover as discover_module
from panhub import PanHub, LOCAL_DIR_QUICK_ROOT_CANDIDATES
from panhub.core import AuthCredential, AuthSession, PanHubConfig
from panhub.core.models import ChartsConfig
from panhub.providers.p115 import P115CheckinService, P115Provider
from panhub.providers.p115.client import MockTransport, P115RateLimitedClient
from panhub.search.charts import ChartError, TmdbChartClient
from panhub.search.discover import (
    DiscoverService,
    SETUP_HINT_TMDB,
    get_discover_meta,
    resolve_tmdb_settings,
)


OFFLINE_COOKIE = "UID=100000001; CID=cid-offline-v04; SEID=seid-offline-v04"


def _session(account_id: str = "acc1", cookie: str = OFFLINE_COOKIE) -> AuthSession:
    return AuthSession(
        provider="p115",
        account_id=account_id,
        authenticated=True,
        user_id="100000001",
        credential=AuthCredential(provider="p115", account_id=account_id, cookie=cookie),
    )


def _base_config(accounts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "enabled": True,
        "accounts": accounts if accounts is not None else [{
            "id": "acc1",
            "provider": "p115",
            "name": "离线账号",
            "enabled": True,
            "auth": {"type": "cookie", "cookie": OFFLINE_COOKIE, "user_agent": ""},
            "checkin": {"enabled": False, "cron": "10 8 * * *"},
        }],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "gateway": {"enabled": False},
        "mediawarp": {"enabled": False},
        "media_refresh": {"enabled": False},
        "search": {"pansou_enabled": False, "tg_enabled": False},
        "transfer": {"enabled": False},
        "subscriptions": {"enabled": False},
        "charts": {"enabled": False},
        "notify": {"enabled": False},
    }


def _make_plugin(monkeypatch, tmp_path: Path, cfg: dict[str, Any] | None = None) -> PanHub:
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    instance = PanHub()
    instance.init_plugin(cfg if cfg is not None else _base_config())
    return instance


# ---------------------------------------------------------------------------
# 1. 115 签到新协议
# ---------------------------------------------------------------------------
def test_v04_checkin_first_sign_success_token_signature_and_headers():
    calls: list[dict[str, Any]] = []

    def handler(method, url, **kwargs):
        calls.append({"method": method, "url": url, **kwargs})
        assert url == "https://proapi.115.com/android/2.0/user/points_sign"
        assert kwargs["headers"]["Referer"] == "https://115.com/"
        assert kwargs["headers"]["User-Agent"]
        if method == "GET":
            return {"state": True, "data": {
                "is_sign_today": 0, "continuous_day": 3, "total_points": 100,
            }}
        token_time = int(kwargs["data"]["token_time"])
        expected = hashlib.sha1(
            f"100000001-Points_Sign@#115-{token_time}".encode("utf-8")
        ).hexdigest()
        assert kwargs["data"]["token"] == expected
        return {"state": True, "data": {
            "points_num": 5, "continuous_day": 4, "total_points": 105,
        }}

    client = P115RateLimitedClient(
        "acc1", cookie=OFFLINE_COOKIE, transport=MockTransport(handler),
        min_interval=0, max_retries=0,
    )
    service = P115CheckinService(clock=lambda: 1700000000.0)
    result = service.perform_checkin(
        "acc1", client=client, session=_session(), cookie=OFFLINE_COOKIE,
        today="2025-04-01", notify=False,
    )
    assert result.success is True
    assert result.reward == "5 枫叶"
    assert result.points_delta == 5
    assert "签到成功" in result.message
    assert "连续签到 4 天" in result.message
    assert [c["method"] for c in calls] == ["GET", "POST"]
    assert client.stats["requests"] == 2

    # 同一自然日重复调用命中本地幂等缓存，不再请求上游
    again = service.perform_checkin(
        "acc1", client=client, session=_session(), cookie=OFFLINE_COOKIE,
        today="2025-04-01", notify=False,
    )
    assert again.success is True
    assert "今日已签到" in again.message
    assert len(calls) == 2


def test_v04_checkin_already_checked_is_idempotent_success():
    calls: list[str] = []

    def handler(method, url, **kwargs):
        calls.append(method)
        return {"state": True, "data": {
            "is_sign_today": 1, "continuous_day": 7, "total_points": 200,
        }}

    client = P115RateLimitedClient(
        "acc1", cookie=OFFLINE_COOKIE, transport=MockTransport(handler),
        min_interval=0, max_retries=0,
    )
    service = P115CheckinService(clock=lambda: 1700000000.0)
    result = service.perform_checkin(
        "acc1", client=client, session=_session(), cookie=OFFLINE_COOKIE,
        today="2025-04-02", notify=False,
    )
    assert result.success is True
    assert result.points_delta == 0
    assert "今日已签到" in result.message
    assert "连续签到 7 天" in result.message
    assert "签到失败" not in result.message
    assert calls == ["GET"]


def test_v04_checkin_cookie_expired_failure_has_clear_reason():
    for payload in (
        {"state": False, "errno": 99, "error": "请重新登录"},
        {"state": False, "errNo": 990001, "error": "登录超时，请重新登录。"},
    ):
        client = P115RateLimitedClient(
            "acc1", cookie=OFFLINE_COOKIE,
            transport=MockTransport(default=payload),
            min_interval=0, max_retries=0,
        )
        result = P115CheckinService(clock=lambda: 1700000000.0).perform_checkin(
            "acc1", client=client, session=_session(), cookie=OFFLINE_COOKIE,
            today="2025-04-03", notify=False,
        )
        assert result.success is False
        assert "Cookie 已失效" in result.message
        assert "签到失败:" in result.message
        assert "重新登录" in result.message
        # 认证失效不应被误判为风控重试
        assert client.stats["risk_controls"] == 0


def test_v04_checkin_post_auth_failure_and_timeout_network_errors():
    def post_auth_fail(method, url, **kwargs):
        if method == "GET":
            return {"state": True, "data": {"is_sign_today": 0}}
        return {"state": False, "errno": 99, "error": "请重新登录"}

    client = P115RateLimitedClient(
        "acc1", cookie=OFFLINE_COOKIE, transport=MockTransport(post_auth_fail),
        min_interval=0, max_retries=0,
    )
    result = P115CheckinService(clock=lambda: 1700000000.0).perform_checkin(
        "acc1", client=client, session=_session(), cookie=OFFLINE_COOKIE,
        today="2025-04-04", notify=False,
    )
    assert result.success is False
    assert "Cookie 已失效" in result.message

    def raise_timeout(*args, **kwargs):
        raise TimeoutError("read timed out")

    timeout_client = P115RateLimitedClient(
        "acc1", cookie=OFFLINE_COOKIE, transport=MockTransport(raise_timeout),
        min_interval=0, max_retries=0,
    )
    timeout_result = P115CheckinService(clock=lambda: 1700000000.0).perform_checkin(
        "acc1", client=timeout_client, session=_session(), cookie=OFFLINE_COOKIE,
        today="2025-04-05", notify=False,
    )
    assert timeout_result.success is False
    assert "超时" in timeout_result.message

    def raise_conn(*args, **kwargs):
        raise ConnectionError("connection refused")

    net_client = P115RateLimitedClient(
        "acc1", cookie=OFFLINE_COOKIE, transport=MockTransport(raise_conn),
        min_interval=0, max_retries=0,
    )
    net_result = P115CheckinService(clock=lambda: 1700000000.0).perform_checkin(
        "acc1", client=net_client, session=_session(), cookie=OFFLINE_COOKIE,
        today="2025-04-06", notify=False,
    )
    assert net_result.success is False
    assert "网络请求失败" in net_result.message


def test_v04_checkin_limits_request_timeout_and_retries():
    seen_timeouts: list[Any] = []

    def handler(method, url, **kwargs):
        seen_timeouts.append(kwargs.get("timeout"))
        raise TimeoutError("read timed out")

    # 客户端默认 max_retries=5，但签到调用必须降为 1 次重试、单次 15s 超时
    client = P115RateLimitedClient(
        "acc1", cookie=OFFLINE_COOKIE, transport=MockTransport(handler),
        min_interval=0, max_retries=5, timeout=20.0, sleep=lambda _d: None,
    )
    result = P115CheckinService(clock=lambda: 1700000000.0).perform_checkin(
        "acc1", client=client, session=_session(), cookie=OFFLINE_COOKIE,
        today="2025-04-07", notify=False,
    )
    assert result.success is False
    assert "超时" in result.message
    assert client.stats["requests"] == 2
    assert seen_timeouts and all(t == 15.0 for t in seen_timeouts)


# ---------------------------------------------------------------------------
# 2. 115 账号信息与空间配额
# ---------------------------------------------------------------------------
class _InfoFakeClient:
    def __init__(self, responses: dict[str, Any]):
        self.responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.cookie = None

    def set_cookie(self, cookie):
        self.cookie = cookie

    def call(self, endpoint, **kwargs):
        self.calls.append((endpoint, kwargs))
        value = self.responses.get(endpoint, {"state": True, "data": {}})
        return value(kwargs) if callable(value) else value

    def status(self):
        return {"mode": "http_fallback"}

    def close(self):
        pass


def test_v04_account_info_nickname_vip_and_space_quota():
    fake = _InfoFakeClient({
        "user/info": {"state": True, "data": {
            "user_id": "10001", "uname": "真实昵称",
            "vip": {"is_vip": 1, "is_forever": 0},
        }},
        "files/index_info": {"state": True, "data": {"space_info": {
            "all_total": {"size": 4096},
            "all_use": {"size": 1024},
        }}},
    })
    provider = P115Provider(account_id="acc1", client=fake)
    info = provider.get_account_info(_session())
    assert info.nickname == "真实昵称"
    assert info.vip is True
    assert info.space_used == 1024
    assert info.space_total == 4096
    assert info.uid == "10001"
    endpoints = [call[0] for call in fake.calls]
    assert "user/info" in endpoints
    assert "files/index_info" in endpoints
    space_call = [call for call in fake.calls if call[0] == "files/index_info"][0]
    assert space_call[1]["params"] == {"count_space_nums": 0}


def test_v04_account_info_auth_error_detected_by_errno_via_map_p115_error():
    fake = _InfoFakeClient({
        "user/info": {"state": False, "errno": 99, "error": "session expired"},
    })
    provider = P115Provider(account_id="acc1", client=fake)
    with pytest.raises(panhub_module.ProviderAuthError) as exc_info:
        provider.get_account_info(_session())
    assert "Cookie 已失效" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 3. 扫码/导入 Cookie 后 LifeEventWatcher 自动同步
# ---------------------------------------------------------------------------
def test_v04_life_event_watcher_syncs_after_import_and_qr_bind(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path, _base_config(accounts=[]))
    try:
        assert instance.api_overview()["data"]["life_events"]["account_count"] == 0
        imported = instance.api_import_cookie("imp1", {"cookie": OFFLINE_COOKIE})
        assert imported["code"] == 0
        overview = instance.api_overview()["data"]
        assert overview["accounts_valid"] == 1
        assert overview["life_events"]["account_count"] == 1
        source_ids = [s["account_id"] for s in overview["life_events"]["sources"]]
        assert "imp1" in source_ids

        instance._bind_qr_credential("qr1", "扫码账号", OFFLINE_COOKIE)
        overview2 = instance.api_overview()["data"]
        assert overview2["life_events"]["account_count"] == 2
        source_ids2 = [s["account_id"] for s in overview2["life_events"]["sources"]]
        assert {"imp1", "qr1"}.issubset(set(source_ids2))
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 4. /browse/cloud 与 /browse/local
# ---------------------------------------------------------------------------
def _cloud_transport(calls: list[dict[str, Any]], *, fallback: bool = False):
    def handler(method, url, **kwargs):
        calls.append({"method": method, "url": url, **kwargs})
        if url.startswith("https://webapi.115.com/files"):
            if fallback:
                return {"state": False, "errNo": 20130827, "error": "排序不兼容"}
            offset = int((kwargs.get("params") or {}).get("offset", 0))
            if offset == 0:
                return {"state": True, "count": 4, "data": [
                    {"cid": "d1", "fn": "电影", "is_dir": 1},
                    {"fid": "f1", "fn": "说明.txt", "s": 12, "is_dir": 0},
                ]}
            return {"state": True, "count": 4, "data": [
                {"cid": "d2", "fn": "剧集", "is_dir": 1},
                {"cid": "d3", "fn": "动漫", "is_dir": 1},
            ]}
        if url == "https://aps.115.com/natsort/files.php":
            return {"state": True, "count": 1, "data": [
                {"cid": "aps-dir", "fn": "回退目录", "is_dir": 1},
                {"fid": "aps-file", "fn": "忽略.mp4", "s": 9},
            ]}
        raise AssertionError(f"unexpected url: {url}")
    return MockTransport(handler)


def test_v04_browse_cloud_pagination_filter_breadcrumbs_and_rate_limit(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        calls: list[dict[str, Any]] = []
        sleeps: list[float] = []
        client = P115RateLimitedClient(
            "acc1", cookie=OFFLINE_COOKIE, transport=_cloud_transport(calls),
            min_interval=0.05, max_retries=0, sleep=sleeps.append,
        )
        provider = P115Provider(account_id="acc1", client=client)
        session = _session()
        monkeypatch.setattr(instance, "_get_provider_status", lambda account: (provider, session))

        page1 = instance.api_browse_cloud({
            "account_id": "acc1", "parent_id": "0", "path": "/", "limit": 2, "offset": 0,
        })
        assert page1["code"] == 0, page1
        data1 = page1["data"]
        assert data1["provider"] == "p115"
        assert data1["account_id"] == "acc1"
        assert data1["account_name"] == "离线账号"
        assert data1["current_id"] == "0" and data1["current_path"] == "/"
        assert data1["breadcrumbs"] == [{"id": "0", "name": "根目录", "path": "/"}]
        assert [d["name"] for d in data1["dirs"]] == ["电影"]
        assert data1["dirs"][0] == {
            "id": "d1", "cid": "d1", "name": "电影", "path": "/电影", "parent_id": "0",
        }
        assert data1["total"] == 4 and data1["has_more"] is True
        assert data1["offset"] == 0 and data1["limit"] == 2

        page2 = instance.api_browse_cloud({
            "account_id": "acc1", "parent_id": "0", "path": "/", "limit": 2, "offset": 2,
        })
        data2 = page2["data"]
        assert [d["name"] for d in data2["dirs"]] == ["剧集", "动漫"]
        assert data2["has_more"] is False
        # 复用限流机制：第二次请求触发最小间隔等待
        assert sleeps and all(delay > 0 for delay in sleeps)

        # 默认未传 account_id 自动选择首个有效账号；limit 上限截断 500
        default_resp = instance.api_browse_cloud({"limit": 999})
        assert default_resp["code"] == 0
        assert default_resp["data"]["account_id"] == "acc1"
        assert default_resp["data"]["limit"] == 500
    finally:
        instance.stop_service()


def test_v04_browse_cloud_sort_fallback_error_passthrough_and_nested_breadcrumb(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        # 排序不兼容回退 aps.115.com/natsort/files.php
        calls: list[dict[str, Any]] = []
        client = P115RateLimitedClient(
            "acc1", cookie=OFFLINE_COOKIE,
            transport=_cloud_transport(calls, fallback=True),
            min_interval=0, max_retries=0,
        )
        provider = P115Provider(account_id="acc1", client=client)
        session = _session()
        monkeypatch.setattr(instance, "_get_provider_status", lambda account: (provider, session))
        resp = instance.api_browse_cloud({"account_id": "acc1"})
        assert resp["code"] == 0, resp
        assert [d["name"] for d in resp["data"]["dirs"]] == ["回退目录"]
        assert any(c["url"] == "https://aps.115.com/natsort/files.php" for c in calls)

        # 嵌套路径返回完整面包屑；上游未提供 path 时 parent_id 绝不等于 current_id
        nested = provider.list_dirs(session, parent_id="d1", path="/电影", limit=200, offset=0)
        assert nested["current_id"] == "d1" and nested["current_path"] == "/电影"
        assert nested["parent_id"] == "0" and nested["parent_id"] != nested["current_id"]
        assert nested["breadcrumbs"][0] == {"id": "0", "name": "根目录", "path": "/"}
        assert nested["breadcrumbs"][-1]["path"] == "/电影"
        assert nested["breadcrumbs"][-1]["id"] == "d1"
        assert all(crumb["id"] for crumb in nested["breadcrumbs"])

        # Cookie 失效错误透传为中文提示
        auth_client = P115RateLimitedClient(
            "acc1", cookie=OFFLINE_COOKIE,
            transport=MockTransport(default={"state": False, "errno": 99, "error": "请重新登录"}),
            min_interval=0, max_retries=0,
        )
        auth_provider = P115Provider(account_id="acc1", client=auth_client)
        monkeypatch.setattr(instance, "_get_provider_status", lambda account: (auth_provider, session))
        auth_resp = instance.api_browse_cloud({"account_id": "acc1"})
        assert auth_resp["code"] == 4001
        assert "Cookie 已失效" in auth_resp["msg"]

        # 风控错误透传
        risk_client = P115RateLimitedClient(
            "acc1", cookie=OFFLINE_COOKIE,
            transport=MockTransport(default={"state": False, "errno": 50003, "message": "风控频繁"}),
            min_interval=0, max_retries=0, sleep=lambda _d: None,
        )
        risk_provider = P115Provider(account_id="acc1", client=risk_client)
        monkeypatch.setattr(instance, "_get_provider_status", lambda account: (risk_provider, session))
        risk_resp = instance.api_browse_cloud({"account_id": "acc1"})
        assert risk_resp["code"] == 429
        assert "风控" in risk_resp["msg"]
    finally:
        instance.stop_service()


def test_v04_browse_cloud_parent_id_and_breadcrumbs_from_upstream_path(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        def handler(method, url, **kwargs):
            params = kwargs.get("params") or {}
            cid = str(params.get("cid") or "0")
            if cid == "0":
                return {
                    "state": True, "count": 1,
                    "path": [],
                    "data": [{"cid": "d1", "fn": "电影", "is_dir": 1}],
                }
            if cid == "d1":
                return {
                    "state": True, "count": 1,
                    "path": [
                        {"cid": "0", "name": "根目录"},
                        {"cid": "d1", "name": "电影"},
                    ],
                    "data": [{"cid": "d2", "fn": "科幻", "is_dir": 1}],
                }
            return {
                "state": True, "count": 0,
                "path": [
                    {"cid": "0", "name": "根目录"},
                    {"cid": "d1", "name": "电影"},
                    {"cid": "d2", "name": "科幻"},
                ],
                "data": [],
            }

        client = P115RateLimitedClient(
            "acc1", cookie=OFFLINE_COOKIE, transport=MockTransport(handler),
            min_interval=0, max_retries=0,
        )
        provider = P115Provider(account_id="acc1", client=client)
        session = _session()

        # 根目录 parent_id == "0"
        root = provider.list_dirs(session, parent_id="0", path="/")
        assert root["current_id"] == "0"
        assert root["parent_id"] == "0"
        assert root["breadcrumbs"] == [{"id": "0", "name": "根目录", "path": "/"}]

        # 一级子目录：parent_id 为真实父级（根目录 0），不等于 current_id
        child = provider.list_dirs(session, parent_id="d1", path="/电影")
        assert child["current_id"] == "d1"
        assert child["parent_id"] == "0"
        assert child["parent_id"] != child["current_id"]
        assert child["breadcrumbs"] == [
            {"id": "0", "name": "根目录", "path": "/"},
            {"id": "d1", "name": "电影", "path": "/电影"},
        ]
        assert child["dirs"][0]["path"] == "/电影/科幻"

        # 多级子目录：每级面包屑均有真实 id/name/path，parent_id 指向直接父目录
        grand = provider.list_dirs(session, parent_id="d2", path="/电影/科幻")
        assert grand["current_id"] == "d2"
        assert grand["parent_id"] == "d1"
        assert grand["parent_id"] != grand["current_id"]
        assert grand["breadcrumbs"] == [
            {"id": "0", "name": "根目录", "path": "/"},
            {"id": "d1", "name": "电影", "path": "/电影"},
            {"id": "d2", "name": "科幻", "path": "/电影/科幻"},
        ]
        assert all(crumb.get("id") and crumb.get("path") for crumb in grand["breadcrumbs"])

        # /natsort/files.php 回退响应中的 path 数组同样解析
        def aps_handler(method, url, **kwargs):
            if url.startswith("https://webapi.115.com/files"):
                return {"state": False, "errNo": 20130827, "error": "排序不兼容"}
            return {
                "state": True, "count": 0,
                "path": [
                    {"cid": "0", "name": "根目录"},
                    {"cid": "d1", "name": "电影"},
                    {"cid": "d2", "name": "科幻"},
                ],
                "data": [],
            }

        aps_provider = P115Provider(
            account_id="acc1",
            client=P115RateLimitedClient(
                "acc1", cookie=OFFLINE_COOKIE,
                transport=MockTransport(aps_handler),
                min_interval=0, max_retries=0,
            ),
        )
        aps_result = aps_provider.list_dirs(session, parent_id="d2", path="/电影/科幻")
        assert aps_result["parent_id"] == "d1"
        assert aps_result["breadcrumbs"][-1] == {"id": "d2", "name": "科幻", "path": "/电影/科幻"}
        assert all(crumb.get("id") for crumb in aps_result["breadcrumbs"])
    finally:
        instance.stop_service()


class _FakeDirEntry:
    def __init__(self, name: str, *, is_dir: bool | Exception = True):
        self.name = name
        self._is_dir = is_dir

    def is_dir(self):
        if isinstance(self._is_dir, Exception):
            raise self._is_dir
        return self._is_dir


class _FakeScandir:
    def __init__(self, entries):
        self._entries = entries

    def __enter__(self):
        return iter(self._entries)

    def __exit__(self, *args):
        return False


def test_v04_browse_local_dirs_only_validation_quick_roots_and_unreadable(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        browse_root = tmp_path / "fsroot"
        media = browse_root / "media"
        (media / "movies").mkdir(parents=True)
        (browse_root / "note.txt").write_text("x", encoding="utf-8")

        resp = instance.api_browse_local({"path": str(browse_root)})
        assert resp["code"] == 0, resp
        data = resp["data"]
        assert data["current_path"] == str(browse_root)
        assert data["parent_path"] == str(browse_root.parent)
        assert [d["name"] for d in data["dirs"]] == ["media"]
        assert data["dirs"][0]["path"] == f"{browse_root}/media"
        assert data["breadcrumbs"][0] == {"name": "/", "path": "/"}
        assert data["breadcrumbs"][-1]["path"] == str(browse_root)
        # quick_roots 仅包含通用挂载点名，绝不包含个人路径
        allowed = set(LOCAL_DIR_QUICK_ROOT_CANDIDATES)
        assert all(root["path"] in allowed for root in data["quick_roots"])
        assert all(
            bad not in root["path"]
            for root in data["quick_roots"]
            for bad in ("/home/", "/Users/")
        )
        assert not any(str(tmp_path) == root["path"] for root in data["quick_roots"])

        # 空字节与路径注入严格拦截
        for bad_path in (
            str(browse_root) + "/\x00evil",
            str(browse_root) + "/../etc",
            "../etc/passwd",
            "media",
            str(browse_root) + "\\evil",
        ):
            bad = instance.api_browse_local({"path": bad_path})
            assert bad["code"] == 400, bad_path
            assert "非法路径" in bad["msg"]

        # 不存在的路径与文件路径
        assert instance.api_browse_local({"path": str(browse_root / "missing")})["code"] == 4404
        assert instance.api_browse_local({"path": str(browse_root / "note.txt")})["code"] == 400

        # 不可读/权限异常条目安全跳过，不影响其他目录
        entries = [
            _FakeDirEntry("ok-dir", is_dir=True),
            _FakeDirEntry("secret-dir", is_dir=PermissionError("denied")),
            _FakeDirEntry("plain.txt", is_dir=False),
        ]
        monkeypatch.setattr(panhub_module.os, "scandir", lambda _p: _FakeScandir(entries))
        skipped = instance.api_browse_local({"path": str(browse_root)})
        assert skipped["code"] == 0
        assert [d["name"] for d in skipped["data"]["dirs"]] == ["ok-dir"]

        # 当前目录本身不可读时返回明确 403 权限错误
        def raise_perm(_p):
            raise PermissionError("denied")

        monkeypatch.setattr(panhub_module.os, "scandir", raise_perm)
        perm = instance.api_browse_local({"path": str(browse_root)})
        assert perm["code"] == 403
        assert "无权限访问该目录" in perm["msg"]
        assert perm["data"]["dirs"] == []
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 5. TMDB API Key 复用 MoviePilot 宿主配置
# ---------------------------------------------------------------------------
def test_v04_tmdb_host_settings_reuse_legacy_config_compat_and_friendly_hint(monkeypatch, tmp_path):
    host = SimpleNamespace(
        TMDB_API_KEY="host-tmdb-key",
        TMDB_API_DOMAIN="api.tmdb.mock",
        PROXY_HOST="http://proxy.mock:8080",
    )
    monkeypatch.setattr(discover_module, "_load_host_settings", lambda: host)
    cfg = {
        "charts": {
            "tmdb_api_key": "legacy-plugin-key",
            "tmdb_bearer_token": "legacy-plugin-bearer",
            "tmdb_token": "legacy-plugin-token",
        },
    }
    resolved = resolve_tmdb_settings(cfg)
    assert resolved["configured"] is True
    assert resolved["api_key"] == "host-tmdb-key"
    assert resolved["bearer_token"] == ""
    assert resolved["source"] == "moviepilot"
    assert resolved["api_base"] == "https://api.tmdb.mock/3"
    assert resolved["proxy"] == "http://proxy.mock:8080"

    meta = get_discover_meta(cfg)
    assert meta["tmdb_configured"] is True
    assert meta["tmdb_host_status"] == {
        "configured": True, "source": "moviepilot", "message": "已就绪",
    }

    # 宿主未配置时，历史插件字段不生效且返回友好中文提示
    monkeypatch.setattr(discover_module, "_load_host_settings", lambda: SimpleNamespace())
    resolved_none = resolve_tmdb_settings(cfg)
    assert resolved_none["configured"] is False
    assert resolved_none["source"] == "none"
    meta_none = get_discover_meta(cfg)
    assert meta_none["tmdb_configured"] is False
    assert meta_none["tmdb_host_status"] == {
        "configured": False, "source": "moviepilot",
        "message": "未在 MoviePilot 系统设置中配置",
    }
    assert "MoviePilot 系统设置" in SETUP_HINT_TMDB

    discover = DiscoverService(cfg, http=SimpleNamespace(), host_settings=None)
    no_key = discover.query(source="tmdb", media_type="movie")
    assert no_key["configured"] is False
    assert no_key["items"] == []
    assert "MoviePilot 系统设置" in no_key["setup_hint"]
    assert no_key["message"] == SETUP_HINT_TMDB

    with pytest.raises(ChartError) as exc_info:
        TmdbChartClient(cfg, http=SimpleNamespace(), host_settings=None).fetch("trending")
    assert exc_info.value.code == 4503
    assert "MoviePilot 系统设置" in str(exc_info.value)

    # 历史配置字段可兼容加载不报错，脱敏配置不再暴露 tmdb 字段
    charts = ChartsConfig(
        tmdb_api_key="legacy-plugin-key",
        tmdb_bearer_token="legacy-plugin-bearer",
        tmdb_token="legacy-plugin-token",
    )
    public = charts.public_dict()
    for key in (
        "tmdb_api_key", "tmdb_bearer_token", "tmdb_token",
        "tmdb_api_key_masked", "tmdb_bearer_token_masked",
    ):
        assert key not in public

    # 插件 GET /config 与 GET /discover/meta 返回只读宿主状态
    cfg_dict = _base_config()
    cfg_dict["charts"].update({"tmdb_api_key": "legacy-plugin-key", "tmdb_token": "legacy-token"})
    instance = _make_plugin(monkeypatch, tmp_path, cfg_dict)
    try:
        cfg_resp = instance.api_get_config()
        assert cfg_resp["code"] == 0
        assert cfg_resp["data"]["tmdb_host_status"] == {
            "configured": False, "source": "moviepilot",
            "message": "未在 MoviePilot 系统设置中配置",
        }
        assert "tmdb_api_key" not in cfg_resp["data"]["config"]["charts"]
        default_charts = instance._default_config_dict()["charts"]
        for legacy_key in ("tmdb_api_key", "tmdb_bearer_token", "tmdb_token"):
            assert legacy_key not in default_charts
        meta_resp = instance.api_discover_meta()
        assert meta_resp["data"]["tmdb_configured"] is False
        assert meta_resp["data"]["tmdb_host_status"]["source"] == "moviepilot"

        preview = instance.api_charts_preview({"source": "tmdb", "chart_key": "trending"})
        assert preview["code"] != 0
        assert "MoviePilot 系统设置" in preview["msg"]

        monkeypatch.setattr(discover_module, "_load_host_settings", lambda: host)
        cfg_resp2 = instance.api_get_config()
        assert cfg_resp2["data"]["tmdb_host_status"]["configured"] is True
        assert cfg_resp2["data"]["tmdb_host_status"]["message"] == "已就绪"
        meta_resp2 = instance.api_discover_meta()
        assert meta_resp2["data"]["tmdb_configured"] is True
    finally:
        instance.stop_service()


def test_v04_tmdb_chart_client_uses_host_key_and_proxy_host(monkeypatch):
    host = SimpleNamespace(
        TMDB_API_KEY="host-key-xyz",
        TMDB_API_DOMAIN="api.tmdb.mock",
        PROXY_HOST="http://proxy.mock:9000",
    )
    calls: list[dict[str, Any]] = []

    class FakeHttp:
        def request_json(self, method, url, *, params=None, headers=None):
            calls.append({"method": method, "url": url, "params": params, "headers": headers})
            return {"results": [{
                "id": 1, "media_type": "movie", "title": "测试电影",
                "release_date": "2024-01-01", "vote_average": 8.0, "vote_count": 10,
            }]}

    client = TmdbChartClient(
        _base_config(), http=FakeHttp(), host_settings=SimpleNamespace(
            TMDB_API_KEY="unused", TMDB_API_DOMAIN="api.tmdb.mock",
        ),
    )
    assert client.is_configured() is True
    items = client.fetch("movie-popular", limit=5)
    assert len(items) == 1
    call = calls[-1]
    assert call["url"] == "https://api.tmdb.mock/3/movie/popular"
    assert call["params"]["api_key"] == "unused"
    assert "Authorization" not in call["headers"]

    monkeypatch.setattr(discover_module, "_load_host_settings", lambda: host)
    client2 = TmdbChartClient(_base_config(), http=FakeHttp())
    assert client2.is_configured() is True
    call_count = len(calls)
    client2.fetch("movie-popular", limit=5)
    assert len(calls) == call_count + 1
    assert calls[-1]["params"]["api_key"] == "host-key-xyz"
