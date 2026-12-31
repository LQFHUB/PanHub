# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub v0.5.0 后端协议根治与回归测试。

覆盖：115 路径解析/直链加密/签到/账号/事件/分享、302 流式代理、
MediaWarp 真实 Schema、PanSou/Emby 私网策略、豆瓣/TMDB 分页筛选与订阅状态过滤。
"""
from __future__ import annotations

import hashlib
import io
import json
import stat
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import panhub as panhub_module
from panhub import PanHub
from panhub.core import (
    AuthCredential,
    AuthSession,
    CloudFile,
    DirectLink,
    GatewayConfig,
    PanHubConfig,
)
from panhub.core.models import StrmMappingConfig, TransferConfig
from panhub.gateway import MediaWarpConfigRenderer, MediaWarpManager
from panhub.gateway.direct_link import build_upstream_headers, link_requires_stream_proxy
from panhub.providers.p115 import (
    P115Provider,
    P115RateLimitedClient,
    P115ShareService,
)
from panhub.providers.p115.cipher import rsa_encrypt
from panhub.providers.p115.client import MockTransport, TransportResponse
from panhub.core.provider import ProviderError
from panhub.search.discover import DiscoverService
from panhub.search.http import SearchHttpClient, validate_http_url
from panhub.search.pansou import PanSouClient, PanSouSearchSource
from panhub.services import LifeEventWatcher, StrmSyncService
from panhub.core.asset_store import AssetStore

COOKIE = "UID=100000001_R2_1799999999; CID=cid-offline; SEID=seid-offline"


def _session(account_id: str = "acc1") -> AuthSession:
    return AuthSession(
        provider="p115",
        account_id=account_id,
        authenticated=True,
        credential=AuthCredential(provider="p115", account_id=account_id, cookie=COOKIE),
    )


def _p115_client(transport: MockTransport, **kwargs: Any) -> P115RateLimitedClient:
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


def _p115_provider(transport: MockTransport, **kwargs: Any) -> P115Provider:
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


# ---------------------------------------------------------------------------
# A. 115 路径解析与 STRM 同步
# ---------------------------------------------------------------------------
def test_p115_find_by_path_uses_getid_and_falls_back_to_root_walk():
    calls: list[dict[str, Any]] = []

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"url": url, "params": params})
        if url.endswith("/files/getid"):
            if params.get("path") == "/media-test":
                return {"state": True, "id": "cid-dir-1"}
            return {"state": False, "error": "not dir"}
        if url.endswith("/files/get_info"):
            return {"state": True, "data": {"cid": "cid-dir-1", "fn": "media-test", "is_dir": True}}
        if url.endswith("/files"):
            cid = str(params.get("cid"))
            if cid == "0":
                return {"state": True, "data": [
                    {"cid": "cid-movie", "fn": "movie", "is_dir": True},
                ]}
            if cid == "cid-movie":
                return {"state": True, "data": [
                    {"fid": "fid-file", "fn": "demo.mkv", "s": 10, "pc": "pc-demo"},
                ]}
        return {"state": True, "data": []}

    provider = _p115_provider(MockTransport(handler))
    session = _session()
    found = provider.find_by_path(session, "/media-test")
    assert found is not None and found.file_id == "cid-dir-1" and found.is_dir is True
    assert found.path == "/media-test"

    # getid 未命中的文件通过根逐级 files?cid= 兜底查找
    fallback = provider.find_by_path(session, "/movie/demo.mkv")
    assert fallback is not None
    assert fallback.file_id == "fid-file"
    assert fallback.name == "demo.mkv"
    assert fallback.is_dir is False
    assert not any("/files/find_by_path" in call["url"] for call in calls)
    assert any("/files/getid" in call["url"] for call in calls)


def test_strm_scan_mapping_records_error_when_root_unresolved_and_uses_remote_cid(tmp_path: Path):
    class NoRootProvider:
        provider_id = "p115"

        def __init__(self) -> None:
            self.list_calls: list[str] = []

        def find_by_path(self, session, path):
            return None

        def list_dir(self, session, dir_id, *, cursor=None, limit=200):
            self.list_calls.append(str(dir_id))
            from panhub.core import CloudFile, PageResult

            return PageResult(items=[CloudFile(
                provider="p115", file_id="f1", parent_id=str(dir_id), name="movie.mkv",
                is_dir=False, size=10, pickcode="pc1",
            )], next_cursor=None)

    provider = NoRootProvider()
    store = AssetStore(tmp_path / "assets.db")
    store.ensure_initialized()
    cfg = PanHubConfig(
        accounts=[{"id": "acc1", "provider": "p115", "auth": {"type": "cookie", "cookie": COOKIE}}],
        strm_mappings=[
            {"id": "bad", "account_id": "acc1", "provider": "p115",
             "remote_path": "/missing", "local_path": str(tmp_path / "bad"), "extensions": [".mkv"]},
            {"id": "good", "account_id": "acc1", "provider": "p115",
             "remote_path": "/configured", "cloud_cid": "cid-configured",
             "local_path": str(tmp_path / "good"), "extensions": [".mkv"]},
        ],
        gateway={"enabled": True, "public_base_url": "https://media.offline.test", "sign_secret": "s"},
    )
    session = _session()
    gateway = panhub_module.DirectLinkGateway(cfg.gateway)
    service = StrmSyncService(
        cfg, store=store, gateway=gateway,
        providers={("p115", "acc1"): provider},
        sessions={("p115", "acc1"): session},
    )
    summary = service.sync_full()
    assert summary["status"] != "succeeded"
    assert summary["failed"] >= 1
    assert any("/missing" in err for err in summary["errors"])
    assert summary["created"] == 1
    assert (tmp_path / "good" / "movie.strm").exists()
    assert "cid-configured" in provider.list_calls
    assert store.get_by_cloud_key("p115", "acc1", "f1") is not None
    store.close()


def test_strm_sync_warns_when_public_base_url_missing(tmp_path: Path):
    class OneFileProvider:
        provider_id = "p115"

        def find_by_path(self, session, path):
            return CloudFile(provider="p115", file_id="root", parent_id=None, name="r", is_dir=True)

        def list_dir(self, session, dir_id, *, cursor=None, limit=200):
            from panhub.core import PageResult
            return PageResult(items=[CloudFile(
                provider="p115", file_id="f1", parent_id=str(dir_id), name="movie.mkv",
                is_dir=False, size=10, pickcode="pc1",
            )], next_cursor=None)

    cfg = PanHubConfig(
        accounts=[{"id": "acc1", "provider": "p115", "auth": {"type": "cookie", "cookie": COOKIE}}],
        strm_mappings=[{"id": "m1", "account_id": "acc1", "provider": "p115",
                         "remote_path": "/media", "local_path": str(tmp_path / "strm")}],
        gateway={"enabled": True, "public_base_url": "", "sign_secret": "s"},
    )
    store = AssetStore(tmp_path / "a.db")
    store.ensure_initialized()
    service = StrmSyncService(
        cfg, store=store, gateway=panhub_module.DirectLinkGateway(cfg.gateway),
        providers={("p115", "acc1"): OneFileProvider()},
        sessions={("p115", "acc1"): _session()},
    )
    summary = service.sync_full()
    assert summary["warnings"]
    assert any("public_base_url" in warning for warning in summary["warnings"])
    store.close()


def test_models_cid_fields_persist_and_compat_alias():
    mapping = StrmMappingConfig.model_validate({
        "id": "m1", "account_id": "acc1", "remote_path": "/media", "local_path": "/strm",
        "cloud_cid": "cid-001",
    })
    assert mapping.remote_cid == "cid-001"
    assert mapping.model_dump()["remote_cid"] == "cid-001"
    transfer = TransferConfig(
        default_target_cid="c0", movie_target_cid="c1", tv_target_cid="c2",
    )
    dumped = transfer.model_dump()
    assert dumped["default_target_cid"] == "c0"
    assert dumped["movie_target_cid"] == "c1"
    assert dumped["tv_target_cid"] == "c2"


# ---------------------------------------------------------------------------
# B. 302 直链与流式代理
# ---------------------------------------------------------------------------
def test_p115_direct_link_android_endpoint_rsa_post_and_player_ua(monkeypatch):
    cookie_name = "a" * 32
    cookie_value = "b" * 32
    calls: list[dict[str, Any]] = []

    monkeypatch.setattr(
        "panhub.providers.p115.provider.rsa_encrypt",
        lambda data: b"ENCRYPTED_ANDROID_REQ",
    )
    monkeypatch.setattr(
        "panhub.providers.p115.provider.rsa_decrypt",
        lambda data: json.dumps(
            {"url": "https://cdn.offline.invalid/file", "file_name": "movie.mkv"}
        ).encode(),
    )

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"method": method, "url": url, "params": params, "data": data, "headers": headers})
        return TransportResponse(
            status_code=200,
            data={"state": True, "data": "ENCRYPTED_ANDROID_RESP"},
            headers={"set-cookie": f"{cookie_name}={cookie_value}; Path=/"},
        )

    provider = _p115_provider(MockTransport(handler))
    cloud = CloudFile(provider="p115", file_id="f1", parent_id=None, name="a.mkv",
                      is_dir=False, size=1024, pickcode="pc-small")
    link = provider.get_direct_link(_session(), cloud, user_agent="ExactUA/1.0")
    assert link.url == "https://cdn.offline.invalid/file"
    assert link.user_agent == "ExactUA/1.0"
    assert link.headers == {"User-Agent": "ExactUA/1.0"}
    assert link.cookies == {}
    assert link.requires_proxy is False
    assert calls and len(calls) == 1
    assert calls[0]["method"] == "POST"
    assert calls[0]["url"] == "https://proapi.115.com/android/2.0/ufile/download"
    assert calls[0]["data"] == {"data": "ENCRYPTED_ANDROID_REQ"}
    assert calls[0]["headers"]["User-Agent"] == "ExactUA/1.0"


def test_p115_direct_link_large_file_uses_rsa_post_and_rejects_decrypt_failure(monkeypatch):
    calls: list[dict[str, Any]] = []
    decrypt_ok = {"value": True}

    monkeypatch.setattr(
        "panhub.providers.p115.provider.rsa_encrypt",
        lambda data: b"ENCRYPTED_REQ",
    )

    def fake_decrypt(data):
        if not decrypt_ok["value"]:
            raise ValueError("bad cipher")
        return json.dumps({"url": "https://cdn.offline.invalid/large"}).encode()

    monkeypatch.setattr("panhub.providers.p115.provider.rsa_decrypt", fake_decrypt)

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"method": method, "params": params, "data": data, "headers": headers})
        return TransportResponse(
            status_code=200,
            data={"state": True, "data": "ENCRYPTED_RESP"},
            headers={"set-cookie": f"{'c' * 32}={'d' * 32}; Path=/"},
        )

    provider = _p115_provider(MockTransport(handler))
    cloud = CloudFile(provider="p115", file_id="f2", parent_id=None, name="big.mkv",
                      is_dir=False, size=300 * 1024 * 1024, pickcode="pc-large")
    link = provider.get_direct_link(_session(), cloud, user_agent="ExactUA/2.0")
    assert link.url == "https://cdn.offline.invalid/large"
    assert len(calls) == 1 and calls[0]["method"] == "POST"
    assert calls[0]["data"] == {"data": "ENCRYPTED_REQ"}
    assert link.requires_proxy is False
    assert link.cookies == {}
    assert link.headers == {"User-Agent": "ExactUA/2.0"}

    decrypt_ok["value"] = False
    with pytest.raises(ProviderError, match="解密校验失败"):
        provider.get_direct_link(_session(), cloud, user_agent="ExactUA/2.0")


def test_direct_link_proxy_headers_and_streaming_response(monkeypatch, tmp_path: Path):
    link = DirectLink(
        url="https://cdn.offline.invalid/file",
        user_agent="ExactUA/1.0",
        cookies={"sid": "cookie-value"},
        headers={"Referer": "https://115.invalid"},
        requires_proxy=True,
    )
    assert link_requires_stream_proxy(link) is True
    headers = build_upstream_headers(link, range_header="bytes=0-99",
                                     request_headers={"Accept": "*/*"})
    assert headers["User-Agent"] == "ExactUA/1.0"
    assert headers["Cookie"] == "sid=cookie-value"
    assert headers["Range"] == "bytes=0-99"
    assert headers["Referer"] == "https://115.invalid"

    class FakeStream:
        status_code = 206
        headers = {
            "content-type": "video/mp4",
            "content-range": "bytes 0-99/1000",
            "content-length": "100",
            "accept-ranges": "bytes",
        }

        def __init__(self):
            self.closed = False

        def iter_chunks(self):
            yield b"0123456789"

        def close(self):
            self.closed = True

    class FakeStreamingResponse:
        def __init__(self, content, status_code=200, headers=None, media_type=None):
            self.body_iterator = content
            self.status_code = status_code
            self.headers = headers or {}
            self.media_type = media_type
            self.body = b"".join(content)

    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [{"id": "acc1", "provider": "p115", "enabled": True,
                      "auth": {"type": "cookie", "cookie": COOKIE}}],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "gateway": {"enabled": True, "public_base_url": "https://media.offline.test",
                    "sign_secret": "s"},
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {"enabled": False},
    })
    try:
        fake_stream = FakeStream()
        captured: dict[str, Any] = {}

        class FakeRuntime:
            provider_id = "p115"

            def get_direct_link(self, session, file, *, user_agent=None):
                return link

        instance._providers[("p115", "acc1")] = FakeRuntime()
        instance._sessions[("p115", "acc1")] = _session()
        original_open = instance._gateway.open_stream

        def fake_open(link_obj, **kwargs):
            captured.update(kwargs)
            return fake_stream

        instance._gateway.open_stream = fake_open  # type: ignore[method-assign]
        monkeypatch.setattr(panhub_module, "StreamingResponse", FakeStreamingResponse)
        token = instance.api_issue_direct_link({"account_id": "acc1", "file_id": "f1"})["data"]["token"]
        refused = instance.api_direct_link(
            token,
            request=SimpleNamespace(method="GET", headers={"Range": "bytes=0-99", "Accept": "*/*"},
                                    client=SimpleNamespace(host="192.168.1.10")),
        )
        assert isinstance(refused, dict)
        assert refused["code"] == 5021
        assert "无法 302 直连" in refused["msg"]
        response = instance.api_direct_link(
            token,
            mode="proxy",
            request=SimpleNamespace(method="GET", headers={"Range": "bytes=0-99", "Accept": "*/*"},
                                    client=SimpleNamespace(host="192.168.1.10")),
        )
        assert isinstance(response, FakeStreamingResponse)
        assert response.status_code == 206
        assert response.headers["Content-Range"] == "bytes 0-99/1000"
        assert response.media_type == "video/mp4"
        assert response.body == b"0123456789"
        assert captured["range_header"] == "bytes=0-99"
        assert captured["request_headers"]["Accept"] == "*/*"

        # 显式要求纯 302 重定向仍返回重定向模式
        redirect = instance.api_direct_link(token, format="redirect")
        assert isinstance(redirect, dict)
        assert redirect["code"] == 5021
        assert instance._gateway.open_stream == fake_open
        instance._gateway.open_stream = original_open  # type: ignore[method-assign]
    finally:
        instance.stop_service()


def test_issue_direct_link_public_base_url_fallback_warning_and_anonymous_route(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [{"id": "acc1", "provider": "p115", "enabled": True,
                      "auth": {"type": "cookie", "cookie": COOKIE}}],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "gateway": {"enabled": True, "public_base_url": "", "sign_secret": "s"},
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {"enabled": False},
    })
    try:
        derived = instance.api_issue_direct_link(
            {"account_id": "acc1", "file_id": "f1"},
            request=SimpleNamespace(base_url="http://mp.local:3000/"),
        )
        assert derived["code"] == 0
        assert derived["data"]["url"].startswith("http://mp.local:3000/api/v1/plugin/PanHub/direct-link/")
        assert derived["data"]["relative_url"] is False
        assert derived["data"]["warnings"] == []

        fallback = instance.api_issue_direct_link({"account_id": "acc1", "file_id": "f1"})
        assert fallback["data"]["relative_url"] is True
        assert fallback["data"]["warnings"]
        assert fallback["data"]["url"].startswith("/api/v1/plugin/PanHub/direct-link/")

        routes = {(r["path"], tuple(r["methods"])): r for r in instance.get_api()}
        direct = routes[("/direct-link/{token}", ("GET",))]
        assert direct["allow_anonymous"] is True
        assert routes[("/mediawarp/config/preview", ("GET",))]["endpoint"] == instance.api_mediawarp_config_render
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# C. MediaWarp 真实 Schema / 启动参数 / 持久化
# ---------------------------------------------------------------------------
def test_mediawarp_renderer_real_schema_and_command_flag(tmp_path: Path):
    renderer = MediaWarpConfigRenderer({
        "listen_port": 18098,
        "overrides": {
            "MediaServer": {"Type": "Emby", "ADDR": "http://emby.offline.test:8096", "AUTH": "sekret"},
            "HTTPStrm": {"Enable": True, "TransCode": True, "FinalURL": True,
                         "PrefixList": ["/api/v1/plugin/PanHub/direct-link"]},
            "AlistStrm": {"Enable": False, "TransCode": False, "RawURL": False, "List": []},
        },
    })
    data = renderer.default_config()
    assert list(data.keys()) == [
        "Port", "MediaServer", "Logger", "Web", "ClientFilter",
        "HTTPStrm", "AlistStrm", "Subtitle",
    ]
    yaml_text = renderer.render()
    assert "Port: 18098" in yaml_text
    assert 'ADDR: "http://emby.offline.test:8096"' in yaml_text
    assert 'AUTH: "sekret"' in yaml_text
    assert "TransCode: true" in yaml_text
    assert "FinalURL: true" in yaml_text
    assert "sekret" not in renderer.render_preview()

    cfg_dir = tmp_path / "mw"
    cfg_dir.mkdir()
    binary = tmp_path / "MediaWarp"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    manager = MediaWarpManager({
        "enabled": True, "managed": False, "binary_path": str(binary), "config_dir": str(cfg_dir),
    })
    assert manager.apply_config(write_file=True)["written"] is True
    cmd = manager._build_command()
    assert cmd[0] == str(binary)
    assert cmd[1] == "-config"
    assert cmd[2].endswith("config.yaml")


def test_mediawarp_start_detects_immediate_exit_and_captures_stderr(tmp_path: Path):
    binary = tmp_path / "MediaWarp"
    binary.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)

    class DeadProcess:
        pid = 9999
        returncode = 1

        def __init__(self, cmd, cwd=None, **kwargs):
            self.cmd = cmd
            self.stderr = io.StringIO("panic: invalid config schema\n")

        def poll(self):
            return self.returncode

        def terminate(self):
            pass

        def kill(self):
            pass

    manager = MediaWarpManager(
        {"enabled": True, "managed": True, "binary_path": str(binary), "config_dir": str(tmp_path)},
        process_factory=lambda cmd, **kwargs: DeadProcess(cmd, **kwargs),
        auto_restart=False,
        startup_check_delay=0.05,
    )
    assert manager.start() is False
    status = manager.status()
    assert status["running"] is False
    assert "exited immediately" in (status["last_error"] or "")
    assert "invalid config schema" in (status["last_error"] or "")


def test_mediawarp_apply_api_syncs_overrides_and_persists(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("panhub.core.host_emby.list_host_emby_servers", lambda: [])
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {"enabled": False, "managed": False, "config_dir": str(tmp_path / "mw")},
        "media_refresh": {"enabled": False},
    })
    try:
        persisted: list[int] = []
        original_persist = instance._persist_config

        def counting_persist():
            persisted.append(1)
            return original_persist()

        monkeypatch.setattr(instance, "_persist_config", counting_persist)
        applied = instance.api_mediawarp_config_apply({
            "overrides": {"Web": {"VideoTogether": True}},
            "write_file": True,
        })
        assert applied["code"] == 0
        assert persisted
        assert instance._config.mediawarp.overrides.get("Web", {}).get("VideoTogether") is True
    finally:
        instance.stop_service()


def test_mediawarp_preserves_existing_real_config_on_migration(tmp_path: Path):
    cfg_dir = tmp_path / "mw"
    cfg_dir.mkdir()
    (cfg_dir / "config.yaml").write_text(
        "Port: 18098\nMediaServer:\n  Type: Emby\n  ADDR: http://existing:8096\n  AUTH: old-key\n"
        "ClientFilter:\n  Enable: true\n  Mode: WhiteList\n  ClientList:\n    - Infuse\n",
        encoding="utf-8",
    )
    manager = MediaWarpManager({
        "enabled": True, "managed": False, "config_dir": str(cfg_dir),
        "overrides": {"HTTPStrm": {"Enable": True}},
    })
    text = manager.render_config(mask_sensitive=True)
    assert "Port: 18098" in text
    assert 'ADDR: "http://existing:8096"' in text
    assert 'Mode: "WhiteList"' in text
    assert 'AUTH: "***"' in text


# ---------------------------------------------------------------------------
# D. PanSou / 宿主 Emby 私网策略
# ---------------------------------------------------------------------------
def test_pansou_allows_private_and_loopback_but_rejects_metadata():
    assert validate_http_url("http://192.168.1.20:8888", allow_private=True) == "http://192.168.1.20:8888"
    assert validate_http_url("http://127.0.0.1:8888", allow_private=True) == "http://127.0.0.1:8888"
    for bad in ("http://169.254.169.254/latest/meta-data", "http://[fe80::1]/x",
                "file:///etc/passwd", "ftp://pansou.example.com/x"):
        with pytest.raises(ValueError):
            validate_http_url(bad, allow_private=True)

    cfg = {"search": {"pansou_enabled": True, "pansou_url": "http://192.168.1.20:8888"}}
    source = PanSouSearchSource(cfg, http=SimpleNamespace(request_json=lambda *a, **k: {}))
    assert source.is_configured() is True
    source_loop = PanSouSearchSource(
        {"search": {"pansou_enabled": True, "pansou_url": "http://127.0.0.1:8888"}},
        http=SimpleNamespace(request_json=lambda *a, **k: {}),
    )
    assert source_loop.is_configured() is True
    source_bad = PanSouSearchSource(
        {"search": {"pansou_enabled": True, "pansou_url": "http://169.254.169.254:8888"}},
        http=SimpleNamespace(request_json=lambda *a, **k: {}),
    )
    assert source_bad.is_configured() is False


def test_media_refresh_test_allows_private_emby_but_rejects_metadata(monkeypatch):
    instance = PanHub()
    from panhub.core.models import MediaRefreshConfig
    instance._config = PanHubConfig(
        media_refresh=MediaRefreshConfig(enabled=True, server_type="emby",
                                         webhook_url="http://192.168.1.30:8096")
    )
    called: list[str] = []

    class _Resp:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=None):
        called.append(request.full_url)
        return _Resp()

    monkeypatch.setattr(panhub_module.urllib.request, "urlopen", fake_urlopen)
    ok = instance.api_test_media_refresh({"server_type": "emby", "webhook_url": "http://192.168.1.30:8096"})
    assert ok["code"] == 0 and called
    rejected = instance.api_test_media_refresh(
        {"server_type": "emby", "webhook_url": "http://169.254.169.254/latest"}
    )
    assert rejected["code"] == 4006
    webhook_private = instance.api_test_media_refresh(
        {"server_type": "webhook", "webhook_url": "http://192.168.1.30:9000"}
    )
    assert webhook_private["code"] == 4006


# ---------------------------------------------------------------------------
# E. 签到数字 UID / 账号信息 / behavior/detail / 分享转存
# ---------------------------------------------------------------------------
def test_checkin_uses_numeric_uid_prefix_for_token():
    from panhub.providers.p115.checkin import P115CheckinService

    calls: list[dict[str, Any]] = []

    class FakeClient:
        cookie = "UID=123456789_R2_1799999999; CID=cid; SEID=seid"

        def call(self, endpoint, **kwargs):
            calls.append({"endpoint": endpoint, "kwargs": kwargs})
            if kwargs.get("method", "GET") == "GET":
                return {"state": True, "data": {"is_sign_today": 0, "continuous_day": 1}}
            return {"state": True, "data": {"points_num": 1}}

    session = AuthSession(
        provider="p115", account_id="acc1", authenticated=True, user_id="123456789_R2_999",
        credential=AuthCredential(provider="p115", account_id="acc1", cookie=FakeClient.cookie),
    )
    # 固定 time.time 用于校验 token 原文
    import panhub.providers.p115.checkin as checkin_mod
    original_time = checkin_mod.time.time
    checkin_mod.time.time = lambda: 1700000000
    try:
        result = P115CheckinService().perform_checkin(
            "acc1", client=FakeClient(), session=session, today="2026-01-01", notify=False,
        )
    finally:
        checkin_mod.time.time = original_time
    assert result.success is True
    post_call = [c for c in calls if c["kwargs"].get("method") == "POST"][0]
    expected = hashlib.sha1(b"123456789-Points_Sign@#115-1700000000").hexdigest()
    assert post_call["kwargs"]["data"]["token"] == expected
    assert post_call["kwargs"]["data"]["token_time"] == 1700000000


def test_account_info_uses_nav_and_home_fallback_for_nickname_vip():
    calls: list[str] = []

    class FakeClient:
        cookie = COOKIE

        def call(self, endpoint, **kwargs):
            calls.append(endpoint)
            if endpoint == "?ct=ajax&ac=nav":
                return {"state": True, "data": {"user_id": "123456789", "user_name": "导航昵称", "vip_level": 2}}
            if endpoint == "api/1.0/web/1.0/user/user_info":
                assert kwargs["params"]["uid"] in {"123456789", "555"}
                return {"state": True, "data": {"nickname": "home昵称", "is_vip": 1}}
            if endpoint == "files/index_info":
                return {"state": True, "data": {"space_info": {
                    "all_total": {"size": 1000}, "all_use": {"size": 200},
                }}}
            return {"state": True, "data": {}}

    provider = P115Provider(account_id="acc1", client=FakeClient())
    info = provider.get_account_info(_session())
    assert info.nickname == "导航昵称"
    assert info.vip is True
    assert info.uid == "123456789"
    assert info.space_used == 200 and info.space_total == 1000
    assert "?ct=ajax&ac=nav" in calls

    # nav 未返回昵称时 home 兜底
    class NoNavNickClient(FakeClient):
        def call(self, endpoint, **kwargs):
            if endpoint == "?ct=ajax&ac=nav":
                return {"state": True, "data": {"uid": "555"}}
            if endpoint == "files/index_info":
                return {"state": True, "data": {}}
            return super().call(endpoint, **kwargs)

    info2 = P115Provider(account_id="acc1", client=NoNavNickClient()).get_account_info(_session())
    assert info2.nickname == "home昵称"
    assert info2.vip is True


def test_list_changes_behavior_detail_mapping_and_offset_pagination():
    calls: list[dict[str, Any]] = []

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"url": url, "params": params})
        offset = int((params or {}).get("offset") or 0)
        if offset == 0:
            return {"state": True, "data": {"count": 4, "next_page": True, "list": [
                {"id": "e1", "type": 14, "file_id": "f1", "file_name": "a.mkv", "file_size": 10,
                 "update_time": 2000, "parent_id": "p1"},
                {"id": "e2", "type": 22, "file_id": "f2", "file_name": "b.mkv", "create_time": 1900},
            ]}}
        return {"state": True, "data": {"count": 4, "next_page": False, "list": [
            {"id": "e3", "type": 24, "file_id": "f3", "file_name": "c.mkv", "update_time": 1800},
            {"id": "e4", "type": 20, "file_id": "f4", "file_name": "d", "update_time": 1700},
        ]}}

    provider = _p115_provider(MockTransport(handler))
    page1 = provider.list_changes(_session(), since=1500)
    assert [e.event_type for e in page1.items] == ["create", "delete"]
    assert page1.has_more is True
    assert page1.next_cursor == "off:2:1500:2000"
    assert page1.latest_time == 2000
    assert calls[0]["url"].endswith("/behavior/detail")
    assert calls[0]["params"]["offset"] == 0

    page2 = provider.list_changes(_session(), since=page1.latest_time, cursor=page1.next_cursor)
    assert [e.event_type for e in page2.items] == ["rename", "rename"]
    assert page2.has_more is False
    assert calls[1]["params"]["offset"] == 2
    assert page2.next_cursor == "2000"
    # since 过滤掉更早事件
    filtered_page = provider.list_changes(_session(), since=1950, cursor=None)
    assert [e.file_id for e in filtered_page.items] == ["f1"]
    assert filtered_page.has_more is False
    old_page = provider.list_changes(_session(), since=2100, cursor=None)
    assert old_page.items == []
    assert old_page.has_more is False


def test_share_snapshot_nested_title_fc_dir_and_oom_retry():
    snap_payload = {
        "state": True,
        "data": {
            "shareinfo": {"share_title": "嵌套标题影片"},
            "list": [
                {"cid": "f1", "n": "movie.mkv", "s": 100, "fc": 2},
                {"cid": "d1", "n": "extras", "s": 0, "fc": 1},
            ],
        },
    }
    attempts = {"n": 0}

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        if url.endswith("/share/snap"):
            return snap_payload
        if url.endswith("/share/receive"):
            attempts["n"] += 1
            if attempts["n"] < 3:
                return {"state": True, "code": 0, "data": None, "message": "OOM command not allowed when used memory > 'maxmemory'"}
            return {"state": True, "data": {"file_id": data["file_id"], "file_name": "movie.mkv", "size": 100}}
        return {"state": True, "data": {}}

    client = _p115_client(MockTransport(handler))
    service = P115ShareService(client, receive_retries=2, receive_backoff=0.01, sleep=lambda _d: None)
    snap = service.snapshot("swabc", "pw")
    assert snap.title == "嵌套标题影片"
    assert snap.files[0]["is_dir"] is False
    assert snap.files[1]["is_dir"] is True
    # 首次 OOM 失败会抛出；重试逻辑在 receive 中
    # 构造一个 OOM 两次后成功的上游：当前 handler 前两次返回 state True 但 data None -> 会成功空文件
    # 改为 state False + OOM 消息验证重试
    attempts["n"] = 0

    def oom_handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        attempts["n"] += 1
        if attempts["n"] < 3:
            return {"state": False, "message": "OOM command not allowed when used memory > 'maxmemory'"}
        return {"state": True, "data": {"file_id": "f1", "file_name": "movie.mkv", "size": 100}}

    service2 = P115ShareService(
        _p115_client(MockTransport(oom_handler)),
        receive_retries=2, receive_backoff=0.01, sleep=lambda _d: None,
    )
    files = service2.receive("swabc", "pw", ["f1"], "target-1")
    assert attempts["n"] == 3
    assert [f.file_id for f in files] == ["f1"]

    # 持续 OOM 时错误信息清晰且有限重试
    attempts["n"] = 0

    def always_oom(method, url, **kwargs):
        attempts["n"] += 1
        return {"state": False, "message": "OOM command not allowed when used memory > 'maxmemory'"}

    service3 = P115ShareService(
        _p115_client(MockTransport(always_oom)),
        receive_retries=2, receive_backoff=0.01, sleep=lambda _d: None,
    )
    with pytest.raises(Exception) as exc_info:
        service3.receive("swabc", "pw", ["f1"], "target-1")
    assert attempts["n"] == 3
    assert "已重试" in str(exc_info.value) and "请稍后重试" in str(exc_info.value)


# ---------------------------------------------------------------------------
# E3. life_events 过滤与错误截断
# ---------------------------------------------------------------------------
def test_life_event_watcher_filters_watch_events_and_clips_errors(tmp_path: Path):
    handled: list[str] = []

    class FakeSync:
        def apply_event(self, provider, account_id, event):
            handled.append(str(event.event_type))
            return {"status": "ok"}

    def fetcher():
        from panhub.core import ChangeEvent
        return [
            ChangeEvent(provider="p115", account_id="acc1", event_type="create",
                        file_id="f1", event_id="e1"),
            ChangeEvent(provider="p115", account_id="acc1", event_type="delete",
                        file_id="f2", event_id="e2"),
        ]

    watcher = LifeEventWatcher(
        {"enabled": True, "watch_events": ["create"]},
        strm_sync=FakeSync(),
        event_fetcher=fetcher,
        accounts=[("p115", "acc1")],
        logger=SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None,
                               debug=lambda *a, **k: None, error=lambda *a, **k: None),
    )
    result = watcher.poll_once()
    assert handled == ["create"]
    assert result["filtered"] == 1
    assert result["processed"] == 1
    direct = watcher.handle_event({"provider": "p115", "account_id": "acc1",
                                   "event_type": "delete", "event_id": "e3"})
    assert direct["status"] == "filtered"
    assert handled == ["create"]

    # 超长 HTML 报错截断
    html_error = "<html><body>" + ("<div>server error</div>" * 500) + "</body></html>"

    def broken_fetcher():
        raise RuntimeError(html_error)

    watcher2 = LifeEventWatcher(
        {"enabled": True, "watch_events": ["create"]},
        strm_sync=FakeSync(),
        event_fetcher=broken_fetcher,
        accounts=[("p115", "acc1")],
        logger=SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None,
                               debug=lambda *a, **k: None, error=lambda *a, **k: None),
    )
    watcher2.poll_once()
    last_error = watcher2.status()["last_error"] or ""
    assert "server error" in last_error
    assert "<div>" not in last_error
    assert len(last_error) < 320


# ---------------------------------------------------------------------------
# F. 豆瓣 rexxar 与 TMDB 分页/筛选
# ---------------------------------------------------------------------------
class _DiscoverHttp:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    def get_json(self, url, *, params=None, headers=None, allowed_domains=None, **kwargs):
        self.calls.append({"url": url, "params": dict(params or {})})
        return self.handler(url, dict(params or {}))


def test_douban_rexxar_object_tags_filter_backtrack_and_degraded():
    all_entries = [
        {"id": "p1", "title": "片单卡片", "type": "playlist", "card": "playlist"},
        {"id": "p2", "title": "榜单卡片", "type": "chart", "card": "chart"},
        {"id": "m1", "title": "科幻一", "type": "movie", "card": "subject",
         "year": "2024", "rating": {"value": 8.8},
         "tags": [{"name": "美国 科幻 超级英雄"}], "card_subtitle": "2024 / 美国 / 科幻"},
        {"id": "m2", "title": "不匹配地区", "type": "movie", "card": "subject",
         "year": "2024", "rating": {"value": 8.5},
         "tags": [{"name": "日本 剧情"}], "card_subtitle": "2024 / 日本 / 剧情"},
        {"id": "m3", "title": "科幻二", "type": "movie", "card": "subject",
         "year": "2024", "rating": {"value": 8.2},
         "tags": [{"name": "美国 科幻"}], "card_subtitle": "2024 / 美国 / 科幻"},
        {"id": "m4", "title": "科幻三", "type": "movie", "card": "subject",
         "year": "2024", "rating": {"value": 8.1},
         "tags": [{"name": "美国 科幻"}], "card_subtitle": "2024 / 美国 / 科幻"},
    ]

    def handler(url, params):
        if "/j/new_search_subjects" in url:
            raise RuntimeError("primary blocked")
        if "/recommend" in url:
            start = int(params.get("start") or 0)
            count = int(params.get("count") or 20)
            return {"total": 500, "items": all_entries[start:start + count]}
        raise AssertionError(url)

    http = _DiscoverHttp(handler)
    service = DiscoverService({}, http=http, host_settings=None, cache_ttl=0)
    result = service.query(
        source="douban", media_type="movie", region="US", year="2024",
        min_rating=8.0, genre="科幻", sort="rating", page=1, page_size=2,
    )
    assert result["degraded"] is True
    assert [item["douban_id"] for item in result["items"]] == ["m1", "m3"]
    assert result["items"][0]["genres"] == ["美国 科幻 超级英雄"]
    assert all(not str(item["genres"]).startswith("[{'") for item in result["items"])
    assert result["has_more"] is True
    assert result["total"] >= 3
    rexxar_calls = [call for call in http.calls if "/recommend" in call["url"]]
    assert rexxar_calls[0]["params"]["tags"] == "科幻,美国,2024"
    # 前几页过滤后不足 2 条，必须持续回溯拉取直到凑满 page_size=2
    assert len(rexxar_calls) >= 3
    assert [c["params"]["start"] for c in rexxar_calls[:3]] == [0, 2, 4]

    # 页码连续且跨页去重
    page2 = service.query(
        source="douban", media_type="movie", region="US", year="2024",
        min_rating=8.0, genre="科幻", sort="rating", page=2, page_size=2,
    )
    assert [item["douban_id"] for item in page2["items"]] == ["m4"]
    assert page2["has_more"] is False
    assert page2["total"] == 3


def test_tmdb_arbitrary_page_size_contiguous_pagination_region_and_vote_count():
    total_items = 100
    all_items = [
        {
            "id": i,
            "title": f"Movie {i}",
            "release_date": f"{2024 - (i % 5):04d}-01-01",
            "vote_average": 8.0,
            "vote_count": 100,
            "poster_path": f"/p{i}.jpg",
            "genre_ids": [878],
            # 一半条目缺少 origin_country，验证 production_countries 兜底
            **({"origin_country": ["JP"]} if i % 2 == 0 else {"production_countries": [{"iso_3166_1": "US"}]}),
        }
        for i in range(total_items)
    ]

    def handler(url, params):
        page = int(params.get("page") or 1)
        start = (page - 1) * 20
        return {
            "page": page,
            "total_pages": 5,
            "total_results": total_items,
            "results": all_items[start:start + 20],
        }

    http = _DiscoverHttp(handler)
    host = SimpleNamespace(TMDB_API_KEY="offline-tmdb-key")
    service = DiscoverService({}, http=http, host_settings=host, cache_ttl=0)
    pages = [
        service.query(source="tmdb", media_type="movie", page=p, page_size=30,
                      min_rating=7.0, sort="hot")
        for p in (1, 2, 3)
    ]
    assert [[item["id"] for item in page["items"]] for page in pages] == [
        [str(i) for i in range(0, 30)],
        [str(i) for i in range(30, 60)],
        [str(i) for i in range(60, 90)],
    ]
    assert len({item["id"] for page in pages for item in page["items"]}) == 90
    assert pages[0]["has_more"] is True and pages[2]["has_more"] is True
    # min_rating>0 时附带可信投票数阈值
    assert all(call["params"].get("vote_count.gte") == 50 for call in http.calls)
    # 电影 region 兜底
    first_item = pages[0]["items"][0]
    second_item = pages[0]["items"][1]
    assert first_item["region"] == "JP"
    assert second_item["region"] == "US"
    # page_size=30 第 1 页需拉取 TMDB 第 1、2 页
    movie_calls = [c["params"]["page"] for c in http.calls if "page=1" not in c["url"]]
    assert 1 in movie_calls and 2 in movie_calls
    # page_size 上限 48；默认 30
    clamped = service.query(source="tmdb", media_type="movie", page=1, page_size=200)
    assert clamped["page_size"] == 48
    default_result = service.query(source="tmdb", media_type="movie", page=4)
    assert default_result["page_size"] == 30


def test_tmdb_eu_origin_country_format_and_region_fallback_language():
    captured: list[dict[str, Any]] = []

    def handler(url, params):
        captured.append(dict(params))
        return {"page": 1, "total_pages": 1, "total_results": 1, "results": [{
            "id": 9, "title": "欧洲片", "release_date": "2024-01-01",
            "vote_average": 7.5, "poster_path": "/e.jpg",
            "original_language": "fr", "genre_ids": [],
        }]}

    host = SimpleNamespace(TMDB_API_KEY="offline-tmdb-key")
    service = DiscoverService({}, http=_DiscoverHttp(handler), host_settings=host, cache_ttl=0)
    result = service.query(
        source="tmdb", media_type="movie", region="EU", min_rating=6.0,
        sort="rating", page=1, page_size=20,
    )
    assert captured[0]["with_origin_country"] == "GB,FR,DE,IT,ES"
    assert captured[0]["vote_count.gte"] == 50
    assert result["items"][0]["region"] == "FR"


# ---------------------------------------------------------------------------
# G. 独立订阅 status 服务端过滤
# ---------------------------------------------------------------------------
def test_subscription_status_filter_api_total_and_pagination(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {"enabled": False},
        "search": {"pansou_enabled": False, "tg_enabled": False},
    })
    try:
        for idx, status in enumerate(("active", "active", "paused", "completed")):
            created = instance.api_create_subscription({
                "title": f"订阅{idx}", "media_type": "movie", "year": 2024,
                "status": status, "provider": "p115",
            })
            assert created["code"] == 0, created
        active = instance.api_list_subscriptions(status="active", page=1, page_size=1)
        assert active["code"] == 0
        assert active["data"]["total"] == 2
        assert len(active["data"]["items"]) == 1
        assert active["data"]["items"][0]["status"] == "active"
        active_p2 = instance.api_list_subscriptions(status="active", page=2, page_size=1)
        assert len(active_p2["data"]["items"]) == 1
        assert active_p2["data"]["items"][0]["id"] != active["data"]["items"][0]["id"]
        paused = instance.api_list_subscriptions(status="paused")
        assert paused["data"]["total"] == 1
        completed = instance.api_list_subscriptions(status="completed")
        assert completed["data"]["total"] == 1
        all_subs = instance.api_list_subscriptions()
        assert all_subs["data"]["total"] == 4
        invalid = instance.api_list_subscriptions(status="bogus")
        assert invalid["code"] != 0
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# v0.5.0 终审跟进回归：H1/H2/M1-M8/L1/L3
# ---------------------------------------------------------------------------
def test_h1_get_config_masks_mediawarp_media_server_auth_and_nested_password(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("panhub.core.host_emby.list_host_emby_servers", lambda: [])
    real_auth = "real-media-server-auth-key"
    real_password = "real-alist-password-value"
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {"enabled": False, "managed": False, "config_dir": str(tmp_path / "mw")},
        "media_refresh": {"enabled": False},
    })
    try:
        applied = instance.api_mediawarp_config_apply({
            "overrides": {
                "MediaServer": {"Type": "Emby", "ADDR": "http://emby.offline.test:8096", "AUTH": real_auth},
                "AlistStrm": {
                    "Enable": True,
                    "List": [{"ADDR": "http://alist.offline.test:5244", "Password": real_password}],
                },
            },
            "write_file": True,
        })
        assert applied["code"] == 0, applied
        public = instance.api_get_config()["data"]
        overrides = public["config"]["mediawarp"]["overrides"]
        assert overrides["MediaServer"]["AUTH"] == "***"
        assert overrides["AlistStrm"]["List"][0]["Password"] == "***"
        text = json.dumps(public, ensure_ascii=False)
        assert real_auth not in text
        assert real_password not in text

        # 脱敏后回传保存必须保留真实密钥
        saved = instance.api_save_config({"config": public["config"]})
        assert saved["code"] == 0, saved
        saved_overrides = instance._config.mediawarp.overrides
        assert saved_overrides["MediaServer"]["AUTH"] == real_auth
        assert saved_overrides["AlistStrm"]["List"][0]["Password"] == real_password
        public2 = instance.api_get_config()["data"]
        assert real_auth not in json.dumps(public2, ensure_ascii=False)
        assert real_password not in json.dumps(public2, ensure_ascii=False)
    finally:
        instance.stop_service()


def test_h2_115_direct_link_error_is_explicit_without_silent_fallback(monkeypatch):
    calls: list[dict[str, Any]] = []

    monkeypatch.setattr(
        "panhub.providers.p115.provider.rsa_encrypt",
        lambda data: b"ENCRYPTED_LIMIT_REQ",
    )

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"method": method, "url": url, "data": data})
        return {
            "state": False,
            "errno": 50028,
            "error": "文件大小超出限制",
        }

    provider = _p115_provider(MockTransport(handler))
    cloud = CloudFile(provider="p115", file_id="f-big", parent_id=None, name="big.mkv",
                      is_dir=False, size=None, pickcode="pc-big")
    with pytest.raises(ProviderError, match="115 直链接口失败"):
        provider.get_direct_link(_session(), cloud, user_agent="ExactUA/3.0")
    assert len(calls) == 1 and calls[0]["method"] == "POST"
    assert calls[0]["url"] == "https://proapi.115.com/android/2.0/ufile/download"


def test_m1_find_by_path_fallback_reports_direct_parent_id():
    calls: list[dict[str, Any]] = []

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"url": url, "params": params})
        if url.endswith("/files/getid"):
            return {"state": False, "error": "not dir"}
        if url.endswith("/files"):
            cid = str(params.get("cid"))
            if cid == "0":
                return {"state": True, "data": [{"cid": "cid-a", "fn": "a", "is_dir": True}]}
            if cid == "cid-a":
                return {"state": True, "data": [{"cid": "cid-b", "fn": "b", "is_dir": True}]}
            if cid == "cid-b":
                return {"state": True, "data": [{"fid": "fid-c", "fn": "c.mkv", "s": 1, "pc": "pcc"}]}
        return {"state": True, "data": []}

    provider = _p115_provider(MockTransport(handler))
    found = provider.find_by_path(_session(), "/a/b/c.mkv")
    assert found is not None and found.file_id == "fid-c"
    assert found.parent_id == "cid-b"
    directory = provider.find_by_path(_session(), "/a/b")
    assert directory is not None and directory.file_id == "cid-b"
    assert directory.parent_id == "cid-a"
    assert not any("/files/find_by_path" in call["url"] for call in calls)


def test_m2_behavior_watermark_preserved_across_pages_and_resume():
    calls: list[dict[str, Any]] = []

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"params": dict(params or {})})
        if url.endswith("/behavior/detail"):
            offset = int((params or {}).get("offset") or 0)
            if offset == 0:
                return {"state": True, "data": {"count": 6, "next_page": True, "list": [
                    {"id": "e1", "type": 14, "file_id": "f1", "file_name": "a", "update_time": 2000},
                    {"id": "e2", "type": 23, "file_id": "f2", "file_name": "b", "update_time": 1960},
                ]}}
            if offset == 2:
                return {"state": True, "data": {"count": 6, "next_page": True, "list": [
                    {"id": "e3", "type": 18, "file_id": "f3", "file_name": "c", "update_time": 1980},
                    {"id": "e4", "type": 24, "file_id": "f4", "file_name": "d", "update_time": 1960},
                ]}}
            return {"state": True, "data": {"count": 6, "next_page": False, "list": [
                {"id": "e5", "type": 20, "file_id": "f5", "file_name": "e", "update_time": 1800},
            ]}}
        return {"state": True, "data": {}}

    provider = _p115_provider(MockTransport(handler))
    page1 = provider.list_changes(_session(), since=1950, cursor=None)
    assert [e.file_id for e in page1.items] == ["f1", "f2"]
    assert page1.has_more is True
    assert page1.next_cursor == "off:2:1950:2000"
    assert page1.latest_time == 2000

    # 模拟 strm_sync 传入更新后的 since=2000，但游标绑定原始水位 1950：
    # 第二页 1980/1960 仍应返回，不能被 since=2000 误过滤
    page2 = provider.list_changes(_session(), since=2000, cursor=page1.next_cursor)
    assert [e.file_id for e in page2.items] == ["f3", "f4"]
    assert page2.next_cursor == "off:4:1950:2000"
    assert page2.latest_time == 2000

    # 继续分页：早于原始水位 1950 的事件 1800 必须被过滤且不得重放
    page3 = provider.list_changes(_session(), since=2000, cursor=page2.next_cursor)
    assert page3.items == []
    assert page3.next_cursor == "2000"
    assert page3.has_more is False

    # 中断恢复：直接使用携带水位的游标，不重放早于水位事件
    resumed = provider.list_changes(_session(), since=None, cursor="off:2:1950:2000")
    assert [e.file_id for e in resumed.items] == ["f3", "f4"]
    assert all((e.occurred_at or 0) >= 1950 for e in resumed.items)


def test_m2_strm_sync_preserves_original_since_and_persists_watermark_after_all_pages(tmp_path: Path):
    from panhub.core import ChangeEvent, ChangePage

    class MultiPageProvider:
        provider_id = "p115"

        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []
            self.pages = [
                ChangePage(
                    items=[ChangeEvent(provider="p115", account_id="acc1", event_type="create",
                                       file_id="f1", name="one.mkv", remote_path="/media/one.mkv",
                                       size=10, occurred_at=2000, event_id="e1")],
                    next_cursor="off:2:1950:2000", has_more=True, latest_time=2000,
                ),
                ChangePage(
                    items=[ChangeEvent(provider="p115", account_id="acc1", event_type="create",
                                       file_id="f2", name="two.mkv", remote_path="/media/two.mkv",
                                       size=10, occurred_at=1970, event_id="e2")],
                    next_cursor="2000", has_more=False, latest_time=2000,
                ),
            ]

        def find_by_path(self, session, path):
            return CloudFile(provider="p115", file_id="root", parent_id=None, name="r", is_dir=True)

        def list_changes(self, session, *, since=None, cursor=None):
            self.calls.append({"since": since, "cursor": cursor})
            return self.pages.pop(0)

    provider = MultiPageProvider()
    root = tmp_path / "strm"
    cfg = PanHubConfig(
        accounts=[{"id": "acc1", "provider": "p115", "auth": {"type": "cookie", "cookie": COOKIE}}],
        strm_mappings=[{"id": "m1", "account_id": "acc1", "provider": "p115",
                         "remote_path": "/media", "local_path": str(root)}],
        gateway={"enabled": True, "public_base_url": "https://media.offline.test", "sign_secret": "s"},
    )
    store = AssetStore(tmp_path / "a.db")
    store.ensure_initialized()
    store.set_sync_cursor("p115", "acc1", "1950")
    service = StrmSyncService(
        cfg, store=store, gateway=panhub_module.DirectLinkGateway(cfg.gateway),
        providers={("p115", "acc1"): provider},
        sessions={("p115", "acc1"): _session()},
    )
    summary = service.sync_incremental()
    assert summary["status"] == "succeeded"
    assert len(summary["errors"]) == 0
    assert provider.calls[0]["since"] == 1950
    assert provider.calls[1]["since"] == 1950
    assert provider.calls[1]["cursor"] == "off:2:1950:2000"
    assert store.get_sync_cursor("p115", "acc1") == "2000"
    assert (root / "one.strm").exists() and (root / "two.strm").exists()
    store.close()


def test_m3_share_receive_retries_transient_provider_error_and_continues_batch():
    attempts: list[str] = []

    class FlakyClient:
        def call(self, endpoint, *, data=None, **kwargs):
            file_id = (data or {}).get("file_id")
            attempts.append(str(file_id))
            if file_id == "f1" and attempts.count("f1") < 3:
                raise ProviderError("115 网络请求失败: ReadTimeout: timed out")
            return {"state": True, "data": {"file_id": file_id, "file_name": f"{file_id}.mkv", "size": 1}}

    service = P115ShareService(
        FlakyClient(), receive_retries=2, receive_backoff=0.01, sleep=lambda _d: None,
    )
    files = service.receive("swabc", "pw", ["f1", "f2"], "target-1")
    assert [f.file_id for f in files] == ["f1", "f2"]
    assert attempts.count("f1") == 3
    assert service.last_errors == []

    # 持续超时：有限重试后记录单文件失败并继续后续文件，不提前中断整批
    attempts2: list[str] = []

    class TimeoutClient:
        def call(self, endpoint, *, data=None, **kwargs):
            file_id = (data or {}).get("file_id")
            attempts2.append(str(file_id))
            if file_id == "bad":
                raise ProviderError("115 网络请求失败: timed out")
            return {"state": True, "data": {"file_id": file_id, "file_name": "ok.mkv", "size": 1}}

    service2 = P115ShareService(
        TimeoutClient(), receive_retries=2, receive_backoff=0.01, sleep=lambda _d: None,
    )
    files2 = service2.receive("swabc", "pw", ["bad", "good"], "target-1")
    assert [f.file_id for f in files2] == ["good"]
    assert attempts2.count("bad") == 3
    assert len(service2.last_errors) == 1
    assert "已重试" in service2.last_errors[0]["message"] and "请稍后重试" in service2.last_errors[0]["message"]


def test_m4_migration_existing_port_drives_listen_port_and_probe_url(tmp_path: Path):
    cfg_dir = tmp_path / "mw"
    cfg_dir.mkdir()
    (cfg_dir / "config.yaml").write_text(
        "Port: 18098\nMediaServer:\n  Type: Emby\n  ADDR: http://existing:8096\n  AUTH: old-key\n",
        encoding="utf-8",
    )
    probed: list[str] = []

    def probe(url: str, timeout: float | None = None) -> bool:
        probed.append(url)
        return True

    manager = MediaWarpManager(
        {"enabled": True, "managed": False, "config_dir": str(cfg_dir)},
        http_probe=probe,
        auto_restart=False,
    )
    assert manager._listen_port() == 18098
    assert manager.base_url == "http://127.0.0.1:18098"
    assert manager._probe_url() == "http://127.0.0.1:18098/"
    assert manager.health_check() is True
    assert probed == ["http://127.0.0.1:18098/"]


def test_m5_real_popen_stderr_drained_and_process_not_blocked(tmp_path: Path):
    import os as _os

    binary = tmp_path / "MediaWarp"
    marker = tmp_path / "script_done"
    binary.write_text(
        "#!/bin/sh\n"
        "i=0\n"
        "while [ $i -lt 2500 ]; do echo 'warn: noisy mediawarp stderr output line' >&2; i=$((i+1)); done\n"
        f"echo done > {marker}\n"
        "sleep 5\n",
        encoding="utf-8",
    )
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    manager = MediaWarpManager(
        {"enabled": True, "managed": True, "binary_path": str(binary), "config_dir": str(tmp_path)},
        auto_restart=False,
        startup_check_delay=0.05,
        stop_timeout=0.3,
    )
    try:
        assert manager.start() is True
        deadline = time.time() + 2.0
        while time.time() < deadline and not marker.exists():
            time.sleep(0.02)
        assert marker.exists(), "stderr 管道未被消费，子进程写入被阻塞"
        assert manager.status()["running"] is True
    finally:
        manager.stop()


def test_m5_watchdog_verifies_startup_and_backs_off_on_immediate_exit(tmp_path: Path):
    binary = tmp_path / "MediaWarp"
    binary.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)

    class Process:
        def __init__(self, alive: bool):
            self.returncode = None if alive else 1
            self.stderr = io.StringIO("fatal: immediate exit" if not alive else "")
            self.pid = 8000
            self.terminated = False

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = 0

        def kill(self):
            self.returncode = -9

    spawned: list[Process] = []

    def factory(cmd, cwd=None, **kwargs):
        proc = Process(alive=not spawned)
        spawned.append(proc)
        return proc

    manager = MediaWarpManager(
        {"enabled": True, "managed": True, "binary_path": str(binary), "config_dir": str(tmp_path)},
        process_factory=factory,
        auto_restart=True,
        startup_check_delay=0.02,
        watchdog_interval=0.02,
        restart_backoff_base=0.08,
        restart_backoff_max=0.4,
        stop_timeout=0.1,
    )
    try:
        assert manager.start() is True
        assert len(spawned) == 1
        spawned[0].returncode = 1  # 常驻进程异常退出
        time.sleep(0.3)
        # 退避生效：0.3s 内不会每个 tick（20ms）都无限秒退重启
        assert 2 <= len(spawned) <= 6
        status = manager.status()
        assert status["running"] is False
        assert "exited immediately" in (status["last_error"] or "")
    finally:
        manager.stop()


def test_m6_douban_rexxar_total_uses_upstream_and_truncation_is_marked():
    def handler(url, params):
        if "/j/new_search_subjects" in url:
            raise RuntimeError("primary blocked")
        if "/recommend" in url:
            start = int(params.get("start") or 0)
            count = int(params.get("count") or 20)
            all_entries = [
                {"id": f"m{i}", "title": f"影片{i}", "type": "movie", "card": "subject",
                 "year": "2024", "rating": {"value": 8.5},
                 "tags": [{"name": "美国 科幻"}], "card_subtitle": "2024 / 美国 / 科幻"}
                for i in range(100)
            ]
            return {"total": 500, "items": all_entries[start:start + count]}
        raise AssertionError(url)

    service = DiscoverService({}, http=_DiscoverHttp(handler), host_settings=None, cache_ttl=0)
    first = service.query(
        source="douban", media_type="movie", region="US", year="2024",
        min_rating=8.0, genre="科幻", sort="rating", page=1, page_size=2,
    )
    assert len(first["items"]) == 2
    assert first["total"] == 500
    assert first["has_more"] is True
    assert first["truncated"] is False

    # 截断场景：达到内部拉取上限时明确标记 truncated 且不得伪装成已到末尾
    service.REXXAR_MAX_PAGES = 1
    service.REXXAR_MAX_RAW_ITEMS = 1
    deep = service.query(
        source="douban", media_type="movie", region="US", year="2024",
        min_rating=8.0, genre="科幻", sort="rating", page=3, page_size=1,
    )
    assert deep["truncated"] is True
    assert deep["has_more"] is True
    assert deep["total"] == 500


def test_m7_pansou_does_not_mutate_injected_shared_http_allow_private():
    shared = SearchHttpClient(allow_private=False)
    config = {"search": {"pansou_enabled": True, "pansou_url": "http://127.0.0.1:8888"}}
    source = PanSouSearchSource(config, http=shared)
    client = PanSouClient(config, http=shared)
    assert shared.allow_private is False
    assert source.client.http is not shared
    assert client.http is not shared
    assert source.client.http.allow_private is True
    assert client.http.allow_private is True
    assert source.is_configured() is True


def test_l1_mediawarp_apply_migrates_masked_placeholder_between_legacy_and_new_schema(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("panhub.core.host_emby.list_host_emby_servers", lambda: [])
    legacy_key = "legacy-migrated-real-key"
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {
            "enabled": False,
            "managed": False,
            "config_dir": str(tmp_path / "mw"),
            "overrides": {"proxy": {"emby_url": "http://emby.offline.test:8096", "emby_api_key": legacy_key}},
        },
        "media_refresh": {"enabled": False},
    })
    try:
        applied = instance.api_mediawarp_config_apply({
            "overrides": {"MediaServer": {"Type": "Emby", "ADDR": "http://emby.offline.test:8096", "AUTH": "***"}},
            "write_file": True,
        })
        assert applied["code"] == 0, applied
        assert instance._config.mediawarp.overrides["MediaServer"]["AUTH"] == legacy_key
        rendered = (tmp_path / "mw" / "config.yaml").read_text(encoding="utf-8")
        assert f'AUTH: "{legacy_key}"' in rendered
        assert 'AUTH: "***"' not in rendered

        # 无旧值可恢复的占位符不得原样写入配置
        applied2 = instance.api_mediawarp_config_apply({
            "overrides": {"AlistStrm": {"Enable": True, "List": [{"ADDR": "http://alist.offline.test:5244", "Password": "***"}]}},
            "write_file": True,
        })
        assert applied2["code"] == 0, applied2
        rendered2 = (tmp_path / "mw" / "config.yaml").read_text(encoding="utf-8")
        assert 'Password: "***"' not in rendered2
    finally:
        instance.stop_service()


def test_l3_strm_scan_mapping_rejects_file_remote_path(tmp_path: Path):
    class FileRootProvider:
        provider_id = "p115"

        def __init__(self) -> None:
            self.list_calls: list[str] = []

        def find_by_path(self, session, path):
            return CloudFile(provider="p115", file_id="fid-file", parent_id="p1",
                             name="movie.mkv", is_dir=False, size=10, pickcode="pc")

        def list_dir(self, session, dir_id, *, cursor=None, limit=200):
            self.list_calls.append(str(dir_id))
            from panhub.core import PageResult
            return PageResult(items=[], next_cursor=None)

    provider = FileRootProvider()
    cfg = PanHubConfig(
        accounts=[{"id": "acc1", "provider": "p115", "auth": {"type": "cookie", "cookie": COOKIE}}],
        strm_mappings=[{"id": "m-file", "account_id": "acc1", "provider": "p115",
                         "remote_path": "/media/movie.mkv", "local_path": str(tmp_path / "strm")}],
        gateway={"enabled": True, "public_base_url": "https://media.offline.test", "sign_secret": "s"},
    )
    store = AssetStore(tmp_path / "a.db")
    store.ensure_initialized()
    service = StrmSyncService(
        cfg, store=store, gateway=panhub_module.DirectLinkGateway(cfg.gateway),
        providers={("p115", "acc1"): provider},
        sessions={("p115", "acc1"): _session()},
    )
    summary = service.sync_full()
    assert summary["status"] != "succeeded"
    assert summary["failed"] >= 1
    assert any("不是目录" in err for err in summary["errors"])
    assert provider.list_calls == []
    store.close()
