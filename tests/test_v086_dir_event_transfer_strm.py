# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.8.6：115 目录事件识别、目录事件递归 STRM 与转存后异步定向同步测试。"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Optional

import pytest

from panhub import PanHub
from panhub.core import (
    AssetStore,
    AuthCredential,
    AuthSession,
    ChangeEvent,
    ChangePage,
    CloudFile,
    PageResult,
    PanHubConfig,
    ProviderCapabilities,
    TransferResult,
)
from panhub.core.models import TransferConfig
from panhub.gateway import DirectLinkGateway
from panhub.providers.p115 import P115Provider
from panhub.services import StrmSyncService
from panhub.services.transfer import TransferService


def _session(account_id: str = "acc1") -> AuthSession:
    credential = AuthCredential(
        provider="p115",
        account_id=account_id,
        cookie="UID=100000001; CID=cid-offline; SEID=seid-offline",
    )
    return AuthSession(
        provider="p115",
        account_id=account_id,
        authenticated=True,
        credential=credential,
    )


class _DummyClient:
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call(self, endpoint: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append((endpoint, kwargs))
        return self.response

    def set_cookie(self, cookie: str) -> None:
        self.cookie = cookie


class FakeCloudProvider:
    provider_id = "p115"

    def __init__(self, tree: Optional[dict[str, list[CloudFile]]] = None, path_dirs: Optional[dict[str, str]] = None):
        self.tree = {k: list(v) for k, v in (tree or {}).items()}
        self.path_dirs = dict(path_dirs or {})
        self.list_calls: list[str] = []
        self.fail_dirs: set[str] = set()

    def list_dir(self, session, dir_id, *, cursor=None, limit=200):
        dir_id = str(dir_id)
        self.list_calls.append(dir_id)
        if dir_id in self.fail_dirs:
            raise RuntimeError("模拟 list_dir 失败")
        return PageResult(items=list(self.tree.get(dir_id, [])), next_cursor=None)

    def find_by_path(self, session, remote_path):
        dir_id = self.path_dirs.get(str(remote_path).rstrip("/") or "/")
        if dir_id is None:
            return None
        return CloudFile(
            provider="p115",
            file_id=dir_id,
            parent_id=None,
            name=str(remote_path).rsplit("/", 1)[-1],
            is_dir=True,
        )

    def stat(self, session, file_id):
        return None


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


class RecordingRefresh:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def enqueue(self, paths, **kwargs):
        self.calls.append(list(paths))


def _build_service(tmp_path: Path, provider: FakeCloudProvider, *, root: Optional[Path] = None):
    root = root or (tmp_path / "strm")
    config = PanHubConfig(
        enabled=True,
        accounts=[{
            "id": "acc1",
            "provider": "p115",
            "name": "离线账号",
            "auth": {"type": "cookie", "cookie": "UID=1; CID=2; SEID=3"},
        }],
        strm_mappings=[{
            "id": "m1",
            "account_id": "acc1",
            "provider": "p115",
            "remote_path": "/media-test",
            "local_path": str(root),
            "extensions": [".mkv", ".mp4"],
            "recursive": True,
            "url_mode": "gateway_302",
            "conflict": "overwrite",
            "cleanup_orphan": False,
            "enabled": True,
        }],
        gateway={
            "enabled": True,
            "public_base_url": "https://media.offline.test",
            "sign_secret": "offline-secret",
        },
    )
    store = AssetStore(tmp_path / "assets.db")
    store.ensure_initialized()
    gateway = DirectLinkGateway(config.gateway)
    refresh = RecordingRefresh()
    service = StrmSyncService(
        config,
        store=store,
        gateway=gateway,
        media_refresh=refresh,
        providers={("p115", "acc1"): provider},
        sessions={("p115", "acc1"): _session()},
    )
    return service, store, gateway, refresh, root


def test_p115_list_changes_file_type_zero_recognized_as_directory():
    response = {
        "state": True,
        "data": {
            "count": 4,
            "next_page": False,
            "list": [
                {
                    "id": "e-dir",
                    "type": 17,
                    "file_id": "d1",
                    "file_name": "芙蓉镇 (1987)",
                    "file_type": 0,
                    "update_time": 2000,
                },
                {
                    "id": "e-file",
                    "type": 14,
                    "file_id": "f1",
                    "file_name": "movie.mkv",
                    "file_type": 1,
                    "file_size": 100,
                    "update_time": 2001,
                },
                {
                    "id": "e-dir-str",
                    "type": 18,
                    "file_id": "d2",
                    "file_name": "剧集",
                    "file_type": "folder",
                    "update_time": 2002,
                },
                {
                    "id": "e-file-explicit",
                    "type": 14,
                    "file_id": "f2",
                    "file_name": "explicit.mkv",
                    "file_type": 0,
                    "is_dir": False,
                    "update_time": 2003,
                },
            ],
        },
    }
    provider = P115Provider(account_id="acc1", client=_DummyClient(response))
    page = provider.list_changes(_session())
    assert [item.file_id for item in page.items] == ["d1", "f1", "d2", "f2"]
    assert page.items[0].is_dir is True
    assert page.items[1].is_dir is False
    assert page.items[2].is_dir is True
    assert page.items[3].is_dir is False


def test_directory_event_recursively_creates_nested_strm_and_assets(tmp_path: Path):
    provider = FakeCloudProvider(
        tree={
            "root": [_file("d-movie", "movie", is_dir=True)],
            "movie": [_file("d-fr", "芙蓉镇 (1987)", is_dir=True)],
            "d-fr": [
                _file("f-main", "芙蓉镇 (1987).mkv", parent_id="d-fr"),
                _file("f-extra", "花絮.mp4", parent_id="d-fr"),
                _file("f-note", "说明.txt", parent_id="d-fr"),
                _file("d-sub", "extras", is_dir=True, parent_id="d-fr"),
            ],
            "d-sub": [_file("f-bonus", "bonus.mkv", parent_id="d-sub")],
        },
        path_dirs={
            "/media-test": "root",
            "/media-test/movie": "movie",
            "/media-test/movie/芙蓉镇 (1987)": "d-fr",
        },
    )
    service, store, gateway, refresh, root = _build_service(tmp_path, provider)
    event = ChangeEvent(
        provider="p115",
        account_id="acc1",
        event_type="create",
        file_id="d-fr",
        name="芙蓉镇 (1987)",
        remote_path="/media-test/movie/芙蓉镇 (1987)",
        is_dir=True,
        event_id="ev-dir-1",
    )
    result = service.apply_event("p115", "acc1", event)
    assert result["status"] == "succeeded"
    assert result["created"] == 3 and result["failed"] == 0
    main_strm = root / "movie" / "芙蓉镇 (1987)" / "芙蓉镇 (1987).strm"
    extra_strm = root / "movie" / "芙蓉镇 (1987)" / "花絮.strm"
    bonus_strm = root / "movie" / "芙蓉镇 (1987)" / "extras" / "bonus.strm"
    assert main_strm.exists() and extra_strm.exists() and bonus_strm.exists()
    assert not (root / "movie" / "芙蓉镇 (1987)" / "说明.strm").exists()
    content = main_strm.read_text(encoding="utf-8").strip()
    token = content.rsplit("/", 1)[-1]
    assert gateway.token_is_stable(token) is True
    assert gateway.verify_signature(token, now=9999999999.0) is True
    asset = store.get_by_cloud_key("p115", "acc1", "f-bonus")
    assert asset is not None and asset.status == "active"
    assert Path(asset.strm_path) == bonus_strm
    assert asset.cloud_path == "/media-test/movie/芙蓉镇 (1987)/extras/bonus.mkv"
    assert refresh.calls and str(main_strm) in refresh.calls[-1]

    # 复制目录事件同样触发递归扫描（已存在文件按 overwrite 幂等跳过）
    copied = service.apply_event("p115", "acc1", {
        "event_type": "copy",
        "file_id": "d-fr",
        "name": "芙蓉镇 (1987)",
        "remote_path": "/media-test/movie/芙蓉镇 (1987)",
        "is_dir": True,
    })
    assert copied["status"] == "succeeded"
    assert copied["skipped"] == 3 and copied["created"] == 0
    assert provider.list_calls.count("d-fr") >= 2
    store.close()


def test_directory_event_outside_mapping_and_errors_do_not_block(tmp_path: Path):
    provider = FakeCloudProvider(
        tree={
            "root": [_file("d-ok", "ok", is_dir=True)],
            "d-ok": [_file("f1", "ok.mkv")],
        },
        path_dirs={"/media-test": "root", "/media-test/ok": "d-ok"},
    )
    service, store, _gateway, _refresh, root = _build_service(tmp_path, provider)

    calls_before = list(provider.list_calls)
    outside = service.apply_event("p115", "acc1", {
        "event_type": "create",
        "file_id": "d-outside",
        "name": "outside",
        "remote_path": "/other/outside",
        "is_dir": True,
    })
    assert outside["status"] == "ignored"
    assert provider.list_calls == calls_before
    assert not (root / "outside").exists()

    # 单个目录扫描 list_dir 异常不抛出，且不阻断后续事件
    provider.fail_dirs.add("d-bad")
    failed = service.apply_event("p115", "acc1", ChangeEvent(
        provider="p115",
        account_id="acc1",
        event_type="create",
        file_id="d-bad",
        name="bad",
        remote_path="/media-test/bad",
        is_dir=True,
        event_id="ev-bad",
    ))
    assert failed["status"] == "partial"
    assert failed["errors"]
    assert failed["failed"] >= 1

    ok = service.apply_event("p115", "acc1", ChangeEvent(
        provider="p115",
        account_id="acc1",
        event_type="transfercomplete",
        file_id="d-ok",
        name="ok",
        remote_path="/media-test/ok",
        is_dir=True,
        event_id="ev-ok",
    ))
    assert ok["status"] == "succeeded"
    assert (root / "ok" / "ok.strm").exists()
    store.close()


def test_transfer_config_auto_strm_sync_defaults_true():
    assert TransferConfig().auto_strm_sync is True
    config = PanHubConfig(enabled=True)
    assert config.transfer.auto_strm_sync is True


def test_transfer_execute_triggers_async_targeted_strm_scan_without_blocking(monkeypatch, tmp_path: Path):
    root = tmp_path / "strm"
    root.mkdir()
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    config = {
        "enabled": True,
        "accounts": [{
            "id": "acc1",
            "provider": "p115",
            "name": "离线账号",
            "enabled": True,
            "auth": {
                "type": "cookie",
                "cookie": "UID=100000001; CID=cid-offline; SEID=seid-offline",
                "user_agent": "",
            },
            "checkin": {"enabled": False, "cron": "10 8 * * *"},
        }],
        "strm_mappings": [{
            "id": "m1",
            "account_id": "acc1",
            "provider": "p115",
            "remote_path": "/media-test",
            "local_path": str(root),
            "media_type": "mixed",
            "extensions": [".mkv", ".mp4"],
            "recursive": True,
            "url_mode": "gateway_302",
            "conflict": "overwrite",
            "cleanup_orphan": False,
            "enabled": True,
        }],
        "life_events": {"enabled": False},
        "gateway": {
            "enabled": True,
            "public_base_url": "https://media.offline.test",
            "sign_secret": "offline-plugin-sign-secret",
        },
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {"enabled": False, "debounce_seconds": 0},
        "search": {"pansou_enabled": False, "tg_enabled": False},
        "transfer": {
            "enabled": True,
            "default_target_path": "/media-test/movie",
            "movie_target_path": "/media-test/movie",
            "conflict_policy": "allow",
            "notify": False,
        },
    }
    instance = PanHub()
    instance.init_plugin(config)
    provider = FakeCloudProvider(
        tree={
            "d-movie": [
                _file("d-fr", "芙蓉镇 (1987)", is_dir=True, parent_id="d-movie"),
            ],
            "d-fr": [
                _file("f-main", "芙蓉镇 (1987).mkv", parent_id="d-fr"),
            ],
        },
        path_dirs={
            "/media-test": "d-root",
            "/media-test/movie": "d-movie",
            "/media-test/movie/芙蓉镇 (1987)": "d-fr",
        },
    )
    instance._strm_sync.providers[("p115", "acc1")] = provider
    instance._strm_sync.sessions[("p115", "acc1")] = _session()

    class FakeTransferProvider:
        def capabilities(self):
            return ProviderCapabilities(transfer=True)

        def transfer(self, session, request):
            return TransferResult(
                success=True,
                task_id="task-dir",
                transferred=[CloudFile(
                    provider="p115",
                    file_id="d-fr",
                    parent_id="d-movie",
                    name="芙蓉镇 (1987)",
                    is_dir=True,
                    size=0,
                )],
                message="转存成功",
            )

    instance._transfer_service._get_provider = lambda provider_id, account_id: FakeTransferProvider()

    original_sync_directory = instance._strm_sync.sync_directory
    started = threading.Event()
    release = threading.Event()

    def slow_sync_directory(*args, **kwargs):
        started.set()
        assert release.wait(timeout=5) is True
        return original_sync_directory(*args, **kwargs)

    instance._strm_sync.sync_directory = slow_sync_directory
    gateway = instance._gateway
    try:
        begin = time.monotonic()
        response = instance.api_transfer_execute({
            "url": "https://115.com/s/swdir086?password=abcd",
            "title": "芙蓉镇 (1987)",
            "media_type": "movie",
            "account_id": "acc1",
            "target_path": "/media-test/movie",
            "target_dir_id": "d-movie",
        })
        elapsed = time.monotonic() - begin
        assert response["code"] == 0, response
        assert response["data"]["record"]["status"] == "success"
        # 转存接口不得等待目录递归扫描完成
        assert elapsed < 1.0
        assert started.wait(timeout=2) is True
        release.set()
        worker = getattr(instance, "_transfer_strm_worker", None)
        assert worker is not None
        worker.join(timeout=5)
        assert not worker.is_alive()
    finally:
        release.set()
        instance.stop_service()

    target = root / "movie" / "芙蓉镇 (1987)" / "芙蓉镇 (1987).strm"
    assert target.exists()
    content = target.read_text(encoding="utf-8").strip()
    assert content.startswith("https://media.offline.test/api/v1/plugin/PanHub/direct-link/")
    token = content.rsplit("/", 1)[-1]
    assert gateway.strm_url_needs_upgrade(content) is False
    assert gateway.verify_signature(token, now=9999999999.0) is True
