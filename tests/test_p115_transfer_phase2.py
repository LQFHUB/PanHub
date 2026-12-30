# SPDX-License-Identifier: GPL-3.0-or-later
"""115 分享快照与转存（Phase 2）离线测试。"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from panhub.core import (
    AuthCredential,
    AuthSession,
    ProviderAuthError,
    ProviderError,
    ProviderRiskControlError,
    TransferRequest,
)
from panhub.providers.p115 import (
    P115Provider,
    P115RateLimitedClient,
    P115ShareService,
    P115TransferError,
    ShareSnapshot,
)
from panhub.providers.p115 import client as client_module
from panhub.providers.p115.client import MockTransport

COOKIE = "UID=100000001; CID=cid-offline; SEID=seid-offline"


def _session(account_id: str = "acc1", authenticated: bool = True, cookie: str = COOKIE) -> AuthSession:
    return AuthSession(
        provider="p115",
        account_id=account_id,
        authenticated=authenticated,
        credential=AuthCredential(provider="p115", account_id=account_id, cookie=cookie),
    )


def _client(transport: MockTransport, **kwargs: Any) -> P115RateLimitedClient:
    opts = {
        "min_interval": 0,
        "bucket_capacity": 10,
        "max_retries": 0,
        "backoff_base": 0.0,
        "jitter": 0.0,
        "sleep": lambda _d: None,
    }
    opts.update(kwargs)
    return P115RateLimitedClient("acc1", cookie=COOKIE, transport=transport, **opts)


def _provider(transport: MockTransport, **kwargs: Any) -> P115Provider:
    opts = {
        "min_interval": 0,
        "bucket_capacity": 10,
        "max_retries": 0,
        "backoff_base": 0.0,
        "jitter": 0.0,
        "sleep": lambda _d: None,
    }
    opts.update(kwargs)
    return P115Provider(account_id="acc1", transport=transport, cookie=COOKIE, **opts)


def _router(routes: dict[str, Any]):
    def handler(method: str, url: str, *, params=None, data=None, headers=None, timeout=None):
        for marker, response in routes.items():
            if url.endswith(marker):
                return response(method, url, params=params, data=data, headers=headers) if callable(response) else response
        return {"state": True, "errno": 0, "data": {}}

    return handler


# ---------------------------------------------------------------------------
# 链接解析
# ---------------------------------------------------------------------------
def test_parse_link_domains_query_params_and_explicit_priority():
    assert P115ShareService.parse_link("https://115.com/s/sw3abc?password=abcd") == ("sw3abc", "abcd")
    assert P115ShareService.parse_link("https://115cdn.com/s/cloud9?pwd=1234") == ("cloud9", "1234")
    assert P115ShareService.parse_link("https://www.anxia.com/s/anx77?receive_code=zzzz") == ("anx77", "zzzz")
    assert P115ShareService.parse_link("115.com/s/naked1") == ("naked1", "")
    # 显式 receive_code 优先于 URL 查询参数
    assert P115ShareService.parse_link("https://115.com/s/sw3abc?password=abcd", "manual") == ("sw3abc", "manual")

    for bad in (
        "",
        "https://example.com/s/sw3abc",
        "https://evil115.com/s/sw3abc",
        "https://115.com/not-share",
        "https://115.com/s/",
    ):
        with pytest.raises(P115TransferError):
            P115ShareService.parse_link(bad)


# ---------------------------------------------------------------------------
# share/snap 快照
# ---------------------------------------------------------------------------
def test_snapshot_parses_title_files_and_total_size():
    transport = MockTransport(
        default={
            "state": True,
            "data": {
                "share_title": "流浪地球2",
                "total_size": "1500",
                "list": [
                    {"fid": "f1", "fn": "流浪地球2.mkv", "s": 1000, "is_dir": False},
                    {"cid": "d1", "fn": "extras", "is_dir": True},
                    {"file_id": "f2", "name": "readme.txt", "size_bytes": 500},
                ],
            },
        }
    )
    service = P115ShareService(_client(transport))
    snap = service.snapshot("sw3abc", "abcd", cid="root-cid", limit=50)
    assert isinstance(snap, ShareSnapshot)
    assert snap.share_code == "sw3abc" and snap.receive_code == "abcd"
    assert snap.title == "流浪地球2"
    assert snap.total_size == 1500
    assert snap.files == [
        {"file_id": "f1", "name": "流浪地球2.mkv", "is_dir": False, "size_bytes": 1000},
        {"file_id": "d1", "name": "extras", "is_dir": True, "size_bytes": 0},
        {"file_id": "f2", "name": "readme.txt", "is_dir": False, "size_bytes": 500},
    ]
    call = transport.calls[0]
    assert call["method"] == "GET"
    assert call["url"].endswith("/share/snap")
    assert call["params"] == {
        "share_code": "sw3abc",
        "receive_code": "abcd",
        "offset": 0,
        "limit": 50,
        "cid": "root-cid",
    }

    # 未返回 total_size 时按文件大小求和
    transport2 = MockTransport(
        default={
            "state": True,
            "data": {
                "title": "无总大小",
                "files": [
                    {"fid": "a", "fn": "a.mkv", "s": 10},
                    {"fid": "b", "fn": "b.mkv", "s": 20},
                ],
            },
        }
    )
    snap2 = P115ShareService(_client(transport2)).snapshot("code2")
    assert snap2.title == "无总大小"
    assert snap2.total_size == 30


def test_snapshot_error_status_and_risk_control_retry():
    error_service = P115ShareService(
        _client(MockTransport(default={"state": False, "message": "提取码错误"}))
    )
    with pytest.raises(P115TransferError, match="提取码错误"):
        error_service.snapshot("sw3abc", "bad")

    risk = P115ShareService(
        _client(MockTransport(default={"state": False, "errno": 990001, "message": "风控频繁"}))
    )
    with pytest.raises(ProviderRiskControlError):
        risk.snapshot("sw3abc", "abcd")

    # 复用限流客户端退避重试：首次风控，第二次成功
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(method, url, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"state": False, "errno": 990001, "message": "风控频繁，请稍后再试"}
        return {"state": True, "data": {"share_title": "ok", "list": []}}

    retry_client = P115RateLimitedClient(
        "acc1",
        cookie=COOKIE,
        transport=MockTransport(handler),
        min_interval=0,
        bucket_capacity=10,
        max_retries=1,
        backoff_base=0.1,
        jitter=0.0,
        sleep=sleeps.append,
    )
    snap = P115ShareService(retry_client).snapshot("sw3abc", "abcd")
    assert snap.title == "ok"
    assert calls["n"] == 2
    assert retry_client.stats["retries"] == 1
    assert sleeps == [0.1]


# ---------------------------------------------------------------------------
# share/receive 逐文件转存
# ---------------------------------------------------------------------------
def test_receive_iterates_file_ids_headers_and_partial_failure():
    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        file_id = data["file_id"]
        if file_id == "f2":
            return {"state": False, "message": "文件已失效"}
        return {
            "state": True,
            "data": {"file_id": file_id, "file_name": f"{file_id}.mkv", "size": 100},
        }

    transport = MockTransport(handler)
    service = P115ShareService(_client(transport))
    result = service.receive("sw3abc", "abcd", ["f1", "f2", "f3"], "target-9")
    assert [f.file_id for f in result] == ["f1", "f3"]
    assert result[0].name == "f1.mkv" and result[0].size == 100
    assert result[0].parent_id == "target-9"
    assert len(transport.calls) == 3
    assert len(service.last_errors) == 1
    assert service.last_errors[0]["file_id"] == "f2"
    assert "文件已失效" in service.last_errors[0]["message"]
    for call in transport.calls:
        assert call["method"] == "POST"
        assert call["url"].endswith("/share/receive")
        assert call["data"]["cid"] == "target-9"
        assert call["data"]["share_code"] == "sw3abc"
        assert call["data"]["receive_code"] == "abcd"
        assert call["headers"]["xweb_xhr"] == "1"
        assert "servicewechat.com" in call["headers"]["Referer"]

    # 全部失败时抛出 P115TransferError 并保留下游可读 message
    all_fail = P115ShareService(
        _client(MockTransport(handler=handler))
    )
    with pytest.raises(P115TransferError, match="f2"):
        all_fail.receive("sw3abc", "abcd", ["f2"], "target-9")
    assert all_fail.last_errors


# ---------------------------------------------------------------------------
# files/add 安全创建子目录
# ---------------------------------------------------------------------------
def test_ensure_subdir_existing_create_and_traversal_guard():
    existing_transport = MockTransport(
        default={
            "state": True,
            "data": [{"cid": "d-existing", "fn": "电影", "is_dir": True}],
        }
    )
    existing_service = P115ShareService(_client(existing_transport))
    assert existing_service.ensure_subdir("0", "电影") == "d-existing"
    assert len(existing_transport.calls) == 1
    assert existing_transport.calls[0]["url"].endswith("/files")

    create_transport = MockTransport(
        handler=_router(
            {
                "/files": {"state": True, "data": [{"fid": "f1", "fn": "other.mkv", "s": 1}]},
                "/files/add": {"state": True, "data": {"cid": "d-new"}},
            }
        )
    )
    create_service = P115ShareService(_client(create_transport))
    assert create_service.ensure_subdir("parent1", "流浪地球2") == "d-new"
    add_call = create_transport.calls[-1]
    assert add_call["method"] == "POST"
    assert add_call["url"].endswith("/files/add")
    assert add_call["data"] == {"pid": "parent1", "cname": "流浪地球2"}

    guard_transport = MockTransport(default={"state": True})
    guard_service = P115ShareService(_client(guard_transport))
    for bad in ("", "../evil", "a/b", "a\\b", "..", "foo..bar"):
        with pytest.raises(P115TransferError):
            guard_service.ensure_subdir("0", bad)
    assert guard_transport.calls == []
    # 红线：不得提供删除/回收站能力
    assert not hasattr(guard_service, "delete")
    assert not hasattr(guard_service, "delete_to_recycle")


# ---------------------------------------------------------------------------
# P115Provider.transfer / preview_share
# ---------------------------------------------------------------------------
def test_provider_preview_and_transfer_end_to_end():
    def snap_handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        return {
            "state": True,
            "data": {
                "share_title": "流浪地球2",
                "total_size": 300,
                "list": [
                    {"fid": "f1", "fn": "流浪地球2.mkv", "s": 200},
                    {"fid": "f2", "fn": "花絮.mkv", "s": 100},
                ],
            },
        }

    transport = MockTransport(
        handler=_router(
            {
                "/share/snap": snap_handler,
                "/files/find_by_path": {
                    "state": True,
                    "data": {"cid": "dir-1", "fn": "电影", "is_dir": True},
                },
                "/share/receive": {"state": True, "data": {}},
            }
        )
    )
    provider = _provider(transport)
    session = _session()

    preview = provider.preview_share(session, "https://115.com/s/sw3abc?password=abcd")
    assert preview.share_code == "sw3abc" and preview.receive_code == "abcd"
    assert preview.title == "流浪地球2" and len(preview.files) == 2
    snap_call = next(c for c in transport.calls if c["url"].endswith("/share/snap"))
    assert snap_call["params"]["share_code"] == "sw3abc"
    assert snap_call["params"]["receive_code"] == "abcd"

    # 显式提取码优先
    provider.preview_share(session, "https://115.com/s/sw3abc?password=abcd", "explicit")
    assert transport.calls[-1]["params"]["receive_code"] == "explicit"

    request = SimpleNamespace(
        source_url="https://115.com/s/sw3abc?password=abcd",
        receive_code="",
        target_dir_id=None,
        target_path="/影视/电影",
        file_ids=[],
        create_subdir=False,
        subdir_name="",
        title="流浪地球2",
    )
    result = provider.transfer(session, request)
    assert result.success is True
    assert [f.file_id for f in result.transferred] == ["f1", "f2"]
    assert result.transferred[0].name == "流浪地球2.mkv"
    assert result.transferred[0].parent_id == "dir-1"
    assert "2" in result.message
    find_call = next(c for c in transport.calls if c["url"].endswith("/files/find_by_path"))
    assert find_call["params"] == {"path": "/影视/电影"}
    receive_calls = [c for c in transport.calls if c["url"].endswith("/share/receive")]
    assert [c["data"]["file_id"] for c in receive_calls] == ["f1", "f2"]
    assert all(c["data"]["cid"] == "dir-1" for c in receive_calls)
    assert provider.capabilities().transfer is True
    provider.close()


def test_provider_transfer_target_dir_priority_root_and_not_found():
    transport = MockTransport(
        handler=_router(
            {
                "/share/snap": {
                    "state": True,
                    "data": {"share_title": "t", "list": [{"fid": "f1", "fn": "a.mkv", "s": 1}]},
                },
                "/share/receive": {"state": True, "data": {}},
            }
        )
    )
    provider = _provider(transport)
    session = _session()

    # target_dir_id 优先，不触发 find_by_path
    request = SimpleNamespace(
        source_url="https://115.com/s/sw3abc",
        receive_code="",
        target_dir_id="dir-direct",
        target_path="/不存在/目录",
        file_ids=["f1"],
        create_subdir=False,
        subdir_name="",
        title="",
    )
    result = provider.transfer(session, request)
    assert result.success is True
    assert not any(c["url"].endswith("/files/find_by_path") for c in transport.calls)
    assert transport.calls[-1]["data"]["cid"] == "dir-direct"

    # 根路径 "/" 对应 "0"
    root_request = SimpleNamespace(
        source_url="https://115.com/s/sw3abc",
        receive_code="",
        target_dir_id=None,
        target_path="/",
        file_ids=["f1"],
        create_subdir=False,
        subdir_name="",
        title="",
    )
    result_root = provider.transfer(session, root_request)
    assert result_root.success is True
    assert transport.calls[-1]["data"]["cid"] == "0"

    # 目标目录不存在抛清晰 ProviderError
    missing_transport = MockTransport(
        handler=_router(
            {
                "/share/snap": {
                    "state": True,
                    "data": {"share_title": "t", "list": [{"fid": "f1", "fn": "a.mkv", "s": 1}]},
                },
                "/files/find_by_path": {"state": False, "message": "not found"},
            }
        )
    )
    missing_provider = _provider(missing_transport)
    missing_request = SimpleNamespace(
        source_url="https://115.com/s/sw3abc",
        receive_code="",
        target_dir_id=None,
        target_path="/不存在/目录",
        file_ids=[],
        create_subdir=False,
        subdir_name="",
        title="",
    )
    with pytest.raises(ProviderError, match="目标目录不存在"):
        missing_provider.transfer(session, missing_request)
    provider.close()
    missing_provider.close()


def test_provider_transfer_create_subdir_by_name_or_title_with_guard():
    def make_transport():
        return MockTransport(
            handler=_router(
                {
                    "/share/snap": {
                        "state": True,
                        "data": {"share_title": "t", "list": [{"fid": "f1", "fn": "a.mkv", "s": 1}]},
                    },
                    "/files": {"state": True, "data": []},
                    "/files/add": {"state": True, "data": {"cid": "d-new"}},
                    "/share/receive": {"state": True, "data": {}},
                }
            )
        )

    transport = make_transport()
    provider = _provider(transport)
    session = _session()
    request = SimpleNamespace(
        source_url="https://115.com/s/sw3abc",
        receive_code="",
        target_dir_id="0",
        target_path=None,
        file_ids=[],
        create_subdir=True,
        subdir_name="流浪地球2",
        title="ignored",
    )
    result = provider.transfer(session, request)
    assert result.success is True
    add_call = next(c for c in transport.calls if c["url"].endswith("/files/add"))
    assert add_call["method"] == "POST"
    assert add_call["data"] == {"pid": "0", "cname": "流浪地球2"}
    receive_call = next(c for c in transport.calls if c["url"].endswith("/share/receive"))
    assert receive_call["data"]["cid"] == "d-new"

    # 未提供 subdir_name 时回退 title
    transport2 = make_transport()
    provider2 = _provider(transport2)
    request_title = SimpleNamespace(
        source_url="https://115.com/s/sw3abc",
        receive_code="",
        target_dir_id="0",
        target_path=None,
        file_ids=[],
        create_subdir=True,
        subdir_name="",
        title="剧集名",
    )
    assert provider2.transfer(session, request_title).success is True
    add_call2 = next(c for c in transport2.calls if c["url"].endswith("/files/add"))
    assert add_call2["data"]["cname"] == "剧集名"

    # 路径穿越拦截且不创建目录
    transport3 = make_transport()
    provider3 = _provider(transport3)
    evil = SimpleNamespace(
        source_url="https://115.com/s/sw3abc",
        receive_code="",
        target_dir_id="0",
        target_path=None,
        file_ids=[],
        create_subdir=True,
        subdir_name="../escape",
        title="",
    )
    with pytest.raises(P115TransferError):
        provider3.transfer(session, evil)
    assert not any(c["url"].endswith("/files/add") for c in transport3.calls)
    provider.close()
    provider2.close()
    provider3.close()


def test_provider_transfer_partial_and_all_failure_and_explicit_file_ids():
    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        if url.endswith("/share/snap"):
            return {
                "state": True,
                "data": {
                    "share_title": "t",
                    "list": [
                        {"fid": "f1", "fn": "a.mkv", "s": 1},
                        {"fid": "f2", "fn": "b.mkv", "s": 1},
                    ],
                },
            }
        if data["file_id"] == "f2":
            return {"state": False, "message": "空间不足"}
        return {"state": True, "data": {"file_id": data["file_id"], "file_name": "a.mkv", "size": 1}}

    transport = MockTransport(handler=handler)
    provider = _provider(transport)
    session = _session()
    base = dict(
        source_url="https://115.com/s/sw3abc",
        receive_code="",
        target_dir_id="0",
        target_path=None,
        create_subdir=False,
        subdir_name="",
        title="",
    )
    partial = provider.transfer(session, SimpleNamespace(file_ids=[], **base))
    assert partial.success is False
    assert [f.file_id for f in partial.transferred] == ["f1"]
    assert "空间不足" in partial.message

    # 显式 file_ids 仅转存指定文件
    before = len([c for c in transport.calls if c["url"].endswith("/share/receive")])
    only_f2 = provider.transfer(session, SimpleNamespace(file_ids=["f2"], **base))
    assert only_f2.success is False
    assert only_f2.transferred == []
    assert "空间不足" in only_f2.message
    new_calls = [c for c in transport.calls if c["url"].endswith("/share/receive")][before:]
    assert [c["data"]["file_id"] for c in new_calls] == ["f2"]

    # 分享中无文件
    empty_transport = MockTransport(
        handler=_router(
            {
                "/share/snap": {"state": True, "data": {"share_title": "空", "list": []}},
            }
        )
    )
    empty_provider = _provider(empty_transport)
    empty = empty_provider.transfer(session, SimpleNamespace(file_ids=[], **base))
    assert empty.success is False and empty.transferred == []
    assert "未找到" in empty.message
    assert not any(c["url"].endswith("/share/receive") for c in empty_transport.calls)
    provider.close()
    empty_provider.close()


def test_provider_transfer_auth_and_risk_errors_propagate():
    transport = MockTransport(default={"state": True, "data": {}})
    provider = _provider(transport)
    request = TransferRequest(source_url="https://115.com/s/sw3abc")

    unauthenticated = _session(authenticated=False)
    with pytest.raises(ProviderAuthError):
        provider.transfer(unauthenticated, request)

    # 风控错误透传
    risk_transport = MockTransport(
        default={"state": False, "errno": 990001, "message": "风控频繁"}
    )
    risk_provider = _provider(risk_transport)
    with pytest.raises(ProviderRiskControlError):
        risk_provider.transfer(_session(), request)

    # receive 阶段认证错误透传
    class AuthFailClient:
        def call(self, endpoint, **kwargs):
            if endpoint == "share/snap":
                return {"state": True, "data": {"share_title": "t", "list": [{"fid": "f1", "fn": "a.mkv"}]}}
            raise ProviderAuthError("Cookie 已失效")

    auth_provider = P115Provider(account_id="acc1", client=AuthFailClient(), cookie=COOKIE)
    with pytest.raises(ProviderAuthError, match="Cookie 已失效"):
        auth_provider.transfer(_session(), request)
    provider.close()
    risk_provider.close()


def test_transfer_works_without_p115client_sdk(monkeypatch):
    monkeypatch.setattr(client_module, "P115_SDK_AVAILABLE", False)
    monkeypatch.setattr(client_module, "SDK_IMPORT_ERROR", "ModuleNotFoundError: offline")
    transport = MockTransport(
        handler=_router(
            {
                "/share/snap": {
                    "state": True,
                    "data": {"share_title": "t", "list": [{"fid": "f1", "fn": "a.mkv", "s": 5}]},
                },
                "/share/receive": {"state": True, "data": {}},
            }
        )
    )
    provider = _provider(transport)
    assert provider.sdk_status()["sdk_available"] is False
    result = provider.transfer(
        _session(),
        SimpleNamespace(
            source_url="https://115.com/s/sw3abc",
            receive_code="",
            target_dir_id="0",
            target_path=None,
            file_ids=[],
            create_subdir=False,
            subdir_name="",
            title="",
        ),
    )
    assert result.success is True
    assert [f.file_id for f in result.transferred] == ["f1"]
    provider.close()
