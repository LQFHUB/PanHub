# SPDX-License-Identifier: GPL-3.0-or-later
"""核心抽象、驱动注册表与 SQLite 资产库离线测试。"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from panhub.core import (
    AssetRecord,
    AssetStore,
    AuthCredential,
    AuthSession,
    CloudFile,
    ProviderCapabilities,
    ProviderRegistry,
    ProviderAuthError,
    ProviderError,
    ProviderNotSupportedError,
    ProviderRiskControlError,
    DeleteResult,
    DirectLink,
    PageResult,
    QRCodeSession,
    ChangePage,
    CheckinResult,
    TransferRequest,
    TransferResult,
)
from panhub.core.provider import CloudProvider
from panhub.core.asset_store import SCHEMA_VERSION


class DummyProvider(CloudProvider):
    provider_id = "dummy"
    created = 0

    def __init__(self, account_id: str = "default", **kwargs):
        self.account_id = account_id
        self.closed = False
        DummyProvider.created += 1

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(qr_login=True, checkin=True, direct_link=True)

    def validate_auth(self, auth: AuthCredential) -> AuthSession:
        return AuthSession(
            provider=self.provider_id,
            account_id=auth.account_id,
            authenticated=bool(auth.cookie),
            credential=auth if auth.cookie else None,
        )

    def get_account_info(self, session: AuthSession):
        return None

    def list_dir(self, session, dir_id, *, cursor=None, limit=200):
        return PageResult(items=[])

    def stat(self, session, file_id):
        return None

    def find_by_path(self, session, remote_path):
        return None

    def get_direct_link(self, session, file, *, user_agent=None):
        return DirectLink(url="https://offline.invalid/link")

    def close(self) -> None:
        self.closed = True

    def generate_qr(self):
        return QRCodeSession(session_id="s", provider="dummy", status="pending", qr_content="x")

    def poll_qr(self, session_id):
        return QRCodeSession(session_id=session_id, provider="dummy", status="pending", qr_content="x")

    def checkin(self, session):
        return CheckinResult(account_id=session.account_id, success=True)

    def list_changes(self, session, *, since=None, cursor=None):
        return ChangePage(items=[])


# ---------------------------------------------------------------------------
# ProviderCapabilities / CloudProvider
# ---------------------------------------------------------------------------
def test_capabilities_defaults_and_as_dict():
    caps = ProviderCapabilities()
    data = caps.as_dict()
    assert data["qr_login"] is False
    assert data["cookie_auth"] is True
    assert data["checkin"] is False
    assert data["direct_link"] is False
    assert data["list_dir"] is True
    assert data["incremental_changes"] is False
    assert data["transfer"] is False
    assert data["delete_to_recycle"] is False
    assert data["max_batch_size"] == 200
    assert data["link_ua_required"] is False
    assert set(data) == {
        "qr_login", "cookie_auth", "checkin", "direct_link", "list_dir",
        "incremental_changes", "transfer", "delete_to_recycle", "max_batch_size",
        "link_ua_required",
    }
    custom = ProviderCapabilities(qr_login=True, max_batch_size=50, link_ua_required=True)
    assert custom.as_dict()["max_batch_size"] == 50
    assert custom.as_dict()["qr_login"] is True


def test_cloud_provider_is_abstract_and_reserves_phase2_phase3():
    with pytest.raises(TypeError):
        CloudProvider()  # type: ignore[abstract]

    provider = DummyProvider(account_id="acc1")
    session = AuthSession(provider="dummy", account_id="acc1", authenticated=True)
    with pytest.raises(NotImplementedError, match="Phase 2"):
        provider.transfer(session, TransferRequest(source_url="https://offline.invalid/x"))
    with pytest.raises(NotImplementedError, match="Phase 3"):
        provider.delete_to_recycle(session, ["f1"], dry_run=True)
    # 预留方法不得真正执行任何删除
    assert provider.closed is False

    assert issubclass(ProviderAuthError, ProviderError)
    assert issubclass(ProviderNotSupportedError, NotImplementedError)
    assert issubclass(ProviderNotSupportedError, ProviderError)
    risk = ProviderRiskControlError("rate", code=429, retry_after=1.5)
    assert risk.code == 429 and risk.retry_after == 1.5
    assert isinstance(risk, ProviderError)


# ---------------------------------------------------------------------------
# ProviderRegistry
# ---------------------------------------------------------------------------
def test_registry_register_unregister_and_errors():
    reg = ProviderRegistry()
    assert reg.get("dummy") is None
    assert reg.list_provider_ids() == []
    with pytest.raises(KeyError):
        reg.require("missing")

    # 类装饰器 / 显式注册
    assert reg.register(DummyProvider) is DummyProvider
    assert reg.require("dummy") is DummyProvider
    assert reg.get_provider_class("dummy") is DummyProvider
    assert reg.list_provider_ids() == ["dummy"]
    assert reg.get_capabilities("dummy")["checkin"] is True

    # 同类别重复注册幂等，不同类别重复注册报错
    assert reg.register("dummy", DummyProvider) is DummyProvider
    with pytest.raises(ValueError):
        reg.register("dummy", type("Other", (DummyProvider,), {"provider_id": "dummy"}))
    assert reg.register("dummy", type("Over", (DummyProvider,), {"provider_id": "dummy"}), overwrite=True)

    # 非法类
    with pytest.raises(TypeError):
        reg.register("bad", object)  # type: ignore[arg-type]

    # 装饰器写法
    @reg.register("deco")
    class Deco(DummyProvider):
        provider_id = "deco"

    assert reg.get("deco") is Deco
    assert reg.unregister("deco") is False  # 无运行实例
    assert reg.get("deco") is None
    assert reg.unregister("missing") is False

    providers = reg.list_providers()
    assert {item["provider_id"] for item in providers} == {"dummy"}


def test_registry_runtime_cache_per_account_and_close():
    reg = ProviderRegistry()
    reg.register("dummy", DummyProvider)
    a1 = reg.get_instance("dummy", "acc1")
    a1_again = reg.get_instance("dummy", "acc1")
    a2 = reg.get_instance("dummy", "acc2")
    assert a1 is a1_again
    assert a1 is not a2
    assert a1.account_id == "acc1"
    assert reg.runtime_count == 2
    assert reg.get_cached_instance("dummy", "acc1") is a1
    assert reg.pop_instance("dummy", "acc1") is a1
    assert a1.closed is True
    assert reg.runtime_count == 1

    # close_account / close_provider / close_all
    reg.get_instance("dummy", "acc1")
    assert reg.close_account("dummy", "acc2") is True
    assert a2.closed is True
    assert reg.close_account("dummy", "missing") is False
    reg.get_instance("dummy", "acc3")
    assert reg.close_provider("dummy") == 2
    assert reg.runtime_count == 0

    inst = reg.get_instance("dummy", "acc9")
    # unregister 会关闭并移除该驱动的所有实例
    assert reg.unregister("dummy") is True
    assert inst.closed is True
    assert reg.runtime_count == 0

    # 未知驱动
    with pytest.raises(KeyError):
        reg.get_instance("nope", "acc1")


def test_registry_factory_and_thread_safe_singleton():
    reg = ProviderRegistry()
    calls = []

    def factory(account_id, **kwargs):
        calls.append((account_id, kwargs))
        return DummyProvider(account_id=account_id, **kwargs)

    reg.register("dummy", DummyProvider, factory=factory)
    inst = reg.get_instance("dummy", "acc1", foo="bar")
    assert inst.account_id == "acc1"
    assert calls == [("acc1", {"foo": "bar"})]
    assert reg.get_instance("dummy", "acc1") is inst

    results = []

    def worker():
        results.append(reg.get_instance("dummy", "acc2"))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({id(item) for item in results}) == 1
    reg.close_all()
    assert all(item.closed for item in results)
    assert reg.runtime_count == 0
    # 幂等
    reg.close_all()
    assert reg.runtime_count == 0


# ---------------------------------------------------------------------------
# AssetStore
# ---------------------------------------------------------------------------
def _record(file_id: str, **kwargs) -> AssetRecord:
    base = dict(
        provider="p115",
        account_id="acc1",
        file_id=file_id,
        file_name=f"{file_id}.mkv",
        file_size=100,
        sha1=f"sha1-{file_id}",
        cloud_path=f"/media/{file_id}.mkv",
        strm_path=f"/strm/{file_id}.strm",
        mapping_id="m1",
        status="active",
    )
    base.update(kwargs)
    return AssetRecord(**base)


def test_asset_store_wal_and_versioned_migrations(tmp_path: Path):
    db = tmp_path / "sub" / "panhub.db"
    store = AssetStore(db)
    store.initialize()
    assert store.conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert store.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    versions = {row["version"] for row in store.conn.execute("SELECT version FROM schema_migrations")}
    assert versions == {1, 2, 3, 4, 5, 6}
    assert SCHEMA_VERSION == 6

    columns = {row["name"] for row in store.conn.execute("PRAGMA table_info(assets)")}
    assert {
        "provider", "account_id", "file_id", "strm_path", "cloud_path", "sha1",
        "status", "deleted_at", "delete_source", "delete_cooldown_until", "cascade_state",
    }.issubset(columns)
    tables = {row["name"] for row in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"assets", "schema_migrations", "sync_runs", "life_events", "media_refresh_tasks",
            "sync_cursors", "checkin_state", "kv_store"}.issubset(tables)

    # 幂等迁移
    store.initialize()
    versions_again = [row["version"] for row in store.conn.execute("SELECT version FROM schema_migrations")]
    assert sorted(versions_again) == [1, 2, 3, 4, 5, 6]
    store.close()
    assert store._conn is None


def test_asset_store_upsert_batch_and_unique_constraint(tmp_path: Path):
    store = AssetStore(tmp_path / "assets.db")
    store.initialize()

    first = store.upsert_asset(_record("f1"))
    assert first.id is not None
    assert first.extra == {}
    assert first.created_at is not None
    created_at = first.created_at

    # 相同 (provider, account_id, file_id) 更新而非新增
    updated = store.upsert_asset(
        _record("f1", file_name="renamed.mkv", file_size=999, media_type="movie",
                hardlink_paths=["/hl/a"], extra={"tag": "x"})
    )
    assert updated.id == first.id
    assert updated.file_name == "renamed.mkv"
    assert updated.file_size == 999
    assert updated.media_type == "movie"
    assert updated.hardlink_paths == ["/hl/a"]
    assert updated.extra == {"tag": "x"}
    assert updated.created_at == created_at
    assert len(store.list_assets()) == 1

    # 批量 upsert（dict 与对象混合，含别名键）
    batch = store.upsert_assets([
        _record("f2", file_size=200, is_dir=False),
        {"provider": "p115", "account_id": "acc1", "file_id": "f3", "name": "f3.mkv",
         "size": 300, "remote_path": "/media/f3.mkv", "local_strm_path": "/strm/f3.strm"},
        {"provider": "p115", "account_id": "acc2", "file_id": "f1", "file_name": "other.mkv"},
    ])
    assert len(batch) == 3
    assert len(store.list_assets()) == 4
    assert store.upsert_assets([]) == []
    with pytest.raises(ValueError):
        store.upsert_asset({"provider": "p115", "account_id": "acc1"})
    with pytest.raises(TypeError):
        store.upsert_asset("not-an-asset")

    # 查询接口
    assert store.get_asset("p115", "acc1", "f1").file_name == "renamed.mkv"
    assert store.get_by_cloud_key("p115", "acc1", "f2").file_id == "f2"
    assert store.get_by_strm_path("/strm/f3.strm").file_id == "f3"
    assert store.get_by_cloud_path("p115", "acc2", "/media/f1.mkv") is None
    by_cloud = store.get_by_cloud_path("p115", "acc1", "/media/f2.mkv")
    assert by_cloud is not None and by_cloud.file_id == "f2"
    assert {r.file_id for r in store.find_by_sha1("sha1-f2", provider="p115", account_id="acc1")} == {"f2"}
    assert store.find_by_sha1("") == []
    assert len(store.list_assets(provider="p115", account_id="acc2")) == 1
    assert len(store.list_active_by_mapping("m1")) >= 2
    assert len(store.list_assets(limit=2, offset=1)) == 2
    store.close()


def test_asset_store_missing_deleted_cascade_and_stats(tmp_path: Path):
    store = AssetStore(tmp_path / "assets.db")
    store.initialize()
    store.upsert_assets([
        _record("f1", sync_version=1, file_size=100),
        _record("f2", sync_version=1, file_size=200),
        _record("f3", sync_version=2, file_size=None, is_dir=True),
    ])
    # mark_missing_not_in_version 仅标记旧版本 active 记录
    marked = store.mark_missing_not_in_version("p115", "acc1", 2, mapping_id="m1")
    assert marked == 2
    assert store.get_asset("p115", "acc1", "f1").status == "missing"
    assert store.get_asset("p115", "acc1", "f3").status == "active"

    # mark_missing 按 last_seen_at 阈值标记
    store.upsert_asset({"provider": "p115", "account_id": "acc1", "file_id": "f4",
                        "file_name": "f4.mkv", "file_size": 300, "last_seen_at": 10, "status": "active"})
    assert store.mark_missing("p115", "acc1", 100) == 2  # f3(last_seen 为空) + f4
    assert store.get_asset("p115", "acc1", "f4").status == "missing"

    # Phase 3 级联删除预留字段（仅本地标记，不执行远端删除）
    assert store.mark_deleted("p115", "acc1", "f1", source="life_event",
                             deleted_at=1000, cooldown_until=2000) is True
    deleted = store.get_asset("p115", "acc1", "f1")
    assert deleted.status == "deleted"
    assert deleted.deleted_at == 1000
    assert deleted.delete_source == "life_event"
    assert deleted.delete_cooldown_until == 2000
    assert deleted.cascade_state == "pending"
    assert store.mark_deleted("p115", "acc1", None) is False
    assert store.mark_deleted("p115", "acc1", "missing-id") is False
    assert store.find_by_sha1("sha1-f1") == []
    assert len(store.find_by_sha1("sha1-f1", include_deleted=True)) == 1

    assert store.schedule_delete("p115", "acc1", "f2", source="admin", cooldown_until=9999) is True
    scheduled = store.get_asset("p115", "acc1", "f2")
    assert scheduled.status == "pending_delete"
    assert scheduled.delete_source == "admin"
    assert scheduled.delete_cooldown_until == 9999
    assert scheduled.cascade_state == "pending"
    assert store.update_cascade_state("p115", "acc1", "f2", "running", root_id="root-1") is True
    cascaded = store.get_asset("p115", "acc1", "f2")
    assert cascaded.cascade_state == "running"
    assert store.update_cascade_state("p115", "acc1", "missing", "done") is False

    stats = store.get_stats()
    assert stats["total"] == stats["total_count"] == 4
    assert stats["total_size"] == 600
    assert stats["by_provider"]["p115"]["count"] == 4
    assert stats["by_provider"]["p115"]["total_size"] == 600  # 目录不计入大小
    assert stats["by_account"]["acc1"]["count"] == 4
    assert stats["by_status"]["deleted"]["count"] == 1
    assert stats["by_status"]["pending_delete"]["count"] == 1
    assert stats["by_status"]["missing"]["count"] == 2
    assert store.stats() == stats
    store.close()


def test_asset_store_cursor_kv_checkin_and_records(tmp_path: Path):
    store = AssetStore(tmp_path / "state.db")
    with store as active:
        active.set_sync_cursor("p115", "acc1", "12345")
        assert active.get_sync_cursor("p115", "acc1") == "12345"
        active.set_sync_cursor("p115", "acc1", "12346")
        assert active.get_sync_cursor("p115", "acc1") == "12346"
        assert active.get_sync_cursor("p115", "missing") is None

        active.set_kv("ns", "key", {"a": 1})
        assert active.get_kv("ns", "key") == {"a": 1}
        assert active.get_kv("ns", "missing") is None

        active.set_checkin_state("acc1", "2025-01-01", success=True, checked_at=100, result={"reward": "1G"})
        state = active.get_checkin_state("acc1", "2025-01-01")
        assert state["success"] is True
        assert state["checked_at"] == 100
        assert state["result"] == {"reward": "1G"}
        assert active.get_checkin_state("acc1", "2025-01-02") is None

        active.record_sync_run({"id": "run1", "mode": "full", "status": "succeeded", "total": 5,
                                "started_at": 10, "finished_at": 20, "summary": {"created": 2}})
        active.record_sync_run({"id": "run1", "mode": "full", "status": "failed", "total": 6,
                                "started_at": 10, "finished_at": 30, "error": "boom"})
        row = active.conn.execute("SELECT * FROM sync_runs WHERE id='run1'").fetchone()
        assert row["status"] == "failed" and row["total"] == 6 and row["error"] == "boom"
        event_id = active.record_life_event("create", provider="p115", account_id="acc1",
                                            file_id="f1", remote_path="/a.mkv", payload={"x": 1})
        assert event_id > 0
        event_row = active.conn.execute("SELECT * FROM life_events WHERE id=?", (event_id,)).fetchone()
        assert event_row["processed"] == 0
        assert event_row["event_type"] == "create"
    # 上下文管理器退出后关闭
    assert store._conn is None


def test_asset_store_multithreaded_read_write_safety(tmp_path: Path):
    store = AssetStore(tmp_path / "mt.db")
    store.initialize()
    errors = []

    def writer(thread_idx: int):
        try:
            for i in range(15):
                file_id = f"t{thread_idx}-{i}"
                store.upsert_asset(_record(file_id, file_size=10 + i))
                if i % 3 == 0:
                    store.set_kv("mt", file_id, {"ok": True})
        except Exception as exc:  # pragma: no cover - 失败时输出到断言
            errors.append(exc)

    def reader():
        try:
            for _ in range(40):
                store.list_assets(provider="p115", account_id="acc1", limit=10)
                store.get_stats()
                store.get_by_cloud_key("p115", "acc1", "t0-0")
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    threads += [threading.Thread(target=reader) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert store.get_stats()["total"] == 60
    assert store.get_kv("mt", "t0-0") == {"ok": True}
    store.close()
