# SPDX-License-Identifier: GPL-3.0-or-later
"""独立终审问题回归测试：C-1 / M-1 / M-2 / M-3 / M-4 与相关 LOW 项。"""
from __future__ import annotations

import io
import json
import re
import urllib.error
from pathlib import Path
from typing import Any

import pytest

import panhub as panhub_module
from panhub import PanHub, _is_masked_secret
from panhub.core import AuthCredential, AuthSession, DirectLink, GatewayConfig, ProviderError, SyncConfig
from panhub.gateway import DirectLinkGateway
from panhub.services.media_refresh import MediaRefreshService, parse_path_prefix_map


REAL_COOKIE = "UID=100000001; CID=cid-real-xyz; SEID=seid-real-xyz"
REAL_SECRET = "real-sign-secret-123456"
REAL_API_KEY = "real-emby-key-987654"


def _config(tmp_path: Path, **overrides: Any) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "enabled": True,
        "accounts": [{
            "id": "acc1",
            "provider": "p115",
            "name": "离线账号",
            "enabled": True,
            "auth": {"type": "cookie", "cookie": REAL_COOKIE, "user_agent": ""},
            "checkin": {"enabled": True, "cron": "10 8 * * *"},
        }],
        "strm_mappings": [],
        "sync": {"cron": "0 4 * * *", "incremental_cron": "15 3 * * *"},
        "life_events": {"enabled": False},
        "gateway": {
            "enabled": True,
            "public_base_url": "https://media.offline.test",
            "sign_secret": REAL_SECRET,
            "sign_enabled": True,
            "token_ttl_seconds": 300,
            "link_cache_ttl_seconds": 180,
            "allowed_client_cidrs": [],
        },
        "mediawarp": {"enabled": False, "managed": False, "overrides": {}},
        "media_refresh": {
            "enabled": True,
            "mode": "partial",
            "server_type": "emby",
            "webhook_url": "http://emby.offline.test:8096",
            "api_key": REAL_API_KEY,
            "path_prefix_map": "/media/strm/115 => /data/strm/115",
            "debounce_seconds": 0,
        },
    }
    cfg.update(overrides)
    return cfg


class _FakeProvider:
    provider_id = "p115"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def get_direct_link(self, session, file, *, user_agent=None):
        self.calls.append(str(file.file_id))
        return DirectLink(url=f"https://offline.invalid/play/{file.file_id}", user_agent=user_agent, headers={})


def _init_plugin(monkeypatch, tmp_path: Path, cfg: dict[str, Any]) -> PanHub:
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    instance = PanHub()
    instance.init_plugin(cfg)
    return instance


def _install_fake_runtime(instance: PanHub) -> _FakeProvider:
    provider = _FakeProvider()
    instance._providers[("p115", "acc1")] = provider
    instance._sessions[("p115", "acc1")] = AuthSession(
        provider="p115",
        account_id="acc1",
        authenticated=True,
        credential=AuthCredential(provider="p115", account_id="acc1", cookie=REAL_COOKIE),
    )
    return provider


# ---------------------------------------------------------------------------
# C-1：GET /config -> POST /config 不得用脱敏值覆盖真实凭据
# ---------------------------------------------------------------------------
def test_c1_config_public_masks_are_fixed_placeholders(monkeypatch, tmp_path):
    instance = _init_plugin(monkeypatch, tmp_path, _config(tmp_path))
    try:
        public = instance.api_get_config()["data"]["config"]
        assert public["accounts"][0]["auth"]["cookie"] == "***"
        assert public["accounts"][0]["auth"]["cookie_masked"] is True
        assert public["gateway"]["sign_secret"] == "***"
        assert public["gateway"]["sign_secret_masked"] is True
        assert public["media_refresh"]["api_key"] == "***"
        assert public["media_refresh"]["api_key_masked"] is True
        assert REAL_COOKIE not in json.dumps(public, ensure_ascii=False)
        assert REAL_SECRET not in json.dumps(public, ensure_ascii=False)
        assert REAL_API_KEY not in json.dumps(public, ensure_ascii=False)
    finally:
        instance.stop_service()


def test_c1_get_post_config_roundtrip_preserves_credentials_and_signature(monkeypatch, tmp_path):
    instance = _init_plugin(monkeypatch, tmp_path, _config(tmp_path))
    try:
        public = instance.api_get_config()["data"]["config"]
        saved = instance.api_save_config({"config": public})
        assert saved["code"] == 0
        assert instance._config.accounts[0].auth.cookie == REAL_COOKIE
        assert instance._config.gateway.sign_secret == REAL_SECRET
        assert instance._config.media_refresh.api_key == REAL_API_KEY

        # 重新初始化后登记假驱动，验证签名密钥保留后 302 签发/验签/解析仍有效
        _install_fake_runtime(instance)
        issued = instance.api_issue_direct_link({
            "provider": "p115", "account_id": "acc1", "file_id": "f1",
        })
        assert issued["code"] == 0
        token = issued["data"]["token"]
        assert instance._gateway.verify_signature(token) is True
        resolved = instance.api_direct_link(token, format="json")
        assert resolved["code"] == 0
        assert resolved["data"]["url"] == "https://offline.invalid/play/f1"
    finally:
        instance.stop_service()


def test_c1_partial_masked_legacy_values_are_treated_as_unmodified(monkeypatch, tmp_path):
    # 判定函数覆盖空值、固定占位符与历史部分脱敏串
    for value in ("", None, "   ", "***", "******", "abcd***wxyz", "UID=***-xyz"):
        assert _is_masked_secret(value) is True
    assert _is_masked_secret(REAL_COOKIE) is False
    assert _is_masked_secret("real-secret") is False

    instance = _init_plugin(monkeypatch, tmp_path, _config(tmp_path))
    try:
        payload = instance.api_get_config()["data"]["config"]
        payload["accounts"][0]["auth"]["cookie"] = "UID=***-xyz"
        payload["gateway"]["sign_secret"] = "real***3456"
        payload["media_refresh"]["api_key"] = "real***7654"
        merged = instance._merge_incoming_config(payload)
        assert merged["accounts"][0]["auth"]["cookie"] == REAL_COOKIE
        assert merged["gateway"]["sign_secret"] == REAL_SECRET
        assert merged["media_refresh"]["api_key"] == REAL_API_KEY
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# M-1：网关启用状态、sign_enabled、allowed_client_cidrs 与账号校验
# ---------------------------------------------------------------------------
def test_m1_gateway_config_exposes_sign_enabled():
    cfg = GatewayConfig(sign_secret="secret-value")
    assert cfg.sign_enabled is True
    public = cfg.public_dict()
    assert public["sign_enabled"] is True
    assert public["sign_secret"] == "***"
    assert GatewayConfig(sign_enabled=False).public_dict()["sign_enabled"] is False


def test_m1_disabled_gateway_rejects_resolution(monkeypatch, tmp_path):
    instance = _init_plugin(monkeypatch, tmp_path, _config(tmp_path))
    try:
        _install_fake_runtime(instance)
        token = instance.api_issue_direct_link({"account_id": "acc1", "file_id": "f1"})["data"]["token"]
        instance._config.gateway.enabled = False
        resp = instance.api_direct_link(token, format="json")
        assert resp["code"] != 0
        assert resp["code"] == 4008

        disabled_gateway = DirectLinkGateway(
            GatewayConfig(enabled=False, sign_secret="s"),
            providers={("p115", "acc1"): _FakeProvider()},
        )
        with pytest.raises(ProviderError):
            disabled_gateway.resolve_direct_link("p115", "acc1", "f1")
    finally:
        instance.stop_service()


def test_m1_sign_enabled_semantics(monkeypatch, tmp_path):
    now = [1000.0]
    cfg = GatewayConfig(enabled=True, sign_secret="secret", sign_enabled=True, token_ttl_seconds=300)
    gw = DirectLinkGateway(cfg, clock=lambda: now[0])
    token = gw.issue_token("p115", "acc1", "f1")
    encoded, signature = token.split(".")
    assert gw.token_payload(f"{encoded}.bad") is None

    unsigned_payload = panhub_module.json.dumps(
        {"v": 1, "p": "p115", "a": "acc1", "f": "f1", "exp": 1300, "n": "n1"},
        separators=(",", ":"), sort_keys=True,
    ).encode("utf-8")
    from panhub.gateway.direct_link import _b64url_encode
    unsigned_token = _b64url_encode(unsigned_payload)
    assert gw.token_payload(unsigned_token) is None

    lenient = DirectLinkGateway(
        GatewayConfig(enabled=True, sign_secret="secret", sign_enabled=False, token_ttl_seconds=300),
        clock=lambda: now[0],
    )
    assert lenient.token_payload(unsigned_token)["f"] == "f1"
    # 关闭强制签名时仍校验过期时间
    assert lenient.token_payload(unsigned_token, require_signature=False) is not None
    now[0] = 2000.0
    assert lenient.token_payload(unsigned_token, require_signature=False) is None


def test_m1_allowed_client_cidrs_enforced(monkeypatch, tmp_path):
    cfg = _config(tmp_path)
    cfg["gateway"]["allowed_client_cidrs"] = ["192.168.1.0/24", "10.20.0.0/16"]
    instance = _init_plugin(monkeypatch, tmp_path, cfg)
    try:
        _install_fake_runtime(instance)
        token = instance.api_issue_direct_link({"account_id": "acc1", "file_id": "f1"})["data"]["token"]

        denied = instance.api_direct_link(token, format="json", client_ip="172.16.0.9")
        assert denied["code"] != 0
        assert denied["code"] == 4009
        bad_ip = instance.api_direct_link(token, format="json", client_ip="not-an-ip")
        assert bad_ip["code"] == 4009

        allowed = instance.api_direct_link(token, format="json", client_ip="192.168.1.42")
        assert allowed["code"] == 0
        assert allowed["data"]["url"].endswith("/f1")
        allowed_v6_style = instance.api_direct_link(token, format="json", client_ip="10.20.3.4")
        assert allowed_v6_style["code"] == 0

        gw = DirectLinkGateway(
            GatewayConfig(enabled=True, sign_secret="s", allowed_client_cidrs=["192.168.1.0/24"]),
            providers={("p115", "acc1"): _FakeProvider()},
        )
        with pytest.raises(ProviderError):
            gw.resolve_direct_link("p115", "acc1", "f1", client_ip="203.0.113.5")
    finally:
        instance.stop_service()


def test_m1_unknown_or_disabled_account_rejected_no_empty_session(monkeypatch, tmp_path):
    instance = _init_plugin(monkeypatch, tmp_path, _config(tmp_path))
    try:
        _install_fake_runtime(instance)
        ghost_token = instance._gateway.issue_token("p115", "ghost", "f1")
        resp = instance.api_direct_link(ghost_token, format="json")
        assert resp["code"] != 0

        # 账号被禁用后旧 token 也不可解析
        token = instance.api_issue_direct_link({"account_id": "acc1", "file_id": "f1"})["data"]["token"]
        instance._config.accounts[0].enabled = False
        disabled_resp = instance.api_direct_link(token, format="json")
        assert disabled_resp["code"] != 0
        assert instance._resolve_session("p115", "acc1") is None

        # resolver 返回 None 时绝不回退 authenticated=True 空会话
        resolver_calls: list[tuple[str, str]] = []

        def resolver(provider_id, account_id):
            resolver_calls.append((provider_id, account_id))
            return None

        gw = DirectLinkGateway(
            GatewayConfig(enabled=True, sign_secret="s"),
            providers={("p115", "acc1"): _FakeProvider()},
            session_resolver=resolver,
        )
        session = gw._resolve_session(_FakeProvider(), "p115", "acc1")
        assert session is None
        with pytest.raises(ProviderError):
            gw.resolve_direct_link("p115", "acc1", "f1")
        assert resolver_calls
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# M-2：path_prefix_map 与 incremental_cron 接通
# ---------------------------------------------------------------------------
def test_m2_parse_path_prefix_map_and_service_mapping(monkeypatch, tmp_path):
    parsed = parse_path_prefix_map(
        "\n# comment\n/media/strm/115 => /data/strm/115\n/legacy/prefix=/server/prefix\nbroken line\n  \n"
    )
    assert parsed == [
        ("/media/strm/115", "/data/strm/115"),
        ("/legacy/prefix", "/server/prefix"),
    ]
    assert parse_path_prefix_map("") == []

    calls: list[list[str]] = []
    service = MediaRefreshService(
        {
            "enabled": True,
            "debounce_seconds": 0,
            "path_prefix_map": "/media/strm/115 => /data/strm/115\n/legacy/prefix=/server/prefix",
        },
        debounce_seconds=0,
        refresh_callback=lambda paths: calls.append(list(paths)),
    )
    assert service.map_path("/media/strm/115/movie/a.mkv") == "/data/strm/115/movie/a.mkv"
    assert service.map_path("/legacy/prefix/ep1.mkv") == "/server/prefix/ep1.mkv"
    assert service.map_path("/unmatched/x.mkv") == "/unmatched/x.mkv"
    service.run(targets=["/media/strm/115/movie/a.mkv"])
    assert calls == [["/data/strm/115/movie/a.mkv"]]
    service.stop()

    # 留空时直接透传
    passthrough = MediaRefreshService({"enabled": True, "path_prefix_map": ""}, debounce_seconds=0)
    assert passthrough.path_mappings == []
    assert passthrough.map_path("/any/path.mkv") == "/any/path.mkv"


def test_m2_incremental_cron_and_prefix_map_roundtrip(monkeypatch, tmp_path):
    instance = _init_plugin(monkeypatch, tmp_path, _config(tmp_path))
    try:
        public = instance.api_get_config()["data"]["config"]
        assert public["sync"]["incremental_cron"] == "15 3 * * *"
        assert public["media_refresh"]["path_prefix_map"] == "/media/strm/115 => /data/strm/115"

        service = instance._media_refresh
        assert service is not None
        assert service.map_path("/media/strm/115/movie/a.mkv") == "/data/strm/115/movie/a.mkv"
        assert ["/media/strm/115", "/data/strm/115"] in service.status()["path_mappings"]

        saved = instance.api_save_config({"config": public})
        assert saved["code"] == 0
        assert instance._config.sync.incremental_cron == "15 3 * * *"
        assert instance._config.media_refresh.path_prefix_map == "/media/strm/115 => /data/strm/115"
        saved_public = saved["data"]["config"]
        assert saved_public["sync"]["incremental_cron"] == "15 3 * * *"
        assert saved_public["media_refresh"]["path_prefix_map"] == "/media/strm/115 => /data/strm/115"

        # get_service 读取模型字段
        jobs = {job["id"]: job for job in instance.get_service()}
        assert "PanHub_IncrementalSync" in jobs
        trigger = jobs["PanHub_IncrementalSync"]["trigger"]
        assert "15 3 * * *" in str(trigger)
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# M-3：media-refresh/test 与 media-refresh/run 请求字段处理
# ---------------------------------------------------------------------------
class _FakeResponse:
    def __init__(self, status: int = 200) -> None:
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_m3_media_refresh_test_sends_emby_token_and_fallback(monkeypatch, tmp_path):
    instance = _init_plugin(monkeypatch, tmp_path, _config(tmp_path))
    captured: list[Any] = []

    def fake_urlopen(request, timeout=None):
        captured.append(request)
        return _FakeResponse(200)

    monkeypatch.setattr(panhub_module.urllib.request, "urlopen", fake_urlopen)
    try:
        # 掩码/空值回退已保存 api_key
        resp = instance.api_test_media_refresh({
            "server_type": "emby",
            "webhook_url": "http://emby.offline.test:8096",
            "api_key": "***",
        })
        assert resp["code"] == 0
        assert resp["data"]["authenticated"] is True
        assert captured
        headers = {k.lower(): v for k, v in captured[-1].header_items()}
        assert headers.get("x-emby-token") == REAL_API_KEY

        resp_empty = instance.api_test_media_refresh({
            "server_type": "jellyfin",
            "webhook_url": "http://emby.offline.test:8096",
            "api_key": "",
        })
        assert resp_empty["code"] == 0
        headers2 = {k.lower(): v for k, v in captured[-1].header_items()}
        assert headers2.get("x-emby-token") == REAL_API_KEY

        # 显式传入新 key 时优先使用新值
        resp_custom = instance.api_test_media_refresh({
            "server_type": "emby",
            "webhook_url": "http://emby.offline.test:8096",
            "api_key": "custom-key-abc",
        })
        assert resp_custom["code"] == 0
        headers3 = {k.lower(): v for k, v in captured[-1].header_items()}
        assert headers3.get("x-emby-token") == "custom-key-abc"
    finally:
        instance.stop_service()


def test_m3_media_refresh_test_401_403_are_auth_failures(monkeypatch, tmp_path):
    instance = _init_plugin(monkeypatch, tmp_path, _config(tmp_path))

    def raise_401(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

    monkeypatch.setattr(panhub_module.urllib.request, "urlopen", raise_401)
    try:
        resp = instance.api_test_media_refresh({
            "server_type": "emby",
            "webhook_url": "http://emby.offline.test:8096",
            "api_key": "***",
        })
        assert resp["code"] != 0
        assert resp["code"] == 4010
        assert resp["data"]["authenticated"] is False
        assert resp["data"]["auth_failed"] is True
        assert resp["data"]["status_code"] == 401

        def raise_403(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(b""))

        monkeypatch.setattr(panhub_module.urllib.request, "urlopen", raise_403)
        resp403 = instance.api_test_media_refresh({
            "server_type": "jellyfin",
            "webhook_url": "http://emby.offline.test:8096",
            "api_key": "***",
        })
        assert resp403["code"] != 0
        assert resp403["data"]["auth_failed"] is True
    finally:
        instance.stop_service()


def test_m3_run_media_refresh_forwards_library_ids_and_force(monkeypatch, tmp_path):
    instance = _init_plugin(monkeypatch, tmp_path, _config(tmp_path))
    try:
        service = instance._media_refresh
        assert service is not None
        calls: list[list[str]] = []
        service.enabled = True
        service.debounce_seconds = 60.0
        service.refresh_callback = lambda paths: calls.append(list(paths))

        resp = instance.api_run_media_refresh({
            "mode": "partial",
            "targets": ["/media/strm/115/movie/a.mkv"],
            "library_ids": ["lib-1", "lib-2"],
            "force": True,
        })
        assert resp["code"] == 0
        data = resp["data"]
        assert data["library_ids"] == ["lib-1", "lib-2"]
        assert data["force"] is True
        assert data["result"]["force"] is True
        assert data["result"]["library_ids"] == ["lib-1", "lib-2"]
        assert data["result"]["processed"] == 1
        # 映射生效且立即 flush，无 pending 残留
        assert calls == [["/data/strm/115/movie/a.mkv"]]
        assert service.pending_paths() == []
        recent = instance._media_refresh_recent[0]
        assert recent["library_ids"] == ["lib-1", "lib-2"]
        assert recent["force"] is True

        # force=False 且存在防抖窗口时仅入队，不立即 flush
        resp2 = instance.api_run_media_refresh({
            "mode": "partial",
            "targets": ["/media/strm/115/movie/b.mkv"],
            "library_ids": ["lib-3"],
            "force": False,
        })
        assert resp2["code"] == 0
        assert resp2["data"]["force"] is False
        assert resp2["data"]["library_ids"] == ["lib-3"]
        assert resp2["data"]["result"].get("debounced") is True
        assert "/media/strm/115/movie/b.mkv" in service.pending_paths()
        assert calls == [["/data/strm/115/movie/a.mkv"]]
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# M-4：pyproject.toml 打包范围覆盖全部子包
# ---------------------------------------------------------------------------
def test_m4_pyproject_covers_all_subpackages(plugin_root: Path):
    text = (plugin_root / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r"include\s*=\s*\[(.*?)\]", text, re.S)
    assert match is not None
    include_text = match.group(1)
    for pattern in ("panhub*", "core*", "providers*", "services*", "gateway*"):
        assert f'"{pattern}"' in include_text or f"'{pattern}'" in include_text
    for sub in ("core", "providers", "services", "gateway"):
        assert (plugin_root / sub / "__init__.py").is_file()


# ---------------------------------------------------------------------------
# LOW：provider 能力检查替代硬编码 p115
# ---------------------------------------------------------------------------
def test_low_provider_capability_checks_replace_p115_hardcoding(monkeypatch, tmp_path):
    instance = _init_plugin(monkeypatch, tmp_path, _config(tmp_path))
    try:
        assert instance._provider_supports("p115", "checkin") is True
        assert instance._provider_supports("p115", "list_dir") is True
        assert instance._provider_supports("unknown", "checkin") is False
        # api_test_mapping 对已注册驱动按能力校验，对未知驱动拒绝
        bad = instance.api_test_mapping({
            "local_path": str(tmp_path / "strm"),
            "remote_path": "/media",
            "provider": "unknown-driver",
        })
        assert bad["code"] != 0
    finally:
        instance.stop_service()
