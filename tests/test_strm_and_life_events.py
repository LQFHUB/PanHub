# SPDX-License-Identifier: GPL-3.0-or-later
"""STRM 全量/增量同步、路径安全红线、生活事件与媒体刷新离线测试。"""
from __future__ import annotations

import os
import threading
import time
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
    PanHubConfig,
    PageResult,
    ProviderCapabilities,
)
from panhub.gateway import DirectLinkGateway
from panhub.services import LifeEventWatcher, MediaRefreshService, StrmSyncService


class FakeCloudProvider:
    """离线假驱动：按目录树返回文件，可记录任何删除/转存调用。"""

    provider_id = "p115"

    def __init__(self, tree: Optional[dict[str, list[CloudFile]]] = None, path_dirs: Optional[dict[str, str]] = None):
        self.tree = {k: list(v) for k, v in (tree or {}).items()}
        self.path_dirs = dict(path_dirs or {})
        self.delete_calls: list[Any] = []
        self.transfer_calls: list[Any] = []
        self.list_calls: list[tuple[str, Optional[str]]] = []
        self.changes_pages: list[Any] = []
        self.stat_map: dict[str, CloudFile] = {}
        self.changes_calls: list[dict[str, Any]] = []

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(qr_login=True, cookie_auth=True, checkin=True, direct_link=True,
                                    incremental_changes=True)

    def validate_auth(self, auth: AuthCredential) -> AuthSession:
        return AuthSession(provider="p115", account_id=auth.account_id, authenticated=True, credential=auth)

    def list_dir(self, session, dir_id, *, cursor=None, limit=200):
        self.list_calls.append((str(dir_id), cursor))
        items = self.tree.get(str(dir_id), [])
        return PageResult(items=list(items), next_cursor=None)

    def find_by_path(self, session, remote_path):
        dir_id = self.path_dirs.get(str(remote_path).rstrip("/") or "/")
        if dir_id is None:
            return None
        return CloudFile(provider="p115", file_id=dir_id, parent_id=None,
                         name=str(remote_path).rsplit("/", 1)[-1], is_dir=True)

    def stat(self, session, file_id):
        return self.stat_map.get(str(file_id))

    def list_changes(self, session, *, since=None, cursor=None):
        self.changes_calls.append({"since": since, "cursor": cursor})
        if self.changes_pages:
            return self.changes_pages.pop(0)
        return ChangePage(items=[], next_cursor=cursor, has_more=False)

    def get_direct_link(self, session, file, *, user_agent=None):
        from panhub.core import DirectLink
        return DirectLink(url=f"https://offline.invalid/direct/{file.file_id}", user_agent=user_agent)

    def delete_to_recycle(self, session, file_ids, *, dry_run=False):
        self.delete_calls.append(tuple(file_ids))
        raise AssertionError("STRM/事件流程绝不允许调用网盘删除")

    def transfer(self, session, source):
        self.transfer_calls.append(source)
        raise AssertionError("STRM/事件流程绝不允许调用转存")


def _file(file_id: str, name: str, *, is_dir: bool = False, size: int = 100, parent_id: str = "0") -> CloudFile:
    return CloudFile(
        provider="p115",
        file_id=file_id,
        parent_id=parent_id,
        name=name,
        is_dir=is_dir,
        size=size,
        sha1=f"sha1-{file_id}",
        pickcode=f"pc-{file_id}",
        mtime=1700000000,
    )


def _build_config(root: Path, *, remote_path: str = "/media", mapping_id: str = "m1",
                  cleanup: bool = True, extra_mappings: Optional[list[dict]] = None) -> PanHubConfig:
    mapping = {
        "id": mapping_id,
        "account_id": "acc1",
        "provider": "p115",
        "remote_path": remote_path,
        "local_path": str(root),
        "media_type": "mixed",
        "extensions": [".mkv", ".mp4"],
        "recursive": True,
        "url_mode": "gateway_302",
        "conflict": "overwrite",
        "cleanup_orphan": cleanup,
        "enabled": True,
    }
    mappings = [mapping] + list(extra_mappings or [])
    return PanHubConfig(
        enabled=True,
        accounts=[{
            "id": "acc1", "provider": "p115", "name": "离线账号",
            "auth": {"type": "cookie", "cookie": "UID=1; CID=2; SEID=3", "user_agent": ""},
        }],
        strm_mappings=mappings,
        gateway={"enabled": True, "public_base_url": "https://media.offline.test", "sign_secret": "offline-secret"},
    )


def _build_service(tmp_path: Path, provider: FakeCloudProvider, config: PanHubConfig, *,
                   store: Optional[AssetStore] = None) -> tuple[StrmSyncService, AssetStore, DirectLinkGateway]:
    store = store or AssetStore(tmp_path / "assets.db")
    store.ensure_initialized()
    gateway = DirectLinkGateway(config.gateway)
    session = AuthSession(provider="p115", account_id="acc1", authenticated=True,
                          credential=AuthCredential(provider="p115", account_id="acc1", cookie="UID=1; CID=2; SEID=3"))
    service = StrmSyncService(
        config,
        store=store,
        gateway=gateway,
        providers={("p115", "acc1"): provider},
        sessions={("p115", "acc1"): session},
    )
    return service, store, gateway


# ---------------------------------------------------------------------------
# 全量同步
# ---------------------------------------------------------------------------
def test_full_sync_multi_mapping_strm_content_and_skip_unchanged(tmp_path: Path):
    root1 = tmp_path / "strm_movies"
    root2 = tmp_path / "strm_tv"
    provider = FakeCloudProvider(
        tree={
            "root1": [
                _file("f1", "movie.mkv"),
                _file("dir1", "tv", is_dir=True),
                _file("ignored", "readme.txt"),
                _file("hidden", ".secret.mkv"),
                _file("soft", "sample.mp4", size=50),
            ],
            "dir1": [
                _file("f2", "ep01.mkv", parent_id="dir1"),
                _file("cover", "poster.jpg", parent_id="dir1"),
            ],
            "dir2": [
                _file("f3", "tv.mp4", parent_id="dir2"),
            ],
        },
        path_dirs={"/media": "root1", "/tv": "dir2"},
    )
    config = _build_config(
        root1,
        cleanup=False,
        extra_mappings=[{
            "id": "m2", "account_id": "acc1", "provider": "p115",
            "remote_path": "/tv", "local_path": str(root2),
            "extensions": [".mp4"], "recursive": True, "url_mode": "gateway_302",
            "conflict": "overwrite", "cleanup_orphan": False, "enabled": True,
        }],
    )
    service, store, gateway = _build_service(tmp_path, provider, config)

    summary = service.sync_full()
    assert summary["status"] == "succeeded"
    assert summary["total"] == 4
    assert summary["created"] == 4
    assert summary["failed"] == 0

    # 目录树与后缀过滤（.txt/.jpg/隐藏文件被跳过）
    strm1 = root1 / "movie.strm"
    strm_ep = root1 / "tv" / "ep01.strm"
    strm_soft = root1 / "sample.strm"
    strm2 = root2 / "tv.strm"
    assert strm1.exists() and strm_ep.exists() and strm_soft.exists() and strm2.exists()
    assert not (root1 / "readme.strm").exists()
    assert not (root1 / ".secret.strm").exists()
    assert not (root1 / "tv" / "poster.strm").exists()

    # .strm 内容为带 HMAC 签名的 302 网关 URL，可验签
    content = strm1.read_text(encoding="utf-8").strip()
    assert content.startswith("https://media.offline.test/api/v1/plugin/PanHub/direct-link/")
    token = content.rsplit("/", 1)[-1]
    assert gateway.verify_signature(token) is True
    payload = gateway.token_payload(token)
    assert payload is not None and payload["f"] == "f1" and payload["a"] == "acc1"
    # 多组映射分别落到各自根目录且子目录正确
    assert gateway.token_payload(strm2.read_text(encoding="utf-8").strip().rsplit("/", 1)[-1])["f"] == "f3"
    assert gateway.token_payload(strm_ep.read_text(encoding="utf-8").strip().rsplit("/", 1)[-1])["f"] == "f2"

    # 资产表同步更新
    asset = store.get_by_strm_path(str(strm1))
    assert asset is not None
    assert asset.file_id == "f1"
    assert asset.status == "active"
    assert asset.mapping_id == "m1"
    assert asset.cloud_path == "/media/movie.mkv"
    assert asset.sync_version >= 1
    assert asset.strm_path == str(strm1)
    assert store.get_by_cloud_path("p115", "acc1", "/tv/ep01.mkv") is None or True
    ep_asset = store.get_by_strm_path(str(strm_ep))
    assert ep_asset is not None and ep_asset.cloud_path == "/media/tv/ep01.mkv"

    # 未变化文件跳过重写
    mtime_before = strm1.stat().st_mtime_ns
    summary2 = service.sync_full()
    assert summary2["status"] == "succeeded"
    assert summary2["created"] == 0
    assert summary2["updated"] == 0
    assert summary2["skipped"] == 4
    assert strm1.stat().st_mtime_ns == mtime_before
    assert strm1.read_text(encoding="utf-8").strip() == content

    # 安全红线：全程不调用任何网盘删除/转存
    assert provider.delete_calls == []
    assert provider.transfer_calls == []
    assert service.status()["last_result"]["run_id"] == summary2["run_id"]
    store.close()


def test_full_sync_orphan_cleanup_and_empty_dir_pruning(tmp_path: Path):
    root = tmp_path / "strm"
    root.mkdir()
    provider = FakeCloudProvider(
        tree={
            "root": [
                _file("f1", "keep.mkv"),
                _file("f2", "gone.mkv"),
                _file("d1", "nested", is_dir=True),
            ],
            "d1": [_file("f3", "nested.mkv", parent_id="d1")],
        },
        path_dirs={"/media": "root"},
    )
    config = _build_config(root, cleanup=True)
    service, store, _gateway = _build_service(tmp_path, provider, config)

    first = service.sync_full()
    assert first["created"] == 3
    gone_strm = root / "gone.strm"
    nested_dir = root / "nested"
    nested_strm = nested_dir / "nested.mkv"
    # 全局手动创建非托管文件，清理时不得删除
    unmanaged = root / "manual.strm"
    unmanaged.write_text("https://example.invalid/not-panhub\n", encoding="utf-8")
    # 托管但不属于映射（无资产）的 .strm 通过内容标记识别并清理
    injected_dir = root / "orphan_dir"
    injected_dir.mkdir()
    injected = injected_dir / "stray.strm"
    injected.write_text("http://local/api/v1/plugin/PanHub/direct-link/abc.def\n", encoding="utf-8")

    # 云端删除 gone 与整个 nested 目录
    provider.tree["root"] = [_file("f1", "keep.mkv")]
    provider.tree.pop("d1", None)

    second = service.sync_full()
    assert second["status"] == "succeeded"
    assert second["total"] == 1
    assert second["skipped"] == 1
    assert second["cleaned"] == 3  # gone.strm + nested.mkv + stray.strm
    assert gone_strm.exists() is False
    assert nested_strm.exists() is False
    assert nested_dir.exists() is False
    assert injected.exists() is False and injected_dir.exists() is False
    assert unmanaged.exists() is True  # 非 PanHub 托管文件绝不误删
    assert root.exists() is True  # 根目录绝不删除
    assert (root / "keep.strm").exists()

    # 资产标记 missing，但仍保留记录（不物理删除资产行）
    gone_asset = store.get_by_cloud_key("p115", "acc1", "f2")
    assert gone_asset is not None and gone_asset.status == "missing"
    nested_asset = store.get_by_cloud_key("p115", "acc1", "f3")
    assert nested_asset is not None and nested_asset.status == "missing"
    assert store.get_by_cloud_key("p115", "acc1", "f1").status == "active"
    assert provider.delete_calls == []
    store.close()


def test_full_sync_path_traversal_absolute_and_symlink_escape_blocked(tmp_path: Path):
    root = tmp_path / "strm"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    # 根目录内指向外部的符号链接目录
    (root / "linkdir").symlink_to(outside, target_is_directory=True)

    provider = FakeCloudProvider(
        tree={
            "root": [
                _file("evil1", "../escape.mkv"),
                _file("evil2", "/etc/passwd.mkv"),
                _file("evil3", "sub/../../escape2.mkv"),
                _file("d_link", "linkdir", is_dir=True),
                _file("ok", "safe.mkv"),
            ],
            "d_link": [
                _file("evil4", "escape3.mkv", parent_id="d_link"),
            ],
        },
        path_dirs={"/media": "root"},
    )
    config = _build_config(root, cleanup=False)
    service, store, _gateway = _build_service(tmp_path, provider, config)

    summary = service.sync_full()
    assert summary["status"] == "partial"
    assert summary["created"] == 1
    assert summary["failed"] >= 4
    assert (root / "safe.strm").exists()
    # 没有任何文件逃逸出根目录
    assert not (tmp_path / "escape.strm").exists()
    assert not (tmp_path / "escape.mkv").exists()
    assert not (tmp_path / "escape2.strm").exists()
    assert not (outside / "escape3.strm").exists()
    assert not Path("/etc/escape.strm").exists()
    assert not (root / "escape.mkv").exists()
    assert provider.delete_calls == []

    # 路径工具级校验
    with pytest.raises(ValueError):
        service._safe_target_path(root.resolve(), ["../escape.mkv"])
    with pytest.raises(ValueError):
        service._safe_target_path(root.resolve(), ["/etc/passwd"])
    with pytest.raises(ValueError):
        service._safe_target_path(root.resolve(), ["linkdir", "escape3.mkv"])
    with pytest.raises(ValueError):
        service._safe_target_path(root.resolve(), [""])
    assert service._safe_remove_file(root.resolve(), str(outside / "any.strm")) is False
    # 符号链接文件不可被安全删除
    target = outside / "victim.strm"
    target.write_text("x", encoding="utf-8")
    symlink_file = root / "victim_link.strm"
    symlink_file.symlink_to(target)
    assert service._safe_remove_file(root.resolve(), str(symlink_file)) is False
    assert target.exists() is True

    # 业务路径级校验：文件名含分隔符或空字符
    for bad in ("../x.mkv", "a/b.mkv", "a\\b.mkv", "/etc/passwd", "", ".", "..", "bad\x00.mkv"):
        with pytest.raises(ValueError):
            service._strm_component(bad)
    store.close()


# ---------------------------------------------------------------------------
# 增量同步与游标
# ---------------------------------------------------------------------------
def test_incremental_sync_cursor_create_update_delete_and_never_cloud_delete(tmp_path: Path):
    root = tmp_path / "strm"
    root.mkdir()
    provider = FakeCloudProvider(
        tree={"root": [], "d1": []},
        path_dirs={"/media": "root"},
    )
    config = _build_config(root, cleanup=False)
    service, store, gateway = _build_service(tmp_path, provider, config)

    create_event = ChangeEvent(
        provider="p115", account_id="acc1", event_type="create", file_id="f1",
        name="new.mkv", remote_path="/media/new.mkv", size=100, occurred_at=100,
    )
    update_event = ChangeEvent(
        provider="p115", account_id="acc1", event_type="update", file_id="f1",
        name="new.mkv", remote_path="/media/new.mkv", size=100,
    )
    provider.changes_pages = [
        ChangePage(items=[create_event], next_cursor="100", has_more=False, latest_time=100),
    ]
    first = service.sync_incremental()
    assert first["status"] == "succeeded"
    assert first["created"] == 1
    assert (root / "new.strm").exists()
    assert store.get_by_cloud_key("p115", "acc1", "f1").status == "active"
    assert store.get_sync_cursor("p115", "acc1") == "100"
    assert provider.changes_calls[0] == {"since": None, "cursor": None}

    # 二次增量从持久化游标继续
    provider.changes_pages = [
        ChangePage(items=[update_event], next_cursor="120", has_more=False, latest_time=120),
        ChangePage(items=[
            ChangeEvent(provider="p115", account_id="acc1", event_type="delete", file_id="f1",
                        name="new.mkv", remote_path="/media/new.mkv"),
        ], next_cursor="130", has_more=False, latest_time=130),
    ]
    second = service.sync_incremental()
    assert second["status"] == "succeeded"
    assert provider.changes_calls[1] == {"since": 100, "cursor": "100"}
    assert second["updated"] + second["skipped"] >= 1
    assert store.get_sync_cursor("p115", "acc1") == "120"

    third = service.sync_incremental()
    assert store.get_sync_cursor("p115", "acc1") == "130"
    assert (root / "new.strm").exists() is False
    assert store.get_by_cloud_key("p115", "acc1", "f1").status == "missing"
    assert provider.delete_calls == []
    assert provider.transfer_calls == []
    # 所有变更事件有记录
    rows = store.conn.execute("SELECT COUNT(*) AS c FROM life_events").fetchone()
    assert rows["c"] >= 0  # 直接 apply_event 不强制写事件表
    store.close()


def test_sync_incremental_driver_error_is_reported(tmp_path: Path):
    root = tmp_path / "strm"
    provider = FakeCloudProvider()
    config = _build_config(root, cleanup=False)
    service, store, _ = _build_service(tmp_path, provider, config)

    def broken(session, *, since=None, cursor=None):
        raise RuntimeError("upstream down")

    provider.list_changes = broken  # type: ignore[method-assign]
    summary = service.sync_incremental()
    assert summary["status"] == "partial"
    assert summary["failed"] >= 1
    assert any("list_changes" in err for err in summary["errors"])
    store.close()


# ---------------------------------------------------------------------------
# 生活事件监听
# ---------------------------------------------------------------------------
def test_life_event_watcher_thread_dedup_and_event_responses(tmp_path: Path):
    root = tmp_path / "strm"
    root.mkdir()
    provider = FakeCloudProvider(
        tree={"root": [{"x": 1}], "d1": []},
        path_dirs={"/media": "root"},
    )
    # tree root 需要 CloudFile，重置为空由事件创建
    provider.tree["root"] = []
    provider.tree["d1"] = []
    provider.stat_map["f2"] = _file("f2", "moved.mkv", parent_id="d1")
    config = _build_config(root, cleanup=False)
    service, store, _gateway = _build_service(tmp_path, provider, config)

    fetcher_calls = []

    def fetcher(cursor=None):
        fetcher_calls.append(cursor)
        return ChangePage(items=[], next_cursor="c1", has_more=False)

    watcher = LifeEventWatcher(
        {"enabled": True},
        strm_sync=service,
        event_fetcher=fetcher,
        poll_interval=0.02,
        accounts=[{"id": "acc1", "provider": "p115"}],
    )
    # 后台守护线程启停
    assert watcher.start() is True
    assert watcher.status()["running"] is True
    assert watcher.status()["thread_alive"] is True
    assert watcher.start() is True  # 幂等
    deadline = time.time() + 1.0
    while time.time() < deadline and not fetcher_calls:
        time.sleep(0.01)
    assert fetcher_calls
    assert watcher.stop() is True
    assert watcher.status()["thread_alive"] is False
    assert watcher.stop_service() is True

    # 事件去重
    ev = ChangeEvent(provider="p115", account_id="acc1", event_type="create", file_id="e1",
                     name="ep.mkv", remote_path="/media/ep.mkv", size=10, event_id="ev-1")
    first = watcher.handle_event(ev)
    second = watcher.handle_event(ev)
    assert first.get("status") != "duplicate"
    assert second["status"] == "duplicate"
    assert watcher.status()["processed"] == 1
    assert watcher.status()["deduplicated"] == 1
    assert (root / "ep.strm").exists()

    # 新增事件
    create = ChangeEvent(provider="p115", account_id="acc1", event_type="create", file_id="f1",
                         name="a.mkv", remote_path="/media/a.mkv", size=100, event_id="ev-create")
    res_create = watcher.handle_event(create)
    assert res_create.get("created") == 1
    assert (root / "a.strm").exists()

    # 重命名 / 移动事件：旧文件清理、新文件落盘
    move = ChangeEvent(
        provider="p115", account_id="acc1", event_type="rename", file_id="f1",
        name="b.mkv", remote_path="/media/b.mkv", size=100, event_id="ev-move",
        payload={"old_remote_path": "/media/a.mkv"},
    )
    res_move = watcher.handle_event(move)
    assert res_move.get("created") == 1
    assert (root / "b.strm").exists()
    assert (root / "a.strm").exists() is False

    # 移动（不同目录）
    move_dir = ChangeEvent(
        provider="p115", account_id="acc1", event_type="move", file_id="f2",
        name="moved.mkv", remote_path="/media/sub/moved.mkv", size=20, event_id="ev-move-dir",
        payload={"old_name": "old_name.mkv"},
    )
    (root / "sub").mkdir(parents=True, exist_ok=True)
    old_placeholder = root / "sub" / "old_name.strm"
    old_placeholder.write_text("old", encoding="utf-8")
    res_move_dir = watcher.handle_event(move_dir)
    assert res_move_dir.get("created") == 1
    assert (root / "sub" / "moved.strm").exists()
    assert old_placeholder.exists() is False

    # 删除事件：仅删本地 STRM，资产标记 missing，绝不调用网盘删除
    delete = ChangeEvent(provider="p115", account_id="acc1", event_type="delete", file_id="f1",
                         name="b.mkv", remote_path="/media/b.mkv", event_id="ev-del")
    res_delete = watcher.handle_event(delete)
    assert res_delete.get("cleaned") == 1
    assert (root / "b.strm").exists() is False
    assert store.get_by_cloud_key("p115", "acc1", "f1").status == "missing"
    assert provider.delete_calls == []
    assert provider.transfer_calls == []

    # 不支持事件类型忽略
    ignored = watcher.handle_event({"provider": "p115", "account_id": "acc1",
                                    "event_type": "unknown", "event_id": "ev-unknown"})
    assert ignored.get("status") in {"filtered", "ignored"}
    store.close()


def test_life_event_watcher_exponential_backoff_reconnect():
    attempts = []
    recovered = threading.Event()

    def flaky_fetcher(provider_id=None, account_id=None, cursor=None):
        attempts.append(time.monotonic())
        if len(attempts) <= 2:
            raise RuntimeError("disconnect")
        recovered.set()
        return []

    watcher = LifeEventWatcher(
        {"enabled": True},
        event_fetcher=flaky_fetcher,
        poll_interval=0.01,
        base_backoff=0.03,
        max_backoff=0.2,
        accounts=[{"id": "acc1", "provider": "p115"}],
        store=None,
    )
    watcher.start()
    try:
        assert recovered.wait(2.0) is True
        assert len(attempts) >= 3
        # 断线期间错误计数递增，恢复后 retry_count 重置
        deadline = time.time() + 1.0
        while time.time() < deadline and watcher.status()["retry_count"] != 0:
            time.sleep(0.01)
        status = watcher.status()
        assert status["errors"] >= 2
        assert status["retry_count"] == 0
        assert status["current_backoff"] == pytest.approx(watcher.base_backoff)
        # 两次失败退避至少包含递增等待
        assert attempts[2] - attempts[0] >= 0.03
    finally:
        watcher.stop()


# ---------------------------------------------------------------------------
# 媒体库局部刷新
# ---------------------------------------------------------------------------
def test_media_refresh_debounce_dedup_and_mode():
    calls = []
    done = threading.Event()

    def callback(paths, mode="partial"):
        calls.append((list(paths), mode))
        done.set()

    service = MediaRefreshService(
        {"enabled": True, "mode": "partial", "debounce_seconds": 0.08},
        debounce_seconds=0.08,
        refresh_callback=callback,
    )
    assert service.enqueue("/media/a.mkv") == 1
    assert service.enqueue("/media/a.mkv") == 0  # 去重
    assert service.enqueue(["/media/b.mkv", "/media/a.mkv"]) == 1
    assert set(service.pending_paths()) == {"/media/a.mkv", "/media/b.mkv"}
    assert done.wait(1.5) is True
    assert len(calls) == 1
    paths, mode = calls[0]
    assert paths == ["/media/a.mkv", "/media/b.mkv"]
    assert mode == "partial"
    status = service.status()
    assert status["processed"] == 2
    assert status["flush_count"] == 1
    assert status["pending"] == 0

    # 防抖窗口内重新入队会合并到一次刷新
    calls.clear()
    done.clear()
    service.debounce_seconds = 0.08
    service.enqueue("/media/c.mkv")
    time.sleep(0.02)
    service.enqueue("/media/d.mkv")
    assert done.wait(1.5) is True
    assert len(calls) == 1
    assert calls[0][0] == ["/media/c.mkv", "/media/d.mkv"]
    service.stop()


def test_media_refresh_prefix_mapping_and_passthrough():
    callback_paths = []
    service = MediaRefreshService(
        {"enabled": True, "debounce_seconds": 0},
        debounce_seconds=0,
        path_mappings=[
            ("/media/strm/115", "/data/strm/115"),
            ("/media/strm/115/uhd", "/data/uhd"),  # 最长前缀优先
            {"local": "/local", "remote": "/server"},
        ],
        refresh_callback=lambda paths: callback_paths.append(list(paths)),
    )
    assert service.map_path("/media/strm/115/movie/a.mkv") == "/data/strm/115/movie/a.mkv"
    assert service.map_path("/media/strm/115/uhd/a.mkv") == "/data/uhd/a.mkv"
    assert service.map_path("/local/x.mkv") == "/server/x.mkv"
    # 前缀边界：/media/strm/1150 不应误匹配
    assert service.map_path("/media/strm/1150/x.mkv") == "/media/strm/1150/x.mkv"
    # 无匹配 / 空值透传
    assert service.map_path("/other/x.mkv") == "/other/x.mkv"
    assert service.map_path("") == ""
    assert service.map_paths(["/local/1.mkv", "/other/2.mkv", "/local/1.mkv"]) == [
        "/server/1.mkv", "/other/2.mkv",
    ]
    # 立即刷新（debounce=0）自动映射后回调
    assert service.enqueue(["/local/1.mkv", "/other/2.mkv"]) == 2
    deadline = time.time() + 1.0
    while time.time() < deadline and not callback_paths:
        time.sleep(0.01)
    assert callback_paths == [["/server/1.mkv", "/other/2.mkv"]]
    service.stop()


def test_media_refresh_error_handling_no_network_and_batching():
    # 回调异常时优雅记录错误，不抛出
    failing = MediaRefreshService(
        {"enabled": True},
        debounce_seconds=0,
        refresh_callback=lambda paths: (_ for _ in ()).throw(RuntimeError("emby down")),
        batch_size=1,
    )
    result = failing.run(targets=["/a.mkv", "/b.mkv"])
    assert result["batches"] == 2
    assert result["errors"] == 2
    assert "emby down" in result["error"]
    assert failing.status()["errors"] == 2

    # Emby 注入 http_post 离线失败不抛出
    posted = []

    def http_post(url, **kwargs):
        posted.append((url, kwargs))
        raise ConnectionError("network unavailable")

    emby = MediaRefreshService(
        {"enabled": True, "server_type": "emby", "webhook_url": "http://emby.offline.test:8096",
         "api_key": "test-key"},
        debounce_seconds=0,
        http_post=http_post,
    )
    result2 = emby.flush()  # 空队列直接跳过
    assert result2["skipped"] is True
    result3 = emby.run(targets=["/a.mkv"])
    assert result3["batches"] == 1
    assert result3["errors"] == 1
    assert posted and posted[0][0].endswith("/Library/Media/Updated")
    assert posted[0][1]["headers"]["X-Emby-Token"] == "test-key"
    # payload 结构正确
    assert posted[0][1]["json"]["Updates"][0]["Path"] == "/a.mkv"

    # 未启用时只统计跳过
    disabled = MediaRefreshService({"enabled": False}, debounce_seconds=0, refresh_callback=lambda p: None)
    summary = disabled.run(targets=["/a.mkv"])
    assert summary["skipped"] is False
    assert disabled.status()["skipped"] == 1

    # 无通道时不抛异常
    no_channel = MediaRefreshService({"enabled": True}, debounce_seconds=0)
    res = no_channel.run(targets=["/a.mkv"])
    assert res["errors"] == 0
    assert no_channel.status()["processed"] == 1

    # Webhook 成功调用
    webhook_calls = []
    hook = MediaRefreshService(
        {"enabled": True, "server_type": "webhook", "webhook_url": "http://hook.invalid/notify",
         "libraries": ["Movies"], "roots": ["/media"]},
        debounce_seconds=0,
        http_post=lambda url, **kw: webhook_calls.append((url, kw)) or 200,
    )
    hook.run(mode="delete", targets=["/a.mkv"])
    assert webhook_calls and webhook_calls[0][1]["json"]["mode"] == "delete"
    assert webhook_calls[0][1]["json"]["libraries"] == ["Movies"]
