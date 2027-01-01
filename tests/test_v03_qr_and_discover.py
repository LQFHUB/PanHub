# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub v0.3.0：115 扫码协议、豆瓣/TMDB 发现与海报代理安全离线测试。"""
from __future__ import annotations

import socket
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest

from panhub import PanHub
from panhub.providers.p115 import (
    P115QRLoginManager,
    normalize_client_type,
)
from panhub.providers.p115.auth import QR_CLIENT_TYPES
from panhub.search.discover import (
    DiscoverError,
    DiscoverService,
    PosterProxyError,
    SETUP_HINT_TMDB,
    fetch_poster_image,
    get_discover_meta,
    resolve_tmdb_settings,
    validate_poster_url,
)
from panhub.services.chart_subscriptions import ChartSubscriptionService


class FakeResponse:
    def __init__(self, payload: Any = None, *, status_code: int = 200,
                 headers: dict[str, str] | None = None, content: bytes | str = b"") -> None:
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}
        if isinstance(content, str):
            content = content.encode("utf-8")
        self.content = content

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class QRHttp:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.status_queue: list[Any] = []
        self.login_cookie: dict[str, str] = {
            "UID": "100000001",
            "CID": "cid-qr-001",
            "SEID": "seid-qr-002",
            "KID": "kid-qr-003",
        }
        self.token_counter = 0

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        if url.endswith("/api/1.0/web/1.0/token"):
            self.token_counter += 1
            data = {
                "uid": f"uid-{self.token_counter}",
                "time": "1798640000",
                "sign": f"sign-{self.token_counter}",
                "qrcode": "",
            }
            return FakeResponse({"state": 1, "code": 0, "data": data})
        if url.startswith("https://qrcodeapi.115.com/get/status/"):
            item = self.status_queue.pop(0) if self.status_queue else {"state": 1, "code": 0, "data": {}}
            if isinstance(item, Exception):
                raise item
            return FakeResponse(item)
        if "passportapi.115.com/app/1.0/" in url:
            return FakeResponse({"state": 1, "code": 0, "data": {"cookie": self.login_cookie}})
        raise AssertionError(f"unexpected URL: {url}")


def _base_config() -> dict[str, Any]:
    return {
        "enabled": True,
        "accounts": [{
            "id": "acc1",
            "provider": "p115",
            "name": "离线账号",
            "enabled": True,
            "auth": {"type": "cookie", "cookie": "UID=100000001; CID=cid-offline; SEID=seid-offline", "user_agent": ""},
            "checkin": {"enabled": False, "cron": "10 8 * * *"},
        }],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "gateway": {"enabled": True, "public_base_url": "https://media.offline.test"},
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {"enabled": False, "debounce_seconds": 0},
        "search": {"pansou_enabled": False, "tg_enabled": False},
        "transfer": {"enabled": True, "default_target_path": "/电影", "skip_existing": True, "auto_strm_sync": False},
        "subscriptions": {"enabled": True, "cron": "0 * * * *", "sources": ["pansou"], "cloud_types": ["115"]},
        "charts": {"enabled": True, "cron": "0 8 * * *"},
        "notify": {"enabled": True, "mtype": "Plugin", "webhook_url": "", "webhook_token": ""},
    }


def _make_plugin(monkeypatch, tmp_path: Path, cfg: dict[str, Any] | None = None) -> PanHub:
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    instance = PanHub()
    instance.init_plugin(cfg if cfg is not None else _base_config())
    return instance


# ---------------------------------------------------------------------------
# 1. 115 扫码协议
# ---------------------------------------------------------------------------
def test_qr_client_type_enum_and_normalization():
    assert set(QR_CLIENT_TYPES) == {
        "alipaymini", "wechatmini", "115android", "115ios", "115ipad",
        "web", "tv", "os_windows", "os_mac", "os_linux", "harmony",
    }
    assert normalize_client_type(None) == "alipaymini"
    assert normalize_client_type("wechatmini") == "wechatmini"
    assert normalize_client_type("  TV ") == "tv"
    assert normalize_client_type("not-a-client") == "alipaymini"


def test_qr_http_full_state_machine_and_cookie_exchange():
    now = [1000.0]
    http = QRHttp()
    manager = P115QRLoginManager(
        http_client=http, clock=lambda: now[0], ttl_seconds=300,
    )
    session = manager.generate_qr(account_id="acc1", client_type="wechatmini")
    assert session.status == "pending"
    assert session.qr_content == "https://115.com/scan/dg-uid-1"
    assert isinstance(session.qr_image_base64, str)
    assert session.expires_at == 1300
    meta = manager.session_meta(session.session_id)
    assert meta["uid"] == "uid-1"
    assert meta["time"] == "1798640000"
    assert meta["sign"] == "sign-1"
    assert meta["client_type"] == "wechatmini"
    token_call = http.calls[0]
    assert token_call["method"] == "GET"
    assert token_call["url"] == "https://qrcodeapi.115.com/api/1.0/web/1.0/token"
    headers = token_call["headers"]
    assert "Mozilla/5.0" in headers["User-Agent"]

    # 非法 client_type 回退 alipaymini，显式 qrcode 优先
    s_bad = manager.generate_qr(client_type="bad-client")
    assert manager.session_meta(s_bad.session_id)["client_type"] == "alipaymini"

    # 长轮询超时 / 空 data / status 0 都返回等待，不报错
    http.status_queue.append(TimeoutError("read timeout"))
    assert manager.poll_qr(session.session_id).status == "pending"
    http.status_queue.append({"state": 1, "code": 0, "data": {}})
    assert manager.poll_qr(session.session_id).status == "pending"
    http.status_queue.append({"state": 1, "code": 0, "data": {"status": 0}})
    assert manager.poll_qr(session.session_id).status == "pending"

    # status=1 已扫码
    http.status_queue.append({"state": 1, "code": 0, "data": {"status": 1}})
    scanned = manager.poll_qr(session.session_id)
    assert scanned.status == "scanned"
    assert "已扫码" in (scanned.message or "")

    # status=2 确认后调用 passportapi 换 Cookie 并强制校验 UID/CID/SEID
    http.status_queue.append({"state": 1, "code": 0, "data": {"status": 2}})
    confirmed = manager.poll_qr(session.session_id)
    assert confirmed.status == "confirmed"
    assert confirmed.credential is not None
    cookie = confirmed.credential.cookie
    assert "UID=100000001" in cookie
    assert "CID=cid-qr-001" in cookie
    assert "SEID=seid-qr-002" in cookie
    assert "KID=kid-qr-003" in cookie
    login_calls = [c for c in http.calls if "passportapi.115.com" in c["url"]]
    assert len(login_calls) == 1
    login_call = login_calls[0]
    assert login_call["method"] == "POST"
    assert login_call["url"] == "https://passportapi.115.com/app/1.0/wechatmini/1.0/login/qrcode"
    assert login_call["data"] == {"account": "uid-1", "app": "wechatmini"}
    # 终态不再请求上游
    before = len(http.calls)
    assert manager.poll_qr(session.session_id).status == "confirmed"
    assert len(http.calls) == before

    # -1 过期 / -2 取消
    s_exp = manager.generate_qr()
    http.status_queue.append({"state": 1, "code": 0, "data": {"status": -1}})
    assert manager.poll_qr(s_exp.session_id).status == "expired"
    s_cancel = manager.generate_qr()
    http.status_queue.append({"state": 1, "code": 0, "data": {"status": -2}})
    assert manager.poll_qr(s_cancel.session_id).status == "canceled"


def test_qr_login_cookie_missing_required_field_fails():
    http = QRHttp()
    http.login_cookie = {"UID": "100", "SEID": "s"}
    manager = P115QRLoginManager(http_client=http)
    session = manager.generate_qr()
    http.status_queue.append({"state": 1, "code": 0, "data": {"status": 2}})
    result = manager.poll_qr(session.session_id)
    assert result.status == "failed"
    assert "CID" in (result.message or "")


def test_plugin_qr_api_uses_real_manager_and_persists_bound_account(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        http = QRHttp()
        instance._qr_manager = P115QRLoginManager(http_client=http)
        instance._qr_context = {}
        generated = instance.api_generate_qr({
            "account_id": "acc1", "name": "扫码主账号", "client_type": "115android",
        })
        assert generated["code"] == 0
        data = generated["data"]
        assert data["provider"] == "115"
        assert data["status"] == "waiting"
        assert data["client_type"] == "115android"
        assert data["uid"] == "uid-1"
        assert data["qr_content"] == "https://115.com/scan/dg-uid-1"
        assert data["expires_in"] > 0
        assert data["message"]

        # 客户端轮询等待
        assert instance.api_poll_qr(data["session_id"])["data"]["status"] == "waiting"
        http.status_queue.append({"state": 1, "code": 0, "data": {"status": 2}})
        confirmed = instance.api_poll_qr(data["session_id"])
        assert confirmed["code"] == 0
        poll_data = confirmed["data"]
        assert poll_data["status"] == "confirmed"
        assert poll_data["account_id"] == "acc1"
        assert poll_data["account_name"] == "扫码主账号"
        assert poll_data["user_id"] == "100000001"
        assert poll_data["client_type"] == "115android"

        account = instance._find_account("acc1")
        assert account is not None
        assert "CID=cid-qr-001" in account.auth.cookie
        public = instance.api_list_accounts()["data"]["accounts"][0]
        assert "cid-qr-001" not in str(public)
        assert public["auth_status"] == "valid"
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 2. 豆瓣 / TMDB 发现
# ---------------------------------------------------------------------------
class DiscoverHttp:
    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = routes
        self.calls: list[dict[str, Any]] = []

    def get_json(self, url: str, *, params: Any = None, headers: Any = None,
                 allowed_domains: Any = None, **kwargs: Any) -> Any:
        self.calls.append({
            "url": url, "params": dict(params or {}), "headers": dict(headers or {}),
            "allowed_domains": allowed_domains,
        })
        for key, value in self.routes.items():
            if key in url:
                if isinstance(value, Exception):
                    raise value
                if callable(value):
                    return value(params)
                return value
        raise RuntimeError(f"unexpected url: {url}")


def _douban_payload() -> dict[str, Any]:
    return {"data": [
        {
            "id": "1292052", "title": "测试科幻片", "rate": "9.1",
            "cover": "https://img3.doubanio.com/view/photo/s_ratio_poster/public/p1.jpg",
            "url": "https://movie.douban.com/subject/1292052/",
            "directors": ["导演甲"], "casts": ["演员乙"],
        },
        {
            "id": "1292053", "title": "第二部影片", "rate": "8.3",
            "cover": "", "url": "",
            "directors": [], "casts": [],
        },
    ]}


def test_douban_multidimensional_params_tv_and_cache():
    http = DiscoverHttp({"/j/new_search_subjects": _douban_payload()})
    service = DiscoverService(_base_config(), http=http, host_settings=None, clock=lambda: 100.0)

    result = service.query(
        source="douban", media_type="movie", region="US", year="2024",
        year_min=None, year_max=None, min_rating=8.0, genre="科幻",
        sort="rating", page=2, page_size=20,
    )
    assert result["source"] == "douban"
    assert result["configured"] is True
    assert result["setup_hint"] == ""
    assert result["page"] == 2 and result["page_size"] == 20
    assert result["has_more"] is False
    params = http.calls[0]["params"]
    assert params["tags"] == "电影"
    assert params["genres"] == "科幻"
    assert params["countries"] == "美国"
    assert params["year_range"] == "2024,2024"
    assert params["range"] == "8,10"
    assert params["sort"] == "S"
    assert params["start"] == 20 and params["limit"] == 20
    assert "movie.douban.com" in http.calls[0]["url"]
    assert http.calls[0]["headers"]["Referer"] == "https://movie.douban.com/"

    item = result["items"][0]
    assert item["id"] == "1292052"
    assert item["source"] == "douban"
    assert item["media_type"] == "movie"
    assert item["title"] == "测试科幻片"
    assert item["rating"] == 9.1
    assert item["douban_id"] == "1292052"
    assert item["tmdb_id"] == ""
    assert item["region"] == "US" and item["region_label"] == "美国"
    expected_proxy = "/api/v1/plugin/PanHub/poster-proxy?url=" + quote(item["poster_url"], safe="")
    assert item["poster_proxy_url"] == expected_proxy
    assert item["overview"].startswith("导演: 导演甲")
    assert item["external_url"].endswith("/1292052/")
    assert item["subscribed"] is False
    assert result["items"][1]["external_url"] == "https://movie.douban.com/subject/1292053/"

    # 相同条件命中 TTL 缓存，不再请求上游
    calls_before = len(http.calls)
    cached = service.query(
        source="douban", media_type="movie", region="US", year="2024",
        min_rating=8.0, genre="科幻", sort="rating", page=2, page_size=20,
    )
    assert cached["items"][0]["title"] == "测试科幻片"
    assert len(http.calls) == calls_before

    # 剧集 + 年代区间映射
    service.query(
        source="douban", media_type="tv", region="CN", year="2010s",
        sort="hot", page=1, page_size=10,
    )
    tv_params = http.calls[-1]["params"]
    assert tv_params["tags"] == "电视剧"
    assert tv_params["year_range"] == "2010,2019"
    assert tv_params["countries"] == "中国大陆"
    assert tv_params["sort"] == "U"
    assert "range" not in tv_params

    service.query(source="douban", media_type="tv", year="2000s")
    assert http.calls[-1]["params"]["year_range"] == "2000,2009"
    service.query(source="douban", media_type="tv", year="1990s")
    assert http.calls[-1]["params"]["year_range"] == "1990,1999"
    service.query(source="douban", media_type="tv", year="earlier")
    assert http.calls[-1]["params"]["year_range"] == "1900,1989"
    service.query(source="douban", media_type="tv", year="2024", year_min=2021, year_max=2023)
    assert http.calls[-1]["params"]["year_range"] == "2021,2023"


def test_douban_fallback_rexxar_on_primary_failure():
    rexxar_payload = {
        "total": 100,
        "items": [
            {
                "id": "777", "title": "降级剧集", "type": "tv", "item_type": "tv",
                "card": "subject", "year": "2023",
                "rating": {"value": 8.6},
                "pic": {"large": "https://img1.doubanio.com/view/photo/l/public/p2.jpg"},
                "tags": ["剧情", "悬疑"], "card_subtitle": "2023 / 中国大陆",
                "uri": "douban://douban.com/movie/777",
                "episodes_info": "全12集",
            },
            {"id": "888", "title": "片单聚合", "type": "playlist", "card": "playlist"},
        ],
    }
    http = DiscoverHttp({
        "/j/new_search_subjects": RuntimeError("rate limited"),
        "/recommend": rexxar_payload,
    })
    service = DiscoverService(_base_config(), http=http, host_settings=None)
    result = service.query(
        source="douban", media_type="tv", min_rating=8.0, sort="rating",
        page=1, page_size=20,
    )
    assert result["configured"] is True
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["title"] == "降级剧集"
    assert item["media_type"] == "tv"
    assert item["year"] == 2023
    assert item["rating"] == 8.6
    assert item["douban_id"] == "777"
    assert item["poster_proxy_url"].startswith("/api/v1/plugin/PanHub/poster-proxy?url=")
    assert item["genres"] == ["剧情", "悬疑"]
    assert result["setup_hint"] == ""
    rexxar_call = [c for c in http.calls if "/recommend" in c["url"]][0]
    assert rexxar_call["url"].endswith("/tv/recommend")
    assert rexxar_call["params"]["tags"] == "全部"
    assert rexxar_call["params"]["score_range"] == "8,10"
    assert rexxar_call["params"]["sort"] == "S"


def _tmdb_payload() -> dict[str, Any]:
    return {
        "page": 1, "total_pages": 3, "total_results": 55,
        "results": [{
            "id": 603, "title": "黑客帝国", "original_title": "The Matrix",
            "release_date": "1999-03-30", "vote_average": 8.2,
            "poster_path": "/matrix.jpg", "genre_ids": [28, 878],
            "origin_country": ["US"], "overview": "矩阵故事",
        }],
    }


def test_tmdb_multidim_mapping_movie_and_tv_auth_headers():
    cfg = _base_config()
    # 历史插件 tmdb_api_key 字段可加载但不再生效，统一复用 MoviePilot 宿主配置
    cfg["charts"].update({"tmdb_api_key": "legacy-ignored-key"})
    host = SimpleNamespace(TMDB_API_KEY="dummy-tmdb-key")
    http = DiscoverHttp({"/discover/movie": _tmdb_payload(), "/discover/tv": _tmdb_payload()})
    service = DiscoverService(cfg, http=http, host_settings=host)

    movie = service.query(
        source="tmdb", media_type="movie", region="EU", year="2020",
        year_min=2020, year_max=2024, min_rating=8.0, genre="科幻",
        sort="rating", page=1, page_size=20,
    )
    assert movie["configured"] is True
    assert movie["source"] == "tmdb"
    assert movie["total"] == 55 and movie["has_more"] is True
    call = http.calls[0]
    assert call["url"] == "https://api.themoviedb.org/3/discover/movie"
    params = call["params"]
    assert params["sort_by"] == "vote_average.desc"
    assert params["with_origin_country"] == "GB,FR,DE,IT,ES"
    assert params["with_genres"] == 878
    assert params["primary_release_date.gte"] == "2020-01-01"
    assert params["primary_release_date.lte"] == "2024-12-31"
    assert params["vote_average.gte"] == 8.0
    assert params["vote_count.gte"] == 50
    assert params["api_key"] == "dummy-tmdb-key"
    item = movie["items"][0]
    assert item["source"] == "tmdb"
    assert item["tmdb_id"] == "603" and item["douban_id"] == ""
    assert item["title"] == "黑客帝国"
    assert item["original_title"] == "The Matrix"
    assert item["year"] == 1999
    assert item["rating"] == 8.2
    assert item["poster_url"] == "https://image.tmdb.org/t/p/w500/matrix.jpg"
    assert item["poster_proxy_url"] == "/api/v1/plugin/PanHub/poster-proxy?url=" + quote(item["poster_url"], safe="")
    assert item["region"] == "US" and item["region_label"] == "美国"
    assert "动作" in item["genres"] and "科幻" in item["genres"]
    assert item["external_url"] == "https://www.themoviedb.org/movie/603"
    assert item["subscribed"] is False

    service.query(
        source="tmdb", media_type="tv", region="KR", year="2025",
        genre="动作", sort="latest", page=2, page_size=20,
    )
    tv_call = http.calls[-1]
    assert tv_call["url"] == "https://api.themoviedb.org/3/discover/tv"
    tv_params = tv_call["params"]
    assert tv_params["sort_by"] == "first_air_date.desc"
    assert tv_params["with_genres"] == 10759
    assert tv_params["with_origin_country"] == "KR"
    assert tv_params["first_air_date.gte"] == "2025-01-01"
    assert tv_params["first_air_date.lte"] == "2025-12-31"
    assert "primary_release_date.gte" not in tv_params
    assert tv_params["page"] == 2


def test_tmdb_bearer_token_and_meta_host_reuse_and_graceful_no_key():
    # 无任何 key：meta 与 query 优雅引导
    meta = get_discover_meta(_base_config(), host_settings=None)
    assert meta["tmdb_configured"] is False
    assert meta["tmdb_source"] == "none"
    assert meta["tmdb_host_status"] == {
        "configured": False,
        "source": "moviepilot",
        "message": "未在 MoviePilot 系统设置中配置",
    }
    for key in ("sources", "media_types", "sorts", "regions", "years", "ratings", "genres"):
        assert key in meta
    assert meta["sources"] == [
        {"value": "douban", "label": "豆瓣"}, {"value": "tmdb", "label": "TMDB"},
    ]
    assert [g["value"] for g in meta["genres"]["movie"]][:4] == ["all", "剧情", "喜剧", "动作"]
    assert any(g["value"] == "综艺" for g in meta["genres"]["tv"])

    service = DiscoverService(_base_config(), http=DiscoverHttp({}), host_settings=None)
    no_key = service.query(source="tmdb", media_type="movie")
    assert no_key["configured"] is False
    assert no_key["items"] == []
    assert no_key["setup_hint"] == SETUP_HINT_TMDB

    # 复用宿主 settings 的 TMDB_API_KEY / DOMAIN / IMAGE_DOMAIN / PROXY
    host = SimpleNamespace(
        TMDB_API_KEY="host-dummy-key",
        TMDB_API_DOMAIN="api.tmdb.mock",
        TMDB_IMAGE_DOMAIN="img.tmdb.mock",
        PROXY="http://proxy.mock:8080",
    )
    cfg = _base_config()
    meta_host = get_discover_meta(cfg, host_settings=host)
    assert meta_host["tmdb_configured"] is True
    assert meta_host["tmdb_source"] == "moviepilot"
    assert meta_host["tmdb_host_status"] == {
        "configured": True,
        "source": "moviepilot",
        "message": "已就绪",
    }
    resolved = resolve_tmdb_settings(cfg, host_settings=host)
    assert resolved["api_key"] == "host-dummy-key"
    assert resolved["api_base"] == "https://api.tmdb.mock/3"
    assert resolved["image_base"] == "https://img.tmdb.mock/t/p/w500"
    assert resolved["proxy"] == "http://proxy.mock:8080"

    http = DiscoverHttp({"/discover/movie": _tmdb_payload()})
    service_host = DiscoverService(cfg, http=http, host_settings=host)
    result = service_host.query(source="tmdb", media_type="movie")
    assert result["configured"] is True
    assert http.calls[0]["url"] == "https://api.tmdb.mock/3/discover/movie"
    assert http.calls[0]["params"]["api_key"] == "host-dummy-key"
    assert result["items"][0]["poster_url"].startswith("https://img.tmdb.mock/t/p/w500/")

    # 历史插件单独配置的 tmdb key / bearer token 不再生效，也不再作为插件配置暴露
    cfg_plugin = _base_config()
    cfg_plugin["charts"].update({
        "tmdb_api_key": "legacy-plugin-key",
        "tmdb_bearer_token": "dummy-bearer-token",
    })
    # 宿主未配置时，旧插件字段不能启动 TMDB，并返回友好中文提示
    meta_legacy = get_discover_meta(cfg_plugin, host_settings=None)
    assert meta_legacy["tmdb_configured"] is False
    assert meta_legacy["tmdb_source"] == "none"
    assert "MoviePilot 系统设置" in meta_legacy["tmdb_host_status"]["message"]
    # 宿主已配置时始终使用宿主 TMDB_API_KEY
    meta_plugin = get_discover_meta(cfg_plugin, host_settings=host)
    assert meta_plugin["tmdb_source"] == "moviepilot"
    http2 = DiscoverHttp({"/discover/movie": _tmdb_payload()})
    DiscoverService(cfg_plugin, http=http2, host_settings=host).query(
        source="tmdb", media_type="movie",
    )
    assert "Authorization" not in http2.calls[0]["headers"]
    assert http2.calls[0]["params"]["api_key"] == "host-dummy-key"


def test_discover_cancellation_requires_unambiguous_subscription_identity():
    rows = [
        {"id": "movie", "title": "同名", "media_type": "movie", "year": 2026, "douban_id": "10"},
        {"id": "series", "title": "同名", "media_type": "tv", "year": 2026, "tmdb_id": 11},
        {"id": "ambiguous-one", "title": "多订阅", "media_type": "movie", "year": 2025},
        {"id": "ambiguous-two", "title": "多订阅", "media_type": "movie", "year": 2025},
    ]
    items = [
        {"title": "同名", "media_type": "movie", "year": 2024},
        {"title": "同名", "media_type": "movie", "douban_id": "99"},
        {"title": "同名", "media_type": "movie"},
        {"title": "同名", "media_type": "movie", "douban_id": "10"},
        {"title": "同名", "media_type": "tv", "year": 2026},
        {"title": "多订阅", "media_type": "movie", "year": 2025},
    ]
    plugin = PanHub()
    plugin._store = SimpleNamespace(list_subscriptions=lambda **_: (rows, len(rows)))
    plugin._mark_subscribed(items)
    assert [(item["subscribed"], item["subscription_id"]) for item in items] == [
        (False, None), (False, None), (True, None), (True, "movie"), (True, "series"), (True, None),
    ]


def test_plugin_discover_subscribed_marking_and_discover_custom_subscription(
    monkeypatch, tmp_path,
):
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        http = DiscoverHttp({"/j/new_search_subjects": _douban_payload()})
        discover = DiscoverService(instance._config, http=http, host_settings=None)
        instance._discover_service = discover
        instance._chart_service.discover = discover

        # 已存在独立追更订阅（按 douban_id 匹配）
        created = instance._subscription_service.create({
            "title": "测试科幻片", "media_type": "movie", "year": 2024,
            "douban_id": "1292052", "provider": "p115",
        })
        assert created["id"]

        res = instance.api_discover(
            source="douban", media_type="movie", region="US", year="2024",
            min_rating=0, genre="all", sort="rating", page=1, page_size=20,
        )
        assert res["code"] == 0
        items = res["data"]["items"]
        assert items[0]["douban_id"] == "1292052" and items[0]["subscribed"] is True
        assert items[0]["subscription_id"] == created["id"]
        assert items[1]["douban_id"] == "1292053" and items[1]["subscribed"] is False
        assert items[1]["subscription_id"] is None

        meta = instance.api_discover_meta()
        assert meta["code"] == 0 and meta["data"]["tmdb_configured"] is False

        # 一键保存当前筛选为自动榜单订阅（chart_id=discover_custom）
        saved = instance.api_create_chart_subscription({
            "name": "高分科幻自动榜单", "source": "douban",
            "chart_id": "discover_custom", "media_type": "movie",
            "enabled": True,
            "filters": {
                "region": "US", "year": "2024", "min_rating": 8,
                "genre": "科幻", "sort": "rating",
            },
            "auto_subscribe": True, "auto_transfer": False,
        })
        assert saved["code"] == 0
        sub_rule = saved["data"]["subscription"]
        assert sub_rule["chart_key"] == "discover_custom"
        assert sub_rule["filters"]["region"] == "US"
        chart_id = sub_rule["id"]

        listed = instance.api_list_chart_subscriptions()
        assert any(item["id"] == chart_id for item in listed["data"]["items"])

        # 同步该规则：直接调用 discover 拉取条目并创建独立追更订阅
        sync = instance.api_sync_charts({"ids": [chart_id], "run_after_sync": False})
        assert sync["code"] == 0
        summary = sync["data"]["summary"]
        assert summary["total"] == 1
        assert summary["failed"] == 0
        # 1292052 已存在，1292053 应该被创建
        assert summary["subscriptions_created"] == 1
        target_log = [c for c in http.calls if "/j/new_search_subjects" in c["url"]][-1]
        assert target_log["params"]["genres"] == "科幻"
        assert target_log["params"]["countries"] == "美国"
        assert target_log["params"]["year_range"] == "2024,2024"
        assert target_log["params"]["range"] == "8,10"
        assert target_log["params"]["sort"] == "S"
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 3. 海报代理安全
# ---------------------------------------------------------------------------
class PosterHttp:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, **kwargs: Any) -> Any:
        self.calls.append({"url": url, **kwargs})
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def test_poster_proxy_allows_whitelisted_hosts_with_referer_and_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "panhub.search.discover.socket.getaddrinfo",
        lambda host, port, *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )
    response = FakeResponse(
        headers={"Content-Type": "image/jpeg; charset=binary", "Content-Length": "4"},
        content=b"\xff\xd8\xff\xd9",
    )
    http = PosterHttp(response)
    body, content_type = fetch_poster_image(
        "https://img1.doubanio.com/view/photo/s_ratio_poster/public/p1.jpg",
        http_client=http,
        host_settings=None,
    )
    assert body == b"\xff\xd8\xff\xd9"
    assert content_type == "image/jpeg"
    headers = http.calls[0]["headers"]
    assert headers["Referer"] == "https://movie.douban.com/"
    assert "Mozilla/5.0" in headers["User-Agent"]
    assert http.calls[0]["follow_redirects"] is False

    tmdb_http = PosterHttp(FakeResponse(headers={"Content-Type": "image/png"}, content=b"png"))
    body2, ct2 = fetch_poster_image(
        "https://image.tmdb.org/t/p/w500/a.png", http_client=tmdb_http, host_settings=None,
    )
    assert body2 == b"png" and ct2 == "image/png"
    assert "Referer" not in tmdb_http.calls[0]["headers"]

    # 宿主 TMDB_IMAGE_DOMAIN 精确域名同样放行
    host = SimpleNamespace(TMDB_IMAGE_DOMAIN="img.custom.mock")
    custom_http = PosterHttp(FakeResponse(headers={"Content-Type": "image/webp"}, content=b"webp"))
    body3, ct3 = fetch_poster_image(
        "https://img.custom.mock/poster.webp", http_client=custom_http, host_settings=host,
    )
    assert body3 == b"webp" and ct3 == "image/webp"

    # 插件路由返回图片响应与 Cache-Control
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        import panhub as panhub_module
        monkeypatch.setattr(
            panhub_module, "fetch_poster_image",
            lambda url, config=None: (b"imagebytes", "image/png"),
        )
        response_obj = instance.api_poster_proxy("https://image.tmdb.org/t/p/w500/a.png")
        if hasattr(response_obj, "body"):
            assert bytes(response_obj.body) == b"imagebytes"
            assert response_obj.media_type == "image/png"
            assert response_obj.headers.get("cache-control") == "public, max-age=86400" or \
                response_obj.headers.get("Cache-Control") == "public, max-age=86400"
        else:
            assert response_obj["code"] == 0
            assert response_obj["data"]["content"] == b"imagebytes"
    finally:
        instance.stop_service()


def test_poster_proxy_rejects_bad_scheme_domains_ssrf_redirect_type_size(monkeypatch, tmp_path):
    # 非 https / 非白名单 / IP 字面量 / 本地名
    for bad_url, expected in (
        ("http://img1.doubanio.com/a.jpg", 400),
        ("ftp://img1.doubanio.com/a.jpg", 400),
        ("https://evil.example.com/a.jpg", 403),
        ("https://127.0.0.1/a.jpg", 403),
        ("https://localhost/a.jpg", 403),
        ("https://[::1]/a.jpg", 403),
        ("https://img1.doubanio.com.evil.com/a.jpg", 403),
        ("https://169.254.169.254/latest/meta-data", 403),
    ):
        with pytest.raises(PosterProxyError) as exc_info:
            validate_poster_url(bad_url, host_settings=None)
        assert exc_info.value.status_code == expected, bad_url

    # DNS 解析到内网 IP 也拒绝
    monkeypatch.setattr(
        "panhub.search.discover.socket.getaddrinfo",
        lambda host, port, *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 0))],
    )
    with pytest.raises(PosterProxyError) as exc_info:
        validate_poster_url("https://img1.doubanio.com/a.jpg", host_settings=None)
    assert exc_info.value.status_code == 403

    # 还原 DNS 以便后续 HTTP 测试；用假客户端验证重定向 / 类型 / 大小
    monkeypatch.setattr(
        "panhub.search.discover.socket.getaddrinfo",
        lambda host, port, *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )
    redirect_http = PosterHttp(FakeResponse(
        status_code=302, headers={"Location": "http://127.0.0.1/x.jpg", "Content-Type": "image/jpeg"},
    ))
    with pytest.raises(PosterProxyError) as exc_info:
        fetch_poster_image(
            "https://img1.doubanio.com/a.jpg", http_client=redirect_http, host_settings=None,
        )
    assert exc_info.value.status_code == 403

    html_http = PosterHttp(FakeResponse(
        status_code=200, headers={"Content-Type": "text/html"}, content=b"<html>",
    ))
    with pytest.raises(PosterProxyError) as exc_info:
        fetch_poster_image(
            "https://img1.doubanio.com/a.jpg", http_client=html_http, host_settings=None,
        )
    assert exc_info.value.status_code == 415

    big_body = b"x" * 64
    big_http = PosterHttp(FakeResponse(
        status_code=200, headers={"Content-Type": "image/jpeg"}, content=big_body,
    ))
    with pytest.raises(PosterProxyError) as exc_info:
        fetch_poster_image(
            "https://img1.doubanio.com/a.jpg", http_client=big_http,
            host_settings=None, max_bytes=32,
        )
    assert exc_info.value.status_code == 413

    # 路由错误响应透传状态码
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        import panhub as panhub_module
        def _raise(url, config=None):
            raise PosterProxyError("域名不在海报白名单内", 403)
        monkeypatch.setattr(panhub_module, "fetch_poster_image", _raise)
        denied = instance.api_poster_proxy("https://evil.example.com/a.jpg")
        assert isinstance(denied, dict)
        assert denied["code"] == 403
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 4. v0.3 终审修复回归
# ---------------------------------------------------------------------------
def test_discover_custom_skips_global_chart_filter_defaults(monkeypatch, tmp_path):
    cfg = _base_config()
    cfg["charts"].update({"min_rating": 7.5, "year_min": 2020, "year_max": 2023})
    instance = _make_plugin(monkeypatch, tmp_path, cfg)
    try:
        http = DiscoverHttp({"/j/new_search_subjects": _douban_payload()})
        discover = DiscoverService(instance._config, http=http, host_settings=None)
        instance._discover_service = discover
        instance._chart_service.discover = discover
        filters = {
            "region": "US", "year": "all", "min_rating": 0,
            "genre": "all", "sort": "hot",
        }
        preview = instance.api_charts_preview({
            "source": "douban", "chart_key": "discover_custom",
            "media_type": "movie", "limit": 10, "filters": filters,
        })
        assert preview["code"] == 0, preview
        call = [c for c in http.calls if "/j/new_search_subjects" in c["url"]][-1]
        assert "year_range" not in call["params"]
        assert "range" not in call["params"]

        saved = instance.api_create_chart_subscription({
            "name": "不继承全局过滤的自动榜单", "source": "douban",
            "chart_key": "discover_custom", "media_type": "movie",
            "filters": filters,
        })
        assert saved["code"] == 0, saved
        rule = saved["data"]["subscription"]
        assert rule["filters"]["min_rating"] == 0.0
        assert rule["filters"]["year_min"] is None
        assert rule["filters"]["year_max"] is None

        updated = instance.api_update_chart_subscription(rule["id"], {
            "filters": {"region": "CN", "year": "2025", "min_rating": 0, "sort": "hot"},
        })
        assert updated["code"] == 0, updated
        updated_rule = updated["data"]["subscription"]
        assert updated_rule["filters"]["min_rating"] == 0.0
        assert updated_rule["filters"]["year_min"] is None
        assert updated_rule["filters"]["year_max"] is None
    finally:
        instance.stop_service()


def test_discover_custom_media_type_all_merges_movie_and_tv(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        def _route(params: dict[str, Any]) -> dict[str, Any]:
            if params.get("tags") == "电视剧":
                return {"data": [
                    {"id": "tv-1", "title": "剧集一", "rate": "8.8", "cover": "", "url": ""},
                    {"id": "tv-2", "title": "剧集二", "rate": "8.2", "cover": "", "url": ""},
                ]}
            return {"data": [
                {"id": "mv-1", "title": "电影一", "rate": "8.5", "cover": "", "url": ""},
                {"id": "mv-2", "title": "电影二", "rate": "8.1", "cover": "", "url": ""},
            ]}

        http = DiscoverHttp({"/j/new_search_subjects": _route})
        discover = DiscoverService(instance._config, http=http, host_settings=None)
        instance._discover_service = discover
        instance._chart_service.discover = discover
        res = instance.api_charts_preview({
            "source": "douban", "chart_key": "discover_custom",
            "media_type": "all", "limit": 4, "filters": {},
        })
        assert res["code"] == 0, res
        items = res["data"]["items"]
        assert len(items) == 4
        media_types = [item["media_type"] for item in items]
        assert media_types.count("movie") == 2
        assert media_types.count("tv") == 2
        assert {item["douban_id"] for item in items} == {"mv-1", "mv-2", "tv-1", "tv-2"}
        query_tags = [
            c["params"].get("tags") for c in http.calls
            if "/j/new_search_subjects" in c["url"]
        ]
        assert "电影" in query_tags and "电视剧" in query_tags
    finally:
        instance.stop_service()


def test_poster_proxy_rejects_svg_and_dns_failure_fail_closed(monkeypatch):
    monkeypatch.setattr(
        "panhub.search.discover.socket.getaddrinfo",
        lambda host, port, *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )
    svg_http = PosterHttp(FakeResponse(
        status_code=200,
        headers={"Content-Type": "image/svg+xml"},
        content=b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
    ))
    with pytest.raises(PosterProxyError) as exc_info:
        fetch_poster_image(
            "https://img1.doubanio.com/a.svg", http_client=svg_http,
            host_settings=None,
        )
    assert exc_info.value.status_code == 415

    def _dns_fail(host, port, *a, **kw):
        raise socket.gaierror("offline")

    monkeypatch.setattr("panhub.search.discover.socket.getaddrinfo", _dns_fail)
    with pytest.raises(PosterProxyError) as exc_info:
        validate_poster_url("https://img1.doubanio.com/a.jpg", host_settings=None)
    assert exc_info.value.status_code == 403


def test_api_import_cookie_auto_creates_missing_account(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        res = instance.api_import_cookie("acc-new-auto", {
            "cookie": "UID=100000009; CID=cid-auto-001; SEID=seid-auto-002",
            "name": "首次导入账号",
            "provider": "115",
            "validate": True,
        })
        assert res["code"] == 0, res
        assert res["data"]["account_id"] == "acc-new-auto"
        assert res["data"]["valid"] is True
        account = instance._find_account("acc-new-auto")
        assert account is not None
        assert account.name == "首次导入账号"
        assert account.provider == "p115"
        assert "CID=cid-auto-001" in account.auth.cookie
        listed = instance.api_list_accounts()
        accounts = listed["data"]["accounts"]
        assert any(acc["id"] == "acc-new-auto" for acc in accounts)
        assert "cid-auto-001" not in str(listed)

        bad = instance.api_import_cookie("acc-new-bad", {"cookie": "UID=only"})
        assert bad["code"] == 4001
        assert instance._find_account("acc-new-bad") is None
    finally:
        instance.stop_service()


def test_api_poll_qr_confirmed_is_idempotent_and_error_safe(monkeypatch, tmp_path):
    instance = _make_plugin(monkeypatch, tmp_path)
    try:
        http = QRHttp()
        instance._qr_manager = P115QRLoginManager(http_client=http)
        instance._qr_context = {}
        generated = instance.api_generate_qr({"account_id": "acc1", "name": "扫码幂等"})
        session_id = generated["data"]["session_id"]
        http.status_queue.append({"state": 1, "code": 0, "data": {"status": 2}})
        persist_calls: list[int] = []
        original_persist = instance._persist_config

        def _counting_persist():
            persist_calls.append(1)
            return original_persist()

        monkeypatch.setattr(instance, "_persist_config", _counting_persist)
        first = instance.api_poll_qr(session_id)
        assert first["code"] == 0 and first["data"]["status"] == "confirmed"
        assert first["data"]["account_id"] == "acc1"
        assert len(persist_calls) == 1
        second = instance.api_poll_qr(session_id)
        assert second["code"] == 0 and second["data"]["status"] == "confirmed"
        assert second["data"]["account_id"] == "acc1"
        assert len(persist_calls) == 1

        # 落盘异常不冒泡 500，返回统一错误响应
        instance._qr_context = {}
        generated2 = instance.api_generate_qr({"account_id": "acc2", "name": "异常账号"})
        session2 = generated2["data"]["session_id"]
        http.status_queue.append({"state": 1, "code": 0, "data": {"status": 2}})

        def _boom(*args, **kwargs):
            raise RuntimeError("disk full")

        monkeypatch.setattr(instance, "_bind_qr_credential", _boom)
        failed = instance.api_poll_qr(session2)
        assert failed["code"] == 5003
        assert "保存扫码登录凭据失败" in failed["msg"]
    finally:
        instance.stop_service()


def test_v03_routes_registered_and_poster_anonymous():
    instance = PanHub.__new__(PanHub)
    api = PanHub.get_api(instance)
    mapping = {(r["path"], tuple(r["methods"])): r for r in api}
    assert ("/discover/meta", ("GET",)) in mapping
    assert ("/discover", ("GET",)) in mapping
    assert mapping[("/discover/meta", ("GET",))]["auth"] == "bear"
    assert mapping[("/discover", ("GET",))]["auth"] == "bear"
    poster = mapping[("/poster-proxy", ("GET",))]
    assert poster["auth"] != "bear"
    assert poster.get("allow_anonymous") is True
