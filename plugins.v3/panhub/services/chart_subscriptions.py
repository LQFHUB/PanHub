# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub Phase 2 榜单订阅服务。

职责：
- 榜单目录/预览（试跑不落库，过滤条件精准透传给榜单客户端）；
- 榜单订阅 CRUD（``filters`` 规范化排序后计算去重键）；
- 同步：逐条写 ``chart_sync_logs``（running -> success/partial/failed），
  与现有 ``subscriptions`` 及资产库 ``has_asset_matching(title, year)`` 自动去重，
  按 ``limit_count`` 限额创建订阅，可选立即执行搜索/转存并汇总通知；
- 单个榜单抓取失败不中断其他榜单。
"""
from __future__ import annotations

import hashlib
import inspect
import json
import time
from typing import Any, Callable, Optional

from ..search.charts import (
    DOUBAN_CHARTS,
    TMDB_CHART_ALIASES,
    TMDB_CHARTS,
    ChartError,
    ChartItem,
    DoubanChartClient,
    TmdbChartClient,
    filter_chart_items,
    normalize_chart_filters,
)
from ..search.discover import (
    DiscoverService,
    SETUP_HINT_TMDB,
    resolve_tmdb_settings,
    tmdb_host_status,
)
from ..search.matching import infer_media_type
from .subscriptions import (
    SubscriptionError,
    SubscriptionService,
    subscription_dedupe_key,
)

try:  # 相对导入（作为插件包加载）
    from ..core.logging import logger
except ImportError:  # pragma: no cover - 兼容插件目录直接加入 sys.path
    from core.logging import logger


VALID_MEDIA_TYPES = {"all", "movie", "tv"}
VALID_SOURCES = {"douban", "tmdb"}
_CHARTS_CONFIG_DEFAULTS = {
    "enabled": False,
    "cron": "0 8 * * *",
    "tmdb_api_base": "https://api.themoviedb.org/3",
    "douban_mode": "search_subjects",
    "douban_frodo_api_key": "",
    "auto_subscribe": True,
    "auto_transfer": True,
    "run_after_sync": False,
    "min_rating": 0.0,
    "year_min": None,
    "year_max": None,
    "limit": 20,
    "media_type": "all",
    "notify": True,
}


class ChartSubscriptionError(RuntimeError):
    """榜单订阅业务错误，携带契约错误码（4501..4505 / 4404）。"""

    def __init__(self, message: str, code: int = 4501) -> None:
        super().__init__(str(message))
        self.message = str(message)
        self.code = int(code)


def _now() -> int:
    return int(time.time())


def _section(config: Any, name: str) -> dict[str, Any]:
    if config is None:
        return {}
    if isinstance(config, dict):
        sec = config.get(name)
    else:
        sec = getattr(config, name, None)
    if sec is None:
        return {}
    if isinstance(sec, dict):
        return dict(sec)
    dump = getattr(sec, "model_dump", None)
    if callable(dump):
        try:
            return dict(dump())
        except Exception:
            pass
    if hasattr(sec, "__dict__"):
        return {k: v for k, v in vars(sec).items() if not k.startswith("_")}
    return {}


def _cfg(config: Any, section: str, key: str, default: Any = None) -> Any:
    value = _section(config, section).get(key, default)
    return default if value is None else value


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _canonical_filters(filters: dict[str, Any]) -> str:
    return json.dumps(filters or {}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _validate_target_path(value: Any) -> str:
    raw = str(value or "")
    if not raw:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ChartSubscriptionError(f"目标路径非法（不允许控制字符）: {raw!r}", 4501)
    path = raw.strip()
    if not path:
        return ""
    if not path.startswith("/") or ".." in path or "\\" in path:
        raise ChartSubscriptionError(
            f"目标路径非法（必须以 / 开头且不含路径穿越）: {path}", 4501
        )
    return path


class ChartSubscriptionService:
    """榜单订阅 CRUD、预览、同步与日志服务。"""

    def __init__(
        self,
        config: Any,
        store: Any,
        subscription_service: SubscriptionService,
        *,
        douban_client: Optional[Any] = None,
        tmdb_client: Optional[Any] = None,
        discover_service: Optional[Any] = None,
        notification: Optional[Callable[[str, str, str], None]] = None,
    ) -> None:
        self.config = config
        self.store = store
        self.subscription_service = subscription_service
        self.douban = douban_client if douban_client is not None else DoubanChartClient(config)
        self.tmdb = tmdb_client if tmdb_client is not None else TmdbChartClient(config)
        self.discover = discover_service if discover_service is not None else DiscoverService(config)
        self.notification = notification
        try:
            self.store.ensure_initialized()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 配置 / 通知
    # ------------------------------------------------------------------
    @property
    def charts_config(self) -> dict[str, Any]:
        merged = dict(_CHARTS_CONFIG_DEFAULTS)
        merged.update(_section(self.config, "charts"))
        return merged

    def _notify(self, title: str, text: str) -> None:
        if self.notification is None:
            return
        if not bool(_cfg(self.config, "notify", "enabled", True)):
            return
        if not bool(self.charts_config.get("notify", True)):
            return
        mtype = str(_cfg(self.config, "notify", "mtype", "Plugin") or "Plugin")
        try:
            fn = self.notification
            try:
                params = list(inspect.signature(fn).parameters.values())
                first_name = params[0].name if params else ""
            except (TypeError, ValueError):
                first_name = ""
            if first_name in {"mtype", "type", "msg_type"}:
                fn(mtype, title, text)  # type: ignore[misc]
            else:
                fn(title, text, mtype)  # type: ignore[misc]
        except Exception:
            logger.warning("PanHub 榜单通知发送失败", exc_info=True)

    # ------------------------------------------------------------------
    # 过滤条件与校验
    # ------------------------------------------------------------------
    def _filters_with_defaults(
        self, raw_filters: Any, *, apply_defaults: bool = True
    ) -> dict[str, Any]:
        raw = dict(raw_filters or {}) if isinstance(raw_filters, dict) else {}
        if not apply_defaults:
            return normalize_chart_filters(raw)
        cfg = self.charts_config
        if "min_rating" not in raw and "min_vote" not in raw:
            default_rating = _safe_float(cfg.get("min_rating"), 0.0)
            if default_rating > 0:
                raw["min_rating"] = default_rating
        if "year_min" not in raw and "min_year" not in raw:
            default_year_min = _optional_int(cfg.get("year_min"))
            if default_year_min is not None and default_year_min > 0:
                raw["year_min"] = default_year_min
        if "year_max" not in raw and "max_year" not in raw:
            default_year_max = _optional_int(cfg.get("year_max"))
            if default_year_max is not None and default_year_max > 0:
                raw["year_max"] = default_year_max
        return normalize_chart_filters(raw)

    def _stored_filters(
        self, filters: Any, *, apply_defaults: bool = True
    ) -> dict[str, Any]:
        raw = dict(filters or {}) if isinstance(filters, dict) else {}
        if not apply_defaults:
            return normalize_chart_filters(raw)
        cfg = self.charts_config
        if "min_rating" not in raw and "min_vote" not in raw:
            default_rating = _safe_float(cfg.get("min_rating"), 0.0)
            if default_rating > 0:
                raw["min_rating"] = default_rating
        if "year_min" not in raw and "min_year" not in raw:
            default_year_min = _optional_int(cfg.get("year_min"))
            if default_year_min is not None and default_year_min > 0:
                raw["year_min"] = default_year_min
        if "year_max" not in raw and "max_year" not in raw:
            default_year_max = _optional_int(cfg.get("year_max"))
            if default_year_max is not None and default_year_max > 0:
                raw["year_max"] = default_year_max
        return normalize_chart_filters(raw)

    @staticmethod
    def _normalize_source(source: Any) -> str:
        value = str(source or "").strip().lower()
        if value not in VALID_SOURCES:
            raise ChartSubscriptionError(f"不支持的榜单来源: {value}", 4501)
        return value

    @staticmethod
    def _normalize_chart_key(source: str, chart_key: Any) -> str:
        key = str(chart_key or "").strip()
        if key == "discover_custom":
            return key
        if source == "tmdb":
            key = TMDB_CHART_ALIASES.get(key, key)
            if key not in TMDB_CHARTS:
                raise ChartSubscriptionError(f"不支持的 TMDB 榜单: {chart_key}", 4502)
        else:
            if key not in DOUBAN_CHARTS:
                raise ChartSubscriptionError(f"不支持的豆瓣榜单: {chart_key}", 4502)
        return key

    @staticmethod
    def _chart_meta(source: str, chart_key: str) -> dict[str, Any]:
        if chart_key == "discover_custom":
            return {"name": "自动榜单订阅", "media_type": "all"}
        charts = DOUBAN_CHARTS if source == "douban" else TMDB_CHARTS
        return dict(charts.get(chart_key) or {})

    @staticmethod
    def _dedupe_key(source: str, chart_key: str, media_type: str, filters: dict[str, Any]) -> str:
        raw = f"{source}|{chart_key}|{media_type}|{_canonical_filters(filters)}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def _ensure_unique_dedupe(self, dedupe_key: str, *, exclude_id: Optional[str] = None) -> None:
        for item in self.store.list_chart_subscriptions():
            if item.get("dedupe_key") != dedupe_key:
                continue
            if exclude_id and item.get("id") == exclude_id:
                continue
            raise ChartSubscriptionError("榜单订阅已存在（重复订阅）", 4505)

    @staticmethod
    def _item_status_payload(
        chart: dict[str, Any],
        source: str,
        chart_key: str,
        media_type: str,
        filters: dict[str, Any],
        name: str,
    ) -> dict[str, Any]:
        dedupe_key = ChartSubscriptionService._dedupe_key(source, chart_key, media_type, filters)
        return {
            "dedupe_key": dedupe_key,
            "source": source,
            "chart_key": chart_key,
            "name": name,
            "media_type": media_type,
            "filters": filters,
            "limit_count": max(1, min(200, _safe_int(chart.get("limit_count"), 20))),
            "auto_subscribe": bool(chart.get("auto_subscribe", True)),
            "auto_transfer": bool(chart.get("auto_transfer", True)),
            "account_id": str(chart.get("account_id") or "").strip(),
            "target_path": _validate_target_path(chart.get("target_path")),
            "enabled": bool(chart.get("enabled", True)),
        }

    # ------------------------------------------------------------------
    # 目录 / 预览
    # ------------------------------------------------------------------
    def _client_catalog(self, client: Any, source: str) -> list[dict[str, Any]]:
        fn = getattr(client, "catalog", None)
        if callable(fn):
            try:
                entries = fn()
                if isinstance(entries, list) and entries:
                    return entries
            except Exception:
                pass
        if source == "tmdb":
            return [
                {
                    "source": "tmdb",
                    "chart_key": key,
                    "name": meta.get("name", key),
                    "media_type": meta.get("media_type", "all"),
                    "requires_api_key": False,
                }
                for key, meta in TMDB_CHARTS.items()
            ]
        cfg = self.charts_config
        frodo = (
            str(cfg.get("douban_mode") or "search_subjects") == "frodo"
            and bool(str(cfg.get("douban_frodo_api_key") or "").strip())
        )
        entries: list[dict[str, Any]] = []
        for key, meta in DOUBAN_CHARTS.items():
            requires_key = key == "movie-showing"
            if requires_key and not frodo:
                continue
            entries.append({
                "source": "douban",
                "chart_key": key,
                "name": meta.get("name", key),
                "media_type": meta.get("media_type", "all"),
                "requires_api_key": requires_key,
            })
        return entries

    def catalog(self) -> dict[str, Any]:
        tmdb_client = self.tmdb
        tmdb_configured = False
        checker = getattr(tmdb_client, "is_configured", None)
        if callable(checker):
            try:
                tmdb_configured = bool(checker())
            except Exception:
                tmdb_configured = False
        else:
            try:
                tmdb_configured = bool(resolve_tmdb_settings(self.config).get("configured"))
            except Exception:
                tmdb_configured = False
        return {
            "douban": self._client_catalog(self.douban, "douban"),
            "tmdb": self._client_catalog(tmdb_client, "tmdb"),
            "tmdb_configured": tmdb_configured,
            "tmdb_host_status": tmdb_host_status(tmdb_configured),
            "douban_mode": str(self.charts_config.get("douban_mode") or "search_subjects"),
        }

    @staticmethod
    def _coerce_item(raw: Any, source: str, chart_key: str) -> ChartItem:
        if isinstance(raw, ChartItem):
            return raw
        if hasattr(raw, "to_dict"):
            try:
                data = dict(raw.to_dict())
            except Exception:
                data = {}
        elif isinstance(raw, dict):
            data = dict(raw)
        else:
            data = {
                name: getattr(raw, name)
                for name in (
                    "source", "chart_key", "media_type", "title", "original_title",
                    "year", "tmdb_id", "douban_id", "rating", "vote_count",
                    "poster", "overview", "url", "rank", "genre_ids",
                )
                if hasattr(raw, name)
            }
        douban_raw = data.get("douban_id")
        raw_genres = data.get("genre_ids") or []
        genre_ids: list[int] = []
        if isinstance(raw_genres, (list, tuple, set)):
            for entry in raw_genres:
                try:
                    genre_ids.append(int(entry))
                except (TypeError, ValueError):
                    continue
        return ChartItem(
            source=str(data.get("source") or source),
            chart_key=str(data.get("chart_key") or chart_key),
            media_type=str(data.get("media_type") or "movie").lower(),
            title=str(data.get("title") or data.get("name") or ""),
            original_title=str(data.get("original_title") or ""),
            year=_optional_int(data.get("year")),
            tmdb_id=_optional_int(data.get("tmdb_id")),
            douban_id=str(douban_raw) if douban_raw not in (None, "") else None,
            rating=_safe_float(data.get("rating"), 0.0),
            vote_count=_safe_int(data.get("vote_count"), 0),
            poster=str(data.get("poster") or ""),
            overview=str(data.get("overview") or ""),
            url=str(data.get("url") or ""),
            rank=_safe_int(data.get("rank"), 0),
            genre_ids=genre_ids,
        )

    def _get_client(self, source: str) -> Any:
        return self.douban if source == "douban" else self.tmdb

    @staticmethod
    def _discover_item_key(item: ChartItem) -> str:
        """构造 discover 合并去重键（豆瓣 ID 全局唯一，TMDB 按媒体类型命名空间）。"""
        if item.douban_id:
            return f"douban:{item.douban_id}"
        if item.tmdb_id is not None:
            return f"tmdb:{item.media_type}:{item.tmdb_id}"
        return (
            f"title:{item.media_type}:"
            f"{str(item.title or '').strip().lower()}:{item.year}"
        )

    def _fetch_discover_items(
        self,
        source: str,
        media_type: str,
        filters: dict[str, Any],
        limit: int,
    ) -> list[ChartItem]:
        """调用 discover 模块获取 discover_custom 自动榜单条目。

        ``media_type == "all"`` 时分别查询 movie 与 tv 并按 limit 均匀合并去重，
        不再静默退化为仅电影。
        """
        media_n = str(media_type or "all").strip().lower()
        target_media = [media_n] if media_n in {"movie", "tv"} else ["movie", "tv"]
        limit_i = max(1, int(limit or 20))
        page_size = max(1, min(48, limit_i))
        query_source = "tmdb" if source == "tmdb" else "douban"

        per_media: list[list[ChartItem]] = []
        for media in target_media:
            result = self.discover.query(
                source=query_source,
                media_type=media,
                region=str(filters.get("region") or "all"),
                year=filters.get("year") or "all",
                year_min=filters.get("year_min"),
                year_max=filters.get("year_max"),
                min_rating=filters.get("min_rating") or 0,
                genre=str(filters.get("genre") or "all"),
                sort=str(filters.get("sort") or "hot"),
                page=1,
                page_size=page_size,
            )
            if not result.get("configured", True):
                raise ChartError(str(result.get("setup_hint") or SETUP_HINT_TMDB), code=4503)
            raw_items = list(result.get("items") or [])
            items: list[ChartItem] = []
            for entry in raw_items[:limit_i]:
                if not isinstance(entry, dict):
                    continue
                tmdb_raw = entry.get("tmdb_id")
                try:
                    tmdb_id = int(str(tmdb_raw)) if tmdb_raw not in (None, "") else None
                except (TypeError, ValueError):
                    tmdb_id = None
                douban_raw = entry.get("douban_id")
                douban_id = str(douban_raw) if douban_raw not in (None, "") else None
                entry_media = str(entry.get("media_type") or media).strip().lower()
                if entry_media not in {"movie", "tv"}:
                    entry_media = media
                items.append(ChartItem(
                    source=query_source,
                    chart_key="discover_custom",
                    media_type=entry_media,
                    title=str(entry.get("title") or ""),
                    original_title=str(entry.get("original_title") or ""),
                    year=_optional_int(entry.get("year")),
                    tmdb_id=tmdb_id,
                    douban_id=douban_id,
                    rating=_safe_float(entry.get("rating"), 0.0),
                    vote_count=0,
                    poster=str(entry.get("poster_url") or ""),
                    overview=str(entry.get("overview") or ""),
                    url=str(entry.get("external_url") or ""),
                    rank=0,
                    genre_ids=[],
                ))
            per_media.append(items)

        merged: list[ChartItem] = []
        if len(per_media) == 1:
            merged = per_media[0][:limit_i]
        else:
            seen: set[str] = set()
            max_len = max((len(items) for items in per_media), default=0)
            for idx in range(max_len):
                for items in per_media:
                    if idx >= len(items):
                        continue
                    item = items[idx]
                    key = self._discover_item_key(item)
                    if key in seen:
                        continue
                    seen.add(key)
                    merged.append(item)
                    if len(merged) >= limit_i:
                        break
                if len(merged) >= limit_i:
                    break
        for rank, item in enumerate(merged, start=1):
            item.rank = rank
        return merged

    def preview(
        self,
        source: str,
        chart_key: str,
        *,
        media_type: str = "all",
        limit: int = 20,
        filters: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        source_n = self._normalize_source(source)
        key = self._normalize_chart_key(source_n, chart_key)
        media_n = str(media_type or "all").strip().lower()
        if media_n not in VALID_MEDIA_TYPES:
            raise ChartSubscriptionError(f"不支持的媒体类型: {media_type}", 4501)
        limit_i = max(1, min(200, _safe_int(limit, 20)))
        normalized = self._filters_with_defaults(
            filters, apply_defaults=(key != "discover_custom")
        )
        client = self._get_client(source_n)
        try:
            if key == "discover_custom":
                raw_items = self._fetch_discover_items(source_n, media_n, normalized, limit_i)
            else:
                raw_items = client.fetch(
                    key, limit=limit_i, media_type=media_n, filters=normalized
                )
        except ChartError as exc:
            raise ChartSubscriptionError(str(exc), code=int(getattr(exc, "code", 4504) or 4504)) from exc
        except ChartSubscriptionError:
            raise
        except Exception as exc:
            raise ChartSubscriptionError(f"榜单抓取失败: {exc}", code=4504) from exc
        items = [self._coerce_item(item, source_n, key) for item in (raw_items or [])]
        if key == "discover_custom":
            items = items[:limit_i]
        else:
            # 二次统一过滤，确保注入的客户端未过滤时依然满足精准闭区间边界
            items = filter_chart_items(
                items,
                media_type=media_n,
                year_min=normalized.get("year_min"),
                year_max=normalized.get("year_max"),
                min_rating=normalized.get("min_rating"),
                allow_unrated=normalized.get("allow_unrated", False),
                allow_missing_year=normalized.get("allow_missing_year", False),
                include_keywords=normalized.get("include_keywords"),
                exclude_keywords=normalized.get("exclude_keywords"),
                genre_ids=normalized.get("genre_ids"),
                vote_count_gte=normalized.get("vote_count_gte"),
                limit=limit_i,
            )
        return {"items": [item.to_dict() for item in items], "total": len(items)}

    # ------------------------------------------------------------------
    # 榜单订阅 CRUD
    # ------------------------------------------------------------------
    def list_subscriptions(self, *, enabled: Optional[bool] = None, source: str = "") -> dict[str, Any]:
        source_n = str(source or "").strip().lower()
        if source_n and source_n not in VALID_SOURCES:
            raise ChartSubscriptionError(f"不支持的榜单来源: {source_n}", 4501)
        items = self.store.list_chart_subscriptions(
            enabled=enabled, source=source_n or None
        )
        return {"items": items, "total": len(items)}

    def get_subscription(self, chart_id: str) -> Optional[dict[str, Any]]:
        return self.store.get_chart_subscription(str(chart_id))

    def _validate_custom_filters(
        self, source: str, chart_key: str, filters: dict[str, Any]
    ) -> None:
        if source != "douban" or chart_key != "custom":
            return
        custom_url = str(filters.get("custom_url") or filters.get("url") or "").strip()
        if not custom_url:
            return
        validator = getattr(self.douban, "validate_custom_url", None)
        if not callable(validator):
            validator = DoubanChartClient(self.config).validate_custom_url
        try:
            validator(custom_url)
        except ChartError as exc:
            raise ChartSubscriptionError(
                str(getattr(exc, "message", "") or exc), code=4502
            ) from exc
        except ValueError as exc:
            raise ChartSubscriptionError(f"自定义榜单地址不安全: {exc}", code=4502) from exc

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw = dict(payload or {})
        if not raw.get("chart_key") and raw.get("chart_id"):
            raw["chart_key"] = raw.get("chart_id")
        source = self._normalize_source(raw.get("source"))
        chart_key = self._normalize_chart_key(source, raw.get("chart_key"))
        meta = self._chart_meta(source, chart_key)
        media_type = str(raw.get("media_type") or meta.get("media_type") or "all").strip().lower()
        if media_type not in VALID_MEDIA_TYPES:
            raise ChartSubscriptionError(f"不支持的媒体类型: {media_type}", 4501)
        filters = self._filters_with_defaults(
            raw.get("filters"), apply_defaults=(chart_key != "discover_custom")
        )
        self._validate_custom_filters(source, chart_key, filters)
        name = str(raw.get("name") or meta.get("name") or chart_key).strip()
        record = self._item_status_payload(raw, source, chart_key, media_type, filters, name)
        self._ensure_unique_dedupe(record["dedupe_key"])
        return self.store.upsert_chart_subscription(record)

    def update(self, chart_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        existing = self.store.get_chart_subscription(str(chart_id))
        if existing is None:
            raise ChartSubscriptionError("榜单订阅不存在", 4404)
        patch = dict(payload or {})
        if not patch.get("chart_key") and not patch.get("chart_id"):
            pass
        elif not patch.get("chart_key") and patch.get("chart_id") == "discover_custom":
            patch["chart_key"] = "discover_custom"
        source = self._normalize_source(patch.get("source", existing.get("source")))
        chart_key = self._normalize_chart_key(
            source, patch.get("chart_key", existing.get("chart_key"))
        )
        meta = self._chart_meta(source, chart_key)
        merged_filters_raw = (
            patch.get("filters") if "filters" in patch else existing.get("filters")
        )
        filters = self._filters_with_defaults(
            merged_filters_raw, apply_defaults=(chart_key != "discover_custom")
        )
        self._validate_custom_filters(source, chart_key, filters)
        media_type = str(
            patch.get("media_type", existing.get("media_type") or meta.get("media_type") or "all")
        ).strip().lower()
        if media_type not in VALID_MEDIA_TYPES:
            raise ChartSubscriptionError(f"不支持的媒体类型: {media_type}", 4501)
        merged = {
            "name": patch.get("name", existing.get("name") or meta.get("name") or chart_key),
            "limit_count": patch.get("limit_count", existing.get("limit_count", 20)),
            "auto_subscribe": patch.get("auto_subscribe", existing.get("auto_subscribe", True)),
            "auto_transfer": patch.get("auto_transfer", existing.get("auto_transfer", True)),
            "account_id": patch.get("account_id", existing.get("account_id") or ""),
            "target_path": patch.get("target_path", existing.get("target_path") or ""),
            "enabled": patch.get("enabled", existing.get("enabled", True)),
        }
        record = self._item_status_payload(
            merged, source, chart_key, media_type, filters,
            str(merged["name"] or meta.get("name") or chart_key),
        )
        self._ensure_unique_dedupe(record["dedupe_key"], exclude_id=str(chart_id))
        record["id"] = str(chart_id)
        return self.store.upsert_chart_subscription(record)

    def delete(self, chart_id: str) -> bool:
        return bool(self.store.delete_chart_subscription(str(chart_id)))

    # ------------------------------------------------------------------
    # 同步日志辅助
    # ------------------------------------------------------------------
    def _get_log(self, log_id: int, chart_id: str, source: str, chart_key: str,
                 started_at: int) -> dict[str, Any]:
        try:
            items, _total = self.store.list_chart_sync_logs(
                chart_id=chart_id, page=1, page_size=100
            )
            for item in items:
                if _safe_int(item.get("id"), 0) == int(log_id):
                    return item
        except Exception:
            pass
        return {
            "id": int(log_id),
            "chart_id": chart_id,
            "source": source,
            "chart_key": chart_key,
            "status": "running",
            "items_total": 0,
            "items_new": 0,
            "subscriptions_created": 0,
            "transferred_count": 0,
            "error_message": None,
            "detail": {},
            "started_at": started_at,
            "finished_at": None,
            "duration_ms": None,
            "created_at": started_at,
        }

    @staticmethod
    def _title_year_key(title: Any, year: Any) -> str:
        return "|".join([
            str(title or "").strip().lower(),
            "" if year in (None, "") else str(year),
        ])

    def _all_existing_subscriptions(
        self,
    ) -> tuple[dict[str, dict], dict[str, dict], dict[str, dict], dict[str, dict]]:
        by_dedupe: dict[str, dict] = {}
        by_tmdb: dict[str, dict] = {}
        by_douban: dict[str, dict] = {}
        by_title_year: dict[str, dict] = {}
        page = 1
        while True:
            batch, total = self.store.list_subscriptions(page=page, page_size=200)
            for sub in batch:
                dk = str(sub.get("dedupe_key") or "")
                if dk:
                    by_dedupe[dk] = sub
                tmdb_id = sub.get("tmdb_id")
                if tmdb_id not in (None, ""):
                    by_tmdb[str(tmdb_id)] = sub
                douban_id = sub.get("douban_id")
                if douban_id not in (None, ""):
                    by_douban[str(douban_id)] = sub
                title = str(sub.get("title") or "").strip()
                if title:
                    by_title_year[self._title_year_key(title, sub.get("year"))] = sub
            if page * 200 >= int(total or 0) or not batch:
                break
            page += 1
        return by_dedupe, by_tmdb, by_douban, by_title_year

    def _find_existing_subscription(
        self,
        dedupe_key: str,
        tmdb_id: Any,
        douban_id: Any,
        title: Any = "",
        year: Any = None,
    ) -> Optional[dict[str, Any]]:
        by_dedupe, by_tmdb, by_douban, by_title_year = self._all_existing_subscriptions()
        found = by_dedupe.get(dedupe_key)
        if found is not None:
            return found
        if tmdb_id not in (None, ""):
            found = by_tmdb.get(str(tmdb_id))
            if found is not None:
                return found
        if douban_id not in (None, ""):
            found = by_douban.get(str(douban_id))
            if found is not None:
                return found
        if str(title or "").strip():
            return by_title_year.get(self._title_year_key(title, year))
        return None

    # ------------------------------------------------------------------
    # 同步执行
    # ------------------------------------------------------------------
    def _execute_chart(
        self,
        chart: dict[str, Any],
        *,
        force: bool = False,
        run_after_sync: Optional[bool] = None,
    ) -> dict[str, Any]:
        started_ts = time.time()
        started_at = int(started_ts)
        chart_id = str(chart.get("id") or "")
        source = str(chart.get("source") or "").strip().lower()
        chart_key = str(chart.get("chart_key") or "").strip()
        log_id = self.store.record_chart_sync_log({
            "chart_id": chart_id or None,
            "source": source,
            "chart_key": chart_key,
            "status": "running",
            "started_at": started_at,
            "created_at": started_at,
        })

        media_type = str(chart.get("media_type") or "all").strip().lower()
        if media_type not in VALID_MEDIA_TYPES:
            media_type = "all"
        limit_count = max(1, min(200, _safe_int(chart.get("limit_count"), 20)))
        filters = self._stored_filters(
            chart.get("filters"), apply_defaults=(chart_key != "discover_custom")
        )
        client = self._get_client(source)

        try:
            if chart_key == "discover_custom":
                raw_items = self._fetch_discover_items(
                    source, media_type, filters, limit_count
                )
            else:
                raw_items = client.fetch(
                    chart_key, limit=limit_count, media_type=media_type, filters=filters
                )
        except Exception as exc:
            message = str(getattr(exc, "message", "") or exc) or "榜单抓取失败"
            finished = _now()
            duration_ms = int((time.time() - started_ts) * 1000)
            self.store.update_chart_sync_log(
                log_id,
                status="failed",
                error_message=message[:500],
                finished_at=finished,
                duration_ms=duration_ms,
            )
            try:
                self.store.upsert_chart_subscription({
                    "id": chart_id,
                    "last_sync_at": finished,
                    "last_sync_status": "failed",
                    "last_error": message[:500],
                })
            except Exception:
                pass
            log = self._get_log(log_id, chart_id, source, chart_key, started_at)
            return {"log": log, "subscriptions": [], "error_code": int(getattr(exc, "code", 4504) or 4504)}

        items = [self._coerce_item(item, source, chart_key) for item in (raw_items or [])]
        if chart_key == "discover_custom":
            items = items[:limit_count]
        else:
            items = filter_chart_items(
                items,
                media_type=media_type,
                year_min=filters.get("year_min"),
                year_max=filters.get("year_max"),
                min_rating=filters.get("min_rating"),
                allow_unrated=filters.get("allow_unrated", False),
                allow_missing_year=filters.get("allow_missing_year", False),
                include_keywords=filters.get("include_keywords"),
                exclude_keywords=filters.get("exclude_keywords"),
                genre_ids=filters.get("genre_ids"),
                vote_count_gte=filters.get("vote_count_gte"),
                limit=None,
            )
        items_total = len(items)

        by_dedupe, by_tmdb, by_douban, by_title_year = self._all_existing_subscriptions()
        auto_subscribe = bool(chart.get("auto_subscribe", True))
        chart_account = str(chart.get("account_id") or "").strip()
        chart_target_path = str(chart.get("target_path") or "").strip()
        chart_auto_transfer = bool(chart.get("auto_transfer", True))

        created_subs: list[dict[str, Any]] = []
        detail_items: list[dict[str, Any]] = []
        item_errors: list[str] = []
        items_new = 0
        created_count = 0
        skipped_library = 0
        skipped_existing = 0
        skipped_limit = 0

        for item in items:
            title = str(item.title or "").strip()
            if not title:
                continue
            item_media = str(item.media_type or "").strip().lower()
            if item_media not in {"movie", "tv"}:
                if media_type in {"movie", "tv"}:
                    item_media = media_type
                else:
                    item_media = infer_media_type(title) or "movie"
            year = item.year
            tmdb_id = item.tmdb_id if item.tmdb_id not in (None, "") else None
            douban_id = item.douban_id if item.douban_id not in (None, "") else None
            dedupe_key = subscription_dedupe_key(
                item_media, tmdb_id, douban_id, title, year, None
            )
            existing = by_dedupe.get(dedupe_key)
            if existing is None and tmdb_id is not None:
                existing = by_tmdb.get(str(tmdb_id))
            if existing is None and douban_id is not None:
                existing = by_douban.get(str(douban_id))
            if existing is None:
                existing = by_title_year.get(self._title_year_key(title, year))
            if existing is not None:
                skipped_existing += 1
                detail_items.append({
                    "title": title, "year": year, "media_type": item_media,
                    "status": "existing", "subscription_id": existing.get("id"),
                })
                continue

            in_library = False
            try:
                in_library = bool(self.store.has_asset_matching(title, year))
            except Exception:
                in_library = False
            if in_library:
                skipped_library += 1
                detail_items.append({
                    "title": title, "year": year, "media_type": item_media,
                    "status": "skipped_in_library",
                })
                continue

            items_new += 1
            if not auto_subscribe:
                detail_items.append({
                    "title": title, "year": year, "media_type": item_media,
                    "status": "skipped_auto_subscribe_off",
                })
                continue
            if created_count >= limit_count:
                skipped_limit += 1
                detail_items.append({
                    "title": title, "year": year, "media_type": item_media,
                    "status": "skipped_limit",
                })
                continue

            is_movie = item_media == "movie"
            payload = {
                "title": title,
                "original_title": item.original_title or "",
                "media_type": item_media,
                "year": year,
                "tmdb_id": tmdb_id,
                "douban_id": douban_id,
                "poster": item.poster or "",
                "provider": "p115",
                "account_id": chart_account,
                "target_path": chart_target_path,
                "auto_transfer": chart_auto_transfer,
                "quality_rules": {
                    "prefer_4k": is_movie,
                    "prefer_remux": is_movie,
                    "upgrade_enabled": False,
                },
            }
            try:
                sub = self.subscription_service.create(payload)
            except SubscriptionError as exc:
                if int(getattr(exc, "code", 0)) == 4302:
                    refreshed = self._find_existing_subscription(
                        dedupe_key, tmdb_id, douban_id, title, year
                    )
                    if refreshed is not None:
                        by_dedupe[dedupe_key] = refreshed
                        skipped_existing += 1
                        detail_items.append({
                            "title": title, "year": year, "media_type": item_media,
                            "status": "existing", "subscription_id": refreshed.get("id"),
                        })
                        continue
                item_errors.append(f"{title}: {exc}")
                detail_items.append({
                    "title": title, "year": year, "media_type": item_media,
                    "status": "failed", "error": str(exc),
                })
                continue
            except Exception as exc:
                item_errors.append(f"{title}: {exc}")
                detail_items.append({
                    "title": title, "year": year, "media_type": item_media,
                    "status": "failed", "error": str(exc),
                })
                continue
            created_count += 1
            created_subs.append(sub)
            by_dedupe[dedupe_key] = sub
            if tmdb_id is not None:
                by_tmdb[str(tmdb_id)] = sub
            if douban_id is not None:
                by_douban[str(douban_id)] = sub
            detail_items.append({
                "title": title, "year": year, "media_type": item_media,
                "status": "created", "subscription_id": sub.get("id"),
            })

        eff_run_after = (
            bool(run_after_sync)
            if run_after_sync is not None
            else bool(self.charts_config.get("run_after_sync", False))
        )
        transferred_count = 0
        run_errors: list[str] = []
        run_ids = [str(sub.get("id")) for sub in created_subs if sub.get("id")]
        if eff_run_after and run_ids:
            try:
                if len(run_ids) == 1:
                    run_res = self.subscription_service.run(run_ids[0])
                    transferred_count = _safe_int((run_res or {}).get("transferred"), 0)
                    run_errors = list((run_res or {}).get("errors") or [])
                else:
                    run_res = self.subscription_service.run(ids=run_ids)
                    transferred_count = _safe_int((run_res or {}).get("total_transferred"), 0)
                    run_errors = list((run_res or {}).get("errors") or [])
            except Exception as exc:
                run_errors.append(str(exc))
        if run_errors:
            item_errors.extend(run_errors)

        status = "partial" if item_errors else "success"
        error_message = "; ".join(item_errors)[:500] if item_errors else None
        finished = _now()
        duration_ms = int((time.time() - started_ts) * 1000)
        detail = {
            "items": detail_items,
            "skipped_existing": skipped_existing,
            "skipped_in_library": skipped_library,
            "skipped_limit": skipped_limit,
            "run_ids": run_ids if eff_run_after else [],
            "run_errors": run_errors,
        }
        self.store.update_chart_sync_log(
            log_id,
            status=status,
            items_total=items_total,
            items_new=items_new,
            subscriptions_created=created_count,
            transferred_count=transferred_count,
            error_message=error_message,
            detail=detail,
            finished_at=finished,
            duration_ms=duration_ms,
        )
        try:
            self.store.upsert_chart_subscription({
                "id": chart_id,
                "last_sync_at": finished,
                "last_sync_status": status,
                "last_error": error_message,
            })
        except Exception:
            pass
        log = self._get_log(log_id, chart_id, source, chart_key, started_at)
        return {"log": log, "subscriptions": created_subs}

    def run_one(
        self,
        chart_id: str,
        *,
        force: bool = False,
        run_after_sync: Optional[bool] = None,
    ) -> dict[str, Any]:
        chart = self.store.get_chart_subscription(str(chart_id))
        if chart is None:
            raise ChartSubscriptionError("榜单订阅不存在", 4404)
        result = self._execute_chart(
            chart, force=force, run_after_sync=run_after_sync
        )
        error_code = int(result.get("error_code") or 0)
        log = result.get("log") or {}
        if error_code:
            message = str(log.get("error_message") or "榜单抓取失败")
            raise ChartSubscriptionError(message, code=error_code)
        if log.get("status") != "success" or result.get("subscriptions"):
            self._notify(
                "PanHub 榜单同步",
                f"{chart.get('name') or chart.get('chart_key')}: {log.get('status')}，"
                f"新增订阅 {log.get('subscriptions_created', 0)} 个",
            )
        return {"log": log, "subscriptions": result.get("subscriptions") or []}

    def sync(
        self,
        *,
        ids: Optional[list[str]] = None,
        source: str = "",
        force: bool = False,
        run_after_sync: Optional[bool] = None,
    ) -> dict[str, Any]:
        source_n = str(source or "").strip().lower()
        if source_n and source_n not in VALID_SOURCES:
            raise ChartSubscriptionError(f"不支持的榜单来源: {source_n}", 4501)
        charts: list[dict[str, Any]] = []
        missing_ids: list[str] = []
        if ids:
            for chart_id in ids:
                cid = str(chart_id or "").strip()
                if not cid:
                    continue
                chart = self.store.get_chart_subscription(cid)
                if chart is None:
                    missing_ids.append(cid)
                    continue
                if source_n and str(chart.get("source") or "").lower() != source_n:
                    continue
                charts.append(chart)
        else:
            charts = self.store.list_chart_subscriptions(
                enabled=True, source=source_n or None
            )

        logs: list[dict[str, Any]] = []
        subscriptions: list[dict[str, Any]] = []
        for chart in charts:
            try:
                result = self._execute_chart(
                    chart, force=force, run_after_sync=run_after_sync
                )
            except Exception as exc:
                logger.warning("PanHub 榜单同步异常: %s", exc, exc_info=True)
                now = _now()
                synthetic_log = {
                    "id": None,
                    "chart_id": str(chart.get("id") or ""),
                    "source": str(chart.get("source") or ""),
                    "chart_key": str(chart.get("chart_key") or ""),
                    "status": "failed",
                    "items_total": 0,
                    "items_new": 0,
                    "subscriptions_created": 0,
                    "transferred_count": 0,
                    "error_message": str(exc)[:500],
                    "detail": {"synthetic": True},
                    "started_at": now,
                    "finished_at": now,
                    "duration_ms": 0,
                    "created_at": now,
                }
                try:
                    synthetic_log["id"] = self.store.record_chart_sync_log(synthetic_log)
                except Exception:
                    pass
                logs.append(synthetic_log)
                continue
            log = result.get("log") or {}
            logs.append(log)
            subscriptions.extend(result.get("subscriptions") or [])

        success = sum(1 for log in logs if log.get("status") == "success")
        partial = sum(1 for log in logs if log.get("status") == "partial")
        failed_count = sum(1 for log in logs if log.get("status") == "failed")
        summary = {
            "total": len(logs),
            "success": success,
            "partial": partial,
            "failed": failed_count,
            "subscriptions_created": sum(
                _safe_int(log.get("subscriptions_created"), 0) for log in logs
            ),
            "missing_ids": missing_ids,
        }
        logger.info(
            "PanHub 榜单同步汇总: rules=%d success=%d partial=%d failed=%d subscriptions_created=%d missing=%d",
            summary["total"],
            success,
            partial,
            failed_count,
            summary["subscriptions_created"],
            len(missing_ids),
        )
        if logs and (summary["subscriptions_created"] or failed_count):
            self._notify(
                "PanHub 榜单同步完成",
                f"共 {summary['total']} 个榜单：成功 {success}，部分成功 {partial}，"
                f"失败 {failed_count}，新增订阅 {summary['subscriptions_created']} 个",
            )
        return {"logs": logs, "summary": summary, "subscriptions": subscriptions}

    def logs(
        self,
        *,
        chart_id: str = "",
        source: str = "",
        status: str = "",
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        source_n = str(source or "").strip().lower()
        if source_n and source_n not in VALID_SOURCES:
            raise ChartSubscriptionError(f"不支持的榜单来源: {source_n}", 4501)
        page_i = max(1, _safe_int(page, 1))
        size_i = max(1, min(500, _safe_int(page_size, 50)))
        items, total = self.store.list_chart_sync_logs(
            chart_id=str(chart_id or "").strip() or None,
            source=source_n or None,
            status=str(status or "").strip() or None,
            page=page_i,
            page_size=size_i,
        )
        return {"items": items, "total": total, "page": page_i, "page_size": size_i}


__all__ = [
    "ChartSubscriptionError",
    "ChartSubscriptionService",
]
