# SPDX-License-Identifier: GPL-3.0-or-later
"""多网盘 SQLite 资产库。

特性：
- WAL 日志模式、外键约束、busy_timeout；
- 单连接 + RLock 保证线程安全（SQLite 连接不允许多线程并发写入）；
- 版本化 Schema 迁移（schema_migrations）；
- assets 资产表（CRUD / 批量 upsert / 孤立标记 / 级联删除预留字段 / 统计）；
- 同步游标、签到状态等 KV 状态表；
- Phase 3 级联删除字段只写入预留状态，绝不触发真实网盘删除。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional, Union

from .models import AssetRecord

SCHEMA_VERSION = 6

ASSET_COLUMNS = (
    "id",
    "provider",
    "account_id",
    "file_id",
    "parent_id",
    "sha1",
    "cloud_path",
    "file_name",
    "file_size",
    "is_dir",
    "strm_path",
    "hardlink_paths",
    "media_type",
    "mapping_id",
    "pickcode",
    "etag",
    "mtime",
    "last_seen_at",
    "strm_generated_at",
    "extra_json",
    "status",
    "sync_version",
    "deleted_at",
    "delete_source",
    "delete_cooldown_until",
    "cascade_state",
    "cascade_root_id",
    "created_at",
    "updated_at",
)

_MIGRATION_1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    applied_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id            TEXT PRIMARY KEY,
    provider      TEXT NOT NULL,
    name          TEXT NOT NULL,
    remote_uid    TEXT,
    enabled       INTEGER NOT NULL DEFAULT 1,
    auth_status   TEXT NOT NULL DEFAULT 'unknown',
    last_check_at INTEGER,
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL,
    UNIQUE(provider, remote_uid)
);

CREATE TABLE IF NOT EXISTS assets (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    provider              TEXT NOT NULL,
    account_id            TEXT NOT NULL,
    file_id               TEXT NOT NULL,
    parent_id             TEXT,
    name                  TEXT NOT NULL,
    file_name             TEXT NOT NULL,
    is_dir                INTEGER NOT NULL DEFAULT 0,
    size                  INTEGER,
    file_size             INTEGER,
    sha1                  TEXT,
    pickcode              TEXT,
    remote_path           TEXT,
    cloud_path            TEXT,
    local_strm_path       TEXT,
    strm_path             TEXT,
    hardlink_paths        TEXT NOT NULL DEFAULT '[]',
    mapping_id            TEXT,
    media_type            TEXT,
    status                TEXT NOT NULL DEFAULT 'active',
    etag                  TEXT,
    mtime                 INTEGER,
    last_seen_at          INTEGER,
    strm_generated_at     INTEGER,
    sync_version          INTEGER NOT NULL DEFAULT 0,
    created_at            INTEGER NOT NULL,
    updated_at            INTEGER NOT NULL,
    deleted_at            INTEGER,
    delete_source         TEXT,
    delete_cooldown_until INTEGER,
    cascade_state         TEXT NOT NULL DEFAULT 'none',
    cascade_root_id       TEXT,
    extra_json            TEXT,
    UNIQUE(provider, account_id, file_id)
);
"""

_MIGRATION_2 = """
CREATE INDEX IF NOT EXISTS idx_assets_account_status ON assets(provider, account_id, status);
CREATE INDEX IF NOT EXISTS idx_assets_strm_path      ON assets(strm_path);
CREATE INDEX IF NOT EXISTS idx_assets_cloud_path     ON assets(provider, account_id, cloud_path);
CREATE INDEX IF NOT EXISTS idx_assets_sha1           ON assets(sha1);
CREATE INDEX IF NOT EXISTS idx_assets_sync_version   ON assets(sync_version);
CREATE INDEX IF NOT EXISTS idx_assets_mapping        ON assets(mapping_id);
CREATE INDEX IF NOT EXISTS idx_assets_status         ON assets(status);
CREATE INDEX IF NOT EXISTS idx_assets_deleted_at     ON assets(deleted_at);
CREATE INDEX IF NOT EXISTS idx_assets_cascade        ON assets(cascade_state, delete_cooldown_until);
CREATE INDEX IF NOT EXISTS idx_assets_parent         ON assets(provider, account_id, parent_id);

CREATE TABLE IF NOT EXISTS sync_runs (
    id            TEXT PRIMARY KEY,
    account_id    TEXT,
    mapping_id    TEXT,
    mode          TEXT NOT NULL,
    status        TEXT NOT NULL,
    total         INTEGER NOT NULL DEFAULT 0,
    skipped       INTEGER NOT NULL DEFAULT 0,
    failed        INTEGER NOT NULL DEFAULT 0,
    created       INTEGER NOT NULL DEFAULT 0,
    updated       INTEGER NOT NULL DEFAULT 0,
    created_at    INTEGER NOT NULL DEFAULT 0,
    updated_at    INTEGER NOT NULL DEFAULT 0,
    started_at    INTEGER,
    finished_at   INTEGER,
    error         TEXT,
    summary_json  TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_runs_started ON sync_runs(started_at);

CREATE TABLE IF NOT EXISTS life_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type    TEXT NOT NULL,
    provider      TEXT,
    account_id    TEXT,
    file_id       TEXT,
    remote_path   TEXT,
    payload_json  TEXT,
    processed     INTEGER NOT NULL DEFAULT 0,
    created_at    INTEGER NOT NULL,
    processed_at  INTEGER
);

CREATE INDEX IF NOT EXISTS idx_life_events_processed ON life_events(processed, created_at);

CREATE TABLE IF NOT EXISTS media_refresh_tasks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger       TEXT NOT NULL,
    target_type   TEXT NOT NULL,
    target_ref    TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending',
    attempts      INTEGER NOT NULL DEFAULT 0,
    last_error    TEXT,
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL
);
"""

_MIGRATION_3 = """
CREATE TABLE IF NOT EXISTS sync_cursors (
    provider    TEXT NOT NULL,
    account_id  TEXT NOT NULL,
    cursor      TEXT,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (provider, account_id)
);

CREATE TABLE IF NOT EXISTS checkin_state (
    account_id    TEXT NOT NULL,
    checkin_date  TEXT NOT NULL,
    checked_at    INTEGER NOT NULL,
    success       INTEGER NOT NULL DEFAULT 0,
    result_json   TEXT,
    PRIMARY KEY (account_id, checkin_date)
);

CREATE TABLE IF NOT EXISTS kv_store (
    namespace   TEXT NOT NULL,
    key         TEXT NOT NULL,
    value_json  TEXT,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (namespace, key)
);
"""

_MIGRATION_4 = """
-- 1) 转存历史
CREATE TABLE IF NOT EXISTS transfer_history (
    id                       TEXT PRIMARY KEY,
    resource_type            TEXT NOT NULL DEFAULT '115',
    provider                 TEXT NOT NULL DEFAULT 'p115',
    account_id               TEXT,
    share_url                TEXT NOT NULL,
    original_url             TEXT,
    share_code               TEXT,
    password                 TEXT NOT NULL DEFAULT '',
    title                    TEXT,
    media_type               TEXT,
    year                     INTEGER,
    season                   INTEGER,
    source                   TEXT NOT NULL DEFAULT 'manual',
    source_channel           TEXT,
    source_url               TEXT,
    target_dir_id            TEXT,
    target_path              TEXT,
    status                   TEXT NOT NULL DEFAULT 'pending',
    duplicate                INTEGER NOT NULL DEFAULT 0,
    task_id                  TEXT,
    transferred_files_json   TEXT NOT NULL DEFAULT '[]',
    file_count               INTEGER NOT NULL DEFAULT 0,
    total_size               INTEGER NOT NULL DEFAULT 0,
    error_message            TEXT,
    subscription_id          TEXT,
    hit_id                   TEXT,
    dedupe_key               TEXT,
    created_at               INTEGER NOT NULL,
    started_at               INTEGER,
    finished_at              INTEGER,
    updated_at               INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transfer_history_created ON transfer_history(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_transfer_history_status  ON transfer_history(status, created_at);
CREATE INDEX IF NOT EXISTS idx_transfer_history_account ON transfer_history(account_id, created_at);
CREATE INDEX IF NOT EXISTS idx_transfer_history_share   ON transfer_history(share_code);
CREATE INDEX IF NOT EXISTS idx_transfer_history_sub     ON transfer_history(subscription_id);

-- 2) 关键词/媒体订阅（含 v2.1 状态与洗版规则字段）
CREATE TABLE IF NOT EXISTS subscriptions (
    id                      TEXT PRIMARY KEY,
    dedupe_key              TEXT,
    title                   TEXT NOT NULL,
    original_title          TEXT NOT NULL DEFAULT '',
    media_type              TEXT NOT NULL DEFAULT 'movie',
    year                    INTEGER,
    season                  INTEGER,
    tmdb_id                 INTEGER,
    douban_id               TEXT,
    provider                TEXT NOT NULL DEFAULT 'p115',
    status                  TEXT NOT NULL DEFAULT 'active',
    poster                  TEXT,
    keywords_json           TEXT NOT NULL DEFAULT '[]',
    exclude_keywords_json   TEXT NOT NULL DEFAULT '[]',
    sources_json            TEXT NOT NULL DEFAULT '["pansou","tg_channel"]',
    cloud_types_json        TEXT NOT NULL DEFAULT '["115"]',
    quality_rules_json      TEXT NOT NULL DEFAULT '{}',
    best_quality_score      INTEGER NOT NULL DEFAULT 0,
    best_episode_count      INTEGER NOT NULL DEFAULT 0,
    account_id              TEXT,
    target_path             TEXT,
    auto_transfer           INTEGER NOT NULL DEFAULT 1,
    cron                    TEXT NOT NULL DEFAULT '',
    min_size_mb             INTEGER NOT NULL DEFAULT 0,
    max_size_mb             INTEGER NOT NULL DEFAULT 0,
    enabled                 INTEGER NOT NULL DEFAULT 1,
    run_count               INTEGER NOT NULL DEFAULT 0,
    hit_count               INTEGER NOT NULL DEFAULT 0,
    transferred_count       INTEGER NOT NULL DEFAULT 0,
    last_run_at             INTEGER,
    last_run_status         TEXT,
    last_error              TEXT,
    created_at              INTEGER NOT NULL,
    updated_at              INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_subscriptions_dedupe ON subscriptions(dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_subscriptions_enabled ON subscriptions(enabled, updated_at);
CREATE INDEX IF NOT EXISTS idx_subscriptions_media   ON subscriptions(media_type, year, season);
CREATE INDEX IF NOT EXISTS idx_subscriptions_tmdb    ON subscriptions(tmdb_id);
CREATE INDEX IF NOT EXISTS idx_subscriptions_douban  ON subscriptions(douban_id);

-- 3) 订阅命中记录
CREATE TABLE IF NOT EXISTS subscription_hits (
    id               TEXT PRIMARY KEY,
    subscription_id  TEXT NOT NULL,
    resource_type    TEXT NOT NULL DEFAULT '115',
    share_url        TEXT NOT NULL,
    password         TEXT NOT NULL DEFAULT '',
    share_code       TEXT,
    title            TEXT,
    source           TEXT,
    source_channel   TEXT,
    source_url       TEXT,
    published_at     TEXT,
    size_bytes       INTEGER,
    size_text        TEXT,
    status           TEXT NOT NULL DEFAULT 'new',
    transfer_id      TEXT,
    matched_keyword  TEXT,
    dedupe_key       TEXT NOT NULL,
    first_seen_at    INTEGER NOT NULL,
    last_seen_at     INTEGER NOT NULL,
    created_at       INTEGER NOT NULL,
    updated_at       INTEGER NOT NULL,
    FOREIGN KEY (subscription_id) REFERENCES subscriptions(id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_subscription_hits_dedupe ON subscription_hits(subscription_id, dedupe_key);
CREATE INDEX IF NOT EXISTS idx_subscription_hits_sub_status ON subscription_hits(subscription_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_subscription_hits_created ON subscription_hits(created_at);
CREATE INDEX IF NOT EXISTS idx_subscription_hits_transfer ON subscription_hits(transfer_id);

-- 4) 榜单订阅配置
CREATE TABLE IF NOT EXISTS chart_subscriptions (
    id               TEXT PRIMARY KEY,
    dedupe_key       TEXT,
    source           TEXT NOT NULL,
    chart_key        TEXT NOT NULL,
    name             TEXT NOT NULL DEFAULT '',
    media_type       TEXT NOT NULL DEFAULT 'all',
    filters_json     TEXT NOT NULL DEFAULT '{}',
    limit_count      INTEGER NOT NULL DEFAULT 20,
    auto_subscribe   INTEGER NOT NULL DEFAULT 1,
    auto_transfer    INTEGER NOT NULL DEFAULT 1,
    account_id       TEXT,
    target_path      TEXT,
    enabled          INTEGER NOT NULL DEFAULT 1,
    last_sync_at     INTEGER,
    last_sync_status TEXT,
    last_error       TEXT,
    created_at       INTEGER NOT NULL,
    updated_at       INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_chart_subscriptions_dedupe ON chart_subscriptions(dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_chart_subscriptions_enabled ON chart_subscriptions(enabled, source);
CREATE INDEX IF NOT EXISTS idx_chart_subscriptions_last_sync ON chart_subscriptions(last_sync_at);

-- 5) 榜单同步日志
CREATE TABLE IF NOT EXISTS chart_sync_logs (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    chart_id               TEXT,
    source                 TEXT NOT NULL,
    chart_key              TEXT NOT NULL,
    status                 TEXT NOT NULL DEFAULT 'running',
    items_total            INTEGER NOT NULL DEFAULT 0,
    items_new              INTEGER NOT NULL DEFAULT 0,
    subscriptions_created  INTEGER NOT NULL DEFAULT 0,
    transferred_count      INTEGER NOT NULL DEFAULT 0,
    error_message          TEXT,
    detail_json            TEXT NOT NULL DEFAULT '{}',
    started_at             INTEGER NOT NULL,
    finished_at            INTEGER,
    duration_ms            INTEGER,
    created_at             INTEGER NOT NULL,
    FOREIGN KEY (chart_id) REFERENCES chart_subscriptions(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_chart_sync_logs_chart ON chart_sync_logs(chart_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_chart_sync_logs_status ON chart_sync_logs(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_chart_sync_logs_source ON chart_sync_logs(source, chart_key, started_at DESC);
"""

_MIGRATION_5 = """
-- Phase 3: 安全级联删除审计日志
CREATE TABLE IF NOT EXISTS cascade_delete_logs (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at              INTEGER NOT NULL,
    trigger_source          TEXT NOT NULL DEFAULT '',
    trigger_path            TEXT,
    provider                TEXT,
    account_id              TEXT,
    cloud_file_id           TEXT,
    cloud_path              TEXT,
    dry_run                 INTEGER NOT NULL DEFAULT 0,
    to_recycle              INTEGER NOT NULL DEFAULT 1,
    status                  TEXT NOT NULL DEFAULT 'planned',
    deleted_hardlinks_json  TEXT NOT NULL DEFAULT '[]',
    deleted_sidecars_json   TEXT NOT NULL DEFAULT '[]',
    deleted_dirs_json       TEXT NOT NULL DEFAULT '[]',
    cloud_deleted           INTEGER NOT NULL DEFAULT 0,
    message                 TEXT
);
CREATE INDEX IF NOT EXISTS idx_cascade_delete_logs_created ON cascade_delete_logs(created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_cascade_delete_logs_status  ON cascade_delete_logs(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_cascade_delete_logs_source  ON cascade_delete_logs(trigger_source, created_at DESC);
"""


_MIGRATION_6 = """
-- v0.9.0: 剧集总集数 / 实际收集进度字段（由 initialize 中幂等 ALTER 保障旧库兼容）
"""

_MIGRATIONS: list[tuple[int, str]] = [
    (1, _MIGRATION_1),
    (2, _MIGRATION_2),
    (3, _MIGRATION_3),
    (4, _MIGRATION_4),
    (5, _MIGRATION_5),
    (6, _MIGRATION_6),
]


def _now() -> int:
    return int(time.time())


def _json_or_empty(value: Any, default: Any) -> str:
    if value is None:
        value = default
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _loads_json(value: Any, default: Any) -> Any:
    if value is None:
        return default() if callable(default) else default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default() if callable(default) else default
        try:
            return json.loads(text)
        except Exception:
            return default() if callable(default) else default
    return default() if callable(default) else default


def _new_id() -> str:
    return str(uuid.uuid4())


class AssetStore:
    """多网盘 SQLite 资产库。"""

    def __init__(self, db_path: Union[str, Path] = ":memory:", *, busy_timeout_ms: int = 5000) -> None:
        self.db_path = str(db_path)
        self.busy_timeout_ms = int(busy_timeout_ms)
        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None
        self._initialized = False
        if self.db_path != ":memory:":
            parent = Path(self.db_path).expanduser().resolve().parent
            if not parent.exists():
                parent.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 连接与初始化
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            conn = sqlite3.connect(
                self.db_path,
                timeout=self.busy_timeout_ms / 1000.0,
                check_same_thread=False,
                isolation_level=None,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            self._conn = conn
        return self._conn

    @property
    def conn(self) -> sqlite3.Connection:
        with self._lock:
            return self._connect()

    def initialize(self) -> None:
        """幂等执行 Schema 迁移。"""
        with self._lock:
            conn = self._connect()
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL)"
            )
            applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
            for version, script in _MIGRATIONS:
                if version in applied:
                    continue
                try:
                    if version == 6:
                        self._ensure_subscription_episode_columns(conn)
                        conn.execute(
                            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                            (version, _now()),
                        )
                    else:
                        conn.executescript(script)
                        conn.execute(
                            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                            (version, _now()),
                        )
                except sqlite3.Error:
                    # executescript 会隐式提交，忽略重复执行的竞态错误后继续校验
                    if version not in {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}:
                        raise
            # 兜底：极老/被外部改动过的库若 schema_migrations 已到 6 但缺列，同样幂等补齐
            self._ensure_subscription_episode_columns(conn)
            self._initialized = True

    @staticmethod
    def _ensure_subscription_episode_columns(conn: sqlite3.Connection) -> None:
        """幂等为旧版 subscriptions 表补齐 v0.9.0 剧集进度字段（不丢旧数据）。"""
        table_row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='subscriptions'"
        ).fetchone()
        if table_row is None:
            return
        existing = {row[1] for row in conn.execute("PRAGMA table_info(subscriptions)")}
        columns = (
            ("total_episodes", "INTEGER NOT NULL DEFAULT 0"),
            ("start_episode", "INTEGER NOT NULL DEFAULT 1"),
            ("collected_episodes", "INTEGER NOT NULL DEFAULT 0"),
            ("downloaded_episodes_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("missing_episodes_json", "TEXT NOT NULL DEFAULT '[]'"),
        )
        for name, ddl in columns:
            if name in existing:
                continue
            conn.execute(f"ALTER TABLE subscriptions ADD COLUMN {name} {ddl}")
        conn.commit()

    def ensure_initialized(self) -> None:
        if not self._initialized:
            self.initialize()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None
                    self._initialized = False

    def __enter__(self) -> "AssetStore":
        self.ensure_initialized()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------------
    # 行转换
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_record(row: Optional[sqlite3.Row]) -> Optional[AssetRecord]:
        if row is None:
            return None
        keys = set(row.keys())

        def get(*names: str, default: Any = None) -> Any:
            for name in names:
                if name in keys:
                    value = row[name]
                    if value is not None:
                        return value
            return default

        hardlink_raw = get("hardlink_paths", default="[]")
        try:
            hardlink_paths = json.loads(hardlink_raw) if hardlink_raw else []
        except Exception:
            hardlink_paths = []
        extra_raw = get("extra_json", default=None)
        try:
            extra = json.loads(extra_raw) if extra_raw else {}
        except Exception:
            extra = {}
        return AssetRecord(
            id=get("id"),
            provider=get("provider", default=""),
            account_id=get("account_id", default=""),
            file_id=get("file_id", default=""),
            parent_id=get("parent_id"),
            sha1=get("sha1"),
            cloud_path=get("cloud_path", "remote_path"),
            file_name=get("file_name", "name", default=""),
            file_size=get("file_size", "size"),
            is_dir=bool(get("is_dir", default=0)),
            strm_path=get("strm_path", "local_strm_path"),
            hardlink_paths=list(hardlink_paths),
            media_type=get("media_type"),
            mapping_id=get("mapping_id"),
            pickcode=get("pickcode"),
            etag=get("etag"),
            mtime=get("mtime"),
            extra=extra,
            status=get("status", default="active"),
            sync_version=int(get("sync_version", default=0) or 0),
            created_at=get("created_at"),
            updated_at=get("updated_at"),
            deleted_at=get("deleted_at"),
            delete_source=get("delete_source"),
            delete_cooldown_until=get("delete_cooldown_until"),
            cascade_state=get("cascade_state", default="none") or "none",
        )

    @staticmethod
    def _normalize_input(record: Union[AssetRecord, dict[str, Any]]) -> dict[str, Any]:
        if isinstance(record, AssetRecord):
            data = record.to_row()
        elif isinstance(record, dict):
            src = dict(record)
            hardlinks = src.get("hardlink_paths", [])
            if isinstance(hardlinks, str):
                try:
                    hardlinks = json.loads(hardlinks)
                except Exception:
                    hardlinks = []
            extra = src.get("extra", src.get("extra_json", {}))
            if isinstance(extra, str):
                try:
                    extra = json.loads(extra)
                except Exception:
                    extra = {}
            file_name = src.get("file_name", src.get("name", "")) or ""
            cloud_path = src.get("cloud_path", src.get("remote_path"))
            strm_path = src.get("strm_path", src.get("local_strm_path"))
            file_size = src.get("file_size", src.get("size"))
            data = {
                "provider": src.get("provider", ""),
                "account_id": src.get("account_id", ""),
                "file_id": str(src.get("file_id", "")),
                "parent_id": src.get("parent_id"),
                "sha1": src.get("sha1"),
                "cloud_path": cloud_path,
                "file_name": file_name,
                "file_size": file_size,
                "is_dir": int(bool(src.get("is_dir", False))),
                "strm_path": strm_path,
                "hardlink_paths": list(hardlinks or []),
                "media_type": src.get("media_type"),
                "mapping_id": src.get("mapping_id"),
                "pickcode": src.get("pickcode"),
                "etag": src.get("etag"),
                "mtime": src.get("mtime"),
                "last_seen_at": src.get("last_seen_at"),
                "strm_generated_at": src.get("strm_generated_at"),
                "extra": dict(extra or {}),
                "status": src.get("status") or "active",
                "sync_version": src.get("sync_version"),
                "deleted_at": src.get("deleted_at"),
                "delete_source": src.get("delete_source"),
                "delete_cooldown_until": src.get("delete_cooldown_until"),
                "cascade_state": src.get("cascade_state") or "none",
                "cascade_root_id": src.get("cascade_root_id"),
                "created_at": src.get("created_at"),
                "updated_at": src.get("updated_at"),
            }
        else:
            raise TypeError("asset must be AssetRecord or dict")
        if not data.get("provider") or not data.get("account_id") or not data.get("file_id"):
            raise ValueError("provider, account_id and file_id are required")
        return data

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def upsert_asset(self, asset: Union[AssetRecord, dict[str, Any]]) -> AssetRecord:
        """插入或更新单条资产记录。"""
        result = self.upsert_assets([asset])
        if not result:
            raise RuntimeError("upsert failed")
        return result[0]

    def upsert_assets(self, assets: Iterable[Union[AssetRecord, dict[str, Any]]]) -> list[AssetRecord]:
        """批量 upsert 资产（幂等，按 provider/account/file_id 唯一键）并返回最新记录。"""
        data_list = [self._normalize_input(a) for a in assets]
        if not data_list:
            return []
        now = _now()
        results: list[AssetRecord] = []
        with self.transaction() as conn:
            for data in data_list:
                created_at = data.get("created_at") or now
                updated_at = data.get("updated_at") or now
                sync_version = data.get("sync_version")
                file_name = data.get("file_name") or ""
                cloud_path = data.get("cloud_path")
                strm_path = data.get("strm_path")
                file_size = data.get("file_size")
                existing = conn.execute(
                    "SELECT id, created_at, sync_version FROM assets WHERE provider=? AND account_id=? AND file_id=?",
                    (data["provider"], data["account_id"], data["file_id"]),
                ).fetchone()
                if sync_version is None:
                    if existing is not None:
                        sync_version = int(existing["sync_version"] or 0)
                    else:
                        sync_version = 1
                if existing is not None:
                    created_at = existing["created_at"] or created_at
                    conn.execute(
                        """
                        UPDATE assets SET
                            parent_id=?, sha1=?, cloud_path=?, remote_path=?, file_name=?, name=?,
                            file_size=?, size=?, is_dir=?, strm_path=?, local_strm_path=?,
                            hardlink_paths=?, media_type=?, mapping_id=?, pickcode=?, etag=?, mtime=?,
                            last_seen_at=?, strm_generated_at=?, extra_json=?, status=?, sync_version=?,
                            deleted_at=?, delete_source=?, delete_cooldown_until=?, cascade_state=?,
                            cascade_root_id=?, created_at=?, updated_at=?
                        WHERE provider=? AND account_id=? AND file_id=?
                        """,
                        (
                            data.get("parent_id"), data.get("sha1"), cloud_path, cloud_path,
                            file_name, file_name, file_size, file_size, data["is_dir"],
                            strm_path, strm_path, json.dumps(data["hardlink_paths"], ensure_ascii=False),
                            data.get("media_type"), data.get("mapping_id"), data.get("pickcode"),
                            data.get("etag"), data.get("mtime"), data.get("last_seen_at"),
                            data.get("strm_generated_at"), json.dumps(data["extra"], ensure_ascii=False),
                            data["status"], sync_version, data.get("deleted_at"), data.get("delete_source"),
                            data.get("delete_cooldown_until"), data.get("cascade_state"),
                            data.get("cascade_root_id"), created_at, updated_at,
                            data["provider"], data["account_id"], data["file_id"],
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO assets (
                            provider, account_id, file_id, parent_id, sha1, cloud_path, remote_path,
                            file_name, name, file_size, size, is_dir, strm_path, local_strm_path,
                            hardlink_paths, media_type, mapping_id, pickcode, etag, mtime,
                            last_seen_at, strm_generated_at, extra_json, status, sync_version,
                            created_at, updated_at, deleted_at, delete_source,
                            delete_cooldown_until, cascade_state, cascade_root_id
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (
                            data["provider"], data["account_id"], data["file_id"], data.get("parent_id"),
                            data.get("sha1"), cloud_path, cloud_path, file_name, file_name,
                            file_size, file_size, data["is_dir"], strm_path, strm_path,
                            json.dumps(data["hardlink_paths"], ensure_ascii=False),
                            data.get("media_type"), data.get("mapping_id"), data.get("pickcode"),
                            data.get("etag"), data.get("mtime"), data.get("last_seen_at"),
                            data.get("strm_generated_at"), json.dumps(data["extra"], ensure_ascii=False),
                            data["status"], sync_version, created_at, updated_at,
                            data.get("deleted_at"), data.get("delete_source"),
                            data.get("delete_cooldown_until"), data.get("cascade_state"),
                            data.get("cascade_root_id"),
                        ),
                    )
                row = conn.execute(
                    "SELECT * FROM assets WHERE provider=? AND account_id=? AND file_id=?",
                    (data["provider"], data["account_id"], data["file_id"]),
                ).fetchone()
                record = self._row_to_record(row)
                if record is not None:
                    results.append(record)
        return results

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_asset(self, provider: str, account_id: str, file_id: str) -> Optional[AssetRecord]:
        return self.get_by_cloud_key(provider, account_id, file_id)

    def get_by_cloud_key(self, provider: str, account_id: str, file_id: str) -> Optional[AssetRecord]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute(
                "SELECT * FROM assets WHERE provider=? AND account_id=? AND file_id=?",
                (provider, account_id, str(file_id)),
            ).fetchone()
            return self._row_to_record(row)

    def get_by_strm_path(self, strm_path: str) -> Optional[AssetRecord]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute(
                "SELECT * FROM assets WHERE strm_path=? OR local_strm_path=? ORDER BY id ASC LIMIT 1",
                (strm_path, strm_path),
            ).fetchone()
            return self._row_to_record(row)

    @staticmethod
    def _normalize_local_path(local_path: Any) -> str:
        text = str(local_path or "").strip()
        if not text:
            return ""
        try:
            return str(Path(text).expanduser().resolve(strict=False))
        except Exception:
            return text

    def find_assets_by_local_path(self, local_path: str) -> list[AssetRecord]:
        """按本地 STRM 路径或已登记硬链路径反查全部资产，兼容规范化路径。"""
        raw = str(local_path or "").strip()
        if not raw:
            return []
        variants = list(dict.fromkeys([raw, self._normalize_local_path(raw)]))
        results: list[AssetRecord] = []
        seen_ids: set[Any] = set()

        def append_record(record: Optional[AssetRecord]) -> None:
            if record is None:
                return
            key: Any = record.id
            if key is None:
                key = (record.provider, record.account_id, record.file_id)
            if key in seen_ids:
                return
            seen_ids.add(key)
            results.append(record)

        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            for candidate in variants:
                rows = conn.execute(
                    """
                    SELECT * FROM assets
                    WHERE strm_path=? OR local_strm_path=?
                    ORDER BY id ASC
                    """,
                    (candidate, candidate),
                ).fetchall()
                for row in rows:
                    append_record(self._row_to_record(row))
            rows = conn.execute(
                "SELECT * FROM assets WHERE hardlink_paths IS NOT NULL AND hardlink_paths != '[]' ORDER BY id ASC"
            ).fetchall()
        variant_set = {c.rstrip("/") or "/" for c in variants}
        for row in rows:
            record = self._row_to_record(row)
            if record is None:
                continue
            for entry in record.hardlink_paths or []:
                entry_text = str(entry or "").strip()
                if not entry_text:
                    continue
                entry_norm = self._normalize_local_path(entry_text)
                entry_key = entry_norm.rstrip("/") or "/"
                if entry_text in variants or entry_key in variant_set:
                    append_record(record)
                    break
        return results

    def find_asset_by_local_path(self, local_path: str) -> Optional[AssetRecord]:
        """按本地 STRM 路径或已登记硬链路径反查首个资产，兼容规范化路径。"""
        matches = self.find_assets_by_local_path(local_path)
        return matches[0] if matches else None

    def get_by_cloud_path(
        self,
        provider: str,
        account_id: str,
        cloud_path: str,
    ) -> Optional[AssetRecord]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute(
                """
                SELECT * FROM assets
                WHERE provider=? AND account_id=? AND (cloud_path=? OR remote_path=?)
                ORDER BY id ASC LIMIT 1
                """,
                (provider, account_id, cloud_path, cloud_path),
            ).fetchone()
            return self._row_to_record(row)

    def find_by_sha1(
        self,
        sha1: str,
        *,
        provider: Optional[str] = None,
        account_id: Optional[str] = None,
        include_deleted: bool = False,
    ) -> list[AssetRecord]:
        if not sha1:
            return []
        clauses = ["sha1=?"]
        params: list[Any] = [sha1]
        if provider:
            clauses.append("provider=?")
            params.append(provider)
        if account_id:
            clauses.append("account_id=?")
            params.append(account_id)
        if not include_deleted:
            clauses.append("status != 'deleted'")
        sql = f"SELECT * FROM assets WHERE {' AND '.join(clauses)} ORDER BY id ASC"
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            rows = conn.execute(sql, params).fetchall()
            return [r for r in (self._row_to_record(row) for row in rows) if r is not None]

    def list_assets(
        self,
        *,
        provider: Optional[str] = None,
        account_id: Optional[str] = None,
        status: Optional[str] = None,
        mapping_id: Optional[str] = None,
        media_type: Optional[str] = None,
        parent_id: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> list[AssetRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        for column, value in (
            ("provider", provider),
            ("account_id", account_id),
            ("status", status),
            ("mapping_id", mapping_id),
            ("media_type", media_type),
            ("parent_id", parent_id),
        ):
            if value is not None:
                clauses.append(f"{column}=?")
                params.append(value)
        sql = "SELECT * FROM assets"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id ASC"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([int(limit), int(offset)])
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            rows = conn.execute(sql, params).fetchall()
            return [r for r in (self._row_to_record(row) for row in rows) if r is not None]

    def list_active_by_mapping(self, mapping_id: str) -> list[AssetRecord]:
        """列出某个 STRM 映射下的所有 active 资产。"""
        return self.list_assets(mapping_id=mapping_id, status="active")

    # ------------------------------------------------------------------
    # 孤立标记 / 删除预留 / 级联状态
    # ------------------------------------------------------------------
    def mark_missing_not_in_version(
        self,
        provider: str,
        account_id: str,
        sync_version: int,
        mapping_id: Optional[str] = None,
    ) -> int:
        """将本账号本同步版本未再出现的 active 记录标记为 missing（绝不删除网盘文件）。"""
        now = _now()
        clauses = ["provider=?", "account_id=?", "status='active'", "sync_version < ?"]
        params: list[Any] = [provider, account_id, int(sync_version)]
        if mapping_id is not None:
            clauses.append("mapping_id=?")
            params.append(mapping_id)
        sql = (
            "UPDATE assets SET status='missing', updated_at=? WHERE "
            + " AND ".join(clauses)
        )
        with self.transaction() as conn:
            cursor = conn.execute(sql, [now, *params])
            return int(cursor.rowcount or 0)

    def mark_missing(self, provider: str, account_id: str, seen_before: int) -> int:
        """按 last_seen_at 阈值将长期未见记录标记为 missing（兼容 §4.3 方法名）。"""
        now = _now()
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                UPDATE assets SET status='missing', updated_at=?
                WHERE provider=? AND account_id=? AND status='active'
                  AND (last_seen_at IS NULL OR last_seen_at < ?)
                """,
                (now, provider, account_id, int(seen_before)),
            )
            return int(cursor.rowcount or 0)

    def mark_deleted(
        self,
        provider: str,
        account_id: str,
        file_id: Optional[str] = None,
        source: str = "manual",
        deleted_at: Optional[int] = None,
        cooldown_until: Optional[int] = None,
        cascade_state: str = "pending",
    ) -> bool:
        """标记资产为 deleted 并写入 Phase 3 级联删除预留字段。

        仅更新本地资产库状态，不执行任何网盘删除操作。
        """
        if not file_id:
            return False
        ts = int(deleted_at if deleted_at is not None else _now())
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                UPDATE assets SET
                    status='deleted', deleted_at=?, delete_source=?,
                    delete_cooldown_until=?, cascade_state=?, updated_at=?
                WHERE provider=? AND account_id=? AND file_id=?
                """,
                (ts, source, cooldown_until, cascade_state, ts, provider, account_id, str(file_id)),
            )
            return bool(cursor.rowcount)

    def schedule_delete(
        self,
        provider: str,
        account_id: str,
        file_id: str,
        source: str = "manual",
        cooldown_until: Optional[int] = None,
    ) -> bool:
        """将资产置为 pending_delete 并记录冷却截止时间（兼容 §4.3 方法名）。"""
        now = _now()
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                UPDATE assets SET status='pending_delete', delete_source=?,
                    delete_cooldown_until=?, cascade_state='pending', updated_at=?
                WHERE provider=? AND account_id=? AND file_id=?
                """,
                (source, cooldown_until, now, provider, account_id, str(file_id)),
            )
            return bool(cursor.rowcount)

    def update_cascade_state(
        self,
        provider: str,
        account_id: str,
        file_id: str,
        cascade_state: str,
        *,
        root_id: Optional[str] = None,
    ) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                UPDATE assets SET cascade_state=?, cascade_root_id=COALESCE(?, cascade_root_id), updated_at=?
                WHERE provider=? AND account_id=? AND file_id=?
                """,
                (cascade_state, root_id, _now(), provider, account_id, str(file_id)),
            )
            return bool(cursor.rowcount)

    # ------------------------------------------------------------------
    # Phase 3: 级联删除审计日志与统计
    # ------------------------------------------------------------------
    _CASCADE_LOG_FIELDS = (
        "created_at", "trigger_source", "trigger_path", "provider", "account_id",
        "cloud_file_id", "cloud_path", "dry_run", "to_recycle", "status",
        "deleted_hardlinks_json", "deleted_sidecars_json", "deleted_dirs_json",
        "cloud_deleted", "message",
    )

    @staticmethod
    def _cascade_json_list(value: Any) -> str:
        if value is None:
            return "[]"
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                return json.dumps(parsed if isinstance(parsed, list) else [], ensure_ascii=False)
            except Exception:
                return "[]"
        if isinstance(value, (list, tuple, set)):
            return json.dumps([str(x) for x in value if x is not None], ensure_ascii=False)
        return "[]"

    def record_cascade_delete_log(self, entry: dict[str, Any]) -> int:
        """写入一条级联删除审计日志，返回自增 ID。"""
        data = dict(entry or {})
        now = _now()
        cloud_file_id = data.get("cloud_file_id", data.get("file_id"))
        row = {
            "created_at": int(data.get("created_at") or now),
            "trigger_source": str(data.get("trigger_source") or ""),
            "trigger_path": data.get("trigger_path", data.get("path")),
            "provider": data.get("provider"),
            "account_id": data.get("account_id"),
            "cloud_file_id": str(cloud_file_id) if cloud_file_id not in (None, "") else None,
            "cloud_path": data.get("cloud_path"),
            "dry_run": int(bool(data.get("dry_run", False))),
            "to_recycle": int(bool(data.get("to_recycle", True))),
            "status": str(data.get("status") or "planned"),
            "deleted_hardlinks_json": self._cascade_json_list(
                data.get("deleted_hardlinks", data.get("deleted_hardlinks_json"))
            ),
            "deleted_sidecars_json": self._cascade_json_list(
                data.get("deleted_sidecars", data.get("deleted_sidecars_json"))
            ),
            "deleted_dirs_json": self._cascade_json_list(
                data.get("deleted_dirs", data.get("deleted_dirs_json"))
            ),
            "cloud_deleted": int(bool(data.get("cloud_deleted", False))),
            "message": data.get("message"),
        }
        columns = ", ".join(self._CASCADE_LOG_FIELDS)
        placeholders = ", ".join("?" for _ in self._CASCADE_LOG_FIELDS)
        with self.transaction() as conn:
            cursor = conn.execute(
                f"INSERT INTO cascade_delete_logs ({columns}) VALUES ({placeholders})",
                [row[col] for col in self._CASCADE_LOG_FIELDS],
            )
            return int(cursor.lastrowid or 0)

    @staticmethod
    def _row_to_cascade_log(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["deleted_hardlinks"] = _loads_json(data.pop("deleted_hardlinks_json", None), [])
        data["deleted_sidecars"] = _loads_json(data.pop("deleted_sidecars_json", None), [])
        data["deleted_dirs"] = _loads_json(data.pop("deleted_dirs_json", None), [])
        data["dry_run"] = bool(data.get("dry_run"))
        data["to_recycle"] = bool(data.get("to_recycle"))
        data["cloud_deleted"] = bool(data.get("cloud_deleted"))
        return data

    def list_cascade_delete_logs(
        self,
        *,
        status: str = "",
        trigger_source: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status=?")
            params.append(str(status))
        if trigger_source:
            clauses.append("trigger_source=?")
            params.append(str(trigger_source))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        try:
            page_i = max(1, int(page or 1))
        except (TypeError, ValueError):
            page_i = 1
        try:
            page_size_i = max(1, min(500, int(page_size or 20)))
        except (TypeError, ValueError):
            page_size_i = 20
        offset = (page_i - 1) * page_size_i
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            total = int(conn.execute(f"SELECT COUNT(*) FROM cascade_delete_logs{where}", params).fetchone()[0])
            rows = conn.execute(
                f"SELECT * FROM cascade_delete_logs{where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, page_size_i, offset],
            ).fetchall()
            items = [r for r in (self._row_to_cascade_log(row) for row in rows) if r is not None]
        return {"items": items, "total": total, "page": page_i, "page_size": page_size_i}

    def get_cascade_delete_stats(self) -> dict[str, Any]:
        stats: dict[str, Any] = {
            "total": 0,
            "planned": 0,
            "succeeded": 0,
            "skipped": 0,
            "blocked": 0,
            "circuit_open": 0,
            "failed": 0,
        }
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            total_row = conn.execute("SELECT COUNT(*) FROM cascade_delete_logs").fetchone()
            stats["total"] = int(total_row[0] or 0) if total_row is not None else 0
            for row in conn.execute("SELECT status, COUNT(*) AS count FROM cascade_delete_logs GROUP BY status"):
                stats[str(row["status"])] = int(row["count"] or 0)
        return stats

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------
    def get_stats(self) -> dict[str, Any]:
        """按 provider / account / status 统计资产数量与总大小。"""
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            overall = conn.execute(
                "SELECT COUNT(*) AS count, COALESCE(SUM(COALESCE(file_size, size, 0)), 0) AS total_size FROM assets"
            ).fetchone()
            by_provider: dict[str, dict[str, int]] = {}
            for row in conn.execute(
                """
                SELECT provider, COUNT(*) AS count,
                       COALESCE(SUM(CASE WHEN is_dir=0 THEN COALESCE(file_size, size, 0) ELSE 0 END), 0) AS total_size
                FROM assets GROUP BY provider
                """
            ):
                by_provider[row["provider"]] = {"count": int(row["count"]), "total_size": int(row["total_size"])}
            by_account: dict[str, dict[str, Any]] = {}
            for row in conn.execute(
                """
                SELECT provider, account_id, COUNT(*) AS count,
                       COALESCE(SUM(CASE WHEN is_dir=0 THEN COALESCE(file_size, size, 0) ELSE 0 END), 0) AS total_size
                FROM assets GROUP BY provider, account_id
                """
            ):
                key = row["account_id"]
                by_account[key] = {
                    "provider": row["provider"],
                    "account_id": row["account_id"],
                    "count": int(row["count"]),
                    "total_size": int(row["total_size"]),
                }
            by_status: dict[str, dict[str, int]] = {}
            for row in conn.execute(
                """
                SELECT status, COUNT(*) AS count,
                       COALESCE(SUM(CASE WHEN is_dir=0 THEN COALESCE(file_size, size, 0) ELSE 0 END), 0) AS total_size
                FROM assets GROUP BY status
                """
            ):
                by_status[row["status"]] = {"count": int(row["count"]), "total_size": int(row["total_size"])}
        return {
            "total": int(overall["count"]),
            "total_count": int(overall["count"]),
            "total_size": int(overall["total_size"]),
            "by_provider": by_provider,
            "by_account": by_account,
            "by_status": by_status,
        }

    stats = get_stats

    # ------------------------------------------------------------------
    # 同步游标 / 签到状态 / KV
    # ------------------------------------------------------------------
    def get_sync_cursor(self, provider: str, account_id: str) -> Optional[str]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute(
                "SELECT cursor FROM sync_cursors WHERE provider=? AND account_id=?",
                (provider, account_id),
            ).fetchone()
            return row["cursor"] if row else None

    def set_sync_cursor(self, provider: str, account_id: str, cursor: Optional[str]) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sync_cursors(provider, account_id, cursor, updated_at) VALUES (?,?,?,?)
                ON CONFLICT(provider, account_id) DO UPDATE SET cursor=excluded.cursor, updated_at=excluded.updated_at
                """,
                (provider, account_id, cursor, _now()),
            )

    def get_checkin_state(self, account_id: str, checkin_date: str) -> Optional[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute(
                "SELECT * FROM checkin_state WHERE account_id=? AND checkin_date=?",
                (account_id, checkin_date),
            ).fetchone()
            if row is None:
                return None
            try:
                payload = json.loads(row["result_json"]) if row["result_json"] else {}
            except Exception:
                payload = {}
            return {
                "account_id": row["account_id"],
                "checkin_date": row["checkin_date"],
                "checked_at": row["checked_at"],
                "success": bool(row["success"]),
                "result": payload,
            }

    def set_checkin_state(
        self,
        account_id: str,
        checkin_date: str,
        *,
        success: bool,
        checked_at: Optional[int] = None,
        result: Optional[dict[str, Any]] = None,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO checkin_state(account_id, checkin_date, checked_at, success, result_json)
                VALUES (?,?,?,?,?)
                ON CONFLICT(account_id, checkin_date) DO UPDATE SET
                    checked_at=excluded.checked_at, success=excluded.success, result_json=excluded.result_json
                """,
                (account_id, checkin_date, int(checked_at or _now()), int(bool(success)), json.dumps(result or {}, ensure_ascii=False)),
            )

    def get_kv(self, namespace: str, key: str) -> Optional[Any]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute(
                "SELECT value_json FROM kv_store WHERE namespace=? AND key=?",
                (namespace, key),
            ).fetchone()
            if row is None or row["value_json"] is None:
                return None
            try:
                return json.loads(row["value_json"])
            except Exception:
                return None

    def set_kv(self, namespace: str, key: str, value: Any) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO kv_store(namespace, key, value_json, updated_at) VALUES (?,?,?,?)
                ON CONFLICT(namespace, key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (namespace, key, json.dumps(value, ensure_ascii=False), _now()),
            )

    # ------------------------------------------------------------------
    # 同步运行 / 生活事件记录（§4.3 兼容）
    # ------------------------------------------------------------------
    def record_sync_run(self, run: dict[str, Any]) -> None:
        now = _now()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sync_runs(id, account_id, mapping_id, mode, status, total, skipped, failed,
                    created, updated, created_at, updated_at, started_at, finished_at, error, summary_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status, total=excluded.total, skipped=excluded.skipped,
                    failed=excluded.failed, updated=excluded.updated, updated_at=excluded.updated_at,
                    finished_at=excluded.finished_at, error=excluded.error, summary_json=excluded.summary_json
                """,
                (
                    str(run.get("id", "")), run.get("account_id"), run.get("mapping_id"),
                    run.get("mode", "full"), run.get("status", "running"),
                    int(run.get("total", 0)), int(run.get("skipped", 0)), int(run.get("failed", 0)),
                    int(run.get("created", now)), int(run.get("updated", now)),
                    int(run.get("created_at", now)), int(run.get("updated_at", now)),
                    run.get("started_at"), run.get("finished_at"), run.get("error"),
                    json.dumps(run.get("summary", {}), ensure_ascii=False),
                ),
            )

    def record_life_event(
        self,
        event_type: str,
        *,
        provider: Optional[str] = None,
        account_id: Optional[str] = None,
        file_id: Optional[str] = None,
        remote_path: Optional[str] = None,
        payload: Optional[dict[str, Any]] = None,
    ) -> int:
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO life_events(event_type, provider, account_id, file_id, remote_path,
                    payload_json, processed, created_at)
                VALUES (?,?,?,?,?,?,0,?)
                """,
                (
                    event_type, provider, account_id, file_id, remote_path,
                    json.dumps(payload or {}, ensure_ascii=False), _now(),
                ),
            )
            return int(cursor.lastrowid or 0)

    # ------------------------------------------------------------------
    # Phase 2: 转存历史
    # ------------------------------------------------------------------
    _TRANSFER_COLUMNS = (
        "id", "resource_type", "provider", "account_id", "share_url", "original_url",
        "share_code", "password", "title", "media_type", "year", "season", "source",
        "source_channel", "source_url", "target_dir_id", "target_path", "status",
        "duplicate", "task_id", "transferred_files_json", "file_count", "total_size",
        "error_message", "subscription_id", "hit_id", "dedupe_key", "created_at",
        "started_at", "finished_at", "updated_at",
    )

    @staticmethod
    def _row_to_transfer(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["transferred_files"] = _loads_json(data.pop("transferred_files_json", None), [])
        data["duplicate"] = bool(data.get("duplicate"))
        return data

    def insert_transfer_history(self, record: dict[str, Any]) -> str:
        data = dict(record or {})
        now = _now()
        rec_id = str(data.get("id") or _new_id())
        files = data.get("transferred_files", data.get("transferred_files_json", []))
        if isinstance(files, str):
            try:
                files_list = json.loads(files)
            except Exception:
                files_list = []
        else:
            files_list = files if isinstance(files, list) else []
        row = {
            "id": rec_id,
            "resource_type": data.get("resource_type") or "115",
            "provider": data.get("provider") or "p115",
            "account_id": data.get("account_id"),
            "share_url": data.get("share_url") or "",
            "original_url": data.get("original_url"),
            "share_code": data.get("share_code"),
            "password": data.get("password") or "",
            "title": data.get("title"),
            "media_type": data.get("media_type"),
            "year": data.get("year"),
            "season": data.get("season"),
            "source": data.get("source") or "manual",
            "source_channel": data.get("source_channel"),
            "source_url": data.get("source_url"),
            "target_dir_id": data.get("target_dir_id"),
            "target_path": data.get("target_path"),
            "status": data.get("status") or "pending",
            "duplicate": int(bool(data.get("duplicate", False))),
            "task_id": data.get("task_id"),
            "transferred_files_json": json.dumps(files_list, ensure_ascii=False),
            "file_count": int(data.get("file_count", len(files_list)) or 0),
            "total_size": int(data.get("total_size", 0) or 0),
            "error_message": data.get("error_message"),
            "subscription_id": data.get("subscription_id"),
            "hit_id": data.get("hit_id"),
            "dedupe_key": data.get("dedupe_key"),
            "created_at": int(data.get("created_at") or now),
            "started_at": data.get("started_at"),
            "finished_at": data.get("finished_at"),
            "updated_at": int(data.get("updated_at") or now),
        }
        columns = ", ".join(self._TRANSFER_COLUMNS)
        placeholders = ", ".join("?" for _ in self._TRANSFER_COLUMNS)
        values = [row[col] for col in self._TRANSFER_COLUMNS]
        with self.transaction() as conn:
            conn.execute(
                f"INSERT INTO transfer_history ({columns}) VALUES ({placeholders})",
                values,
            )
        return rec_id

    def update_transfer_history(self, record_id: str, **fields: Any) -> None:
        updates = dict(fields or {})
        if "transferred_files" in updates and "transferred_files_json" not in updates:
            updates["transferred_files_json"] = updates.pop("transferred_files")
        if "transferred_files_json" in updates:
            value = updates["transferred_files_json"]
            if not isinstance(value, str):
                updates["transferred_files_json"] = json.dumps(value or [], ensure_ascii=False)
                if "file_count" not in updates and isinstance(value, list):
                    updates["file_count"] = len(value)
        if "duplicate" in updates:
            updates["duplicate"] = int(bool(updates["duplicate"]))
        allowed = [c for c in self._TRANSFER_COLUMNS if c not in ("id", "created_at")]
        sets: list[str] = []
        params: list[Any] = []
        for key, value in updates.items():
            if key in allowed:
                sets.append(f"{key}=?")
                params.append(value)
        if not sets:
            sets.append("updated_at=?")
            params.append(_now())
        elif "updated_at" not in updates:
            sets.append("updated_at=?")
            params.append(_now())
        params.append(str(record_id))
        with self.transaction() as conn:
            conn.execute(f"UPDATE transfer_history SET {', '.join(sets)} WHERE id=?", params)

    def get_transfer_history(self, record_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute("SELECT * FROM transfer_history WHERE id=?", (str(record_id),)).fetchone()
            return self._row_to_transfer(row)

    def list_transfer_history(
        self,
        *,
        status: Optional[str] = None,
        account_id: Optional[str] = None,
        source: Optional[str] = None,
        keyword: Optional[str] = None,
        from_ts: Optional[int] = None,
        to_ts: Optional[int] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status=?")
            params.append(status)
        if account_id:
            clauses.append("account_id=?")
            params.append(account_id)
        if source:
            clauses.append("source=?")
            params.append(source)
        if keyword:
            like = f"%{keyword}%"
            clauses.append("(title LIKE ? OR share_code LIKE ? OR share_url LIKE ? OR original_url LIKE ?)")
            params.extend([like, like, like, like])
        if from_ts is not None:
            clauses.append("created_at>=?")
            params.append(int(from_ts))
        if to_ts is not None:
            clauses.append("created_at<=?")
            params.append(int(to_ts))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        page = max(1, int(page or 1))
        page_size = max(1, min(500, int(page_size or 50)))
        offset = (page - 1) * page_size
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            total = int(conn.execute(f"SELECT COUNT(*) FROM transfer_history{where}", params).fetchone()[0])
            rows = conn.execute(
                f"SELECT * FROM transfer_history{where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()
            return [r for r in (self._row_to_transfer(row) for row in rows) if r is not None], total

    def delete_transfer_history(self, record_id: str) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute("DELETE FROM transfer_history WHERE id=?", (str(record_id),))
            return bool(cursor.rowcount)

    def find_successful_transfer(
        self,
        provider: str,
        account_id: str,
        share_code: str,
        target_path: str,
    ) -> Optional[dict[str, Any]]:
        if not share_code:
            return None
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute(
                """
                SELECT * FROM transfer_history
                WHERE status='success' AND provider=?
                  AND COALESCE(account_id, '')=? AND share_code=?
                  AND COALESCE(target_path, '')=?
                ORDER BY created_at DESC, id DESC LIMIT 1
                """,
                (provider or "p115", account_id or "", share_code, target_path or ""),
            ).fetchone()
            return self._row_to_transfer(row)

    # ------------------------------------------------------------------
    # Phase 2: 订阅与命中
    # ------------------------------------------------------------------
    _SUBSCRIPTION_COLUMNS = (
        "id", "dedupe_key", "title", "original_title", "media_type", "year", "season",
        "tmdb_id", "douban_id", "provider", "status", "poster", "keywords_json",
        "exclude_keywords_json", "sources_json", "cloud_types_json", "quality_rules_json",
        "best_quality_score", "best_episode_count", "account_id", "target_path",
        "auto_transfer", "cron", "min_size_mb", "max_size_mb", "enabled", "run_count",
        "hit_count", "transferred_count", "last_run_at", "last_run_status", "last_error",
        "total_episodes", "start_episode", "collected_episodes",
        "downloaded_episodes_json", "missing_episodes_json",
        "created_at", "updated_at",
    )
    _SUBSCRIPTION_JSON_ALIASES = {
        "keywords": ("keywords_json", []),
        "exclude_keywords": ("exclude_keywords_json", []),
        "sources": ("sources_json", ["pansou", "tg_channel"]),
        "cloud_types": ("cloud_types_json", ["115"]),
        "quality_rules": ("quality_rules_json", {}),
        "downloaded_episodes": ("downloaded_episodes_json", []),
        "missing_episodes": ("missing_episodes_json", []),
    }

    @classmethod
    def _subscription_fields(cls, record: dict[str, Any]) -> dict[str, Any]:
        data = dict(record or {})
        out: dict[str, Any] = {}
        for column in cls._SUBSCRIPTION_COLUMNS:
            if column in data:
                out[column] = data[column]
        for alias, (column, default) in cls._SUBSCRIPTION_JSON_ALIASES.items():
            if alias in data:
                out[column] = _json_or_empty(data[alias], default)
            elif column in data:
                value = data[column]
                if isinstance(value, str):
                    out[column] = value
                else:
                    out[column] = _json_or_empty(value, default)
        for bool_col in ("auto_transfer", "enabled"):
            if bool_col in out:
                out[bool_col] = int(bool(out[bool_col]))
        status = out.get("status")
        if status in ("paused", "completed"):
            out["enabled"] = 0
        elif status == "active":
            out["enabled"] = 1
        elif "enabled" in out:
            if out["enabled"]:
                out["status"] = "active"
            else:
                out["status"] = "paused"
        return out

    @staticmethod
    def _row_to_subscription(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["keywords"] = _loads_json(data.pop("keywords_json", None), [])
        data["exclude_keywords"] = _loads_json(data.pop("exclude_keywords_json", None), [])
        data["sources"] = _loads_json(data.pop("sources_json", None), ["pansou", "tg_channel"])
        data["cloud_types"] = _loads_json(data.pop("cloud_types_json", None), ["115"])
        data["quality_rules"] = _loads_json(data.pop("quality_rules_json", None), {})
        data["downloaded_episodes"] = _loads_json(
            data.pop("downloaded_episodes_json", None), []
        )
        data["missing_episodes"] = _loads_json(
            data.pop("missing_episodes_json", None), []
        )
        data["auto_transfer"] = bool(data.get("auto_transfer"))
        data["enabled"] = bool(data.get("enabled"))
        data.setdefault("original_title", "")
        data.setdefault("provider", "p115")
        data.setdefault("status", "active")
        data.setdefault("best_quality_score", 0)
        data.setdefault("best_episode_count", 0)
        data.setdefault("total_episodes", 0)
        data.setdefault("start_episode", 1)
        data.setdefault("collected_episodes", 0)
        return data

    def _get_subscription_row(self, conn: sqlite3.Connection, sub_id: str) -> Optional[sqlite3.Row]:
        return conn.execute("SELECT * FROM subscriptions WHERE id=?", (str(sub_id),)).fetchone()

    def upsert_subscription(self, record: dict[str, Any]) -> dict[str, Any]:
        now = _now()
        fields = self._subscription_fields(record)
        with self.transaction() as conn:
            existing = None
            rec_id = fields.get("id")
            if rec_id:
                existing = self._get_subscription_row(conn, str(rec_id))
            if existing is None and fields.get("dedupe_key"):
                existing = conn.execute(
                    "SELECT * FROM subscriptions WHERE dedupe_key=?",
                    (fields["dedupe_key"],),
                ).fetchone()
            if existing is not None:
                updates = {k: v for k, v in fields.items() if k not in ("id", "created_at")}
                updates["updated_at"] = int(fields.get("updated_at") or now)
                sets = ", ".join(f"{col}=?" for col in updates)
                conn.execute(
                    f"UPDATE subscriptions SET {sets} WHERE id=?",
                    [*updates.values(), existing["id"]],
                )
                row = self._get_subscription_row(conn, existing["id"])
            else:
                defaults: dict[str, Any] = {
                    "id": _new_id(),
                    "dedupe_key": None,
                    "title": "",
                    "original_title": "",
                    "media_type": "movie",
                    "year": None,
                    "season": None,
                    "tmdb_id": None,
                    "douban_id": None,
                    "provider": "p115",
                    "status": "active",
                    "poster": "",
                    "keywords_json": "[]",
                    "exclude_keywords_json": "[]",
                    "sources_json": json.dumps(["pansou", "tg_channel"], ensure_ascii=False),
                    "cloud_types_json": json.dumps(["115"], ensure_ascii=False),
                    "quality_rules_json": "{}",
                    "best_quality_score": 0,
                    "best_episode_count": 0,
                    "total_episodes": 0,
                    "start_episode": 1,
                    "collected_episodes": 0,
                    "downloaded_episodes_json": "[]",
                    "missing_episodes_json": "[]",
                    "account_id": "",
                    "target_path": "",
                    "auto_transfer": 1,
                    "cron": "",
                    "min_size_mb": 0,
                    "max_size_mb": 0,
                    "enabled": 1,
                    "run_count": 0,
                    "hit_count": 0,
                    "transferred_count": 0,
                    "last_run_at": None,
                    "last_run_status": None,
                    "last_error": None,
                    "created_at": now,
                    "updated_at": now,
                }
                defaults.update({k: v for k, v in fields.items() if v is not None or k not in defaults})
                defaults["id"] = str(defaults.get("id") or _new_id())
                defaults["created_at"] = int(fields.get("created_at") or now)
                defaults["updated_at"] = int(fields.get("updated_at") or now)
                columns = ", ".join(self._SUBSCRIPTION_COLUMNS)
                placeholders = ", ".join("?" for _ in self._SUBSCRIPTION_COLUMNS)
                conn.execute(
                    f"INSERT INTO subscriptions ({columns}) VALUES ({placeholders})",
                    [defaults.get(col) for col in self._SUBSCRIPTION_COLUMNS],
                )
                row = self._get_subscription_row(conn, defaults["id"])
            result = self._row_to_subscription(row)
            assert result is not None
            return result

    def get_subscription(self, sub_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute("SELECT * FROM subscriptions WHERE id=?", (str(sub_id),)).fetchone()
            return self._row_to_subscription(row)

    def list_subscriptions(
        self,
        *,
        enabled: Optional[bool] = None,
        keyword: Optional[str] = None,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses: list[str] = []
        params: list[Any] = []
        if enabled is not None:
            clauses.append("enabled=?")
            params.append(int(bool(enabled)))
        if status:
            clauses.append("status=?")
            params.append(str(status).strip().lower())
        if keyword:
            like = f"%{keyword}%"
            clauses.append("(title LIKE ? OR original_title LIKE ? OR keywords_json LIKE ?)")
            params.extend([like, like, like])
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        page = max(1, int(page or 1))
        page_size = max(1, min(500, int(page_size or 50)))
        offset = (page - 1) * page_size
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            total = int(conn.execute(f"SELECT COUNT(*) FROM subscriptions{where}", params).fetchone()[0])
            rows = conn.execute(
                f"SELECT * FROM subscriptions{where} ORDER BY updated_at DESC, created_at DESC, id ASC LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()
            return [r for r in (self._row_to_subscription(row) for row in rows) if r is not None], total

    def delete_subscription(self, sub_id: str) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute("DELETE FROM subscriptions WHERE id=?", (str(sub_id),))
            return bool(cursor.rowcount)

    def update_subscription_stats(self, sub_id: str, **fields: Any) -> None:
        updates = self._subscription_fields(fields)
        updates.pop("id", None)
        updates.pop("created_at", None)
        updates.pop("dedupe_key", None)
        if "updated_at" not in updates:
            updates["updated_at"] = _now()
        sets = ", ".join(f"{col}=?" for col in updates)
        with self.transaction() as conn:
            conn.execute(
                f"UPDATE subscriptions SET {sets} WHERE id=?",
                [*updates.values(), str(sub_id)],
            )

    _HIT_COLUMNS = (
        "id", "subscription_id", "resource_type", "share_url", "password", "share_code",
        "title", "source", "source_channel", "source_url", "published_at", "size_bytes",
        "size_text", "status", "transfer_id", "matched_keyword", "dedupe_key",
        "first_seen_at", "last_seen_at", "created_at", "updated_at",
    )

    @staticmethod
    def _row_to_hit(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        return dict(row) if row is not None else None

    def find_subscription_hit(
        self, subscription_id: str, dedupe_key: str
    ) -> Optional[dict[str, Any]]:
        """按订阅 + 去重键查询已有命中记录（不改变状态）。"""
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute(
                "SELECT * FROM subscription_hits WHERE subscription_id=? AND dedupe_key=?",
                (str(subscription_id), str(dedupe_key)),
            ).fetchone()
            return self._row_to_hit(row)

    def insert_subscription_hit(self, record: dict[str, Any]) -> Optional[dict[str, Any]]:
        data = dict(record or {})
        sub_id = str(data.get("subscription_id") or "").strip()
        if not sub_id:
            raise ValueError("subscription_id is required")
        now = _now()
        resource_type = data.get("resource_type") or "115"
        share_url = str(data.get("share_url") or "")
        dedupe_key = str(data.get("dedupe_key") or "").strip()
        if not dedupe_key:
            key_src = data.get("share_code") or share_url
            dedupe_key = hashlib.sha1(
                f"{sub_id}|{resource_type}|{key_src}".encode("utf-8")
            ).hexdigest()
        row = {
            "id": str(data.get("id") or _new_id()),
            "subscription_id": sub_id,
            "resource_type": resource_type,
            "share_url": share_url,
            "password": data.get("password") or "",
            "share_code": data.get("share_code"),
            "title": data.get("title"),
            "source": data.get("source"),
            "source_channel": data.get("source_channel"),
            "source_url": data.get("source_url"),
            "published_at": data.get("published_at"),
            "size_bytes": data.get("size_bytes"),
            "size_text": data.get("size_text"),
            "status": data.get("status") or "new",
            "transfer_id": data.get("transfer_id"),
            "matched_keyword": data.get("matched_keyword"),
            "dedupe_key": dedupe_key,
            "first_seen_at": int(data.get("first_seen_at") or now),
            "last_seen_at": int(data.get("last_seen_at") or now),
            "created_at": int(data.get("created_at") or now),
            "updated_at": int(data.get("updated_at") or now),
        }
        columns = ", ".join(self._HIT_COLUMNS)
        placeholders = ", ".join("?" for _ in self._HIT_COLUMNS)
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM subscription_hits WHERE subscription_id=? AND dedupe_key=?",
                (sub_id, dedupe_key),
            ).fetchone()
            if existing is not None:
                # transferred / skipped_duplicate 视为重复跳过；其余状态（failed/new 等）
                # 更新 last_seen_at 并返回既有记录，允许后续追更重试转存。
                if str(existing["status"] or "") in {"transferred", "skipped_duplicate"}:
                    return None
                conn.execute(
                    "UPDATE subscription_hits SET last_seen_at=?, updated_at=? WHERE id=?",
                    (now, now, existing["id"]),
                )
                refreshed = conn.execute(
                    "SELECT * FROM subscription_hits WHERE id=?", (existing["id"],)
                ).fetchone()
                return self._row_to_hit(refreshed)
            conn.execute(
                f"INSERT INTO subscription_hits ({columns}) VALUES ({placeholders})",
                [row[col] for col in self._HIT_COLUMNS],
            )
            inserted = conn.execute("SELECT * FROM subscription_hits WHERE id=?", (row["id"],)).fetchone()
            return self._row_to_hit(inserted)

    def update_subscription_hit(self, hit_id: str, **fields: Any) -> None:
        allowed = [c for c in self._HIT_COLUMNS if c not in ("id", "subscription_id", "created_at")]
        sets: list[str] = []
        params: list[Any] = []
        for key, value in (fields or {}).items():
            if key in allowed:
                sets.append(f"{key}=?")
                params.append(value)
        if not sets:
            sets.append("updated_at=?")
            params.append(_now())
        elif "updated_at" not in fields:
            sets.append("updated_at=?")
            params.append(_now())
        params.append(str(hit_id))
        with self.transaction() as conn:
            conn.execute(f"UPDATE subscription_hits SET {', '.join(sets)} WHERE id=?", params)

    def list_subscription_hits(
        self,
        sub_id: str,
        *,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses = ["subscription_id=?"]
        params: list[Any] = [str(sub_id)]
        if status:
            clauses.append("status=?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses)
        page = max(1, int(page or 1))
        page_size = max(1, min(500, int(page_size or 50)))
        offset = (page - 1) * page_size
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            total = int(conn.execute(f"SELECT COUNT(*) FROM subscription_hits{where}", params).fetchone()[0])
            rows = conn.execute(
                f"SELECT * FROM subscription_hits{where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()
            return [r for r in (self._row_to_hit(row) for row in rows) if r is not None], total

    def get_subscription_hit(self, hit_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute("SELECT * FROM subscription_hits WHERE id=?", (str(hit_id),)).fetchone()
            return self._row_to_hit(row)

    # ------------------------------------------------------------------
    # Phase 2: 榜单订阅与同步日志
    # ------------------------------------------------------------------
    _CHART_COLUMNS = (
        "id", "dedupe_key", "source", "chart_key", "name", "media_type", "filters_json",
        "limit_count", "auto_subscribe", "auto_transfer", "account_id", "target_path",
        "enabled", "last_sync_at", "last_sync_status", "last_error", "created_at", "updated_at",
    )

    @classmethod
    def _chart_fields(cls, record: dict[str, Any]) -> dict[str, Any]:
        data = dict(record or {})
        out: dict[str, Any] = {}
        for column in cls._CHART_COLUMNS:
            if column in data:
                out[column] = data[column]
        if "filters" in data:
            out["filters_json"] = _json_or_empty(data["filters"], {})
        elif "filters_json" in data and not isinstance(data["filters_json"], str):
            out["filters_json"] = _json_or_empty(data["filters_json"], {})
        for bool_col in ("auto_subscribe", "auto_transfer", "enabled"):
            if bool_col in out:
                out[bool_col] = int(bool(out[bool_col]))
        return out

    @staticmethod
    def _row_to_chart(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["filters"] = _loads_json(data.pop("filters_json", None), {})
        data["auto_subscribe"] = bool(data.get("auto_subscribe"))
        data["auto_transfer"] = bool(data.get("auto_transfer"))
        data["enabled"] = bool(data.get("enabled"))
        return data

    def _get_chart_row(self, conn: sqlite3.Connection, chart_id: str) -> Optional[sqlite3.Row]:
        return conn.execute("SELECT * FROM chart_subscriptions WHERE id=?", (str(chart_id),)).fetchone()

    def upsert_chart_subscription(self, record: dict[str, Any]) -> dict[str, Any]:
        now = _now()
        fields = self._chart_fields(record)
        with self.transaction() as conn:
            existing = None
            chart_id = fields.get("id")
            if chart_id:
                existing = self._get_chart_row(conn, str(chart_id))
            if existing is None and fields.get("dedupe_key"):
                existing = conn.execute(
                    "SELECT * FROM chart_subscriptions WHERE dedupe_key=?",
                    (fields["dedupe_key"],),
                ).fetchone()
            if existing is not None:
                updates = {k: v for k, v in fields.items() if k not in ("id", "created_at")}
                updates["updated_at"] = int(fields.get("updated_at") or now)
                sets = ", ".join(f"{col}=?" for col in updates)
                conn.execute(
                    f"UPDATE chart_subscriptions SET {sets} WHERE id=?",
                    [*updates.values(), existing["id"]],
                )
                row = self._get_chart_row(conn, existing["id"])
            else:
                if not fields.get("source") or not fields.get("chart_key"):
                    raise ValueError("source and chart_key are required")
                defaults: dict[str, Any] = {
                    "id": _new_id(),
                    "dedupe_key": None,
                    "source": "",
                    "chart_key": "",
                    "name": "",
                    "media_type": "all",
                    "filters_json": "{}",
                    "limit_count": 20,
                    "auto_subscribe": 1,
                    "auto_transfer": 1,
                    "account_id": "",
                    "target_path": "",
                    "enabled": 1,
                    "last_sync_at": None,
                    "last_sync_status": None,
                    "last_error": None,
                    "created_at": now,
                    "updated_at": now,
                }
                defaults.update({k: v for k, v in fields.items() if v is not None or k not in defaults})
                defaults["id"] = str(defaults.get("id") or _new_id())
                defaults["created_at"] = int(fields.get("created_at") or now)
                defaults["updated_at"] = int(fields.get("updated_at") or now)
                columns = ", ".join(self._CHART_COLUMNS)
                placeholders = ", ".join("?" for _ in self._CHART_COLUMNS)
                conn.execute(
                    f"INSERT INTO chart_subscriptions ({columns}) VALUES ({placeholders})",
                    [defaults.get(col) for col in self._CHART_COLUMNS],
                )
                row = self._get_chart_row(conn, defaults["id"])
            result = self._row_to_chart(row)
            assert result is not None
            return result

    def get_chart_subscription(self, chart_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            row = conn.execute("SELECT * FROM chart_subscriptions WHERE id=?", (str(chart_id),)).fetchone()
            return self._row_to_chart(row)

    def list_chart_subscriptions(
        self,
        *,
        enabled: Optional[bool] = None,
        source: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if enabled is not None:
            clauses.append("enabled=?")
            params.append(int(bool(enabled)))
        if source:
            clauses.append("source=?")
            params.append(source)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            rows = conn.execute(
                f"SELECT * FROM chart_subscriptions{where} ORDER BY created_at DESC, id ASC",
                params,
            ).fetchall()
            return [r for r in (self._row_to_chart(row) for row in rows) if r is not None]

    def delete_chart_subscription(self, chart_id: str) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute("DELETE FROM chart_subscriptions WHERE id=?", (str(chart_id),))
            return bool(cursor.rowcount)

    _CHART_LOG_COLUMNS = (
        "id", "chart_id", "source", "chart_key", "status", "items_total", "items_new",
        "subscriptions_created", "transferred_count", "error_message", "detail_json",
        "started_at", "finished_at", "duration_ms", "created_at",
    )

    @staticmethod
    def _row_to_chart_log(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["detail"] = _loads_json(data.pop("detail_json", None), {})
        return data

    def record_chart_sync_log(self, log: dict[str, Any]) -> int:
        data = dict(log or {})
        now = _now()
        detail = data.get("detail", data.get("detail_json", {}))
        row = {
            "chart_id": data.get("chart_id"),
            "source": data.get("source") or "",
            "chart_key": data.get("chart_key") or "",
            "status": data.get("status") or "running",
            "items_total": int(data.get("items_total", 0) or 0),
            "items_new": int(data.get("items_new", 0) or 0),
            "subscriptions_created": int(data.get("subscriptions_created", 0) or 0),
            "transferred_count": int(data.get("transferred_count", 0) or 0),
            "error_message": data.get("error_message"),
            "detail_json": _json_or_empty(detail, {}),
            "started_at": int(data.get("started_at") or now),
            "finished_at": data.get("finished_at"),
            "duration_ms": data.get("duration_ms"),
            "created_at": int(data.get("created_at") or now),
        }
        columns = [c for c in self._CHART_LOG_COLUMNS if c != "id"]
        with self.transaction() as conn:
            cursor = conn.execute(
                f"INSERT INTO chart_sync_logs ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                [row[col] for col in columns],
            )
            return int(cursor.lastrowid or 0)

    def update_chart_sync_log(self, log_id: int, **fields: Any) -> None:
        updates = dict(fields or {})
        if "detail" in updates and "detail_json" not in updates:
            updates["detail_json"] = updates.pop("detail")
        if "detail_json" in updates and not isinstance(updates["detail_json"], str):
            updates["detail_json"] = _json_or_empty(updates["detail_json"], {})
        allowed = [c for c in self._CHART_LOG_COLUMNS if c not in ("id", "created_at")]
        sets: list[str] = []
        params: list[Any] = []
        for key, value in updates.items():
            if key in allowed:
                sets.append(f"{key}=?")
                params.append(value)
        if not sets:
            return
        params.append(int(log_id))
        with self.transaction() as conn:
            conn.execute(f"UPDATE chart_sync_logs SET {', '.join(sets)} WHERE id=?", params)

    def list_chart_sync_logs(
        self,
        *,
        chart_id: Optional[str] = None,
        source: Optional[str] = None,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses: list[str] = []
        params: list[Any] = []
        if chart_id:
            clauses.append("chart_id=?")
            params.append(chart_id)
        if source:
            clauses.append("source=?")
            params.append(source)
        if status:
            clauses.append("status=?")
            params.append(status)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        page = max(1, int(page or 1))
        page_size = max(1, min(500, int(page_size or 50)))
        offset = (page - 1) * page_size
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            total = int(conn.execute(f"SELECT COUNT(*) FROM chart_sync_logs{where}", params).fetchone()[0])
            rows = conn.execute(
                f"SELECT * FROM chart_sync_logs{where} ORDER BY started_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()
            return [r for r in (self._row_to_chart_log(row) for row in rows) if r is not None], total

    def prune_chart_sync_logs(self, keep_days: int = 90) -> int:
        cutoff = _now() - max(0, int(keep_days or 0)) * 86400
        with self.transaction() as conn:
            cursor = conn.execute("DELETE FROM chart_sync_logs WHERE started_at < ?", (cutoff,))
            return int(cursor.rowcount or 0)

    # ------------------------------------------------------------------
    # Phase 2: 榜单入订阅去重（与现有资产库按标题/年份比对）
    # ------------------------------------------------------------------
    def has_asset_matching(self, title: str, year: Optional[int] = None) -> bool:
        text = str(title or "").strip()
        if not text:
            return False
        escaped = (
            text.lower()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        like = f"%{escaped}%"
        with self._lock:
            conn = self._connect()
            self.ensure_initialized()
            rows = conn.execute(
                """
                SELECT file_name, name, cloud_path, remote_path, is_dir, extra_json
                FROM assets
                WHERE status != 'deleted'
                  AND (LOWER(COALESCE(file_name, '')) LIKE ? ESCAPE '\\'
                       OR LOWER(COALESCE(name, '')) LIKE ? ESCAPE '\\')
                """,
                (like, like),
            ).fetchall()
        year_text = str(int(year)) if year not in (None, "") else ""
        for row in rows:
            if not year_text:
                return True
            names = [
                str(row["file_name"] or "").strip().lower(),
                str(row["name"] or "").strip().lower(),
            ]
            combined = " ".join(
                [*names, str(row["cloud_path"] or "").lower(),
                 str(row["remote_path"] or "").lower(), str(row["extra_json"] or "").lower()]
            )
            if year_text in combined:
                return True
            if row["is_dir"] and any(n == text.lower() for n in names):
                return True
        return False
