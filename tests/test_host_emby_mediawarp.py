# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub v0.4.1：宿主 Emby 复用、MediaWarp 内置托管与媒体刷新契约测试。"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest

import panhub as panhub_module
from panhub import PanHub
from panhub.core import MediaWarpConfig, PanHubConfig
from panhub.core import host_emby
from panhub.gateway import MediaWarpConfigRenderer, MediaWarpManager
from panhub.services.media_refresh import MediaRefreshService


HOST_EMBY_A_KEY = "host-emby-key-alpha-0001"
HOST_EMBY_B_KEY = "host-emby-key-bravo-0002"
HOST_EMBY_OFF_KEY = "host-emby-key-disabled-0003"


def _host_servers() -> list[dict[str, Any]]:
    return [
        {
            "name": "EmbyOff",
            "host": "http://emby-off.offline.test:8096",
            "apikey": HOST_EMBY_OFF_KEY,
            "play_host": "https://emby-off-play.offline.test",
            "enabled": False,
        },
        {
            "name": "EmbyA",
            "host": "http://emby-a.offline.test:8096",
            "apikey": HOST_EMBY_A_KEY,
            "play_host": "https://emby-a-play.offline.test",
            "enabled": True,
        },
        {
            "name": "EmbyB",
            "host": "http://emby-b.offline.test:8096",
            "apikey": HOST_EMBY_B_KEY,
            "play_host": "",
            "enabled": True,
        },
    ]


def _install_fake_module(monkeypatch, module_name: str, **attrs: Any) -> types.ModuleType:
    parts = module_name.split(".")
    for index in range(1, len(parts)):
        parent_name = ".".join(parts[:index])
        if parent_name not in sys.modules:
            parent = types.ModuleType(parent_name)
            parent.__path__ = []  # type: ignore[attr-defined]
            monkeypatch.setitem(sys.modules, parent_name, parent)
    module = types.ModuleType(module_name)
    for key, value in attrs.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, module_name, module)
    return module


# ---------------------------------------------------------------------------
# 1. 宿主 Emby 读取：ServiceConfigHelper / MediaServerHelper / 离线降级
# ---------------------------------------------------------------------------
def test_host_emby_offline_returns_empty_without_raising(monkeypatch):
    monkeypatch.setattr(host_emby, "_collect_host_emby_configs", lambda: [])
    assert host_emby.list_host_emby_servers() == []
    assert host_emby.list_host_emby_servers_public() == []
    status = host_emby.host_emby_status(MediaWarpConfig())
    assert status["source"] == "none"
    assert status["available"] is False
    assert status["servers"] == []


def test_host_emby_reads_service_config_helper_and_filters_enabled(monkeypatch):
    class _Conf:
        def __init__(self, **kwargs: Any):
            self.__dict__.update(kwargs)

        def model_dump(self) -> dict[str, Any]:
            return dict(self.__dict__)

    class ServiceConfigHelper:
        @staticmethod
        def get_mediaserver_configs() -> list[_Conf]:
            return [
                _Conf(
                    name="EmbyOff",
                    type="emby",
                    enabled=False,
                    config={"host": "http://emby-off.offline.test:8096", "apikey": HOST_EMBY_OFF_KEY},
                ),
                _Conf(
                    name="EmbyA",
                    type="emby",
                    enabled=True,
                    config={
                        "host": "http://emby-a.offline.test:8096/",
                        "apikey": HOST_EMBY_A_KEY,
                        "play_host": "https://emby-a-play.offline.test/",
                    },
                ),
                _Conf(
                    name="JellyfinA",
                    type="jellyfin",
                    enabled=True,
                    config={"host": "http://jellyfin.offline.test:8096", "apikey": "jelly-key"},
                ),
            ]

    _install_fake_module(
        monkeypatch,
        "app.runtime.extensions.service",
        ServiceConfigHelper=ServiceConfigHelper,
    )
    monkeypatch.setattr(host_emby, "_try_collect_mediaserver_helper", lambda: [])
    monkeypatch.setattr(host_emby, "_try_collect_system_config", lambda: [])

    servers = host_emby.list_host_emby_servers()
    names = [item["name"] for item in servers]
    assert names == ["EmbyOff", "EmbyA"]
    assert "JellyfinA" not in names
    emby_a = [item for item in servers if item["name"] == "EmbyA"][0]
    assert emby_a["host"] == "http://emby-a.offline.test:8096"
    assert emby_a["apikey"] == HOST_EMBY_A_KEY
    assert emby_a["play_host"] == "https://emby-a-play.offline.test"
    assert emby_a["enabled"] is True

    # 默认选择首个已启用实例（跳过禁用项与非 Emby 实例）
    effective = host_emby.resolve_effective_emby(MediaWarpConfig())
    assert effective["source"] == "host"
    assert effective["server_name"] == "EmbyA"
    assert effective["host"] == "http://emby-a.offline.test:8096"
    assert effective["apikey"] == HOST_EMBY_A_KEY
    assert effective["configured"] is True


def test_host_emby_reads_legacy_mediaserver_helper_dict(monkeypatch):
    class FakeHelper:
        def get_configs(self, include_disabled: bool = False):
            entries = {
                "EmbyA": {
                    "name": "EmbyA",
                    "type": "Emby",
                    "enabled": True,
                    "host": "http://emby-a.offline.test:8096",
                    "apikey": HOST_EMBY_A_KEY,
                    "play_host": "https://emby-a-play.offline.test",
                },
                "EmbyB": {
                    "name": "EmbyB",
                    "type": "emby",
                    "enabled": False,
                    "host": "http://emby-b.offline.test:8096",
                    "apikey": HOST_EMBY_B_KEY,
                },
            }
            assert include_disabled is True
            return entries

    _install_fake_module(
        monkeypatch,
        "app.application.mediaserver",
        MediaServerHelper=FakeHelper,
        get_mediaserver_configs=lambda include_disabled=False: [],
    )
    monkeypatch.setattr(host_emby, "_try_collect_service_config_helper", lambda: [])
    monkeypatch.setattr(host_emby, "_try_collect_system_config", lambda: [])
    servers = host_emby.list_host_emby_servers()
    assert [item["name"] for item in servers] == ["EmbyA", "EmbyB"]
    assert servers[0]["enabled"] is True and servers[0]["apikey"] == HOST_EMBY_A_KEY
    assert servers[1]["enabled"] is False
    assert host_emby.resolve_effective_emby(MediaWarpConfig())["server_name"] == "EmbyA"


# ---------------------------------------------------------------------------
# 2. 脱敏：对外 payload 绝不包含宿主真实 apikey
# ---------------------------------------------------------------------------
def test_host_emby_public_payload_never_exposes_real_api_key(monkeypatch):
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: _host_servers())
    public = host_emby.list_host_emby_servers_public()
    assert len(public) == 3
    for item in public:
        assert set(item.keys()) == {"name", "host", "play_host", "enabled", "has_api_key"}
        assert "apikey" not in item
    assert public[1]["has_api_key"] is True
    assert public[0]["enabled"] is False
    serialized = json.dumps(public, ensure_ascii=False)
    assert HOST_EMBY_A_KEY not in serialized
    assert HOST_EMBY_B_KEY not in serialized
    assert HOST_EMBY_OFF_KEY not in serialized

    status = host_emby.host_emby_status(MediaWarpConfig(emby_server_name="EmbyB"))
    assert status["source"] == "host"
    assert status["active_server_name"] == "EmbyB"
    assert status["active_host"] == "http://emby-b.offline.test:8096"
    assert status["has_api_key"] is True
    assert status["available"] is True
    status_text = json.dumps(status, ensure_ascii=False)
    for key in (HOST_EMBY_A_KEY, HOST_EMBY_B_KEY, HOST_EMBY_OFF_KEY):
        assert key not in status_text


def test_plugin_host_emby_api_and_config_never_leak_api_key(monkeypatch, tmp_path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: _host_servers())
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {
            "enabled": False,
            "emby_server_name": "EmbyA",
            "overrides": {
                "proxy": {"emby_api_key": "legacy-override-key-xyz"},
            },
        },
        "media_refresh": {"enabled": False},
    })
    try:
        route_paths = {route["path"] for route in instance.get_api()}
        assert "/host/emby" in route_paths
        host_resp = instance.api_get_host_emby()
        assert host_resp["code"] == 0
        data = host_resp["data"]
        assert data["source"] == "host"
        assert data["active_server_name"] == "EmbyA"
        assert data["active_host"] == "http://emby-a.offline.test:8096"
        assert data["has_api_key"] is True
        assert data["available"] is True
        assert len(data["servers"]) == 3
        assert data["servers"] == data["host_servers"]
        dumped = json.dumps(host_resp, ensure_ascii=False)
        for key in (HOST_EMBY_A_KEY, HOST_EMBY_B_KEY, HOST_EMBY_OFF_KEY):
            assert key not in dumped

        status = instance.api_mediawarp_status()["data"]
        assert status["emby_source"] == "host"
        assert status["active_server_name"] == "EmbyA"
        assert status["has_api_key"] is True
        assert status["emby_available"] is True
        assert status["emby"]["source"] == "host"
        assert HOST_EMBY_A_KEY not in json.dumps(status, ensure_ascii=False)

        config_resp = instance.api_get_config()["data"]
        assert config_resp["host_emby"]["active_server_name"] == "EmbyA"
        public_config = config_resp["config"]
        assert public_config["mediawarp"]["emby_api_key"] == ""
        assert public_config["mediawarp"]["overrides"]["proxy"]["emby_api_key"] == "***"
        config_text = json.dumps(config_resp, ensure_ascii=False)
        for secret in (
            HOST_EMBY_A_KEY,
            HOST_EMBY_B_KEY,
            HOST_EMBY_OFF_KEY,
            "legacy-override-key-xyz",
        ):
            assert secret not in config_text

        preview = instance.api_mediawarp_config_render()["data"]["yaml"]
        assert "legacy-override-key-xyz" not in preview
        assert HOST_EMBY_A_KEY not in preview
        assert 'emby_url: "http://emby-a.offline.test:8096"' in preview
        assert 'emby_api_key: "***"' in preview

        # 脱敏占位回传保存后，旧 overrides 密钥应被保留且仍不对外泄露
        saved = instance.api_save_config({"config": public_config})
        assert saved["code"] == 0
        assert instance._config.mediawarp.overrides["proxy"]["emby_api_key"] == "legacy-override-key-xyz"
        saved_public = instance.api_get_config()["data"]
        assert "legacy-override-key-xyz" not in json.dumps(saved_public, ensure_ascii=False)
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 3. MediaWarp 默认内置托管、健康检查本机地址与旧配置向后兼容
# ---------------------------------------------------------------------------
def test_mediawarp_config_defaults_and_legacy_config_compat():
    default_cfg = MediaWarpConfig()
    assert default_cfg.managed is True
    assert default_cfg.use_custom_emby is False
    assert default_cfg.listen_port == 9099

    legacy = MediaWarpConfig.model_validate({
        "enabled": True,
        "managed": False,
        "base_url": "https://legacy-mediawarp.offline.test",
        "config_dir": "/tmp/mediawarp-legacy",
        "overrides": {"proxy": {"emby_url": "http://emby.offline.test:8096"}},
    })
    dumped = legacy.model_dump()
    assert dumped["managed"] is False
    assert dumped["base_url"] == "https://legacy-mediawarp.offline.test"
    assert dumped["overrides"]["proxy"]["emby_url"] == "http://emby.offline.test:8096"

    custom = MediaWarpConfig(
        enabled=True,
        use_custom_emby=True,
        emby_host="http://custom-emby.offline.test:8096",
        emby_api_key="custom-emby-secret-key",
        overrides={"proxy": {"password": "override-password", "emby_api_key": "override-key"}},
    )
    public = custom.public_dict()
    assert public["emby_api_key"] == "***"
    assert public["emby_api_key_masked"] is True
    assert public["overrides"]["proxy"]["password"] == "***"
    assert public["overrides"]["proxy"]["emby_api_key"] == "***"
    serialized = json.dumps(public, ensure_ascii=False)
    assert "custom-emby-secret-key" not in serialized
    assert "override-password" not in serialized
    assert "override-key" not in serialized


def test_mediawarp_health_check_uses_localhost_listen_port(tmp_path: Path):
    probed: list[str] = []

    def probe(url: str, timeout: float | None = None) -> bool:
        probed.append(url)
        return True

    manager = MediaWarpManager(
        {
            "enabled": True,
            "managed": True,
            "base_url": "https://external-unused.offline.test",
            "listen_port": 9311,
            "config_dir": str(tmp_path / "cfg"),
        },
        http_probe=probe,
        auto_restart=False,
    )
    assert manager.health_check() is True
    assert probed == ["http://127.0.0.1:9311/"]
    assert manager.base_url == "http://127.0.0.1:9311"
    status = manager.status()
    assert status["base_url"] == "http://127.0.0.1:9311"
    assert status["health_url"] == "http://127.0.0.1:9311/"
    assert status["listen_port"] == 9311
    assert status["legacy_base_url"] == "https://external-unused.offline.test"

    # 配置 overrides 修改端口后健康检查随之更新
    manager.apply_config({"server": {"port": 9444}}, write_file=False)
    probed.clear()
    manager.health_check()
    assert probed == ["http://127.0.0.1:9444/"]


# ---------------------------------------------------------------------------
# 4. config.yaml 渲染、按名称选择、自定义覆盖与无宿主状态
# ---------------------------------------------------------------------------
def test_mediawarp_render_and_apply_use_host_emby_host_and_key(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: _host_servers())
    cfg_dir = tmp_path / "mediawarp"
    manager = MediaWarpManager({
        "enabled": True,
        "managed": False,
        "config_dir": str(cfg_dir),
        "emby_server_name": "EmbyB",
    })
    rendered = manager.render_config()
    assert 'emby_url: "http://emby-b.offline.test:8096"' in rendered
    assert f'emby_api_key: "{HOST_EMBY_B_KEY}"' in rendered
    assert "emby-a.offline.test" not in rendered

    preview = manager.render_config(mask_sensitive=True)
    assert HOST_EMBY_B_KEY not in preview
    assert 'emby_api_key: "***"' in preview

    result = manager.apply_config(write_file=True)
    assert result["written"] is True
    text = (cfg_dir / "config.yaml").read_text(encoding="utf-8")
    assert 'emby_url: "http://emby-b.offline.test:8096"' in text
    assert f'emby_api_key: "{HOST_EMBY_B_KEY}"' in text

    # 默认选中首个已启用宿主 Emby（跳过禁用 EmbyOff）
    default_manager = MediaWarpManager({"enabled": True, "managed": False})
    default_yaml = default_manager.render_config()
    assert 'emby_url: "http://emby-a.offline.test:8096"' in default_yaml
    assert f'emby_api_key: "{HOST_EMBY_A_KEY}"' in default_yaml
    assert default_yaml.count("emby-a.offline.test") >= 2


def test_resolve_effective_emby_selection_custom_override_and_none():
    servers = _host_servers()
    # 指定名称匹配启用实例
    selected = host_emby.resolve_effective_emby(
        {"emby_server_name": "EmbyB"}, servers
    )
    assert selected["source"] == "host"
    assert selected["server_name"] == "EmbyB"
    assert selected["host"] == "http://emby-b.offline.test:8096"
    assert selected["apikey"] == HOST_EMBY_B_KEY

    # 指定不存在或禁用名称回退首个已启用实例
    fallback = host_emby.resolve_effective_emby({"emby_server_name": "EmbyOff"}, servers)
    assert fallback["server_name"] == "EmbyA"
    fallback_missing = host_emby.resolve_effective_emby({"emby_server_name": "Missing"}, servers)
    assert fallback_missing["server_name"] == "EmbyA"

    # 未开启自定义开关时忽略 emby_host / emby_api_key
    ignored_custom = host_emby.resolve_effective_emby(
        {
            "use_custom_emby": False,
            "emby_host": "http://custom.offline.test:8096",
            "emby_api_key": "ignored-key",
        },
        servers,
    )
    assert ignored_custom["source"] == "host"
    assert ignored_custom["host"] == "http://emby-a.offline.test:8096"

    # 显式自定义覆盖
    custom = host_emby.resolve_effective_emby(
        {
            "use_custom_emby": True,
            "emby_host": "http://custom.offline.test:8096/",
            "emby_api_key": "custom-key-001",
        },
        servers,
    )
    assert custom["source"] == "custom"
    assert custom["host"] == "http://custom.offline.test:8096"
    assert custom["apikey"] == "custom-key-001"
    assert custom["configured"] is True

    # 自定义地址命中宿主同服务且密钥留空时回退宿主密钥
    custom_fallback = host_emby.resolve_effective_emby(
        {
            "use_custom_emby": True,
            "emby_host": "http://emby-b.offline.test:8096",
            "emby_api_key": "",
        },
        servers,
    )
    assert custom_fallback["source"] == "custom"
    assert custom_fallback["server_name"] == "EmbyB"
    assert custom_fallback["apikey"] == HOST_EMBY_B_KEY
    assert custom_fallback["play_host"] == ""

    # 无宿主 Emby：返回清晰未配置状态
    none_state = host_emby.resolve_effective_emby(MediaWarpConfig(), [])
    assert none_state["source"] == "none"
    assert none_state["configured"] is False
    assert none_state["host"] == ""
    assert none_state["apikey"] == ""
    empty_status = host_emby.host_emby_status(MediaWarpConfig(), [])
    assert empty_status["available"] is False
    assert empty_status["message"]


def test_renderer_custom_override_and_no_host_clear_state(monkeypatch):
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: _host_servers())
    custom_renderer = MediaWarpConfigRenderer({
        "enabled": True,
        "use_custom_emby": True,
        "emby_host": "http://custom.offline.test:8096",
        "emby_api_key": "custom-key-002",
    })
    yaml_text = custom_renderer.render()
    assert 'emby_url: "http://custom.offline.test:8096"' in yaml_text
    assert 'emby_api_key: "custom-key-002"' in yaml_text
    assert "emby-a.offline.test" not in yaml_text

    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: [])
    no_host_renderer = MediaWarpConfigRenderer({"enabled": True, "listen_port": 9099})
    no_host_yaml = no_host_renderer.render()
    assert 'emby_url: ""' in no_host_yaml
    assert 'emby_api_key: ""' in no_host_yaml


def test_media_refresh_default_reuses_host_emby_and_keeps_custom_channel(monkeypatch):
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: _host_servers())
    posted: list[tuple[str, dict[str, Any]]] = []

    def http_post(url: str, **kwargs: Any) -> int:
        posted.append((url, kwargs))
        return 200

    service = MediaRefreshService(
        {"enabled": True, "server_type": "emby", "debounce_seconds": 0},
        http_post=http_post,
        mediawarp_config=MediaWarpConfig(),
    )
    assert service.emby_url == "http://emby-a.offline.test:8096"
    assert service.api_key == HOST_EMBY_A_KEY
    assert service.status()["emby_source"] == "host"
    assert service.status()["host_emby_reused"] is True
    result = service.run(targets=["/media/strm/115/a.mkv"])
    assert result["batches"] == 1
    assert posted and posted[0][0] == "http://emby-a.offline.test:8096/Library/Media/Updated"
    assert posted[0][1]["headers"]["X-Emby-Token"] == HOST_EMBY_A_KEY

    # 按 mediawarp 的 emby_server_name 选择宿主实例
    posted.clear()
    service_b = MediaRefreshService(
        {"enabled": True, "server_type": "emby", "debounce_seconds": 0},
        http_post=http_post,
        mediawarp_config=MediaWarpConfig(emby_server_name="EmbyB"),
    )
    assert service_b.emby_url == "http://emby-b.offline.test:8096"
    assert service_b.api_key == HOST_EMBY_B_KEY

    # 已显式配置自定义刷新渠道时保持原有行为，不被宿主覆盖
    posted.clear()
    explicit = MediaRefreshService(
        {
            "enabled": True,
            "server_type": "emby",
            "webhook_url": "http://custom-refresh.offline.test:8096",
            "api_key": "custom-refresh-key",
            "debounce_seconds": 0,
        },
        http_post=http_post,
        mediawarp_config=MediaWarpConfig(),
    )
    assert explicit.emby_url == "http://custom-refresh.offline.test:8096"
    assert explicit.api_key == "custom-refresh-key"
    explicit.run(targets=["/a.mkv"])
    assert posted[0][0] == "http://custom-refresh.offline.test:8096/Library/Media/Updated"
    assert posted[0][1]["headers"]["X-Emby-Token"] == "custom-refresh-key"

    # 无宿主 Emby 且无自定义渠道时返回未配置状态
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: [])
    none = MediaRefreshService(
        {"enabled": True, "server_type": "emby", "debounce_seconds": 0},
        http_post=http_post,
        mediawarp_config=MediaWarpConfig(),
    )
    assert none.emby_url == ""
    assert none.status()["emby_source"] == "none"


def test_plugin_media_refresh_and_mediawarp_status_use_host_emby(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: _host_servers())
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {
            "enabled": True,
            "server_type": "emby",
            "debounce_seconds": 0,
        },
    })
    try:
        assert instance._media_refresh is not None
        assert instance._media_refresh.emby_url == "http://emby-a.offline.test:8096"
        assert instance._media_refresh.api_key == HOST_EMBY_A_KEY
        refresh_status = instance.api_media_refresh_status()["data"]
        assert refresh_status["emby_configured"] is True
        assert refresh_status["emby_source"] == "host"
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 5. 回归：脱敏占位符递归回填（M1）与宿主 Emby 可用性（L1）
# ---------------------------------------------------------------------------
def test_get_post_config_restores_masked_secrets_in_nested_override_lists(monkeypatch, tmp_path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: [])
    instance = PanHub()
    nested_secret = "list-nested-secret-key-0001"
    deep_secret = "list-deep-password-0002"
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {
            "enabled": False,
            "overrides": {
                "proxy": {
                    "instances": [
                        {"url": "http://emby-one.offline.test:8096", "api_key": nested_secret},
                        {"nested": {"password": deep_secret}},
                    ]
                }
            },
        },
        "media_refresh": {"enabled": False},
    })
    try:
        public_config = instance.api_get_config()["data"]["config"]
        masked_instances = public_config["mediawarp"]["overrides"]["proxy"]["instances"]
        assert masked_instances[0]["api_key"] == "***"
        assert masked_instances[1]["nested"]["password"] == "***"
        public_text = json.dumps(public_config, ensure_ascii=False)
        assert nested_secret not in public_text
        assert deep_secret not in public_text

        saved = instance.api_save_config({"config": public_config})
        assert saved["code"] == 0
        overrides = instance._config.mediawarp.overrides
        assert overrides["proxy"]["instances"][0]["api_key"] == nested_secret
        assert overrides["proxy"]["instances"][1]["nested"]["password"] == deep_secret
        assert nested_secret not in json.dumps(
            instance.api_get_config()["data"], ensure_ascii=False
        )
    finally:
        instance.stop_service()


def test_mediawarp_config_apply_restores_masked_legacy_override_secret(monkeypatch, tmp_path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: [])
    legacy_key = "legacy-apply-secret-key-0003"
    config_dir = tmp_path / "mediawarp"
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {
            "enabled": False,
            "config_dir": str(config_dir),
            "overrides": {
                "proxy": {"emby_api_key": legacy_key},
            },
        },
        "media_refresh": {"enabled": False},
    })
    try:
        public_config = instance.api_get_config()["data"]["config"]
        masked_overrides = public_config["mediawarp"]["overrides"]
        assert masked_overrides["proxy"]["emby_api_key"] == "***"
        assert legacy_key not in json.dumps(public_config, ensure_ascii=False)

        applied = instance.api_mediawarp_config_apply({
            "overrides": masked_overrides,
            "write_file": True,
        })
        assert applied["code"] == 0
        assert applied["data"]["written"] is True
        rendered = (config_dir / "config.yaml").read_text(encoding="utf-8")
        assert f'emby_api_key: "{legacy_key}"' in rendered
        assert 'emby_api_key: "***"' not in rendered
    finally:
        instance.stop_service()


def test_host_emby_available_false_when_only_disabled_servers(monkeypatch):
    only_disabled = [_host_servers()[0]]
    assert only_disabled[0]["enabled"] is False
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: only_disabled)
    status = host_emby.host_emby_status(MediaWarpConfig())
    assert status["host_emby_available"] is False
    assert status["available"] is False
    assert status["source"] == "none"
    enabled_status = host_emby.host_emby_status(MediaWarpConfig(), _host_servers())
    assert enabled_status["host_emby_available"] is True
