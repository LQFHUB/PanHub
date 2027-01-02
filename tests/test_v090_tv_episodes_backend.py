# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.0 后端：剧集总集数/115 实际集数追更闭环、同分享增量拉取、
电影优先 4K/Remux 与默认不洗版测试。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from panhub import PanHub
from panhub.core.asset_store import (
    SCHEMA_VERSION,
    AssetStore,
    _MIGRATION_1,
    _MIGRATION_2,
    _MIGRATION_3,
    _MIGRATION_4,
    _MIGRATION_5,
)
from panhub.core.models import AuthSession, CloudFile, PageResult, PanHubConfig, ProviderCapabilities, SubscriptionsConfig, TransferConfig, TransferRequest, TransferResult
from panhub.search.matching import parse_episode_numbers, parse_quality_info
from panhub.services.host_subscribe_sync import HostSubscribeSyncService
from panhub.services.subscriptions import (
    SubscriptionService,
    normalize_quality_rules,
)
from panhub.services.tmdb_episodes import TmdbEpisodeClient
from panhub.services.transfer import TransferService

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

    def all_text(self) -> str:
        return "\n".join(text for _lvl, text in self.records)


class FakeSearchService:
    def __init__(self, items: list[dict[str, Any]] | None = None) -> None:
        self.items = list(items or [])
        self.calls: list[Any] = []

    def search(self, request: Any) -> dict[str, Any]:
        self.calls.append(request)
        return {"items": [dict(item) for item in self.items], "total": len(self.items), "errors": []}


class FakeTransferService:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.files: list[dict[str, Any]] = []
        self.share_files: dict[str, list[dict[str, Any]]] = {}
        self.on_success: Any = None

    def list_remote_video_files(self, **_kwargs: Any) -> list[dict[str, Any]]:
        return [dict(item) for item in self.files]

    def list_share_files(self, url: str, password: str = "", account_id: Any = None) -> dict[str, Any]:
        files = self.share_files.get(url, self.share_files.get("*", []))
        return {"files": [dict(item) for item in files], "title": "分享"}

    def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(payload))
        index = len(self.calls)
        if callable(self.on_success):
            self.on_success(payload, index)
        return {"record": {"id": f"transfer-{index}", "status": "success"}}


class FakeTmdbClient:
    def __init__(self, count: int = 0, *, error: Exception | None = None) -> None:
        self.count = count
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def fetch_season_episode_count(self, **kwargs: Any) -> int:
        self.calls.append(dict(kwargs))
        if self.error is not None:
            raise self.error
        return self.count


def make_config() -> PanHubConfig:
    return PanHubConfig(
        enabled=True,
        life_events={"enabled": False},
        subscriptions=SubscriptionsConfig(
            enabled=True,
            auto_transfer=True,
            notify=False,
            sources=["pansou"],
            cloud_types=["115"],
        ),
        transfer=TransferConfig(
            enabled=True,
            default_account_id="acc1",
            default_target_path="/影视",
            movie_target_path="/影视/电影",
            tv_target_path="/影视/剧集",
            notify=False,
            auto_strm_sync=False,
        ),
    )


def make_item(title: str, share_code: str, *, media_type: str = "tv", year: int = 2024) -> dict[str, Any]:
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
        "media_type": media_type,
        "year": year,
        "tags": ["1080P"],
        "provider": "p115",
    }


def build_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    items: list[dict[str, Any]] | None = None,
    tmdb: FakeTmdbClient | None = None,
):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    store = AssetStore(tmp_path / "panhub-v090.db")
    store.initialize()
    search = FakeSearchService(items)
    transfer = FakeTransferService()
    service = SubscriptionService(
        make_config(), store, search, transfer,
        tmdb_client=tmdb if tmdb is not None else FakeTmdbClient(0),
    )
    return service, store, search, transfer, logger


# ---------------------------------------------------------------------------
# 1. 集号解析 / TMDB 季总集数 / 迁移
# ---------------------------------------------------------------------------
def test_parse_episode_numbers_common_naming_and_season_filter():
    assert parse_episode_numbers("三体 S01E05 1080p.mkv") == [5]
    assert parse_episode_numbers("三体 E06.mp4") == [6]
    assert parse_episode_numbers("三体 EP07.mkv") == [7]
    assert parse_episode_numbers("三体 第08集.mp4") == [8]
    assert parse_episode_numbers("三体 S01E01-E03.mkv") == [1, 2, 3]
    assert parse_episode_numbers("三体 S02E01.mkv", season=1) == []
    assert parse_episode_numbers("三体 S02E01.mkv", season=2) == [1]
    assert parse_episode_numbers("三体 第03集.txt") == []


def test_tmdb_season_episode_count_uses_host_key_and_proxy(monkeypatch):
    from panhub.search import discover as discover_module
    from panhub.services import tmdb_episodes

    captured: dict[str, Any] = {}

    class FakeHttp:
        def __init__(self, **kwargs: Any) -> None:
            captured["client_kwargs"] = kwargs

        def get_json(self, url: str, *, params: dict[str, Any], headers: dict[str, Any]) -> Any:
            captured["url"] = url
            captured["params"] = dict(params)
            captured["headers"] = dict(headers)
            if "search/tv" in url:
                return {"results": [{"id": 999}]}
            return {"episode_count": 24, "episodes": [{} for _ in range(24)]}

    settings = {
        "api_key": "host-tmdb-key",
        "bearer_token": "",
        "api_base": "https://api.themoviedb.org/3",
        "language": "zh-CN",
        "proxy": "http://127.0.0.1:7890",
        "configured": True,
    }
    monkeypatch.setattr(discover_module, "resolve_tmdb_settings", lambda *_a, **_k: settings)
    monkeypatch.setattr(tmdb_episodes, "SearchHttpClient", FakeHttp)

    client = TmdbEpisodeClient(make_config())
    assert client.fetch_season_episode_count(tmdb_id=123, season=1) == 24
    assert captured["url"] == "https://api.themoviedb.org/3/tv/123/season/1"
    assert captured["params"]["api_key"] == "host-tmdb-key"
    assert captured["client_kwargs"]["proxy"] == "http://127.0.0.1:7890"

    # 无 tmdb_id 时按标题+年份反查
    assert client.fetch_season_episode_count(tmdb_id=None, season=2, title="三体", year=2024, use_cache=False) == 24
    assert captured["url"] == "https://api.themoviedb.org/3/tv/999/season/2"


def test_create_tv_auto_fetches_tmdb_total_and_tmdb_failure_is_safe(monkeypatch, tmp_path):
    tmdb = FakeTmdbClient(12)
    service, store, _search, _transfer, _logger = build_service(tmp_path, monkeypatch, tmdb=tmdb)
    try:
        created = service.create({
            "title": "三体", "media_type": "tv", "season": 1, "tmdb_id": 231620,
        })
        assert created["total_episodes"] == 12
        assert created["start_episode"] == 1
        assert created["downloaded_episodes"] == []
        assert tmdb.calls and tmdb.calls[0]["tmdb_id"] == 231620
        assert tmdb.calls[0]["season"] == 1

        # 创建时手动指定 total_episodes 不被 TMDB 覆盖
        manual_calls = len(tmdb.calls)
        manual = service.create({
            "title": "手动集数剧", "media_type": "tv", "season": 1,
            "tmdb_id": 888, "total_episodes": 8,
        })
        assert manual["total_episodes"] == 8
        assert len(tmdb.calls) == manual_calls

        # TMDB 失败安全回退为 0，不阻断创建
        failing = FakeTmdbClient(error=RuntimeError("tmdb down"))
        service.tmdb_client = failing
        fallback = service.create({
            "title": "离线剧", "media_type": "tv", "season": 1, "tmdb_id": 777,
        })
        assert fallback["total_episodes"] == 0
    finally:
        store.close()


def test_legacy_v5_database_auto_alters_subscription_columns_preserving_data(tmp_path):
    db = tmp_path / "legacy_v5.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL)"
    )
    for version, script in (
        (1, _MIGRATION_1), (2, _MIGRATION_2), (3, _MIGRATION_3),
        (4, _MIGRATION_4), (5, _MIGRATION_5),
    ):
        conn.executescript(script)
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
            (version, 1700000000),
        )
    conn.execute(
        "INSERT INTO subscriptions(id, title, media_type, season, created_at, updated_at) "
        "VALUES ('legacy-sub', '老剧', 'tv', 1, 1700000000, 1700000000)"
    )
    conn.commit()
    conn.close()

    store = AssetStore(db)
    store.initialize()
    try:
        assert SCHEMA_VERSION == 6
        versions = {row["version"] for row in store.conn.execute("SELECT version FROM schema_migrations")}
        assert versions == {1, 2, 3, 4, 5, 6}
        cols = {row["name"] for row in store.conn.execute("PRAGMA table_info(subscriptions)")}
        assert {
            "total_episodes", "start_episode", "collected_episodes",
            "downloaded_episodes_json", "missing_episodes_json",
        }.issubset(cols)
        old = store.get_subscription("legacy-sub")
        assert old is not None
        assert old["title"] == "老剧"
        assert old["total_episodes"] == 0
        assert old["start_episode"] == 1
        assert old["collected_episodes"] == 0
        assert old["downloaded_episodes"] == []
        assert old["missing_episodes"] == []
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 2. 115 实际集数核对、齐集 completed、自定义起始集
# ---------------------------------------------------------------------------
def test_tv_full_series_existing_files_auto_complete_before_search(monkeypatch, tmp_path):
    service, store, search, transfer, logger = build_service(
        tmp_path, monkeypatch, tmdb=FakeTmdbClient(3),
    )
    try:
        sub = service.create({
            "title": "三体", "media_type": "tv", "season": 1, "tmdb_id": 231620,
            "auto_transfer": True,
        })
        assert sub["total_episodes"] == 3
        transfer.files = [
            {"name": "三体 S01E01.mkv", "file_id": "f1"},
            {"name": "三体 S01E02.mp4", "file_id": "f2"},
            {"name": "三体 第03集.mkv", "file_id": "f3"},
            {"name": "三体 S01E03.nfo", "file_id": "f4"},
        ]
        result = service.run(sub["id"])
        assert result["completed"] is True
        assert result["searched"] == 0
        assert search.calls == []
        assert transfer.calls == []
        updated = service.get(sub["id"])
        assert updated["status"] == "completed"
        assert updated["enabled"] is False
        assert updated["total_episodes"] == 3
        assert updated["collected_episodes"] == 3
        assert updated["downloaded_episodes"] == [1, 2, 3]
        assert updated["missing_episodes"] == []
        assert "[PanHub]" in logger.all_text() and "齐集自动结束订阅" in logger.all_text()
    finally:
        store.close()


def test_tv_custom_start_episode_only_counts_target_interval(monkeypatch, tmp_path):
    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, tmdb=FakeTmdbClient(8),
    )
    try:
        sub = service.create({
            "title": "长剧", "media_type": "tv", "season": 1, "tmdb_id": 1234,
            "start_episode": 5, "auto_transfer": True,
        })
        assert sub["start_episode"] == 5 and sub["total_episodes"] == 8
        transfer.files = [
            {"name": "长剧 S01E01.mkv", "file_id": "f1"},
            {"name": "长剧 S01E05.mkv", "file_id": "f5"},
            {"name": "长剧 S01E06.mkv", "file_id": "f6"},
            {"name": "长剧 S01E07.mkv", "file_id": "f7"},
        ]
        service.run(sub["id"])
        progress = service.get(sub["id"])
        assert progress["status"] == "active"
        assert progress["downloaded_episodes"] == [1, 5, 6, 7]
        assert progress["collected_episodes"] == 3
        assert progress["missing_episodes"] == [8]

        transfer.files.append({"name": "长剧 S01E08.mkv", "file_id": "f8"})
        result = service.run(sub["id"])
        assert result["completed"] is True
        done = service.get(sub["id"])
        assert done["status"] == "completed" and done["enabled"] is False
        assert done["collected_episodes"] == 4
        assert done["missing_episodes"] == []
        assert "齐集自动结束订阅" in logger.all_text()
    finally:
        store.close()


def test_tv_transfer_then_rescan_and_auto_complete(monkeypatch, tmp_path):
    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, tmdb=FakeTmdbClient(2),
    )
    try:
        sub = service.create({
            "title": "短剧", "media_type": "tv", "season": 1, "tmdb_id": 100,
            "auto_transfer": True,
        })
        transfer.files = [{"name": "短剧 S01E01.mkv", "file_id": "f1"}]

        def on_success(payload: dict[str, Any], _index: int) -> None:
            assert payload["media_type"] == "tv"
            transfer.files = [
                {"name": "短剧 S01E01.mkv", "file_id": "f1"},
                {"name": "短剧 S01E02.mkv", "file_id": "f2"},
            ]

        transfer.on_success = on_success
        service.search_service.items = [
            make_item("短剧 S01E01-E02 1080p WEB-DL", "short2"),
        ]
        result = service.run(sub["id"])
        assert result["transferred"] == 1
        assert result["completed"] is True
        assert len(transfer.calls) == 1
        done = service.get(sub["id"])
        assert done["status"] == "completed" and done["enabled"] is False
        assert done["collected_episodes"] == 2
        assert done["downloaded_episodes"] == [1, 2]
        assert "齐集自动结束订阅" in logger.all_text()
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 3. 同分享链接增量拉取 / 无新增跳过
# ---------------------------------------------------------------------------
def test_same_share_link_incremental_transfer_only_new_episode_files(monkeypatch, tmp_path):
    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, tmdb=FakeTmdbClient(4),
    )
    try:
        sub = service.create({
            "title": "追更剧", "media_type": "tv", "season": 1, "tmdb_id": 200,
            "auto_transfer": True,
        })
        url = "https://115.com/s/same1?password=abcd"
        item = make_item("追更剧 S01E01-E02 1080p WEB-DL", "same1")
        service.search_service.items = [item]
        share_old = [
            {"file_id": "e1", "name": "追更剧 S01E01.mkv"},
            {"file_id": "e2", "name": "追更剧 S01E02.mkv"},
        ]
        transfer.share_files[url] = share_old
        transfer.files = [{"name": "追更剧 S01E01.mkv"}, {"name": "追更剧 S01E02.mkv"}]

        first = service.run(sub["id"])
        assert first["transferred"] == 1
        assert transfer.calls[0].get("incremental") is not True
        assert service.get(sub["id"])["status"] == "active"

        # 同一分享新增 E03/E04；目标目录当前只有 E01/E02
        transfer.share_files[url] = share_old + [
            {"file_id": "e3", "name": "追更剧 S01E03.mkv"},
            {"file_id": "e4", "name": "追更剧 S01E04.mkv"},
        ]

        def on_success(payload: dict[str, Any], _index: int) -> None:
            if payload.get("incremental"):
                transfer.files = [
                    {"name": "追更剧 S01E01.mkv"},
                    {"name": "追更剧 S01E02.mkv"},
                    {"name": "追更剧 S01E03.mkv"},
                    {"name": "追更剧 S01E04.mkv"},
                ]

        transfer.on_success = on_success
        second = service.run(sub["id"])
        assert second["transferred"] == 1
        assert second["completed"] is True
        inc_call = transfer.calls[-1]
        assert inc_call["incremental"] is True
        assert inc_call["file_ids"] == ["e3", "e4"]
        assert inc_call["new_episodes"] == [3, 4]
        assert len(transfer.calls) == 2
        done = service.get(sub["id"])
        assert done["status"] == "completed"
        assert done["collected_episodes"] == 4
        assert "同分享链接检测到新增剧集" in logger.all_text()
    finally:
        store.close()


def test_same_share_link_without_new_episodes_skips_transfer_and_updates_last_seen(monkeypatch, tmp_path):
    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, tmdb=FakeTmdbClient(4),
    )
    try:
        sub = service.create({
            "title": "无新集剧", "media_type": "tv", "season": 1, "tmdb_id": 201,
            "auto_transfer": True,
        })
        url = "https://115.com/s/same2?password=abcd"
        transfer.files = [{"name": "无新集剧 S01E01.mkv"}]
        transfer.share_files[url] = [{"file_id": "e1", "name": "无新集剧 S01E01.mkv"}]
        service.search_service.items = [make_item("无新集剧 S01E01-E01 1080p WEB-DL", "same2")]
        first = service.run(sub["id"])
        assert first["transferred"] == 1
        assert len(transfer.calls) == 1
        hits_before, _ = store.list_subscription_hits(sub["id"])
        hit_before = hits_before[0]

        second = service.run(sub["id"])
        assert second["transferred"] == 0
        assert second["skipped_no_new_episodes"] == 1
        assert len(transfer.calls) == 1
        hits_after, _ = store.list_subscription_hits(sub["id"])
        assert hits_after[0]["last_seen_at"] >= hit_before["last_seen_at"]
        assert "同分享链接无新增剧集，跳过转存" in logger.all_text()
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 4. 电影优先 4K/Remux 排序、默认不洗版、自动 completed
# ---------------------------------------------------------------------------
def test_movie_quality_ranking_prefers_4k_remux_then_4k_and_remux():
    q_4k_remux = parse_quality_info("某电影 2024 2160p 4K Remux HDR")["quality_score"]
    q_4k_webdl = parse_quality_info("某电影 2024 2160p 4K WEB-DL")["quality_score"]
    q_1080_remux = parse_quality_info("某电影 2024 1080p Remux")["quality_score"]
    q_1080_webdl = parse_quality_info("某电影 2024 1080p WEB-DL")["quality_score"]
    q_1080_webrip = parse_quality_info("某电影 2024 1080p WEBRip")["quality_score"]
    assert q_4k_remux > q_4k_webdl > q_1080_remux > q_1080_webdl >= q_1080_webrip
    assert q_4k_remux - q_1080_webdl > 400


def test_movie_candidate_transfer_picks_4k_remux_first(monkeypatch, tmp_path):
    items = [
        make_item("测试电影 2024 1080p WEB-DL", "m1080", media_type="movie"),
        make_item("测试电影 2024 1080p Remux", "mremux", media_type="movie"),
        make_item("测试电影 2024 2160p WEB-DL", "m4k", media_type="movie"),
        make_item("测试电影 2024 2160p 4K Remux", "m4kremux", media_type="movie"),
    ]
    service, store, _search, transfer, _logger = build_service(
        tmp_path, monkeypatch, items=items,
    )
    try:
        sub = service.create({
            "title": "测试电影", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
        })
        assert sub["quality_rules"]["upgrade_enabled"] is False
        assert sub["quality_rules"]["prefer_4k"] is True
        assert sub["quality_rules"]["prefer_remux"] is True
        result = service.run(sub["id"])
        assert result["transferred"] == 1
        assert len(transfer.calls) == 1
        assert "m4kremux" in transfer.calls[0]["url"]
    finally:
        store.close()


def test_default_upgrade_disabled_completes_movie_after_success(monkeypatch, tmp_path):
    service, store, search, transfer, logger = build_service(
        tmp_path, monkeypatch,
        items=[make_item("流浪地球2 2024 1080p WEB-DL", "movie1", media_type="movie")],
    )
    try:
        sub = service.create({
            "title": "流浪地球2", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
        })
        first = service.run(sub["id"])
        assert first["transferred"] == 1
        assert first["completed"] is True
        updated = service.get(sub["id"])
        assert updated["status"] == "completed"
        assert updated["enabled"] is False
        assert "电影订阅转存完成且未开启洗版" in logger.all_text()

        # 后续每小时追更直接跳过，不再搜索/转存
        second = service.run(sub["id"])
        assert second["status"] == "skipped"
        assert second["searched"] == 0
        assert len(search.calls) == 1
        assert len(transfer.calls) == 1
    finally:
        store.close()


def test_movie_upgrade_enabled_keeps_active_and_allows_wash(monkeypatch, tmp_path):
    items = [make_item("洗版电影 2024 1080p WEB-DL", "wash1", media_type="movie")]
    service, store, search, transfer, _logger = build_service(
        tmp_path, monkeypatch, items=items,
    )
    try:
        sub = service.create({
            "title": "洗版电影", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
            "quality_rules": {"upgrade_enabled": True},
        })
        service.run(sub["id"])
        assert service.get(sub["id"])["status"] == "active"
        assert service.get(sub["id"])["enabled"] is True

        search.items = [make_item("洗版电影 2024 2160p Remux", "wash2", media_type="movie")]
        second = service.run(sub["id"])
        assert second["transferred"] == 1
        assert service.get(sub["id"])["status"] == "active"
        assert len(transfer.calls) == 2
    finally:
        store.close()


def test_default_upgrade_config_across_host_and_chart_and_api(monkeypatch, tmp_path):
    assert normalize_quality_rules({})["upgrade_enabled"] is False
    assert normalize_quality_rules({}, media_type="movie")["prefer_4k"] is True
    assert normalize_quality_rules({}, media_type="movie")["prefer_remux"] is True

    # 宿主联动 payload 默认不洗版
    host_cfg = make_config()
    store = AssetStore(tmp_path / "host.db")
    store.initialize()
    try:
        service = SubscriptionService(host_cfg, store, object(), object())
        host = HostSubscribeSyncService(host_cfg, store, service, logger=RecordingLogger())
        payload = host._build_create_payload({
            "title": "电影", "media_type": "movie", "year": 2024,
        })
        assert payload["quality_rules"]["upgrade_enabled"] is False
        assert payload["quality_rules"]["prefer_4k"] is True
        assert payload["quality_rules"]["prefer_remux"] is True
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 5. API 字段契约与 PUT/PATCH 路由
# ---------------------------------------------------------------------------
def test_api_subscription_episode_fields_and_put_patch_routes(monkeypatch, tmp_path):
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
        "subscriptions": {"enabled": True, "auto_transfer": True, "notify": False},
        "notify": {"enabled": False},
    })
    try:
        routes = instance.get_api()
        update_methods = {
            m.upper()
            for r in routes
            if r["path"] == "/subscriptions/{sub_id}"
            for m in r["methods"]
        }
        assert {"POST", "PUT", "PATCH"}.issubset(update_methods)

        created = instance.api_create_subscription({
            "title": "字段剧", "media_type": "tv", "season": 1,
            "status": "paused",
            "total_episodes": 12,
            "start_episode": 1,
            "collected_episodes": 2,
            "downloaded_episodes": [1, 2],
            "missing_episodes": [3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
        })
        assert created["code"] == 0, created
        sub = created["data"]["subscription"]
        assert sub["total_episodes"] == 12
        assert sub["start_episode"] == 1
        assert sub["collected_episodes"] == 2
        assert sub["downloaded_episodes"] == [1, 2]
        assert sub["missing_episodes"] == [3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
        sub_id = sub["id"]

        updated = instance.api_update_subscription(sub_id, {
            "start_episode": 5, "total_episodes": 8,
        })
        assert updated["code"] == 0, updated
        sub2 = updated["data"]["subscription"]
        assert sub2["start_episode"] == 5
        assert sub2["total_episodes"] == 8

        listed = instance.api_list_subscriptions(page=1, page_size=10)
        item = listed["data"]["items"][0]
        for key in (
            "total_episodes", "start_episode", "collected_episodes",
            "downloaded_episodes", "missing_episodes",
        ):
            assert key in item

        bad = instance.api_update_subscription(sub_id, {"start_episode": 0})
        assert bad["code"] == 4301
    finally:
        instance.stop_service()


def test_update_start_episode_smaller_reactivates_completed_subscription(monkeypatch, tmp_path):
    service, store, _search, transfer, _logger = build_service(
        tmp_path, monkeypatch, tmdb=FakeTmdbClient(6),
    )
    try:
        sub = service.create({
            "title": "重开剧", "media_type": "tv", "season": 1, "tmdb_id": 300,
            "start_episode": 4, "auto_transfer": True,
        })
        transfer.files = [
            {"name": f"重开剧 S01E0{i}.mkv"} for i in range(4, 7)
        ]
        service.run(sub["id"])
        assert service.get(sub["id"])["status"] == "completed"

        # 将 start_episode 改小，扩大目标区间，自动重新激活追更
        reopened = service.update(sub["id"], {"start_episode": 1})
        assert reopened["status"] == "active"
        assert reopened["enabled"] is True

        # 现有 115 文件只覆盖 4..6，目标 1..6 尚缺 1..3
        service.run(sub["id"])
        progress = service.get(sub["id"])
        assert progress["status"] == "active"
        assert progress["collected_episodes"] == 3
        assert progress["missing_episodes"] == [1, 2, 3]
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 6. 真实 TransferService 目录递归扫描集成
# ---------------------------------------------------------------------------
class DirectoryFakeProvider:
    provider_id = "p115"

    def __init__(self) -> None:
        self.capabilities = lambda: ProviderCapabilities(transfer=True, list_dir=True)
        self.tree = {
            "0": [{"file_id": "d-tv", "name": "剧集", "is_dir": True}],
            "d-tv": [
                {"file_id": "d-show", "name": "真实剧 S01", "is_dir": True},
                {"file_id": "f-other", "name": "别的剧 S01E01.mkv", "is_dir": False},
            ],
            "d-show": [
                {"file_id": "f1", "name": "S01E01.mkv", "is_dir": False},
                {"file_id": "f2", "name": "S01E02.mkv", "is_dir": False},
                {"file_id": "f3", "name": "S01E03.nfo", "is_dir": False},
            ],
        }
        self.sessions: list[Any] = []

    def _items(self, dir_id: str) -> list[dict[str, Any]]:
        return list(self.tree.get(str(dir_id), []))

    def find_by_path(self, session: Any, path: str) -> Any:
        self.sessions.append(session)
        if path.startswith("/剧集"):
            return CloudFile(provider="p115", file_id="d-tv", parent_id="0", name="剧集", is_dir=True)
        return None

    def list_dir(self, session: Any, dir_id: str, *, cursor: str | None = None, limit: int = 200) -> PageResult:
        items = [
            CloudFile(
                provider="p115",
                file_id=str(raw["file_id"]),
                parent_id=str(dir_id),
                name=str(raw["name"]),
                is_dir=bool(raw["is_dir"]),
            )
            for raw in self._items(dir_id)
        ]
        return PageResult(items=items, next_cursor=None)


def test_transfer_service_list_remote_video_files_recurses_season_dir(monkeypatch, tmp_path):
    store = AssetStore(tmp_path / "scan.db")
    store.initialize()
    config = make_config()
    provider = DirectoryFakeProvider()
    registry = type("Registry", (), {
        "get_instance": lambda self, provider_id, account_id: provider,
    })()
    service = TransferService(
        config, store, registry,
        session_resolver=lambda provider_id, account_id: AuthSession(
            provider="p115", account_id=account_id, authenticated=True,
        ),
        accounts_provider=lambda: [{
            "id": "acc1", "provider": "p115", "name": "主账号", "enabled": True,
        }],
        on_transfer_success=lambda *_a: None,
    )
    try:
        files = service.list_remote_video_files(
            provider="p115", account_id="acc1", target_path="/剧集",
            media_type="tv", title="真实剧", season=1,
        )
        names = [f["name"] for f in files]
        assert "S01E01.mkv" in names and "S01E02.mkv" in names
        assert "S01E03.nfo" not in names
        assert "别的剧 S01E01.mkv" not in names
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 7. 追加需求：帧率不限制 / 体积次级排序 / 防滤空兜底
# ---------------------------------------------------------------------------
def test_framerate_tags_never_filter_candidates_and_plain_picks_largest_size(monkeypatch, tmp_path):
    items = [
        make_item("帧率电影 2024 1080p WEB-DL 24fps", "fps24", media_type="movie"),
        make_item("帧率电影 2024 1080p WEB-DL 60fps", "fps60", media_type="movie"),
        make_item("帧率电影 2024 1080p WEB-DL 120fps", "fps120", media_type="movie"),
        make_item("帧率电影 2024 1080p WEB-DL", "fpsnone", media_type="movie"),
    ]
    sizes = {"fps24": 2, "fps60": 5, "fps120": 3, "fpsnone": 4}
    for item in items:
        code = item["share_code"]
        item["size_bytes"] = sizes[code] * GB
        item["size_text"] = f"{sizes[code]}GB"
    service, store, _search, transfer, _logger = build_service(
        tmp_path, monkeypatch, items=items,
    )
    try:
        sub = service.create({
            "title": "帧率电影", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
        })
        assert sub["min_size_mb"] == 0 and sub["max_size_mb"] == 0
        assert sub["quality_rules"]["min_quality"] == ""
        result = service.run(sub["id"])
        # 24/60/120fps 与无帧率标注候选均不得被过滤
        assert result["matched"] == 4
        assert result["transferred"] == 1
        assert len(transfer.calls) == 1
        # 无 Remux/HDR/4K 标签时，按体积降序优先选最大资源（5GB 的 60fps）
        assert "fps60" in transfer.calls[0]["url"]
    finally:
        store.close()


def test_plain_candidates_without_remux_hdr_4k_choose_larger_size(monkeypatch, tmp_path):
    items = [
        make_item("普通电影 2024 1080p WEB-DL", "plain-small", media_type="movie"),
        make_item("普通电影 2024 1080p WEB-DL", "plain-large", media_type="movie"),
        make_item("普通电影 2024 1080p WEBRip", "plain-mid", media_type="movie"),
    ]
    for item, gb in zip(items, (2, 6, 4)):
        item["size_bytes"] = gb * GB
        item["size_text"] = f"{gb}GB"
    service, store, _search, transfer, _logger = build_service(
        tmp_path, monkeypatch, items=items,
    )
    try:
        sub = service.create({
            "title": "普通电影", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
        })
        result = service.run(sub["id"])
        assert result["matched"] == 3
        assert result["transferred"] == 1
        assert "plain-large" in transfer.calls[0]["url"]
    finally:
        store.close()


def test_over_strict_rules_trigger_fallback_and_pick_valid_best_candidate(monkeypatch, tmp_path):
    items = [
        make_item("兜底电影 2024 1080p WEB-DL", "fallback-big-invalid", media_type="movie"),
        make_item("兜底电影 2024 1080p WEB-DL", "fallback-large-valid", media_type="movie"),
        make_item("兜底电影 2024 1080p WEB-DL", "fallback-small-valid", media_type="movie"),
    ]
    for item, gb in zip(items, (8, 6, 2)):
        item["size_bytes"] = gb * GB
        item["size_text"] = f"{gb}GB"

    def fake_check(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for link in links:
            if "fallback-big-invalid" in str(link.get("url") or ""):
                out.append({"status": "invalid", "reason": "分享已过期"})
            else:
                out.append({"status": "valid", "reason": ""})
        return out

    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, items=items,
    )
    monkeypatch.setattr("panhub.services.subscriptions.link_checker.check", fake_check)
    try:
        sub = service.create({
            "title": "兜底电影", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
            "min_size_mb": 999999,
            "quality_rules": {"min_quality": "2160p", "upgrade_enabled": False},
        })
        result = service.run(sub["id"])
        assert result["transferred"] == 1
        assert len(transfer.calls) == 1
        # 非法资源被剔除，兜底从有效匹配中按体积选最大
        assert "fallback-large-valid" in transfer.calls[0]["url"]
        text = logger.all_text()
        assert "[PanHub]" in text
        assert "防滤空兜底选片" in text
    finally:
        store.close()


def test_full_sidebar_rename_and_search_menu_removed_but_routes_kept(monkeypatch, tmp_path):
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
        "notify": {"enabled": False},
    })
    try:
        sidebar = instance.get_sidebar_nav()
        assert [item["nav_key"] for item in sidebar] == ["main", "subscribe"]
        assert [item["title"] for item in sidebar] == ["网盘榜单", "网盘订阅"]
        # 删除侧边栏搜索入口后，/search/* API 仍完整保留
        routes = instance.get_api()
        search_paths = {r["path"] for r in routes if str(r["path"]).startswith("/search/")}
        assert {
            "/search/options", "/search/query", "/search/check-links",
            "/search/parse-link", "/search/cache/clear",
        }.issubset(search_paths)
    finally:
        instance.stop_service()
