# SPDX-License-Identifier: GPL-3.0-or-later
"""影视榜单实时发现（豆瓣 / TMDB 多维筛选）与海报安全代理。

- 豆瓣：主用 ``movie.douban.com/j/new_search_subjects`` 服务端多维筛选，
  失败时降级 ``m.douban.com/rexxar/api/v2/{movie|tv}/recommend``，带短期 TTL 缓存；
- TMDB：``/discover/movie|tv``，自动复用 MoviePilot 宿主 TMDB 配置；
- 海报代理：仅允许白名单域名的 https 图片，完整 SSRF 防护与大小限制。
"""
from __future__ import annotations

import copy
import ipaddress
import re
import socket
import time
from collections import OrderedDict
from typing import Any, Callable, Optional
from urllib.parse import quote, urlparse

from .http import SearchHttpClient, _is_private_host
from .types import config_section_dict, config_value

SETUP_HINT_TMDB = (
    "尚未在 MoviePilot 系统设置中配置 TMDB API Key，"
    "请前往 MoviePilot 系统设置填写 TMDB_API_KEY 后重试。"
)
TMDB_HOST_SOURCE = "moviepilot"
TMDB_HOST_MISSING_MESSAGE = "未在 MoviePilot 系统设置中配置"
TMDB_HOST_READY_MESSAGE = "已就绪"
_UNSET = object()
DOUBAN_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
DOUBAN_HEADERS = {
    "User-Agent": DOUBAN_USER_AGENT,
    "Referer": "https://movie.douban.com/",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
TMDB_DEFAULT_API_BASE = "https://api.themoviedb.org/3"
TMDB_DEFAULT_IMAGE_BASE = "https://image.tmdb.org/t/p/w500"
POSTER_PROXY_PATH = "/api/v1/plugin/PanHub/poster-proxy?url="
MAX_POSTER_BYTES = 5 * 1024 * 1024
ALLOWED_POSTER_CONTENT_TYPES = frozenset({
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
    "image/avif",
    "image/bmp",
    "image/x-icon",
})

SOURCES = [
    {"value": "douban", "label": "豆瓣"},
    {"value": "tmdb", "label": "TMDB"},
]
MEDIA_TYPES = [
    {"value": "movie", "label": "电影"},
    {"value": "tv", "label": "剧集"},
]
SORTS = [
    {"value": "hot", "label": "近期热门"},
    {"value": "rating", "label": "高分优先"},
    {"value": "latest", "label": "最新上映"},
]
REGIONS = [
    {"value": "all", "label": "全部地区"},
    {"value": "CN", "label": "中国大陆"},
    {"value": "HK", "label": "中国香港"},
    {"value": "TW", "label": "中国台湾"},
    {"value": "US", "label": "美国"},
    {"value": "JP", "label": "日本"},
    {"value": "KR", "label": "韩国"},
    {"value": "GB", "label": "英国"},
    {"value": "FR", "label": "法国"},
    {"value": "DE", "label": "德国"},
    {"value": "EU", "label": "欧美"},
    {"value": "OTHER", "label": "其他"},
]
YEARS = [
    {"value": "all", "label": "全部年代"},
    {"value": "2026", "label": "2026"},
    {"value": "2025", "label": "2025"},
    {"value": "2024", "label": "2024"},
    {"value": "2023", "label": "2023"},
    {"value": "2022", "label": "2022"},
    {"value": "2021", "label": "2021"},
    {"value": "2020", "label": "2020"},
    {"value": "2010s", "label": "2010年代"},
    {"value": "2000s", "label": "2000年代"},
    {"value": "1990s", "label": "90年代"},
    {"value": "earlier", "label": "更早"},
]
RATINGS = [
    {"value": 0, "label": "全部评分"},
    {"value": 6.0, "label": "6.0+"},
    {"value": 7.0, "label": "7.0+"},
    {"value": 7.5, "label": "7.5+"},
    {"value": 8.0, "label": "8.0+"},
    {"value": 8.5, "label": "8.5+"},
    {"value": 9.0, "label": "9.0+"},
]
GENRES_MOVIE = [
    {"value": "all", "label": "全部类型"},
    {"value": "剧情", "label": "剧情"},
    {"value": "喜剧", "label": "喜剧"},
    {"value": "动作", "label": "动作"},
    {"value": "科幻", "label": "科幻"},
    {"value": "悬疑", "label": "悬疑"},
    {"value": "惊悚", "label": "惊悚"},
    {"value": "犯罪", "label": "犯罪"},
    {"value": "爱情", "label": "爱情"},
    {"value": "动画", "label": "动画"},
    {"value": "纪录片", "label": "纪录片"},
    {"value": "奇幻", "label": "奇幻"},
    {"value": "冒险", "label": "冒险"},
    {"value": "战争", "label": "战争"},
    {"value": "家庭", "label": "家庭"},
]
GENRES_TV = [
    {"value": "all", "label": "全部类型"},
    {"value": "剧情", "label": "剧情"},
    {"value": "喜剧", "label": "喜剧"},
    {"value": "动作", "label": "动作"},
    {"value": "科幻", "label": "科幻"},
    {"value": "悬疑", "label": "悬疑"},
    {"value": "犯罪", "label": "犯罪"},
    {"value": "爱情", "label": "爱情"},
    {"value": "动画", "label": "动画"},
    {"value": "纪录片", "label": "纪录片"},
    {"value": "奇幻", "label": "奇幻"},
    {"value": "家庭", "label": "家庭"},
    {"value": "综艺", "label": "综艺"},
    {"value": "真人秀", "label": "真人秀"},
]
GENRE_MAP_MOVIE = {
    "剧情": 18, "喜剧": 35, "动作": 28, "科幻": 878, "悬疑": 9648,
    "惊悚": 53, "犯罪": 80, "爱情": 10749, "动画": 16, "纪录片": 99,
    "奇幻": 14, "冒险": 12, "战争": 10752, "家庭": 10751,
}
GENRE_MAP_TV = {
    "剧情": 18, "喜剧": 35, "动作": 10759, "科幻": 10765, "悬疑": 9648,
    "犯罪": 80, "爱情": 10749, "动画": 16, "纪录片": 99, "奇幻": 10765,
    "家庭": 10751, "综艺": 10767, "真人秀": 10764,
}
REGION_LABELS = {item["value"]: item["label"] for item in REGIONS}
DOUBAN_COUNTRIES = {
    "CN": "中国大陆", "HK": "中国香港", "TW": "中国台湾",
    "US": "美国", "JP": "日本", "KR": "韩国",
    "GB": "英国", "FR": "法国", "DE": "德国", "EU": "欧美",
    "IT": "意大利", "ES": "西班牙", "AU": "澳大利亚", "CA": "加拿大",
    "IN": "印度", "RU": "俄罗斯", "TH": "泰国", "OTHER": "其他",
}
TMDB_ORIGIN_COUNTRIES = {
    "CN": "CN", "HK": "HK", "TW": "TW", "US": "US", "JP": "JP",
    "KR": "KR", "GB": "GB", "FR": "FR", "DE": "DE",
    "EU": "GB,FR,DE,IT,ES",
}
TMDB_LANGUAGE_REGIONS = {
    "ja": "JP", "ko": "KR", "zh": "CN", "cn": "CN", "en": "US",
    "fr": "FR", "de": "DE", "es": "ES", "it": "IT", "ru": "RU",
    "hi": "IN", "th": "TH", "pt": "PT", "sv": "SE", "da": "DK",
    "no": "NO", "nl": "NL", "pl": "PL", "tr": "TR", "ar": "SA",
    "he": "IL",
}
DOUBAN_SORT_MAP = {"hot": "U", "rating": "S", "latest": "R"}
TMDB_SORT_MAP = {
    "movie": {
        "hot": "popularity.desc",
        "rating": "vote_average.desc",
        "latest": "primary_release_date.desc",
    },
    "tv": {
        "hot": "popularity.desc",
        "rating": "vote_average.desc",
        "latest": "first_air_date.desc",
    },
}

_UNSET = object()


class DiscoverError(RuntimeError):
    """发现模块业务错误。"""

    def __init__(self, message: str, *, code: int = 4504) -> None:
        super().__init__(str(message))
        self.message = str(message)
        self.code = int(code)


class PosterProxyError(RuntimeError):
    """海报代理错误，携带 HTTP 状态码。"""

    def __init__(self, message: str, status_code: int = 403) -> None:
        super().__init__(str(message))
        self.message = str(message)
        self.status_code = int(status_code)


def _host_attr(obj: Any, name: str, default: Any = "") -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    value = getattr(obj, name, default)
    return default if value is None else value


def _load_host_settings() -> Any:
    try:
        from app.core.config import settings  # type: ignore
        return settings
    except Exception:
        try:
            import app.core.config as config_module  # type: ignore
            return getattr(config_module, "settings", None)
        except Exception:
            return None


def _normalize_tmdb_domain(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    raw = raw.rstrip("/")
    parsed = urlparse(raw)
    host = parsed.hostname or ""
    if not host:
        return ""
    path = parsed.path or ""
    if path in ("", "/"):
        path = "/3"
    return f"https://{host}{path.rstrip('/')}"


def _normalize_image_host(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        return (urlparse(raw).hostname or "").lower()
    except Exception:
        return ""


def tmdb_host_status(tmdb_settings: Any = None) -> dict[str, Any]:
    """构造前端只读的 MoviePilot 宿主 TMDB 配置状态。"""
    if isinstance(tmdb_settings, dict):
        configured = bool(tmdb_settings.get("configured"))
    else:
        configured = bool(tmdb_settings)
    return {
        "configured": configured,
        "source": TMDB_HOST_SOURCE,
        "message": TMDB_HOST_READY_MESSAGE if configured else TMDB_HOST_MISSING_MESSAGE,
    }


def resolve_tmdb_settings(config: Any, host_settings: Any = _UNSET) -> dict[str, Any]:
    """直接复用 MoviePilot 宿主 TMDB 配置（历史插件字段仅向后兼容保留、不参与生效）。"""
    host = _load_host_settings() if host_settings is _UNSET else host_settings
    charts = config_section_dict(config, "charts")
    search = config_section_dict(config, "search")
    host_key = str(_host_attr(host, "TMDB_API_KEY", "") or "").strip()
    host_domain_raw = str(_host_attr(host, "TMDB_API_DOMAIN", "") or "").strip()
    host_image_raw = str(_host_attr(host, "TMDB_IMAGE_DOMAIN", "") or "").strip()
    host_proxy = str(
        _host_attr(host, "PROXY_HOST", "") or _host_attr(host, "PROXY", "") or ""
    ).strip()

    configured = bool(host_key)
    source = TMDB_HOST_SOURCE if configured else "none"
    api_key = host_key
    bearer_token = ""

    plugin_base = str(charts.get("tmdb_api_base") or "").strip().rstrip("/")
    host_base = _normalize_tmdb_domain(host_domain_raw)
    if host_base:
        api_base = host_base
    else:
        api_base = plugin_base or TMDB_DEFAULT_API_BASE

    plugin_proxy = str(charts.get("http_proxy") or "").strip()
    search_proxy = str(search.get("http_proxy") or "").strip()
    proxy = host_proxy or plugin_proxy or search_proxy

    image_host = _normalize_image_host(host_image_raw)
    if image_host and image_host not in {"image.tmdb.org", "media.themoviedb.org"}:
        image_base = f"https://{image_host}/t/p/w500"
    else:
        image_base = TMDB_DEFAULT_IMAGE_BASE

    return {
        "api_key": api_key,
        "bearer_token": bearer_token,
        "api_base": api_base,
        "image_base": image_base,
        "image_host": image_host,
        "proxy": proxy,
        "language": str(charts.get("tmdb_language") or "zh-CN").strip() or "zh-CN",
        "configured": configured,
        "source": source,
        "host_settings": host,
        "host_status": tmdb_host_status(configured),
    }


def get_discover_meta(config: Any = None, host_settings: Any = _UNSET) -> dict[str, Any]:
    """返回契约 2.1 的完整筛选元数据（含宿主 TMDB 只读状态）。"""
    tmdb = resolve_tmdb_settings(config, host_settings)
    status = dict(tmdb.get("host_status") or tmdb_host_status(tmdb))
    return {
        "sources": copy.deepcopy(SOURCES),
        "media_types": copy.deepcopy(MEDIA_TYPES),
        "sorts": copy.deepcopy(SORTS),
        "regions": copy.deepcopy(REGIONS),
        "years": copy.deepcopy(YEARS),
        "ratings": copy.deepcopy(RATINGS),
        "genres": {
            "movie": copy.deepcopy(GENRES_MOVIE),
            "tv": copy.deepcopy(GENRES_TV),
        },
        "tmdb_configured": bool(tmdb["configured"]),
        "tmdb_source": str(tmdb["source"]),
        "tmdb_host_status": status,
    }


def resolve_year_range(
    year: Any = "all",
    year_min: Any = None,
    year_max: Any = None,
) -> tuple[Optional[int], Optional[int]]:
    """解析年份/年代为闭区间；自定义 year_min/year_max 优先级更高。"""
    def _to_int(value: Any) -> Optional[int]:
        if value in (None, ""):
            return None
        try:
            val = int(str(value).strip())
        except (TypeError, ValueError):
            return None
        return val if val > 0 else None

    custom_min = _to_int(year_min)
    custom_max = _to_int(year_max)
    if custom_min is not None or custom_max is not None:
        if custom_min is not None and custom_max is not None and custom_min > custom_max:
            custom_min, custom_max = custom_max, custom_min
        return custom_min, custom_max

    raw = str(year if year is not None else "all").strip().lower()
    if raw in ("", "all"):
        return None, None
    if raw.endswith("s") and raw[:-1].isdigit():
        start = int(raw[:-1])
        return start, start + 9
    if raw == "earlier":
        return 1900, 1989
    if raw.isdigit():
        value = int(raw)
        return value, value
    return None, None


def _year_from_text(value: Any) -> Optional[int]:
    text = str(value or "").strip()
    for token in text.replace("(", " ").replace(")", " ").split():
        token = token.strip("/")
        if len(token) >= 4 and token[:4].isdigit():
            year = int(token[:4])
            if 1900 <= year <= 2100:
                return year
    digits = "".join(ch if ch.isdigit() else " " for ch in text).split()
    for part in digits:
        if len(part) == 4 and 1900 <= int(part) <= 2100:
            return int(part)
    return None


def _safe_float(value: Any) -> float:
    try:
        if value in (None, ""):
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _format_number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{float(value):g}"


def _poster_proxy_url(poster_url: str) -> str:
    if not poster_url:
        return ""
    return POSTER_PROXY_PATH + quote(str(poster_url), safe="")


def _normalize_poster_url(url: Any) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        return "https:" + raw
    return raw


def _overview_from_names(directors: Any, casts: Any) -> str:
    def names(value: Any) -> list[str]:
        out: list[str] = []
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    name = str(item.get("name") or "").strip()
                else:
                    name = str(item or "").strip()
                if name:
                    out.append(name)
        return out

    parts: list[str] = []
    d_names = names(directors)
    c_names = names(casts)
    if d_names:
        parts.append("导演: " + " / ".join(d_names[:3]))
    if c_names:
        parts.append("主演: " + " / ".join(c_names[:5]))
    return "；".join(parts)


class DiscoverService:
    """豆瓣/TMDB 实时多维筛选服务（含 TTL 缓存）。"""

    DOUBAN_NEW_SEARCH_URL = "https://movie.douban.com/j/new_search_subjects"
    DOUBAN_REXXAR_BASE = "https://m.douban.com/rexxar/api/v2"
    REXXAR_MAX_PAGES = 40
    REXXAR_MAX_RAW_ITEMS = 2000

    def __init__(
        self,
        config: Any = None,
        *,
        http: Optional[Any] = None,
        host_settings: Any = _UNSET,
        cache_ttl: float = 300.0,
        cache_max: int = 128,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self._http = http
        self.host_settings = host_settings
        self.cache_ttl = float(cache_ttl)
        self.cache_max = max(1, int(cache_max))
        self._clock = clock
        self._cache: "OrderedDict[str, dict[str, Any]]" = OrderedDict()

    # ------------------------------------------------------------------
    # HTTP / 缓存
    # ------------------------------------------------------------------
    def _client(self) -> Any:
        if self._http is not None:
            return self._http
        tmdb = resolve_tmdb_settings(self.config, self.host_settings)
        return SearchHttpClient(timeout=12.0, proxy=str(tmdb.get("proxy") or ""))

    def _get_json(
        self,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        allowed_domains: Optional[list[str]] = None,
    ) -> Any:
        client = self._client()
        kwargs: dict[str, Any] = {"params": params, "headers": headers}
        if allowed_domains:
            kwargs["allowed_domains"] = allowed_domains
        attempts: list[Callable[[], Any]] = []
        if hasattr(client, "get_json"):
            attempts.append(lambda: client.get_json(url, **kwargs))
            attempts.append(lambda: client.get_json(url, params=params, headers=headers))
        if hasattr(client, "request_json"):
            attempts.append(lambda: client.request_json("GET", url, **kwargs))
            attempts.append(lambda: client.request_json("GET", url, params=params, headers=headers))
        if hasattr(client, "get"):
            def _get() -> Any:
                try:
                    resp = client.get(url, params=params, headers=headers, timeout=10.0)
                except TypeError:
                    resp = client.get(url, params=params, headers=headers)
                if isinstance(resp, dict):
                    return resp
                if hasattr(resp, "json"):
                    try:
                        return resp.json()
                    except Exception:
                        pass
                return getattr(resp, "text", resp)
            attempts.append(_get)
        if callable(client) and not any(hasattr(client, n) for n in ("get_json", "request_json", "get")):
            attempts.append(lambda: client("GET", url, params=params, headers=headers))
        last_error: Optional[Exception] = None
        for attempt in attempts:
            try:
                return attempt()
            except TypeError as exc:
                last_error = exc
                continue
        if last_error is not None:
            raise last_error
        raise DiscoverError("HTTP 客户端不支持 JSON 请求")

    def _cache_get(self, key: str) -> Optional[dict[str, Any]]:
        entry = self._cache.get(key)
        if entry is None:
            return None
        if self._clock() - float(entry.get("ts", 0.0)) > self.cache_ttl:
            self._cache.pop(key, None)
            return None
        self._cache.move_to_end(key)
        return copy.deepcopy(entry.get("value"))

    def _cache_put(self, key: str, value: dict[str, Any]) -> None:
        self._cache[key] = {"ts": self._clock(), "value": copy.deepcopy(value)}
        self._cache.move_to_end(key)
        while len(self._cache) > self.cache_max:
            self._cache.popitem(last=False)

    # ------------------------------------------------------------------
    # 查询入口
    # ------------------------------------------------------------------
    def query(
        self,
        source: str = "douban",
        media_type: str = "movie",
        region: str = "all",
        year: Any = "all",
        year_min: Optional[Any] = None,
        year_max: Optional[Any] = None,
        min_rating: Any = 0.0,
        genre: str = "all",
        sort: str = "hot",
        page: Any = 1,
        page_size: Any = 30,
        subscription_matcher: Optional[Callable[[dict[str, Any]], bool]] = None,
    ) -> dict[str, Any]:
        source_n = str(source or "douban").strip().lower()
        if source_n not in {"douban", "tmdb"}:
            source_n = "douban"
        media_n = str(media_type or "movie").strip().lower()
        if media_n not in {"movie", "tv"}:
            media_n = "movie"
        region_n = str(region or "all").strip()
        region_code = "all" if region_n.lower() == "all" else region_n.upper()
        genre_n = str(genre or "all").strip() or "all"
        sort_n = str(sort or "hot").strip().lower()
        if sort_n not in {"hot", "rating", "latest"}:
            sort_n = "hot"
        try:
            page_i = max(1, int(page or 1))
        except (TypeError, ValueError):
            page_i = 1
        try:
            page_size_i = max(1, min(48, int(page_size or 30)))
        except (TypeError, ValueError):
            page_size_i = 30
        try:
            min_rating_f = max(0.0, float(min_rating or 0.0))
        except (TypeError, ValueError):
            min_rating_f = 0.0
        ymin, ymax = resolve_year_range(year, year_min, year_max)

        if source_n == "tmdb":
            tmdb = resolve_tmdb_settings(self.config, self.host_settings)
            if not tmdb["configured"]:
                return {
                    "source": "tmdb",
                    "media_type": media_n,
                    "page": page_i,
                    "page_size": page_size_i,
                    "has_more": False,
                    "total": 0,
                    "configured": False,
                    "setup_hint": SETUP_HINT_TMDB,
                    "message": SETUP_HINT_TMDB,
                    "tmdb_host_status": tmdb_host_status(False),
                    "items": [],
                }
            result = self._query_tmdb(
                tmdb, media_n, region_code, ymin, ymax, min_rating_f,
                genre_n, sort_n, page_i, page_size_i,
            )
        else:
            result = self._query_douban(
                media_n, region_code, ymin, ymax, min_rating_f,
                genre_n, sort_n, page_i, page_size_i,
            )

        if callable(subscription_matcher):
            for item in result.get("items", []):
                try:
                    item["subscribed"] = bool(subscription_matcher(item))
                except Exception:
                    item["subscribed"] = False
        return result

    # ------------------------------------------------------------------
    # 豆瓣
    # ------------------------------------------------------------------
    @staticmethod
    def _build_douban_params(
        media_type: str,
        region_code: str,
        ymin: Optional[int],
        ymax: Optional[int],
        min_rating: float,
        genre: str,
        sort: str,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "tags": "电影" if media_type == "movie" else "电视剧",
            "sort": DOUBAN_SORT_MAP.get(sort, "U"),
            "start": (page - 1) * page_size,
            "limit": page_size,
        }
        if genre and genre != "all":
            params["genres"] = genre
        if region_code and region_code != "all":
            country = DOUBAN_COUNTRIES.get(region_code.upper())
            if country:
                params["countries"] = country
        if ymin is not None or ymax is not None:
            if ymin is not None and ymax is not None:
                params["year_range"] = f"{ymin},{ymax}"
            elif ymin is not None:
                params["year_range"] = f"{ymin},2100"
            else:
                params["year_range"] = f"1900,{ymax}"
        if min_rating > 0:
            params["range"] = f"{_format_number(min_rating)},10"
        return params

    def _query_douban(
        self,
        media_type: str,
        region_code: str,
        ymin: Optional[int],
        ymax: Optional[int],
        min_rating: float,
        genre: str,
        sort: str,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        cache_key = "|".join([
            "douban", media_type, region_code, str(ymin), str(ymax),
            _format_number(min_rating), genre, sort, str(page), str(page_size),
        ])
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        params = self._build_douban_params(
            media_type, region_code, ymin, ymax, min_rating, genre, sort, page, page_size,
        )
        try:
            payload = self._get_json(
                self.DOUBAN_NEW_SEARCH_URL,
                params=params,
                headers=DOUBAN_HEADERS,
                allowed_domains=["douban.com"],
            )
            entries = payload.get("data") if isinstance(payload, dict) else payload
            if not isinstance(entries, list):
                raise DiscoverError("豆瓣接口未返回有效 data 列表")
            items = [
                self._parse_douban_new_item(entry, media_type, region_code)
                for entry in entries
                if isinstance(entry, dict)
            ]
            items = [item for item in items if item.get("title")]
            has_more = len(entries) >= page_size
            total = (page - 1) * page_size + len(items) + (page_size if has_more else 0)
            result = {
                "source": "douban",
                "media_type": media_type,
                "page": page,
                "page_size": page_size,
                "has_more": has_more,
                "total": total,
                "configured": True,
                "setup_hint": "",
                "degraded": False,
                "truncated": False,
                "items": items,
            }
            self._cache_put(cache_key, result)
            return result
        except Exception as primary_exc:
            try:
                result = self._query_douban_rexxar(
                    media_type,
                    region_code,
                    ymin,
                    ymax,
                    min_rating,
                    genre,
                    sort,
                    page,
                    page_size,
                )
            except Exception as fallback_exc:
                raise DiscoverError(
                    f"豆瓣榜单查询失败: {primary_exc}; 降级推荐接口也失败: {fallback_exc}"
                ) from fallback_exc
            result["degraded"] = True
            result["degraded_reason"] = str(primary_exc)[:200]
            self._cache_put(cache_key, result)
            return result

    @staticmethod
    def _parse_douban_new_item(entry: dict[str, Any], media_type: str, region_code: str) -> dict[str, Any]:
        douban_id = str(entry.get("id") or "").strip()
        title = str(entry.get("title") or "").strip()
        rating = _safe_float(entry.get("rate"))
        poster = _normalize_poster_url(entry.get("cover") or "")
        external = str(entry.get("url") or "").strip()
        if not external and douban_id:
            external = f"https://movie.douban.com/subject/{douban_id}/"
        year_val = entry.get("year")
        year = int(year_val) if str(year_val or "").isdigit() else _year_from_text(entry.get("card_subtitle"))
        genres = entry.get("genres") if isinstance(entry.get("genres"), list) else []
        region = ""
        region_label = ""
        if region_code and region_code != "all":
            region = region_code
            region_label = REGION_LABELS.get(region_code, "")
        return {
            "id": douban_id,
            "source": "douban",
            "media_type": media_type,
            "title": title,
            "original_title": str(entry.get("original_title") or ""),
            "year": year,
            "rating": rating,
            "poster_url": poster,
            "poster_proxy_url": _poster_proxy_url(poster),
            "region": region,
            "region_label": region_label,
            "genres": list(genres),
            "overview": str(entry.get("overview") or "") or _overview_from_names(
                entry.get("directors"), entry.get("casts")
            ),
            "external_url": external,
            "douban_id": douban_id,
            "tmdb_id": "",
            "episodes_info": str(entry.get("episodes_info") or ""),
            "subscribed": False,
        }

    @staticmethod
    def _rexxar_tag_names(entry: dict[str, Any], key: str = "tags") -> list[str]:
        """解析 rexxar 的 tags/genres 对象数组，统一提取 name 字符串。"""
        raw = entry.get(key)
        names: list[str] = []

        def collect(value: Any) -> None:
            if isinstance(value, dict):
                name = value.get("name") or value.get("title") or value.get("tag_name")
                if name not in (None, ""):
                    text = str(name).strip()
                    if text:
                        names.append(text)
            elif isinstance(value, (list, tuple, set)):
                for item in value:
                    collect(item)
            elif value not in (None, ""):
                text = str(value).strip()
                if text and text.lower() not in {"none", "null"}:
                    names.append(text)

        collect(raw)
        return names

    @staticmethod
    def _rexxar_matches_genre(entry: dict[str, Any], tags: list[str], genre: str) -> bool:
        genre_cf = str(genre or "").strip().casefold()
        if not genre_cf or genre_cf == "all":
            return True
        candidates: list[str] = list(tags)
        candidates.extend(DiscoverService._rexxar_tag_names(entry, "genres"))
        for key in ("card_subtitle", "intro"):
            value = entry.get(key)
            if value:
                candidates.append(str(value))
        for tag in candidates:
            tag_cf = str(tag or "").strip().casefold()
            if not tag_cf:
                continue
            if tag_cf == genre_cf or genre_cf in tag_cf or tag_cf in genre_cf:
                return True
        return False

    @staticmethod
    def _rexxar_matches_region(
        entry: dict[str, Any], tags: list[str], region_code: str
    ) -> bool:
        code = str(region_code or "").strip().upper()
        if not code or code == "ALL":
            return True
        candidates: list[str] = []
        label = REGION_LABELS.get(code) or DOUBAN_COUNTRIES.get(code) or ""
        if label:
            candidates.append(label)
        if code == "EU" and "欧美" not in candidates:
            candidates.append("欧美")
        candidates.append(code)
        explicit: list[str] = []
        for key in ("region", "region_label", "country", "countries", "areas", "area", "region_code"):
            raw = entry.get(key)
            if isinstance(raw, list):
                explicit.extend(str(item) for item in raw if str(item or "").strip())
            elif raw not in (None, ""):
                explicit.append(str(raw))
        text_blob = " ".join(
            explicit
            + list(tags)
            + [
                str(entry.get("card_subtitle") or ""),
                str(entry.get("intro") or ""),
            ]
        ).casefold()
        for candidate in candidates:
            cand_cf = str(candidate or "").strip().casefold()
            if not cand_cf:
                continue
            if cand_cf.isascii() and len(cand_cf) <= 3:
                if any(str(item).strip().casefold() == cand_cf for item in explicit):
                    return True
                if re.search(
                    rf"(?<![a-z0-9]){re.escape(cand_cf)}(?![a-z0-9])", text_blob
                ):
                    return True
            elif cand_cf in text_blob:
                return True
        return False

    @staticmethod
    def _rexxar_tags_param(
        genre: str,
        region_code: str,
        ymin: Optional[int],
        ymax: Optional[int],
    ) -> str:
        parts: list[str] = []
        genre_text = str(genre or "").strip()
        if genre_text and genre_text.lower() != "all":
            parts.append(genre_text)
        region_text = str(region_code or "").strip()
        if region_text and region_text.lower() != "all":
            region_label = DOUBAN_COUNTRIES.get(region_text.upper()) or REGION_LABELS.get(region_text.upper()) or ""
            if region_label and region_label != "全部地区":
                parts.append(region_label)
        year_tag = ""
        if ymin is not None and ymax is not None and int(ymin) == int(ymax):
            year_tag = str(int(ymin))
        elif ymin is not None and ymax is not None and int(ymax) - int(ymin) == 9 and int(ymin) % 10 == 0:
            year_tag = f"{int(ymin)}年代"
        elif ymin is not None and ymax is None:
            year_tag = f"{int(ymin)}年代" if int(ymin) % 10 == 0 else str(int(ymin))
        if year_tag:
            parts.append(year_tag)
        return ",".join(part for part in parts if part) or "全部"

    def _query_douban_rexxar(
        self,
        media_type: str,
        region_code: str,
        ymin: Optional[int],
        ymax: Optional[int],
        min_rating: float,
        genre: str,
        sort: str,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        path = "movie" if media_type == "movie" else "tv"
        url = f"{self.DOUBAN_REXXAR_BASE}/{path}/recommend"
        genre_norm = str(genre or "all").strip()
        if genre_norm.lower() == "all":
            genre_norm = ""
        region_norm = "" if str(region_code or "").strip().lower() in {"", "all"} else str(region_code).strip().upper()
        year_filter_active = ymin is not None or ymax is not None
        tags_param = self._rexxar_tags_param(genre_norm, region_norm, ymin, ymax)
        target_start = max(0, (int(page) - 1) * int(page_size))
        target_end = int(page) * int(page_size)
        upstream_batch = max(1, min(50, int(page_size)))
        max_pages = max(1, int(self.REXXAR_MAX_PAGES))
        max_raw_items = max(1, int(self.REXXAR_MAX_RAW_ITEMS))
        all_items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_raw: set[str] = set()
        start = 0
        exhausted = False
        truncated = False
        processed_raw = 0
        total_raw: Optional[int] = None
        for _ in range(max_pages):
            params: dict[str, Any] = {
                "tags": tags_param,
                "sort": DOUBAN_SORT_MAP.get(sort, "U"),
                "start": start,
                "count": upstream_batch,
            }
            if min_rating > 0:
                params["score_range"] = f"{_format_number(min_rating)},10"
            payload = self._get_json(
                url,
                params=params,
                headers=DOUBAN_HEADERS,
                allowed_domains=["douban.com"],
            )
            entries = payload.get("items") if isinstance(payload, dict) else payload
            if not isinstance(entries, list):
                raise DiscoverError("豆瓣推荐接口未返回有效 items 列表")
            if isinstance(payload, dict) and payload.get("total") is not None:
                try:
                    total_raw = int(payload.get("total"))
                except (TypeError, ValueError):
                    total_raw = None
            if not entries:
                exhausted = True
                break
            new_raw_count = 0
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                raw_key = str(entry.get("id") or entry.get("uri") or entry.get("title") or "").strip()
                if raw_key:
                    if raw_key in seen_raw:
                        continue
                    seen_raw.add(raw_key)
                new_raw_count += 1
                processed_raw += 1
                card = str(entry.get("card") or "").strip().lower()
                if card in {"playlist", "chart"}:
                    continue
                raw_type = str(entry.get("type") or "").strip().lower()
                raw_item_type = str(entry.get("item_type") or "").strip().lower()
                type_candidates = [value for value in (raw_type, raw_item_type) if value]
                if type_candidates and not any(value in {"movie", "tv"} for value in type_candidates):
                    continue
                detected_media = ""
                for candidate in type_candidates:
                    if candidate in {"movie", "tv"}:
                        detected_media = candidate
                        break
                if detected_media:
                    if media_type in {"movie", "tv"} and detected_media != media_type:
                        continue
                    item_media_type = detected_media
                else:
                    item_media_type = media_type if media_type in {"movie", "tv"} else "movie"
                title = str(entry.get("title") or "").strip()
                raw_id = entry.get("id")
                if not title or raw_id in (None, ""):
                    continue
                douban_id = str(raw_id)
                if douban_id in seen_ids:
                    continue
                rating_obj = entry.get("rating")
                if isinstance(rating_obj, dict):
                    rating = _safe_float(rating_obj.get("value"))
                else:
                    rating = _safe_float(rating_obj)
                year = _year_from_text(entry.get("year")) or _year_from_text(entry.get("card_subtitle"))
                tags = self._rexxar_tag_names(entry, "tags")
                explicit_genres = self._rexxar_tag_names(entry, "genres")
                if year_filter_active:
                    if year is None:
                        continue
                    if ymin is not None and year < int(ymin):
                        continue
                    if ymax is not None and year > int(ymax):
                        continue
                if min_rating > 0 and rating < float(min_rating):
                    continue
                if genre_norm and not self._rexxar_matches_genre(entry, tags, genre_norm):
                    continue
                if region_norm and not self._rexxar_matches_region(entry, tags, region_norm):
                    continue
                pic = entry.get("pic")
                poster = ""
                if isinstance(pic, dict):
                    poster = _normalize_poster_url(pic.get("large") or pic.get("normal") or "")
                elif isinstance(pic, str):
                    poster = _normalize_poster_url(pic)
                external = str(entry.get("uri") or "").strip()
                if external.startswith("douban://douban.com/"):
                    external = "https://movie.douban.com/subject/" + douban_id + "/"
                if not external:
                    external = f"https://movie.douban.com/subject/{douban_id}/"
                seen_ids.add(douban_id)
                all_items.append({
                    "id": douban_id,
                    "source": "douban",
                    "media_type": item_media_type,
                    "title": title,
                    "original_title": str(entry.get("original_title") or ""),
                    "year": year,
                    "rating": rating,
                    "poster_url": poster,
                    "poster_proxy_url": _poster_proxy_url(poster),
                    "region": region_norm,
                    "region_label": REGION_LABELS.get(region_norm, "") if region_norm else "",
                    "genres": explicit_genres or tags,
                    "overview": str(entry.get("card_subtitle") or entry.get("intro") or ""),
                    "external_url": external,
                    "douban_id": douban_id,
                    "tmdb_id": "",
                    "episodes_info": str(entry.get("episodes_info") or ""),
                    "subscribed": False,
                })
            start += len(entries)
            if len(entries) < upstream_batch:
                exhausted = True
                break
            if total_raw is not None and start >= total_raw:
                exhausted = True
                break
            if start >= max_raw_items:
                truncated = True
                break
            if new_raw_count == 0:
                exhausted = True
                break
            if len(all_items) >= target_end:
                break
        else:
            # 达到页数上限但尚未确认耗尽/凑满目标页：明确标记截断，绝不伪装已到末尾
            truncated = True
        page_items = all_items[target_start:target_end]
        if exhausted:
            total = len(all_items)
            has_more = target_end < len(all_items)
        else:
            has_more = len(all_items) >= target_end or truncated
            estimate = len(all_items)
            if total_raw is not None and processed_raw > 0:
                estimate = max(
                    estimate,
                    (int(total_raw) * len(all_items) + processed_raw - 1) // processed_raw,
                )
            total = max(len(all_items), target_end + 1 if has_more else len(all_items), estimate)
        return {
            "source": "douban",
            "media_type": media_type,
            "page": page,
            "page_size": page_size,
            "has_more": bool(has_more),
            "total": int(total),
            "configured": True,
            "setup_hint": "",
            "degraded": True,
            "truncated": bool(truncated),
            "items": page_items,
        }

    # ------------------------------------------------------------------
    # TMDB
    # ------------------------------------------------------------------
    @staticmethod
    def _build_tmdb_params(
        media_type: str,
        region_code: str,
        ymin: Optional[int],
        ymax: Optional[int],
        min_rating: float,
        genre: str,
        sort: str,
        page: int,
        language: str,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "language": language or "zh-CN",
            "page": max(1, int(page)),
            "sort_by": TMDB_SORT_MAP.get(media_type, TMDB_SORT_MAP["movie"]).get(
                sort, "popularity.desc"
            ),
        }
        if region_code and region_code != "all":
            origin = TMDB_ORIGIN_COUNTRIES.get(region_code.upper())
            if origin:
                params["with_origin_country"] = origin
        if genre and genre != "all":
            genre_map = GENRE_MAP_MOVIE if media_type == "movie" else GENRE_MAP_TV
            genre_id = genre_map.get(genre)
            if genre_id is not None:
                params["with_genres"] = genre_id
        date_gte = "first_air_date.gte" if media_type == "tv" else "primary_release_date.gte"
        date_lte = "first_air_date.lte" if media_type == "tv" else "primary_release_date.lte"
        if ymin is not None:
            params[date_gte] = f"{int(ymin):04d}-01-01"
        if ymax is not None:
            params[date_lte] = f"{int(ymax):04d}-12-31"
        if min_rating > 0:
            params["vote_average.gte"] = float(min_rating)
        if min_rating > 0 or sort == "rating":
            params.setdefault("vote_count.gte", 50)
        return params

    @staticmethod
    def _tmdb_region_value(
        entry: dict[str, Any],
        media_type: str,
        region_code: str,
    ) -> str:
        origin = entry.get("origin_country")
        if isinstance(origin, list) and origin:
            for item in origin:
                text = str(item or "").strip().upper()
                if text:
                    return text
        elif isinstance(origin, str) and origin.strip():
            return origin.strip().upper()
        production = entry.get("production_countries")
        if isinstance(production, list):
            for item in production:
                if isinstance(item, dict):
                    code = str(item.get("iso_3166_1") or item.get("code") or "").strip().upper()
                else:
                    code = str(item or "").strip().upper()
                if code:
                    return code
        elif isinstance(production, str) and production.strip():
            return production.strip().upper()
        language = str(entry.get("original_language") or "").strip().lower()
        if language and language in TMDB_LANGUAGE_REGIONS:
            return TMDB_LANGUAGE_REGIONS[language]
        code = str(region_code or "").strip().upper()
        if code and code not in {"ALL", "EU", "OTHER"}:
            return code
        return ""

    def _query_tmdb(
        self,
        tmdb: dict[str, Any],
        media_type: str,
        region_code: str,
        ymin: Optional[int],
        ymax: Optional[int],
        min_rating: float,
        genre: str,
        sort: str,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        cache_key = "|".join([
            "tmdb", media_type, region_code, str(ymin), str(ymax),
            _format_number(min_rating), genre, sort, str(page), str(page_size),
            str(tmdb.get("api_base") or ""), str(tmdb.get("source") or ""),
        ])
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        page_i = max(1, int(page))
        size_i = max(1, int(page_size))
        global_start = (page_i - 1) * size_i
        global_end = page_i * size_i
        first_upstream_page = global_start // 20 + 1
        last_upstream_page = max(first_upstream_page, (global_end - 1) // 20 + 1)
        headers = {"Accept": "application/json"}
        bearer = str(tmdb.get("bearer_token") or "").strip()
        api_key = str(tmdb.get("api_key") or "").strip()
        if not bearer and api_key:
            pass
        url = f"{str(tmdb['api_base']).rstrip('/')}/discover/{media_type}"
        combined_results: list[dict[str, Any]] = []
        total_results_raw: Any = None
        total_pages_raw: Any = None
        for upstream_page in range(first_upstream_page, last_upstream_page + 1):
            if str(total_pages_raw or "").isdigit() and upstream_page > int(total_pages_raw):
                break
            params = self._build_tmdb_params(
                media_type, region_code, ymin, ymax, min_rating, genre, sort,
                upstream_page, str(tmdb.get("language") or "zh-CN"),
            )
            if bearer:
                headers["Authorization"] = f"Bearer {bearer}"
            elif api_key:
                params["api_key"] = api_key
            try:
                payload = self._get_json(url, params=params, headers=headers)
            except Exception as exc:
                raise DiscoverError(f"TMDB 榜单查询失败: {exc}") from exc
            if not isinstance(payload, dict):
                raise DiscoverError("TMDB 响应格式非法")
            if total_results_raw is None:
                total_results_raw = payload.get("total_results")
            if total_pages_raw is None:
                total_pages_raw = payload.get("total_pages")
            results = payload.get("results") if isinstance(payload.get("results"), list) else []
            combined_results.extend(item for item in results if isinstance(item, dict))
        offset = global_start - (first_upstream_page - 1) * 20
        window = combined_results[offset:offset + size_i] if offset >= 0 else combined_results[:size_i]

        items: list[dict[str, Any]] = []
        reverse_genre = (
            {v: k for k, v in GENRE_MAP_MOVIE.items()}
            if media_type == "movie"
            else {}
        )
        if media_type == "tv":
            for name, gid in GENRE_MAP_TV.items():
                reverse_genre.setdefault(gid, name)
        image_base = str(tmdb.get("image_base") or TMDB_DEFAULT_IMAGE_BASE).rstrip("/")
        for entry in window:
            tmdb_id = entry.get("id")
            title = str(entry.get("title") or entry.get("name") or "").strip()
            if tmdb_id in (None, "") or not title:
                continue
            date_text = entry.get("release_date") if media_type == "movie" else entry.get("first_air_date")
            poster_path = str(entry.get("poster_path") or "").strip()
            if poster_path.startswith(("http://", "https://")):
                poster = poster_path
            elif poster_path:
                poster = f"{image_base}/{poster_path.lstrip('/')}"
            else:
                poster = ""
            region_value = self._tmdb_region_value(entry, media_type, region_code)
            genre_ids = entry.get("genre_ids") if isinstance(entry.get("genre_ids"), list) else []
            genres = [
                reverse_genre.get(int(gid))
                for gid in genre_ids
                if str(gid).isdigit() and reverse_genre.get(int(gid))
            ]
            items.append({
                "id": str(tmdb_id),
                "source": "tmdb",
                "media_type": media_type,
                "title": title,
                "original_title": str(
                    entry.get("original_title") if media_type == "movie" else entry.get("original_name")
                or ""),
                "year": _year_from_text(date_text),
                "rating": round(_safe_float(entry.get("vote_average")), 1),
                "poster_url": poster,
                "poster_proxy_url": _poster_proxy_url(poster),
                "region": region_value,
                "region_label": REGION_LABELS.get(region_value, region_value),
                "genres": [g for g in genres if g],
                "overview": str(entry.get("overview") or ""),
                "external_url": f"https://www.themoviedb.org/{media_type}/{tmdb_id}",
                "douban_id": "",
                "tmdb_id": str(tmdb_id),
                "episodes_info": "",
                "subscribed": False,
            })

        try:
            total = int(total_results_raw) if total_results_raw is not None else 0
        except (TypeError, ValueError):
            total = 0
        if total_results_raw is None:
            if str(total_pages_raw or "").isdigit():
                total = int(total_pages_raw) * 20
            else:
                total = max(0, global_start + len(items) + (size_i if len(items) >= size_i else 0))
        if total_results_raw is not None:
            has_more = global_end < total
        elif str(total_pages_raw or "").isdigit():
            has_more = global_end < int(total_pages_raw) * 20
        else:
            has_more = len(items) >= size_i
        result = {
            "source": "tmdb",
            "media_type": media_type,
            "page": page_i,
            "page_size": size_i,
            "has_more": bool(has_more),
            "total": int(total),
            "configured": True,
            "setup_hint": "",
            "degraded": False,
            "items": items,
        }
        self._cache_put(cache_key, result)
        return result


# ---------------------------------------------------------------------------
# 海报安全代理
# ---------------------------------------------------------------------------
def _is_ip_literal(host: str) -> bool:
    text = str(host or "").strip().strip("[]").lower()
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        pass
    try:
        socket.inet_aton(text)
        return True
    except (OSError, UnicodeError):
        return False


def _ip_forbidden(ip: Any) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv4Address):
        if ip in ipaddress.ip_network("100.64.0.0/10"):
            return True
    return bool(
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def poster_allowed_hosts(config: Any = None, host_settings: Any = _UNSET) -> set[str]:
    hosts = {"image.tmdb.org", "media.themoviedb.org"}
    tmdb = resolve_tmdb_settings(config, host_settings)
    extra = str(tmdb.get("image_host") or "").strip().lower()
    if extra:
        hosts.add(extra)
    return hosts


def validate_poster_url(
    url: Any,
    *,
    config: Any = None,
    host_settings: Any = _UNSET,
    allowed_hosts: Optional[set[str]] = None,
) -> str:
    """校验海报 URL 协议、白名单与 SSRF 安全，返回规范化 URL。"""
    raw = str(url or "").strip()
    if not raw:
        raise PosterProxyError("缺少 url 参数", 400)
    try:
        parsed = urlparse(raw)
    except Exception as exc:
        raise PosterProxyError(f"图片地址非法: {exc}", 400) from exc
    scheme = (parsed.scheme or "").lower()
    if scheme != "https":
        raise PosterProxyError("海报代理仅允许 https 图片地址", 400)
    if parsed.username or parsed.password:
        raise PosterProxyError("图片地址不允许包含认证信息", 400)
    host = (parsed.hostname or "").strip().strip(".").lower()
    if not host:
        raise PosterProxyError("图片地址缺少主机名", 400)
    try:
        port = parsed.port
    except ValueError as exc:
        raise PosterProxyError("图片地址端口非法", 400) from exc
    if port not in (None, 443):
        raise PosterProxyError("图片地址仅允许标准 443 端口", 403)
    if _is_ip_literal(host):
        raise PosterProxyError("拒绝访问 IP 字面量地址", 403)
    if (
        host in {"localhost", "localhost.localdomain"}
        or host.endswith((".local", ".localhost", ".internal", ".localdomain"))
        or _is_private_host(host, resolve_dns=False)
    ):
        raise PosterProxyError("拒绝访问内网/本地地址", 403)

    whitelist = set(allowed_hosts) if allowed_hosts is not None else poster_allowed_hosts(config, host_settings)
    is_douban = host == "doubanio.com" or host.endswith(".doubanio.com")
    if not is_douban and host not in whitelist:
        raise PosterProxyError(f"域名不在海报白名单内: {host}", 403)

    # DNS 解析后所有 IP 都必须是公网地址（防止 DNS rebinding / 内网解析）
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, OSError, UnicodeError) as exc:
        raise PosterProxyError(f"海报域名解析失败: {host}", 403) from exc
    resolved_ips: list[Any] = []
    for info in infos or []:
        try:
            addr = str(info[4][0]).split("%", 1)[0]
            ip = ipaddress.ip_address(addr)
        except Exception:
            continue
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        resolved_ips.append(ip)
    if not resolved_ips:
        raise PosterProxyError(f"海报域名解析失败: {host}", 403)
    fake_ip_net = ipaddress.ip_network("198.18.0.0/15")
    if all(
        isinstance(ip, ipaddress.IPv4Address) and ip in fake_ip_net for ip in resolved_ips
    ):
        # 代理 fake-IP DNS 环境会把外部白名单域名解析到 198.18.0.0/15；仅对
        # 已通过白名单校验的非本地域名放行，由代理完成真实公网解析。
        return raw
    for ip in resolved_ips:
        if _ip_forbidden(ip):
            raise PosterProxyError(f"目标地址解析到受限 IP: {host}", 403)
    return raw


def _header_value(resp: Any, name: str) -> str:
    headers = getattr(resp, "headers", None)
    if headers is None:
        return ""
    try:
        for key, value in dict(headers).items():
            if str(key).lower() == name.lower():
                return str(value)
    except Exception:
        pass
    return ""


def _validate_poster_response_headers(status_code: int, content_type: str) -> str:
    """在读取响应体前校验状态码与光栅图片 Content-Type，返回规范化媒体类型。"""
    if 300 <= status_code < 400:
        raise PosterProxyError("拒绝跟随重定向请求", 403)
    if status_code < 200 or status_code >= 300:
        raise PosterProxyError(f"海报源站返回 HTTP {status_code}", 502)
    media_type = str(content_type or "").split(";", 1)[0].strip().lower()
    if media_type not in ALLOWED_POSTER_CONTENT_TYPES:
        if media_type == "image/svg+xml":
            raise PosterProxyError("拒绝代理 SVG 图片 (image/svg+xml)", 415)
        if not media_type.startswith("image/"):
            raise PosterProxyError(
                f"响应 Content-Type 非图片类型: {content_type or '空'}", 415
            )
        raise PosterProxyError(f"不支持的图片 Content-Type: {media_type}", 415)
    return media_type


def fetch_poster_image(
    url: Any,
    *,
    http_client: Optional[Any] = None,
    config: Any = None,
    host_settings: Any = _UNSET,
    max_bytes: int = MAX_POSTER_BYTES,
    timeout: float = 10.0,
) -> tuple[bytes, str]:
    """安全拉取白名单海报，返回 ``(content_bytes, content_type)``。"""
    validated = validate_poster_url(url, config=config, host_settings=host_settings)
    host = (urlparse(validated).hostname or "").lower()
    headers = {
        "User-Agent": DOUBAN_USER_AGENT,
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    if host == "doubanio.com" or host.endswith(".doubanio.com"):
        headers["Referer"] = "https://movie.douban.com/"
    limit = max(1, int(max_bytes))
    proxy = ""
    if config is not None:
        try:
            proxy = str(resolve_tmdb_settings(config, host_settings).get("proxy") or "")
        except Exception:
            proxy = ""

    status_code = 0
    content_type = ""
    media_type = ""
    body = b""
    if http_client is not None:
        resp: Any = None
        if hasattr(http_client, "get"):
            try:
                resp = http_client.get(
                    validated, headers=headers, follow_redirects=False,
                    timeout=timeout,
                )
            except TypeError:
                resp = http_client.get(validated, headers=headers)
        elif hasattr(http_client, "request"):
            try:
                resp = http_client.request(
                    "GET", validated, headers=headers, follow_redirects=False,
                    timeout=timeout,
                )
            except TypeError:
                resp = http_client.request("GET", validated, headers=headers)
        elif callable(http_client):
            resp = http_client("GET", validated, headers=headers)
        else:
            raise PosterProxyError("注入的 http_client 不支持 GET 请求", 502)
        if isinstance(resp, dict):
            status_code = int(resp.get("status_code") or 200)
            header_map = resp.get("headers") or {}
            for key, value in dict(header_map).items():
                if str(key).lower() == "content-type":
                    content_type = str(value)
                    break
            media_type = _validate_poster_response_headers(status_code, content_type)
            raw_body = resp.get("content", resp.get("body", b""))
            body = raw_body.encode("utf-8") if isinstance(raw_body, str) else bytes(raw_body or b"")
        else:
            status_code = int(getattr(resp, "status_code", 0) or 0)
            content_type = _header_value(resp, "content-type")
            media_type = _validate_poster_response_headers(status_code, content_type)
            content_length = _header_value(resp, "content-length")
            if content_length.isdigit() and int(content_length) > limit:
                raise PosterProxyError("海报图片超过大小上限", 413)
            iter_bytes = getattr(resp, "iter_bytes", None)
            if callable(iter_bytes):
                chunks: list[bytes] = []
                total = 0
                for chunk in iter_bytes():
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > limit:
                        raise PosterProxyError("海报图片超过大小上限", 413)
                    chunks.append(bytes(chunk))
                body = b"".join(chunks)
            else:
                raw = getattr(resp, "content", None)
                if raw is None:
                    raw = getattr(resp, "text", "")
                body = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw or b"")
    else:
        try:
            import httpx  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise PosterProxyError(f"httpx 不可用: {exc}", 500) from exc
        client_kwargs: dict[str, Any] = {"follow_redirects": False, "timeout": timeout}
        if proxy:
            client_kwargs["proxy"] = proxy
        with httpx.Client(**client_kwargs) as client:
            with client.stream("GET", validated, headers=headers) as resp:
                status_code = int(getattr(resp, "status_code", 0) or 0)
                content_type = _header_value(resp, "content-type")
                # 拿到响应头后先校验状态码与 Content-Type，再流式读取响应体
                media_type = _validate_poster_response_headers(status_code, content_type)
                content_length = _header_value(resp, "content-length")
                if content_length.isdigit() and int(content_length) > limit:
                    raise PosterProxyError("海报图片超过大小上限", 413)
                chunks = []
                total = 0
                for chunk in resp.iter_bytes(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > limit:
                        raise PosterProxyError("海报图片超过大小上限", 413)
                    chunks.append(bytes(chunk))
                body = b"".join(chunks)

    if len(body) > limit:
        raise PosterProxyError("海报图片超过大小上限", 413)
    return body, media_type


__all__ = [
    "DiscoverError",
    "DiscoverService",
    "PosterProxyError",
    "SETUP_HINT_TMDB",
    "TMDB_HOST_SOURCE",
    "get_discover_meta",
    "resolve_tmdb_settings",
    "tmdb_host_status",
    "resolve_year_range",
    "poster_allowed_hosts",
    "validate_poster_url",
    "fetch_poster_image",
]
