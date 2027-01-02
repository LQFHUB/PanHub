# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub Phase 2 插件入口集成：路由、侧栏、脱敏、离线端到端与卫生扫描。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from panhub import PanHub
from panhub.core import AuthCredential, AuthSession, CloudFile, ProviderCapabilities, TransferResult
from panhub.search import ChartItem, SearchRequest, SearchResult, SearchSource

OFFLINE_COOKIE = "UID=100000001; CID=offline-cid-phase2; SEID=offline-seid-phase2"


def _base_config() -> dict[str, Any]:
    return {
        "enabled": True,
        "accounts": [{
            "id": "acc1",
            "provider": "p115",
            "name": "离线转存账号",
            "enabled": True,
            "auth": {"type": "cookie", "cookie": OFFLINE_COOKIE, "user_agent": ""},
            "checkin": {"enabled": False, "cron": "10 8 * * *"},
        }],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "gateway": {"enabled": True, "public_base_url": "https://media.offline.test"},
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {"enabled": False, "debounce_seconds": 0},
        "search": {
            "pansou_enabled": True,
            "pansou_url": "https://pansou.offline.test",
            "pansou_timeout_seconds": 5,
            "tg_enabled": False,
            "cache_ttl_seconds": 30,
        },
        "transfer": {
            "enabled": True,
            "default_target_path": "/电影",
            "skip_existing": True,
            "auto_strm_sync": False,
        },
        "subscriptions": {
            "enabled": True,
            "cron": "0 * * * *",
            "sources": ["pansou"],
            "cloud_types": ["115"],
        },
        "charts": {"enabled": True, "cron": "0 8 * * *"},
        "notify": {"enabled": True, "mtype": "Plugin", "webhook_url": "", "webhook_token": ""},
    }


def _make_plugin(monkeypatch, tmp_path: Path, cfg: dict[str, Any]) -> PanHub:
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    instance = PanHub()
    instance.init_plugin(cfg)
    return instance


class RecordingSearchSource(SearchSource):
    source_id = "pansou"
    label = "PanSou"

    def __init__(self, results: list[SearchResult]) -> None:
        self.results = results
        self.calls: list[SearchRequest] = []

    def is_configured(self) -> bool:
        return True

    def search(self, request: SearchRequest) -> list[SearchResult]:
        self.calls.append(request)
        return list(self.results)


class FakeTransferProvider:
    def __init__(self) -> None:
        self.calls: list[Any] = []

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(transfer=True)

    def transfer(self, session: Any, request: Any) -> TransferResult:
        self.calls.append(request)
        return TransferResult(
            success=True,
            task_id="task-offline-1",
            transferred=[CloudFile(
                provider="p115", file_id="f1", parent_id="0",
                name="流浪地球2.4K.mkv", is_dir=False, size=2048,
            )],
            message="转存成功",
        )


class FakeChartClient:
    CHARTS = {"movie-hot": {"name": "豆瓣热门电影", "media_type": "movie"}}

    def __init__(self, items: list[ChartItem]) -> None:
        self.items = items
        self.calls: list[dict[str, Any]] = []

    def is_configured(self) -> bool:
        return True

    def fetch(self, chart_key: str, *, limit: int = 20, media_type: str = "all", filters: Any = None):
        self.calls.append({
            "chart_key": chart_key, "limit": limit,
            "media_type": media_type, "filters": dict(filters or {}),
        })
        return list(self.items)


def _search_result(title: str, share_code: str, year: int) -> SearchResult:
    return SearchResult(
        id=f"pansou:115:{share_code}",
        title=title,
        resource_type="115",
        cloud_type="115",
        url=f"https://115.com/s/{share_code}?password=abcd",
        share_url=f"https://115.com/s/{share_code}?password=abcd",
        password="abcd",
        share_code=share_code,
        source="pansou",
        source_label="PanSou",
        size_bytes=2048 * 1024 * 1024,
        size_text="2GB",
        media_type="movie",
        year=year,
        tags=["4K", "HDR"],
        provider="p115",
    )


def _phase2_route_specs() -> list[tuple[str, str]]:
    return [
        ("GET", "/search/options"), ("POST", "/search/query"),
        ("POST", "/search/parse-link"), ("POST", "/search/cache/clear"),
        ("GET", "/transfer/options"), ("POST", "/transfer/preview"),
        ("POST", "/transfer/execute"), ("GET", "/transfer/history"),
        ("GET", "/transfer/history/{record_id}"),
        ("POST", "/transfer/history/{record_id}/retry"),
        ("DELETE", "/transfer/history/{record_id}"),
        ("GET", "/subscriptions"), ("POST", "/subscriptions"),
        ("GET", "/subscriptions/{sub_id}"), ("POST", "/subscriptions/{sub_id}"),
        ("DELETE", "/subscriptions/{sub_id}"), ("POST", "/subscriptions/{sub_id}/run"),
        ("POST", "/subscriptions/run"), ("GET", "/subscriptions/{sub_id}/hits"),
        ("GET", "/charts/catalog"), ("POST", "/charts/preview"),
        ("GET", "/charts/subscriptions"), ("POST", "/charts/subscriptions"),
        ("POST", "/charts/subscriptions/{chart_id}"),
        ("DELETE", "/charts/subscriptions/{chart_id}"),
        ("POST", "/charts/subscriptions/{chart_id}/run"),
        ("POST", "/charts/sync"), ("GET", "/charts/logs"),
    ]


def test_phase2_routes_all_registered_and_auth_bear(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path, _base_config())
    try:
        routes = instance.get_api()
        specs = _phase2_route_specs()
        assert len(specs) == 28
        for method, path in specs:
            matched = [
                r for r in routes
                if r["path"] == path and method in [m.upper() for m in r["methods"]]
            ]
            assert matched, f"缺少 Phase 2 路由: {method} {path}"
            assert matched[0]["auth"] == "bear", f"路由必须 auth=bear: {method} {path}"
            assert callable(matched[0]["endpoint"])
        # 静态 /subscriptions/run 必须注册在 /subscriptions/{sub_id} 之前，避免被动态段吞掉
        sub_run_idx = next(
            i for i, r in enumerate(routes)
            if r["path"] == "/subscriptions/run" and "POST" in [m.upper() for m in r["methods"]]
        )
        sub_dynamic_idx = next(
            i for i, r in enumerate(routes)
            if r["path"] == "/subscriptions/{sub_id}" and "POST" in [m.upper() for m in r["methods"]]
        )
        assert sub_run_idx < sub_dynamic_idx
        none_routes = [r for r in routes if r["auth"] == "none"]
        assert sorted(r["path"] for r in none_routes) == [
            "/cascade-delete/webhook/emby", "/direct-link/{token}", "/poster-proxy",
        ]
        poster_route = [r for r in routes if r["path"] == "/poster-proxy"][0]
        assert poster_route.get("allow_anonymous") is True
        assert all(
            r["auth"] == "bear"
            for r in routes
            if r["path"] not in {"/direct-link/{token}", "/poster-proxy", "/cascade-delete/webhook/emby"}
        )
        # 图表启用时追加榜单同步定时任务
        service_ids = [item["id"] for item in instance.get_service()]
        assert "PanHub_SubscriptionRun" in service_ids
        assert "PanHub_ChartSync" in service_ids
        assert {"PanHub_SubscriptionRun", "PanHub_ChartSync"}.issubset(set(instance._scheduler_job_ids))
    finally:
        instance.stop_service()


def test_sidebar_nav_three_entries_match_vite_exposes(monkeypatch, tmp_path, repo_root: Path):
    instance = _make_plugin(monkeypatch, tmp_path, _base_config())
    try:
        sidebar = instance.get_sidebar_nav()
        assert sidebar == [
            {"nav_key": "main", "title": "影视榜单", "icon": "mdi-movie-filter-outline",
             "section": "discovery", "permission": "discovery", "order": 30},
            {"nav_key": "search", "title": "网盘搜索", "icon": "mdi-cloud-search-outline",
             "section": "discovery", "permission": "discovery", "order": 31},
            {"nav_key": "subscribe", "title": "订阅管理", "icon": "mdi-bookmark-check-outline",
             "section": "subscribe", "permission": "subscribe", "order": 32},
        ]
        vite_text = (repo_root / "frontend" / "vite.config.js").read_text(encoding="utf-8")
        exposes = dict(re.findall(
            r'"(\./[A-Za-z]+)":\s*"\./src/components/([A-Za-z]+)\.vue"', vite_text
        ))
        assert exposes == {
            "./Page": "Page",
            "./Config": "Config",
            "./Dashboard": "Dashboard",
            "./AppPage": "AppPage",
            "./AppPageSearch": "AppPageSearch",
            "./AppPageSubscribe": "AppPageSubscribe",
        }
        for item in sidebar:
            key = item["nav_key"]
            expected = "AppPage" if key == "main" else f"AppPage{key[:1].upper()}{key[1:]}"
            assert exposes[f"./{expected}"] == expected
    finally:
        instance.stop_service()


def test_phase2_config_masking_and_no_overwrite(monkeypatch, tmp_path):
    cfg = _base_config()
    cfg["search"].update({
        "pansou_enabled": True,
        "pansou_url": "https://pansou.offline.test",
        "pansou_username": "demo-user",
        "pansou_password": "pansou-pass-secret",
        "pansou_token": "pansou-token-secret",
        "pansou_headers": {
            "Authorization": "Bearer header-auth-secret",
            "Cookie": "session=header-cookie-secret",
            "X-Api-Key": "header-api-key-secret",
            "X-Token": "header-token-secret",
            "X-Secret": "header-secret-value",
            "X-Password": "header-password-secret",
            "X-Custom": "public-header-value",
        },
    })
    cfg["charts"].update({
        "enabled": True,
        "tmdb_api_key": "tmdb-api-key-secret",
        "tmdb_bearer_token": "tmdb-bearer-token-secret",
        "douban_frodo_api_key": "douban-frodo-key-secret",
        "tmdb_api_base": "https://tmdb.offline.test/3",
    })
    cfg["notify"].update({
        "enabled": True,
        "webhook_url": "https://notify.offline.test/hook",
        "webhook_token": "notify-webhook-token-secret",
    })
    instance = _make_plugin(monkeypatch, tmp_path, cfg)
    try:
        public = instance.api_get_config()["data"]["config"]
        assert public["search"]["pansou_password"] == "***"
        assert public["search"]["pansou_password_masked"] is True
        assert public["search"]["pansou_token"] == "***"
        assert public["search"]["pansou_token_masked"] is True
        headers = public["search"]["pansou_headers"]
        for key in ("Authorization", "Cookie", "X-Api-Key", "X-Token", "X-Secret", "X-Password"):
            assert headers[key] == "***", key
        assert headers["X-Custom"] == "public-header-value"
        # TMDB API Key 统一复用 MoviePilot 宿主配置，不再暴露旧插件字段
        assert "tmdb_api_key" not in public["charts"]
        assert "tmdb_bearer_token" not in public["charts"]
        assert "tmdb_api_key_masked" not in public["charts"]
        assert "tmdb_bearer_token_masked" not in public["charts"]
        assert public["charts"]["douban_frodo_api_key"] == "***"
        assert public["charts"]["douban_frodo_api_key_masked"] is True
        assert public["notify"]["webhook_token"] == "***"
        assert public["notify"]["webhook_token_masked"] is True
        serialized = json.dumps(public, ensure_ascii=False)
        for secret in (
            "pansou-pass-secret", "pansou-token-secret", "header-auth-secret",
            "header-cookie-secret", "header-api-key-secret", "header-token-secret",
            "header-secret-value", "header-password-secret", "tmdb-api-key-secret",
            "tmdb-bearer-token-secret", "douban-frodo-key-secret", "notify-webhook-token-secret",
        ):
            assert secret not in serialized

        # 模拟前端把脱敏配置整包回传（含 ***），后端必须保留全部真实密钥
        saved = instance.api_save_config({"config": public})
        assert saved["code"] == 0
        assert instance._config.search.pansou_password == "pansou-pass-secret"
        assert instance._config.search.pansou_token == "pansou-token-secret"
        assert instance._config.search.pansou_headers["Authorization"] == "Bearer header-auth-secret"
        assert instance._config.search.pansou_headers["Cookie"] == "session=header-cookie-secret"
        assert instance._config.search.pansou_headers["X-Api-Key"] == "header-api-key-secret"
        assert instance._config.search.pansou_headers["X-Custom"] == "public-header-value"
        assert instance._config.charts.tmdb_api_key == "tmdb-api-key-secret"
        assert instance._config.charts.tmdb_bearer_token == "tmdb-bearer-token-secret"
        assert instance._config.charts.douban_frodo_api_key == "douban-frodo-key-secret"
        assert instance._config.notify.webhook_token == "notify-webhook-token-secret"

        # 空串/省略整个 section 同样不得覆盖已有敏感值或旧 section
        saved2 = instance.api_save_config({"config": {
            "enabled": True,
            "search": {"pansou_password": "", "pansou_token": "***",
                       "pansou_headers": {"Authorization": "***", "X-New": "new-value"}},
            "notify": {"enabled": True, "webhook_token": ""},
        }})
        assert saved2["code"] == 0
        assert instance._config.search.pansou_password == "pansou-pass-secret"
        assert instance._config.search.pansou_token == "pansou-token-secret"
        assert instance._config.search.pansou_headers["Authorization"] == "Bearer header-auth-secret"
        assert instance._config.search.pansou_headers["X-New"] == "new-value"
        assert instance._config.charts.tmdb_api_key == "tmdb-api-key-secret"
        assert instance._config.charts.tmdb_bearer_token == "tmdb-bearer-token-secret"
        assert instance._config.charts.douban_frodo_api_key == "douban-frodo-key-secret"
        assert instance._config.notify.webhook_token == "notify-webhook-token-secret"
    finally:
        instance.stop_service()


def test_phase2_search_transfer_subscriptions_charts_overview_e2e(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path, _base_config())
    try:
        # 注入离线搜索源（记录请求以断言年份绝不拼入关键词）
        fake_source = RecordingSearchSource([
            _search_result("流浪地球2 4K HDR", "sw3offline", 2023),
        ])
        instance._search_service.sources = {"pansou": fake_source}
        instance._search_service.pansou = fake_source  # type: ignore[assignment]

        options = instance.api_search_options()
        assert options["code"] == 0
        assert any(src["id"] == "pansou" for src in options["data"]["sources"])
        assert options["data"]["limits"]["max_results"] > 0
        assert options["data"]["cloud_types"]

        parsed = instance.api_search_parse_link({
            "url": "https://115.com/s/sw3offline?password=abcd",
        })
        assert parsed["code"] == 0
        assert parsed["data"]["share_code"] == "sw3offline"
        assert parsed["data"]["password"] == "abcd"
        assert parsed["data"]["valid"] is True

        query = instance.api_search_query({
            "keyword": "流浪地球", "year": 2023, "season": 1,
            "media_type": "movie", "sources": ["pansou"], "cloud_types": ["115"],
            "refresh": True,
        })
        assert query["code"] == 0
        assert query["data"]["query"]["keyword"] == "流浪地球"
        assert query["data"]["query"]["year"] == 2023
        assert query["data"]["total"] == 1
        assert query["data"]["items"][0]["share_code"] == "sw3offline"
        assert fake_source.calls, "搜索源应被调用"
        assert fake_source.calls[-1].keyword == "流浪地球"
        assert "2023" not in fake_source.calls[-1].keyword
        assert instance.api_search_cache_clear({})["data"]["cleared"] is True
        assert instance.api_search_query({"keyword": "   "})["code"] == 4101

        # 转存：注入离线 115 驱动
        transfer_provider = FakeTransferProvider()
        instance._transfer_service._get_provider = lambda provider, account_id: transfer_provider

        transfer_options = instance.api_transfer_options()
        assert transfer_options["code"] == 0
        assert transfer_options["data"]["default_target_path"] == "/电影"

        executed = instance.api_transfer_execute({
            "url": "https://115.com/s/sw3manual?password=abcd",
            "title": "流浪地球2",
            "media_type": "movie",
            "year": 2023,
            "account_id": "acc1",
            "target_path": "/电影",
            "source": "manual",
        })
        assert executed["code"] == 0, executed
        record = executed["data"]["record"]
        assert record["status"] == "success"
        assert record["provider"] == "p115"
        assert record["file_count"] == 1
        assert record["total_size"] == 2048
        assert executed["data"]["duplicate"] is False
        assert len(transfer_provider.calls) == 1

        history = instance.api_transfer_history(page=1, page_size=10, status="success")
        assert history["code"] == 0
        assert history["data"]["total"] == 1
        assert history["data"]["items"][0]["id"] == record["id"]
        detail = instance.api_transfer_history_detail(record["id"])
        assert detail["code"] == 0 and detail["data"]["record"]["id"] == record["id"]

        # 同分享同目标再次执行 -> 去重跳过
        dup = instance.api_transfer_execute({
            "url": "https://115.com/s/sw3manual?password=abcd",
            "title": "流浪地球2", "media_type": "movie",
            "account_id": "acc1", "target_path": "/电影",
        })
        assert dup["code"] == 0
        assert dup["data"]["duplicate"] is True
        assert dup["data"]["skipped"] is True
        assert len(transfer_provider.calls) == 1

        # 订阅：使用不同分享码，避免与手动转存去重
        fake_source.results = [_search_result("流浪地球2 4K HDR", "sw3sub", 2023)]
        created = instance.api_create_subscription({
            "title": "流浪地球2", "media_type": "movie", "year": 2023,
            "sources": ["pansou"], "cloud_types": ["115"],
            "account_id": "acc1", "target_path": "/电影",
            "auto_transfer": True, "enabled": True,
        })
        assert created["code"] == 0, created
        sub_id = created["data"]["subscription"]["id"]
        assert created["data"]["subscription"]["title"] == "流浪地球2"

        # v0.8.8：新增活跃订阅落库后立即在后台异步搜索并自动转存一次
        assert instance._subscription_service.wait_immediate_searches(5.0)
        immediate_sub = instance._subscription_service.get(sub_id)
        assert immediate_sub["run_count"] == 1
        assert immediate_sub["transferred_count"] == 1
        assert any(
            call.keyword == "流浪地球2" and "2023" not in call.keyword
            for call in fake_source.calls
        )

        listed = instance.api_list_subscriptions(page=1, page_size=10)
        assert listed["code"] == 0 and listed["data"]["total"] == 1
        fetched = instance.api_get_subscription(sub_id)
        assert fetched["code"] == 0 and fetched["data"]["subscription"]["id"] == sub_id
        updated = instance.api_update_subscription(sub_id, {"status": "paused", "enabled": False})
        assert updated["code"] == 0
        assert updated["data"]["subscription"]["status"] == "paused"
        assert updated["data"]["subscription"]["enabled"] is False

        # 手动强制追更使用新分享码，验证强制追更与命中入库链路
        fake_source.results = [_search_result("流浪地球2 2160p 4K Remux HDR", "sw3sub2", 2023)]
        run_resp = instance.api_run_subscription(sub_id, {"force": True, "auto_transfer": True})
        assert run_resp["code"] == 0, run_resp
        run_data = run_resp["data"]["run"]
        assert run_data["searched"] == 1
        assert run_data["matched"] >= 1
        assert run_data["transferred"] == 1
        assert any(h["status"] == "transferred" for h in run_data["hits"])
        assert fake_source.calls[-1].keyword == "流浪地球2"
        assert "2023" not in fake_source.calls[-1].keyword

        hits = instance.api_subscription_hits(sub_id, page=1, page_size=10)
        assert hits["code"] == 0 and hits["data"]["total"] >= 1
        assert hits["data"]["items"][0]["subscription_id"] == sub_id

        run_all = instance.api_run_subscriptions({"ids": [sub_id], "force": True})
        assert run_all["code"] == 0
        assert run_all["data"]["runs"][0]["sub_id"] == sub_id
        assert "total_searched" in run_all["data"]

        # 榜单：注入离线图表客户端并验证年份闭区间与最低评分
        chart_items = [
            ChartItem(source="douban", chart_key="movie-hot", media_type="movie",
                      title="闭区间边界2020", year=2020, douban_id="d1", rating=8.0),
            ChartItem(source="douban", chart_key="movie-hot", media_type="movie",
                      title="年份过旧2019", year=2019, douban_id="d2", rating=9.0),
            ChartItem(source="douban", chart_key="movie-hot", media_type="movie",
                      title="年份越界2024", year=2024, douban_id="d3", rating=9.0),
            ChartItem(source="douban", chart_key="movie-hot", media_type="movie",
                      title="评分不足2022", year=2022, douban_id="d4", rating=7.9),
            ChartItem(source="douban", chart_key="movie-hot", media_type="movie",
                      title="无评分2022", year=2022, douban_id="d5", rating=0.0),
            ChartItem(source="douban", chart_key="movie-hot", media_type="movie",
                      title="闭区间边界2023", year=2023, douban_id="d6", rating=8.5),
        ]
        chart_client = FakeChartClient(chart_items)
        instance._chart_service.douban = chart_client

        catalog = instance.api_charts_catalog()
        assert catalog["code"] == 0
        assert any(item["chart_key"] == "movie-hot" for item in catalog["data"]["douban"])
        assert any(item["chart_key"] == "trending" for item in catalog["data"]["tmdb"])

        preview = instance.api_charts_preview({
            "source": "douban", "chart_key": "movie-hot", "media_type": "movie",
            "limit": 20,
            "filters": {"year_min": 2020, "year_max": 2023, "min_rating": 8.0},
        })
        assert preview["code"] == 0, preview
        titles = [item["title"] for item in preview["data"]["items"]]
        assert titles == ["闭区间边界2020", "闭区间边界2023"]
        assert preview["data"]["total"] == 2

        created_chart = instance.api_create_chart_subscription({
            "source": "douban", "chart_key": "movie-hot", "name": "豆瓣热门电影",
            "media_type": "movie", "limit_count": 10,
            "filters": {"year_min": 2020, "year_max": 2023, "min_rating": 8.0},
            "auto_subscribe": True, "auto_transfer": False, "enabled": True,
        })
        assert created_chart["code"] == 0, created_chart
        chart_id = created_chart["data"]["subscription"]["id"]
        charts_list = instance.api_list_chart_subscriptions(enabled=True, source="douban")
        assert charts_list["code"] == 0 and charts_list["data"]["total"] == 1
        updated_chart = instance.api_update_chart_subscription(chart_id, {"limit_count": 5})
        assert updated_chart["code"] == 0
        assert updated_chart["data"]["subscription"]["limit_count"] == 5

        run_chart = instance.api_run_chart_subscription(chart_id, {"force": True})
        assert run_chart["code"] == 0, run_chart
        log = run_chart["data"]["log"]
        assert log["status"] == "success"
        assert log["items_total"] == 2
        assert log["subscriptions_created"] == 2
        assert len(run_chart["data"]["subscriptions"]) == 2
        logs = instance.api_chart_logs(chart_id=chart_id, page=1, page_size=10)
        assert logs["code"] == 0 and logs["data"]["total"] >= 1
        sync_resp = instance.api_sync_charts({"source": "douban", "force": True})
        assert sync_resp["code"] == 0
        assert sync_resp["data"]["summary"]["total"] == 1

        # 概览：保留 Phase 1 字段并新增 phase2 统计
        overview = instance.api_overview()
        assert overview["code"] == 0
        data = overview["data"]
        assert data["version"] == "0.8.10"
        assert {"assets", "gateway", "mediawarp", "media_refresh"}.issubset(data)
        phase2 = data["phase2"]
        assert phase2["transfer_history_total"] >= 2
        assert phase2["subscriptions_total"] >= 1
        assert phase2["subscription_hits_total"] >= 1
        assert phase2["chart_subscriptions_total"] == 1
        assert phase2["last_transfer_at"] is not None
        assert phase2["last_chart_sync_at"] is not None

        deleted_chart = instance.api_delete_chart_subscription(chart_id)
        assert deleted_chart["code"] == 0 and deleted_chart["data"]["deleted"] is True
        assert instance.api_list_chart_subscriptions()["data"]["total"] == 0
        deleted_sub = instance.api_delete_subscription(sub_id)
        assert deleted_sub["code"] == 0 and deleted_sub["data"]["deleted"] is True
        deleted_history = instance.api_transfer_history_delete(record["id"])
        assert deleted_history["code"] == 0
        assert instance.api_transfer_history_delete(record["id"])["code"] == 4404
    finally:
        instance.stop_service()


_SKIP_DIRS = {"__pycache__", ".git", "node_modules"}
_SKIP_SUFFIXES = {".pyc", ".pyo", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".lock"}
_PRIVATE_IP_RE = re.compile(
    r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
)
_PERSONAL_PATH_RE = re.compile(r"(?:/mnt/ug/|/volume1/|/root/|/mnt/ug\b|/volume1\b)")
_COOKIE_FIELD_RE = re.compile(r"\b(UID|CID|SEID)=([^;\s\"']+)")
_PRIVATE_TOKEN_RE = re.compile(
    r"(?:github_pat_[A-Za-z0-9_]{10,}|ghp_[A-Za-z0-9]{10,}|sk-[A-Za-z0-9]{10,}|"
    r"AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})"
)


def _is_placeholder_value(value: str) -> bool:
    cleaned = value.strip().strip("`'\".,;)")
    if not cleaned or cleaned.startswith(("*", "<", "$")):
        return True
    upper = cleaned.upper()
    return any(hint in upper for hint in ("PLACEHOLDER", "EXAMPLE", "YOUR_", "REDACTED", "MASKED", "***", "..."))


def test_phase2_repo_hygiene_no_personal_hardcoding_or_cloudsaver(repo_root: Path):
    targets: list[Path] = []
    for base in (
        repo_root / "plugins.v3" / "panhub",
        repo_root / "frontend" / "src",
        repo_root / "docs",
    ):
        for path in base.rglob("*"):
            if path.is_file() and not any(part in _SKIP_DIRS for part in path.parts) and path.suffix not in _SKIP_SUFFIXES:
                targets.append(path)
    for extra in ("package.v3.json", "README.md", "THIRD_PARTY_NOTICES.md", "frontend/vite.config.js"):
        path = repo_root / extra
        if path.is_file():
            targets.append(path)
    assert len(targets) > 30
    violations: list[str] = []
    for path in targets:
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rel = str(path.relative_to(repo_root))
        for match in _PRIVATE_IP_RE.finditer(text):
            violations.append(f"{rel}: 私有内网 IP {match.group(0)!r}")
        for match in _PERSONAL_PATH_RE.finditer(text):
            violations.append(f"{rel}: 个人路径 {match.group(0)!r}")
        for match in _COOKIE_FIELD_RE.finditer(text):
            if not _is_placeholder_value(match.group(2)):
                violations.append(f"{rel}: 疑似真实 Cookie 字段 {match.group(0)[:24]!r}")
        for match in _PRIVATE_TOKEN_RE.finditer(text):
            violations.append(f"{rel}: 疑似私人密钥 {match.group(0)[:16]!r}")
    assert violations == [], "发现个人硬编码/敏感信息泄露:\n" + "\n".join(violations)

    # 确认未接入 CloudSaver：插件源码与前端源码中不得出现相关实现引用
    for base in (repo_root / "plugins.v3" / "panhub", repo_root / "frontend" / "src"):
        for path in base.rglob("*"):
            if not path.is_file() or any(part in _SKIP_DIRS for part in path.parts) or path.suffix in _SKIP_SUFFIXES:
                continue
            try:
                text = path.read_text(encoding="utf-8").lower()
            except (UnicodeDecodeError, OSError):
                continue
            assert "cloudsaver" not in text, f"不应接入 CloudSaver: {path}"
