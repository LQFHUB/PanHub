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

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional, Union

from .models import AssetRecord

SCHEMA_VERSION = 3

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

_MIGRATIONS: list[tuple[int, str]] = [
    (1, _MIGRATION_1),
    (2, _MIGRATION_2),
    (3, _MIGRATION_3),
]


def _now() -> int:
    return int(time.time())


def _json_or_empty(value: Any, default: Any) -> str:
    if value is None:
        value = default
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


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
                    conn.executescript(script)
                    conn.execute(
                        "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                        (version, _now()),
                    )
                except sqlite3.Error:
                    # executescript 会隐式提交，忽略重复执行的竞态错误后继续校验
                    if version not in {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}:
                        raise
            self._initialized = True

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
