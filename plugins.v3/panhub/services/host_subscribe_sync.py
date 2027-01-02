# SPDX-License-Identifier: GPL-3.0-or-later
"""MoviePilot 宿主订阅自动联动服务。

MoviePilot v3 在原生「电影 / 电视剧」订阅创建成功后广播 ``EventType.SubscribeAdded``
（值 ``subscribe.added``）。本服务监听该事件，将宿主订阅中的影片信息映射为 PanHub
网盘追更订阅：

- 兼容真实 v3 payload 的两种形态：
  1. ``event_data.mediainfo`` 为完整 ``MediaInfo.to_dict()``（含 ``title`` / ``poster_path`` /
     ``tmdb_id`` / ``douban_id`` 等）；
  2. 轻量回退 payload（订阅写入字段，含 ``name`` / ``poster`` / ``media_source`` / ``media_id``）。
- 仅处理电影与电视剧，音乐 / 系列 / 未知类型安静忽略；
- 按活跃订阅的稳定唯一键幂等去重（dedupe_key / tmdb_id / douban_id / 片名+年份+类型+季）；
- 不固化默认账号与转存目录，执行时由 ``TransferService`` 动态沿用当前默认转存配置；
- 任何异常都在内部消化并记录，绝不影响宿主原有订阅流程。
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from enum import Enum
from typing import Any, Optional

from ..core.logging import logger as default_logger
from ..core.models import coerce_bool_flag, resolve_auto_sync_host_subscribe
from ..search.matching import infer_media_type
from .subscriptions import SubscriptionError, subscription_dedupe_key

__all__ = [
    "HostSubscribeSyncService",
    "extract_host_subscribe_payload",
    "normalize_host_media_type",
]

_MOVIE_TYPE_VALUES = {"movie", "film", "电影", "影片"}
_TV_TYPE_VALUES = {"tv", "tvshow", "tv_show", "series", "电视剧", "剧集", "连续剧"}
_TMDB_SOURCES = {"themoviedb", "tmdb", "tmdbv3"}


def _as_text(value: Any) -> str:
    """把任意标量 / 枚举安全转为去空白字符串。"""
    if value is None:
        return ""
    if isinstance(value, Enum):
        value = value.value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip()


def _coerce_mapping(value: Any) -> dict[str, Any]:
    """把事件 payload / Pydantic 模型 / dataclass 安全转为普通字典。"""
    if isinstance(value, Mapping):
        return dict(value)
    if value is None:
        return {}
    for method in ("model_dump", "dict"):
        fn = getattr(value, method, None)
        if callable(fn):
            try:
                dumped = fn()
            except Exception:
                continue
            if isinstance(dumped, Mapping):
                return dict(dumped)
    if hasattr(value, "__dict__"):
        return {k: v for k, v in vars(value).items() if not k.startswith("_")}
    return {}


def _has_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _first_value(sources: list[dict[str, Any]], keys: tuple[str, ...]) -> Any:
    """按字段别名优先级、再按数据源优先级取第一个非空值。"""
    for key in keys:
        for source in sources:
            if key not in source:
                continue
            value = source.get(key)
            if _has_value(value):
                return value
    return None


def _parse_year(value: Any) -> Optional[int]:
    if not _has_value(value) or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        year = int(value)
        return year if 1800 <= year <= 2200 else None
    text = _as_text(value)
    match = re.search(r"(?:19|20)\d{2}", text)
    if not match:
        return None
    year = int(match.group(0))
    return year if 1800 <= year <= 2200 else None


def _parse_season(value: Any) -> Optional[int]:
    if not _has_value(value) or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if value >= 0 and value.is_integer() else None
    text = _as_text(value)
    if not text or not text.isdigit():
        return None
    season = int(text)
    return season if season >= 0 else None


def _parse_positive_int(value: Any) -> Optional[int]:
    if not _has_value(value) or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        return int(value) if value > 0 and value.is_integer() else None
    text = _as_text(value)
    if text.isdigit():
        parsed = int(text)
        return parsed if parsed > 0 else None
    return None


def _normalize_douban_id(value: Any) -> Optional[str]:
    text = _as_text(value)
    return text or None


def _normalize_title(value: Any) -> str:
    return " ".join(_as_text(value).split()).casefold()


def normalize_host_media_type(value: Any) -> str:
    """把 MoviePilot 的媒体类型规范化为 PanHub 的 ``movie`` / ``tv``。"""
    if isinstance(value, Enum):
        value = value.value
    text = _as_text(value).strip().lower()
    if text in _MOVIE_TYPE_VALUES:
        return "movie"
    if text in _TV_TYPE_VALUES:
        return "tv"
    return ""


def _extract_event_data(event: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """从 Event 对象 / 字典 / 裸 event_data 中取出业务 payload。"""
    if event is None:
        return {}, {}
    if isinstance(event, Mapping):
        if event.get("event_data") is not None:
            data = _coerce_mapping(event.get("event_data"))
            return data, dict(event)
        return dict(event), {}
    data_value = getattr(event, "event_data", None)
    if data_value is not None:
        return _coerce_mapping(data_value), _coerce_mapping(event)
    return _coerce_mapping(event), {}


def extract_host_subscribe_payload(event: Any) -> tuple[Optional[dict[str, Any]], str]:
    """解析宿主订阅新增事件，返回规范化影片信息与原因。

    解析成功返回 ``({"title": ..., "media_type": "movie"/"tv", ...}, "")``；
    非影视订阅或字段不完整时返回 ``(None, reason)``。
    """
    data, container = _extract_event_data(event)
    if not data:
        return None, "事件缺少 event_data"

    mediainfo = _coerce_mapping(data.get("mediainfo"))
    if not mediainfo:
        mediainfo = _coerce_mapping(data.get("media_info"))
    sources: list[dict[str, Any]] = []
    if mediainfo:
        sources.append(mediainfo)
    sources.append(data)
    for key in ("subscribe_info", "subscribe", "subscription"):
        nested = _coerce_mapping(data.get(key))
        if nested:
            sources.append(nested)
    if container and container is not data:
        sources.append(container)

    title = _as_text(_first_value(sources, ("title", "name", "cn_name", "original_title", "original_name")))
    if not title:
        return None, "事件缺少影片标题"

    raw_type = _first_value(sources, ("media_type", "type", "mtype"))
    raw_type_text = _as_text(raw_type)
    season = _parse_season(_first_value(sources, ("season", "season_number")))

    media_type = normalize_host_media_type(raw_type)
    if not media_type:
        if raw_type_text:
            # 明确是音乐 / 系列 / 未知等非影视订阅时忽略。
            return None, f"忽略非影视订阅类型: {raw_type_text}"
        media_type = infer_media_type(title)
        if media_type not in {"movie", "tv"}:
            media_type = "tv" if season is not None else "movie"

    if media_type == "movie":
        season = None

    year = _parse_year(_first_value(sources, ("year", "release_year")))
    if year is None:
        year = _parse_year(_first_value(sources, ("release_date", "first_air_date", "air_date")))

    media_source = _as_text(_first_value(sources, ("media_source", "source"))).lower()
    media_id = _as_text(_first_value(sources, ("media_id",)))

    tmdb_id = _parse_positive_int(_first_value(sources, ("tmdb_id", "tmdbid", "tmdb")))
    if tmdb_id is None and media_source in _TMDB_SOURCES:
        tmdb_id = _parse_positive_int(media_id)

    douban_id = _normalize_douban_id(_first_value(sources, ("douban_id", "doubanid", "douban")))
    if douban_id is None and media_source.startswith("douban"):
        douban_id = _normalize_douban_id(media_id)

    poster = _as_text(_first_value(
        sources,
        ("poster", "poster_path", "poster_url", "image", "cover", "backdrop", "backdrop_path"),
    ))
    if poster.startswith("/") and not poster.startswith("//"):
        poster = f"https://image.tmdb.org/t/p/w500{poster}"

    original_title = _as_text(_first_value(
        sources, ("original_title", "en_title", "original_name"),
    ))
    if original_title == title:
        original_title = ""

    subscribe_id = _first_value([data], ("subscribe_id", "id"))
    if not _has_value(subscribe_id) and container:
        subscribe_id = _first_value([container], ("subscribe_id", "id"))
    username = _as_text(_first_value(sources, ("username", "user")))

    return {
        "title": title,
        "original_title": original_title,
        "media_type": media_type,
        "year": year,
        "season": season,
        "tmdb_id": tmdb_id,
        "douban_id": douban_id,
        "poster": poster,
        "host_subscribe_id": _as_text(subscribe_id),
        "username": username,
        "media_source": media_source,
        "media_id": media_id,
    }, ""


def _is_active_subscription(subscription: Mapping[str, Any]) -> bool:
    status = str(subscription.get("status") or "active").strip().lower()
    if status != "active":
        return False
    enabled = subscription.get("enabled")
    if enabled is not None and not coerce_bool_flag(enabled, True):
        return False
    return True


def _subscription_matches(existing: Mapping[str, Any], target: Mapping[str, Any]) -> bool:
    """判断已有订阅与目标影片是否为同一影片（同类型同季）。"""
    existing_type = normalize_host_media_type(existing.get("media_type")) or str(
        existing.get("media_type") or ""
    ).strip().lower()
    target_type = str(target.get("media_type") or "").strip().lower()
    if existing_type and existing_type != target_type:
        return False
    if _parse_season(existing.get("season")) != _parse_season(target.get("season")):
        return False

    existing_tmdb = _parse_positive_int(existing.get("tmdb_id"))
    target_tmdb = _parse_positive_int(target.get("tmdb_id"))
    if target_tmdb is not None and existing_tmdb is not None:
        return existing_tmdb == target_tmdb

    existing_douban = _normalize_douban_id(existing.get("douban_id"))
    target_douban = _normalize_douban_id(target.get("douban_id"))
    if target_douban and existing_douban:
        return existing_douban == target_douban

    existing_year = _parse_year(existing.get("year"))
    target_year = _parse_year(target.get("year"))
    if existing_year != target_year:
        return False
    existing_title = _normalize_title(existing.get("title"))
    target_title = _normalize_title(target.get("title"))
    return bool(target_title) and existing_title == target_title


class HostSubscribeSyncService:
    """MoviePilot ``SubscribeAdded`` 事件到 PanHub 网盘订阅的联动服务。"""

    def __init__(
        self,
        config: Any,
        store: Any,
        subscription_service: Any,
        *,
        logger: Any = None,
    ) -> None:
        self.config = config
        self.store = store
        self.subscription_service = subscription_service
        self.logger = logger if logger is not None else default_logger
        if self.store is not None:
            try:
                self.store.ensure_initialized()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 开关与日志
    # ------------------------------------------------------------------
    def is_enabled(self) -> bool:
        """PanHub 总开关与自动联动开关同时开启时才处理事件。"""
        config = self.config
        enabled = True
        if isinstance(config, Mapping):
            if config.get("enabled") is not None:
                enabled = coerce_bool_flag(config.get("enabled"), True)
        elif hasattr(config, "enabled"):
            enabled = coerce_bool_flag(getattr(config, "enabled", True), True)
        if not enabled:
            return False
        return resolve_auto_sync_host_subscribe(config, True)

    def _log(self, level: str, message: str, *args: Any, **kwargs: Any) -> None:
        logger = self.logger
        if logger is None:
            return
        fn = getattr(logger, level, None) or getattr(logger, "info", None)
        if not callable(fn):
            return
        try:
            fn(message, *args, **kwargs)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 去重与持久化
    # ------------------------------------------------------------------
    def _iter_subscriptions(self):
        page = 1
        while True:
            batch, total = self.store.list_subscriptions(page=page, page_size=200)
            items = list(batch or [])
            for item in items:
                if isinstance(item, Mapping):
                    yield item
            if page * 200 >= int(total or 0) or not items:
                break
            page += 1

    def _find_duplicate(
        self,
        target: Mapping[str, Any],
        *,
        active_only: bool = True,
    ) -> tuple[Optional[dict[str, Any]], str]:
        dedupe_key = subscription_dedupe_key(
            str(target.get("media_type") or ""),
            target.get("tmdb_id"),
            target.get("douban_id"),
            str(target.get("title") or ""),
            target.get("year"),
            target.get("season"),
        )
        for existing in self._iter_subscriptions():
            if active_only and not _is_active_subscription(existing):
                continue
            if str(existing.get("dedupe_key") or "") == dedupe_key:
                return dict(existing), "dedupe_key"
            if _subscription_matches(existing, target):
                return dict(existing), "identity"
        return None, ""

    @staticmethod
    def _build_create_payload(target: Mapping[str, Any]) -> dict[str, Any]:
        # 不写入 account_id / target_path：TransferService 执行时会按当前
        # transfer.default_account_id 与 movie_target_path / tv_target_path /
        # default_target_path 动态解析，天然沿用 PanHub 当前默认转存配置。
        media_type = str(target.get("media_type") or "")
        is_movie = media_type == "movie"
        return {
            "title": str(target.get("title") or ""),
            "original_title": str(target.get("original_title") or ""),
            "media_type": media_type,
            "year": target.get("year"),
            "season": target.get("season"),
            "tmdb_id": target.get("tmdb_id"),
            "douban_id": target.get("douban_id"),
            "poster": str(target.get("poster") or ""),
            "provider": "p115",
            "quality_rules": {
                "prefer_4k": is_movie,
                "prefer_remux": is_movie,
                "upgrade_enabled": False,
            },
        }

    # ------------------------------------------------------------------
    # 事件入口
    # ------------------------------------------------------------------
    def handle_event(self, event: Any) -> dict[str, Any]:
        """处理宿主订阅新增事件；任何异常均被捕获记录，绝不向上抛出。"""
        try:
            return self._handle_event(event)
        except Exception as exc:
            self._log("warning", "PanHub 自动联动处理宿主订阅事件异常: %s", exc)
            return {"status": "error", "error": str(exc)}

    def _handle_event(self, event: Any) -> dict[str, Any]:
        if not self.is_enabled():
            self._log("debug", "PanHub 自动联动未启用，忽略宿主订阅事件")
            return {"status": "disabled"}

        target, reason = extract_host_subscribe_payload(event)
        if target is None:
            if reason:
                self._log("debug", "PanHub 自动联动忽略宿主订阅事件: %s", reason)
            return {"status": "ignored", "reason": reason}

        host_subscribe_id = target.get("host_subscribe_id") or ""
        title = target.get("title") or ""
        media_type = target.get("media_type") or ""
        year = target.get("year")
        season = target.get("season")

        if self.store is None or self.subscription_service is None:
            self._log(
                "warning",
                "PanHub 自动联动跳过：资产库或订阅服务不可用: host_subscribe_id=%s title=%s",
                host_subscribe_id,
                title,
            )
            return {"status": "skipped", "reason": "service_unavailable"}

        duplicate, matched_by = self._find_duplicate(target, active_only=True)
        if duplicate is not None:
            self._log(
                "info",
                "PanHub 自动联动跳过：已存在网盘订阅: host_subscribe_id=%s panhub_subscription_id=%s "
                "title=%s year=%s media_type=%s season=%s matched_by=%s",
                host_subscribe_id,
                duplicate.get("id"),
                title,
                year,
                media_type,
                season,
                matched_by,
            )
            return {
                "status": "skipped",
                "reason": "exists",
                "matched_by": matched_by,
                "subscription": duplicate,
            }

        payload = self._build_create_payload(target)
        try:
            created = self.subscription_service.create(payload)
        except SubscriptionError as exc:
            if int(getattr(exc, "code", 0) or 0) == 4302:
                existing, _matched_by = self._find_duplicate(target, active_only=False)
                self._log(
                    "info",
                    "PanHub 自动联动跳过：已存在网盘订阅: host_subscribe_id=%s panhub_subscription_id=%s "
                    "title=%s year=%s media_type=%s season=%s matched_by=dedupe_conflict",
                    host_subscribe_id,
                    (existing or {}).get("id"),
                    title,
                    year,
                    media_type,
                    season,
                )
                return {
                    "status": "skipped",
                    "reason": "exists",
                    "matched_by": "dedupe_conflict",
                    "subscription": existing,
                }
            self._log(
                "warning",
                "PanHub 自动联动创建网盘订阅失败: host_subscribe_id=%s title=%s error=%s",
                host_subscribe_id,
                title,
                exc,
            )
            return {"status": "error", "error": str(exc)}
        except Exception as exc:
            self._log(
                "warning",
                "PanHub 自动联动创建网盘订阅异常: host_subscribe_id=%s title=%s error=%s",
                host_subscribe_id,
                title,
                exc,
            )
            return {"status": "error", "error": str(exc)}

        self._log(
            "info",
            "PanHub 自动联动创建网盘订阅成功: host_subscribe_id=%s panhub_subscription_id=%s "
            "title=%s year=%s media_type=%s season=%s tmdb_id=%s douban_id=%s",
            host_subscribe_id,
            created.get("id"),
            title,
            year,
            media_type,
            season,
            target.get("tmdb_id"),
            target.get("douban_id"),
        )
        self._trigger_immediate_search(created)
        return {"status": "created", "subscription": created}

    def _trigger_immediate_search(self, created: Any) -> None:
        """新建活跃网盘订阅后触发一次后台立即搜索；异常完全隔离。"""
        try:
            if not isinstance(created, Mapping):
                return
            sub_id = str(created.get("id") or "").strip()
            if not sub_id:
                return
            if not _is_active_subscription(created):
                self._log(
                    "info",
                    "PanHub 自动联动跳过后台立即搜索：新建订阅非活跃状态: panhub_subscription_id=%s status=%s enabled=%s",
                    sub_id,
                    created.get("status"),
                    created.get("enabled"),
                )
                return
            trigger = getattr(self.subscription_service, "trigger_immediate_search", None)
            if not callable(trigger):
                return
            try:
                triggered = bool(trigger(sub_id, reason="host_subscribe_sync"))
            except TypeError:
                triggered = bool(trigger(sub_id))
            if not triggered:
                self._log(
                    "info",
                    "PanHub 自动联动后台立即搜索未调度: panhub_subscription_id=%s",
                    sub_id,
                )
        except Exception as exc:
            self._log(
                "warning",
                "PanHub 自动联动触发后台立即搜索异常（不影响宿主事件）: %s",
                exc,
            )
