# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub v0.6.0：115 路径分隔符修复与 Phase 3 安全级联同步删除测试。"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

import pytest

from panhub import PanHub
from panhub.core import (
    AssetRecord,
    AssetStore,
    AuthCredential,
    AuthSession,
    CascadeDeleteConfig,
    CloudFile,
    DeleteResult,
    PageResult,
    PanHubConfig,
    ProviderAuthError,
    ProviderCapabilities,
    ProviderRiskControlError,
)
from panhub.core.asset_store import SCHEMA_VERSION
from panhub.gateway import DirectLinkGateway
from panhub.providers.p115 import P115Provider, build_cookie
from panhub.services import CascadeDeleteService, StrmFsWatcher, StrmSyncService

REAL_115_DIR = "昨夜将至 (2026) [全12集 内封简中字幕] [DV高码/SDR 60fps]{tmdbid-291947}"


def _session(account_id: str = "acc1") -> AuthSession:
    cookie = build_cookie("100000001", "cid-offline-0001", "seid-offline-0002")
    return AuthSession(
        provider="p115",
        account_id=account_id,
        authenticated=True,
        credential=AuthCredential(provider="p115", account_id=account_id, cookie=cookie),
    )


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


class FakeSyncCloudProvider:
    provider_id = "p115"

    def __init__(self, tree: Optional[dict[str, list[CloudFile]]] = None, path_dirs: Optional[dict[str, str]] = None):
        self.tree = {k: list(v) for k, v in (tree or {}).items()}
        self.path_dirs = dict(path_dirs or {})
        self.delete_calls: list[Any] = []

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(transfer=False, delete_to_recycle=True)

    def list_dir(self, session, dir_id, *, cursor=None, limit=200):
        return PageResult(items=list(self.tree.get(str(dir_id), [])), next_cursor=None)

    def find_by_path(self, session, remote_path):
        dir_id = self.path_dirs.get(str(remote_path).rstrip("/") or "/")
        if dir_id is None:
            return None
        return CloudFile(provider="p115", file_id=dir_id, parent_id=None,
                         name=str(remote_path).rsplit("/", 1)[-1], is_dir=True)

    def delete_files(self, account, file_ids, *, to_recycle=True):
        self.delete_calls.append((tuple(file_ids), to_recycle))
        return {"success": True, "provider": "p115", "to_recycle": to_recycle,
                "deleted_ids": list(file_ids), "failed": {}, "message": "deleted"}


class RecordingDeleteProvider:
    provider_id = "p115"

    def __init__(self, response: Optional[Any] = None):
        self.calls: list[dict[str, Any]] = []
        self.response = response

    def delete_files(self, account, file_ids, *, to_recycle=True):
        self.calls.append({"account": account, "file_ids": list(file_ids), "to_recycle": to_recycle})
        if callable(self.response):
            return self.response(file_ids, to_recycle)
        if isinstance(self.response, dict):
            return dict(self.response)
        return {
            "success": True, "provider": "p115", "to_recycle": to_recycle,
            "deleted_ids": list(file_ids), "failed": {}, "message": "ok",
        }


class FakeP115Client:
    def __init__(self, responder: Any):
        self.responder = responder
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.cookie = ""

    def set_cookie(self, cookie: str) -> None:
        self.cookie = cookie

    def call(self, endpoint: str, **kwargs: Any):
        self.calls.append((endpoint, kwargs))
        result = self.responder(endpoint, kwargs)
        if isinstance(result, Exception):
            raise result
        return result

    def status(self) -> dict[str, Any]:
        return {"mode": "offline"}

    def close(self) -> None:
        pass


def _add_asset(
    store: AssetStore,
    file_id: str,
    strm_path: Path,
    cloud_path: str,
    *,
    hardlink_paths: Optional[list[str]] = None,
    file_name: Optional[str] = None,
    provider: str = "p115",
    account_id: str = "acc1",
    status: str = "active",
) -> AssetRecord:
    record = AssetRecord(
        provider=provider,
        account_id=account_id,
        file_id=file_id,
        file_name=file_name or Path(cloud_path).name,
        cloud_path=cloud_path,
        strm_path=str(strm_path),
        hardlink_paths=list(hardlink_paths or []),
        mapping_id="m1",
        status=status,
    )
    return store.upsert_asset(record)


# ---------------------------------------------------------------------------
# 任务一：115 路径分隔符修复
# ---------------------------------------------------------------------------
def test_sanitize_local_segment_real_115_case_controls_and_attack_vectors():
    service = StrmSyncService(PanHubConfig())
    sanitized = service._sanitize_local_segment(REAL_115_DIR)
    assert "/" not in sanitized
    assert "／" in sanitized
    assert "DV高码／SDR 60fps" in sanitized

    backslash = service._sanitize_local_segment(" Movie\\Part1.mkv ")
    assert "\\" not in backslash and backslash == " Movie_Part1.mkv "
    assert service._sanitize_local_segment("bad\x01name.mkv") == "badname.mkv"
    assert service._strm_component(service._sanitize_local_segment("a/b.mkv")) == "a／b.strm"

    for bad in (
        "", ".", "..", "/etc/passwd", "\\absolute\\x.mkv", "../escape.mkv",
        "sub/../../escape2.mkv", "bad\x00.mkv", "a/../b.mkv", "a\\..\\b.mkv",
    ):
        with pytest.raises(ValueError):
            service._sanitize_local_segment(bad)
    for bad in ("../x.mkv", "a/b.mkv", "a\\b.mkv", "/etc/passwd", "", ".", "..", "bad\x00.mkv"):
        with pytest.raises(ValueError):
            service._strm_component(bad)


def test_sync_full_115_slash_names_dedup_and_cloud_path_preserved(tmp_path: Path):
    root = tmp_path / "strm"
    root.mkdir()
    provider = FakeSyncCloudProvider(
        tree={
            "root": [
                _file("d1", REAL_115_DIR, is_dir=True),
                _file("f2", "a/b.mkv"),
                _file("f3", "a／b.mkv"),
                _file("f4", "win\\name.mkv"),
                _file("evil", "../escape.mkv"),
            ],
            "d1": [_file("f1", "第01集.mkv", parent_id="d1")],
        },
        path_dirs={"/media": "root"},
    )
    config = PanHubConfig(
        enabled=True,
        strm_mappings=[{
            "id": "m1", "account_id": "acc1", "provider": "p115",
            "remote_path": "/media", "local_path": str(root),
            "extensions": [".mkv", ".mp4"], "recursive": True,
            "url_mode": "gateway_302", "conflict": "overwrite",
            "cleanup_orphan": False, "enabled": True,
        }],
        gateway={"enabled": True, "public_base_url": "https://media.offline.test", "sign_secret": "offline-secret"},
    )
    store = AssetStore(tmp_path / "assets.db")
    store.ensure_initialized()
    service = StrmSyncService(
        config,
        store=store,
        gateway=DirectLinkGateway(config.gateway),
        providers={("p115", "acc1"): provider},
        sessions={("p115", "acc1"): _session()},
    )
    summary = service.sync_full()
    assert summary["status"] == "partial"
    assert summary["created"] == 4
    assert summary["failed"] >= 1

    safe_dir = REAL_115_DIR.replace("/", "／")
    nested = root / safe_dir / "第01集.strm"
    assert nested.exists()
    assert not (tmp_path / "escape.strm").exists()

    nested_asset = store.get_by_cloud_key("p115", "acc1", "f1")
    assert nested_asset is not None
    assert nested_asset.strm_path == str(nested)
    assert nested_asset.cloud_path == f"/media/{REAL_115_DIR}/第01集.mkv"
    assert nested_asset.file_name == "第01集.mkv"

    first = root / "a／b.strm"
    assert first.exists()
    collision = root / "a／b [f3].strm"
    assert collision.exists() and str(collision) != str(first)
    assert store.get_by_cloud_key("p115", "acc1", "f2").strm_path == str(first)
    assert store.get_by_cloud_key("p115", "acc1", "f3").strm_path == str(collision)
    assert store.get_by_cloud_key("p115", "acc1", "f2").cloud_path == "/media/a/b.mkv"
    assert store.get_by_cloud_key("p115", "acc1", "f3").cloud_path == "/media/a／b.mkv"
    assert (root / "win_name.strm").exists()
    assert provider.delete_calls == []
    store.close()


def test_sync_cleanup_registers_sync_suppression_and_never_cloud_deletes(tmp_path: Path):
    root = tmp_path / "strm"
    root.mkdir()
    strm_file = root / "orphan.strm"
    strm_file.write_text("https://local/api/v1/plugin/PanHub/direct-link/abc.def\n", encoding="utf-8")
    store = AssetStore(tmp_path / "assets.db")
    store.ensure_initialized()
    _add_asset(store, "f1", strm_file, "/media/orphan.mkv")
    provider = FakeSyncCloudProvider(tree={"root": []}, path_dirs={"/media": "root"})
    config = PanHubConfig(
        enabled=True,
        strm_mappings=[{
            "id": "m1", "account_id": "acc1", "provider": "p115",
            "remote_path": "/media", "local_path": str(root),
            "extensions": [".mkv"], "recursive": True,
            "url_mode": "gateway_302", "conflict": "overwrite",
            "cleanup_orphan": True, "enabled": True,
        }],
        cascade_delete={"enabled": True, "dry_run": False, "to_recycle": True},
        gateway={"enabled": True, "public_base_url": "https://media.offline.test", "sign_secret": "offline-secret"},
    )
    recording = RecordingDeleteProvider()
    cascade = CascadeDeleteService(
        config,
        store=store,
        providers={("p115", "acc1"): recording},
        session_resolver=lambda provider_id, account_id: _session(account_id),
    )
    service = StrmSyncService(
        config,
        store=store,
        gateway=DirectLinkGateway(config.gateway),
        providers={("p115", "acc1"): provider},
        sessions={("p115", "acc1"): _session()},
        cascade_delete=cascade,
    )
    summary = service.sync_full()
    assert summary["cleaned"] == 1
    assert strm_file.exists() is False
    assert cascade.is_sync_suppressed(str(strm_file.resolve(strict=False))) is True

    result = cascade.handle_local_delete(str(strm_file.resolve(strict=False)), trigger_source="fs_watcher")
    assert result["status"] == "skipped"
    assert result["suppressed"] is True
    assert recording.calls == []
    logs = store.list_cascade_delete_logs(trigger_source="fs_watcher", status="skipped")
    assert logs["total"] >= 1
    assert "同步抑制" in logs["items"][0]["message"]
    assert provider.delete_calls == []
    store.close()


# ---------------------------------------------------------------------------
# 任务二：115 删除协议与配置 / SQLite
# ---------------------------------------------------------------------------
def test_p115_delete_files_batching_params_and_recycle_semantics():
    calls: list[tuple[str, dict[str, Any]]] = []

    def responder(endpoint, kwargs):
        calls.append((endpoint, kwargs))
        return {"state": True, "errno": 0, "data": {"rid": "r-1"}}

    client = FakeP115Client(responder)
    provider = P115Provider(account_id="acc1", client=client)
    ids = [f"f{i}" for i in range(55)] + ["", None]
    result = provider.delete_files(_session(), ids, to_recycle=False)
    assert result["success"] is True
    assert result["provider"] == "p115"
    assert result["to_recycle"] is True
    assert result["requested_to_recycle"] is False
    assert len(result["deleted_ids"]) == 55
    assert result["failed"] == {}
    assert "115 网盘仅支持安全移入回收站，已移入回收站" in result["message"]
    assert len(calls) == 2
    first_endpoint, first_kwargs = calls[0]
    assert first_endpoint == "rb/delete"
    assert str(first_kwargs.get("method", "")).upper() == "POST"
    first_data = first_kwargs["data"]
    assert first_data["fid[0]"] == "f0" and first_data["fid[49]"] == "f49"
    assert first_data["ignore_warn"] == 1
    second_data = calls[1][1]["data"]
    assert second_data["fid[0]"] == "f50" and second_data["fid[4]"] == "f54"

    empty = provider.delete_files(_session(), ["", None])
    assert empty == {
        "success": True, "provider": "p115", "to_recycle": True,
        "requested_to_recycle": True,
        "deleted_ids": [], "failed": {}, "message": "无待删除文件",
    }
    assert len(calls) == 2

    # AuthCredential 自动校验并绑定 Cookie
    credential = AuthCredential(
        provider="p115", account_id="acc2",
        cookie=build_cookie("100000002", "cid-acc2", "seid-acc2"),
    )
    client2 = FakeP115Client(lambda endpoint, kwargs: {"state": True})
    provider2 = P115Provider(account_id="acc2", client=client2)
    res2 = provider2.delete_files(credential, ["x1"])
    assert res2["success"] is True and res2["deleted_ids"] == ["x1"]
    assert client2.cookie == credential.cookie


def test_p115_delete_files_error_mapping_risk_auth_and_dry_run():
    risk_client = FakeP115Client(lambda endpoint, kwargs: {"state": False, "errno": 40100003, "message": "操作过于频繁"})
    provider = P115Provider(account_id="acc1", client=risk_client)
    with pytest.raises(ProviderRiskControlError):
        provider.delete_files(_session(), ["f1"])

    auth_client = FakeP115Client(lambda endpoint, kwargs: {"state": False, "errno": 990001, "message": "请先登录"})
    provider_auth = P115Provider(account_id="acc1", client=auth_client)
    with pytest.raises(ProviderAuthError):
        provider_auth.delete_files(_session(), ["f1"])

    generic_client = FakeP115Client(
        lambda endpoint, kwargs: {"state": False, "errno": 500, "message": "目标文件不存在"}
    )
    provider_generic = P115Provider(account_id="acc1", client=generic_client)
    failed = provider_generic.delete_files(_session(), ["f1", "f2"])
    assert failed["success"] is False
    assert failed["deleted_ids"] == []
    assert set(failed["failed"]) == {"f1", "f2"}
    assert "删除文件失败" in failed["failed"]["f1"] and "目标文件不存在" in failed["failed"]["f1"]

    no_call_client = FakeP115Client(lambda endpoint, kwargs: {"state": True})
    provider_dry = P115Provider(account_id="acc1", client=no_call_client)
    dry = provider_dry.delete_to_recycle(_session(), ["a", "", "b"], dry_run=True)
    assert dry.success is True
    assert dry.deleted_ids == ["a", "b"] and dry.failed == {}
    assert no_call_client.calls == []

    unauthenticated = AuthSession(provider="p115", account_id="acc1", authenticated=False)
    with pytest.raises(ProviderAuthError):
        provider_dry.delete_to_recycle(unauthenticated, ["a"], dry_run=True)

    delegated = provider_dry.delete_to_recycle(_session(), ["a", "b"], dry_run=False)
    assert delegated.success is True and delegated.deleted_ids == ["a", "b"]
    assert len(no_call_client.calls) == 1
    assert no_call_client.calls[0][0] == "rb/delete"


def test_cascade_config_store_v5_logs_stats_and_find_asset(tmp_path: Path):
    cfg = CascadeDeleteConfig()
    assert cfg.enabled is False
    assert cfg.dry_run is True
    assert cfg.to_recycle is True
    assert cfg.max_batch_delete == 10
    assert cfg.cooldown_seconds == 60
    assert ".nfo" in cfg.sidecar_extensions and ".srt" in cfg.sidecar_extensions
    masked = CascadeDeleteConfig(webhook_secret="super-secret-value").public_dict()
    assert masked["webhook_secret"] == "***"
    assert masked["webhook_secret_masked"] is True
    public_root = PanHubConfig(cascade_delete={"webhook_secret": "another-secret"}).public_dict()
    assert public_root["cascade_delete"]["webhook_secret"] == "***"
    assert public_root["cascade_delete"]["webhook_secret_masked"] is True

    store = AssetStore(tmp_path / "cascade.db")
    store.initialize()
    assert SCHEMA_VERSION == 6
    tables = {row["name"] for row in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "cascade_delete_logs" in tables
    cols = {row["name"] for row in store.conn.execute("PRAGMA table_info(cascade_delete_logs)")}
    assert {
        "id", "created_at", "trigger_source", "trigger_path", "provider", "account_id",
        "cloud_file_id", "cloud_path", "dry_run", "to_recycle", "status",
        "deleted_hardlinks_json", "deleted_sidecars_json", "deleted_dirs_json",
        "cloud_deleted", "message",
    }.issubset(cols)

    strm_path = tmp_path / "strm" / "Movie.strm"
    hardlink_path = tmp_path / "hard" / "Movie.mkv"
    _add_asset(store, "f1", strm_path, "/media/Movie.mkv", hardlink_paths=[str(hardlink_path)])
    assert store.find_asset_by_local_path(str(strm_path)).file_id == "f1"
    assert store.find_asset_by_local_path(str(strm_path.parent / "." / "Movie.strm")).file_id == "f1"
    assert store.find_asset_by_local_path(str(hardlink_path)).file_id == "f1"
    assert store.find_asset_by_local_path(str(tmp_path / "none.strm")) is None

    log1 = store.record_cascade_delete_log({
        "trigger_source": "fs_watcher", "trigger_path": str(strm_path),
        "provider": "p115", "account_id": "acc1", "cloud_file_id": "f1",
        "cloud_path": "/media/Movie.mkv", "dry_run": False, "to_recycle": True,
        "status": "succeeded", "deleted_hardlinks": [str(hardlink_path)],
        "deleted_sidecars": ["/x/Movie.nfo"], "deleted_dirs": ["/x"],
        "cloud_deleted": True, "message": "done",
    })
    log2 = store.record_cascade_delete_log({
        "trigger_source": "manual_dry_run", "trigger_path": str(strm_path),
        "status": "planned", "dry_run": True, "message": "plan",
    })
    log3 = store.record_cascade_delete_log({
        "trigger_source": "fs_watcher", "trigger_path": "/x/blocked.strm",
        "status": "blocked", "message": "protected",
    })
    assert log1 > 0 and log2 > log1 and log3 > log2
    listed = store.list_cascade_delete_logs(status="succeeded", trigger_source="fs_watcher", page=1, page_size=1)
    assert listed["total"] == 1 and listed["page"] == 1 and listed["page_size"] == 1
    item = listed["items"][0]
    assert item["deleted_hardlinks"] == [str(hardlink_path)]
    assert item["deleted_sidecars"] == ["/x/Movie.nfo"]
    assert item["deleted_dirs"] == ["/x"]
    assert item["dry_run"] is False and item["to_recycle"] is True and item["cloud_deleted"] is True
    all_logs = store.list_cascade_delete_logs(page=1, page_size=2)
    assert all_logs["total"] == 3 and len(all_logs["items"]) == 2
    logs_page2 = store.list_cascade_delete_logs(page=2, page_size=2)
    assert len(logs_page2["items"]) == 1
    planned = store.list_cascade_delete_logs(trigger_source="manual_dry_run")
    assert planned["items"][0]["dry_run"] is True and planned["items"][0]["status"] == "planned"
    stats = store.get_cascade_delete_stats()
    assert stats["total"] == 3
    assert stats["succeeded"] == 1 and stats["planned"] == 1 and stats["blocked"] == 1
    assert stats["failed"] == 0 and stats["skipped"] == 0 and stats["circuit_open"] == 0
    store.close()


# ---------------------------------------------------------------------------
# StrmFsWatcher 降级轮询与线程生命周期
# ---------------------------------------------------------------------------
def test_fs_watcher_polling_detects_strm_delete_and_stop_no_thread_leak(tmp_path: Path):
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    root_a.mkdir()
    root_b.mkdir()
    file_a = root_a / "a.strm"
    keep = root_a / "keep.strm"
    file_b = root_b / "b.strm"
    file_a.write_text("https://x/a\n", encoding="utf-8")
    keep.write_text("https://x/keep\n", encoding="utf-8")
    file_b.write_text("https://x/b\n", encoding="utf-8")

    triggered: list[str] = []
    watcher = StrmFsWatcher(
        {"cascade_delete": {"poll_interval_seconds": 0.05}},
        roots=[root_a],
        callback=triggered.append,
        poll_interval=0.05,
        debounce_seconds=0.0,
    )
    assert watcher.status()["backend"] == "polling"
    assert watcher.start() is True
    assert watcher.status()["running"] is True
    file_a.unlink()
    deadline = time.time() + 2.0
    while time.time() < deadline and not triggered:
        time.sleep(0.02)
    assert str(file_a.resolve(strict=False)) in triggered
    assert str(keep.resolve(strict=False)) not in triggered

    # 热更新根目录不泄漏线程
    watcher.update_roots([root_b])
    assert watcher.watched_roots() == [str(root_b.resolve(strict=False))]
    assert watcher.status()["running"] is True
    file_b.unlink()
    deadline = time.time() + 2.0
    while time.time() < deadline and str(file_b.resolve(strict=False)) not in triggered:
        time.sleep(0.02)
    assert str(file_b.resolve(strict=False)) in triggered
    assert watcher.stop() is True
    assert watcher.status()["running"] is False
    assert watcher.status()["thread_alive"] is False
    for _ in range(3):
        watcher.start()
        watcher.stop()
    alive = [t for t in threading.enumerate() if t.name == "panhub-strm-fs-watcher" and t.is_alive()]
    assert alive == []


# ---------------------------------------------------------------------------
# 级联删除核心：四重清理与七重安全防护
# ---------------------------------------------------------------------------
def _cascade_setup(
    tmp_path: Path,
    *,
    overrides: Optional[dict[str, Any]] = None,
    provider_response: Optional[Any] = None,
) -> tuple[CascadeDeleteService, AssetStore, Path, Path, RecordingDeleteProvider]:
    root = tmp_path / "strm"
    hard = tmp_path / "hardlinks"
    root.mkdir(parents=True, exist_ok=True)
    hard.mkdir(parents=True, exist_ok=True)
    store = AssetStore(tmp_path / "assets.db")
    store.initialize()
    cfg_data: dict[str, Any] = {
        "enabled": True,
        "dry_run": False,
        "to_recycle": True,
        "hardlink_roots": [str(hard)],
        "cooldown_seconds": 60,
        "circuit_window_seconds": 300,
        "max_batch_delete": 10,
    }
    cfg_data.update(overrides or {})
    config = PanHubConfig(
        enabled=True,
        strm_mappings=[{
            "id": "m1", "account_id": "acc1", "provider": "p115",
            "remote_path": "/media", "local_path": str(root),
            "extensions": [".mkv", ".mp4"], "recursive": True,
            "url_mode": "gateway_302", "conflict": "overwrite",
            "cleanup_orphan": False, "enabled": True,
        }],
        cascade_delete=cfg_data,
    )
    provider = RecordingDeleteProvider(provider_response)
    service = CascadeDeleteService(
        config,
        store=store,
        providers={("p115", "acc1"): provider},
        session_resolver=lambda provider_id, account_id: _session(account_id),
        notification=lambda *args, **kwargs: None,
    )
    return service, store, root, hard, provider


def test_cascade_four_steps_movie_hardlink_sidecars_and_dirs(tmp_path: Path):
    service, store, root, hard, provider = _cascade_setup(tmp_path)
    movie_dir = root / "Movies" / "Alpha (2020)"
    hard_dir = hard / "Movies" / "Alpha (2020)"
    movie_dir.mkdir(parents=True)
    hard_dir.mkdir(parents=True)
    strm = movie_dir / "Alpha (2020).strm"
    hardlink = hard_dir / "Alpha (2020).mkv"
    strm.write_text("https://x/alpha\n", encoding="utf-8")
    hardlink.write_text("video", encoding="utf-8")
    sidecars = [
        movie_dir / "Alpha (2020).nfo",
        movie_dir / "Alpha (2020).zh.srt",
        movie_dir / "Alpha (2020).chs.forced.ass",
        movie_dir / "Alpha (2020)-thumb.jpg",
        hard_dir / "Alpha (2020).nfo",
    ]
    for item in sidecars:
        item.write_text("sidecar", encoding="utf-8")
    _add_asset(
        store, "f1", strm, "/media/Movies/Alpha (2020)/Alpha (2020).mkv",
        hardlink_paths=[str(hardlink)], file_name="Alpha (2020).mkv",
    )

    # 模拟监听器发现 .strm 被外部删除
    strm.unlink()
    result = service.handle_local_delete(str(strm), trigger_source="fs_watcher")
    assert result["status"] == "succeeded"
    assert result["cloud_deleted"] is True
    assert result["deleted_hardlinks"] == [str(hardlink)]
    assert set(result["deleted_sidecars"]) == {str(p) for p in sidecars}
    assert provider.calls == [{"account": provider.calls[0]["account"], "file_ids": ["f1"], "to_recycle": True}]
    assert hardlink.exists() is False
    for item in sidecars:
        assert item.exists() is False
    assert movie_dir.exists() is False
    assert hard_dir.exists() is False
    # 映射根目录与硬链根目录受保护，绝不删除
    assert root.exists() is True and hard.exists() is True
    asset = store.get_by_cloud_key("p115", "acc1", "f1")
    assert asset.status == "recycled"
    assert asset.cascade_state == "completed"
    assert asset.deleted_at is not None
    assert asset.delete_source == "fs_watcher"
    assert service.is_in_cooldown(str(strm)) is True
    # 冷却期内重复触发直接跳过，不重复删除网盘
    repeat = service.handle_local_delete(str(strm), trigger_source="fs_watcher")
    assert repeat["status"] == "skipped"
    assert len(provider.calls) == 1
    logs = store.list_cascade_delete_logs(status="succeeded", trigger_source="fs_watcher")
    assert logs["total"] == 1
    log_item = logs["items"][0]
    assert log_item["cloud_deleted"] is True
    assert log_item["deleted_hardlinks"] == [str(hardlink)]
    assert log_item["dry_run"] is False and log_item["to_recycle"] is True
    store.close()


def test_cascade_sidecar_strict_boundary_and_tv_empty_dir_protection(tmp_path: Path):
    service, store, root, hard, provider = _cascade_setup(tmp_path)

    # 严格边界：绝不误删相邻集/影片的副文件
    beta_dir = root / "Movies" / "Beta (2021)"
    beta_dir.mkdir(parents=True)
    beta_strm = beta_dir / "Beta (2021).strm"
    beta_strm.write_text("https://x/beta\n", encoding="utf-8")
    keep_nfo = beta_dir / "Beta (2021) 2.nfo"
    keep_srt = beta_dir / "Beta (2021)0.srt"
    drop_srt = beta_dir / "Beta (2021).srt"
    drop_thumb = beta_dir / "Beta (2021)-thumb.jpg"
    for item in (keep_nfo, keep_srt, drop_srt, drop_thumb):
        item.write_text("x", encoding="utf-8")
    _add_asset(store, "f2", beta_strm, "/media/Movies/Beta (2021)/Beta (2021).mkv")
    beta_strm.unlink()
    beta_result = service.handle_local_delete(str(beta_strm), trigger_source="fs_watcher")
    assert beta_result["status"] == "succeeded"
    assert drop_srt.exists() is False and drop_thumb.exists() is False
    assert keep_nfo.exists() is True and keep_srt.exists() is True
    assert beta_dir.exists() is True  # 残留非关联文件，目录不得删除

    # 剧集单集：同季仍有其他集时绝不删除季目录；S01E010 不误删
    season_dir = root / "TV" / "Show" / "Season 01"
    season_dir.mkdir(parents=True)
    ep1 = season_dir / "Show S01E01.strm"
    ep2 = season_dir / "Show S01E02.strm"
    ep1.write_text("https://x/e1\n", encoding="utf-8")
    ep2.write_text("https://x/e2\n", encoding="utf-8")
    e1_sidecar = season_dir / "Show S01E01.eng.default.srt"
    e10_sidecar = season_dir / "Show S01E010.srt"
    e1_sidecar.write_text("sub", encoding="utf-8")
    e10_sidecar.write_text("other", encoding="utf-8")
    _add_asset(store, "f3", ep1, "/media/TV/Show/Season 01/Show S01E01.mkv")
    ep1.unlink()
    tv_result = service.handle_local_delete(str(ep1), trigger_source="fs_watcher")
    assert tv_result["status"] == "succeeded"
    assert e1_sidecar.exists() is False
    assert e10_sidecar.exists() is True
    assert ep2.exists() is True
    assert season_dir.exists() is True

    # 整季最后 1 集删除且开启孤立刮削清理时，清理目录级孤立残渣并删除空目录
    gamma_dir = root / "Movies" / "Gamma (2022)"
    gamma_dir.mkdir(parents=True)
    gamma_strm = gamma_dir / "Gamma (2022).strm"
    gamma_strm.write_text("https://x/gamma\n", encoding="utf-8")
    orphan_poster = gamma_dir / "poster.jpg"
    orphan_nfo = gamma_dir / "season.nfo"
    orphan_poster.write_text("img", encoding="utf-8")
    orphan_nfo.write_text("nfo", encoding="utf-8")
    _add_asset(store, "f4", gamma_strm, "/media/Movies/Gamma (2022)/Gamma (2022).mkv")
    gamma_strm.unlink()
    # 默认 clean_orphan_metadata=False：仅剩孤立残渣时无法确认空目录，保留
    res_default = service.handle_local_delete(str(gamma_strm), trigger_source="fs_watcher")
    assert res_default["status"] == "succeeded"
    assert orphan_poster.exists() is True and orphan_nfo.exists() is True
    assert gamma_dir.exists() is True

    # 开启孤立元数据清理后可删除（模拟用户显式开启配置）
    service.clean_orphan_metadata = True
    delta_dir = root / "Movies" / "Delta (2023)"
    delta_dir.mkdir(parents=True)
    delta_strm = delta_dir / "Delta (2023).strm"
    delta_strm.write_text("https://x/delta\n", encoding="utf-8")
    delta_poster = delta_dir / "poster.jpg"
    delta_poster.write_text("img", encoding="utf-8")
    _add_asset(store, "f5", delta_strm, "/media/Movies/Delta (2023)/Delta (2023).mkv")
    delta_strm.unlink()
    res_clean = service.handle_local_delete(str(delta_strm), trigger_source="fs_watcher")
    assert res_clean["status"] == "succeeded"
    assert delta_poster.exists() is False
    assert delta_dir.exists() is False
    assert len(provider.calls) == 4
    store.close()


def test_cascade_seven_safety_guards_defaults_protected_suppression_cooldown_breaker_dryrun(tmp_path: Path):
    # 1) 默认安全关闭 + 默认 Dry-Run + 默认回收站
    default_service = CascadeDeleteService(PanHubConfig(), store=AssetStore(":memory:"))
    assert default_service.enabled is False
    assert default_service.dry_run is True
    assert default_service.to_recycle is True

    service, store, root, hard, provider = _cascade_setup(tmp_path)
    # 2) Protected Roots 强拦截
    assert service.is_protected_root("/") is True
    assert service.is_protected_root("/media") is True
    assert service.is_protected_root(str(root)) is True
    assert service.is_protected_root(str(hard)) is True
    assert service.is_protected_root("/volume3") is True
    assert service.is_protected_root("/media/strm/115/sub") is False
    assert service.is_within_managed_roots(str(root / "a" / "b.strm")) is True
    assert service.is_within_managed_roots(str(tmp_path / "outside" / "x.strm")) is False
    blocked = service.handle_local_delete(str(root), trigger_source="manual")
    assert blocked["status"] == "blocked"

    # 3) 同步抑制令牌 + 4) 冷却表
    target_dir = root / "Guards"
    target_dir.mkdir(parents=True)
    target_strm = target_dir / "Suppressed.strm"
    target_strm.write_text("https://x/s\n", encoding="utf-8")
    _add_asset(store, "g1", target_strm, "/media/Guards/Suppressed.mkv")
    service.register_sync_suppression([str(target_strm)], ttl_seconds=120)
    assert service.is_sync_suppressed(str(target_strm)) is True
    suppressed = service.handle_local_delete(str(target_strm), trigger_source="fs_watcher")
    assert suppressed["status"] == "skipped" and suppressed["suppressed"] is True
    assert target_strm.exists() is True
    service.mark_cooldown([str(target_strm)])
    assert service.is_in_cooldown(str(target_strm)) is True

    # 5) 滑动窗口批量熔断与 reset-breaker
    breaker, breaker_store, b_root, _b_hard, breaker_provider = _cascade_setup(
        tmp_path / "breaker",
        overrides={"dry_run": True, "max_batch_delete": 2, "circuit_window_seconds": 60},
    )
    notifications: list[tuple[str, str]] = []
    breaker.notification = lambda title, text: notifications.append((str(title), str(text)))
    for idx in range(3):
        path = b_root / f"clip{idx}.strm"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("https://x\n", encoding="utf-8")
        _add_asset(breaker_store, f"b{idx}", path, f"/media/clip{idx}.mkv")
        result = breaker.handle_local_delete(str(path), trigger_source="fs_watcher")
        if idx < 2:
            assert result["status"] == "planned"
        else:
            assert result["status"] == "circuit_open"
    assert breaker.circuit_open is True
    assert breaker.circuit_reason and breaker.circuit_opened_at is not None
    assert notifications and "熔断" in notifications[0][0]
    persisted = breaker_store.get_kv("panhub", "cascade_delete_circuit")
    assert isinstance(persisted, dict) and persisted["open"] is True
    # 熔断期间后续触发继续记录 circuit_open
    extra_path = b_root / "clip9.strm"
    extra_path.write_text("https://x\n", encoding="utf-8")
    _add_asset(breaker_store, "b9", extra_path, "/media/clip9.mkv")
    assert breaker.handle_local_delete(str(extra_path), trigger_source="fs_watcher")["status"] == "circuit_open"
    # 新实例从 kv_store 恢复熔断状态
    restored = CascadeDeleteService(breaker.config, store=breaker_store)
    assert restored.circuit_open is True
    reset = breaker.reset_breaker()
    assert reset["circuit_open"] is False and reset["window_count"] == 0
    assert breaker.circuit_open is False
    after_reset = breaker.handle_local_delete(str(extra_path), trigger_source="fs_watcher")
    assert after_reset["status"] == "planned"
    assert breaker_provider.calls == []

    # 6) Dry-Run 只读演练：即使 enabled=False 也可用，记录 manual_dry_run/planned 且不删任何文件
    readonly_root = tmp_path / "readonly"
    readonly_root.mkdir()
    readonly_strm = readonly_root / "Plan.strm"
    readonly_strm.write_text("https://x/p\n", encoding="utf-8")
    ro_store = AssetStore(tmp_path / "readonly.db")
    ro_store.initialize()
    _add_asset(ro_store, "ro1", readonly_strm, "/media/Plan.mkv")
    ro_cfg = PanHubConfig(
        enabled=True,
        strm_mappings=[{
            "id": "m1", "account_id": "acc1", "provider": "p115",
            "remote_path": "/media", "local_path": str(readonly_root),
            "extensions": [".mkv"], "recursive": True, "enabled": True,
        }],
        cascade_delete={"enabled": False, "dry_run": True},
    )
    ro_provider = RecordingDeleteProvider()
    ro_service = CascadeDeleteService(
        ro_cfg,
        store=ro_store,
        providers={("p115", "acc1"): ro_provider},
        session_resolver=lambda provider_id, account_id: _session(account_id),
    )
    plan = ro_service.dry_run_path(str(readonly_strm))
    assert plan["status"] == "planned" and plan["dry_run"] is True
    assert plan["cloud_delete"]["file_id"] == "ro1"
    assert plan["cloud_delete"]["to_recycle"] is True
    assert readonly_strm.exists() is True
    assert ro_provider.calls == []
    ro_logs = ro_store.list_cascade_delete_logs(trigger_source="manual_dry_run", status="planned")
    assert ro_logs["total"] == 1 and ro_logs["items"][0]["dry_run"] is True
    # enabled=False 时自动触发入口必须跳过
    ro_skip = ro_service.handle_local_delete(str(readonly_strm), trigger_source="fs_watcher")
    assert ro_skip["status"] == "skipped"
    store.close()
    breaker_store.close()
    ro_store.close()


# ---------------------------------------------------------------------------
# Emby Webhook 解析 / 前缀映射 / 密钥鉴权
# ---------------------------------------------------------------------------
def test_emby_webhook_parse_prefix_map_and_plugin_secret_auth(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    root = tmp_path / "strm"
    root.mkdir()
    media_dir = root / "Movie"
    media_dir.mkdir()
    strm = media_dir / "Movie.strm"
    strm.write_text("https://x/movie\n", encoding="utf-8")

    config = {
        "enabled": True,
        "accounts": [],
        "strm_mappings": [{
            "id": "m1", "account_id": "acc1", "provider": "p115",
            "remote_path": "/media", "local_path": str(root),
            "extensions": [".mkv"], "recursive": True,
            "url_mode": "gateway_302", "conflict": "overwrite",
            "cleanup_orphan": False, "enabled": True,
        }],
        "life_events": {"enabled": False},
        "gateway": {"enabled": True, "public_base_url": "https://media.offline.test", "sign_secret": "offline-secret"},
        "cascade_delete": {
            "enabled": True,
            "dry_run": True,
            "emby_enabled": True,
            "webhook_secret": "emby-secret-value",
            "emby_path_prefix_map": f"/emby/media => {root}",
        },
    }
    instance = PanHub()
    instance.init_plugin(config)
    try:
        _add_asset(instance._store, "f1", strm, "/media/Movie/Movie.mkv")
        payload = {
            "Event": "library.deleted",
            "Item": {"Path": "/emby/media/Movie/Movie.strm"},
        }
        # 未配置密钥拒绝匿名访问
        original_secret = instance._config.cascade_delete.webhook_secret
        instance._config.cascade_delete.webhook_secret = ""
        denied_unconfigured = instance.api_cascade_delete_webhook_emby(payload)
        assert denied_unconfigured["code"] == 403
        instance._config.cascade_delete.webhook_secret = original_secret

        # 错误密钥拒绝
        denied_wrong = instance.api_cascade_delete_webhook_emby(payload, headers={"X-PanHub-Secret": "wrong"})
        assert denied_wrong["code"] == 403
        denied_auth = instance.api_cascade_delete_webhook_emby(
            payload, headers={"Authorization": "Bearer wrong"}, query={"secret": "bad"}
        )
        assert denied_auth["code"] == 403

        # 正确密钥放行（Header / Authorization Bearer / query secret）
        allowed = instance.api_cascade_delete_webhook_emby(payload, headers={"X-PanHub-Secret": "emby-secret-value"})
        assert allowed["code"] == 0
        data = allowed["data"]
        assert data["event"] == "library.deleted"
        assert data["processed"] == 1
        assert data["paths"] == [str(strm)]
        assert data["results"][0]["status"] == "planned"
        assert strm.exists() is True  # dry_run 未实际删除
        allowed_auth = instance.api_cascade_delete_webhook_emby(
            payload, headers={"Authorization": "Bearer emby-secret-value"}
        )
        assert allowed_auth["code"] == 0
        allowed_query = instance.api_cascade_delete_webhook_emby(payload, query={"secret": "emby-secret-value"})
        assert allowed_query["code"] == 0
        logs = instance.api_cascade_delete_logs(trigger_source="emby_webhook", status="planned", page=1, page_size=10)
        assert logs["code"] == 0 and logs["data"]["total"] >= 3
    finally:
        instance.stop_service()

    # 多形态 payload 解析：Items[].Path / item_path / path / file_path
    parse_service = CascadeDeleteService(
        {"cascade_delete": {"emby_enabled": True}}, store=AssetStore(":memory:")
    )
    assert parse_service._extract_event_name({"event_type": "ItemRemoved"}) == "ItemRemoved"
    assert parse_service._is_delete_event("ItemRemoved") is True
    assert parse_service._is_delete_event("library.delete") is True
    assert parse_service._is_delete_event("system.update") is False
    paths_items = parse_service._extract_paths({"Items": [{"Path": "/a"}, {"Path": "/b"}]})
    assert paths_items == ["/a", "/b"]
    for key in ("item_path", "path", "file_path"):
        assert parse_service._extract_paths({key: "/x/y"}) == ["/x/y"]
    skipped = parse_service.handle_emby_webhook({"event": "system.update", "path": "/x"})
    assert skipped["processed"] == 0 and skipped["skipped"] is True


# ---------------------------------------------------------------------------
# 插件集成：状态字段、API 路由、日志 API、配置脱敏、监听启停
# ---------------------------------------------------------------------------
def test_plugin_cascade_delete_status_routes_config_and_watcher_lifecycle(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    root = tmp_path / "strm"
    hard = tmp_path / "hardlinks"
    root.mkdir()
    hard.mkdir()
    strm = root / "Movie.strm"
    strm.write_text("https://x/movie\n", encoding="utf-8")

    config = {
        "enabled": True,
        "accounts": [],
        "strm_mappings": [{
            "id": "m1", "account_id": "acc1", "provider": "p115",
            "remote_path": "/media", "local_path": str(root),
            "extensions": [".mkv"], "recursive": True,
            "url_mode": "gateway_302", "conflict": "overwrite",
            "cleanup_orphan": False, "enabled": True,
        }],
        "life_events": {"enabled": False},
        "gateway": {"enabled": True, "public_base_url": "https://media.offline.test", "sign_secret": "offline-secret"},
        "cascade_delete": {
            "enabled": True,
            "dry_run": True,
            "to_recycle": True,
            "emby_enabled": True,
            "watchdog_enabled": True,
            "hardlink_roots": [str(hard)],
            "protected_roots": [str(tmp_path / "protected-extra")],
            "webhook_secret": "webhook-secret-xyz",
            "poll_interval_seconds": 5,
        },
    }
    instance = PanHub()
    instance.init_plugin(config)
    try:
        assert instance._cascade_delete is not None
        assert instance._fs_watcher is not None
        assert instance._strm_sync.cascade_delete is instance._cascade_delete
        watcher_status = instance._fs_watcher.status()
        assert watcher_status["running"] is True
        assert watcher_status["backend"] == "polling"
        assert str(root.resolve(strict=False)) in watcher_status["watched_dirs"]
        assert str(hard.resolve(strict=False)) in watcher_status["watched_dirs"]

        routes = instance.get_api()
        route_map = {(r["path"], tuple(m.upper() for m in r["methods"])): r for r in routes}
        expected_routes = [
            ("GET", "/cascade-delete/status"),
            ("GET", "/cascade-delete/logs"),
            ("POST", "/cascade-delete/dry-run"),
            ("POST", "/cascade-delete/reset-breaker"),
            ("POST", "/cascade-delete/webhook/emby"),
        ]
        for method, path in expected_routes:
            spec = route_map[(path, (method,))]
            assert callable(spec["endpoint"])
            if path == "/cascade-delete/webhook/emby":
                assert spec["auth"] == "none" and spec.get("allow_anonymous") is True
            else:
                assert spec["auth"] == "bear"

        overview = instance.api_overview()
        assert overview["code"] == 0
        assert overview["data"]["version"] == "0.8.10"
        assert "cascade_delete" in overview["data"]

        status_resp = instance.api_cascade_delete_status()
        assert status_resp["code"] == 0
        status = status_resp["data"]
        required_fields = {
            "enabled", "dry_run", "to_recycle", "emby_enabled", "watchdog_enabled",
            "watcher_running", "watcher_backend", "watched_dirs", "watched_dirs_count",
            "protected_roots", "circuit_open", "circuit_reason", "circuit_opened_at",
            "window_seconds", "window_count", "max_batch_delete", "webhook_path",
            "webhook_secret_configured", "stats",
        }
        assert required_fields.issubset(status.keys())
        assert status["enabled"] is True and status["dry_run"] is True and status["to_recycle"] is True
        assert status["watcher_running"] is True
        assert status["watched_dirs_count"] == 2
        assert status["webhook_path"] == "/api/v1/plugin/PanHub/cascade-delete/webhook/emby"
        assert status["webhook_secret_configured"] is True
        assert str(root.resolve(strict=False)) in status["protected_roots"]
        assert str(tmp_path / "protected-extra") in status["protected_roots"]

        _add_asset(instance._store, "f1", strm, "/media/Movie.mkv")
        dry_resp = instance.api_cascade_delete_dry_run({"path": str(strm)})
        assert dry_resp["code"] == 0
        preview = dry_resp["data"]
        assert preview["status"] == "planned" and preview["dry_run"] is True
        assert preview["file_id"] == "f1"
        assert strm.exists() is True
        logs_resp = instance.api_cascade_delete_logs(
            status="planned", trigger_source="manual_dry_run", page=1, page_size=10
        )
        assert logs_resp["code"] == 0
        assert logs_resp["data"]["total"] >= 1
        assert logs_resp["data"]["items"][0]["trigger_source"] == "manual_dry_run"

        # 配置脱敏与保存防覆盖
        cfg_resp = instance.api_get_config()
        assert cfg_resp["code"] == 0
        cd_public = cfg_resp["data"]["config"]["cascade_delete"]
        assert cd_public["webhook_secret"] == "***"
        assert cd_public["webhook_secret_masked"] is True
        saved = instance.api_save_config({"cascade_delete": {"enabled": True, "webhook_secret": "***"}})
        assert saved["code"] == 0
        assert instance._config.cascade_delete.webhook_secret == "webhook-secret-xyz"
        assert instance._cascade_delete is not None
        # reset-breaker API
        reset_resp = instance.api_cascade_delete_reset_breaker()
        assert reset_resp["code"] == 0 and reset_resp["data"]["circuit_open"] is False
        # 默认配置字典包含 cascade_delete 安全默认值
        form, default_config = instance.get_form()
        assert form is None
        assert default_config["cascade_delete"]["enabled"] is False
        assert default_config["cascade_delete"]["dry_run"] is True
    finally:
        instance.stop_service()
    assert instance._cascade_delete is None
    assert instance._fs_watcher is None
    assert instance._strm_sync is None
    alive = [t for t in threading.enumerate() if t.name == "panhub-strm-fs-watcher" and t.is_alive()]
    assert alive == []


# ---------------------------------------------------------------------------
# v0.6.0 后端终审修复回归（H1 / M1-M9 / L1-L3 / L6 / L12）
# ---------------------------------------------------------------------------
def test_h1_sync_missing_blocks_delayed_emby_webhook_and_suppression_persists(tmp_path: Path):
    service, store, root, _hard, provider = _cascade_setup(tmp_path)
    movie_dir = root / "Delayed"
    movie_dir.mkdir(parents=True)
    strm = movie_dir / "Delayed.strm"
    strm.write_text("https://x/delayed\n", encoding="utf-8")
    _add_asset(store, "h1f1", strm, "/media/Delayed/Delayed.mkv")

    sync = StrmSyncService(service.config, store=store)
    asset = store.get_by_cloud_key("p115", "acc1", "h1f1")
    assert asset is not None
    sync._mark_asset_missing(asset, 1)
    marked = store.get_by_cloud_key("p115", "acc1", "h1f1")
    assert marked.status == "missing"
    assert marked.delete_source == "sync"

    # 同步抑制令牌过期（ttl=0）后，延迟到达的 Emby Webhook 仍不得反删网盘
    service.register_sync_suppression([str(strm)], ttl_seconds=0)
    assert service.is_sync_suppressed(str(strm)) is False
    webhook_result = service.handle_emby_webhook({
        "Event": "library.deleted",
        "Item": {"Path": str(strm)},
    })
    assert webhook_result["processed"] == 1
    skipped = webhook_result["results"][0]
    assert skipped["status"] == "skipped"
    assert skipped["message"] == "资产已由系统同步标记为 missing，跳过自动级联删除以防误删网盘"
    assert provider.calls == []
    still_marked = store.get_by_cloud_key("p115", "acc1", "h1f1")
    assert still_marked.status == "missing"
    logs = store.list_cascade_delete_logs(trigger_source="emby_webhook", status="skipped")
    assert logs["total"] >= 1
    assert "missing" in logs["items"][0]["message"]

    # 抑制记录持久化到 kv_store，且新实例可加载
    service.register_sync_suppression([str(strm)], ttl_seconds=120)
    persisted = store.get_kv("panhub", "cascade_sync_suppress")
    assert isinstance(persisted, dict) and persisted
    alias = store.get_kv("panhub", "panhub_cascade_sync_suppress")
    assert isinstance(alias, dict) and alias
    restored = CascadeDeleteService(service.config, store=store)
    assert restored.is_sync_suppressed(str(strm)) is True
    store.close()


def _install_fake_host_webhook_modules(monkeypatch, manager: Any) -> None:
    import sys
    import types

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
        WebhookMessage = "WebhookMessage"

    types_mod.EventType = EventType  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app", app_mod)
    monkeypatch.setitem(sys.modules, "app.core", core_mod)
    monkeypatch.setitem(sys.modules, "app.core.event", event_mod)
    monkeypatch.setitem(sys.modules, "app.schemas", schemas_mod)
    monkeypatch.setitem(sys.modules, "app.schemas.types", types_mod)


def test_m1_l2_host_webhook_registration_decorator_listener_and_disabled_guard(monkeypatch):
    class DecoratorManager:
        def __init__(self) -> None:
            self.register_calls: list[tuple[Any, Any]] = []
            self.handlers: list[Any] = []
            self.unregistered: list[Any] = []

        def register(self, etype: Any, priority: Any = None):
            self.register_calls.append((etype, priority))

            def decorator(fn):
                self.handlers.append(fn)
                return fn

            return decorator

        def unregister(self, etype: Any, handler: Any) -> None:
            self.unregistered.append((etype, handler))

    manager = DecoratorManager()
    _install_fake_host_webhook_modules(monkeypatch, manager)
    instance = PanHub()
    instance._enabled = True
    assert instance._register_host_webhook_event() is True
    assert manager.register_calls == [("WebhookMessage", None)]
    assert manager.handlers and manager.handlers[0] == instance._handle_host_webhook_message
    instance._unregister_host_webhook_event()
    assert manager.unregistered and manager.unregistered[0][1] is not None

    class ListenerManager:
        def __init__(self) -> None:
            self.added: list[tuple[Any, Any]] = []
            self.removed: list[tuple[Any, Any]] = []

        def add_event_listener(self, etype: Any, handler: Any) -> None:
            self.added.append((etype, handler))

        def remove_event_listener(self, etype: Any, handler: Any) -> None:
            self.removed.append((etype, handler))

    listener_manager = ListenerManager()
    _install_fake_host_webhook_modules(monkeypatch, listener_manager)
    instance2 = PanHub()
    instance2._enabled = True
    assert instance2._register_host_webhook_event() is True
    assert listener_manager.added == [("WebhookMessage", instance2._handle_host_webhook_message)]
    instance2._unregister_host_webhook_event()
    assert listener_manager.removed == [("WebhookMessage", instance2._handle_host_webhook_message)]

    class RecordingService:
        def __init__(self) -> None:
            self.called = False

        def handle_emby_webhook(self, payload: Any):
            self.called = True
            return {"event": "x", "processed": 0}

    disabled_manager = ListenerManager()
    _install_fake_host_webhook_modules(monkeypatch, disabled_manager)
    disabled = PanHub()
    disabled._enabled = False
    disabled._cascade_delete = RecordingService()
    assert disabled._register_host_webhook_event() is False
    assert disabled_manager.added == []
    assert disabled._handle_host_webhook_message({"Event": "library.deleted"}) is None
    assert disabled._cascade_delete.called is False


def test_m2_l6_pydantic_webhook_payload_unpack_and_event_name_priority(monkeypatch):
    class WebhookEventInfo:
        def __init__(self, data: dict[str, Any]) -> None:
            self._data = data

        def model_dump(self) -> dict[str, Any]:
            return dict(self._data)

    captured: list[Any] = []

    class CaptureService:
        def handle_emby_webhook(self, payload: Any):
            captured.append(payload)
            return {"event": "captured", "processed": 0}

    instance = PanHub()
    instance._enabled = True
    instance._cascade_delete = CaptureService()
    wrapper = type("Event", (), {
        "event_data": WebhookEventInfo({
            "type": "Movie",
            "Event": "library.deleted",
            "data": json.dumps({"Item": {"Path": "/emby/media/Movie.strm"}}),
        })
    })()
    instance._handle_host_webhook_message(wrapper)
    assert len(captured) == 1
    payload = captured[0]
    assert isinstance(payload, dict)
    assert payload["Event"] == "library.deleted"
    assert payload["Item"]["Path"] == "/emby/media/Movie.strm"

    # 仅内层 data JSON 带 Event 时也应解包并优先于外层 type="Movie"
    wrapper2 = type("Event", (), {
        "event_data": WebhookEventInfo({
            "type": "Movie",
            "data": json.dumps({"Event": "library.deleted", "Item": {"Path": "/x/y.strm"}}),
        })
    })()
    instance._handle_host_webhook_message(wrapper2)
    outer_only_type = captured[-1]
    assert outer_only_type["type"] == "Movie"
    service = CascadeDeleteService({"cascade_delete": {"emby_enabled": True}}, store=AssetStore(":memory:"))
    assert service._extract_event_name(outer_only_type) == "library.deleted"
    assert service._extract_event_name({"type": "Movie", "Event": "library.deleted"}) == "library.deleted"
    assert service._extract_event_name({"NotificationType": "ItemRemoved", "Event": "library.deleted"}) == "library.deleted"
    assert service._extract_event_name({"NotificationType": "ItemRemoved"}) == "ItemRemoved"
    assert service._extract_paths(outer_only_type) == ["/x/y.strm"]
    assert service._extract_paths(WebhookEventInfo({"data": json.dumps({"Path": "/obj/path"})})) == ["/obj/path"]


def test_m3_l1_emby_webhook_request_auth_non_ascii_secret_and_403(monkeypatch, tmp_path: Path):
    import inspect
    import sys
    import types
    import panhub as panhub_module

    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    secret = "密钥-secret-🔑"
    root = tmp_path / "strm"
    root.mkdir()
    config = {
        "enabled": True,
        "accounts": [],
        "strm_mappings": [{
            "id": "m1", "account_id": "acc1", "provider": "p115",
            "remote_path": "/media", "local_path": str(root),
            "extensions": [".mkv"], "recursive": True,
            "url_mode": "gateway_302", "conflict": "overwrite",
            "cleanup_orphan": False, "enabled": True,
        }],
        "life_events": {"enabled": False},
        "gateway": {"enabled": True, "public_base_url": "https://media.offline.test", "sign_secret": "offline-secret"},
        "cascade_delete": {
            "enabled": True, "dry_run": True, "emby_enabled": True,
            "webhook_secret": secret,
        },
    }
    instance = PanHub()
    instance.init_plugin(config)
    try:
        params = inspect.signature(instance.api_cascade_delete_webhook_emby).parameters
        assert "kwargs" not in params and "request" in params and "headers" in params and "query" in params

        class DummyRequest:
            def __init__(self, headers=None, query_params=None):
                self.headers = headers or {}
                self.query_params = query_params or {}

        payload = {"Event": "library.deleted", "Item": {"Path": str(root / "none.strm")}}
        allowed_header = instance.api_cascade_delete_webhook_emby(
            payload, request=DummyRequest(headers={"X-PanHub-Secret": secret})
        )
        assert allowed_header["code"] == 0
        allowed_query = instance.api_cascade_delete_webhook_emby(
            payload, request=DummyRequest(query_params={"secret": secret})
        )
        assert allowed_query["code"] == 0
        allowed_auth = instance.api_cascade_delete_webhook_emby(
            payload, request=DummyRequest(headers={"Authorization": f"Bearer {secret}"})
        )
        assert allowed_auth["code"] == 0

        wrong_non_ascii = instance.api_cascade_delete_webhook_emby(
            payload, headers={"X-PanHub-Secret": "错误密钥-🔑"}
        )
        assert wrong_non_ascii["code"] == 403

        class FakeJSONResponse:
            def __init__(self, status_code: int = 200, content: Any = None):
                self.status_code = status_code
                self.content = content

        monkeypatch.setattr(panhub_module, "JSONResponse", FakeJSONResponse)
        denied_req = instance.api_cascade_delete_webhook_emby(
            payload, request=DummyRequest(headers={"X-PanHub-Secret": "错误密钥-🔑"})
        )
        assert isinstance(denied_req, FakeJSONResponse)
        assert denied_req.status_code == 403
        assert denied_req.content["code"] == 403
    finally:
        instance.stop_service()


def test_m4_m5_apply_event_slash_name_cross_run_disambiguation_and_asset_conflict(tmp_path: Path):
    root = tmp_path / "strm"
    root.mkdir()
    store = AssetStore(tmp_path / "assets.db")
    store.initialize()
    config = PanHubConfig(
        enabled=True,
        strm_mappings=[{
            "id": "m1", "account_id": "acc1", "provider": "p115",
            "remote_path": "/media", "local_path": str(root),
            "extensions": [".mkv", ".mp4"], "recursive": True,
            "url_mode": "gateway_302", "conflict": "overwrite",
            "cleanup_orphan": False, "enabled": True,
        }],
        cascade_delete={"enabled": True, "dry_run": False, "to_recycle": True},
        gateway={"enabled": True, "public_base_url": "https://media.offline.test", "sign_secret": "offline-secret"},
    )

    def make_sync() -> StrmSyncService:
        return StrmSyncService(
            config,
            store=store,
            gateway=DirectLinkGateway(config.gateway),
        )

    sync = make_sync()
    created = sync.apply_event("p115", "acc1", {
        "event_type": "create", "file_id": "ev1", "name": "a/b.mkv",
        "remote_path": "/media/a/b.mkv", "pickcode": "pc-ev1", "size": 100,
    })
    assert created["created"] == 1
    slash_target = root / "a／b.strm"
    assert slash_target.exists()
    assert not (root / "a").exists()
    asset1 = store.get_by_cloud_key("p115", "acc1", "ev1")
    assert asset1.strm_path == str(slash_target)
    assert asset1.cloud_path == "/media/a/b.mkv"

    deleted = sync.apply_event("p115", "acc1", {
        "event_type": "delete", "file_id": "ev1", "name": "a/b.mkv",
        "remote_path": "/media/a/b.mkv",
    })
    assert slash_target.exists() is False
    assert deleted["cleaned"] >= 1
    missing_asset = store.get_by_cloud_key("p115", "acc1", "ev1")
    assert missing_asset.status == "missing" and missing_asset.delete_source == "sync"

    # path_segments 优先且含分隔符名称保持为单个末尾段
    seg_event = sync.apply_event("p115", "acc1", {
        "event_type": "create", "file_id": "ev2", "name": "x/y.mkv",
        "remote_path": "/media/nested/x/y.mkv", "path_segments": ["nested", "x/y.mkv"],
        "pickcode": "pc-ev2", "size": 100,
    })
    assert seg_event["created"] == 1
    assert (root / "nested" / "x／y.strm").exists()

    # 跨运行重名消歧：新实例共享资产表，仍需自动追加 [file_id[:8]]
    first = make_sync().apply_event("p115", "acc1", {
        "event_type": "create", "file_id": "aaaa1111zzzz", "name": "same.mkv",
        "remote_path": "/media/same.mkv", "pickcode": "pc-a", "size": 10,
    })
    second = make_sync().apply_event("p115", "acc1", {
        "event_type": "create", "file_id": "bbbb2222yyyy", "name": "same.mkv",
        "remote_path": "/media/same.mkv", "pickcode": "pc-b", "size": 10,
    })
    assert first["created"] == 1 and second["created"] == 1
    assert (root / "same.strm").exists()
    assert (root / "same [bbbb2222].strm").exists()
    assert store.get_by_cloud_key("p115", "acc1", "aaaa1111zzzz").strm_path == str(root / "same.strm")
    assert store.get_by_cloud_key("p115", "acc1", "bbbb2222yyyy").strm_path == str(root / "same [bbbb2222].strm")

    # 多资产同路径冲突：拒绝自动级联删除
    conflict_strm = root / "Conflict.strm"
    conflict_strm.write_text("https://x/conflict\n", encoding="utf-8")
    _add_asset(store, "cf1", conflict_strm, "/media/Conflict.mkv")
    _add_asset(store, "cf2", conflict_strm, "/media/Conflict.mkv")
    matches = store.find_assets_by_local_path(str(conflict_strm))
    assert {m.file_id for m in matches} == {"cf1", "cf2"}
    provider = RecordingDeleteProvider()
    cascade = CascadeDeleteService(
        config,
        store=store,
        providers={("p115", "acc1"): provider},
        session_resolver=lambda provider_id, account_id: _session(account_id),
    )
    blocked = cascade.handle_local_delete(str(conflict_strm), trigger_source="emby_webhook")
    assert blocked["status"] == "blocked"
    assert "冲突" in blocked["message"] and "cf1" in blocked["message"] and "cf2" in blocked["message"]
    assert provider.calls == []
    assert store.get_by_cloud_key("p115", "acc1", "cf1").status == "active"
    store.close()


def test_m6_dry_run_contract_fields_and_orphan_metadata(tmp_path: Path):
    service, store, root, _hard, _provider = _cascade_setup(
        tmp_path, overrides={"dry_run": True, "clean_orphan_metadata": True}
    )
    movie_dir = root / "Plan"
    movie_dir.mkdir(parents=True)
    strm = movie_dir / "Plan.strm"
    strm.write_text("https://x/plan\n", encoding="utf-8")
    poster = movie_dir / "poster.jpg"
    poster.write_text("img", encoding="utf-8")
    _add_asset(store, "plan1", strm, "/media/Plan/Plan.mkv", file_name="Plan.mkv")

    plan = service.dry_run_path(str(strm))
    required_keys = {
        "mapped_local_path", "matched_asset", "cloud_file", "empty_dirs",
        "orphan_metadata", "blocked_reasons", "would_execute",
        "asset", "cloud_delete", "dirs", "normalized_path",
    }
    assert required_keys.issubset(plan.keys())
    assert plan["status"] == "planned" and plan["dry_run"] is True
    assert plan["mapped_local_path"] == str(strm.resolve(strict=False))
    assert plan["matched_asset"] == {
        "provider": "p115",
        "account_id": "acc1",
        "file_id": "plan1",
        "file_name": "Plan.mkv",
        "cloud_path": "/media/Plan/Plan.mkv",
        "strm_path": str(strm),
        "status": "active",
    }
    assert plan["cloud_file"]["file_id"] == "plan1"
    assert plan["cloud_file"]["file_name"] == "Plan.mkv"
    assert plan["cloud_file"]["to_recycle"] is True
    assert "size" in plan["cloud_file"]
    assert str(movie_dir) in plan["empty_dirs"]
    assert plan["dirs"] == plan["empty_dirs"]
    assert str(poster) in plan["orphan_metadata"]
    assert plan["blocked_reasons"] == []
    assert plan["would_execute"] is True

    blocked = service.dry_run_path("/")
    assert blocked["status"] == "blocked"
    assert required_keys.issubset(blocked.keys())
    assert blocked["blocked_reasons"]
    assert blocked["would_execute"] is False
    store.close()


def test_m8_p115_requested_permanent_actually_recycled_audit_and_status(tmp_path: Path):
    service, store, root, _hard, _recording = _cascade_setup(
        tmp_path, overrides={"to_recycle": False}
    )
    strm = root / "Recycle.strm"
    strm.write_text("https://x/recycle\n", encoding="utf-8")
    _add_asset(store, "r1", strm, "/media/Recycle.mkv")

    calls: list[tuple[str, dict[str, Any]]] = []

    def responder(endpoint: str, kwargs: dict[str, Any]):
        calls.append((endpoint, kwargs))
        return {"state": True, "errno": 0, "data": {"rid": "r-1"}}

    p115 = P115Provider(account_id="acc1", client=FakeP115Client(responder))
    service.providers[("p115", "acc1")] = p115
    result = service.handle_local_delete(str(strm), trigger_source="fs_watcher")
    assert result["status"] == "succeeded"
    assert result["cloud_deleted"] is True
    assert result["to_recycle"] is True
    assert calls and calls[0][0] == "rb/delete"
    asset = store.get_by_cloud_key("p115", "acc1", "r1")
    assert asset.status == "recycled"
    logs = store.list_cascade_delete_logs(trigger_source="fs_watcher", status="succeeded")
    assert logs["total"] == 1
    assert logs["items"][0]["to_recycle"] is True
    assert "回收站" in logs["items"][0]["message"]
    store.close()


def test_m9_l12_l3_root_never_managed_watcher_roots_validation_and_dry_run_force(tmp_path: Path):
    from panhub.core import CascadeDeleteConfig, StrmMappingConfig

    cfg = PanHubConfig(
        enabled=True,
        strm_mappings=[StrmMappingConfig(
            id="rootmap", account_id="acc1", provider="p115",
            remote_path="/media", local_path="/",
        )],
        cascade_delete=CascadeDeleteConfig(hardlink_roots=["/"], protected_roots=[str(tmp_path / "extra")]),
    )
    service = CascadeDeleteService(cfg, store=AssetStore(":memory:"))
    assert "/" not in service._managed_roots()
    assert "/" not in service.watch_roots()
    assert service.is_within_managed_roots("/") is False
    assert service.is_within_managed_roots("/etc/passwd") is False

    watcher = StrmFsWatcher(
        {
            "strm_mappings": [{"local_path": "/", "remote_path": "/media"}],
            "cascade_delete": {
                "hardlink_roots": ["/"],
                "protected_roots": [str(tmp_path / "extra")],
            },
        },
        callback=lambda _p: None,
    )
    assert watcher.watched_roots() == []
    explicit = StrmFsWatcher(roots=["/"], callback=lambda _p: None)
    assert explicit.watched_roots() == []

    instance = PanHub()
    assert instance._validate_config_dict({"cascade_delete": {"hardlink_roots": ["/"]}})
    assert instance._validate_config_dict({"cascade_delete": {"hardlink_roots": [str(tmp_path)]}}) == ""

    # 全局 dry_run=True 时内部调用 dry_run=False 也绝不能绕过
    dry_service, dry_store, dry_root, _dry_hard, dry_provider = _cascade_setup(
        tmp_path / "forced-dry", overrides={"dry_run": True}
    )
    target = dry_root / "Forced.strm"
    target.write_text("https://x/forced\n", encoding="utf-8")
    _add_asset(dry_store, "dry1", target, "/media/Forced.mkv")
    forced = dry_service.handle_local_delete(str(target), trigger_source="fs_watcher", dry_run=False)
    assert forced["status"] == "planned"
    assert forced["dry_run"] is True
    assert dry_provider.calls == []
    assert target.exists() is True
    dry_store.close()
