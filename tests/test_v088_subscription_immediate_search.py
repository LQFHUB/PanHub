# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.8.8：新增活跃网盘订阅后后台异步立即搜索与并发防重测试。"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from panhub import PanHub
from panhub.core.asset_store import AssetStore
from panhub.core.models import PanHubConfig, SubscriptionsConfig, TransferConfig
from panhub.services.host_subscribe_sync import HostSubscribeSyncService
from panhub.services.subscriptions import SubscriptionService

GB = 1024 * 1024 * 1024


class RecordingLogger:
    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def _record(self, level: str, msg: Any, *args: Any, **kwargs: Any) -> None:
        try:
            text = str(msg) % args if args else str(msg)
        except Exception:
            text = f"{msg} {args}"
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


class FakeSearchService:
    def __init__(
        self,
        items: list[dict[str, Any]] | None = None,
        *,
        error: Exception | None = None,
        release_event: threading.Event | None = None,
    ) -> None:
        self.items = list(items or [])
        self.error = error
        self.release_event = release_event
        self.calls: list[Any] = []
        self.started = threading.Event()
        self._lock = threading.Lock()

    def search(self, request: Any) -> dict[str, Any]:
        with self._lock:
            self.calls.append(request)
        self.started.set()
        if self.release_event is not None:
            self.release_event.wait(timeout=5.0)
        if self.error is not None:
            raise self.error
        return {"items": [dict(item) for item in self.items], "total": len(self.items), "errors": []}


class FakeTransferService:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.calls.append(dict(payload))
            return {"record": {"id": f"transfer-{len(self.calls)}", "status": "success"}}


def make_item(title: str, share_code: str = "imm1", year: int = 2024) -> dict[str, Any]:
    url = f"https://115.com/s/{share_code}?password=abcd"
    return {
        "title": title,
        "resource_type": "115",
        "cloud_type": "115",
        "url": url,
        "share_url": url,
        "password": "abcd",
        "share_code": share_code,
        "source": "pansou",
        "size_bytes": 2 * GB,
        "size_text": "2GB",
        "media_type": "movie",
        "year": year,
        "tags": ["1080P"],
        "provider": "p115",
    }


def make_config(**overrides: Any) -> PanHubConfig:
    params: dict[str, Any] = {
        "enabled": True,
        "life_events": {"enabled": False},
        "subscriptions": SubscriptionsConfig(
            enabled=True,
            auto_transfer=True,
            notify=False,
            sources=["pansou"],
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


def build_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    items: list[dict[str, Any]] | None = None,
    search_error: Exception | None = None,
    release_event: threading.Event | None = None,
):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    config = make_config()
    store = AssetStore(tmp_path / "panhub-v088.db")
    store.initialize()
    search = FakeSearchService(items, error=search_error, release_event=release_event)
    transfer = FakeTransferService()
    service = SubscriptionService(config, store, search, transfer)
    return service, store, search, transfer, logger


def movie_event(subscribe_id: int = 101, title: str = "抓娃娃", year: int = 2024) -> dict[str, Any]:
    return {
        "subscribe_id": subscribe_id,
        "mediainfo": {
            "name": title,
            "type": "电影",
            "year": str(year),
            "media_source": "themoviedb",
            "media_id": "1299537",
            "poster": "https://images.tmdb.org/t/p/w500/demo.jpg",
        },
    }


def _make_plugin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> PanHub:
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {"enabled": False},
        "search": {"pansou_enabled": False, "tg_enabled": False},
        "subscriptions": {"enabled": True, "auto_transfer": True, "notify": False, "sources": ["pansou"], "cloud_types": ["115"]},
        "notify": {"enabled": False},
    })
    return instance


# ---------------------------------------------------------------------------
# 1. API 创建立即异步触发且接口不阻塞
# ---------------------------------------------------------------------------
def test_api_create_triggers_background_search_without_blocking(monkeypatch, tmp_path):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        release = threading.Event()
        search = FakeSearchService(
            [make_item("抓娃娃 2024 1080p WEB-DL", share_code="api1", year=2024)],
            release_event=release,
        )
        transfer = FakeTransferService()
        sub_service = instance._subscription_service
        sub_service.search_service = search
        sub_service.transfer_service = transfer

        started_at = time.monotonic()
        created = instance.api_create_subscription({
            "title": "抓娃娃",
            "media_type": "movie",
            "year": 2024,
            "sources": ["pansou"],
            "cloud_types": ["115"],
            "auto_transfer": True,
            "enabled": True,
        })
        elapsed = time.monotonic() - started_at
        assert created["code"] == 0, created
        # 后台搜索仍被阻塞时，创建接口必须已经立即返回
        assert elapsed < 0.5, f"创建接口被后台搜索阻塞: {elapsed:.3f}s"
        sub_id = created["data"]["subscription"]["id"]
        assert search.started.wait(2.0), "后台立即搜索未启动"

        release.set()
        assert sub_service.wait_immediate_searches(5.0)
        updated = sub_service.get(sub_id)
        assert updated["run_count"] == 1
        assert updated["transferred_count"] == 1
        assert len(search.calls) == 1
        assert search.calls[0].keyword == "抓娃娃"
        assert "2024" not in search.calls[0].keyword
        assert len(transfer.calls) == 1

        infos = "\n".join(logger.messages("info"))
        assert "PanHub 新增订阅触发后台立即搜索开始" in infos
        assert "PanHub 新增订阅触发后台立即搜索完成" in infos
        assert f"sub_id={sub_id}" in infos
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 2. MoviePilot 宿主联动新建自动异步触发；幂等跳过不重复触发
# ---------------------------------------------------------------------------
def test_host_subscribe_create_triggers_immediate_search(monkeypatch, tmp_path):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    config = make_config()
    store = AssetStore(tmp_path / "host-v088.db")
    store.initialize()
    search = FakeSearchService([make_item("抓娃娃 2024 1080p WEB-DL", share_code="host1", year=2024)])
    transfer = FakeTransferService()
    sub_service = SubscriptionService(config, store, search, transfer)
    host_logger = RecordingLogger()
    host = HostSubscribeSyncService(config, store, sub_service, logger=host_logger)
    try:
        result = host.handle_event({"event_data": movie_event(501)})
        assert result["status"] == "created", result
        sub_id = result["subscription"]["id"]
        assert sub_service.wait_immediate_searches(5.0)
        updated = sub_service.get(sub_id)
        assert updated["run_count"] == 1
        assert updated["transferred_count"] == 1
        assert len(search.calls) == 1
        assert len(transfer.calls) == 1
        infos = "\n".join(logger.messages("info"))
        assert "PanHub 新增订阅触发后台立即搜索开始" in infos
        assert "PanHub 新增订阅触发后台立即搜索完成" in infos
        assert any("PanHub 自动联动创建网盘订阅成功" in msg for msg in host_logger.messages("info"))
    finally:
        store.close()


def test_host_subscribe_idempotent_skip_does_not_retrigger(monkeypatch, tmp_path):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    config = make_config()
    store = AssetStore(tmp_path / "host-skip-v088.db")
    store.initialize()
    search = FakeSearchService([make_item("抓娃娃 2024 1080p WEB-DL", share_code="host2", year=2024)])
    transfer = FakeTransferService()
    sub_service = SubscriptionService(config, store, search, transfer)
    trigger_calls: list[str] = []
    original_trigger = sub_service.trigger_immediate_search

    def spy_trigger(sub_id: str, *, reason: str = "create") -> bool:
        trigger_calls.append(str(sub_id))
        return original_trigger(sub_id, reason=reason)

    sub_service.trigger_immediate_search = spy_trigger  # type: ignore[method-assign]
    host = HostSubscribeSyncService(config, store, sub_service, logger=RecordingLogger())
    try:
        first = host.handle_event({"event_data": movie_event(601)})
        assert first["status"] == "created"
        assert sub_service.wait_immediate_searches(5.0)
        assert len(search.calls) == 1
        assert len(trigger_calls) == 1
        run_count = sub_service.get(first["subscription"]["id"])["run_count"]

        # 同一影片再次收到宿主事件 -> 幂等跳过，不创建也不触发后台搜索
        second = host.handle_event({"event_data": movie_event(602)})
        assert second["status"] == "skipped"
        assert second["reason"] == "exists"
        assert sub_service.wait_immediate_searches(1.0)
        assert len(search.calls) == 1
        assert len(trigger_calls) == 1
        assert sub_service.get(first["subscription"]["id"])["run_count"] == run_count
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 3. 同 subscription_id 并发防重（后台搜索 vs 再次触发 / 手动 / run_all）
# ---------------------------------------------------------------------------
def test_same_subscription_concurrency_guard_prevents_duplicate_search_and_transfer(monkeypatch, tmp_path):
    release = threading.Event()
    service, store, search, transfer, logger = build_service(
        tmp_path,
        monkeypatch,
        items=[make_item("流浪地球2 2023 1080p WEB-DL", share_code="conc1", year=2023)],
        release_event=release,
    )
    try:
        sub = service.create({
            "title": "流浪地球2",
            "media_type": "movie",
            "year": 2023,
            "auto_transfer": True,
        })
        sub_id = sub["id"]
        assert service.trigger_immediate_search(sub_id, reason="test") is True
        assert search.started.wait(2.0), "首次后台立即搜索未启动"

        # 在途期间再次触发、手动立即追更与定时批量都应被防重跳过
        assert service.trigger_immediate_search(sub_id, reason="test") is False
        manual = service.run(sub_id, force=True)
        assert manual["status"] == "skipped"
        assert manual["transferred"] == 0
        assert manual["searched"] == 0
        aggregate = service.run_all()
        assert aggregate["runs"] and aggregate["runs"][0]["status"] == "skipped"
        assert aggregate["total_transferred"] == 0

        release.set()
        assert service.wait_immediate_searches(5.0)
        assert len(search.calls) == 1
        assert len(transfer.calls) == 1
        updated = service.get(sub_id)
        assert updated["run_count"] == 1
        assert updated["transferred_count"] == 1
        infos = "\n".join(logger.messages("info"))
        assert "PanHub 新增订阅触发后台立即搜索跳过" in infos
        assert "reason=already_running" in infos
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 4. 禁用 / 暂停状态不触发
# ---------------------------------------------------------------------------
def test_inactive_subscription_does_not_trigger_immediate_search(monkeypatch, tmp_path):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        search = FakeSearchService([make_item("暂停影片 2024 1080p WEB-DL", share_code="off1", year=2024)])
        transfer = FakeTransferService()
        sub_service = instance._subscription_service
        sub_service.search_service = search
        sub_service.transfer_service = transfer

        paused = instance.api_create_subscription({
            "title": "暂停影片",
            "media_type": "movie",
            "year": 2024,
            "status": "paused",
            "sources": ["pansou"],
            "cloud_types": ["115"],
        })
        assert paused["code"] == 0, paused
        assert paused["data"]["subscription"]["status"] == "paused"
        assert paused["data"]["subscription"]["enabled"] is False
        assert sub_service.wait_immediate_searches(1.0)
        assert search.calls == []
        assert transfer.calls == []
        infos = "\n".join(logger.messages("info"))
        assert "PanHub 新增订阅触发后台立即搜索跳过" in infos
        assert "reason=inactive" in infos

        # 直接对暂停订阅调用触发入口同样不执行
        assert sub_service.trigger_immediate_search(paused["data"]["subscription"]["id"]) is False
        assert search.calls == []
    finally:
        instance.stop_service()


def test_enabled_false_create_does_not_trigger(monkeypatch, tmp_path):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        search = FakeSearchService([make_item("禁用影片 2024 1080p", share_code="off2", year=2024)])
        sub_service = instance._subscription_service
        sub_service.search_service = search
        sub_service.transfer_service = FakeTransferService()
        created = instance.api_create_subscription({
            "title": "禁用影片",
            "media_type": "movie",
            "year": 2024,
            "enabled": False,
            "sources": ["pansou"],
            "cloud_types": ["115"],
        })
        assert created["code"] == 0, created
        assert created["data"]["subscription"]["enabled"] is False
        assert sub_service.wait_immediate_searches(1.0)
        assert search.calls == []
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 5. 搜索异常 / 后台异常不影响创建返回与宿主回调
# ---------------------------------------------------------------------------
def test_search_exception_does_not_affect_create_response(monkeypatch, tmp_path):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        search = FakeSearchService(error=RuntimeError("模拟搜索源爆炸"))
        sub_service = instance._subscription_service
        sub_service.search_service = search
        sub_service.transfer_service = FakeTransferService()

        created = instance.api_create_subscription({
            "title": "异常影片",
            "media_type": "movie",
            "year": 2024,
            "sources": ["pansou"],
            "cloud_types": ["115"],
        })
        assert created["code"] == 0, created
        sub_id = created["data"]["subscription"]["id"]
        assert sub_service.wait_immediate_searches(5.0)
        updated = sub_service.get(sub_id)
        assert updated["run_count"] == 1
        assert updated["last_run_status"] == "failed"
        assert "模拟搜索源爆炸" in (updated["last_error"] or "")
        infos = "\n".join(logger.messages("info"))
        assert "PanHub 新增订阅触发后台立即搜索完成" in infos
        assert "status=failed" in infos
        assert "errors=1" in infos
    finally:
        instance.stop_service()


def test_background_worker_exception_is_isolated_and_logged(monkeypatch, tmp_path):
    service, store, _search, _transfer, logger = build_service(tmp_path, monkeypatch)
    try:
        sub = service.create({"title": "后台异常影片", "media_type": "movie", "year": 2024})

        def explode(_sub_id: str) -> dict[str, Any]:
            raise RuntimeError("模拟后台 worker 崩溃")

        service.run_one = explode  # type: ignore[method-assign]
        assert service.trigger_immediate_search(sub["id"]) is True
        assert service.wait_immediate_searches(5.0)
        warnings = "\n".join(logger.messages("warning"))
        assert "PanHub 新增订阅触发后台立即搜索异常" in warnings
        assert "模拟后台 worker 崩溃" in warnings
        assert service.is_run_in_flight(sub["id"]) is False
    finally:
        store.close()


def test_host_event_survives_background_search_exception(monkeypatch, tmp_path):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    config = make_config()
    store = AssetStore(tmp_path / "host-err-v088.db")
    store.initialize()
    search = FakeSearchService(error=RuntimeError("宿主联动搜索失败"))
    sub_service = SubscriptionService(config, store, search, FakeTransferService())
    host = HostSubscribeSyncService(config, store, sub_service, logger=RecordingLogger())
    try:
        result = host.handle_event({"event_data": movie_event(701)})
        assert result["status"] == "created"
        assert sub_service.wait_immediate_searches(5.0)
        assert sub_service.get(result["subscription"]["id"])["last_run_status"] == "failed"
    finally:
        store.close()
