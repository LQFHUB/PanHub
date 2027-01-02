# SPDX-License-Identifier: GPL-3.0-or-later
"""MoviePilot 宿主订阅自动联动 PanHub 网盘订阅单元测试。"""
from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import pytest

from panhub import PanHub
from panhub.core.asset_store import AssetStore
from panhub.core.models import PanHubConfig, SubscriptionsConfig, TransferConfig
from panhub.services.host_subscribe_sync import (
    HostSubscribeSyncService,
    extract_host_subscribe_payload,
    normalize_host_media_type,
)
from panhub.services.subscriptions import SubscriptionService
from panhub.services.transfer import TransferService


class RecordingLogger:
    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def _record(self, level: str, msg: Any, *args: Any, **kwargs: Any) -> None:
        if args:
            try:
                text = str(msg) % args
            except Exception:
                text = f"{msg} {args}"
        else:
            text = str(msg)
        self.records.append((level, text))

    def debug(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._record("debug", msg, *args, **kwargs)

    def info(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._record("info", msg, *args, **kwargs)

    def warning(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._record("warning", msg, *args, **kwargs)

    def error(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._record("error", msg, *args, **kwargs)

    def messages(self, level: str | None = None) -> list[str]:
        return [text for lvl, text in self.records if level is None or lvl == level]


class FakeEvent:
    def __init__(self, event_type: str, event_data: dict[str, Any]) -> None:
        self.event_type = event_type
        self.event_data = event_data


def make_config(**overrides: Any) -> PanHubConfig:
    params: dict[str, Any] = {
        "enabled": True,
        "auto_sync_host_subscribe": True,
        "subscriptions": SubscriptionsConfig(
            enabled=True,
            auto_transfer=True,
            notify=False,
            sources=["pansou", "tg_channel"],
            cloud_types=["115"],
        ),
        "transfer": TransferConfig(
            enabled=True,
            default_account_id="acc1",
            default_target_path="/影视",
            movie_target_path="/影视/电影",
            tv_target_path="/影视/剧集",
            notify=False,
        ),
    }
    params.update(overrides)
    return PanHubConfig(**params)


def build_service(tmp_path: Path, **overrides: Any):
    config = make_config(**overrides)
    store = AssetStore(tmp_path / "panhub.db")
    store.initialize()
    sub_service = SubscriptionService(
        config,
        store,
        search_service=object(),
        transfer_service=object(),
    )
    logger = RecordingLogger()
    service = HostSubscribeSyncService(config, store, sub_service, logger=logger)
    return service, sub_service, store, logger


@pytest.fixture
def env(tmp_path: Path):
    service, sub_service, store, logger = build_service(tmp_path)
    try:
        yield service, sub_service, store, logger
    finally:
        store.close()


def movie_payload(subscribe_id: int = 101) -> dict[str, Any]:
    """与 MoviePilot v3 生产事件一致的轻量 mediainfo 回退 payload。"""
    return {
        "subscribe_id": subscribe_id,
        "idempotency_key": f"subscribe.added:{subscribe_id}:themoviedb:1299537:abc:v1",
        "username": "admin",
        "mediainfo": {
            "season": None,
            "username": "admin",
            "name": "抓娃娃",
            "type": "电影",
            "year": "2024",
            "media_source": "themoviedb",
            "media_id": "1299537",
            "poster": "https://images.tmdb.org/t/p/w500/dXjYk7fnA6HNqhJHTnmeD6rV4Aw.jpg",
            "backdrop": "https://images.tmdb.org/t/p/w500/vH0IXldpTM8J3MCT35khoeUMb5E.jpg",
            "vote": 7.0,
            "description": "西虹市富豪马成钢与妻子春兰……",
        },
    }


def tv_full_payload(subscribe_id: int = 202, season: int = 2) -> dict[str, Any]:
    """完整 MediaInfo.to_dict() 形态的电视剧订阅事件。"""
    return {
        "subscribe_id": subscribe_id,
        "idempotency_key": f"subscribe.added:{subscribe_id}:themoviedb:231620:def:v1",
        "username": "admin",
        "mediainfo": {
            "type": "电视剧",
            "title": "三体",
            "original_title": "Three-Body",
            "year": "2024",
            "season": season,
            "tmdb_id": 231620,
            "douban_id": "35295958",
            "poster_path": "https://images.tmdb.org/t/p/w500/santi.jpg",
            "backdrop_path": "https://images.tmdb.org/t/p/w500/santi-bg.jpg",
            "media_source": "themoviedb",
            "media_id": "231620",
        },
    }


# ---------------------------------------------------------------------------
# 1. 事件字段解析
# ---------------------------------------------------------------------------
def test_extract_supports_v3_fallback_and_full_mediainfo_payloads():
    movie, reason = extract_host_subscribe_payload(FakeEvent("subscribe.added", movie_payload()))
    assert reason == ""
    assert movie is not None
    assert movie["title"] == "抓娃娃"
    assert movie["media_type"] == "movie"
    assert movie["year"] == 2024
    assert movie["season"] is None
    assert movie["tmdb_id"] == 1299537
    assert movie["douban_id"] is None
    assert movie["poster"].endswith("dXjYk7fnA6HNqhJHTnmeD6rV4Aw.jpg")
    assert movie["host_subscribe_id"] == "101"

    tv, reason = extract_host_subscribe_payload(tv_full_payload())
    assert reason == ""
    assert tv is not None
    assert tv["title"] == "三体"
    assert tv["media_type"] == "tv"
    assert tv["season"] == 2
    assert tv["tmdb_id"] == 231620
    assert tv["douban_id"] == "35295958"
    assert tv["poster"].endswith("santi.jpg")

    assert normalize_host_media_type("电影") == "movie"
    assert normalize_host_media_type("电视剧") == "tv"
    assert normalize_host_media_type("TV") == "tv"
    assert normalize_host_media_type("音乐") == ""


def test_extract_derives_douban_id_and_ignores_music():
    douban_event = {
        "subscribe_id": 7,
        "mediainfo": {
            "name": "漫长的季节",
            "type": "电视剧",
            "year": "2023",
            "season": 1,
            "media_source": "douban",
            "media_id": "35436978",
            "poster": "https://img.example/poster.jpg",
        },
    }
    parsed, reason = extract_host_subscribe_payload(douban_event)
    assert reason == "" and parsed is not None
    assert parsed["douban_id"] == "35436978"
    assert parsed["tmdb_id"] is None

    music_event = {
        "subscribe_id": 8,
        "mediainfo": {
            "name": "五月天",
            "type": "音乐",
            "year": "2026",
            "media_source": "doubanmusic",
            "media_id": "1",
        },
    }
    parsed_music, reason = extract_host_subscribe_payload(music_event)
    assert parsed_music is None
    assert "非影视" in reason


# ---------------------------------------------------------------------------
# 2. 自动创建与字段映射
# ---------------------------------------------------------------------------
def test_movie_subscription_created_with_defaults_and_logs(env):
    service, sub_service, _store, logger = env
    result = service.handle_event(FakeEvent("subscribe.added", movie_payload(501)))
    assert result["status"] == "created"
    created = result["subscription"]
    assert created["title"] == "抓娃娃"
    assert created["media_type"] == "movie"
    assert created["year"] == 2024
    assert created["season"] is None
    assert created["tmdb_id"] == 1299537
    assert created["douban_id"] is None
    assert created["poster"].endswith("dXjYk7fnA6HNqhJHTnmeD6rV4Aw.jpg")
    assert created["status"] == "active" and created["enabled"] is True
    assert created["auto_transfer"] is True
    assert created["sources"] == ["pansou", "tg_channel"]
    assert created["cloud_types"] == ["115"]
    # 不固化账号与目录：执行时由 TransferService 按当前默认转存配置解析
    assert created["account_id"] == "" and created["target_path"] == ""

    listed = sub_service.list()
    assert listed["total"] == 1
    assert any("PanHub 自动联动创建网盘订阅成功" in msg for msg in logger.messages("info"))
    assert any("host_subscribe_id=501" in msg for msg in logger.messages("info"))


def test_tv_subscription_with_season_created_and_default_path_resolution(env):
    service, sub_service, _store, logger = env
    result = service.handle_event(FakeEvent("subscribe.added", tv_full_payload(601, season=2)))
    assert result["status"] == "created"
    created = result["subscription"]
    assert created["title"] == "三体"
    assert created["media_type"] == "tv"
    assert created["season"] == 2
    assert created["year"] == 2024
    assert created["tmdb_id"] == 231620
    assert created["douban_id"] == "35295958"
    assert created["poster"].endswith("santi.jpg")

    # 验证空账号/目录在转存执行时会动态沿用 PanHub 当前默认配置
    transfer = TransferService(
        service.config,
        service.store,
        registry=None,
        session_resolver=lambda provider, account_id: None,
        accounts_provider=lambda: [],
    )
    base_movie, _ = transfer._resolve_target_path({
        "media_type": "movie", "target_path": created["target_path"],
    })
    base_tv, _ = transfer._resolve_target_path({
        "media_type": "tv", "target_path": created["target_path"],
    })
    assert base_movie == "/影视/电影"
    assert base_tv == "/影视/剧集"
    assert sub_service.list()["total"] == 1
    assert any("media_type=tv" in msg and "season=2" in msg for msg in logger.messages("info"))


def test_missing_ids_falls_back_to_title_year_and_type(env):
    service, sub_service, _store, logger = env
    event = {
        "subscribe_id": 701,
        "mediainfo": {
            "name": "无标识电影",
            "type": "电影",
            "year": "2021",
            "season": None,
            "media_source": "",
            "media_id": "",
            "poster": "",
        },
    }
    result = service.handle_event(FakeEvent("subscribe.added", event))
    assert result["status"] == "created"
    created = result["subscription"]
    assert created["title"] == "无标识电影"
    assert created["year"] == 2021
    assert created["media_type"] == "movie"
    assert created["tmdb_id"] is None and created["douban_id"] is None
    assert sub_service.list()["total"] == 1

    duplicate = service.handle_event(FakeEvent("subscribe.added", {**event, "subscribe_id": 702}))
    assert duplicate["status"] == "skipped"
    assert duplicate["reason"] == "exists"
    assert duplicate["matched_by"] in {"dedupe_key", "identity"}
    assert sub_service.list()["total"] == 1
    assert any("PanHub 自动联动跳过" in msg for msg in logger.messages("info"))


# ---------------------------------------------------------------------------
# 3. 幂等去重与季维度
# ---------------------------------------------------------------------------
def test_duplicate_trigger_is_idempotent_and_logged(env):
    service, sub_service, _store, logger = env
    first = service.handle_event(FakeEvent("subscribe.added", tv_full_payload(801, season=1)))
    assert first["status"] == "created" and first["subscription"]["id"]
    second = service.handle_event(FakeEvent("subscribe.added", tv_full_payload(802, season=1)))
    assert second["status"] == "skipped"
    assert second["reason"] == "exists"
    assert second["matched_by"] in {"dedupe_key", "identity"}
    assert second["subscription"]["id"] == first["subscription"]["id"]
    assert sub_service.list()["total"] == 1
    skipped_logs = [msg for msg in logger.messages("info") if "PanHub 自动联动跳过" in msg]
    assert skipped_logs and "already" not in skipped_logs[0]

    # 同一部剧不同季应各自建立订阅
    third = service.handle_event(FakeEvent("subscribe.added", tv_full_payload(803, season=3)))
    assert third["status"] == "created"
    assert third["subscription"]["season"] == 3
    assert sub_service.list()["total"] == 2


def test_duplicate_after_id_missing_matches_existing_title_year_identity(env):
    service, sub_service, _store, _logger = env
    first = service.handle_event(FakeEvent("subscribe.added", movie_payload(901)))
    assert first["status"] == "created"
    no_ids = {
        "subscribe_id": 902,
        "mediainfo": {
            "name": "抓娃娃",
            "type": "电影",
            "year": "2024",
            "media_source": "",
            "media_id": "",
        },
    }
    second = service.handle_event(FakeEvent("subscribe.added", no_ids))
    assert second["status"] == "skipped"
    assert second["subscription"]["id"] == first["subscription"]["id"]
    assert sub_service.list()["total"] == 1


# ---------------------------------------------------------------------------
# 4. 开关、异常隔离与宿主无感
# ---------------------------------------------------------------------------
def test_disabled_plugin_or_auto_switch_does_not_create(tmp_path: Path):
    service, sub_service, store, logger = build_service(tmp_path / "disabled", enabled=False)
    try:
        result = service.handle_event(FakeEvent("subscribe.added", movie_payload()))
        assert result["status"] == "disabled"
        assert sub_service.list()["total"] == 0
    finally:
        store.close()

    service2, sub_service2, store2, _logger2 = build_service(
        tmp_path / "switch-off", auto_sync_host_subscribe=False,
    )
    try:
        result2 = service2.handle_event(FakeEvent("subscribe.added", movie_payload()))
        assert result2["status"] == "disabled"
        assert sub_service2.list()["total"] == 0
    finally:
        store2.close()


def test_exceptions_isolated_and_logged(env):
    service, _sub_service, _store, logger = env

    class BrokenSubscriptionService:
        def create(self, payload: dict[str, Any]) -> dict[str, Any]:
            raise RuntimeError("模拟数据库异常")

    broken = HostSubscribeSyncService(
        service.config, service.store, BrokenSubscriptionService(), logger=logger,
    )
    result = broken.handle_event(FakeEvent("subscribe.added", movie_payload(1001)))
    assert result["status"] == "error"
    assert "模拟数据库异常" in result["error"]
    assert any("PanHub 自动联动创建网盘订阅异常" in msg for msg in logger.messages("warning"))

    class BrokenStore:
        def ensure_initialized(self) -> None:
            return None

        def list_subscriptions(self, **_kwargs: Any):
            raise RuntimeError("模拟查询异常")

    broken_store = HostSubscribeSyncService(
        service.config, BrokenStore(), service.subscription_service, logger=logger,
    )
    result2 = broken_store.handle_event(FakeEvent("subscribe.added", movie_payload(1002)))
    assert result2["status"] == "error"
    assert "模拟查询异常" in result2["error"]

    # 畸形事件同样不得抛给宿主
    result3 = service.handle_event(object())
    assert result3["status"] == "ignored"


def test_plugin_handler_creates_subscription_and_is_host_safe(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    plugin = PanHub()
    plugin.init_plugin({
        "enabled": True,
        "life_events": {"enabled": False},
        "subscriptions": {"enabled": True, "notify": False},
    })
    try:
        assert plugin._host_subscribe_sync is not None
        result = plugin._handle_host_subscribe_added(FakeEvent("subscribe.added", movie_payload(1101)))
        assert result["status"] == "created"
        assert plugin._subscription_service.list()["total"] == 1

        duplicate = plugin._handle_host_subscribe_added(
            FakeEvent("subscribe.added", movie_payload(1102)),
        )
        assert duplicate["status"] == "skipped"
        assert plugin._subscription_service.list()["total"] == 1

        # 插件禁用后处理器直接忽略
        plugin._enabled = False
        assert plugin._handle_host_subscribe_added(
            FakeEvent("subscribe.added", tv_full_payload(1103)),
        ) is None
        assert plugin._subscription_service.list()["total"] == 1
    finally:
        plugin.stop_service()

    # 服务内部炸掉也不得抛给宿主
    plugin2 = PanHub()
    plugin2._enabled = True

    class ExplodingService:
        def handle_event(self, _event: Any) -> Any:
            raise RuntimeError("boom")

    plugin2._host_subscribe_sync = ExplodingService()  # type: ignore[assignment]
    assert plugin2._handle_host_subscribe_added(movie_payload()) is None


# ---------------------------------------------------------------------------
# 5. 配置字段（顶层为主，嵌套回退）与事件注册
# ---------------------------------------------------------------------------
def test_auto_sync_config_defaults_and_nested_fallback():
    cfg = PanHubConfig()
    assert cfg.auto_sync_host_subscribe is True
    assert cfg.public_dict()["auto_sync_host_subscribe"] is True

    assert PanHubConfig(auto_sync_host_subscribe=False).public_dict()[
        "auto_sync_host_subscribe"
    ] is False
    assert PanHubConfig(auto_sync_host_subscribe="false").auto_sync_host_subscribe is False
    assert PanHubConfig(auto_sync_host_subscribe="true").auto_sync_host_subscribe is True

    for section in ("subscriptions", "subscription", "discover"):
        nested = PanHubConfig(**{section: {"auto_sync_host_subscribe": False}})
        assert nested.auto_sync_host_subscribe is False
        assert nested.public_dict()["auto_sync_host_subscribe"] is False

    # 顶层显式值优先于嵌套旧字段
    top_wins = PanHubConfig(
        auto_sync_host_subscribe=True,
        subscriptions={"auto_sync_host_subscribe": False},
    )
    assert top_wins.auto_sync_host_subscribe is True


def test_plugin_config_save_and_legacy_nested_read(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "cfg-data"))
    plugin = PanHub()
    plugin.init_plugin({
        "enabled": True,
        "subscriptions": {"enabled": True, "auto_sync_host_subscribe": False},
        "life_events": {"enabled": False},
    })
    try:
        assert plugin._config.auto_sync_host_subscribe is False
        assert plugin._public_config()["auto_sync_host_subscribe"] is False
        response = plugin.api_save_config({"auto_sync_host_subscribe": True})
        assert response["code"] == 0, response
        assert plugin._config.auto_sync_host_subscribe is True
        assert plugin._public_config()["auto_sync_host_subscribe"] is True
        assert plugin._dump_config()["auto_sync_host_subscribe"] is True

        response2 = plugin.api_save_config({"auto_sync_host_subscribe": False})
        assert response2["code"] == 0, response2
        assert plugin._public_config()["auto_sync_host_subscribe"] is False
    finally:
        plugin.stop_service()


def _install_fake_subscribe_event_modules(monkeypatch, manager: Any) -> None:
    app_mod = types.ModuleType("app")
    app_mod.__path__ = []  # type: ignore[attr-defined]
    core_mod = types.ModuleType("app.core")
    core_mod.__path__ = []  # type: ignore[attr-defined]
    event_mod = types.ModuleType("app.core.event")
    event_mod.eventmanager = manager  # type: ignore[attr-defined]
    schemas_mod = types.ModuleType("app.schemas")
    schemas_mod.__path__ = []  # type: ignore[attr-defined]
    types_mod = types.ModuleType("app.schemas.types")

    class EventType:
        SubscribeAdded = "subscribe.added"
        WebhookMessage = "WebhookMessage"

        def __init__(self) -> None:
            pass

    # 使用可属性访问的类即可
    types_mod.EventType = EventType  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app", app_mod)
    monkeypatch.setitem(sys.modules, "app.core", core_mod)
    monkeypatch.setitem(sys.modules, "app.core.event", event_mod)
    monkeypatch.setitem(sys.modules, "app.schemas", schemas_mod)
    monkeypatch.setitem(sys.modules, "app.schemas.types", types_mod)


def test_plugin_subscribe_added_event_registration_listener_decorator_and_guards(monkeypatch):
    class ListenerManager:
        def __init__(self) -> None:
            self.added: list[tuple[Any, Any]] = []
            self.removed: list[tuple[Any, Any]] = []

        def add_event_listener(self, event_type: Any, handler: Any) -> None:
            self.added.append((event_type, handler))

        def remove_event_listener(self, event_type: Any, handler: Any) -> None:
            self.removed.append((event_type, handler))

    listener_manager = ListenerManager()
    _install_fake_subscribe_event_modules(monkeypatch, listener_manager)
    plugin = PanHub()
    plugin._enabled = True
    plugin._config = PanHubConfig()
    assert plugin._register_host_subscribe_event() is True
    assert listener_manager.added == [
        ("subscribe.added", plugin._handle_host_subscribe_added)
    ]
    plugin._unregister_host_subscribe_event()
    assert listener_manager.removed == [
        ("subscribe.added", plugin._handle_host_subscribe_added)
    ]

    class DecoratorManager:
        def __init__(self) -> None:
            self.register_calls: list[Any] = []
            self.handlers: list[Any] = []
            self.unregistered: list[tuple[Any, Any]] = []

        def register(self, event_type: Any, priority: Any = None):
            self.register_calls.append(event_type)

            def decorator(fn):
                self.handlers.append(fn)
                return fn

            return decorator

        def unregister(self, event_type: Any, handler: Any) -> None:
            self.unregistered.append((event_type, handler))

    decorator_manager = DecoratorManager()
    _install_fake_subscribe_event_modules(monkeypatch, decorator_manager)
    plugin2 = PanHub()
    plugin2._enabled = True
    plugin2._config = PanHubConfig()
    assert plugin2._register_host_subscribe_event() is True
    assert decorator_manager.register_calls == ["subscribe.added"]
    assert decorator_manager.handlers == [plugin2._handle_host_subscribe_added]
    plugin2._unregister_host_subscribe_event()
    assert decorator_manager.unregistered[0][0] == "subscribe.added"

    disabled_manager = ListenerManager()
    _install_fake_subscribe_event_modules(monkeypatch, disabled_manager)
    disabled = PanHub()
    disabled._enabled = False
    assert disabled._register_host_subscribe_event() is False
    assert disabled_manager.added == []

    switch_off = PanHub()
    switch_off._enabled = True
    switch_off._config = PanHubConfig(auto_sync_host_subscribe=False)
    assert switch_off._register_host_subscribe_event() is False
    assert disabled_manager.added == []
