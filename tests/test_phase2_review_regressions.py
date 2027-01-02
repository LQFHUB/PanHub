# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 2 独立终审 H1-H4 / M1-M12 / L1 / L7 后端回归测试。"""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import panhub as panhub_module
from panhub import PanHub
from panhub.core.asset_store import AssetStore
from panhub.core.models import (
    AccountConfig,
    AuthSession,
    ChartsConfig,
    CloudFile,
    MediaRefreshConfig,
    NotifyConfig,
    PanHubConfig,
    ProviderCapabilities,
    TransferConfig,
    TransferResult,
)
from panhub.core.provider import ProviderError
from panhub.search.charts import (
    ChartError,
    ChartItem,
    DoubanChartClient,
    TmdbChartClient,
    filter_chart_items,
    normalize_chart_filters,
)
from panhub.search.http import SearchHttpClient, SearchHttpError, is_safe_http_url, validate_http_url
from panhub.services.chart_subscriptions import ChartSubscriptionError, ChartSubscriptionService
from panhub.services.subscriptions import SubscriptionError, SubscriptionService
from panhub.services.transfer import TransferService, TransferServiceError, _sanitize_subdir, validate_target_path


# ---------------------------------------------------------------------------
# 通用测试替身
# ---------------------------------------------------------------------------
class FakeHttp:
    def __init__(self, routes: dict[str, Any] | None = None) -> None:
        self.routes = routes or {}
        self.calls: list[dict[str, Any]] = []

    def get_text(self, url: str, *, params=None, headers=None, **kwargs) -> str:
        self.calls.append({"url": url, "params": params, "headers": headers, **kwargs})
        data = self.routes.get(url, {})
        if isinstance(data, Exception):
            raise data
        if isinstance(data, (dict, list)):
            return json.dumps(data, ensure_ascii=False)
        return str(data)

    def request_json(self, method: str, url: str, *, params=None, headers=None, **kwargs) -> Any:
        self.calls.append({"method": method, "url": url, "params": params, "headers": headers})
        data = self.routes.get(url, {})
        if isinstance(data, Exception):
            raise data
        return data


class FakeProvider:
    def __init__(self, *, fail_times: int = 0, sleep: float = 0.0, partial: bool = False) -> None:
        self.fail_times = fail_times
        self.sleep = sleep
        self.partial = partial
        self.transfer_calls: list[Any] = []
        self.preview_calls: list[Any] = []
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def capabilities(self):
        return ProviderCapabilities(transfer=True)

    def preview_share(self, session, source_url, receive_code=""):
        self.preview_calls.append((session, source_url, receive_code))
        return SimpleNamespace(
            share_code="swprev",
            title="预览",
            total_size=10,
            files=[{"file_id": "f1", "name": "a.mkv", "is_dir": False, "size_bytes": 10}],
        )

    def transfer(self, session, request: TransferRequest) -> TransferResult:
        self.transfer_calls.append(request)
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.sleep > 0:
                time.sleep(self.sleep)
            if self.fail_times > 0:
                self.fail_times -= 1
                raise ProviderError("模拟转存失败")
            if self.partial:
                return TransferResult(
                    success=False,
                    task_id="task-partial",
                    message="部分文件转存失败",
                    transferred=[CloudFile(provider="p115", file_id="ok1", parent_id="0", name="a.mkv", is_dir=False, size=1234)],
                )
            return TransferResult(
                success=True,
                task_id="task-ok",
                message="成功",
                transferred=[CloudFile(provider="p115", file_id="f1", parent_id="0", name="a.mkv", is_dir=False, size=100)],
            )
        finally:
            with self._lock:
                self.active -= 1


class FakeRegistry:
    def __init__(self, provider: FakeProvider) -> None:
        self.provider = provider

    def get_instance(self, provider_id: str, account_id: str):
        return self.provider


class MockSearchService:
    def __init__(self, items: list[dict[str, Any]] | None = None) -> None:
        self.items = list(items or [])
        self.requests: list[Any] = []

    def search(self, request):
        self.requests.append(request)
        return {"items": [dict(i) for i in self.items], "total": len(self.items)}


def _transfer_config(*, charts: Any = None, notify: Any = None, **transfer_overrides: Any) -> PanHubConfig:
    params = dict(enabled=True, default_target_path="/影视", movie_target_path="/影视/电影", tv_target_path="/影视/剧集")
    params.update(transfer_overrides)
    return PanHubConfig(
        enabled=True,
        accounts=[AccountConfig(id="acc1", provider="p115", name="离线账号", enabled=True)],
        transfer=TransferConfig(**params),
        charts=charts if charts is not None else ChartsConfig(),
        notify=notify if notify is not None else NotifyConfig(enabled=False),
    )


def _make_transfer(store: AssetStore, *, provider: FakeProvider | None = None,
                   config: Any = None) -> tuple[TransferService, FakeProvider]:
    cfg = config or _transfer_config()
    provider = provider or FakeProvider()
    service = TransferService(
        cfg,
        store,
        FakeRegistry(provider),
        session_resolver=lambda p, a: AuthSession(provider=p, account_id=a, authenticated=True),
        accounts_provider=lambda: list(cfg.accounts) if hasattr(cfg, "accounts") else list(cfg["accounts"]),
    )
    return service, provider


def _make_subscription(store: AssetStore, *, items: list[dict[str, Any]] | None = None,
                       provider: FakeProvider | None = None,
                       config: Any = None):
    cfg = config or _transfer_config()
    provider = provider or FakeProvider()
    transfer_service, provider = _make_transfer(store, provider=provider, config=cfg)
    search = MockSearchService(items)
    sub_service = SubscriptionService(cfg, store, search, transfer_service)
    return sub_service, search, provider


def _make_chart_service(store: AssetStore, *, douban_items: list[ChartItem] | None = None,
                        tmdb_items: list[ChartItem] | None = None,
                        config: Any = None):
    cfg = config or _transfer_config()

    class _ChartClient:
        def __init__(self, items):
            self.items = list(items or [])
            self.calls: list[dict[str, Any]] = []

        def catalog(self):
            return []

        def fetch(self, chart_key, *, limit=20, media_type="all", filters=None):
            self.calls.append({"chart_key": chart_key, "filters": dict(filters or {})})
            return filter_chart_items(self.items, media_type=media_type, limit=None)

    douban = _ChartClient(douban_items)
    tmdb = _ChartClient(tmdb_items)
    service = ChartSubscriptionService(cfg, store, None, douban_client=douban, tmdb_client=tmdb)
    return service, douban, tmdb


def _item(title: str, share_code: str = "sc1", **overrides: Any) -> dict[str, Any]:
    url = f"https://115.com/s/{share_code}?password=abcd"
    data = {
        "title": title,
        "resource_type": "115",
        "cloud_type": "115",
        "url": url,
        "share_url": url,
        "password": "abcd",
        "share_code": share_code,
        "size_bytes": 1024 * 1024 * 1024,
        "media_type": "movie",
        "provider": "p115",
    }
    data.update(overrides)
    return data


@pytest.fixture
def store(tmp_path: Path):
    s = AssetStore(tmp_path / "panhub-review.db")
    s.initialize()
    try:
        yield s
    finally:
        s.close()


# ---------------------------------------------------------------------------
# H1：SSRF 非规范 IPv4 与 DNS 解析
# ---------------------------------------------------------------------------
def test_h1_rejects_noncanonical_ipv4_and_mapped_ipv6():
    for url in (
        "http://2130706433/x",
        "http://0x7f000001/x",
        "http://0177.0.0.1/x",
        "http://127.1/x",
        "http://[::ffff:127.0.0.1]/x",
        "http://localhost/x",
        "http://service.local/x",
        "http://foo.internal/x",
        "http://localtest.me/x",
        "http://127.0.0.1/x",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError):
            validate_http_url(url)
        assert is_safe_http_url(url) is False


def test_h1_dns_resolution_blocks_private_and_allows_offline_fictional(monkeypatch):
    def fake_getaddrinfo(host, *args, **kwargs):
        if host == "evil-resolve.example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 0))]
        if host == "rebind.example.net":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        raise socket.gaierror("offline")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(ValueError):
        validate_http_url("https://evil-resolve.example.com/x")
    with pytest.raises(ValueError):
        validate_http_url("https://rebind.example.net/x")
    assert validate_http_url("https://pansou.example.com/api") == "https://pansou.example.com/api"
    assert validate_http_url("https://pansou.example.com/api", allow_private=True)


# ---------------------------------------------------------------------------
# H2：手动重定向逐跳校验 + 跨域剥离凭据
# ---------------------------------------------------------------------------
def test_h2_redirect_to_private_rejected():
    httpx = pytest.importorskip("httpx")
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:9099/admin"})

    client = SearchHttpClient(transport=httpx.MockTransport(handler))
    with pytest.raises(SearchHttpError):
        client.get_text("https://pansou.example.com/start")
    assert calls == ["https://pansou.example.com/start"]


def test_h2_redirect_preserves_whitelist_and_strips_auth_cookie_cross_origin():
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request):
        seen.append((str(request.url), {k.lower(): v for k, v in request.headers.items()}))
        if str(request.url).endswith("/start"):
            return httpx.Response(302, headers={"Location": "https://b.example.com/final"})
        return httpx.Response(200, json={"ok": True})

    client = SearchHttpClient(transport=httpx.MockTransport(handler))
    payload = client.get_json(
        "https://a.example.com/start",
        headers={"Authorization": "Bearer secret", "Cookie": "sid=1", "X-Keep": "yes"},
    )
    assert payload == {"ok": True}
    assert len(seen) == 2
    assert seen[0][1].get("authorization") == "Bearer secret"
    assert "authorization" not in seen[1][1]
    assert "cookie" not in seen[1][1]
    assert seen[1][1].get("x-keep") == "yes"

    def handler2(request):
        return httpx.Response(302, headers={"Location": "https://evil.example.com/x"})

    client2 = SearchHttpClient(transport=httpx.MockTransport(handler2))
    with pytest.raises(SearchHttpError):
        client2.get_text("https://movie.douban.com/start", allowed_domains=["douban.com"])


# ---------------------------------------------------------------------------
# H3：TMDB API Base 不允许私网
# ---------------------------------------------------------------------------
def test_h3_tmdb_api_base_rejects_private_address():
    cfg = _transfer_config(charts={"tmdb_api_base": "http://127.0.0.1:8080/3"})
    client = TmdbChartClient(
        cfg, http=FakeHttp(), host_settings=SimpleNamespace(TMDB_API_KEY="k"),
    )
    with pytest.raises(ChartError) as exc_info:
        client.fetch("trending")
    assert exc_info.value.code == 4504


# ---------------------------------------------------------------------------
# H4：通知 Webhook 与媒体刷新测试接口安全
# ---------------------------------------------------------------------------
def test_h4_send_notification_validates_webhook_and_disables_redirects(monkeypatch):
    posts: list[dict[str, Any]] = []
    init_kwargs: list[dict[str, Any]] = []

    class FakeClient:
        def __init__(self, **kwargs):
            init_kwargs.append(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, content=None, headers=None):
            posts.append({"url": url, "content": content, "headers": headers})

    monkeypatch.setattr(panhub_module, "httpx", SimpleNamespace(Client=FakeClient))
    instance = PanHub()
    instance._config = PanHubConfig(
        notify=NotifyConfig(enabled=True, webhook_url="file:///etc/passwd", webhook_token="tok")
    )
    instance._send_notification("t", "x")
    assert posts == []

    instance._config.notify.webhook_url = "http://127.0.0.1:9999/hook"
    instance._send_notification("t", "x")
    assert posts == []

    instance._config.notify.webhook_url = "https://notify.example.com/hook"
    instance._send_notification("t", "x")
    assert len(posts) == 1
    assert init_kwargs[-1].get("follow_redirects") is False
    assert posts[0]["headers"]["Authorization"] == "Bearer tok"


def test_h4_media_refresh_test_validates_url_and_restricts_saved_api_key(monkeypatch):
    instance = PanHub()
    instance._config = PanHubConfig(
        media_refresh=MediaRefreshConfig(
            enabled=True,
            server_type="emby",
            webhook_url="http://emby.example.com:8096",
            api_key="saved-emby-key",
        )
    )
    captured: list[urllib.request.Request] = []

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=None):
        captured.append(request)
        return _Resp()

    monkeypatch.setattr(panhub_module.urllib.request, "urlopen", fake_urlopen)

    for bad in ("file:///etc/passwd", "http://169.254.169.254/latest/meta-data", "ftp://emby.example.com/x"):
        resp = instance.api_test_media_refresh({"server_type": "emby", "webhook_url": bad})
        assert resp["code"] == 4006
        assert captured == []
    # 任意私网地址（即使 server_type=emby）不得被请求体单方面放行
    arbitrary_private = instance.api_test_media_refresh({
        "server_type": "emby", "webhook_url": "http://127.0.0.1:8096",
    })
    assert arbitrary_private["code"] == 4006
    assert captured == []

    # 与已保存 Emby 配置同源的私网地址允许访问
    original_saved_url = instance._config.media_refresh.webhook_url
    instance._config.media_refresh.webhook_url = "http://127.0.0.1:8096"
    local_emby = instance.api_test_media_refresh({
        "server_type": "emby", "webhook_url": "http://127.0.0.1:8096",
    })
    assert local_emby["code"] == 0
    assert captured
    instance._config.media_refresh.webhook_url = original_saved_url

    # 同源：自动附带已保存 api_key
    same = instance.api_test_media_refresh({
        "server_type": "emby",
        "webhook_url": "http://emby.example.com:8096",
        "api_key": "***",
    })
    assert same["code"] == 0
    assert same["data"]["token_sent"] is True
    headers = {k.lower(): v for k, v in captured[-1].header_items()}
    assert headers.get("x-emby-token") == "saved-emby-key"

    # 跨域：不得外泄已保存 api_key
    cross = instance.api_test_media_refresh({
        "server_type": "emby",
        "webhook_url": "https://evil.example.org/probe",
        "api_key": "***",
    })
    assert cross["code"] == 0
    assert cross["data"]["token_sent"] is False
    headers2 = {k.lower(): v for k, v in captured[-1].header_items()}
    assert "x-emby-token" not in headers2


# ---------------------------------------------------------------------------
# M1：min_year=0 与默认年份语义
# ---------------------------------------------------------------------------
def test_m1_min_year_zero_semantics_and_subscription_defaults(store: AssetStore):
    assert ChartsConfig(min_year=0).year_min is None
    assert ChartsConfig(min_year=2001).year_min == 2001
    assert ChartsConfig(min_year=0, year_min=0).year_min is None
    assert normalize_chart_filters({"min_year": 0}).get("year_min") is None

    cfg = _transfer_config(
        charts=ChartsConfig(enabled=True, min_rating=0.0, year_min=0, year_max=0)
    )
    service, _douban, _tmdb = _make_chart_service(store, config=cfg)
    defaults = service._filters_with_defaults({})
    assert defaults.get("year_min") is None
    assert defaults.get("year_max") is None
    stored = service._stored_filters({})
    assert stored.get("year_min") is None
    assert stored.get("year_max") is None

    cfg2 = _transfer_config(charts=ChartsConfig(enabled=True, year_min=2020, year_max=2022))
    service2, _d2, _t2 = _make_chart_service(store, config=cfg2)
    filled = service2._filters_with_defaults({})
    assert filled["year_min"] == 2020 and filled["year_max"] == 2022


# ---------------------------------------------------------------------------
# M2：配置按 section 容错 + 拒收越界配置
# ---------------------------------------------------------------------------
def test_m2_parse_config_is_section_tolerant(monkeypatch, tmp_path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    instance = PanHub()
    cfg = {
        "enabled": True,
        "accounts": [{"id": "acc1", "provider": "p115", "name": "账号", "enabled": True}],
        "gateway": {"enabled": True, "sign_secret": "secret-keep"},
        "search": {"pansou_timeout_seconds": 999, "max_results": 50},
        "charts": {"limit": 999},
        "transfer": {"max_concurrent": 2},
    }
    instance.init_plugin(cfg)
    try:
        assert [a.id for a in instance._config.accounts] == ["acc1"]
        assert instance._config.gateway.sign_secret == "secret-keep"
        # 非法 section 回退默认值，不影响其他段
        assert instance._config.search.pansou_timeout_seconds == 30
        assert instance._config.charts.limit == 20
        assert instance._config.transfer.max_concurrent == 2
    finally:
        instance.stop_service()


def test_m2_api_save_config_rejects_invalid_bounds_without_overwriting(monkeypatch, tmp_path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [{"id": "acc1", "provider": "p115", "name": "账号", "enabled": True}],
        "transfer": {"max_concurrent": 2},
        "search": {"pansou_timeout_seconds": 30},
    })
    try:
        public = instance.api_get_config()["data"]["config"]
        bad = json.loads(json.dumps(public, ensure_ascii=False))
        bad["transfer"]["max_concurrent"] = 99
        resp = instance.api_save_config({"config": bad})
        assert resp["code"] == 400
        assert instance._config.transfer.max_concurrent == 2
        assert [a.id for a in instance._config.accounts] == ["acc1"]
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# M3：创建订阅尊重 enabled=false
# ---------------------------------------------------------------------------
def test_m3_create_subscription_respects_enabled_false(store: AssetStore):
    service, _search, _provider = _make_subscription(store)
    paused = service.create({"title": "暂停订阅", "media_type": "movie", "enabled": False})
    assert paused["status"] == "paused" and paused["enabled"] is False
    # 显式 status 优先
    explicit = service.create({
        "title": "显式状态", "media_type": "movie", "year": 2024,
        "status": "active", "enabled": False,
    })
    assert explicit["status"] == "active" and explicit["enabled"] is True


# ---------------------------------------------------------------------------
# M4：失败命中允许自动重试
# ---------------------------------------------------------------------------
def test_m4_failed_hit_can_be_retried_on_next_run(store: AssetStore):
    provider = FakeProvider(fail_times=1)
    items = [_item("重试电影 2024 1080p", share_code="retry1")]
    sub_service, search, provider = _make_subscription(store, items=items, provider=provider)
    sub = sub_service.create({
        "title": "重试电影", "media_type": "movie", "year": 2024, "auto_transfer": True,
    })
    first = sub_service.run(sub["id"])
    assert first["transferred"] == 0
    assert first["status"] in {"failed", "partial"}
    hits, _ = store.list_subscription_hits(sub["id"])
    assert hits[0]["status"] == "failed"

    second = sub_service.run(sub["id"])
    assert second["transferred"] == 1
    assert second["status"] == "success"
    assert len(provider.transfer_calls) == 2
    hits2, _ = store.list_subscription_hits(sub["id"])
    assert hits2[0]["status"] == "transferred"

    # v0.9.0：默认不洗版，电影成功转存后已自动 completed，普通追更跳过
    assert sub_service.get(sub["id"])["status"] == "completed"
    skipped_run = sub_service.run(sub["id"])
    assert skipped_run["status"] == "skipped"
    third = sub_service.run(sub["id"], force=True)
    assert third["transferred"] == 0
    assert third["skipped_duplicate"] == 1


# ---------------------------------------------------------------------------
# M5：transfer enabled / max_concurrent / timeout
# ---------------------------------------------------------------------------
def test_m5_transfer_disabled_blocks_preview_execute_retry(store: AssetStore):
    cfg = _transfer_config(enabled=False)
    service, provider = _make_transfer(store, config=cfg)
    for call in (
        lambda: service.preview("https://115.com/s/swabc?password=abcd"),
        lambda: service.execute({"url": "https://115.com/s/swabc?password=abcd", "title": "x"}),
        lambda: service.retry("missing-id"),
    ):
        with pytest.raises(TransferServiceError) as exc_info:
            call()
        assert exc_info.value.code == 4205
    assert provider.preview_calls == [] and provider.transfer_calls == []


def test_m5_transfer_semaphore_limits_concurrency(store: AssetStore):
    provider = FakeProvider(sleep=0.05)
    cfg = _transfer_config(max_concurrent=1)
    service, provider = _make_transfer(store, provider=provider, config=cfg)

    def run_one(i: int):
        return service.execute({
            "url": f"https://115.com/s/swconc{i}?password=abcd",
            "title": f"并发{i}",
            "media_type": "movie",
        })

    threads = [threading.Thread(target=run_one, args=(i,)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert len(provider.transfer_calls) == 3
    assert provider.max_active == 1


def test_m5_transfer_timeout_raises_4206(store: AssetStore):
    provider = FakeProvider(sleep=0.35)
    cfg = {
        "accounts": [{"id": "acc1", "provider": "p115", "name": "账号", "enabled": True}],
        "transfer": {
            "enabled": True,
            "default_target_path": "/影视",
            "max_concurrent": 1,
            "timeout_seconds": 0.1,
        },
        "notify": {"enabled": False},
    }
    service, provider = _make_transfer(store, provider=provider, config=cfg)
    with pytest.raises(TransferServiceError) as exc_info:
        service.execute({
            "url": "https://115.com/s/swslow?password=abcd",
            "title": "慢速",
            "media_type": "movie",
        })
    assert exc_info.value.code == 4206
    assert "超时" in exc_info.value.message


# ---------------------------------------------------------------------------
# M6：部分转存失败保留已成功文件记录
# ---------------------------------------------------------------------------
def test_m6_partial_transfer_persists_successful_files(store: AssetStore):
    provider = FakeProvider(partial=True)
    service, provider = _make_transfer(store, provider=provider)
    with pytest.raises(TransferServiceError) as exc_info:
        service.execute({
            "url": "https://115.com/s/swpartial?password=abcd",
            "title": "部分失败",
            "media_type": "movie",
        })
    assert exc_info.value.code == 4206
    failed = service.history(status="failed")["items"]
    assert len(failed) == 1
    record = failed[0]
    assert record["status"] == "failed"
    assert record["file_count"] == 1
    assert record["total_size"] == 1234
    assert len(record["transferred_files"]) == 1
    assert record["transferred_files"][0]["file_id"] == "ok1"
    assert "部分" in (record["error_message"] or "")


# ---------------------------------------------------------------------------
# M7：run_one 失败返回非 0 错误码
# ---------------------------------------------------------------------------
def test_m7_run_one_failure_raises_domain_error_code(store: AssetStore):
    service, _douban, tmdb = _make_chart_service(store)

    def fail_fetch(*args, **kwargs):
        raise ChartError("TMDB 凭据未配置", code=4503)

    tmdb.fetch = fail_fetch  # type: ignore[method-assign]
    chart = service.create({
        "source": "tmdb", "chart_key": "trending", "media_type": "all", "filters": {"min_rating": 7.0},
    })
    with pytest.raises(ChartSubscriptionError) as exc_info:
        service.run_one(chart["id"])
    assert exc_info.value.code == 4503

    plugin = PanHub()
    plugin._chart_service = service
    resp = plugin.api_run_chart_subscription(chart["id"])
    assert resp["code"] == 4503


# ---------------------------------------------------------------------------
# M8：target_path 控制字符拦截
# ---------------------------------------------------------------------------
def test_m8_target_path_rejects_control_chars_and_sanitizes_subdir(store: AssetStore):
    for bad in ("/影视/\x00x", "/影视/a\nb", "/影视/a\rb", "/影视/a\tb", "/影视/../x", "/a\\b", "relative"):
        with pytest.raises(TransferServiceError) as exc_info:
            validate_target_path(bad)
        assert exc_info.value.code == 4207

    assert "\x00" not in _sanitize_subdir("坏\x00目录\n名")

    sub_service, _search, _provider = _make_subscription(store)
    with pytest.raises(SubscriptionError) as exc_info:
        sub_service.create({"title": "坏路径", "target_path": "/影视/\x00evil"})
    assert exc_info.value.code == 4301

    chart_service, _douban, _tmdb = _make_chart_service(store)
    with pytest.raises(ChartSubscriptionError) as exc_info:
        chart_service.create({
            "source": "douban", "chart_key": "movie-hot", "target_path": "/影视/\nbad",
        })
    assert exc_info.value.code == 4501


# ---------------------------------------------------------------------------
# M9：豆瓣自定义榜单 TV 解析与创建/更新 URL 校验
# ---------------------------------------------------------------------------
def test_m9_custom_douban_tv_and_url_validation(store: AssetStore):
    payload = {"subjects": [{"id": "1", "title": "自定义剧集", "rate": "8.0"}]}
    cfg = _transfer_config(charts=ChartsConfig(enabled=True, douban_mode="search_subjects"))
    fake = FakeHttp({"https://movie.douban.com/j/search_subjects": payload})
    client = DoubanChartClient(cfg, http=fake)
    items = client.fetch("custom", media_type="tv", filters={"tag": "高分"})
    assert [i.title for i in items] == ["自定义剧集"]
    assert items[0].media_type == "tv"

    service, _douban, _tmdb = _make_chart_service(store, config=cfg)
    service.douban = DoubanChartClient(cfg, http=fake)
    for bad_url in ("http://127.0.0.1/custom.json", "file:///etc/passwd", "https://evil.example.org/custom.json"):
        with pytest.raises(ChartSubscriptionError) as exc_info:
            service.create({
                "source": "douban",
                "chart_key": "custom",
                "media_type": "movie",
                "filters": {"custom_url": bad_url},
            })
        assert exc_info.value.code == 4502

    created = service.create({
        "source": "douban", "chart_key": "custom", "media_type": "tv", "filters": {"tag": "高分"},
    })
    with pytest.raises(ChartSubscriptionError) as exc_info:
        service.update(created["id"], {"filters": {"custom_url": "http://127.0.0.1/x"}})
    assert exc_info.value.code == 4502


# ---------------------------------------------------------------------------
# M10：TMDB genre_ids / vote_count_gte 后置过滤与 sort_by
# ---------------------------------------------------------------------------
def test_m10_genre_vote_count_filters_and_sort_by_discover_only():
    items = [
        ChartItem(source="tmdb", chart_key="movie-popular", media_type="movie", title="科幻",
                  year=2024, rating=8.0, vote_count=1000, genre_ids=[878, 28]),
        ChartItem(source="tmdb", chart_key="movie-popular", media_type="movie", title="爱情",
                  year=2024, rating=8.0, vote_count=100, genre_ids=[10749]),
    ]
    assert items[0].to_dict()["genre_ids"] == [878, 28]
    matched = filter_chart_items(items, genre_ids=[878], vote_count_gte=500, min_rating=0)
    assert [i.title for i in matched] == ["科幻"]
    assert filter_chart_items(items, genre_ids=[999], min_rating=0) == []
    assert [i.title for i in filter_chart_items(items, vote_count_gte=50, min_rating=0)] == ["科幻", "爱情"]

    payload = {
        "results": [
            {"id": 1, "media_type": "movie", "title": "科幻高分", "release_date": "2024-01-01",
             "vote_average": 8.0, "vote_count": 1000, "genre_ids": [878, 28]},
            {"id": 2, "media_type": "movie", "title": "科幻小众", "release_date": "2024-01-01",
             "vote_average": 8.0, "vote_count": 10, "genre_ids": [878]},
            {"id": 3, "media_type": "movie", "title": "爱情高分", "release_date": "2024-01-01",
             "vote_average": 8.0, "vote_count": 1000, "genre_ids": [10749]},
        ]
    }
    cfg = _transfer_config(charts=ChartsConfig(enabled=True))
    fake = FakeHttp({"https://api.themoviedb.org/3/movie/popular": payload})
    tmdb = TmdbChartClient(cfg, http=fake, host_settings=SimpleNamespace(TMDB_API_KEY="k"))
    result = tmdb.fetch(
        "movie-popular", limit=10,
        filters={"sort_by": "vote_average.desc", "genre_ids": [878], "vote_count_gte": 500},
    )
    assert [i.title for i in result] == ["科幻高分"]
    call = fake.calls[-1]
    assert "sort_by" not in call["params"]
    assert "with_genres" not in call["params"]

    discover_params = tmdb._build_params(
        {"media_type": "movie"}, "/discover/movie",
        {"sort_by": "vote_average.desc", "genre_ids": [878], "vote_count_gte": 500},
    )
    assert discover_params["sort_by"] == "vote_average.desc"
    assert discover_params["with_genres"] == "878"
    assert discover_params["vote_count.gte"] == 500


# ---------------------------------------------------------------------------
# M12：/charts/sync 外层异常合成日志，汇总自洽
# ---------------------------------------------------------------------------
def test_m12_sync_summary_consistent_on_outer_exception(store: AssetStore):
    service, _douban, _tmdb = _make_chart_service(store)
    c1 = service.create({"source": "douban", "chart_key": "movie-hot", "media_type": "movie"})
    c2 = service.create({"source": "douban", "chart_key": "tv-hot", "media_type": "tv"})

    def boom(*args, **kwargs):
        raise RuntimeError("存储异常")

    service._execute_chart = boom  # type: ignore[method-assign]
    result = service.sync(ids=[c1["id"], c2["id"]])
    summary = result["summary"]
    assert summary["total"] == 2
    assert summary["failed"] == 2
    assert summary["success"] == 0 and summary["partial"] == 0
    assert summary["total"] == summary["success"] + summary["partial"] + summary["failed"]
    assert len(result["logs"]) == 2
    assert all(log["status"] == "failed" and "存储异常" in log["error_message"] for log in result["logs"])


# ---------------------------------------------------------------------------
# L1：_public_config 异常回退不泄露凭据
# ---------------------------------------------------------------------------
def test_l1_public_config_fallback_does_not_leak_secrets(monkeypatch):
    instance = PanHub()
    real_cfg = PanHubConfig(
        accounts=[AccountConfig(id="acc1", provider="p115", name="账号",
                                auth={"cookie": "real-cookie-value"})],
        gateway={"sign_secret": "real-sign-secret-value"},
        notify=NotifyConfig(webhook_url="https://notify.example.com/hook",
                            webhook_token="real-notify-token-value"),
        search={"pansou_password": "real-pansou-password"},
    )
    def fail_public_dict(_self):
        raise RuntimeError("boom")

    monkeypatch.setattr(PanHubConfig, "public_dict", fail_public_dict)
    instance._config = real_cfg
    result = instance._public_config()
    serialized = json.dumps(result, ensure_ascii=False)
    for secret in (
        "real-cookie-value", "real-sign-secret-value",
        "real-notify-token-value", "real-pansou-password",
    ):
        assert secret not in serialized
    assert "accounts" in result and "search" in result


# ---------------------------------------------------------------------------
# L7：has_asset_matching LIKE 通配符转义
# ---------------------------------------------------------------------------
def test_l7_has_asset_matching_escapes_like_wildcards(store: AssetStore):
    store.upsert_asset({
        "provider": "p115",
        "account_id": "acc1",
        "file_id": "a1",
        "name": "普通电影.2024.mkv",
        "file_name": "普通电影.2024.mkv",
        "is_dir": False,
    })
    assert store.has_asset_matching("%") is False
    assert store.has_asset_matching("_") is False

    store.upsert_asset({
        "provider": "p115",
        "account_id": "acc1",
        "file_id": "a2",
        "name": "100%电影.mkv",
        "file_name": "100%电影.mkv",
        "is_dir": False,
    })
    assert store.has_asset_matching("100%电影") is True
    assert store.has_asset_matching("100X电影") is False
