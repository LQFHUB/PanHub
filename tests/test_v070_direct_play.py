# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.7.0 直连播放修复回归：稳定 STRM 签名、115 官方 302 取链与 MediaWarp 配置补齐。"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import panhub as panhub_module
from panhub import PanHub
from panhub.core import (
    AssetStore,
    AuthCredential,
    AuthSession,
    CloudFile,
    DirectLink,
    GatewayConfig,
    PanHubConfig,
)
from panhub.gateway import (
    DirectLinkGateway,
    MediaWarpConfigRenderer,
    MediaWarpManager,
    collect_mediawarp_prefixes,
)
from panhub.providers.p115 import P115Provider
from panhub.providers.p115.client import MockTransport, TransportResponse
from panhub.services import StrmSyncService

COOKIE = "UID=100000001_R2_1799999999; CID=cid-offline; SEID=seid-offline"


def _session() -> AuthSession:
    return AuthSession(
        provider="p115",
        account_id="acc1",
        authenticated=True,
        credential=AuthCredential(provider="p115", account_id="acc1", cookie=COOKIE),
    )


# ---------------------------------------------------------------------------
# 稳定 STRM 签名标识
# ---------------------------------------------------------------------------
def test_stable_strm_token_survives_old_ttl_restart_and_is_revocable():
    now = [1000.0]
    gw = DirectLinkGateway(
        GatewayConfig(
            enabled=True,
            sign_secret="stable-secret",
            sign_enabled=True,
            token_ttl_seconds=300,
        ),
        clock=lambda: now[0],
    )
    # .strm 默认生成 v2 稳定标识（不含短时 exp）
    url = gw.build_strm_url("p115", "acc1", "f1", pickcode="pc1", base_url="https://media.offline.test")
    token = url.rsplit("/", 1)[-1]
    payload = gw.token_payload(token)
    assert payload is not None
    assert payload["v"] == 2
    assert "exp" not in payload
    assert payload["f"] == "f1" and payload["pc"] == "pc1"
    assert gw.token_is_stable(token) is True
    assert gw.token_is_expired(token, now=9999999999.0) is False

    # 远超旧 300 秒 TTL 仍有效
    now[0] = 1000.0 + 300.0 + 86400.0 * 30
    assert gw.verify_signature(token) is True
    assert gw.parse_token(token) is not None
    assert gw.verify_signature(token, now=9999999999.0) is True

    # 同一签名密钥跨实例/重启仍有效
    restarted = DirectLinkGateway(
        GatewayConfig(enabled=True, sign_secret="stable-secret", sign_enabled=True),
        clock=lambda: now[0],
    )
    assert restarted.token_payload(token)["f"] == "f1"

    # 配错密钥、篡改载荷或签名全部拒绝
    wrong = DirectLinkGateway(
        GatewayConfig(enabled=True, sign_secret="other-secret", sign_enabled=True),
        clock=lambda: now[0],
    )
    assert wrong.verify_signature(token) is False
    encoded, signature = token.split(".")
    tampered = encoded[:-1] + ("A" if encoded[-1] != "A" else "B") + "." + signature
    assert gw.verify_signature(tampered) is False
    assert gw.verify_signature(token, secret="wrong-secret") is False

    # 轮换 sign_secret 可撤销所有既有稳定标识
    gw.set_sign_secret("rotated-secret")
    assert gw.verify_signature(token) is False


def test_legacy_v1_token_and_old_strm_upgrade_detection():
    now = [1000.0]
    gw = DirectLinkGateway(
        GatewayConfig(enabled=True, sign_secret="s", sign_enabled=True, token_ttl_seconds=300),
        clock=lambda: now[0],
    )
    legacy = gw.issue_token("p115", "acc1", "f1", pickcode="pc1")
    assert gw.parse_token(legacy, verify=False)["v"] == 1
    assert gw.verify_signature(legacy) is True
    assert gw.token_is_stable(legacy) is False
    assert gw.strm_url_needs_upgrade(f"https://x/api/v1/plugin/PanHub/direct-link/{legacy}") is True

    # 旧 token 超过 300 秒后验签失败，但仍可解码出目标以触发同步重写
    now[0] = 1301.0
    legacy_url = f"https://x/api/v1/plugin/PanHub/direct-link/{legacy}"
    assert gw.verify_signature(legacy) is False
    assert gw.token_is_expired(legacy) is True
    assert gw.parse_token(legacy, verify=False)["f"] == "f1"
    assert gw.strm_url_needs_upgrade(legacy_url) is True

    stable_url = gw.build_strm_url("p115", "acc1", "f1", pickcode="pc1", base_url="https://x")
    assert gw.strm_url_needs_upgrade(stable_url) is False
    # 非 PanHub 外部链接不误判为托管链接
    assert gw.strm_url_needs_upgrade("https://other.invalid/movie.strm") is False


def test_direct_link_endpoint_uses_actual_player_ua_and_never_silently_proxies(monkeypatch, tmp_path: Path):
    calls: list[dict[str, Any]] = []

    class FakeProvider:
        provider_id = "p115"

        def get_direct_link(self, session, file, *, user_agent=None):
            calls.append({"file_id": file.file_id, "user_agent": user_agent})
            return DirectLink(
                url=f"https://cdn.offline.invalid/{file.file_id}?ua={user_agent}",
                user_agent=user_agent,
                headers={"User-Agent": user_agent},
                requires_proxy=False,
            )

    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [{
            "id": "acc1", "provider": "p115", "enabled": True,
            "auth": {"type": "cookie", "cookie": COOKIE},
        }],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "gateway": {
            "enabled": True,
            "public_base_url": "https://media.offline.test",
            "sign_secret": "s",
            "token_ttl_seconds": 300,
        },
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {"enabled": False},
    })
    try:
        instance._providers[("p115", "acc1")] = FakeProvider()
        instance._sessions[("p115", "acc1")] = _session()
        stable_url = instance._gateway.build_strm_url(
            "p115", "acc1", "f1", pickcode="pc1", base_url="https://media.offline.test"
        )
        token = stable_url.rsplit("/", 1)[-1]

        redirect = instance.api_direct_link(
            token,
            request=SimpleNamespace(
                method="GET",
                headers={"User-Agent": "Infuse/8.0", "Range": "bytes=0-1023"},
                client=SimpleNamespace(host="192.168.1.10"),
            ),
        )
        assert isinstance(redirect, dict)
        assert redirect["code"] == 0 and redirect["data"]["status_code"] == 302
        assert redirect["data"]["location"].endswith("?ua=Infuse/8.0")
        assert calls[-1]["user_agent"] == "Infuse/8.0"

        # 不同播放器 UA 单独取链并使用独立缓存键
        instance.api_direct_link(
            token,
            request=SimpleNamespace(
                method="GET",
                headers={"User-Agent": "VLC/3.0.20"},
                client=SimpleNamespace(host="192.168.1.10"),
            ),
        )
        assert calls[-1]["user_agent"] == "VLC/3.0.20"
        assert len(calls) == 2
    finally:
        instance.stop_service()


def test_api_direct_link_explicit_error_when_upstream_requires_proxy(monkeypatch, tmp_path: Path):
    def fake_provider(instance: PanHub) -> None:
        class ProxyProvider:
            provider_id = "p115"

            def get_direct_link(self, session, file, *, user_agent=None):
                return DirectLink(
                    url="https://cdn.offline.invalid/cookie-bound",
                    cookies={"sid": "x"},
                    headers={"Cookie": "sid=x", "User-Agent": user_agent or "UA"},
                    requires_proxy=True,
                )

        instance._providers[("p115", "acc1")] = ProxyProvider()
        instance._sessions[("p115", "acc1")] = _session()

    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [{"id": "acc1", "provider": "p115", "enabled": True,
                      "auth": {"type": "cookie", "cookie": COOKIE}}],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "gateway": {"enabled": True, "sign_secret": "s", "token_ttl_seconds": 300},
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {"enabled": False},
    })
    try:
        fake_provider(instance)
        token = instance._gateway.build_strm_url("p115", "acc1", "f1", pickcode="pc1").rsplit("/", 1)[-1]
        refused = instance.api_direct_link(token)
        assert isinstance(refused, dict)
        assert refused["code"] == 5021
        assert "无法 302 直连" in refused["msg"]
        assert "静默" in refused["msg"]
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 115 官方 Android 客户端加密接口取链
# ---------------------------------------------------------------------------
def test_p115_android_download_request_uses_rsa_and_player_ua(monkeypatch):
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "panhub.providers.p115.provider.rsa_encrypt",
        lambda data: b"ENC_ANDROID",
    )
    monkeypatch.setattr(
        "panhub.providers.p115.provider.rsa_decrypt",
        lambda data: json.dumps({"url": "https://cdnfhnfile.115cdn.net/file?t=1999999999"}).encode(),
    )

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"method": method, "url": url, "data": data, "headers": headers})
        return TransportResponse(status_code=200, data={"state": True, "data": "ENC_RESP"})

    opts = {"min_interval": 0, "bucket_capacity": 10, "max_retries": 0, "backoff_base": 0.0,
            "jitter": 0.0, "sleep": lambda _d: None}
    provider = P115Provider(account_id="acc1", transport=MockTransport(handler), **opts)
    cloud = CloudFile(provider="p115", file_id="f1", parent_id=None, name="movie.mkv",
                      is_dir=False, size=1024, pickcode="pc1")
    link = provider.get_direct_link(_session(), cloud, user_agent="Infuse/8.0")
    assert link.url.startswith("https://cdnfhnfile.115cdn.net/")
    assert link.user_agent == "Infuse/8.0"
    assert link.headers == {"User-Agent": "Infuse/8.0"}
    assert link.cookies == {}
    assert link.requires_proxy is False
    assert link.expires_at == 1999999999
    assert len(calls) == 1
    assert calls[0]["method"] == "POST"
    assert calls[0]["url"] == "https://proapi.115.com/android/2.0/ufile/download"
    assert not calls[0]["url"].startswith("http://")
    assert calls[0]["data"] == {"data": "ENC_ANDROID"}
    assert calls[0]["headers"]["User-Agent"] == "Infuse/8.0"


def test_p115_android_download_missing_pickcode_and_auth_errors_are_explicit(monkeypatch):
    calls: list[dict[str, Any]] = []

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"method": method, "url": url, "data": data})
        return {"state": False, "errno": 990001, "message": "请先登录"}

    opts = {"min_interval": 0, "bucket_capacity": 10, "max_retries": 0, "backoff_base": 0.0,
            "jitter": 0.0, "sleep": lambda _d: None}
    provider = P115Provider(account_id="acc1", transport=MockTransport(handler), **opts)
    cloud = CloudFile(provider="p115", file_id="f1", parent_id=None, name="movie.mkv",
                      is_dir=False, size=1024, pickcode="")
    with pytest.raises(Exception, match="pickcode"):
        provider.get_direct_link(_session(), cloud, user_agent="Infuse/8.0")
    # 缺少 pickcode 时只尝试既有 files/get_info 补齐，绝不调用直链接口
    assert calls == [{
        "method": "GET",
        "url": "https://webapi.115.com/files/get_info",
        "data": None,
    }]
    calls.clear()

    monkeypatch.setattr("panhub.providers.p115.provider.rsa_encrypt", lambda data: b"ENC")
    cloud.pickcode = "pc1"
    with pytest.raises(Exception, match="Cookie 已失效|登录"):
        provider.get_direct_link(_session(), cloud, user_agent="Infuse/8.0")
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# STRM 旧过期链接同步修复
# ---------------------------------------------------------------------------
class _SyncProvider:
    provider_id = "p115"

    def __init__(self, files: list[CloudFile]):
        self.files = files

    def list_dir(self, session, dir_id, *, cursor=None, limit=200):
        from panhub.core.models import PageResult
        return PageResult(items=list(self.files), next_cursor=None)

    def find_by_path(self, session, remote_path):
        return CloudFile(provider="p115", file_id="root", parent_id=None, name="root", is_dir=True)

    def list_changes(self, session, *, since=None, cursor=None):
        from panhub.core.models import ChangePage
        return ChangePage(items=[], next_cursor=cursor, has_more=False)


def test_strm_sync_rewrites_expired_or_legacy_managed_strm(tmp_path: Path):
    root = tmp_path / "strm"
    root.mkdir()
    now = [1000.0]
    gateway = DirectLinkGateway(
        GatewayConfig(enabled=True, public_base_url="https://media.offline.test",
                      sign_secret="s", token_ttl_seconds=300),
        clock=lambda: now[0],
    )
    config = PanHubConfig(
        enabled=True,
        accounts=[{"id": "acc1", "provider": "p115", "name": "acc",
                   "auth": {"type": "cookie", "cookie": COOKIE}}],
        strm_mappings=[{
            "id": "m1", "account_id": "acc1", "provider": "p115",
            "remote_path": "/media", "local_path": str(root),
            "media_type": "movie", "extensions": [".mkv"], "recursive": True,
            "url_mode": "gateway_302", "conflict": "newer",
            "cleanup_orphan": False, "enabled": True,
        }],
        gateway={"enabled": True, "public_base_url": "https://media.offline.test",
                 "sign_secret": "s", "token_ttl_seconds": 300},
    )
    store = AssetStore(tmp_path / "assets.db")
    store.ensure_initialized()
    provider = _SyncProvider([CloudFile(
        provider="p115", file_id="f1", parent_id="root", name="movie.mkv",
        is_dir=False, size=100, pickcode="pc1", sha1="sha1", mtime=1700000000,
    )])
    service = StrmSyncService(
        config, store=store, gateway=gateway,
        providers={("p115", "acc1"): provider},
        sessions={("p115", "acc1"): _session()},
    )

    # 旧 v1 token 已过期，且目标 mtime 比云文件更新（旧逻辑会跳过不重写）
    legacy = gateway.issue_token("p115", "acc1", "f1", pickcode="pc1")
    now[0] = 1301.0
    assert gateway.verify_signature(legacy) is False
    target = root / "movie.strm"
    target.write_text(
        f"https://media.offline.test/api/v1/plugin/PanHub/direct-link/{legacy}\n",
        encoding="utf-8",
    )
    import os
    os.utime(target, (2000000000, 2000000000))

    # 直接事件增量同步（conflict=newer）也必须重写旧过期 STRM
    from panhub.core.models import ChangeEvent
    result = service.apply_event(
        "p115", "acc1",
        ChangeEvent(provider="p115", account_id="acc1", event_type="update",
                    file_id="f1", name="movie.mkv", remote_path="/media/movie.mkv",
                    size=100, payload={"pickcode": "pc1", "mtime": 1700000000}),
        dry_run=False,
    )
    assert result["updated"] == 1
    new_content = target.read_text(encoding="utf-8").strip()
    new_token = new_content.rsplit("/", 1)[-1]
    assert new_token != legacy
    assert gateway.token_is_stable(new_token) is True
    assert gateway.verify_signature(new_token, now=9999999999.0) is True
    assert gateway.parse_token(new_token, verify=False)["f"] == "f1"

    # 已是当前稳定标识且目标一致时再次同步不重复写盘
    os.utime(target, (2000000000, 2000000000))
    result2 = service.apply_event(
        "p115", "acc1",
        ChangeEvent(provider="p115", account_id="acc1", event_type="update",
                    file_id="f1", name="movie.mkv", remote_path="/media/movie.mkv",
                    size=100, payload={"pickcode": "pc1", "mtime": 1700000000}),
        dry_run=False,
    )
    assert result2["skipped"] == 1
    assert target.read_text(encoding="utf-8").strip() == new_content


# ---------------------------------------------------------------------------
# MediaWarp HTTPStrm 配置补齐
# ---------------------------------------------------------------------------
def test_mediawarp_template_enables_finalurl_and_collects_strm_and_hardlink_prefixes():
    global_cfg = {
        "strm_mappings": [
            {"local_path": "/media/strm/test-115/"},
            {"local_path": "/media/strm/115"},
            {"local_path": "/"},
        ],
        "cascade_delete": {
            "hardlink_roots": ["/media/strm-link/115/movie", "/media/strm-link/115/tv/"],
        },
    }
    prefixes = collect_mediawarp_prefixes(global_cfg)
    assert prefixes == [
        "/media/strm/test-115",
        "/media/strm/115",
        "/media/strm-link/115/movie",
        "/media/strm-link/115/tv",
    ]
    renderer = MediaWarpConfigRenderer(
        {
            "enabled": True,
            "listen_port": 18098,
            "overrides": {
                "custom": {"external_player": True, "video_together": True},
                "HTTPStrm": {"PrefixList": ["/custom/prefix"]},
            },
        },
        prefixes=prefixes,
    )
    defaults = renderer.default_config()
    assert defaults["HTTPStrm"]["FinalURL"] is True
    assert defaults["Web"]["ExternalPlayerUrl"] is True
    assert defaults["Web"]["VideoTogether"] is True
    built = renderer.build_config()
    assert built["HTTPStrm"]["FinalURL"] is True
    assert built["HTTPStrm"]["PrefixList"] == [
        "/media/strm/test-115",
        "/media/strm/115",
        "/media/strm-link/115/movie",
        "/media/strm-link/115/tv",
        "/custom/prefix",
    ]
    assert built["Web"]["ExternalPlayerUrl"] is True
    assert built["Web"]["VideoTogether"] is True

    # 既有旧配置中 FinalURL=False / PrefixList=[] 也会被补齐，同时保留既有自定义前缀
    existing = {
        "HTTPStrm": {"Enable": True, "TransCode": False, "FinalURL": False, "PrefixList": ["/legacy/strm"]},
    }
    merged = renderer.build_config(existing=existing)
    assert merged["HTTPStrm"]["FinalURL"] is True
    assert "/legacy/strm" in merged["HTTPStrm"]["PrefixList"]
    assert "/media/strm/test-115" in merged["HTTPStrm"]["PrefixList"]

    # 旧配置显式关闭外置播放器/共同观影必须继续生效
    legacy_false = MediaWarpConfigRenderer({
        "enabled": True,
        "listen_port": 18098,
        "overrides": {"custom": {"external_player": False, "video_together": False}},
    }).build_config()
    assert legacy_false["Web"]["ExternalPlayerUrl"] is False
    assert legacy_false["Web"]["VideoTogether"] is False
    # 新配置/无显式关闭时默认保持开启
    fresh = MediaWarpConfigRenderer({"enabled": True, "listen_port": 18098}).build_config()
    assert fresh["Web"]["ExternalPlayerUrl"] is True
    assert fresh["Web"]["VideoTogether"] is True
    # 真实 Web 字段显式关闭同样生效，且优先于旧 custom 字段
    explicit_off = MediaWarpConfigRenderer({
        "enabled": True,
        "overrides": {"Web": {"ExternalPlayerUrl": False, "VideoTogether": False}},
    }).build_config()
    assert explicit_off["Web"]["ExternalPlayerUrl"] is False
    assert explicit_off["Web"]["VideoTogether"] is False
    web_override = MediaWarpConfigRenderer({
        "enabled": True,
        "overrides": {
            "custom": {"external_player": False, "video_together": False},
            "Web": {"ExternalPlayerUrl": True, "VideoTogether": True},
        },
    }).build_config()
    assert web_override["Web"]["ExternalPlayerUrl"] is True
    assert web_override["Web"]["VideoTogether"] is True


def test_panhub_init_wires_configured_prefixes_into_managed_mediawarp(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [{
            "id": "m1", "account_id": "acc1", "provider": "p115",
            "remote_path": "/media-test", "local_path": "/media/strm/test-115",
            "enabled": True,
        }],
        "life_events": {"enabled": False},
        "gateway": {"enabled": True, "sign_secret": "s", "public_base_url": "https://media.offline.test"},
        "cascade_delete": {"hardlink_roots": ["/media/strm-link/115/movie"]},
        "mediawarp": {
            "enabled": True,
            "managed": False,
            "listen_port": 18098,
            "overrides": {
                "custom": {"external_player": True, "video_together": True},
            },
        },
        "media_refresh": {"enabled": False},
    })
    try:
        rendered = instance.api_mediawarp_config_render()
        assert rendered["code"] == 0
        yaml_text = rendered["data"]["yaml"]
        assert "FinalURL: true" in yaml_text
        assert "/media/strm/test-115" in yaml_text
        assert "/media/strm-link/115/movie" in yaml_text
        assert "ExternalPlayerUrl: true" in yaml_text
        assert "VideoTogether: true" in yaml_text
    finally:
        instance.stop_service()


def test_cookie_bearing_115_calls_never_downgrade_to_plaintext_http():
    from panhub.providers.p115.client import P115RateLimitedClient, MockTransport
    from panhub.providers.p115.provider import P115Provider
    from panhub.core.models import CloudFile

    calls: list[dict[str, Any]] = []

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"method": method, "url": url})
        return TransportResponse(status_code=200, data={"state": True, "data": "{}"})

    opts = {"min_interval": 0, "bucket_capacity": 10, "max_retries": 0, "backoff_base": 0.0,
            "jitter": 0.0, "sleep": lambda _d: None}
    client = P115RateLimitedClient("acc1", cookie=COOKIE, transport=MockTransport(handler), **opts)
    with pytest.raises(Exception, match="必须使用 HTTPS"):
        client.call("http://proapi.115.com/android/2.0/ufile/download")
    assert calls == []
    # HTTPS 正常发送且客户端默认校验证书（HttpxTransport verify=True）
    client.call("https://proapi.115.com/ok")
    assert calls and calls[0]["url"].startswith("https://")

    # 传输层禁止关闭证书校验，并通过请求钩子阻止明文/重定向降级
    import panhub.providers.p115.client as client_mod
    with pytest.raises(Exception, match="禁止关闭 TLS 证书校验"):
        client_mod.HttpxTransport(verify=False)
    transport = client_mod.HttpxTransport(timeout=1.0)
    try:
        assert transport.verify is True
        with pytest.raises(Exception, match="HTTPS"):
            transport.request("GET", "http://proapi.115.com/downgrade")
        with pytest.raises(Exception, match="HTTPS"):
            transport._enforce_https_request(SimpleNamespace(url=SimpleNamespace(scheme="http")))
    finally:
        transport.close()

    # 响应返回明文 HTTP 播放地址时拒绝，不返回给客户端降级
    import panhub.providers.p115.provider as provider_mod

    orig_decrypt = provider_mod.rsa_decrypt
    orig_encrypt = provider_mod.rsa_encrypt
    try:
        provider_mod.rsa_encrypt = lambda data: b"ENC"
        provider_mod.rsa_decrypt = lambda data: json.dumps(
            {"url": "http://cdnfhnfile.115cdn.net/file?t=1"}
        ).encode()
        provider = P115Provider(account_id="acc1", transport=MockTransport(lambda *a, **k: {
            "state": True, "data": "ENC_RESP"
        }), **opts)
        cloud = CloudFile(provider="p115", file_id="f1", parent_id=None, name="a.mkv",
                          is_dir=False, size=1, pickcode="pc1")
        with pytest.raises(Exception, match="非 HTTPS"):
            provider.get_direct_link(_session(), cloud, user_agent="Infuse/8.0")
    finally:
        provider_mod.rsa_decrypt = orig_decrypt
        provider_mod.rsa_encrypt = orig_encrypt
