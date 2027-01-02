# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.1：禁止转存 ISO 格式资源（选片/防滤空兜底/分享快照与转存层）。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from panhub.core.asset_store import AssetStore
from panhub.core.models import (
    AccountConfig,
    AuthSession,
    CloudFile,
    PanHubConfig,
    ProviderCapabilities,
    StrmMappingConfig,
    SubscriptionsConfig,
    TransferConfig,
    TransferRequest,
    TransferResult,
)
from panhub.providers.p115 import P115Provider
from panhub.providers.p115.client import MockTransport
from panhub.search.matching import (
    _VIDEO_EXTENSIONS,
    is_iso_filename,
    is_iso_resource,
    is_video_filename,
)
from panhub.services.cascade_delete import COMMON_VIDEO_EXTENSIONS
from panhub.services.subscriptions import SubscriptionService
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


def make_config() -> PanHubConfig:
    return PanHubConfig(
        enabled=True,
        accounts=[AccountConfig(id="acc1", provider="p115", name="账号", enabled=True)],
        transfer=TransferConfig(
            enabled=True,
            default_account_id="acc1",
            default_target_path="/影视",
            movie_target_path="/影视/电影",
            tv_target_path="/影视/剧集",
            notify=False,
            auto_strm_sync=False,
        ),
        subscriptions=SubscriptionsConfig(
            enabled=True,
            auto_transfer=True,
            notify=False,
            sources=["pansou"],
            cloud_types=["115"],
        ),
    )


class FakeSearchService:
    def __init__(self, items: list[dict[str, Any]] | None = None) -> None:
        self.items = list(items or [])
        self.calls: list[Any] = []

    def search(self, request: Any) -> dict[str, Any]:
        self.calls.append(request)
        return {"items": [dict(i) for i in self.items], "total": len(self.items), "errors": []}


class FakeTransferService:
    def __init__(self, share_files: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.share_files = list(share_files or [])
        self.list_calls = 0

    def list_share_files(self, url: str, password: str = "", account_id: Any = None) -> dict[str, Any]:
        self.list_calls += 1
        return {"files": [dict(item) for item in self.share_files], "title": "分享"}

    def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(payload))
        return {"record": {"id": f"t-{len(self.calls)}", "status": "success"}}

    def list_remote_video_files(self, **_kwargs: Any) -> list[dict[str, Any]]:
        return []


def make_item(title: str, share_code: str, *, media_type: str = "movie", year: int = 2024,
              size_gb: float = 2, tags: list[str] | None = None) -> dict[str, Any]:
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
        "size_bytes": int(size_gb * GB),
        "size_text": f"{size_gb}GB",
        "media_type": media_type,
        "year": year,
        "tags": list(tags or []),
        "provider": "p115",
    }


def build_subscription_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    items: list[dict[str, Any]] | None = None,
    share_files: list[dict[str, Any]] | None = None,
):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    store = AssetStore(tmp_path / "panhub-v091-sub.db")
    store.initialize()
    transfer = FakeTransferService(share_files=share_files)
    service = SubscriptionService(
        make_config(), store, FakeSearchService(items), transfer,
    )
    return service, store, transfer, logger


class ShareFakeProvider:
    def __init__(self, files: list[dict[str, Any]]) -> None:
        self.files = list(files)
        self.transfer_calls: list[TransferRequest] = []

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(transfer=True)

    def preview_share(self, session, source_url, receive_code="", cid=""):
        return SimpleNamespace(
            share_code="swiso",
            receive_code=receive_code,
            title="分享",
            total_size=123,
            files=[dict(item) for item in self.files],
        )

    def transfer(self, session, request: TransferRequest) -> TransferResult:
        self.transfer_calls.append(request)
        return TransferResult(
            success=True,
            task_id="task-iso",
            transferred=[
                CloudFile(
                    provider="p115", file_id="m1", parent_id="0",
                    name="Movie.mkv", is_dir=False, size=123,
                )
            ],
            message="成功转存 1 个文件",
        )


def build_transfer_service(tmp_path: Path, provider: ShareFakeProvider):
    store = AssetStore(tmp_path / "panhub-v091-transfer.db")
    store.initialize()
    config = make_config()

    class Registry:
        def get_instance(self, provider_id: str, account_id: str):
            return provider

    service = TransferService(
        config,
        store,
        Registry(),
        session_resolver=lambda provider_id, account_id: AuthSession(
            provider=provider_id, account_id=account_id, authenticated=True,
        ),
        accounts_provider=lambda: config.accounts,
        notification=lambda *_args, **_kwargs: None,
    )
    return service, store


# ---------------------------------------------------------------------------
# 1. ISO 特征识别与默认视频白名单
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("title", [
    "测试电影 2024 1080p.iso",
    "测试电影 2024 BDISO",
    "测试电影 2024 DVDISO 1080p",
    "测试电影 2024 UHD-ISO",
    "测试电影 2024 蓝光ISO",
    "测试电影 2024 原盘ISO",
    "测试电影 2024 BDMV 原盘打包",
    "测试电影 2024 ISO 1080p",
    "测试电影 [ISO] 原盘",
])
def test_iso_markers_detected_in_titles(title: str):
    assert is_iso_resource(title) is True


def test_iso_markers_detected_in_tags_and_filename_without_false_positives():
    assert is_iso_resource("测试电影", ["BDISO"]) is True
    assert is_iso_resource("测试电影", ["原盘ISO"]) is True
    assert is_iso_filename("测试电影 2024 1080p.iso") is True
    assert is_iso_filename("测试电影.BDISO.mkv") is True

    for safe in (
        "Prison",
        "Episode",
        "Poison",
        "Prison Break S01E01 1080p",
        "Episode 05 1080p",
        "Poison 2024 1080p",
        "BluRay Remux",
        "UHD BluRay MKV",
        "测试电影 2024 2160p UHD BluRay MKV",
        "测试电影 2024 1080p BluRay Remux",
    ):
        assert is_iso_resource(safe) is False, safe
    assert is_iso_filename("Prison.Break.S01E01.mkv") is False
    assert is_iso_filename("Episode.05.mkv") is False


def test_default_video_extension_whitelist_excludes_iso():
    assert ".iso" not in _VIDEO_EXTENSIONS
    assert ".iso" not in COMMON_VIDEO_EXTENSIONS
    assert ".iso" not in StrmMappingConfig(id="m1", account_id="acc1").extensions
    assert is_video_filename("Movie.iso") is False
    assert is_video_filename("Movie.mkv") is True


# ---------------------------------------------------------------------------
# 2. 订阅选片跳过 ISO 且不误杀正常资源
# ---------------------------------------------------------------------------
def test_subscription_skips_iso_candidates_and_keeps_normal_remux(monkeypatch, tmp_path):
    items = [
        make_item("测试电影 2024 1080p BDISO", "iso1"),
        make_item("测试电影 2024 1080p.iso", "iso2"),
        make_item("测试电影 2024 原盘ISO", "iso3"),
        make_item("测试电影 2024 1080p BluRay Remux", "normal1"),
        make_item("测试电影 2024 2160p UHD BluRay MKV", "normal2"),
        make_item("测试电影 2024 1080p UHD-ISO", "iso4"),
        make_item("测试电影 2024 1080p 蓝光ISO", "iso5"),
    ]
    service, store, transfer, logger = build_subscription_service(
        tmp_path, monkeypatch, items=items,
    )
    try:
        sub = service.create({
            "title": "测试电影", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
        })
        result = service.run(sub["id"])
        assert result["transferred"] == 1
        assert len(transfer.calls) == 1
        assert "normal1" in transfer.calls[0]["url"]
        assert result["skipped_iso"] == 5
        text = logger.all_text()
        assert "[PanHub] 跳过 ISO 格式资源" in text
    finally:
        store.close()


def test_subscription_does_not_misclassify_prison_episode_poison_or_remux(monkeypatch, tmp_path):
    items = [
        make_item("正常影片 2024 1080p BluRay Remux", "ok1"),
        make_item("正常影片 2024 2160p UHD BluRay MKV", "ok2"),
        make_item("正常影片 2024 1080p Episode 05 Prison Poison", "ok3"),
    ]
    service, store, transfer, _logger = build_subscription_service(
        tmp_path, monkeypatch, items=items,
    )
    try:
        sub = service.create({
            "title": "正常影片", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
        })
        result = service.run(sub["id"])
        assert result["matched"] == 3
        assert result["skipped_iso"] == 0
        assert result["transferred"] == 1
        assert len(transfer.calls) == 1
    finally:
        store.close()


def test_subscription_fallback_strictly_excludes_iso(monkeypatch, tmp_path):
    items = [
        make_item("兜底影片 2024 1080p BDISO 原盘ISO", "iso-huge", size_gb=50),
        make_item("兜底影片 2024 1080p.iso", "iso-tag", size_gb=40),
        make_item("兜底影片 2024 1080p WEB-DL", "fallback-normal", size_gb=2),
    ]
    service, store, transfer, logger = build_subscription_service(
        tmp_path, monkeypatch, items=items,
    )
    try:
        sub = service.create({
            "title": "兜底影片", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
            "min_size_mb": 999999,
            "quality_rules": {"min_quality": "2160p", "upgrade_enabled": False},
        })
        result = service.run(sub["id"])
        assert result["transferred"] == 1
        assert len(transfer.calls) == 1
        assert "fallback-normal" in transfer.calls[0]["url"]
        assert "防滤空兜底选片" in logger.all_text()
    finally:
        store.close()


def test_subscription_fallback_with_only_iso_transfers_nothing(monkeypatch, tmp_path):
    items = [
        make_item("纯ISO影片 2024 1080p BDISO", "iso-only-1", size_gb=50),
        make_item("纯ISO影片 2024 1080p 原盘ISO", "iso-only-2", size_gb=40),
    ]
    service, store, transfer, logger = build_subscription_service(
        tmp_path, monkeypatch, items=items,
    )
    try:
        sub = service.create({
            "title": "纯ISO影片", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
            "min_size_mb": 999999,
            "quality_rules": {"min_quality": "2160p", "upgrade_enabled": True},
        })
        result = service.run(sub["id"])
        assert result["transferred"] == 0
        assert transfer.calls == []
        assert result["skipped_iso"] == 2
        assert "跳过 ISO 格式资源" in logger.all_text()
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 3. 115 分享快照 / 转存层兜底
# ---------------------------------------------------------------------------
def test_subscription_skips_share_snapshot_with_only_iso_files(monkeypatch, tmp_path):
    url = "https://115.com/s/swisonly?password=abcd"
    items = [make_item("分享原盘影片 2024 1080p BluRay Remux", "swisonly")]
    share_files = [
        {"file_id": "i1", "name": "分享原盘影片 2024 1080p.iso", "is_dir": False},
        {"file_id": "i2", "name": "花絮.iso", "is_dir": False},
    ]
    service, store, transfer, logger = build_subscription_service(
        tmp_path, monkeypatch, items=items, share_files=share_files,
    )
    try:
        assert transfer.share_files
        sub = service.create({
            "title": "分享原盘影片", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
        })
        # 标题本身无 ISO 特征，但分享快照中仅有 .iso 文件
        result = service.run(sub["id"])
        assert result["transferred"] == 0
        assert transfer.calls == []
        assert result["skipped_iso"] == 1
        text = logger.all_text()
        assert "[PanHub] 跳过 ISO 格式资源" in text
        assert "iso_files=2" in text
    finally:
        store.close()


def test_subscription_mixed_share_filters_iso_and_passes_only_video_file_ids(monkeypatch, tmp_path):
    items = [make_item("混合分享影片 2024 1080p BluRay Remux", "swmixed")]
    share_files = [
        {"file_id": "i1", "name": "混合分享影片 2024 1080p.iso", "is_dir": False},
        {"file_id": "m1", "name": "混合分享影片 2024 1080p.mkv", "is_dir": False},
    ]
    service, store, transfer, logger = build_subscription_service(
        tmp_path, monkeypatch, items=items, share_files=share_files,
    )
    try:
        sub = service.create({
            "title": "混合分享影片", "media_type": "movie", "year": 2024,
            "auto_transfer": True,
        })
        result = service.run(sub["id"])
        assert result["transferred"] == 1
        assert len(transfer.calls) == 1
        assert transfer.calls[0]["file_ids"] == ["m1"]
        assert transfer.calls[0]["_share_iso_checked"] is True
        assert "过滤 ISO 格式资源" in logger.all_text()
    finally:
        store.close()


def test_transfer_execute_skips_share_snapshot_with_only_iso(monkeypatch, tmp_path):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.transfer.logger", logger)
    provider = ShareFakeProvider([
        {"file_id": "i1", "name": "Movie 2024 1080p.iso", "is_dir": False, "size_bytes": 10},
        {"file_id": "i2", "name": "Movie 2024 1080p BDISO", "is_dir": False, "size_bytes": 10},
    ])
    service, store = build_transfer_service(tmp_path, provider)
    try:
        result = service.execute({
            "url": "https://115.com/s/swisonly?password=abcd",
            "title": "Movie",
            "media_type": "movie",
        })
        assert result["skipped"] is True
        assert result["iso_skipped"] is True
        assert result["record"]["status"] == "skipped"
        assert provider.transfer_calls == []
        assert "[PanHub] 跳过 ISO 格式资源" in logger.all_text()
    finally:
        store.close()


def test_transfer_execute_filters_iso_from_mixed_share_and_explicit_file_ids(monkeypatch, tmp_path):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.transfer.logger", logger)
    provider = ShareFakeProvider([
        {"file_id": "i1", "name": "Movie 2024 1080p.iso", "is_dir": False, "size_bytes": 10},
        {"file_id": "m1", "name": "Movie 2024 1080p.mkv", "is_dir": False, "size_bytes": 10},
    ])
    service, store = build_transfer_service(tmp_path, provider)
    try:
        result = service.execute({
            "url": "https://115.com/s/swmixed?password=abcd",
            "title": "Movie",
            "media_type": "movie",
        })
        assert result["record"]["status"] == "success"
        assert len(provider.transfer_calls) == 1
        assert provider.transfer_calls[0].file_ids == ["m1"]
        assert "过滤 ISO 格式资源" in logger.all_text()

        # 显式按文件挑转且混有 .iso/.mkv：过滤 .iso，仅保留正常视频
        provider2 = ShareFakeProvider([
            {"file_id": "i1", "name": "Movie.iso", "is_dir": False, "size_bytes": 10},
            {"file_id": "m1", "name": "Movie.mkv", "is_dir": False, "size_bytes": 10},
        ])
        service2, store2 = build_transfer_service(tmp_path / "second", provider2)
        try:
            second = service2.execute({
                "url": "https://115.com/s/swmixed2?password=abcd",
                "title": "Movie",
                "media_type": "movie",
                "file_ids": ["i1", "m1"],
            })
            assert second["record"]["status"] == "success"
            assert provider2.transfer_calls[0].file_ids == ["m1"]

            # 显式只选 ISO：拒绝转存
            provider2.transfer_calls.clear()
            third = service2.execute({
                "url": "https://115.com/s/swmixed3?password=abcd",
                "title": "Movie",
                "media_type": "movie",
                "file_ids": ["i1"],
            })
            assert third["skipped"] is True
            assert provider2.transfer_calls == []
        finally:
            store2.close()
    finally:
        store.close()


def test_p115_provider_transfer_rejects_all_iso_and_filters_mixed_snapshot():
    receive_ids: list[str] = []

    def handler(method: str, url: str, *, params=None, data=None, headers=None, timeout=None):
        if url.endswith("/share/snap"):
            return {
                "state": True,
                "data": {
                    "share_title": "ISO 分享",
                    "list": [
                        {"fid": "i1", "fn": "Movie.2024.iso", "s": 100},
                        {"fid": "i2", "fn": "Movie.2024.BDISO", "s": 100},
                    ],
                },
            }
        if url.endswith("/share/receive"):
            receive_ids.append(str(data.get("file_id")))
            return {"state": True, "data": {"file_id": data.get("file_id")}}
        return {"state": True, "data": {}}

    provider = P115Provider(
        account_id="acc1", transport=MockTransport(handler=handler), cookie="UID=1; CID=c; SEID=s",
    )
    session = AuthSession(
        provider="p115", account_id="acc1", authenticated=True,
        credential=SimpleNamespace(cookie="UID=1; CID=c; SEID=s", provider="p115", account_id="acc1"),
    )
    request = TransferRequest(
        source_url="https://115.com/s/swiso?password=abcd",
        target_dir_id="0",
        target_path="/",
        file_ids=[],
    )
    try:
        result = provider.transfer(session, request)
        assert result.success is False
        assert "跳过 ISO 格式资源" in result.message
        assert receive_ids == []
    finally:
        provider.close()

    # 混合分享：未指定 file_ids 时只转存正常视频 mkv
    mixed_receive: list[str] = []

    def mixed_handler(method: str, url: str, *, params=None, data=None, headers=None, timeout=None):
        if url.endswith("/share/snap"):
            return {
                "state": True,
                "data": {
                    "share_title": "混合分享",
                    "list": [
                        {"fid": "i1", "fn": "Movie.iso", "s": 100},
                        {"fid": "m1", "fn": "Movie.mkv", "s": 100},
                    ],
                },
            }
        if url.endswith("/share/receive"):
            mixed_receive.append(str(data.get("file_id")))
            return {"state": True, "data": {"file_id": data.get("file_id")}}
        return {"state": True, "data": {}}

    provider2 = P115Provider(
        account_id="acc1", transport=MockTransport(handler=mixed_handler), cookie="UID=1; CID=c; SEID=s",
    )
    try:
        mixed_result = provider2.transfer(session, request)
        assert mixed_result.success is True
        assert mixed_receive == ["m1"]
    finally:
        provider2.close()
