# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.8.9：订阅追更转存前实时验活过滤失效链接（不持久化黑名单）。"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from panhub.core.asset_store import AssetStore
from panhub.core.models import PanHubConfig, SubscriptionsConfig, TransferConfig
from panhub.search.link_check import MAX_BATCH
from panhub.services.subscriptions import SubscriptionService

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

    def messages(self, level: str | None = None) -> list[str]:
        return [text for lvl, text in self.records if level is None or lvl == level]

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
    def __init__(self, *, fail_first: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_first = fail_first
        self._lock = threading.Lock()

    def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.calls.append(dict(payload))
            index = len(self.calls)
            if self.fail_first and index == 1:
                raise RuntimeError("模拟首条转存失败")
            return {"record": {"id": f"transfer-{index}", "status": "success"}}


class FakeLinkChecker:
    """内存验活器：按分享码返回状态，并记录每次批量请求。"""

    def __init__(
        self,
        verdicts: dict[str, tuple[str, str]] | None = None,
        *,
        error: Exception | None = None,
        dynamic_verdict: Any = None,
    ) -> None:
        self.verdicts = dict(verdicts or {})
        self.error = error
        self.dynamic_verdict = dynamic_verdict
        self.calls: list[list[dict[str, Any]]] = []

    @staticmethod
    def _share_code(url: str) -> str:
        path = urlsplit(url).path.strip("/")
        return path.split("/")[-1] if path else ""

    def check(self, links: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.calls.append([dict(link) for link in links])
        if len(links) > MAX_BATCH:
            raise ValueError("链接数量超出单批上限")
        if self.error is not None:
            raise self.error
        out: list[dict[str, Any]] = []
        for link in links:
            code = self._share_code(str(link.get("url") or ""))
            if self.dynamic_verdict is not None:
                status, reason = self.dynamic_verdict(code)
            else:
                status, reason = self.verdicts.get(code, ("unknown", "暂无法确认链接状态"))
            out.append({"status": status, "reason": reason})
        return out


def make_item(title: str, share_code: str, *, year: int = 2024) -> dict[str, Any]:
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
        "media_type": "movie",
        "year": year,
        "tags": ["1080P"],
        "provider": "p115",
    }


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
        ),
    )


def build_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    items: list[dict[str, Any]],
    checker: FakeLinkChecker,
    fail_first: bool = False,
):
    logger = RecordingLogger()
    monkeypatch.setattr("panhub.services.subscriptions.logger", logger)
    monkeypatch.setattr("panhub.services.subscriptions.link_checker", checker)
    store = AssetStore(tmp_path / "panhub-v089.db")
    store.initialize()
    search = FakeSearchService(items)
    transfer = FakeTransferService(fail_first=fail_first)
    service = SubscriptionService(make_config(), store, search, transfer)
    return service, store, search, transfer, logger


def create_movie_subscription(service: SubscriptionService, title: str = "测试影片") -> dict[str, Any]:
    return service.create({
        "title": title,
        "media_type": "movie",
        "year": 2024,
        "auto_transfer": True,
    })


def test_run_filters_invalid_candidate_and_transfers_valid_only(monkeypatch, tmp_path):
    items = [
        make_item("测试影片 2024 1080p WEB-DL", "dead1"),
        make_item("测试影片 2024 1080p WEB-DL", "live1"),
    ]
    checker = FakeLinkChecker({
        "dead1": ("invalid", "分享已过期"),
        "live1": ("valid", ""),
    })
    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, items=items, checker=checker,
    )
    try:
        sub = create_movie_subscription(service)
        run = service.run(sub["id"])
        assert run["status"] == "success"
        assert run["matched"] == 1
        assert run["transferred"] == 1
        assert run["skipped_invalid"] == 1
        assert len(run["hits"]) == 1
        assert run["hits"][0]["status"] == "transferred"
        assert [call["url"] for call in transfer.calls] == [
            "https://115.com/s/live1?password=abcd"
        ]
        assert len(checker.calls) == 1
        assert {link["url"] for link in checker.calls[0]} == {
            "https://115.com/s/dead1?password=abcd",
            "https://115.com/s/live1?password=abcd",
        }
        hits, total = store.list_subscription_hits(sub["id"])
        assert total == 1
        assert all(hit["share_code"] != "dead1" for hit in hits)
        text = logger.all_text()
        assert "订阅候选链接验活过滤" in text
        assert "filtered_invalid=1" in text
        assert "reasons=分享已过期x1" in text
    finally:
        store.close()


def test_unknown_verdict_is_kept_and_not_misclassified(monkeypatch, tmp_path):
    items = [
        make_item("容错影片 2024 1080p WEB-DL", "unknown1"),
        make_item("容错影片 2024 1080p WEB-DL", "dead_unknown_mix"),
    ]
    checker = FakeLinkChecker({
        "unknown1": ("unknown", "检测超时"),
        "dead_unknown_mix": ("invalid", "分享已过期"),
    })
    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, items=items, checker=checker,
    )
    try:
        sub = create_movie_subscription(service, "容错影片")
        run = service.run(sub["id"])
        assert run["matched"] == 1
        assert run["transferred"] == 1
        assert run["skipped_invalid"] == 1
        assert [call["url"] for call in transfer.calls] == [
            "https://115.com/s/unknown1?password=abcd"
        ]
        text = logger.all_text()
        assert "filtered_invalid=1" in text
        assert "valid=0 unknown=1" in text
    finally:
        store.close()


def test_all_candidates_invalid_ends_safely_without_transfer(monkeypatch, tmp_path):
    items = [
        make_item("失效影片 2024 1080p WEB-DL", "dead2"),
        make_item("失效影片 2024 1080p WEB-DL", "dead3"),
    ]
    checker = FakeLinkChecker({
        "dead2": ("invalid", "分享已取消"),
        "dead3": ("invalid", "分享或文件不存在"),
    })
    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, items=items, checker=checker,
    )
    try:
        sub = create_movie_subscription(service, "失效影片")
        run = service.run(sub["id"])
        assert run["status"] == "success"
        assert run["matched"] == 0
        assert run["transferred"] == 0
        assert run["skipped_invalid"] == 2
        assert run["hits"] == []
        assert run["errors"] == []
        assert transfer.calls == []
        hits, total = store.list_subscription_hits(sub["id"])
        assert total == 0 and hits == []
        updated = service.get(sub["id"])
        assert updated["run_count"] == 1
        assert updated["transferred_count"] == 0
        assert updated["last_run_status"] == "success"
        warnings = logger.messages("warning")
        assert warnings == []
        text = logger.all_text()
        assert "filtered_invalid=2" in text
        assert "分享已取消x1" in text
        assert "分享或文件不存在x1" in text
    finally:
        store.close()


def test_same_invalid_link_is_rechecked_each_run_without_persistent_blacklist(monkeypatch, tmp_path):
    items = [make_item("复验影片 2024 1080p WEB-DL", "flip1")]
    phase = {"status": "invalid"}

    def dynamic_verdict(code: str) -> tuple[str, str]:
        assert code == "flip1"
        if phase["status"] == "invalid":
            return "invalid", "分享已过期"
        return "valid", ""

    checker = FakeLinkChecker(dynamic_verdict=dynamic_verdict)
    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, items=items, checker=checker,
    )
    try:
        sub = create_movie_subscription(service, "复验影片")
        first = service.run(sub["id"])
        assert first["transferred"] == 0
        assert first["skipped_invalid"] == 1
        assert transfer.calls == []
        assert len(checker.calls) == 1
        hits, total = store.list_subscription_hits(sub["id"])
        assert total == 0 and hits == []

        # 同一链接下次运行仍重新验活，不依赖任何持久化失效黑名单
        phase["status"] = "valid"
        second = service.run(sub["id"])
        assert second["transferred"] == 1
        assert second["skipped_invalid"] == 0
        assert len(checker.calls) == 2
        assert len(transfer.calls) == 1
        assert "flip1" in transfer.calls[0]["url"]
        hits2, total2 = store.list_subscription_hits(sub["id"])
        assert total2 == 1
        assert {hit["status"] for hit in hits2} == {"transferred"}
    finally:
        store.close()


def test_link_checker_exception_degrades_and_keeps_all_candidates(monkeypatch, tmp_path):
    items = [
        make_item("降级影片 2024 1080p WEB-DL", "degrade1"),
        make_item("降级影片 2024 1080p WEB-DL", "degrade2"),
    ]
    checker = FakeLinkChecker(error=RuntimeError("验活服务暂时不可用"))
    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, items=items, checker=checker,
    )
    try:
        sub = create_movie_subscription(service, "降级影片")
        run = service.run(sub["id"])
        assert run["status"] == "success"
        assert run["matched"] == 2
        assert run["transferred"] == 1
        assert run["skipped_lower_quality"] == 1
        assert run["skipped_invalid"] == 0
        assert run["errors"] == []
        assert len(transfer.calls) == 1
        warnings = "\n".join(logger.messages("warning"))
        assert "验活异常，降级保留全部候选继续转存" in warnings
        assert "验活服务暂时不可用" in warnings
    finally:
        store.close()


def test_transfer_failure_still_falls_through_to_next_valid_candidate(monkeypatch, tmp_path):
    items = [
        make_item("顺延影片 2024 1080p WEB-DL", "invalid1"),
        make_item("顺延影片 2024 1080p WEB-DL", "failtmp"),
        make_item("顺延影片 2024 1080p WEB-DL", "nextok"),
    ]
    checker = FakeLinkChecker({
        "invalid1": ("invalid", "分享已失效"),
        "failtmp": ("valid", ""),
        "nextok": ("valid", ""),
    })
    service, store, _search, transfer, _logger = build_service(
        tmp_path, monkeypatch, items=items, checker=checker, fail_first=True,
    )
    try:
        sub = create_movie_subscription(service, "顺延影片")
        run = service.run(sub["id"])
        assert run["skipped_invalid"] == 1
        assert len(transfer.calls) == 2
        assert {call["url"] for call in transfer.calls} == {
            "https://115.com/s/failtmp?password=abcd",
            "https://115.com/s/nextok?password=abcd",
        }
        assert "https://115.com/s/invalid1?password=abcd" not in {
            call["url"] for call in transfer.calls
        }
        assert run["transferred"] == 1
        assert run["status"] == "partial"
        hits, _total = store.list_subscription_hits(sub["id"])
        statuses = {hit["share_code"]: hit["status"] for hit in hits}
        assert "invalid1" not in statuses
        assert statuses == {"failtmp": "failed", "nextok": "transferred"}
    finally:
        store.close()


def test_candidates_are_checked_in_batches_within_max_batch(monkeypatch, tmp_path):
    items = [
        make_item("批量影片 2024 1080p WEB-DL", f"batch{i:02d}")
        for i in range(MAX_BATCH + 1)
    ]
    checker = FakeLinkChecker()  # 默认全部 unknown，均应保留
    service, store, _search, transfer, logger = build_service(
        tmp_path, monkeypatch, items=items, checker=checker,
    )
    try:
        sub = create_movie_subscription(service, "批量影片")
        run = service.run(sub["id"])
        assert [len(batch) for batch in checker.calls] == [MAX_BATCH, 1]
        assert run["matched"] == MAX_BATCH + 1
        assert run["transferred"] == 1
        assert run["skipped_lower_quality"] == MAX_BATCH
        assert run["skipped_invalid"] == 0
        assert len(transfer.calls) == 1
        assert len(run["hits"]) == MAX_BATCH + 1
        assert "unknown=21" in logger.all_text()
    finally:
        store.close()
