# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 2 SQLite Schema v4 迁移、AssetStore 新方法与新配置模型离线测试。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from panhub.core.asset_store import (
    SCHEMA_VERSION,
    AssetStore,
    _MIGRATION_1,
    _MIGRATION_2,
    _MIGRATION_3,
)
from panhub.core.models import (
    AssetRecord,
    ChartsConfig,
    NotifyConfig,
    PanHubConfig,
    SearchConfig,
    SubscriptionsConfig,
    TransferConfig,
    TransferRequest,
)

PHASE2_TABLES = {
    "transfer_history",
    "subscriptions",
    "subscription_hits",
    "chart_subscriptions",
    "chart_sync_logs",
}


def _bootstrap_legacy_db(path: Path, versions: tuple[int, ...]) -> None:
    """用历史迁移脚本构造指定版本的旧库。"""
    scripts = {1: _MIGRATION_1, 2: _MIGRATION_2, 3: _MIGRATION_3}
    conn = sqlite3.connect(str(path))
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL)"
    )
    for version in versions:
        conn.executescript(scripts[version])
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
            (version, 1700000000),
        )
    conn.commit()
    conn.close()


def _seed_phase1_asset(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        INSERT INTO assets(provider, account_id, file_id, name, file_name, is_dir, status,
                           sync_version, created_at, updated_at)
        VALUES ('p115', 'acc1', 'f-old', '流浪地球2.mkv', '流浪地球2.mkv', 0, 'active',
                1, 1700000000, 1700000000)
        """
    )
    conn.execute(
        "INSERT INTO kv_store(namespace, key, value_json, updated_at) VALUES ('test', 'k', '\"v\"', 1700000000)"
    )
    conn.commit()
    conn.close()


def test_new_db_initializes_to_v4(tmp_path: Path):
    store = AssetStore(tmp_path / "new.db")
    store.initialize()
    assert SCHEMA_VERSION == 6
    versions = {row["version"] for row in store.conn.execute("SELECT version FROM schema_migrations")}
    assert versions == {1, 2, 3, 4, 5, 6}
    tables = {row["name"] for row in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert PHASE2_TABLES.issubset(tables)
    # v2.1 subscriptions 修订字段
    sub_cols = {row["name"] for row in store.conn.execute("PRAGMA table_info(subscriptions)")}
    assert {
        "original_title",
        "provider",
        "status",
        "quality_rules_json",
        "best_quality_score",
        "best_episode_count",
    }.issubset(sub_cols)
    # 幂等再次初始化
    store.initialize()
    assert sorted(int(r["version"]) for r in store.conn.execute("SELECT version FROM schema_migrations")) == [1, 2, 3, 4, 5, 6]
    store.close()


def test_v1_db_upgrades_smoothly_to_v4(tmp_path: Path):
    db = tmp_path / "legacy_v1.db"
    _bootstrap_legacy_db(db, (1,))
    store = AssetStore(db)
    store.initialize()
    versions = {row["version"] for row in store.conn.execute("SELECT version FROM schema_migrations")}
    assert versions == {1, 2, 3, 4, 5, 6}
    tables = {row["name"] for row in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert PHASE2_TABLES.issubset(tables)
    # 既有 v1 表仍可用
    assert store.get_kv("missing", "key") is None
    store.set_kv("n", "k", {"ok": True})
    assert store.get_kv("n", "k") == {"ok": True}
    store.close()


def test_v3_db_upgrades_to_v4_preserving_phase1_data(tmp_path: Path):
    db = tmp_path / "legacy_v3.db"
    _bootstrap_legacy_db(db, (1, 2, 3))
    _seed_phase1_asset(db)
    store = AssetStore(db)
    store.initialize()
    versions = {row["version"] for row in store.conn.execute("SELECT version FROM schema_migrations")}
    assert versions == {1, 2, 3, 4, 5, 6}

    asset = store.get_asset("p115", "acc1", "f-old")
    assert asset is not None
    assert asset.file_name == "流浪地球2.mkv"
    assert asset.status == "active"
    assert store.get_kv("test", "k") == "v"
    assert store.has_asset_matching("流浪地球2", 2023) is False
    # 文件名含年份后可匹配
    store.upsert_asset(
        AssetRecord(
            provider="p115",
            account_id="acc1",
            file_id="f-2023",
            file_name="流浪地球2.2023.2160p.mkv",
        )
    )
    assert store.has_asset_matching("流浪地球2", 2023) is True
    assert store.has_asset_matching("不存在的影片") is False
    store.close()


def test_transfer_history_crud_and_dedupe(tmp_path: Path):
    store = AssetStore(tmp_path / "transfer.db")
    store.initialize()
    record_id = store.insert_transfer_history(
        {
            "share_url": "https://115.com/s/sw3abc?password=1234",
            "original_url": "https://115.com/s/sw3abc",
            "share_code": "sw3abc",
            "password": "1234",
            "title": "流浪地球2",
            "media_type": "movie",
            "year": 2023,
            "provider": "p115",
            "account_id": "acc1",
            "source": "search",
            "target_path": "/影视/电影",
            "status": "running",
            "transferred_files": [{"file_id": "f1", "name": "流浪地球2.mkv", "size": 10}],
            "file_count": 1,
            "total_size": 10,
        }
    )
    record = store.get_transfer_history(record_id)
    assert record is not None
    assert record["status"] == "running"
    assert record["duplicate"] is False
    assert record["transferred_files"][0]["file_id"] == "f1"

    store.update_transfer_history(record_id, status="success", finished_at=1700000100, duplicate=True)
    record = store.get_transfer_history(record_id)
    assert record["status"] == "success"
    assert record["duplicate"] is True
    assert record["finished_at"] == 1700000100

    assert store.find_successful_transfer("p115", "acc1", "sw3abc", "/影视/电影") is not None
    assert store.find_successful_transfer("p115", "acc2", "sw3abc", "/影视/电影") is None
    assert store.find_successful_transfer("p115", "acc1", "sw3abc", "/其他") is None

    items, total = store.list_transfer_history(keyword="流浪", status="success", account_id="acc1")
    assert total == 1 and len(items) == 1
    items, total = store.list_transfer_history(keyword="不存在")
    assert total == 0 and items == []
    assert store.list_transfer_history(page=1, page_size=1)[1] == 1

    assert store.delete_transfer_history(record_id) is True
    assert store.get_transfer_history(record_id) is None
    assert store.delete_transfer_history(record_id) is False
    store.close()


def test_subscriptions_crud_unique_and_cascade(tmp_path: Path):
    store = AssetStore(tmp_path / "subs.db")
    store.initialize()
    sub = store.upsert_subscription(
        {
            "title": "流浪地球2",
            "original_title": "The Wandering Earth II",
            "media_type": "movie",
            "year": 2023,
            "dedupe_key": "sub-dedupe-1",
            "keywords": ["流浪地球"],
            "exclude_keywords": ["枪版"],
            "sources": ["pansou"],
            "cloud_types": ["115", "quark"],
            "quality_rules": {"prefer_4k": True},
            "auto_transfer": True,
        }
    )
    assert sub["keywords"] == ["流浪地球"]
    assert sub["exclude_keywords"] == ["枪版"]
    assert sub["sources"] == ["pansou"]
    assert sub["cloud_types"] == ["115", "quark"]
    assert sub["quality_rules"] == {"prefer_4k": True}
    assert sub["auto_transfer"] is True and sub["enabled"] is True
    assert sub["status"] == "active"
    assert sub["provider"] == "p115"
    assert sub["original_title"] == "The Wandering Earth II"

    # dedupe_key 唯一：再次 upsert 命中同一条记录
    again = store.upsert_subscription({"title": "流浪地球2（更新）", "dedupe_key": "sub-dedupe-1"})
    assert again["id"] == sub["id"]
    assert again["title"] == "流浪地球2（更新）"
    assert again["keywords"] == ["流浪地球"]

    # 直接插入重复 dedupe_key 触发唯一索引
    with pytest.raises(sqlite3.IntegrityError):
        with store.transaction() as conn:
            conn.execute(
                "INSERT INTO subscriptions(id, dedupe_key, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                ("dup-id", "sub-dedupe-1", "重复", 1, 1),
            )

    # status 与 enabled 联动
    paused = store.upsert_subscription({"id": sub["id"], "status": "paused"})
    assert paused["enabled"] is False
    completed = store.upsert_subscription({"id": sub["id"], "status": "completed"})
    assert completed["enabled"] is False
    active = store.upsert_subscription({"id": sub["id"], "status": "active", "enabled": False})
    assert active["enabled"] is True

    assert store.update_subscription_stats(
        sub["id"], run_count=2, hit_count=3, transferred_count=1, last_run_status="success", last_error=None
    ) is None
    refreshed = store.get_subscription(sub["id"])
    assert refreshed["run_count"] == 2 and refreshed["hit_count"] == 3
    assert refreshed["last_run_status"] == "success"

    items, total = store.list_subscriptions(keyword="流浪")
    assert total == 1 and items[0]["id"] == sub["id"]
    assert store.list_subscriptions(enabled=False)[1] == 0

    hit = store.insert_subscription_hit(
        {
            "subscription_id": sub["id"],
            "share_url": "https://115.com/s/sw3abc?password=1234",
            "share_code": "sw3abc",
            "password": "1234",
            "title": "流浪地球2 4K",
            "matched_keyword": "流浪地球",
        }
    )
    assert hit is not None and hit["status"] == "new"
    # 历史状态为 new/failed 时允许重试并更新 last_seen_at，返回既有记录
    retry_hit = store.insert_subscription_hit(
        {
            "subscription_id": sub["id"],
            "share_url": "https://115.com/s/sw3abc?password=1234",
            "share_code": "sw3abc",
            "dedupe_key": hit["dedupe_key"],
        }
    )
    assert retry_hit is not None and retry_hit["id"] == hit["id"]
    hits, hit_total = store.list_subscription_hits(sub["id"])
    assert hit_total == 1 and hits[0]["id"] == hit["id"]

    store.update_subscription_hit(hit["id"], status="transferred", transfer_id="t-1")
    assert store.get_subscription_hit(hit["id"])["status"] == "transferred"
    assert store.list_subscription_hits(sub["id"], status="transferred")[1] == 1
    # 已转存视为重复跳过
    duplicate = store.insert_subscription_hit(
        {
            "subscription_id": sub["id"],
            "share_url": "https://115.com/s/sw3abc?password=1234",
            "share_code": "sw3abc",
            "dedupe_key": hit["dedupe_key"],
        }
    )
    assert duplicate is None

    # 删除订阅级联删除命中记录
    assert store.delete_subscription(sub["id"]) is True
    assert store.get_subscription(sub["id"]) is None
    assert store.get_subscription_hit(hit["id"]) is None
    assert store.list_subscription_hits(sub["id"])[1] == 0
    assert store.delete_subscription(sub["id"]) is False
    store.close()


def test_chart_subscriptions_and_sync_logs_crud(tmp_path: Path):
    store = AssetStore(tmp_path / "charts.db")
    store.initialize()
    chart = store.upsert_chart_subscription(
        {
            "source": "tmdb",
            "chart_key": "trending",
            "name": "TMDB 热门趋势",
            "media_type": "all",
            "filters": {"min_rating": 6.0, "year_min": 2000, "year_max": 2024},
            "limit_count": 20,
            "dedupe_key": "chart-dedupe-1",
        }
    )
    assert chart["filters"] == {"min_rating": 6.0, "year_min": 2000, "year_max": 2024}
    assert chart["auto_subscribe"] is True and chart["auto_transfer"] is True and chart["enabled"] is True

    # dedupe_key 唯一：再次 upsert 命中同一条记录
    updated = store.upsert_chart_subscription(
        {"dedupe_key": "chart-dedupe-1", "name": "新名字", "limit_count": 30, "enabled": False}
    )
    assert updated["id"] == chart["id"]
    assert updated["name"] == "新名字"
    assert updated["limit_count"] == 30
    assert updated["enabled"] is False
    assert updated["filters"] == {"min_rating": 6.0, "year_min": 2000, "year_max": 2024}

    with pytest.raises(sqlite3.IntegrityError):
        with store.transaction() as conn:
            conn.execute(
                "INSERT INTO chart_subscriptions(id, dedupe_key, source, chart_key, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                ("dup-chart", "chart-dedupe-1", "tmdb", "trending", 1, 1),
            )
    with pytest.raises(ValueError):
        store.upsert_chart_subscription({"chart_key": "trending"})

    assert len(store.list_chart_subscriptions()) == 1
    assert len(store.list_chart_subscriptions(enabled=False, source="tmdb")) == 1
    assert len(store.list_chart_subscriptions(source="douban")) == 0
    assert store.get_chart_subscription(chart["id"])["name"] == "新名字"

    log_id = store.record_chart_sync_log(
        {
            "chart_id": chart["id"],
            "source": "tmdb",
            "chart_key": "trending",
            "status": "running",
            "detail": {"items": []},
        }
    )
    assert log_id > 0
    store.update_chart_sync_log(
        log_id,
        status="success",
        items_total=20,
        items_new=3,
        subscriptions_created=3,
        detail={"items": [{"title": "x"}]},
        finished_at=1700000200,
        duration_ms=2000,
    )
    logs, log_total = store.list_chart_sync_logs(chart_id=chart["id"], status="success")
    assert log_total == 1
    log = logs[0]
    assert log["items_total"] == 20 and log["items_new"] == 3
    assert log["detail"] == {"items": [{"title": "x"}]}

    other_chart = store.upsert_chart_subscription({"source": "douban", "chart_key": "movie-hot", "name": "豆瓣"})
    store.record_chart_sync_log({"chart_id": other_chart["id"], "source": "douban", "chart_key": "movie-hot"})
    assert store.list_chart_sync_logs(source="douban")[1] == 1

    # 删除榜单将关联日志 chart_id 置 NULL（ON DELETE SET NULL）
    assert store.delete_chart_subscription(chart["id"]) is True
    assert store.get_chart_subscription(chart["id"]) is None
    logs_after, total_after = store.list_chart_sync_logs()
    assert total_after == 2
    orphan = [item for item in logs_after if item["id"] == log_id][0]
    assert orphan["chart_id"] is None
    assert store.list_chart_sync_logs(chart_id=chart["id"])[1] == 0

    # prune：将 started_at 改为很久之前后清理
    with store.transaction() as conn:
        conn.execute("UPDATE chart_sync_logs SET started_at=1 WHERE id=?", (log_id,))
    removed = store.prune_chart_sync_logs(keep_days=90)
    assert removed == 1
    assert store.list_chart_sync_logs()[1] == 1
    store.close()


def test_phase2_config_models_masking_and_compat():
    assert SCHEMA_VERSION == 6

    search = SearchConfig(
        pansou_password="secret-pass",
        pansou_token="token-123",
        pansou_headers={
            "Authorization": "Bearer abc",
            "Cookie": "sid=1",
            "X-Api-Key": "k",
            "X-Token": "t",
            "X-Custom": "visible",
            "X-Empty": "",
        },
    )
    search_public = search.public_dict()
    assert search_public["pansou_password"] == "***"
    assert search_public["pansou_password_masked"] is True
    assert search_public["pansou_token"] == "***"
    assert search_public["pansou_token_masked"] is True
    assert search_public["pansou_headers"]["Authorization"] == "***"
    assert search_public["pansou_headers"]["Cookie"] == "***"
    assert search_public["pansou_headers"]["X-Api-Key"] == "***"
    assert search_public["pansou_headers"]["X-Token"] == "***"
    assert search_public["pansou_headers"]["X-Custom"] == "visible"
    assert search_public["pansou_headers"]["X-Empty"] == ""
    # 默认值
    empty_search = SearchConfig().public_dict()
    assert empty_search["pansou_password_masked"] is False
    assert empty_search["pansou_cloud_types"] == ["115"]
    assert empty_search["pansou_result_limit"] == 50
    assert empty_search["tg_enabled"] is True
    assert empty_search["max_results"] == 100

    charts = ChartsConfig(
        tmdb_api_key="tmdb-key",
        tmdb_bearer_token="tmdb-bearer",
        douban_frodo_api_key="frodo-key",
        min_vote=7.5,
        min_year=2001,
    )
    assert charts.min_rating == 7.5
    assert charts.year_min == 2001
    assert charts.tmdb_api_base == "https://api.themoviedb.org/3"
    # 历史 tmdb 字段仍可兼容加载，但不再作为插件配置暴露
    assert charts.tmdb_api_key == "tmdb-key"
    assert charts.tmdb_bearer_token == "tmdb-bearer"
    charts_public = charts.public_dict()
    assert "tmdb_api_key" not in charts_public
    assert "tmdb_api_key_masked" not in charts_public
    assert "tmdb_bearer_token" not in charts_public
    assert "tmdb_bearer_token_masked" not in charts_public
    assert charts_public["douban_frodo_api_key"] == "***"
    assert charts_public["douban_frodo_api_key_masked"] is True
    assert "tmdb_api_key_masked" not in ChartsConfig().public_dict()

    notify_public = NotifyConfig(webhook_token="hook-secret").public_dict()
    assert notify_public["webhook_token"] == "***"
    assert notify_public["webhook_token_masked"] is True
    assert NotifyConfig().public_dict()["webhook_token_masked"] is False
    assert NotifyConfig().mtype == "Plugin"

    transfer_defaults = TransferConfig().model_dump()
    for key in (
        "enabled", "default_account_id", "default_target_path", "movie_target_path",
        "tv_target_path", "create_subdir", "conflict_policy", "skip_existing",
        "auto_strm_sync", "max_concurrent", "timeout_seconds", "notify",
    ):
        assert key in transfer_defaults
    assert transfer_defaults["conflict_policy"] == "skip"
    assert transfer_defaults["default_target_path"] == "/"

    subs_defaults = SubscriptionsConfig().model_dump()
    assert subs_defaults["cron"] == "0 * * * *"
    assert subs_defaults["sources"] == ["pansou", "tg_channel"]
    assert subs_defaults["cloud_types"] == ["115"]
    assert subs_defaults["keep_days"] == 90

    # PanHubConfig 兼容：Phase 1 字段零破坏 + 新 section 输出
    config = PanHubConfig(
        search=search,
        transfer=TransferConfig(conflict_policy="overwrite", auto_strm_sync=True),
        charts=ChartsConfig(tmdb_api_key="k"),
        notify=NotifyConfig(webhook_token="w"),
    )
    public = config.public_dict()
    for legacy_key in (
        "enabled", "accounts", "strm_mappings", "sync", "life_events",
        "gateway", "mediawarp", "media_refresh",
    ):
        assert legacy_key in public
    assert public["search"]["pansou_password"] == "***"
    assert public["search"]["pansou_token"] == "***"
    assert "tmdb_api_key" not in public["charts"]
    assert public["notify"]["webhook_token"] == "***"
    assert public["transfer"]["conflict_policy"] == "overwrite"
    assert public["transfer"]["auto_strm_sync"] is True
    assert public["subscriptions"]["sources"] == ["pansou", "tg_channel"]

    # 默认 PanHubConfig 也包含全部新 section
    default_public = PanHubConfig().public_dict()
    for section in ("search", "transfer", "subscriptions", "charts", "notify"):
        assert section in default_public
    # 字典形式的 section 也能被 public_dict 安全脱敏
    dict_config = PanHubConfig(
        search={"pansou_password": "pw", "pansou_headers": {"Authorization": "Bearer x"}},
        charts={"tmdb_api_key": "k", "min_vote": 8},
    )
    dict_public = dict_config.public_dict()
    assert dict_public["search"]["pansou_password"] == "***"
    assert dict_public["search"]["pansou_headers"]["Authorization"] == "***"
    assert "tmdb_api_key" not in dict_public["charts"]
    assert dict_public["charts"]["min_rating"] == 8

    # TransferRequest 向后兼容新字段
    req = TransferRequest(source_url="https://115.com/s/x")
    assert req.receive_code == "" and req.title == ""
    assert req.create_subdir is False and req.subdir_name == ""
    assert req.conflict_policy == "skip"
    req_full = TransferRequest(
        source_url="https://115.com/s/x",
        receive_code="abcd",
        title="流浪地球2",
        create_subdir=True,
        subdir_name="流浪地球2",
        conflict_policy="overwrite",
    )
    assert req_full.receive_code == "abcd"
    assert req_full.create_subdir is True
    assert req_full.subdir_name == "流浪地球2"
    assert req_full.conflict_policy == "overwrite"
