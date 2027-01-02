# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.7.0 增量/全量本地缺失 STRM 补全与同秒游标边界回归测试。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest

from panhub.core import (
    AssetStore,
    AuthCredential,
    AuthSession,
    ChangeEvent,
    ChangePage,
    CloudFile,
    PageResult,
    PanHubConfig,
)
from panhub.gateway import DirectLinkGateway
from panhub.providers.p115 import P115Provider
from panhub.providers.p115.client import MockTransport
from panhub.services import LifeEventWatcher, StrmSyncService

COOKIE = "UID=100000001; CID=cid-offline; SEID=seid-offline"


def _session(account_id: str = "acc1") -> AuthSession:
    return AuthSession(
        provider="p115",
        account_id=account_id,
        authenticated=True,
        credential=AuthCredential(provider="p115", account_id=account_id, cookie=COOKIE),
    )


def _file(file_id: str, name: str, *, is_dir: bool = False, parent_id: str = "root",
          size: int = 100, mtime: int = 1700000000) -> CloudFile:
    return CloudFile(
        provider="p115", file_id=file_id, parent_id=parent_id, name=name,
        is_dir=is_dir, size=size, sha1=f"sha1-{file_id}",
        pickcode=f"pc-{file_id}", mtime=mtime,
    )


class FakeProvider:
    provider_id = "p115"

    def __init__(self, tree: Optional[dict[str, list[CloudFile]]] = None):
        self.tree = {k: list(v) for k, v in (tree or {}).items()}
        self.path_dirs = {"/media": "root"}
        self.changes_pages: list[Any] = []
        self.changes_calls: list[dict[str, Any]] = []
        self.delete_calls: list[Any] = []
        self.stat_map: dict[str, CloudFile] = {}

    def find_by_path(self, session, remote_path):
        dir_id = self.path_dirs.get(str(remote_path).rstrip("/") or "/")
        if dir_id is None:
            return None
        return CloudFile(provider="p115", file_id=dir_id, parent_id=None,
                         name=str(remote_path).rsplit("/", 1)[-1], is_dir=True)

    def list_dir(self, session, dir_id, *, cursor=None, limit=200):
        return PageResult(items=list(self.tree.get(str(dir_id), [])), next_cursor=None)

    def stat(self, session, file_id):
        return self.stat_map.get(str(file_id))

    def list_changes(self, session, *, since=None, cursor=None):
        self.changes_calls.append({"since": since, "cursor": cursor})
        if self.changes_pages:
            return self.changes_pages.pop(0)
        return ChangePage(items=[], next_cursor=cursor, has_more=False)

    def delete_to_recycle(self, session, file_ids, *, dry_run=False):
        self.delete_calls.append(tuple(file_ids))
        raise AssertionError("同步流程不得调用网盘删除")


class RecordingRefresh:
    def __init__(self):
        self.calls: list[list[str]] = []

    def enqueue(self, paths, mode=None):
        self.calls.append(list(paths))
        return len(self.calls)


def _build(tmp_path: Path, provider: FakeProvider, *, conflict: str = "newer", root: Optional[Path] = None,
           mapping_id: str = "m1") -> tuple[StrmSyncService, AssetStore, DirectLinkGateway, Path, RecordingRefresh]:
    root = root or (tmp_path / "strm")
    config = PanHubConfig(
        enabled=True,
        accounts=[{"id": "acc1", "provider": "p115", "name": "离线账号",
                   "auth": {"type": "cookie", "cookie": COOKIE}}],
        strm_mappings=[{
            "id": mapping_id, "account_id": "acc1", "provider": "p115",
            "remote_path": "/media", "local_path": str(root),
            "media_type": "mixed", "extensions": [".mkv", ".mp4"],
            "recursive": True, "url_mode": "gateway_302",
            "conflict": conflict, "cleanup_orphan": False, "enabled": True,
        }],
        gateway={"enabled": True, "public_base_url": "https://media.offline.test",
                 "sign_secret": "offline-secret", "token_ttl_seconds": 300},
        life_events={"enabled": False},
    )
    store = AssetStore(tmp_path / "assets.db")
    store.ensure_initialized()
    gateway = DirectLinkGateway(config.gateway)
    refresh = RecordingRefresh()
    service = StrmSyncService(
        config, store=store, gateway=gateway, media_refresh=refresh,
        providers={("p115", "acc1"): provider},
        sessions={("p115", "acc1"): _session()},
    )
    return service, store, gateway, root, refresh


# ---------------------------------------------------------------------------
# 全量同步补全本地缺失 STRM
# ---------------------------------------------------------------------------
def test_full_sync_without_force_recreates_deleted_local_strm(tmp_path: Path):
    provider = FakeProvider(tree={"root": [_file("f1", "movie.mkv")]})
    service, store, gateway, root, _refresh = _build(tmp_path, provider, conflict="newer")
    first = service.sync_full()
    assert first["status"] == "succeeded"
    assert first["created"] == 1
    target = root / "movie.strm"
    assert target.exists()
    original = target.read_text(encoding="utf-8").strip()
    assert gateway.token_is_stable(original.rsplit("/", 1)[-1]) is True

    # 索引仍 active、云盘元数据未变，仅本地文件被删除
    target.unlink()
    second = service.sync_full(force=False)
    assert second["status"] == "succeeded"
    assert second["total"] == 1
    assert second["created"] == 1
    assert second["skipped"] == 0
    assert target.exists()
    new_content = target.read_text(encoding="utf-8").strip()
    assert new_content.startswith("https://media.offline.test/api/v1/plugin/PanHub/direct-link/")
    token = new_content.rsplit("/", 1)[-1]
    assert gateway.token_is_stable(token) is True
    assert gateway.verify_signature(token, now=9999999999.0) is True
    assert store.get_by_cloud_key("p115", "acc1", "f1").status == "active"

    # 再次全量且文件存在时保持跳过，不重复写入
    third = service.sync_full(force=False)
    assert third["created"] == 0 and third["skipped"] == 1
    store.close()


# ---------------------------------------------------------------------------
# 增量同步补全本地缺失 STRM
# ---------------------------------------------------------------------------
def test_incremental_sync_recreates_all_or_partial_missing_local_strm_without_events(tmp_path: Path):
    provider = FakeProvider(tree={
        "root": [_file("f1", "movie.mkv"), _file("d1", "tv", is_dir=True)],
        "d1": [_file("f2", "ep01.mkv", parent_id="d1")],
    })
    service, store, gateway, root, refresh = _build(tmp_path, provider)
    assert service.sync_full()["status"] == "succeeded"
    movie = root / "movie.strm"
    episode = root / "tv" / "ep01.strm"
    assert movie.exists() and episode.exists()

    # 1) 本地部分删除，增量无新事件 -> 仅补缺失的一个并触发刷新
    movie.unlink()
    provider.changes_pages = [
        ChangePage(items=[], next_cursor="100", has_more=False, latest_time=100),
    ]
    summary = service.sync_incremental()
    assert summary["status"] == "succeeded"
    assert summary["created"] == 1
    assert summary["failed"] == 0
    assert movie.exists() and episode.exists()
    content = movie.read_text(encoding="utf-8").strip()
    token = content.rsplit("/", 1)[-1]
    assert gateway.token_is_stable(token) is True
    assert gateway.verify_signature(token, now=9999999999.0) is True
    assert refresh.calls and str(movie) in refresh.calls[-1]
    assert store.get_sync_cursor("p115", "acc1") == "100"

    # 2) 本地整个目录被清空，增量无新事件 -> 全部自动补全
    for path in list(root.rglob("*.strm")):
        path.unlink()
    provider.changes_pages = [
        ChangePage(items=[], next_cursor="200", has_more=False, latest_time=200),
    ]
    summary2 = service.sync_incremental()
    assert summary2["status"] == "succeeded"
    assert summary2["created"] == 2
    assert summary2["total"] == 2
    assert movie.exists() and episode.exists()
    for path in (movie, episode):
        token2 = path.read_text(encoding="utf-8").strip().rsplit("/", 1)[-1]
        assert gateway.token_is_stable(token2) is True
        assert gateway.verify_signature(token2, now=9999999999.0) is True
    assert set(refresh.calls[-1]) == {str(movie), str(episode)}
    store.close()


def test_incremental_cloud_delete_not_recreated_but_other_missing_is(tmp_path: Path):
    provider = FakeProvider(tree={
        "root": [_file("f1", "deleted.mkv"), _file("f2", "keep.mkv")],
    })
    service, store, _gateway, root, _refresh = _build(tmp_path, provider)
    assert service.sync_full()["status"] == "succeeded"
    deleted = root / "deleted.strm"
    keep = root / "keep.strm"
    # 用户先清空本地两份文件，同时云端删除事件删除 f1
    deleted.unlink()
    keep.unlink()
    provider.changes_pages = [
        ChangePage(items=[ChangeEvent(
            provider="p115", account_id="acc1", event_type="delete", file_id="f1",
            name="deleted.mkv", remote_path="/media/deleted.mkv",
            occurred_at=300, event_id="ev-del-1",
        )], next_cursor="300", has_more=False, latest_time=300),
    ]
    summary = service.sync_incremental()
    assert summary["status"] == "succeeded"
    assert deleted.exists() is False  # 云端已删除文件绝不误补
    assert keep.exists() is True      # 其他仅本地缺失文件正常补全
    assert summary["created"] == 1
    assert store.get_by_cloud_key("p115", "acc1", "f1").status == "missing"
    assert store.get_by_cloud_key("p115", "acc1", "f2").status == "active"
    assert provider.delete_calls == []
    store.close()


def test_incremental_mapping_local_path_change_rebuilds_inside_new_root(tmp_path: Path):
    provider = FakeProvider(tree={"root": [_file("f1", "movie.mkv")]})
    old_root = tmp_path / "old_strm"
    new_root = tmp_path / "new_strm"
    service, store, _gateway, root, _refresh = _build(tmp_path, provider, root=old_root)
    assert service.sync_full()["status"] == "succeeded"
    assert (old_root / "movie.strm").exists()
    # 云盘目录映射的本地根目录变更，旧本地文件删除后增量补全必须落到新根目录
    (old_root / "movie.strm").unlink()
    mapping = service.config.strm_mappings[0]
    if isinstance(mapping, dict):
        mapping["local_path"] = str(new_root)
    else:
        mapping.local_path = str(new_root)
    provider.changes_pages = [
        ChangePage(items=[], next_cursor="400", has_more=False, latest_time=400),
    ]
    summary = service.sync_incremental()
    assert summary["status"] == "succeeded"
    assert summary["created"] == 1
    assert (new_root / "movie.strm").exists()
    asset = store.get_by_cloud_key("p115", "acc1", "f1")
    assert asset is not None
    assert Path(asset.strm_path) == new_root / "movie.strm"
    assert str(asset.strm_path).startswith(str(new_root.resolve()))
    store.close()


# ---------------------------------------------------------------------------
# 游标同秒边界、事件去重与映射外事件
# ---------------------------------------------------------------------------
def test_p115_provider_plain_watermark_cursor_excludes_equal_second_and_advances():
    calls: list[dict[str, Any]] = []

    def handler(method, url, *, params=None, data=None, headers=None, timeout=None):
        calls.append({"params": params})
        return {"state": True, "data": {
            "count": 1, "next_page": False,
            "list": [{"id": "ev-boundary", "type": 22, "file_id": "f1",
                      "file_name": "deleted.mkv", "update_time": 1000}],
        }}

    opts = {"min_interval": 0, "bucket_capacity": 10, "max_retries": 0,
            "backoff_base": 0.0, "jitter": 0.0, "sleep": lambda _d: None}
    provider = P115Provider(account_id="acc1", transport=MockTransport(handler), **opts)
    # 首次无游标：包含边界事件
    first = provider.list_changes(_session(), since=1000, cursor=None)
    assert [e.event_id for e in first.items] == ["ev-boundary"]
    assert first.next_cursor == "1000"
    # 持久化游标为纯数字水位：同秒事件不再重放，且游标推进到 1001
    second = provider.list_changes(_session(), since=1000, cursor="1000")
    assert second.items == []
    assert second.next_cursor == "1001"
    # 分页续传 off: 仍保持原始水位包含语义
    resumed = provider.list_changes(_session(), since=1000, cursor="off:0:1000:1000")
    assert [e.event_id for e in resumed.items] == ["ev-boundary"]


def test_incremental_same_timestamp_event_not_replayed_and_outside_mapping_no_stats(tmp_path: Path):
    provider = FakeProvider(tree={"root": [_file("f1", "movie.mkv")]})
    service, store, _gateway, root, _refresh = _build(tmp_path, provider)
    assert service.sync_full()["status"] == "succeeded"
    store.set_sync_cursor("p115", "acc1", "1000")

    # 映射外同秒事件：不重复处理、不污染统计，水位推进到 1001
    outside = ChangeEvent(
        provider="p115", account_id="acc1", event_type="create", file_id="out1",
        name="outside.mkv", remote_path="/other/outside.mkv",
        size=10, occurred_at=1000, event_id="ev-out-1",
    )
    provider.changes_pages = [
        ChangePage(items=[outside], next_cursor="1000", has_more=False, latest_time=1000),
        ChangePage(items=[outside], next_cursor="1000", has_more=False, latest_time=1000),
    ]
    first = service.sync_incremental()
    assert first["status"] == "succeeded"
    assert first["total"] == 0 and first["created"] == 0
    assert first["updated"] == 0 and first["skipped"] == 0
    assert store.get_sync_cursor("p115", "acc1") == "1001"
    assert not (tmp_path / "other").exists()

    second = service.sync_incremental()
    assert second["status"] == "succeeded"
    assert second["created"] == 0 and second["updated"] == 0 and second["skipped"] == 0
    assert store.get_sync_cursor("p115", "acc1") == "1001"

    # 映射内同秒事件：首次处理，水位推进；重复拉取不重复建/改
    inside = ChangeEvent(
        provider="p115", account_id="acc1", event_type="create", file_id="f2",
        name="inside.mkv", remote_path="/media/inside.mkv",
        size=10, occurred_at=1101, event_id="ev-in-1",
        payload={"pickcode": "pc-f2"},
    )
    product = root / "inside.strm"
    product.unlink(missing_ok=True)
    provider.changes_pages = [
        ChangePage(items=[inside], next_cursor="1101", has_more=False, latest_time=1101),
        ChangePage(items=[inside], next_cursor="1101", has_more=False, latest_time=1101),
    ]
    third = service.sync_incremental()
    assert third["status"] == "succeeded"
    assert third["created"] == 1
    assert product.exists()
    assert store.get_sync_cursor("p115", "acc1") == "1101"
    fourth = service.sync_incremental()
    assert fourth["status"] == "succeeded"
    assert fourth["created"] == 0 and fourth["updated"] == 0
    assert store.get_sync_cursor("p115", "acc1") == "1102"
    store.close()


def test_life_event_watcher_boundary_cursor_advances_and_persistent_dedupe(tmp_path: Path):
    store = AssetStore(tmp_path / "watch.db")
    store.initialize()
    store.set_kv("life_events", "cursor:p115:acc1", "1000")

    event = ChangeEvent(
        provider="p115", account_id="acc1", event_type="create", file_id="f1",
        name="movie.mkv", remote_path="/media/movie.mkv", size=10,
        occurred_at=1000, event_id="ev-same-second",
    )

    class FakeSync:
        def __init__(self):
            self.calls = 0

        def apply_event(self, provider, account_id, ev):
            self.calls += 1
            return {"created": 1}

    fake_sync = FakeSync()

    def fetcher(*args, **kwargs):
        # 模拟边界重放：即使 fetcher 重复返回同秒事件，也应去重且水位前进
        return ChangePage(items=[event], next_cursor="1000", has_more=False, latest_time=1000)

    watcher = LifeEventWatcher(
        {"enabled": True, "watch_events": ["create"]},
        strm_sync=fake_sync,
        event_fetcher=fetcher,
        accounts=[("p115", "acc1")],
        store=store,
        dedup_ttl=0,
    )
    first = watcher.poll_once()
    assert first["processed"] == 1
    assert store.get_kv("life_events", "cursor:p115:acc1") == "1001"
    rows = store.conn.execute("SELECT COUNT(*) AS c FROM life_events").fetchone()
    assert rows["c"] == 1
    assert fake_sync.calls == 1

    # 同一 watcher 再轮询：重复事件去重，life_events 不增长
    second = watcher.poll_once()
    assert second["duplicates"] == 1
    assert store.get_kv("life_events", "cursor:p115:acc1") == "1001"
    rows2 = store.conn.execute("SELECT COUNT(*) AS c FROM life_events").fetchone()
    assert rows2["c"] == 1
    assert fake_sync.calls == 1

    # 新 watcher 实例（模拟重启）仍通过持久指纹去重，不堆积重复 life_events
    watcher2 = LifeEventWatcher(
        {"enabled": True, "watch_events": ["create"]},
        strm_sync=fake_sync,
        event_fetcher=fetcher,
        accounts=[("p115", "acc1")],
        store=store,
        dedup_ttl=0,
    )
    third = watcher2.poll_once()
    assert third["duplicates"] == 1
    rows3 = store.conn.execute("SELECT COUNT(*) AS c FROM life_events").fetchone()
    assert rows3["c"] == 1
    assert fake_sync.calls == 1
    store.close()
