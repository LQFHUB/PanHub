# SPDX-License-Identifier: GPL-3.0-or-later
"""豆瓣与 TMDB 榜单客户端、统一过滤函数（严格闭区间边界）。"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional
from urllib.parse import urlparse

from .discover import _UNSET, SETUP_HINT_TMDB, resolve_tmdb_settings
from .http import SearchHttpClient, validate_http_url
from .types import config_value

DOUBAN_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Referer": "https://movie.douban.com/",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/w500"
_YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")


class ChartError(RuntimeError):
    """榜单业务错误，携带契约错误码（4501..4504）。"""

    def __init__(self, message: str, *, code: int = 4504) -> None:
        super().__init__(message)
        self.message = str(message)
        self.code = int(code)


@dataclass(slots=True)
class ChartItem:
    source: str
    chart_key: str
    media_type: str
    title: str
    original_title: str = ""
    year: Optional[int] = None
    tmdb_id: Optional[int] = None
    douban_id: Optional[str] = None
    rating: float = 0.0
    vote_count: int = 0
    poster: str = ""
    overview: str = ""
    url: str = ""
    rank: int = 0
    genre_ids: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "chart_key": self.chart_key,
            "media_type": self.media_type,
            "title": self.title,
            "original_title": self.original_title,
            "year": self.year,
            "tmdb_id": self.tmdb_id,
            "douban_id": self.douban_id,
            "rating": self.rating,
            "vote_count": self.vote_count,
            "poster": self.poster,
            "overview": self.overview,
            "url": self.url,
            "rank": self.rank,
            "genre_ids": list(self.genre_ids or []),
        }


DOUBAN_CHARTS: dict[str, dict[str, str]] = {
    "movie-hot": {"name": "豆瓣热门电影", "media_type": "movie", "type": "movie", "tag": "热门"},
    "movie-latest": {"name": "豆瓣最新电影", "media_type": "movie", "type": "movie", "tag": "最新"},
    "movie-top": {"name": "豆瓣高分电影", "media_type": "movie", "type": "movie", "tag": "豆瓣高分"},
    "movie-top250": {"name": "豆瓣电影 Top250", "media_type": "movie", "type": "movie", "tag": "豆瓣高分"},
    "movie-weekly": {"name": "豆瓣一周口碑电影榜", "media_type": "movie", "type": "movie", "tag": "一周口碑榜"},
    "movie-chinese": {"name": "豆瓣华语电影榜", "media_type": "movie", "type": "movie", "tag": "华语"},
    "movie-western": {"name": "豆瓣欧美电影榜", "media_type": "movie", "type": "movie", "tag": "欧美"},
    "movie-jpkr": {"name": "豆瓣日韩电影榜", "media_type": "movie", "type": "movie", "tag": "日韩"},
    "movie-anime": {"name": "豆瓣动画电影榜", "media_type": "movie", "type": "movie", "tag": "动画"},
    "tv-hot": {"name": "豆瓣热门剧集", "media_type": "tv", "type": "tv", "tag": "热门"},
    "tv-latest": {"name": "豆瓣最新剧集", "media_type": "tv", "type": "tv", "tag": "最新"},
    "tv-top": {"name": "豆瓣高分剧集", "media_type": "tv", "type": "tv", "tag": "豆瓣高分"},
    "tv-anime": {"name": "豆瓣动画剧集", "media_type": "tv", "type": "tv", "tag": "动画"},
    "movie-showing": {"name": "豆瓣正在上映", "media_type": "movie", "type": "movie", "tag": "正在上映"},
    "custom": {"name": "豆瓣自定义榜单", "media_type": "all", "type": "movie", "tag": ""},
}

TMDB_CHARTS: dict[str, dict[str, str]] = {
    "trending": {"name": "TMDB 热门趋势", "media_type": "all", "endpoint": "/trending/all/week"},
    "trending-movie": {"name": "TMDB 热门电影", "media_type": "movie", "endpoint": "/trending/movie/week"},
    "trending-tv": {"name": "TMDB 热门剧集", "media_type": "tv", "endpoint": "/trending/tv/week"},
    "movie-popular": {"name": "TMDB 热门电影", "media_type": "movie", "endpoint": "/movie/popular"},
    "movie-top_rated": {"name": "TMDB 高分电影", "media_type": "movie", "endpoint": "/movie/top_rated"},
    "tv-popular": {"name": "TMDB 热门剧集", "media_type": "tv", "endpoint": "/tv/popular"},
    "tv-top_rated": {"name": "TMDB 高分剧集", "media_type": "tv", "endpoint": "/tv/top_rated"},
    "tv-on_the_air": {"name": "TMDB 正在播出", "media_type": "tv", "endpoint": "/tv/on_the_air"},
    "tv-airing_today": {"name": "TMDB 今日播出", "media_type": "tv", "endpoint": "/tv/airing_today"},
    "discover-movie": {"name": "TMDB 发现电影", "media_type": "movie", "endpoint": "/discover/movie"},
    "discover-tv": {"name": "TMDB 发现剧集", "media_type": "tv", "endpoint": "/discover/tv"},
}
TMDB_CHART_ALIASES = {
    "movie-top": "movie-top_rated",
    "tv-top": "tv-top_rated",
    "popular-movie": "movie-popular",
    "popular-tv": "tv-popular",
}

_FRODO_ENDPOINTS = {
    "movie-showing": "movie/in_theaters",
    "movie-top250": "movie/top250",
    "movie-hot": "movie/top250",
    "tv-top": "tv/top250",
    "tv-top250": "tv/top250",
}


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on", "是"}:
        return True
    if text in {"0", "false", "no", "off", "否", ""}:
        return False
    return default


def _as_optional_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return None


def _as_optional_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _as_keyword_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[,，\n]", value) if part.strip()]
    if isinstance(value, Iterable):
        out: list[str] = []
        for item in value:
            text = str(item or "").strip()
            if text:
                out.append(text)
        return out
    return []


def normalize_chart_filters(filters: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """规范化 filters，兼容别名 min_year/min_vote 并统一空值。"""
    raw = dict(filters or {})
    normalized: dict[str, Any] = dict(raw)

    year_min_raw = raw.get("year_min", raw.get("min_year"))
    year_max_raw = raw.get("year_max", raw.get("max_year"))
    rating_raw = raw.get("min_rating", raw.get("min_vote"))
    year_min_val = _as_optional_int(year_min_raw)
    year_max_val = _as_optional_int(year_max_raw)
    # 0 或负数年份无意义，按未设置处理，与默认值语义一致
    normalized["year_min"] = year_min_val if (year_min_val is not None and year_min_val > 0) else None
    normalized["year_max"] = year_max_val if (year_max_val is not None and year_max_val > 0) else None
    normalized["min_rating"] = _as_optional_float(rating_raw)
    normalized["allow_unrated"] = _as_bool(raw.get("allow_unrated"), False)
    normalized["allow_missing_year"] = _as_bool(raw.get("allow_missing_year"), False)
    normalized["include_keywords"] = _as_keyword_list(raw.get("include_keywords"))
    normalized["exclude_keywords"] = _as_keyword_list(raw.get("exclude_keywords"))
    genre_raw = raw.get("genre_ids", raw.get("with_genres"))
    genre_ids: list[int] = []
    if isinstance(genre_raw, str):
        genre_items = [p for p in re.split(r"[,|\s]+", genre_raw) if p]
    elif isinstance(genre_raw, Iterable):
        genre_items = list(genre_raw)
    elif genre_raw in (None, ""):
        genre_items = []
    else:
        genre_items = [genre_raw]
    for entry in genre_items:
        try:
            value = int(str(entry).strip())
        except (TypeError, ValueError):
            continue
        if value not in genre_ids:
            genre_ids.append(value)
    normalized["genre_ids"] = genre_ids
    normalized["vote_count_gte"] = _as_optional_int(raw.get("vote_count_gte"))
    if "media_type" in raw:
        normalized["media_type"] = str(raw.get("media_type") or "all").lower()
    for alias in ("min_year", "max_year", "min_vote", "with_genres"):
        normalized.pop(alias, None)
    return normalized


def filter_chart_items(
    items: Iterable[ChartItem],
    *,
    media_type: str = "all",
    year_min: Optional[int] = None,
    year_max: Optional[int] = None,
    min_rating: Optional[float] = None,
    allow_unrated: bool = False,
    allow_missing_year: bool = False,
    include_keywords: Optional[Iterable[str]] = None,
    exclude_keywords: Optional[Iterable[str]] = None,
    genre_ids: Optional[Iterable[int] | str | int] = None,
    vote_count_gte: Optional[int] = None,
    limit: Optional[int] = 20,
) -> list[ChartItem]:
    """统一榜单过滤（严格闭区间）：

    - media_type: all/movie/tv；
    - year_min/year_max: 闭区间 ``year_min <= year <= year_max``，任意一侧可为 None；
      设置任一侧时默认过滤无年份条目（``allow_missing_year=True`` 放行）；
    - min_rating: 闭区间 ``rating >= min_rating``（无评分视为 rating<=0 或 None）；
      仅当 ``min_rating > 0`` 时默认过滤无评分条目，``allow_unrated=True`` 放行；
    - include_keywords 任一命中（OR），exclude_keywords 任一命中即排除；
    - limit 为最终截断条数（None 表示不截断）。
    """
    media = str(media_type or "all").strip().lower()
    include = [str(k).strip().lower() for k in (include_keywords or []) if str(k).strip()]
    exclude = [str(k).strip().lower() for k in (exclude_keywords or []) if str(k).strip()]
    year_min_i = _as_optional_int(year_min)
    year_max_i = _as_optional_int(year_max)
    min_rating_f = _as_optional_float(min_rating)
    year_filter_active = year_min_i is not None or year_max_i is not None
    rating_filter_positive = min_rating_f is not None and min_rating_f > 0
    if genre_ids in (None, "", []):
        genre_filter: list[int] = []
    elif isinstance(genre_ids, str):
        genre_filter = [int(p) for p in re.split(r"[,|\s]+", genre_ids) if str(p).strip().isdigit()]
    elif isinstance(genre_ids, Iterable):
        genre_filter = []
        for entry in genre_ids:
            try:
                genre_filter.append(int(entry))
            except (TypeError, ValueError):
                continue
    else:
        try:
            genre_filter = [int(genre_ids)]
        except (TypeError, ValueError):
            genre_filter = []
    vote_count_min = _as_optional_int(vote_count_gte)
    if vote_count_min is not None and vote_count_min <= 0:
        vote_count_min = None

    result: list[ChartItem] = []
    for item in items or ():
        if item is None:
            continue
        item_media = str(item.media_type or "").strip().lower()
        if media in {"movie", "tv"} and item_media != media:
            continue

        # 年份：严格闭区间 + 无年份策略
        item_year = _as_optional_int(item.year)
        if year_filter_active:
            if item_year is None:
                if not allow_missing_year:
                    continue
            else:
                if year_min_i is not None and item_year < year_min_i:
                    continue
                if year_max_i is not None and item_year > year_max_i:
                    continue

        # 评分：严格闭区间 + 无评分策略
        raw_rating_f = _as_optional_float(item.rating)
        is_unrated = raw_rating_f is None or raw_rating_f <= 0
        if rating_filter_positive:
            if is_unrated:
                if not allow_unrated:
                    continue
            else:
                if raw_rating_f < float(min_rating_f):  # type: ignore[operator,arg-type]
                    continue

        # 类型（TMDB genre_ids 后置过滤，要求全部命中）
        if genre_filter:
            raw_genres = getattr(item, "genre_ids", None) or []
            item_genres: set[int] = set()
            for entry in raw_genres:
                try:
                    item_genres.add(int(entry))
                except (TypeError, ValueError):
                    continue
            if not all(g in item_genres for g in genre_filter):
                continue

        # 评分人数下限（后置过滤）
        if vote_count_min is not None:
            try:
                item_vote_count = int(getattr(item, "vote_count", 0) or 0)
            except (TypeError, ValueError):
                item_vote_count = 0
            if item_vote_count < vote_count_min:
                continue

        # 关键词
        if include or exclude:
            haystack = " ".join([
                str(item.title or ""),
                str(item.original_title or ""),
                str(item.overview or ""),
            ]).lower()
            if include and not any(k in haystack for k in include):
                continue
            if exclude and any(k in haystack for k in exclude):
                continue
        result.append(item)

    if limit is not None:
        try:
            limit_i = max(0, int(limit))
        except (TypeError, ValueError):
            limit_i = len(result)
        result = result[:limit_i]
    return result


def _apply_default_filters(filters: Optional[dict[str, Any]], config: Any) -> dict[str, Any]:
    base = dict(filters or {})
    if "year_min" not in base and "min_year" not in base:
        raw_year = config_value(config, "charts", "year_min", None)
        if raw_year in (None, ""):
            raw_year = config_value(config, "charts", "min_year", 0)
        try:
            default_min_year = int(raw_year or 0)
        except (TypeError, ValueError):
            default_min_year = 0
        if default_min_year > 0:
            base["year_min"] = default_min_year
    if "year_max" not in base and "max_year" not in base:
        raw_max = config_value(config, "charts", "year_max", None)
        if raw_max in (None, ""):
            raw_max = config_value(config, "charts", "max_year", 0)
        try:
            default_max_year = int(raw_max or 0)
        except (TypeError, ValueError):
            default_max_year = 0
        if default_max_year > 0:
            base["year_max"] = default_max_year
    if "min_rating" not in base and "min_vote" not in base:
        raw_rating = config_value(config, "charts", "min_rating", None)
        if raw_rating in (None, ""):
            raw_rating = config_value(config, "charts", "min_vote", 0.0)
        try:
            default_min_rating = float(raw_rating or 0.0)
        except (TypeError, ValueError):
            default_min_rating = 0.0
        if default_min_rating > 0:
            base["min_rating"] = default_min_rating
    return base


class DoubanChartClient:
    CHARTS = DOUBAN_CHARTS
    SEARCH_SUBJECTS_URL = "https://movie.douban.com/j/search_subjects"
    FRODO_BASE = "https://frodo.douban.com/api/v2"

    def __init__(self, config: Any, http: Optional[SearchHttpClient] = None) -> None:
        self.config = config
        self.mode = str(config_value(config, "charts", "douban_mode", "search_subjects") or "search_subjects").strip()
        self.frodo_api_key = str(config_value(config, "charts", "douban_frodo_api_key", "") or "").strip()
        self.rsshub_base = str(config_value(config, "charts", "douban_rsshub_base", "") or "").strip().rstrip("/")
        proxy = str(
            config_value(config, "charts", "http_proxy", "")
            or config_value(config, "search", "http_proxy", "")
            or ""
        ).strip()
        self.http = http or SearchHttpClient(timeout=20.0, proxy=proxy)

    # ------------------------------------------------------------------
    def _allowed_domains(self) -> list[str]:
        domains = ["douban.com"]
        if self.rsshub_base:
            try:
                host = (urlparse(self.rsshub_base).hostname or "").lower()
                if host:
                    domains.append(host)
            except Exception:
                pass
        return domains

    def validate_custom_url(self, url: str) -> str:
        raw = str(url or "").strip()
        if not raw:
            raise ChartError("自定义榜单地址不能为空", code=4502)
        if raw.lower().startswith("file:"):
            raise ChartError("拒绝 file:// 协议", code=4502)
        try:
            return validate_http_url(raw, allowed_domains=self._allowed_domains(), allow_subdomains=True)
        except ValueError as exc:
            raise ChartError(f"自定义榜单地址不安全: {exc}", code=4502) from exc

    def _frodo_enabled(self) -> bool:
        return self.mode == "frodo" and bool(self.frodo_api_key)

    @staticmethod
    def _parse_rate(value: Any) -> float:
        try:
            if value is None or value == "":
                return 0.0
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _extract_year(item: dict[str, Any]) -> Optional[int]:
        for key in ("year", "release_year"):
            raw = item.get(key)
            if raw not in (None, ""):
                try:
                    return int(str(raw)[:4])
                except (TypeError, ValueError):
                    pass
        for key in ("title", "original_title", "release_date"):
            m = _YEAR_RE.search(str(item.get(key) or ""))
            if m:
                return int(m.group(1))
        return None

    def _parse_search_subjects(
        self, payload: Any, chart_key: str, meta: dict[str, str], subject_type: str = "",
    ) -> list[ChartItem]:
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception as exc:
                raise ChartError(f"豆瓣榜单响应非法: {exc}", code=4504) from exc
        if not isinstance(payload, dict):
            raise ChartError("豆瓣榜单响应格式非法", code=4504)
        subjects = payload.get("subjects")
        if not isinstance(subjects, list):
            subjects = payload.get("items") if isinstance(payload.get("items"), list) else []
        items: list[ChartItem] = []
        for idx, subject in enumerate(subjects, start=1):
            if not isinstance(subject, dict):
                continue
            title = str(subject.get("title") or "").strip()
            if not title:
                continue
            douban_id = str(subject.get("id") or "").strip()
            url = str(subject.get("url") or "").strip()
            if not url and douban_id:
                url = f"https://movie.douban.com/subject/{douban_id}/"
            poster_raw = subject.get("cover")
            if not poster_raw:
                pic = subject.get("pic")
                if isinstance(pic, dict):
                    poster_raw = pic.get("large") or pic.get("normal") or pic.get("medium") or ""
                elif pic:
                    poster_raw = str(pic)
            poster = str(poster_raw or "").strip()
            meta_media = meta.get("media_type")
            if meta_media in {"movie", "tv"}:
                media = meta_media
            elif subject_type in {"movie", "tv"}:
                media = subject_type
            elif str(subject.get("type") or "").strip().lower() in {"movie", "tv"}:
                media = str(subject.get("type")).strip().lower()
            else:
                media = "movie"
            items.append(ChartItem(
                source="douban",
                chart_key=chart_key,
                media_type=media,
                title=title,
                original_title=str(subject.get("original_title") or "").strip(),
                year=self._extract_year(subject),
                douban_id=douban_id or None,
                rating=self._parse_rate(subject.get("rate") if subject.get("rate") is not None else subject.get("rating")),
                vote_count=int(subject.get("vote_count") or 0) if str(subject.get("vote_count") or "").isdigit() else 0,
                poster=poster,
                overview=str(subject.get("intro") or subject.get("overview") or "").strip(),
                url=url,
                rank=idx,
            ))
        return items

    def _parse_frodo(
        self, payload: Any, chart_key: str, meta: dict[str, str], endpoint: str,
        subject_type: str = "",
    ) -> list[ChartItem]:
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception as exc:
                raise ChartError(f"豆瓣 frodo 响应非法: {exc}", code=4504) from exc
        if not isinstance(payload, dict):
            raise ChartError("豆瓣 frodo 响应格式非法", code=4504)
        subjects = payload.get("subjects") or payload.get("items") or []
        if not isinstance(subjects, list):
            subjects = []
        # 某些接口返回 {data: [...]}
        if not subjects and isinstance(payload.get("data"), list):
            subjects = payload["data"]
        items: list[ChartItem] = []
        default_media = meta.get("media_type") if meta.get("media_type") in {"movie", "tv"} else (
            "tv" if endpoint.startswith("tv/") else "movie"
        )
        if str(subject_type or "").strip().lower() in {"movie", "tv"}:
            default_media = str(subject_type).strip().lower()
        for idx, subject in enumerate(subjects, start=1):
            if not isinstance(subject, dict):
                continue
            title = str(subject.get("title") or "").strip()
            if not title:
                continue
            rating_obj = subject.get("rating")
            rating = 0.0
            vote_count = 0
            if isinstance(rating_obj, dict):
                rating = self._parse_rate(rating_obj.get("value"))
                try:
                    vote_count = int(rating_obj.get("count") or 0)
                except (TypeError, ValueError):
                    vote_count = 0
            else:
                rating = self._parse_rate(rating_obj if rating_obj is not None else subject.get("rate"))
            pic = subject.get("pic")
            poster = ""
            if isinstance(pic, dict):
                poster = str(pic.get("large") or pic.get("normal") or "").strip()
            elif pic:
                poster = str(pic)
            douban_id = str(subject.get("id") or "").strip()
            url = str(subject.get("url") or "").strip()
            if url and url.startswith("/"):
                url = "https://movie.douban.com" + url
            if not url and douban_id:
                url = f"https://movie.douban.com/subject/{douban_id}/"
            year = self._extract_year(subject)
            items.append(ChartItem(
                source="douban",
                chart_key=chart_key,
                media_type=str(subject.get("type") or default_media),
                title=title,
                original_title=str(subject.get("original_title") or "").strip(),
                year=year,
                douban_id=douban_id or None,
                rating=rating,
                vote_count=vote_count,
                poster=poster,
                overview=str(subject.get("intro") or subject.get("card_subtitle") or "").strip(),
                url=url,
                rank=idx,
            ))
        return items

    def _fetch_search_subjects(
        self, chart_key: str, meta: dict[str, str], limit: int, *, tag: str = "", media_type: str = "",
    ) -> list[ChartItem]:
        subject_type = media_type or meta.get("type") or "movie"
        tag_value = tag or meta.get("tag") or "热门"
        params = {
            "type": subject_type,
            "tag": tag_value,
            "page_limit": max(1, int(limit or 20)),
            "page_start": 0,
        }
        try:
            text = self.http.get_text(
                self.SEARCH_SUBJECTS_URL, params=params, headers=DOUBAN_BROWSER_HEADERS,
            )
        except Exception as exc:
            raise ChartError(f"豆瓣榜单抓取失败: {exc}", code=4504) from exc
        return self._parse_search_subjects(text, chart_key, meta, subject_type=subject_type)

    def _fetch_frodo(
        self, chart_key: str, meta: dict[str, str], limit: int, endpoint: str,
    ) -> list[ChartItem]:
        if not self.frodo_api_key:
            raise ChartError("未配置豆瓣 frodo API Key", code=4503)
        url = f"{self.FRODO_BASE}/{endpoint.lstrip('/')}"
        headers = {
            "User-Agent": "MicroMessenger/7.0.20 (iPhone; iOS 15.0; Scale/3.00)",
            "Referer": "https://m.douban.com/",
        }
        params = {"apiKey": self.frodo_api_key, "start": 0, "count": max(1, int(limit or 20))}
        try:
            text = self.http.get_text(url, params=params, headers=headers)
        except Exception as exc:
            raise ChartError(f"豆瓣 frodo 榜单抓取失败: {exc}", code=4504) from exc
        return self._parse_frodo(text, chart_key, meta, endpoint)

    def _fetch_custom(
        self, chart_key: str, meta: dict[str, str], limit: int, filters: dict[str, Any],
        media_type: str = "all",
    ) -> list[ChartItem]:
        custom_url = str(filters.get("custom_url") or filters.get("url") or "").strip()
        custom_tag = str(filters.get("tag") or filters.get("custom_tag") or "").strip()
        media_hint = str(media_type or "all").strip().lower()
        subject_type = str(
            filters.get("type")
            or (media_hint if media_hint in {"movie", "tv"} else "")
            or meta.get("type")
            or "movie"
        ).strip() or "movie"
        if subject_type not in {"movie", "tv"}:
            subject_type = "movie"
        if custom_url:
            safe_url = self.validate_custom_url(custom_url)
            try:
                try:
                    text = self.http.get_text(
                        safe_url, headers=DOUBAN_BROWSER_HEADERS,
                        allowed_domains=self._allowed_domains(),
                    )
                except TypeError:
                    text = self.http.get_text(safe_url, headers=DOUBAN_BROWSER_HEADERS)
            except Exception as exc:
                raise ChartError(f"自定义豆瓣榜单抓取失败: {exc}", code=4504) from exc
            try:
                payload = json.loads(text)
            except Exception as exc:
                raise ChartError(f"自定义豆瓣榜单响应非法: {exc}", code=4504) from exc
            if isinstance(payload, dict) and ("subjects" in payload or "items" in payload):
                # 判断是否 frodo 结构（含 year/rating 对象）
                subjects = payload.get("subjects") or payload.get("items") or []
                sample = next((s for s in subjects if isinstance(s, dict)), {})
                if isinstance(sample.get("rating"), dict) or "year" in sample:
                    return self._parse_frodo(
                        payload, chart_key, meta, "movie/in_theaters", subject_type=subject_type,
                    )
                return self._parse_search_subjects(
                    payload, chart_key, meta, subject_type=subject_type,
                )
            raise ChartError("自定义豆瓣榜单响应缺少 subjects", code=4504)
        if custom_tag:
            return self._fetch_search_subjects(
                chart_key, meta, limit, tag=custom_tag, media_type=subject_type,
            )
        raise ChartError("自定义豆瓣榜单需要 custom_url 或 tag", code=4502)

    def fetch(
        self,
        chart_key: str,
        *,
        limit: int = 20,
        media_type: str = "all",
        filters: Optional[dict[str, Any]] = None,
    ) -> list[ChartItem]:
        key = str(chart_key or "").strip()
        if key not in self.CHARTS:
            raise ChartError(f"不支持的豆瓣榜单: {key}", code=4502)
        meta = self.CHARTS[key]
        limit_i = max(1, int(limit or 20))
        if key == "movie-showing" and not self._frodo_enabled():
            raise ChartError("movie-showing 需要 douban_mode=frodo 且配置 douban_frodo_api_key", code=4503)

        normalized_filters = normalize_chart_filters(_apply_default_filters(filters, self.config))
        effective_media = str(media_type or "all").strip().lower()
        if effective_media == "all" and normalized_filters.get("media_type"):
            effective_media = str(normalized_filters.get("media_type")).lower()

        if key == "custom":
            items = self._fetch_custom(
                key, meta, limit_i, normalized_filters, media_type=effective_media
            )
        elif self._frodo_enabled() and key in _FRODO_ENDPOINTS:
            endpoint = _FRODO_ENDPOINTS[key]
            items = self._fetch_frodo(key, meta, limit_i, endpoint)
        else:
            items = self._fetch_search_subjects(key, meta, limit_i)

        return filter_chart_items(
            items,
            media_type=effective_media,
            year_min=normalized_filters.get("year_min"),
            year_max=normalized_filters.get("year_max"),
            min_rating=normalized_filters.get("min_rating"),
            allow_unrated=normalized_filters.get("allow_unrated", False),
            allow_missing_year=normalized_filters.get("allow_missing_year", False),
            include_keywords=normalized_filters.get("include_keywords"),
            exclude_keywords=normalized_filters.get("exclude_keywords"),
            genre_ids=normalized_filters.get("genre_ids"),
            vote_count_gte=normalized_filters.get("vote_count_gte"),
            limit=normalized_filters.get("limit", limit_i),
        )

    def catalog(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        frodo = self._frodo_enabled()
        for key, meta in self.CHARTS.items():
            requires_api_key = key == "movie-showing"
            if requires_api_key and not frodo:
                continue
            out.append({
                "source": "douban",
                "chart_key": key,
                "name": meta.get("name", key),
                "media_type": meta.get("media_type", "all"),
                "requires_api_key": requires_api_key,
            })
        return out


class TmdbChartClient:
    CHARTS = TMDB_CHARTS
    DEFAULT_API_BASE = "https://api.themoviedb.org/3"

    def __init__(
        self,
        config: Any,
        http: Optional[SearchHttpClient] = None,
        *,
        host_settings: Any = _UNSET,
    ) -> None:
        self.config = config
        self.host_settings = host_settings
        self.http = http
        self._resolved: dict[str, Any] = {}
        self._refresh_tmdb_settings()

    def _refresh_tmdb_settings(self) -> dict[str, Any]:
        """每次调用动态解析宿主 MoviePilot TMDB 配置（历史插件字段不生效）。"""
        try:
            tmdb = resolve_tmdb_settings(self.config, self.host_settings)
        except Exception:
            tmdb = {
                "api_key": "", "bearer_token": "", "api_base": self.DEFAULT_API_BASE,
                "language": "zh-CN", "region": "CN", "proxy": "", "configured": False,
            }
        self._resolved = tmdb
        self.api_key = str(tmdb.get("api_key") or "").strip()
        self.bearer_token = str(tmdb.get("bearer_token") or "").strip()
        self.api_base = str(tmdb.get("api_base") or self.DEFAULT_API_BASE).strip().rstrip("/")
        self.api_key = str(tmdb.get("api_key") or "").strip()
        self.language = str(
            config_value(self.config, "charts", "tmdb_language", "")
            or tmdb.get("language")
            or "zh-CN"
        ).strip()
        self.region = str(
            config_value(self.config, "charts", "tmdb_region", "") or "CN"
        ).strip()
        if self.http is None:
            self.http = SearchHttpClient(timeout=20.0, proxy=str(tmdb.get("proxy") or ""))
        return tmdb

    def is_configured(self) -> bool:
        self._refresh_tmdb_settings()
        return bool(self.api_key or self.bearer_token)

    def _validate_base(self) -> str:
        try:
            validate_http_url(self.api_base)
        except ValueError as exc:
            raise ChartError(f"TMDB API 地址无效: {exc}", code=4504) from exc
        return self.api_base

    @staticmethod
    def _parse_year(date_text: Any) -> Optional[int]:
        s = str(date_text or "").strip()
        if len(s) >= 4 and s[:4].isdigit():
            return int(s[:4])
        m = _YEAR_RE.search(s)
        return int(m.group(1)) if m else None

    @staticmethod
    def _parse_rating(value: Any) -> float:
        try:
            if value is None:
                return 0.0
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    def _build_params(self, meta: dict[str, str], endpoint: str, filters: dict[str, Any]) -> dict[str, Any]:
        params: dict[str, Any] = {
            "language": str(filters.get("language") or self.language or "zh-CN"),
            "page": int(filters.get("page") or 1),
        }
        region = str(filters.get("region") or self.region or "").strip()
        if region:
            params["region"] = region
        min_rating = filters.get("min_rating")
        year_min = filters.get("year_min")
        year_max = filters.get("year_max")
        is_tv = meta.get("media_type") == "tv" or endpoint.startswith(("/tv", "/discover/tv"))

        if endpoint.startswith("/discover/"):
            params.setdefault("sort_by", str(filters.get("sort_by") or "popularity.desc"))
            vote_count_gte = filters.get("vote_count_gte")
            if vote_count_gte not in (None, ""):
                params["vote_count.gte"] = int(vote_count_gte)
            if min_rating is not None and float(min_rating) > 0:
                params["vote_average.gte"] = float(min_rating)
            genre_ids = filters.get("genre_ids") or filters.get("with_genres")
            if genre_ids not in (None, "", []):
                if isinstance(genre_ids, (list, tuple)):
                    params["with_genres"] = ",".join(str(g) for g in genre_ids)
                else:
                    params["with_genres"] = str(genre_ids)
            date_gte_key = "first_air_date.gte" if is_tv else "primary_release_date.gte"
            date_lte_key = "first_air_date.lte" if is_tv else "primary_release_date.lte"
            if year_min is not None:
                params[date_gte_key] = f"{int(year_min):04d}-01-01"
            if year_max is not None:
                params[date_lte_key] = f"{int(year_max):04d}-12-31"
            if filters.get("sort_by") == "vote_average.desc" and "vote_count.gte" not in params:
                params["vote_count.gte"] = int(filters.get("vote_count_gte") or 100)
        return params

    def fetch(
        self,
        chart_key: str,
        *,
        limit: int = 20,
        media_type: str = "all",
        filters: Optional[dict[str, Any]] = None,
    ) -> list[ChartItem]:
        key = str(chart_key or "").strip()
        key = TMDB_CHART_ALIASES.get(key, key)
        if key not in self.CHARTS:
            raise ChartError(f"不支持的 TMDB 榜单: {key}", code=4502)
        self._refresh_tmdb_settings()
        if not (self.api_key or self.bearer_token):
            raise ChartError(SETUP_HINT_TMDB, code=4503)
        meta = self.CHARTS[key]
        base = self._validate_base()
        limit_i = max(1, int(limit or 20))
        normalized_filters = normalize_chart_filters(_apply_default_filters(filters, self.config))
        endpoint = meta["endpoint"]
        params = self._build_params(meta, endpoint, normalized_filters)
        headers = {"Accept": "application/json"}
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        elif self.api_key:
            params["api_key"] = self.api_key
        try:
            payload = self.http.request_json("GET", f"{base}{endpoint}", params=params, headers=headers)
        except Exception as exc:
            if isinstance(exc, ChartError):
                raise
            raise ChartError(f"TMDB 榜单抓取失败: {exc}", code=4504) from exc
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception as exc:
                raise ChartError(f"TMDB 榜单响应非法: {exc}", code=4504) from exc
        if not isinstance(payload, dict):
            raise ChartError("TMDB 榜单响应格式非法", code=4504)
        results = payload.get("results")
        if not isinstance(results, list):
            results = []
        items: list[ChartItem] = []
        for idx, entry in enumerate(results, start=1):
            if not isinstance(entry, dict):
                continue
            item_media = str(entry.get("media_type") or meta.get("media_type") or "").strip().lower()
            if item_media == "all":
                item_media = "movie" if (entry.get("title") or entry.get("release_date")) else "tv"
            if item_media not in {"movie", "tv"}:
                # trending/all 可能包含 person，跳过
                continue
            title = str(entry.get("title") or entry.get("name") or "").strip()
            if not title:
                continue
            original_title = str(entry.get("original_title") or entry.get("original_name") or "").strip()
            date_value = entry.get("release_date") or entry.get("first_air_date") or ""
            year = self._parse_year(date_value)
            tmdb_id_raw = entry.get("id")
            try:
                tmdb_id = int(tmdb_id_raw) if tmdb_id_raw is not None else None
            except (TypeError, ValueError):
                tmdb_id = None
            poster_path = str(entry.get("poster_path") or "").strip()
            if poster_path and not poster_path.startswith("http"):
                poster_path = f"{TMDB_IMAGE_BASE}{poster_path if poster_path.startswith('/') else '/' + poster_path}"
            try:
                vote_count = int(entry.get("vote_count") or 0)
            except (TypeError, ValueError):
                vote_count = 0
            raw_genre_ids = entry.get("genre_ids")
            if not isinstance(raw_genre_ids, list):
                genres = entry.get("genres")
                raw_genre_ids = [
                    g.get("id") for g in genres if isinstance(g, dict)
                ] if isinstance(genres, list) else []
            genre_ids: list[int] = []
            for genre in raw_genre_ids or []:
                try:
                    genre_ids.append(int(genre))
                except (TypeError, ValueError):
                    continue
            url = str(entry.get("url") or "").strip()
            if not url and tmdb_id is not None:
                url = f"https://www.themoviedb.org/{item_media}/{tmdb_id}"
            items.append(ChartItem(
                source="tmdb",
                chart_key=key,
                media_type=item_media,
                title=title,
                original_title=original_title,
                year=year,
                tmdb_id=tmdb_id,
                rating=self._parse_rating(entry.get("vote_average")),
                vote_count=vote_count,
                poster=poster_path,
                overview=str(entry.get("overview") or "").strip(),
                url=url,
                rank=idx,
                genre_ids=genre_ids,
            ))

        effective_media = str(media_type or "all").strip().lower()
        if effective_media == "all" and normalized_filters.get("media_type"):
            effective_media = str(normalized_filters.get("media_type")).lower()
        has_genre_data = any(
            isinstance(entry, dict) and ("genre_ids" in entry or "genres" in entry)
            for entry in results
        )
        genre_filter = normalized_filters.get("genre_ids") if has_genre_data else None
        return filter_chart_items(
            items,
            media_type=effective_media,
            year_min=normalized_filters.get("year_min"),
            year_max=normalized_filters.get("year_max"),
            min_rating=normalized_filters.get("min_rating"),
            allow_unrated=normalized_filters.get("allow_unrated", False),
            allow_missing_year=normalized_filters.get("allow_missing_year", False),
            include_keywords=normalized_filters.get("include_keywords"),
            exclude_keywords=normalized_filters.get("exclude_keywords"),
            genre_ids=genre_filter,
            vote_count_gte=normalized_filters.get("vote_count_gte"),
            limit=normalized_filters.get("limit", limit_i),
        )

    def catalog(self) -> list[dict[str, Any]]:
        return [
            {
                "source": "tmdb",
                "chart_key": key,
                "name": meta.get("name", key),
                "media_type": meta.get("media_type", "all"),
                "requires_api_key": False,
            }
            for key, meta in self.CHARTS.items()
        ]


__all__ = [
    "ChartError",
    "ChartItem",
    "DoubanChartClient",
    "TmdbChartClient",
    "DOUBAN_CHARTS",
    "TMDB_CHARTS",
    "filter_chart_items",
    "normalize_chart_filters",
]
