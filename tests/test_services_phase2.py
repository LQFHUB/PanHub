# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub Phase 2 转存、独立订阅与榜单订阅服务离线测试。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from panhub.core.asset_store import AssetStore
from panhub.core.models import (
    AccountConfig,
    AuthSession,
    ChartsConfig,
    CloudFile,
    PanHubConfig,
    ProviderCapabilities,
    SubscriptionsConfig,
    TransferConfig,
    TransferRequest,
    TransferResult,
)
from panhub.core.provider import ProviderAuthError, ProviderError
from panhub.search.charts import ChartError, ChartItem, filter_chart_items
from panhub.services.chart_subscriptions import (
    ChartSubscriptionError,
    ChartSubscriptionService,
)
from panhub.services.subscriptions import (
    SubscriptionError,
    SubscriptionService,
)
from panhub.services.transfer import TransferService, TransferServiceError

MB = 1024 * 1024
GB = 1024 * 1024 * 1024


# ---------------------------------------------------------------------------
# 公共 Mock / 工厂
# ---------------------------------------------------------------------------
def make_config(**kwargs) -> PanHubConfig:
    params = dict(
        enabled=True,
        accounts=[AccountConfig(id="acc1", provider="p115", name="主账号", enabled=True)],
        transfer=TransferConfig(
            enabled=True,
            default_account_id="",
            default_target_path="/影视",
            movie_target_path="/影视/电影",
            tv_target_path="/影视/剧集",
            create_subdir=False,
            conflict_policy="skip",
            skip_existing=True,
            auto_strm_sync=False,
            notify=True,
        ),
        subscriptions=SubscriptionsConfig(
            enabled=True,
            auto_transfer=True,
            notify=True,
            sources=["pansou", "tg_channel"],
            cloud_types=["115"],
        ),
        charts=ChartsConfig(
            enabled=True,
            auto_subscribe=True,
            auto_transfer=True,
            run_after_sync=False,
            notify=True,
            limit=20,
            media_type="all",
        ),
    )
    params.update(kwargs)
    return PanHubConfig(**params)


def make_notify(notifications: list):
    def notify(title: str, text: str, level: str = "info") -> None:
        notifications.append((title, text, level))
    return notify


class FakeProvider:
    def __init__(self) -> None:
        self.transfer_calls: list[TransferRequest] = []
        self.preview_calls: list[tuple] = []
        self.fail_next = 0
        self.raise_auth = False
        self.result_files = [
            CloudFile(
                provider="p115",
                file_id="f1",
                parent_id="0",
                name="流浪地球2.mkv",
                is_dir=False,
                size=2048,
            )
        ]

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(transfer=True)

    def preview_share(self, session, source_url, receive_code=""):
        self.preview_calls.append((session, source_url, receive_code))
        return SimpleNamespace(
            share_code="swabc",
            receive_code=receive_code,
            title="流浪地球2",
            total_size=2048,
            files=[{"file_id": "f1", "name": "流浪地球2.mkv", "is_dir": False, "size_bytes": 2048}],
        )

    def transfer(self, session, request: TransferRequest) -> TransferResult:
        self.transfer_calls.append(request)
        if self.raise_auth:
            raise ProviderAuthError("cookie 已失效")
        if self.fail_next > 0:
            self.fail_next -= 1
            raise ProviderError("转存写入失败: 模拟上游错误")
        return TransferResult(
            success=True,
            task_id="task-1",
            transferred=list(self.result_files),
            message="成功转存 1 个文件",
        )


class FakeRegistry:
    def __init__(self, providers: dict[tuple[str, str], object] | object) -> None:
        if isinstance(providers, dict):
            self.providers = providers
        else:
            self.providers = {}

    def get_instance(self, provider_id: str, account_id: str):
        return self.providers[(provider_id, account_id)]


def make_session_resolver():
    def resolve(provider: str, account_id: str) -> AuthSession:
        return AuthSession(provider=provider, account_id=account_id, authenticated=True)
    return resolve


def build_transfer(
    store: AssetStore,
    *,
    config: PanHubConfig | None = None,
    provider: FakeProvider | None = None,
    notifications: list | None = None,
    notification=None,
    on_transfer_success=None,
):
    config = config or make_config()
    provider = provider or FakeProvider()
    notifications = notifications if notifications is not None else []
    notification = notification or make_notify(notifications)
    registry = FakeRegistry({(acc.provider, acc.id): provider for acc in config.accounts})
    service = TransferService(
        config,
        store,
        registry,
        session_resolver=make_session_resolver(),
        accounts_provider=lambda: config.accounts,
        notification=notification,
        on_transfer_success=on_transfer_success,
    )
    return service, provider, notifications


class MockSearchService:
    def __init__(self, items: list[dict] | None = None) -> None:
        self.items = list(items or [])
        self.requests = []

    def search(self, request):
        self.requests.append(request)
        return {
            "items": [dict(item) for item in self.items],
            "total": len(self.items),
            "errors": [],
        }


def make_item(title: str, share_code: str = "sc1", **overrides) -> dict:
    url = f"https://115.com/s/{share_code}?password=abcd"
    item = {
        "title": title,
        "resource_type": "115",
        "cloud_type": "115",
        "url": url,
        "share_url": url,
        "password": "abcd",
        "share_code": share_code,
        "source": "pansou",
        "source_channel": "",
        "source_url": "",
        "published_at": "",
        "size_bytes": 2 * GB,
        "size_text": "2GB",
        "media_type": "movie",
        "year": None,
        "season": None,
        "tags": [],
        "description": "",
        "provider": "p115",
        "account_id": "",
    }
    item.update(overrides)
    return item


def build_subscription(
    store: AssetStore,
    *,
    config: PanHubConfig | None = None,
    items: list[dict] | None = None,
    provider: FakeProvider | None = None,
    notifications: list | None = None,
    notification=None,
    on_transfer_success=None,
):
    config = config or make_config()
    provider = provider or FakeProvider()
    notifications = notifications if notifications is not None else []
    notification = notification or make_notify(notifications)
    transfer_service, provider, _ = build_transfer(
        store,
        config=config,
        provider=provider,
        notification=notification,
        on_transfer_success=on_transfer_success,
    )
    search_service = MockSearchService(items)
    sub_service = SubscriptionService(
        config,
        store,
        search_service,
        transfer_service,
        notification=notification,
    )
    return sub_service, transfer_service, search_service, provider, notifications


class MockChartClient:
    def __init__(
        self,
        items: list[ChartItem] | None = None,
        *,
        configured: bool = True,
        fail_keys: set[str] | None = None,
        respect_limit: bool = True,
    ) -> None:
        self.items = list(items or [])
        self.calls: list[dict] = []
        self.configured = configured
        self.fail_keys = set(fail_keys or set())
        self.respect_limit = respect_limit

    def is_configured(self) -> bool:
        return self.configured

    def catalog(self):
        return []

    def fetch(self, chart_key, *, limit=20, media_type="all", filters=None):
        self.calls.append({
            "chart_key": chart_key,
            "limit": limit,
            "media_type": media_type,
            "filters": dict(filters or {}),
        })
        if chart_key in self.fail_keys:
            raise ChartError(f"模拟榜单抓取失败: {chart_key}", code=4504)
        f = dict(filters or {})
        return filter_chart_items(
            self.items,
            media_type=media_type,
            year_min=f.get("year_min"),
            year_max=f.get("year_max"),
            min_rating=f.get("min_rating"),
            allow_unrated=f.get("allow_unrated", False),
            allow_missing_year=f.get("allow_missing_year", False),
            include_keywords=f.get("include_keywords"),
            exclude_keywords=f.get("exclude_keywords"),
            limit=limit if self.respect_limit else None,
        )


def make_chart_item(
    title: str,
    *,
    year=None,
    rating: float = 0.0,
    media_type: str = "movie",
    source: str = "douban",
    chart_key: str = "movie-hot",
    douban_id: str | None = None,
    tmdb_id: int | None = None,
    poster: str = "",
) -> ChartItem:
    return ChartItem(
        source=source,
        chart_key=chart_key,
        media_type=media_type,
        title=title,
        year=year,
        rating=rating,
        douban_id=douban_id,
        tmdb_id=tmdb_id,
        poster=poster,
    )


def build_chart(
    store: AssetStore,
    *,
    config: PanHubConfig | None = None,
    douban_items: list[ChartItem] | None = None,
    tmdb_items: list[ChartItem] | None = None,
    search_items: list[dict] | None = None,
    douban_fail: set[str] | None = None,
    tmdb_fail: set[str] | None = None,
    provider: FakeProvider | None = None,
    notifications: list | None = None,
):
    config = config or make_config()
    notifications = notifications if notifications is not None else []
    notification = make_notify(notifications)
    sub_service, _transfer, search_service, provider, _ = build_subscription(
        store,
        config=config,
        items=search_items,
        provider=provider,
        notification=notification,
        notifications=notifications,
    )
    douban = MockChartClient(douban_items, configured=True, fail_keys=douban_fail)
    tmdb = MockChartClient(tmdb_items, configured=True, fail_keys=tmdb_fail)
    chart_service = ChartSubscriptionService(
        config,
        store,
        sub_service,
        douban_client=douban,
        tmdb_client=tmdb,
        notification=notification,
    )
    return chart_service, sub_service, douban, tmdb, search_service, provider, notifications


@pytest.fixture
def store(tmp_path: Path):
    asset_store = AssetStore(tmp_path / "panhub-phase2.db")
    asset_store.initialize()
    try:
        yield asset_store
    finally:
        asset_store.close()


# ---------------------------------------------------------------------------
# 1. 转存服务
# ---------------------------------------------------------------------------
def test_transfer_options_and_path_resolution(store: AssetStore):
    service, provider, notifications = build_transfer(store)
    options = service.options()
    assert options["accounts"][0]["id"] == "acc1"
    assert options["accounts"][0]["provider"] == "p115"
    assert options["accounts"][0]["transfer"] is True
    assert options["movie_target_path"] == "/影视/电影"

    movie = service.execute({
        "url": "https://115.com/s/swmovie?password=abcd",
        "title": "流浪地球2",
        "media_type": "movie",
    })
    assert movie["duplicate"] is False and movie["skipped"] is False
    record = movie["record"]
    assert record["status"] == "success"
    assert record["provider"] == "p115" and record["account_id"] == "acc1"
    assert record["target_path"] == "/影视/电影"
    assert record["file_count"] == 1 and record["total_size"] == 2048
    assert record["duplicate"] is False
    assert provider.transfer_calls[0].target_path == "/影视/电影"
    assert len(notifications) == 1

    tv = service.execute({
        "url": "https://115.com/s/swtv1?password=abcd",
        "title": "三体",
        "media_type": "tv",
    })
    assert tv["record"]["target_path"] == "/影视/剧集"

    default = service.execute({
        "url": "https://115.com/s/swdef1?password=abcd",
        "title": "未知类型",
        "media_type": "",
    })
    assert default["record"]["target_path"] == "/影视"
    assert provider.transfer_calls[1].target_path == "/影视/剧集"
    assert provider.transfer_calls[2].target_path == "/影视"


def test_transfer_preview_and_validation_errors(store: AssetStore):
    service, provider, _notifications = build_transfer(store)
    preview = service.preview("https://115.com/s/swabc?password=abcd")
    assert preview["share_code"] == "swabc"
    assert preview["title"] == "流浪地球2"
    assert preview["total_size"] == 2048
    assert preview["files"][0]["file_id"] == "f1"
    assert provider.preview_calls[0][1] == "https://115.com/s/swabc?password=abcd"

    for bad_path in ("../etc/passwd", "/影视/../电影", "relative/path", "/影视\\电影"):
        with pytest.raises(TransferServiceError) as exc_info:
            service.execute({
                "url": "https://115.com/s/swbad?password=abcd",
                "title": "坏路径",
                "media_type": "movie",
                "target_path": bad_path,
            })
        assert exc_info.value.code == 4207

    with pytest.raises(TransferServiceError) as exc_info:
        service.execute({"url": "https://example.com/share/abc", "title": "非法链接"})
    assert exc_info.value.code == 4201

    with pytest.raises(TransferServiceError) as exc_info:
        service.execute({
            "url": "https://115.com/s/swacc?password=abcd",
            "title": "账号不存在",
            "account_id": "missing-account",
        })
    assert exc_info.value.code == 4203
    assert provider.transfer_calls == []

    disabled_cfg = make_config(
        accounts=[AccountConfig(id="acc1", provider="p115", name="主账号", enabled=False)]
    )
    disabled_service, _p, _n = build_transfer(store, config=disabled_cfg)
    with pytest.raises(TransferServiceError) as exc_info:
        disabled_service.execute({
            "url": "https://115.com/s/swdis?password=abcd",
            "title": "禁用账号",
        })
    assert exc_info.value.code == 4203


def test_transfer_create_subdir_config_and_payload_override(store: AssetStore):
    cfg = make_config(
        transfer=TransferConfig(
            default_target_path="/影视",
            movie_target_path="/影视/电影",
            tv_target_path="/影视/剧集",
            create_subdir=True,
            conflict_policy="skip",
            auto_strm_sync=False,
            notify=False,
        )
    )
    service, provider, _notifications = build_transfer(store, config=cfg)
    movie = service.execute({
        "url": "https://115.com/s/swsub1?password=abcd",
        "title": "流浪地球2",
        "media_type": "movie",
    })
    assert movie["record"]["target_path"] == "/影视/电影/流浪地球2"
    call = provider.transfer_calls[-1]
    assert call.target_path == "/影视/电影"
    assert call.create_subdir is True
    assert call.subdir_name == "流浪地球2"

    tv = service.execute({
        "url": "https://115.com/s/swsub2?password=abcd",
        "title": "三体",
        "season": 2,
        "media_type": "tv",
    })
    assert tv["record"]["target_path"] == "/影视/剧集/三体 S02"

    overridden = service.execute({
        "url": "https://115.com/s/swsub3?password=abcd",
        "title": "流浪地球2",
        "media_type": "movie",
        "create_subdir": False,
    })
    assert overridden["record"]["target_path"] == "/影视/电影"
    assert provider.transfer_calls[-1].create_subdir is False

    sanitized = service.execute({
        "url": "https://115.com/s/swsub4?password=abcd",
        "title": "流浪地球2",
        "media_type": "movie",
        "subdir_name": "../坏/目录",
    })
    assert ".." not in sanitized["record"]["target_path"]
    assert sanitized["record"]["target_path"].startswith("/影视/电影/")


def test_transfer_duplicate_skip_history_and_hit_update(store: AssetStore):
    service, provider, _notifications = build_transfer(store)
    sub = store.upsert_subscription({"title": "流浪地球2", "media_type": "movie"})
    url = "https://115.com/s/swdup?password=abcd"
    hit = store.insert_subscription_hit({
        "subscription_id": sub["id"],
        "share_url": url,
        "share_code": "swdup",
        "password": "abcd",
        "title": "流浪地球2",
    })
    first = service.execute({
        "url": url,
        "title": "流浪地球2",
        "media_type": "movie",
        "hit_id": hit["id"],
    })
    assert first["duplicate"] is False
    assert store.get_subscription_hit(hit["id"])["status"] == "transferred"
    assert store.get_subscription_hit(hit["id"])["transfer_id"] == first["record"]["id"]

    second = service.execute({
        "url": url,
        "title": "流浪地球2",
        "media_type": "movie",
        "hit_id": hit["id"],
    })
    assert second["duplicate"] is True
    assert second["skipped"] is True
    assert second["record"]["status"] == "skipped"
    assert second["record"]["duplicate"] is True
    assert second["record"]["target_path"] == first["record"]["target_path"]
    assert len(provider.transfer_calls) == 1
    assert store.get_subscription_hit(hit["id"])["status"] == "skipped_duplicate"

    history = service.history(page=1, page_size=10)
    assert history["total"] == 2
    skipped = service.history(status="skipped")
    assert skipped["total"] == 1
    assert service.get_history(first["record"]["id"])["status"] == "success"
    assert service.delete_history(second["record"]["id"]) is True
    assert service.get_history(second["record"]["id"]) is None


def test_transfer_failure_retry_and_error_mapping(store: AssetStore):
    service, provider, _notifications = build_transfer(store)
    provider.fail_next = 1
    with pytest.raises(TransferServiceError) as exc_info:
        service.execute({
            "url": "https://115.com/s/swretry?password=abcd",
            "title": "流浪地球2",
            "media_type": "movie",
        })
    assert exc_info.value.code == 4206
    failed_items = service.history(status="failed")["items"]
    assert len(failed_items) == 1
    assert "模拟上游错误" in (failed_items[0]["error_message"] or "")
    assert len(service.history()["items"]) == 1

    retried = service.retry(failed_items[0]["id"])
    assert retried["record"]["status"] == "success"
    assert len(provider.transfer_calls) == 2
    assert service.history()["total"] == 2
    assert service.history(status="success")["total"] == 1

    with pytest.raises(TransferServiceError) as exc_info:
        service.retry("not-exist")
    assert exc_info.value.code == 4404

    provider.raise_auth = True
    with pytest.raises(TransferServiceError) as exc_info:
        service.execute({
            "url": "https://115.com/s/swauth?password=abcd",
            "title": "认证失败",
        })
    assert exc_info.value.code == 4203


def test_transfer_auto_strm_sync_callback_safe(store: AssetStore):
    calls: list[tuple] = []

    def callback(account_id: str, provider: str, target_path: str) -> None:
        calls.append((account_id, provider, target_path))

    cfg = make_config(
        transfer=TransferConfig(
            default_target_path="/影视",
            movie_target_path="/影视/电影",
            tv_target_path="/影视/剧集",
            auto_strm_sync=True,
            notify=False,
        )
    )
    service, _provider, _notifications = build_transfer(
        store, config=cfg, on_transfer_success=callback
    )
    result = service.execute({
        "url": "https://115.com/s/swstrm?password=abcd",
        "title": "流浪地球2",
        "media_type": "movie",
    })
    assert result["record"]["status"] == "success"
    assert calls == [("acc1", "p115", "/影视/电影")]

    # 回调抛异常不影响转存返回
    def boom(*_args):
        raise RuntimeError("STRM 服务暂不可用")

    cfg_bad = make_config(
        transfer=TransferConfig(
            default_target_path="/影视",
            movie_target_path="/影视/电影",
            tv_target_path="/影视/剧集",
            auto_strm_sync=True,
            notify=False,
        )
    )
    service_bad, _p2, _n2 = build_transfer(store, config=cfg_bad, on_transfer_success=boom)
    ok = service_bad.execute({
        "url": "https://115.com/s/swstrm2?password=abcd",
        "title": "流浪地球2",
        "media_type": "movie",
    })
    assert ok["record"]["status"] == "success"

    # 未开启 auto_strm_sync 不触发回调
    calls.clear()
    cfg_off = make_config(
        transfer=TransferConfig(
            default_target_path="/影视",
            movie_target_path="/影视/电影",
            tv_target_path="/影视/剧集",
            auto_strm_sync=False,
            notify=False,
        )
    )
    service_off, _p3, _n3 = build_transfer(store, config=cfg_off, on_transfer_success=callback)
    service_off.execute({
        "url": "https://115.com/s/swstrm3?password=abcd",
        "title": "流浪地球2",
        "media_type": "movie",
    })
    assert calls == []


# ---------------------------------------------------------------------------
# 2. 独立订阅服务
# ---------------------------------------------------------------------------
def test_subscription_crud_and_status_enabled_linkage(store: AssetStore):
    service, _transfer, _search, _provider, _notifications = build_subscription(store)
    created = service.create({
        "title": "流浪地球2",
        "media_type": "movie",
        "year": 2023,
        "provider": "p115",
    })
    sub_id = created["id"]
    assert created["status"] == "active" and created["enabled"] is True
    assert created["keywords"] == [] and created["exclude_keywords"] == []
    assert created["sources"] == ["pansou", "tg_channel"]
    assert created["cloud_types"] == ["115"]
    assert created["quality_rules"]["upgrade_enabled"] is False
    assert created["quality_rules"]["prefer_4k"] is True
    assert created["quality_rules"]["prefer_remux"] is True
    assert created["best_quality_score"] == 0
    assert created["provider"] == "p115"

    for bad_payload in (
        {"title": "   "},
        {"title": "坏类型", "media_type": "anime"},
        {"title": "坏路径", "target_path": "relative/dir"},
        {"title": "坏来源", "sources": ["unknown"]},
        {"title": "坏网盘", "cloud_types": ["unknown"]},
        {"title": "坏状态", "status": "archived"},
        {"title": "坏画质", "quality_rules": {"min_quality": "999p"}},
    ):
        with pytest.raises(SubscriptionError) as exc_info:
            service.create(bad_payload)
        assert exc_info.value.code == 4301

    with pytest.raises(SubscriptionError) as exc_info:
        service.create({"title": "流浪地球2", "media_type": "movie", "year": 2023})
    assert exc_info.value.code == 4302

    listed = service.list(keyword="流浪")
    assert listed["total"] == 1 and listed["items"][0]["id"] == sub_id
    assert service.get(sub_id)["title"] == "流浪地球2"

    paused = service.update(sub_id, {"status": "paused"})
    assert paused["status"] == "paused" and paused["enabled"] is False
    assert service.list(enabled=False)["total"] == 1
    assert service.list(enabled=True)["total"] == 0

    active = service.update(sub_id, {"enabled": True})
    assert active["status"] == "active" and active["enabled"] is True

    completed = service.update(sub_id, {"status": "completed"})
    assert completed["status"] == "completed" and completed["enabled"] is False

    merged_rules = service.update(sub_id, {"quality_rules": {"prefer_4k": True}})
    assert merged_rules["quality_rules"]["prefer_4k"] is True
    assert merged_rules["quality_rules"]["upgrade_enabled"] is False

    with pytest.raises(SubscriptionError) as exc_info:
        service.list_hits("missing-id")
    assert exc_info.value.code == 4404
    with pytest.raises(SubscriptionError) as exc_info:
        service.update("missing-id", {"title": "x"})
    assert exc_info.value.code == 4404

    assert service.delete(sub_id) is True
    assert service.get(sub_id) is None
    assert service.delete(sub_id) is False


def test_subscription_run_keyword_excludes_year_and_filters(store: AssetStore):
    items = [
        make_item("流浪地球2 2023 1080p WEB-DL", share_code="good1"),
        make_item("流浪地球2 2020 1080p WEB-DL", share_code="wrongyear"),
        make_item("流浪地球2 2023 1080p 枪版", share_code="cam1", size_bytes=2 * GB),
        make_item("流浪地球2 2023 720p WEB-DL", share_code="lowres"),
        make_item("流浪地球2 2023 1080p WEB-DL", share_code="small1", size_bytes=10 * MB, size_text="10MB"),
    ]
    service, _transfer, search, provider, notifications = build_subscription(store, items=items)
    sub = service.create({
        "title": "流浪地球2",
        "media_type": "movie",
        "year": 2023,
        "auto_transfer": True,
        "min_size_mb": 100,
        "max_size_mb": 5000,
        "exclude_keywords": ["枪版"],
        "quality_rules": {"min_quality": "1080p", "upgrade_enabled": True},
    })
    run = service.run(sub["id"])
    assert len(search.requests) == 1
    request = search.requests[0]
    assert request.keyword == "流浪地球2"
    assert "2023" not in request.keyword
    assert request.year == 2023
    assert request.media_type == "movie"
    assert run["searched"] == 5
    assert run["matched"] == 1
    assert run["transferred"] == 1
    assert run["hits"][0]["status"] == "transferred"
    assert len(provider.transfer_calls) == 1
    assert provider.transfer_calls[0].target_path == "/影视/电影"

    updated = service.get(sub["id"])
    assert updated["run_count"] == 1
    assert updated["hit_count"] == 1
    assert updated["transferred_count"] == 1
    assert updated["best_quality_score"] > 0
    assert updated["last_run_status"] == "success"
    assert any("订阅更新" in title for title, _text, _level in notifications)


def test_subscription_explicit_keywords_used_verbatim(store: AssetStore):
    items = [make_item("流浪地球 2023 1080p WEB-DL", share_code="kw1")]
    service, _transfer, search, _provider, _notifications = build_subscription(store, items=items)
    sub = service.create({
        "title": "流浪地球2",
        "media_type": "movie",
        "year": 2023,
        "keywords": ["流浪地球", "科幻"],
    })
    service.run(sub["id"])
    assert [req.keyword for req in search.requests] == ["流浪地球", "科幻"]
    for req in search.requests:
        assert "2023" not in req.keyword
        assert req.year == 2023


def test_subscription_upgrade_quality_and_notification(store: AssetStore):
    service, _transfer, search, provider, notifications = build_subscription(store)
    sub = service.create({
        "title": "流浪地球2",
        "media_type": "movie",
        "year": 2023,
        "auto_transfer": True,
        "quality_rules": {
            "prefer_4k": True,
            "prefer_remux": True,
            "min_quality": "",
            "upgrade_enabled": True,
        },
    })
    search.items = [make_item("流浪地球2 2023 720p WEB-DL", share_code="q720")]
    first = service.run(sub["id"])
    assert first["transferred"] == 1
    first_best = service.get(sub["id"])["best_quality_score"]
    assert first_best > 0

    # 升级：4K Remux 更高画质触发转存（洗版）
    search.items = [make_item("流浪地球2 2023 2160p 4K Remux HDR", share_code="q4k")]
    second = service.run(sub["id"])
    assert second["transferred"] == 1
    second_best = service.get(sub["id"])["best_quality_score"]
    assert second_best > first_best
    assert second["hits"][0]["status"] == "transferred"

    # 同级/更低画质：1080p 低于 4K Remux，跳过不重复转存
    search.items = [make_item("流浪地球2 2023 1080p WEB-DL", share_code="q1080")]
    third = service.run(sub["id"])
    assert third["transferred"] == 0
    assert third["skipped_lower_quality"] == 1
    assert third["hits"][0]["status"] == "skipped_lower_quality"
    updated = service.get(sub["id"])
    assert updated["transferred_count"] == 2
    assert updated["best_quality_score"] == second_best
    assert len(provider.transfer_calls) == 2
    assert any("订阅更新" in title for title, _text, _level in notifications)


def test_subscription_upgrade_disabled_skips_higher_quality(store: AssetStore):
    service, _transfer, search, provider, _notifications = build_subscription(store)
    sub = service.create({
        "title": "禁用升级",
        "media_type": "movie",
        "year": 2023,
        "auto_transfer": True,
        "quality_rules": {"upgrade_enabled": False},
    })
    search.items = [make_item("禁用升级 2023 720p WEB-DL", share_code="no720")]
    service.run(sub["id"])
    assert service.get(sub["id"])["transferred_count"] == 1

    # 默认不洗版：电影成功转存后自动 completed；强制追更也不会升级更高画质
    completed = service.get(sub["id"])
    assert completed["status"] == "completed" and completed["enabled"] is False
    search.items = [make_item("禁用升级 2023 2160p Remux", share_code="no4k")]
    result = service.run(sub["id"], force=True)
    assert result["transferred"] == 0
    assert result["skipped_lower_quality"] == 1
    assert len(provider.transfer_calls) == 1


def test_subscription_episode_growth_upgrade_and_duplicate_link(store: AssetStore):
    service, _transfer, search, provider, _notifications = build_subscription(store)
    sub = service.create({
        "title": "三体",
        "media_type": "tv",
        "year": 2023,
        "season": 1,
        "auto_transfer": True,
        "quality_rules": {"upgrade_enabled": True},
    })
    search.items = [
        make_item("三体 S01E01-E08 1080p WEB-DL", share_code="stv8", media_type="tv")
    ]
    first = service.run(sub["id"])
    assert first["transferred"] == 1
    assert service.get(sub["id"])["best_episode_count"] == 8

    # 同链接去重 + 集数增加触发追更
    search.items = [
        make_item("三体 S01E01-E08 1080p WEB-DL", share_code="stv8", media_type="tv"),
        make_item("三体 S01E01-E16 1080p WEB-DL", share_code="stv16", media_type="tv"),
    ]
    second = service.run(sub["id"])
    assert second["skipped_duplicate"] == 1
    assert second["transferred"] == 1
    assert service.get(sub["id"])["best_episode_count"] == 16
    assert second["hits"][0]["status"] == "transferred"

    # 集数更少且画质同级：跳过
    search.items = [
        make_item("三体 S01E01-E16 1080p WEB-DL", share_code="stv16", media_type="tv"),
        make_item("三体 S01E01-E12 1080p WEB-DL", share_code="stv12", media_type="tv"),
    ]
    third = service.run(sub["id"])
    assert third["skipped_duplicate"] == 1
    assert third["transferred"] == 0
    assert third["skipped_lower_quality"] == 1
    assert third["hits"][0]["status"] == "skipped_lower_quality"
    updated = service.get(sub["id"])
    assert updated["transferred_count"] == 2
    assert len(provider.transfer_calls) == 2
    # 追更搜索请求同样不含年份
    for request in search.requests:
        assert "2023" not in request.keyword
        assert request.year == 2023
        assert request.season == 1


def test_subscription_run_all_skips_disabled_and_force(store: AssetStore):
    items = [make_item("流浪地球2 2023 1080p WEB-DL", share_code="all1")]
    service, _transfer, search, provider, _notifications = build_subscription(store, items=items)
    active = service.create({"title": "流浪地球2", "media_type": "movie", "year": 2023})
    paused = service.create({"title": "流浪地球2", "media_type": "movie", "year": 2022, "status": "paused"})
    aggregate = service.run_all()
    assert len(aggregate["runs"]) == 1
    assert aggregate["runs"][0]["sub_id"] == active["id"]
    assert service.get(paused["id"])["run_count"] == 0

    skipped = service.run(paused["id"])
    assert skipped["status"] == "skipped"
    assert skipped["transferred"] == 0

    search.items = [make_item("流浪地球2 2023 1080p WEB-DL", share_code="all2")]
    forced = service.run(paused["id"], force=True)
    assert forced["transferred"] == 1
    assert len(provider.transfer_calls) == 2
    assert "all2" in provider.transfer_calls[-1].source_url
    assert service.get(paused["id"])["run_count"] == 1


# ---------------------------------------------------------------------------
# 3. 榜单订阅服务
# ---------------------------------------------------------------------------
def test_chart_catalog_and_preview_closed_interval_not_persisted(store: AssetStore):
    douban_items = [
        make_chart_item("旧片", year=2019, rating=7.0),
        make_chart_item("边界低", year=2020, rating=8.0),
        make_chart_item("边界高", year=2021, rating=8.5),
        make_chart_item("低于分", year=2022, rating=7.99),
        make_chart_item("无年份", year=None, rating=9.0),
        make_chart_item("无评分", year=2020, rating=0.0),
    ]
    tmdb_items = [
        make_chart_item("TMDB电影", year=2021, rating=8.0, source="tmdb", chart_key="trending", media_type="movie", tmdb_id=1),
        make_chart_item("TMDB剧集", year=2021, rating=8.0, source="tmdb", chart_key="trending", media_type="tv", tmdb_id=2),
    ]
    chart, _sub, douban_client, tmdb_client, _search, _provider, _notifications = build_chart(
        store, douban_items=douban_items, tmdb_items=tmdb_items
    )
    catalog = chart.catalog()
    assert catalog["tmdb_configured"] is True
    assert catalog["douban_mode"] == "search_subjects"
    douban_keys = {entry["chart_key"] for entry in catalog["douban"]}
    assert {"movie-hot", "tv-hot", "movie-top"}.issubset(douban_keys)
    tmdb_keys = {entry["chart_key"] for entry in catalog["tmdb"]}
    assert {"trending", "movie-popular", "tv-on_the_air"}.issubset(tmdb_keys)

    preview = chart.preview(
        "douban", "movie-hot", media_type="movie", limit=20,
        filters={"year_min": 2020, "year_max": 2021, "min_rating": 8.0},
    )
    titles = {item["title"] for item in preview["items"]}
    assert titles == {"边界低", "边界高"}
    assert preview["total"] == 2
    assert douban_client.calls[-1]["filters"]["year_min"] == 2020
    assert douban_client.calls[-1]["filters"]["year_max"] == 2021
    assert douban_client.calls[-1]["filters"]["min_rating"] == 8.0

    # 试跑不落库
    assert store.list_subscriptions()[1] == 0
    assert store.list_chart_sync_logs()[1] == 0
    assert store.list_chart_subscriptions() == []

    # allow_unrated 放行无评分（年份仍在闭区间内）
    unrated = chart.preview(
        "douban", "movie-hot", media_type="movie",
        filters={"year_min": 2020, "year_max": 2021, "min_rating": 8.0, "allow_unrated": True},
    )
    assert {item["title"] for item in unrated["items"]} == {"边界低", "边界高", "无评分"}

    # allow_missing_year 放行无年份条目
    missing_year = chart.preview(
        "douban", "movie-hot", media_type="movie",
        filters={"year_min": 2020, "year_max": 2021, "min_rating": 8.0, "allow_missing_year": True},
    )
    assert {item["title"] for item in missing_year["items"]} == {"边界低", "边界高", "无年份"}

    # 关键词与别名（min_year / min_vote）
    included = chart.preview(
        "douban", "movie-hot", media_type="movie",
        filters={"min_year": 2020, "max_year": 2021, "min_vote": 8.5, "include_keywords": ["边界"]},
    )
    assert {item["title"] for item in included["items"]} == {"边界高"}
    excluded = chart.preview(
        "douban", "movie-hot", media_type="movie",
        filters={"year_min": 2020, "year_max": 2021, "min_rating": 8.0, "exclude_keywords": ["高"]},
    )
    assert {item["title"] for item in excluded["items"]} == {"边界低"}

    # TMDB 预览 + media_type 过滤
    tmdb_preview = chart.preview(
        "tmdb", "trending", media_type="all",
        filters={"year_min": 2021, "year_max": 2021, "min_rating": 8.0},
    )
    assert tmdb_preview["total"] == 2
    tmdb_tv = chart.preview("tmdb", "trending", media_type="tv")
    assert [item["title"] for item in tmdb_tv["items"]] == ["TMDB剧集"]
    assert tmdb_client.calls[-1]["chart_key"] == "trending"

    with pytest.raises(ChartSubscriptionError) as exc_info:
        chart.preview("imdb", "trending")
    assert exc_info.value.code == 4501
    with pytest.raises(ChartSubscriptionError) as exc_info:
        chart.preview("tmdb", "no-such-chart")
    assert exc_info.value.code == 4502


def test_chart_subscription_crud_and_filter_normalization(store: AssetStore):
    chart, _sub, _douban, _tmdb, _search, _provider, _notifications = build_chart(store)
    created = chart.create({
        "source": "douban",
        "chart_key": "movie-hot",
        "name": "我的电影榜",
        "media_type": "movie",
        "limit_count": 5,
        "filters": {"min_year": 2020, "max_year": 2023, "min_vote": 8.0},
    })
    assert created["source"] == "douban"
    assert created["chart_key"] == "movie-hot"
    assert created["media_type"] == "movie"
    assert created["name"] == "我的电影榜"
    assert created["limit_count"] == 5
    assert created["enabled"] is True
    assert created["filters"]["year_min"] == 2020
    assert created["filters"]["year_max"] == 2023
    assert created["filters"]["min_rating"] == 8.0
    assert created["filters"]["allow_unrated"] is False
    assert created["dedupe_key"]

    # 别名 + 键序不同，规范化后 dedupe 相同 -> 重复订阅
    with pytest.raises(ChartSubscriptionError) as exc_info:
        chart.create({
            "source": "douban",
            "chart_key": "movie-hot",
            "name": "重复",
            "media_type": "movie",
            "filters": {"min_vote": 8.0, "year_max": 2023, "min_year": 2020},
        })
    assert exc_info.value.code == 4505

    for payload, code in (
        ({"source": "imdb", "chart_key": "trending"}, 4501),
        ({"source": "tmdb", "chart_key": "nope"}, 4502),
        ({"source": "douban", "chart_key": "movie-hot", "media_type": "anime"}, 4501),
        ({"source": "douban", "chart_key": "movie-hot", "target_path": "relative"}, 4501),
    ):
        with pytest.raises(ChartSubscriptionError) as exc_info:
            chart.create(payload)
        assert exc_info.value.code == code

    updated = chart.update(created["id"], {
        "name": "改名后",
        "filters": {"min_rating": 7.5},
        "limit_count": 10,
    })
    assert updated["name"] == "改名后"
    assert updated["filters"]["min_rating"] == 7.5
    assert updated["filters"]["year_min"] is None
    assert updated["limit_count"] == 10
    assert chart.get_subscription(created["id"])["name"] == "改名后"
    assert chart.list_subscriptions(source="douban")["total"] == 1
    assert chart.list_subscriptions(source="tmdb")["total"] == 0

    tmdb_sub = chart.create({"source": "tmdb", "chart_key": "movie-top", "name": "TMDB高分"})
    assert tmdb_sub["chart_key"] == "movie-top_rated"
    assert tmdb_sub["media_type"] == "movie"

    with pytest.raises(ChartSubscriptionError) as exc_info:
        chart.update("missing-id", {"name": "x"})
    assert exc_info.value.code == 4404
    assert chart.delete(created["id"]) is True
    assert chart.get_subscription(created["id"]) is None
    assert chart.delete(created["id"]) is False


def test_chart_sync_dedupes_existing_subscriptions_and_asset_library(store: AssetStore):
    config = make_config(
        charts=ChartsConfig(
            enabled=True, auto_subscribe=True, auto_transfer=False, notify=True, limit=20,
        )
    )
    items = [
        make_chart_item("新片A", year=2024, rating=9.0, douban_id="d1"),
        make_chart_item("已订阅片", year=2021, rating=8.5, douban_id="d2"),
        make_chart_item("已入库片", year=2022, rating=8.2, douban_id="d3"),
        make_chart_item("新片B", year=2023, rating=8.8, douban_id="d4"),
        make_chart_item("新片C", year=2020, rating=8.1, douban_id="d5"),
    ]
    chart, sub_service, douban_client, _tmdb, _search, _provider, notifications = build_chart(
        store, config=config, douban_items=items
    )
    douban_client.respect_limit = False
    sub_service.create({"title": "已订阅片", "media_type": "movie", "year": 2021})
    store.upsert_asset({
        "provider": "p115",
        "account_id": "acc1",
        "file_id": "asset-1",
        "name": "已入库片.2022.mkv",
        "file_name": "已入库片.2022.mkv",
        "is_dir": False,
    })
    assert store.has_asset_matching("已入库片", 2022) is True

    chart_sub = chart.create({
        "source": "douban",
        "chart_key": "movie-hot",
        "name": "豆瓣热门",
        "media_type": "movie",
        "limit_count": 2,
        "auto_subscribe": True,
        "auto_transfer": False,
        "account_id": "acc1",
        "target_path": "/影视/电影",
        "filters": {"min_rating": 7.0},
    })
    result = chart.sync(ids=[chart_sub["id"]])
    assert len(result["logs"]) == 1
    log = result["logs"][0]
    assert log["status"] == "success"
    assert log["items_total"] == 5
    assert log["items_new"] == 3
    assert log["subscriptions_created"] == 2
    assert log["transferred_count"] == 0
    detail_statuses = {item["title"]: item["status"] for item in log["detail"]["items"]}
    assert detail_statuses["新片A"] == "created"
    assert detail_statuses["新片B"] == "created"
    assert detail_statuses["新片C"] == "skipped_limit"
    assert detail_statuses["已订阅片"] == "existing"
    assert detail_statuses["已入库片"] == "skipped_in_library"

    all_subs = store.list_subscriptions(page=1, page_size=50)[0]
    assert len(all_subs) == 3
    created_titles = {s["title"] for s in all_subs}
    assert {"已订阅片", "新片A", "新片B"}.issubset(created_titles)
    created_a = next(s for s in all_subs if s["title"] == "新片A")
    assert created_a["year"] == 2024
    assert created_a["douban_id"] == "d1"
    assert created_a["account_id"] == "acc1"
    assert created_a["target_path"] == "/影视/电影"
    assert created_a["auto_transfer"] is False

    updated_chart = chart.get_subscription(chart_sub["id"])
    assert updated_chart["last_sync_status"] == "success"
    assert updated_chart["last_sync_at"] is not None
    assert chart.logs(chart_id=chart_sub["id"])["total"] == 1
    assert any("榜单同步" in title for title, _text, _level in notifications)

    # 再次同步：上一轮因限额跳过的“新片C”被创建，其余均按已存在去重
    second = chart.sync(ids=[chart_sub["id"]])
    log2 = second["logs"][0]
    assert log2["items_new"] == 1
    assert log2["subscriptions_created"] == 1
    assert store.list_subscriptions(page=1, page_size=50)[1] == 4
    assert chart.logs(chart_id=chart_sub["id"])["total"] == 2

    third = chart.sync(ids=[chart_sub["id"]])
    log3 = third["logs"][0]
    assert log3["items_new"] == 0
    assert log3["subscriptions_created"] == 0
    assert store.list_subscriptions(page=1, page_size=50)[1] == 4


def test_chart_sync_single_failure_tolerance_and_logs(store: AssetStore):
    config = make_config(
        charts=ChartsConfig(enabled=True, auto_subscribe=True, auto_transfer=False, notify=True)
    )
    tmdb_items = [
        make_chart_item(
            "趋势片", year=2024, rating=8.0, source="tmdb", chart_key="trending",
            media_type="movie", tmdb_id=999,
        )
    ]
    chart, _sub, _douban, _tmdb, _search, _provider, notifications = build_chart(
        store,
        config=config,
        douban_items=[],
        tmdb_items=tmdb_items,
        douban_fail={"movie-hot"},
    )
    bad = chart.create({
        "source": "douban", "chart_key": "movie-hot", "media_type": "movie",
        "auto_transfer": False, "filters": {"min_rating": 7.0},
    })
    good = chart.create({
        "source": "tmdb", "chart_key": "trending", "media_type": "all",
        "auto_transfer": False, "filters": {"min_rating": 7.0},
    })

    result = chart.sync(ids=[bad["id"], good["id"]])
    assert len(result["logs"]) == 2
    statuses = {log["chart_key"]: log["status"] for log in result["logs"]}
    assert statuses["movie-hot"] == "failed"
    assert statuses["trending"] == "success"
    assert result["summary"]["total"] == 2
    assert result["summary"]["failed"] == 1
    assert result["summary"]["success"] == 1
    assert result["summary"]["subscriptions_created"] == 1

    failed_chart = chart.get_subscription(bad["id"])
    assert failed_chart["last_sync_status"] == "failed"
    assert "模拟榜单抓取失败" in (failed_chart["last_error"] or "")
    good_chart = chart.get_subscription(good["id"])
    assert good_chart["last_sync_status"] == "success"

    assert chart.logs(status="failed")["total"] == 1
    assert chart.logs(source="tmdb")["total"] == 1
    assert any("榜单同步完成" in title for title, _text, _level in notifications)

    # 单独执行失败榜单也写入 failed 日志，并返回非 0 错误码
    with pytest.raises(ChartSubscriptionError) as exc_info:
        chart.run_one(bad["id"])
    assert exc_info.value.code == 4504
    assert chart.logs(chart_id=bad["id"], status="failed")["total"] >= 1
    with pytest.raises(ChartSubscriptionError) as exc_info:
        chart.run_one("missing-chart")
    assert exc_info.value.code == 4404


def test_chart_sync_run_after_sync_triggers_search_and_transfer(store: AssetStore):
    config = make_config(
        charts=ChartsConfig(
            enabled=True, auto_subscribe=True, auto_transfer=True,
            run_after_sync=True, notify=True, limit=20,
        )
    )
    tmdb_items = [
        make_chart_item(
            "新剧", year=2024, rating=9.0, source="tmdb", chart_key="trending",
            media_type="movie", tmdb_id=12345,
        )
    ]
    search_items = [
        make_item("新剧 2024 2160p Remux", share_code="chartrun1", media_type="movie", year=2024)
    ]
    chart, sub_service, _douban, _tmdb, search_service, provider, _notifications = build_chart(
        store,
        config=config,
        tmdb_items=tmdb_items,
        search_items=search_items,
    )
    chart_sub = chart.create({
        "source": "tmdb",
        "chart_key": "trending",
        "media_type": "all",
        "limit_count": 5,
        "auto_subscribe": True,
        "auto_transfer": True,
        "account_id": "acc1",
        "target_path": "/影视/电影",
        "filters": {"min_rating": 7.0},
    })
    result = chart.sync(ids=[chart_sub["id"]], run_after_sync=True)
    log = result["logs"][0]
    assert log["status"] == "success"
    assert log["subscriptions_created"] == 1
    assert log["transferred_count"] == 1
    assert len(result["subscriptions"]) == 1
    sub = result["subscriptions"][0]
    assert sub["title"] == "新剧"
    assert sub["tmdb_id"] == 12345

    updated = sub_service.get(sub["id"])
    assert updated["run_count"] == 1
    assert updated["transferred_count"] == 1
    assert len(search_service.requests) == 1
    assert search_service.requests[0].keyword == "新剧"
    assert "2024" not in search_service.requests[0].keyword
    assert search_service.requests[0].year == 2024
    assert len(provider.transfer_calls) == 1
    assert provider.transfer_calls[0].target_path == "/影视/电影"
    history = store.list_transfer_history(status="success")
    assert history[1] == 1
    assert history[0][0]["subscription_id"] == sub["id"]
