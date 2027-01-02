# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from panhub import PanHub
from panhub.core.models import SearchConfig
from panhub.search.aggregator import SearchService


@pytest.mark.parametrize(("raw", "expected"), [
    ("@legacy_source", [{"channel": "@legacy_source", "name": ""}]),
    (["legacy_source", {"channel": "source_two"}], [
        {"channel": "legacy_source", "name": ""}, {"channel": "source_two", "name": ""},
    ]),
    ([{"username": "source_three", "label": " 测试资源频道 "}], [
        {"channel": "source_three", "name": "测试资源频道"},
    ]),
])
def test_telegram_settings_roundtrip(raw, expected):
    search = SearchConfig(tg_channels=raw)
    assert search.public_dict()["tg_channels"] == expected
    options = SearchService({"search": {"tg_channels": raw}}).options()
    assert options["tg_channels"] == [entry["channel"] for entry in expected]
    assert options["tg_channel_options"] == expected


def test_simplified_save_preserves_hidden_settings_and_supports_explicit_removal(monkeypatch, tmp_path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path))
    plugin = PanHub()
    plugin.init_plugin({
        "enabled": True,
        "search": {"pansou_timeout_seconds": 47, "pansou_token": "old-token",
                   "pansou_headers": {"Authorization": "old-auth"}, "tg_channels": "legacy_source"},
        "sync": {"concurrency": 7, "retry": {"backoff_seconds": 11}},
        "life_events": {"enabled": False, "debounce_seconds": 19},
        "transfer": {"timeout_seconds": 140},
        "media_refresh": {"batch_size": 73, "api_key": "old-key"},
        "charts": {"limit": 13},
        "subscriptions": {"keep_days": 66},
        "notify": {"webhook_token": "old-hook"},
    })
    try:
        def jobs():
            return {job["id"] for job in plugin.get_service()}

        assert {"PanHub_FullSync", "PanHub_IncrementalSync"} <= jobs()
        assert plugin._public_config()["search"]["tg_channels"] == [{"channel": "legacy_source", "name": ""}]
        response = plugin.api_save_config({"config": {
            "search": {"tg_enabled": True, "tg_channels": [{"channel": "legacy_source", "name": "115 资源"}]},
            "sync": {"full_enabled": False, "cron": "30 4 * * *"},
            "transfer": {"movie_target_path": "/电影"},
            "media_refresh": {"enabled": False},
            "charts": {"enabled": True}, "subscriptions": {"enabled": False},
            "notify": {"enabled": True},
        }})
        assert response["code"] == 0, response
        assert "PanHub_FullSync" not in jobs()
        assert "PanHub_IncrementalSync" in jobs()
        assert "PanHub_ChartSync" in jobs()
        saved = plugin._dump_config()
        assert saved["sync"]["concurrency"] == 7
        assert saved["sync"]["retry"]["backoff_seconds"] == 11
        assert saved["life_events"]["debounce_seconds"] == 19
        assert saved["search"]["pansou_timeout_seconds"] == 47
        assert saved["search"]["pansou_token"] == "old-token"
        assert saved["search"]["pansou_headers"] == {"Authorization": "old-auth"}
        assert saved["transfer"]["timeout_seconds"] == 140
        assert saved["transfer"]["movie_target_path"] == "/电影"
        assert saved["media_refresh"]["batch_size"] == 73
        assert saved["media_refresh"]["api_key"] == "old-key"
        assert saved["charts"]["limit"] == 13
        assert saved["subscriptions"]["keep_days"] == 66
        assert saved["notify"]["webhook_token"] == "old-hook"
        assert response["data"]["config"]["search"]["tg_channels"][0]["name"] == "115 资源"
        assert response["data"]["config"]["search"]["pansou_token"] == "***"
        assert plugin.api_save_config({"search": {"tg_channels": []}})["code"] == 0
        assert plugin._config.search.tg_channels == []
    finally:
        plugin.stop_service()
