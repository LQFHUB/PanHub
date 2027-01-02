# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub Phase 2 独立订阅服务。

核心能力：
- 订阅 CRUD（``status``：active / paused / completed，与 ``enabled`` 双向联动）；
- 定时追更：搜索关键词只取订阅标题或显式 ``keywords``，**绝不拼接年份**，
  ``year`` / ``season`` 仅通过 ``SearchRequest`` 做后置匹配过滤；
- 画质评估与洗版：按 ``quality_rules`` 与 ``best_quality_score`` / ``best_episode_count``
  判断是否值得升级转存；同链接（``dedupe_key``）自动去重；
- 命中入库、自动转存、统计更新与汇总通知。
"""
from __future__ import annotations

import hashlib
import inspect
import json
import threading
import time
from collections import Counter
from typing import Any, Callable, Optional

from ..search.aggregator import CLOUD_TYPE_VALUES
from ..search.link_check import MAX_BATCH, link_checker
from ..search.matching import (
    infer_media_type,
    is_iso_filename,
    is_iso_resource,
    is_video_filename,
    parse_episode_numbers,
    parse_quality_info,
    parse_size_bytes,
    title_matches,
)
from ..search.types import SearchRequest
from .tmdb_episodes import TmdbEpisodeClient

try:  # 相对导入（作为插件包加载）
    from ..core.logging import logger
except ImportError:  # pragma: no cover - 兼容插件目录直接加入 sys.path
    from core.logging import logger


VALID_MEDIA_TYPES = {"movie", "tv", "mixed"}
VALID_STATUSES = {"active", "paused", "completed"}
VALID_SOURCES = {"pansou", "tg_channel"}
_QUALITY_RANK = {"": 0, "480p": 1, "720p": 2, "1080p": 3, "2160p": 4}
_QUALITY_ALIASES = {
    "": "",
    "4k": "2160p",
    "uhd": "2160p",
    "2160": "2160p",
    "2160p": "2160p",
    "1080": "1080p",
    "1080p": "1080p",
    "fhd": "1080p",
    "720": "720p",
    "720p": "720p",
    "480": "480p",
    "480p": "480p",
}
_SUBSCRIPTION_CONFIG_DEFAULTS = {
    "enabled": True,
    "cron": "0 * * * *",
    "max_per_run": 20,
    "auto_transfer": True,
    "cloud_types": ["115"],
    "sources": ["pansou", "tg_channel"],
    "min_size_mb": 0,
    "max_size_mb": 0,
    "keep_days": 90,
    "notify": True,
}


class SubscriptionError(RuntimeError):
    """订阅业务错误，携带契约错误码（4301..4304 / 4404）。"""

    def __init__(self, message: str, code: int = 4301) -> None:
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


def _parse_optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise SubscriptionError(f"无效的整数参数: {value}", 4301) from exc


def _normalize_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.replace("，", ",")
        parts = [p.strip() for p in text.replace("\n", ",").split(",")]
        return [p for p in parts if p]
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            text = str(item or "").strip()
            if text and text not in out:
                out.append(text)
        return out
    raise SubscriptionError("关键词参数必须是字符串列表", 4301)


def normalize_quality_rules(
    value: Any, *, media_type: Optional[str] = None
) -> dict[str, Any]:
    """规范化画质/洗版规则，兼容 dict / JSON 字符串。

    - v0.9.0 起 ``upgrade_enabled`` 默认 ``False``（默认不洗版）；
    - 电影订阅默认 ``prefer_4k=True`` / ``prefer_remux=True``，优先 Remux 与 4K。
    """
    if value in (None, ""):
        raw: dict[str, Any] = {}
    elif isinstance(value, str):
        try:
            parsed = json.loads(value)
        except Exception as exc:
            raise SubscriptionError("quality_rules 不是合法 JSON", 4301) from exc
        raw = parsed if isinstance(parsed, dict) else {}
    elif isinstance(value, dict):
        raw = dict(value)
    else:
        raise SubscriptionError("quality_rules 必须是对象", 4301)
    min_raw = str(raw.get("min_quality") or "").strip().lower()
    if min_raw not in _QUALITY_ALIASES:
        raise SubscriptionError(f"无效的最低画质: {min_raw}", 4301)
    prefer_default = str(media_type or "").strip().lower() == "movie"
    return {
        "prefer_4k": bool(raw.get("prefer_4k", prefer_default)),
        "prefer_remux": bool(raw.get("prefer_remux", prefer_default)),
        "min_quality": _QUALITY_ALIASES[min_raw],
        "upgrade_enabled": bool(raw.get("upgrade_enabled", False)),
    }


def _normalize_episode_list(value: Any, field_name: str) -> list[int]:
    """规范化集号列表（支持列表或逗号字符串），仅允许正整数集号。"""
    if value in (None, ""):
        return []
    if isinstance(value, str):
        text = value.strip().strip("[]")
        raw_items = [part.strip() for part in text.replace("，", ",").split(",") if part.strip()]
    elif isinstance(value, (list, tuple, set)):
        raw_items = list(value)
    else:
        raise SubscriptionError(f"{field_name} 必须是整数列表", 4301)
    episodes: set[int] = set()
    for item in raw_items:
        try:
            ep = int(item)
        except (TypeError, ValueError) as exc:
            raise SubscriptionError(f"{field_name} 包含无效集号: {item}", 4301) from exc
        if ep <= 0:
            raise SubscriptionError(f"{field_name} 集号必须为正整数: {item}", 4301)
        episodes.add(ep)
    return sorted(episodes)


def subscription_dedupe_key(
    media_type: str,
    tmdb_id: Any,
    douban_id: Any,
    title: str,
    year: Any,
    season: Any = None,
) -> str:
    """订阅稳定去重键：sha1(media_type|tmdb_id|douban_id|title.lower()|year|season)。"""
    raw = "|".join([
        str(media_type or "").strip().lower(),
        "" if tmdb_id in (None, "") else str(tmdb_id),
        "" if douban_id in (None, "") else str(douban_id),
        str(title or "").strip().lower(),
        "" if year in (None, "") else str(year),
        "" if season in (None, "") else str(season),
    ])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _validate_target_path(value: Any) -> str:
    raw = str(value or "")
    if not raw:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise SubscriptionError(f"目标路径非法（不允许控制字符）: {raw!r}", 4301)
    path = raw.strip()
    if not path:
        return ""
    if not path.startswith("/") or ".." in path or "\\" in path:
        raise SubscriptionError(f"目标路径非法（必须以 / 开头且不含路径穿越）: {path}", 4301)
    return path


def _resolution_rank(resolution: str) -> int:
    key = str(resolution or "").strip().lower()
    if key in _QUALITY_ALIASES:
        return _QUALITY_RANK.get(_QUALITY_ALIASES[key], 0)
    return _QUALITY_RANK.get(key, 0)


def _is_active_subscription_record(sub: Any) -> bool:
    """新建订阅仅在 enabled=True 且 status=active 时视为活跃可追更。"""
    if not isinstance(sub, dict):
        return False
    status = str(sub.get("status") or "active").strip().lower()
    if status != "active":
        return False
    enabled = sub.get("enabled")
    if enabled is None:
        return False
    if isinstance(enabled, str):
        return enabled.strip().lower() in {"1", "true", "yes", "on"}
    return bool(enabled)


class SubscriptionService:
    """独立订阅 CRUD、执行与洗版升级服务。"""

    def __init__(
        self,
        config: Any,
        store: Any,
        search_service: Any,
        transfer_service: Any,
        *,
        notification: Optional[Callable[[str, str, str], None]] = None,
        tmdb_client: Optional[Any] = None,
    ) -> None:
        self.config = config
        self.store = store
        self.search_service = search_service
        self.transfer_service = transfer_service
        self.notification = notification
        self.tmdb_client = tmdb_client
        self._manual_total_ids: set[str] = set()
        try:
            self.store.ensure_initialized()
        except Exception:
            pass
        # 按 subscription_id 维护轻量在途执行集合：后台立即搜索、定时 run_all
        # 与手动「立即追更」共享同一把防重锁，避免并发撞车重复转存。
        self._run_guard_lock = threading.Lock()
        self._run_owners: dict[str, Any] = {}
        self._immediate_threads_lock = threading.Lock()
        self._immediate_threads: set[threading.Thread] = set()

    # ------------------------------------------------------------------
    # 配置 / 通知
    # ------------------------------------------------------------------
    @property
    def sub_config(self) -> dict[str, Any]:
        merged = dict(_SUBSCRIPTION_CONFIG_DEFAULTS)
        merged.update(_section(self.config, "subscriptions"))
        return merged

    def _notify(self, title: str, text: str) -> None:
        if self.notification is None:
            return
        if not bool(_cfg(self.config, "notify", "enabled", True)):
            return
        if not bool(self.sub_config.get("notify", True)):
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
            logger.warning("PanHub 订阅通知发送失败", exc_info=True)

    # ------------------------------------------------------------------
    # 字段规范化与校验
    # ------------------------------------------------------------------
    def _normalize_payload(
        self,
        raw: dict[str, Any],
        *,
        existing: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        cfg = self.sub_config
        data = dict(raw or {})
        title = str(data.get("title") or "").strip()
        if not title:
            raise SubscriptionError("订阅标题不能为空", 4301)
        media_type = str(data.get("media_type") or "movie").strip().lower()
        if media_type not in VALID_MEDIA_TYPES:
            raise SubscriptionError(f"不支持的媒体类型: {media_type}", 4301)

        year = _parse_optional_int(data.get("year"))
        season = _parse_optional_int(data.get("season"))
        tmdb_id = _parse_optional_int(data.get("tmdb_id"))
        douban_id = data.get("douban_id")
        douban_id = str(douban_id).strip() if douban_id not in (None, "") else None

        keywords = _normalize_str_list(data.get("keywords"))
        exclude_keywords = _normalize_str_list(data.get("exclude_keywords"))

        raw_sources = data.get("sources")
        if raw_sources is None:
            raw_sources = list(cfg.get("sources") or ["pansou", "tg_channel"])
        sources = _normalize_str_list(raw_sources)
        invalid_sources = [s for s in sources if s not in VALID_SOURCES]
        if invalid_sources:
            raise SubscriptionError(f"不支持的搜索源: {', '.join(invalid_sources)}", 4301)

        raw_cloud = data.get("cloud_types")
        if raw_cloud is None:
            raw_cloud = list(cfg.get("cloud_types") or ["115"])
        cloud_types = [c.lower() for c in _normalize_str_list(raw_cloud)]
        invalid_cloud = [c for c in cloud_types if c not in CLOUD_TYPE_VALUES]
        if invalid_cloud:
            raise SubscriptionError(f"不支持的网盘类型: {', '.join(invalid_cloud)}", 4301)

        target_path = _validate_target_path(data.get("target_path"))
        raw_status = data.get("status")
        if raw_status in (None, ""):
            if existing is None and "enabled" in data and data.get("enabled") is not None:
                status = "active" if bool(data.get("enabled")) else "paused"
            else:
                status = "active"
        else:
            status = str(raw_status).strip().lower()
        if status not in VALID_STATUSES:
            raise SubscriptionError(f"无效的订阅状态: {status}", 4301)
        enabled = status == "active"

        quality_rules = normalize_quality_rules(
            data.get("quality_rules"), media_type=media_type
        )

        raw_start = data.get("start_episode")
        if raw_start in (None, ""):
            start_episode = _safe_int(
                existing.get("start_episode") if existing else 1, 1
            ) or 1
        else:
            try:
                start_episode = int(raw_start)
            except (TypeError, ValueError) as exc:
                raise SubscriptionError("start_episode 必须为 >= 1 的正整数", 4301) from exc
            if start_episode < 1:
                raise SubscriptionError("start_episode 必须为 >= 1 的正整数", 4301)

        raw_total = data.get("total_episodes")
        if raw_total in (None, ""):
            total_episodes = _safe_int(
                existing.get("total_episodes") if existing else 0, 0
            )
        else:
            try:
                total_episodes = int(raw_total)
            except (TypeError, ValueError) as exc:
                raise SubscriptionError("total_episodes 必须为 >= 0 的整数", 4301) from exc
            if total_episodes < 0:
                raise SubscriptionError("total_episodes 必须为 >= 0 的整数", 4301)

        if "collected_episodes" in data and data.get("collected_episodes") not in (None, ""):
            try:
                collected_episodes = int(data.get("collected_episodes"))
            except (TypeError, ValueError) as exc:
                raise SubscriptionError("collected_episodes 必须为 >= 0 的整数", 4301) from exc
            if collected_episodes < 0:
                raise SubscriptionError("collected_episodes 必须为 >= 0 的整数", 4301)
        else:
            collected_episodes = _safe_int(
                existing.get("collected_episodes") if existing else 0, 0
            )

        if "downloaded_episodes" in data:
            downloaded_episodes = _normalize_episode_list(
                data.get("downloaded_episodes"), "downloaded_episodes"
            )
        elif existing is not None:
            downloaded_episodes = list(existing.get("downloaded_episodes") or [])
        else:
            downloaded_episodes = []

        if "missing_episodes" in data:
            missing_episodes = _normalize_episode_list(
                data.get("missing_episodes"), "missing_episodes"
            )
        elif existing is not None:
            missing_episodes = list(existing.get("missing_episodes") or [])
        else:
            missing_episodes = []

        min_size_mb = _safe_int(data.get("min_size_mb"), _safe_int(cfg.get("min_size_mb"), 0))
        max_size_mb = _safe_int(data.get("max_size_mb"), _safe_int(cfg.get("max_size_mb"), 0))
        if min_size_mb < 0 or max_size_mb < 0:
            raise SubscriptionError("体积过滤不能为负数", 4301)
        if max_size_mb > 0 and min_size_mb > max_size_mb:
            raise SubscriptionError("min_size_mb 不能大于 max_size_mb", 4301)

        provider = str(data.get("provider") or "p115").strip().lower() or "p115"
        auto_transfer_raw = data.get("auto_transfer")
        auto_transfer = bool(cfg.get("auto_transfer", True)) if auto_transfer_raw is None else bool(auto_transfer_raw)

        record = {
            "dedupe_key": subscription_dedupe_key(
                media_type, tmdb_id, douban_id, title, year, season
            ),
            "title": title,
            "original_title": str(data.get("original_title") or "").strip(),
            "media_type": media_type,
            "year": year,
            "season": season,
            "tmdb_id": tmdb_id,
            "douban_id": douban_id,
            "provider": provider,
            "status": status,
            "poster": str(data.get("poster") or "").strip(),
            "keywords": keywords,
            "exclude_keywords": exclude_keywords,
            "sources": sources,
            "cloud_types": cloud_types,
            "quality_rules": quality_rules,
            "account_id": str(data.get("account_id") or "").strip(),
            "target_path": target_path,
            "auto_transfer": auto_transfer,
            "cron": str(data.get("cron") or ""),
            "min_size_mb": min_size_mb,
            "max_size_mb": max_size_mb,
            "enabled": enabled,
            "total_episodes": total_episodes,
            "start_episode": start_episode,
            "collected_episodes": collected_episodes,
            "downloaded_episodes": downloaded_episodes,
            "missing_episodes": missing_episodes,
        }
        if existing is None:
            record["best_quality_score"] = 0
            record["best_episode_count"] = 0
        return record

    def _iter_all_subscriptions(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = 1
        while True:
            batch, total = self.store.list_subscriptions(page=page, page_size=200)
            items.extend(batch)
            if page * 200 >= int(total or 0) or not batch:
                break
            page += 1
        return items

    def _ensure_unique_dedupe(self, dedupe_key: str, *, exclude_id: Optional[str] = None) -> None:
        for item in self._iter_all_subscriptions():
            if item.get("dedupe_key") != dedupe_key:
                continue
            if exclude_id and item.get("id") == exclude_id:
                continue
            raise SubscriptionError("订阅已存在（重复订阅）", 4302)

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    def list(
        self,
        *,
        enabled: Optional[bool] = None,
        keyword: str = "",
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        page_i = max(1, _safe_int(page, 1))
        size_i = max(1, min(500, _safe_int(page_size, 50)))
        status_norm = str(status or "").strip().lower()
        if status_norm and status_norm not in VALID_STATUSES:
            raise SubscriptionError(f"无效的订阅状态: {status_norm}", 4301)
        items, total = self.store.list_subscriptions(
            enabled=enabled,
            keyword=str(keyword or "").strip() or None,
            status=status_norm or None,
            page=page_i,
            page_size=size_i,
        )
        return {"items": items, "total": total, "page": page_i, "page_size": size_i}

    def get(self, sub_id: str) -> Optional[dict[str, Any]]:
        return self.store.get_subscription(str(sub_id))

    # ------------------------------------------------------------------
    # TMDB 季总集数 / 115 实际集数核对
    # ------------------------------------------------------------------
    @staticmethod
    def _effective_tv_season(sub: dict[str, Any]) -> int:
        raw = sub.get("season")
        if raw in (None, ""):
            return 1
        try:
            season = int(raw)
        except (TypeError, ValueError):
            return 1
        return season if season >= 0 else 1

    def _resolve_tmdb_client(self) -> Any:
        if self.tmdb_client is None:
            self.tmdb_client = TmdbEpisodeClient(self.config)
        return self.tmdb_client

    def _fetch_tmdb_episode_count(
        self, sub: dict[str, Any], *, use_cache: bool = True
    ) -> int:
        """查询 TMDB 该季总集数；任何异常安全回退为 0，绝不中断追更。"""
        try:
            client = self._resolve_tmdb_client()
        except Exception as exc:
            logger.warning("[PanHub] TMDB 客户端初始化失败，跳过总集数查询: %s", exc)
            return 0
        tmdb_id = sub.get("tmdb_id")
        try:
            tmdb_id = int(tmdb_id) if tmdb_id not in (None, "") else None
        except (TypeError, ValueError):
            tmdb_id = None
        season = self._effective_tv_season(sub)
        title = str(sub.get("title") or "")
        year = sub.get("year")
        fetched = None
        for method_name in (
            "fetch_season_episode_count",
            "get_season_episode_count",
            "fetch_total_episodes",
        ):
            fn = getattr(client, method_name, None)
            if not callable(fn):
                continue
            try:
                fetched = fn(
                    tmdb_id=tmdb_id, season=season,
                    title=title, year=year, use_cache=use_cache,
                )
            except TypeError:
                try:
                    fetched = fn(tmdb_id, season, title=title, year=year)
                except Exception as exc:
                    logger.warning(
                        "[PanHub] TMDB 季总集数查询失败（安全回退）: title=%s error=%s",
                        title, exc,
                    )
                    return 0
            except Exception as exc:
                logger.warning(
                    "[PanHub] TMDB 季总集数查询失败（安全回退）: title=%s error=%s",
                    title, exc,
                )
                return 0
            break
        if fetched is None:
            return 0
        try:
            count = int(fetched)
        except (TypeError, ValueError):
            return 0
        if count > 0:
            logger.info(
                "[PanHub] TMDB 季总集数获取成功: title=%s tmdb_id=%s season=%s total_episodes=%s",
                title, tmdb_id, season, count,
            )
        return count if count > 0 else 0

    def _apply_tmdb_total_if_needed(
        self, record: dict[str, Any], *, allow_when_positive: bool = False,
        use_cache: bool = True,
    ) -> None:
        if str(record.get("media_type") or "").lower() != "tv":
            return
        current_total = _safe_int(record.get("total_episodes"), 0)
        if current_total > 0 and not allow_when_positive:
            return
        try:
            count = self._fetch_tmdb_episode_count(record, use_cache=use_cache)
        except Exception:
            count = 0
        if count > 0:
            record["total_episodes"] = count

    def collect_existing_episodes(self, sub: dict[str, Any]) -> list[int]:
        """从 115 目标转存目录（含片名/季子目录）核对实际已落盘视频集号。"""
        fn = getattr(self.transfer_service, "list_remote_video_files", None)
        if not callable(fn):
            return []
        season = self._effective_tv_season(sub)
        try:
            files = fn(
                provider=str(sub.get("provider") or "p115"),
                account_id=sub.get("account_id") or None,
                target_path=str(sub.get("target_path") or ""),
                media_type=str(sub.get("media_type") or "tv"),
                title=str(sub.get("title") or ""),
                original_title=str(sub.get("original_title") or ""),
                season=season,
            )
        except Exception as exc:
            logger.warning(
                "[PanHub] 115 目标目录实际集数核对失败（跳过本次核对）: title=%s error=%s",
                sub.get("title") or "", exc,
            )
            return []
        episodes: set[int] = set()
        for entry in files or []:
            if isinstance(entry, str):
                name = entry
            elif isinstance(entry, dict):
                if entry.get("is_dir"):
                    continue
                name = str(entry.get("name") or entry.get("file_name") or "")
            else:
                if bool(getattr(entry, "is_dir", False)):
                    continue
                name = str(getattr(entry, "name", "") or "")
            if not name or not is_video_filename(name):
                continue
            episodes.update(parse_episode_numbers(name, season=season))
        return sorted(episodes)

    def _apply_collected_state(
        self,
        sub: dict[str, Any],
        existing_eps: list[int],
        *,
        persist: bool = True,
    ) -> bool:
        """根据实际已存在的集号更新收集进度；齐集时返回 True 并结束订阅。"""
        sub_id = str(sub.get("id") or "")
        total_episodes = _safe_int(sub.get("total_episodes"), 0)
        start_episode = max(1, _safe_int(sub.get("start_episode"), 1))
        existing_set = {int(ep) for ep in existing_eps if int(ep) > 0}
        target_set: set[int] = set()
        if total_episodes > 0:
            target_set = set(range(start_episode, total_episodes + 1))
            missing = sorted(target_set - existing_set)
            collected = len(target_set & existing_set)
        else:
            missing = []
            collected = len(existing_set)
        downloaded = sorted(existing_set)
        completed = bool(
            total_episodes > 0
            and target_set
            and target_set.issubset(existing_set)
        )
        updates: dict[str, Any] = {
            "total_episodes": total_episodes,
            "start_episode": start_episode,
            "collected_episodes": collected,
            "downloaded_episodes": downloaded,
            "missing_episodes": missing,
        }
        sub.update(updates)
        if completed:
            already_completed = (
                str(sub.get("status") or "").lower() == "completed"
                and not bool(sub.get("enabled"))
            )
            sub["status"] = "completed"
            sub["enabled"] = False
            updates["status"] = "completed"
            updates["enabled"] = False
            if not already_completed:
                logger.info(
                    "[PanHub] 剧集齐集自动结束订阅: sub_id=%s title=%s season=%s "
                    "start_episode=%s total_episodes=%s collected=%s",
                    sub_id,
                    sub.get("title") or "",
                    self._effective_tv_season(sub),
                    start_episode,
                    total_episodes,
                    collected,
                )
        if persist and sub_id:
            try:
                self.store.update_subscription_stats(sub_id, **updates)
            except Exception:
                logger.warning(
                    "[PanHub] 更新订阅剧集进度失败: sub_id=%s", sub_id, exc_info=True,
                )
        return completed

    def refresh_tv_progress(
        self,
        sub: dict[str, Any],
        *,
        refresh_tmdb: bool = False,
        allow_positive_total: bool = True,
        use_cache: bool = True,
        persist: bool = True,
    ) -> tuple[list[int], bool]:
        """刷新剧集总集数并核对 115 实际集数，返回 ``(existing_eps, completed)``。"""
        if refresh_tmdb:
            self._apply_tmdb_total_if_needed(
                sub, allow_when_positive=allow_positive_total, use_cache=use_cache,
            )
        existing = self.collect_existing_episodes(sub)
        completed = self._apply_collected_state(sub, existing, persist=persist)
        return existing, completed

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        record = self._normalize_payload(payload, existing=None)
        explicit_total = (
            "total_episodes" in (payload or {})
            and (payload or {}).get("total_episodes") not in (None, "")
            and _safe_int((payload or {}).get("total_episodes"), 0) > 0
        )
        self._apply_tmdb_total_if_needed(record, allow_when_positive=False)
        self._ensure_unique_dedupe(record["dedupe_key"])
        created = self.store.upsert_subscription(record)
        if explicit_total and created.get("id"):
            self._manual_total_ids.add(str(created["id"]))
        return created

    def update(self, sub_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        existing = self.store.get_subscription(str(sub_id))
        if existing is None:
            raise SubscriptionError("订阅不存在", 4404)
        patch = dict(payload or {})
        merged = {
            "title": existing.get("title"),
            "original_title": existing.get("original_title"),
            "media_type": existing.get("media_type"),
            "year": existing.get("year"),
            "season": existing.get("season"),
            "tmdb_id": existing.get("tmdb_id"),
            "douban_id": existing.get("douban_id"),
            "provider": existing.get("provider"),
            "status": existing.get("status"),
            "poster": existing.get("poster"),
            "keywords": existing.get("keywords"),
            "exclude_keywords": existing.get("exclude_keywords"),
            "sources": existing.get("sources"),
            "cloud_types": existing.get("cloud_types"),
            "quality_rules": existing.get("quality_rules"),
            "account_id": existing.get("account_id"),
            "target_path": existing.get("target_path"),
            "auto_transfer": existing.get("auto_transfer"),
            "cron": existing.get("cron"),
            "min_size_mb": existing.get("min_size_mb"),
            "max_size_mb": existing.get("max_size_mb"),
            "enabled": existing.get("enabled"),
            "total_episodes": existing.get("total_episodes"),
            "start_episode": existing.get("start_episode"),
            "collected_episodes": existing.get("collected_episodes"),
            "downloaded_episodes": existing.get("downloaded_episodes"),
            "missing_episodes": existing.get("missing_episodes"),
        }
        # status / enabled 联动
        if "status" in patch and patch.get("status") not in (None, ""):
            merged["status"] = str(patch.get("status")).strip().lower()
        elif "enabled" in patch and patch.get("enabled") is not None:
            merged["enabled"] = bool(patch.get("enabled"))
            merged["status"] = "active" if merged["enabled"] else "paused"
        else:
            # 保持既有状态与其 enabled 一致
            if str(existing.get("status") or "") in {"paused", "completed"}:
                merged["status"] = str(existing.get("status"))
            elif existing.get("enabled"):
                merged["status"] = "active"
            else:
                merged["status"] = "paused"

        for key, value in patch.items():
            if key in {"status", "enabled"}:
                continue
            if key == "quality_rules" and isinstance(value, dict):
                base_rules = dict(existing.get("quality_rules") or {})
                base_rules.update(value)
                merged["quality_rules"] = base_rules
            elif key in merged:
                merged[key] = value
        record = self._normalize_payload(merged, existing=existing)
        explicit_total = (
            "total_episodes" in patch
            and patch.get("total_episodes") not in (None, "")
        )
        identity_changed = (
            str(existing.get("tmdb_id") or "") != str(record.get("tmdb_id") or "")
            or str(existing.get("season") or "") != str(record.get("season") or "")
        )
        if str(record.get("media_type") or "").lower() == "tv":
            if explicit_total:
                if _safe_int(record.get("total_episodes"), 0) <= 0:
                    self._apply_tmdb_total_if_needed(record, allow_when_positive=False)
            elif identity_changed:
                # TMDB ID 或季号变化：旧总集数失效，重新按新季查询
                record["total_episodes"] = 0
                self._apply_tmdb_total_if_needed(record, allow_when_positive=False)
            elif _safe_int(record.get("total_episodes"), 0) <= 0:
                self._apply_tmdb_total_if_needed(record, allow_when_positive=False)
        # 修改 start_episode 扩大目标区间（如改小）/ total_episodes 增大时，
        # 若此前已 completed 则自动重新激活追更。
        status_patch_explicit = (
            ("status" in patch and patch.get("status") not in (None, ""))
            or ("enabled" in patch and patch.get("enabled") is not None)
        )
        if (
            not status_patch_explicit
            and str(existing.get("status") or "").lower() == "completed"
        ):
            old_start = max(1, _safe_int(existing.get("start_episode"), 1))
            new_start = max(1, _safe_int(record.get("start_episode"), 1))
            old_total = _safe_int(existing.get("total_episodes"), 0)
            new_total = _safe_int(record.get("total_episodes"), 0)
            if new_start < old_start or new_total > old_total:
                record["status"] = "active"
                record["enabled"] = True
                logger.info(
                    "[PanHub] 订阅目标区间扩大，重新激活追更: sub_id=%s title=%s "
                    "start_episode=%s->%s total_episodes=%s->%s",
                    sub_id, record.get("title") or "",
                    old_start, new_start, old_total, new_total,
                )
        self._ensure_unique_dedupe(record["dedupe_key"], exclude_id=str(sub_id))
        record["id"] = str(sub_id)
        if explicit_total and _safe_int(record.get("total_episodes"), 0) > 0:
            self._manual_total_ids.add(str(sub_id))
        elif identity_changed or ("total_episodes" in patch and patch.get("total_episodes") in (0, "0")):
            self._manual_total_ids.discard(str(sub_id))
        return self.store.upsert_subscription(record)

    def delete(self, sub_id: str) -> bool:
        return bool(self.store.delete_subscription(str(sub_id)))

    def list_hits(
        self,
        sub_id: str,
        *,
        status: str = "",
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        if self.store.get_subscription(str(sub_id)) is None:
            raise SubscriptionError("订阅不存在", 4404)
        page_i = max(1, _safe_int(page, 1))
        size_i = max(1, min(500, _safe_int(page_size, 50)))
        items, total = self.store.list_subscription_hits(
            str(sub_id),
            status=str(status or "").strip() or None,
            page=page_i,
            page_size=size_i,
        )
        return {"items": items, "total": total, "page": page_i, "page_size": size_i}

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------
    @staticmethod
    def _item_to_dict(item: Any) -> dict[str, Any]:
        if isinstance(item, dict):
            return dict(item)
        to_dict = getattr(item, "to_dict", None)
        if callable(to_dict):
            try:
                return dict(to_dict())
            except Exception:
                pass
        fields = (
            "id", "title", "resource_type", "cloud_type", "url", "share_url",
            "password", "share_code", "source", "source_channel", "source_url",
            "message_url", "channel", "published_at", "size_bytes", "size_text",
            "media_type", "year", "season", "tags", "description", "provider",
            "account_id",
        )
        out: dict[str, Any] = {}
        for name in fields:
            if hasattr(item, name):
                out[name] = getattr(item, name)
        return out

    @staticmethod
    def _url_without_password(url: str) -> str:
        raw = str(url or "").strip()
        if not raw:
            return ""
        return raw.split("?", 1)[0].rstrip("/")

    def _build_hit(self, sub: dict[str, Any], candidate: dict[str, Any], *,
                   keyword: str, status: str = "new") -> tuple[dict[str, Any], str]:
        sub_id = str(sub["id"])
        resource_type = str(candidate.get("resource_type") or candidate.get("cloud_type") or "115").lower()
        share_url = str(candidate.get("share_url") or candidate.get("url") or "")
        share_code = str(candidate.get("share_code") or "")
        password = str(candidate.get("password") or "")
        code_or_url = share_code or self._url_without_password(share_url)
        dedupe_key = hashlib.sha1(
            f"{sub_id}|{resource_type}|{code_or_url}".encode("utf-8")
        ).hexdigest()
        now = _now()
        record = {
            "subscription_id": sub_id,
            "resource_type": resource_type,
            "share_url": share_url,
            "password": password,
            "share_code": share_code or None,
            "title": candidate.get("title"),
            "source": candidate.get("source") or "",
            "source_channel": candidate.get("source_channel") or candidate.get("channel") or "",
            "source_url": candidate.get("source_url") or candidate.get("message_url") or "",
            "published_at": candidate.get("published_at") or "",
            "size_bytes": _safe_int(candidate.get("size_bytes"), 0),
            "size_text": candidate.get("size_text") or "",
            "status": status,
            "transfer_id": None,
            "matched_keyword": keyword,
            "dedupe_key": dedupe_key,
            "first_seen_at": now,
            "last_seen_at": now,
            "created_at": now,
            "updated_at": now,
        }
        return record, dedupe_key

    def _make_transfer_payload(
        self,
        sub: dict[str, Any],
        candidate: dict[str, Any],
        *,
        sub_id: str,
        sub_title: str,
        sub_media: str,
        sub_year: Any,
        sub_season: Any,
        sub_provider: str,
        hit_id: str,
        extra: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        share_url = str(candidate.get("share_url") or candidate.get("url") or "")
        payload = {
            "url": share_url,
            "password": candidate.get("password") or "",
            "title": candidate.get("title") or sub_title,
            "resource_type": candidate.get("resource_type") or candidate.get("cloud_type") or "115",
            "provider": candidate.get("provider") or sub_provider,
            "account_id": sub.get("account_id") or None,
            "target_path": sub.get("target_path") or None,
            "media_type": candidate.get("_media_type") or sub_media,
            "year": candidate.get("year") if candidate.get("year") is not None else sub_year,
            "season": candidate.get("season") if candidate.get("season") is not None else sub_season,
            "size_bytes": int(candidate.get("_size_bytes") or 0),
            "source": "subscription",
            "source_channel": candidate.get("source_channel") or candidate.get("channel") or "",
            "source_url": candidate.get("source_url") or candidate.get("message_url") or "",
            "subscription_id": sub_id,
            "hit_id": hit_id,
        }
        if extra:
            payload.update(extra)
        return payload

    @staticmethod
    def _preview_file_entries(preview: Any) -> list[dict[str, Any]]:
        if isinstance(preview, dict):
            files = preview.get("files") or []
        else:
            files = getattr(preview, "files", None) or []
        entries: list[dict[str, Any]] = []
        for item in files or []:
            if isinstance(item, dict):
                entries.append({
                    "file_id": str(item.get("file_id") or item.get("id") or ""),
                    "name": str(item.get("name") or item.get("file_name") or ""),
                    "is_dir": bool(item.get("is_dir", False)),
                })
            else:
                entries.append({
                    "file_id": str(getattr(item, "file_id", "") or ""),
                    "name": str(getattr(item, "name", "") or ""),
                    "is_dir": bool(getattr(item, "is_dir", False)),
                })
        return entries

    def _inspect_share_iso(
        self,
        sub: dict[str, Any],
        share_url: str,
        password: str,
    ) -> dict[str, Any]:
        """检查分享快照文件列表是否全部/混有 ISO 资源。"""
        list_fn = getattr(self.transfer_service, "list_share_files", None)
        preview_fn = getattr(self.transfer_service, "preview", None)
        if not callable(list_fn) and not callable(preview_fn):
            return {"available": False}
        account_id = sub.get("account_id") or None
        preview: Any = None
        try:
            if callable(list_fn):
                preview = list_fn(share_url, password, account_id)
            else:
                preview = preview_fn(share_url, password, account_id)
        except TypeError:
            try:
                if callable(list_fn):
                    preview = list_fn(share_url, password)
                else:
                    preview = preview_fn(share_url, password)
            except Exception:
                return {"available": False}
        except Exception:
            return {"available": False}
        entries = self._preview_file_entries(preview)
        if not entries:
            return {"available": False}
        iso_entries: list[dict[str, Any]] = []
        video_entries: list[dict[str, Any]] = []
        for entry in entries:
            if entry.get("is_dir"):
                continue
            name = str(entry.get("name") or "")
            if not name:
                continue
            if is_iso_filename(name) or is_iso_resource(name):
                iso_entries.append(entry)
            elif is_video_filename(name):
                video_entries.append(entry)
        has_iso = bool(iso_entries)
        video_ids: list[str] = []
        for entry in video_entries:
            fid = str(entry.get("file_id") or "")
            if fid and fid not in video_ids:
                video_ids.append(fid)
        return {
            "available": True,
            "has_iso": has_iso,
            "all_iso": bool(has_iso and not video_entries),
            "mixed": bool(has_iso and video_entries),
            "iso_count": len(iso_entries),
            "video_file_ids": video_ids,
            "total_count": len(entries),
        }

    def _inspect_incremental_share(
        self,
        sub: dict[str, Any],
        share_url: str,
        password: str,
        existing_eps: list[int],
    ) -> dict[str, Any]:
        """检查同分享链接是否包含目标区间内的新剧集，返回可精准转存的 file_id 列表。"""
        list_fn = getattr(self.transfer_service, "list_share_files", None)
        preview_fn = getattr(self.transfer_service, "preview", None)
        if not callable(list_fn) and not callable(preview_fn):
            return {"available": False}
        account_id = sub.get("account_id") or None
        try:
            if callable(list_fn):
                preview = list_fn(share_url, password, account_id)
            else:
                preview = preview_fn(share_url, password, account_id)
        except TypeError:
            try:
                if callable(list_fn):
                    preview = list_fn(share_url, password)
                else:
                    preview = preview_fn(share_url, password)
            except Exception as exc:
                logger.warning(
                    "[PanHub] 分享快照查询失败，跳过同分享增量检查: sub_id=%s error=%s",
                    sub.get("id") or "", exc,
                )
                return {"available": False, "error": str(exc)}
        except Exception as exc:
            logger.warning(
                "[PanHub] 分享快照查询失败，跳过同分享增量检查: sub_id=%s error=%s",
                sub.get("id") or "", exc,
            )
            return {"available": False, "error": str(exc)}
        entries = self._preview_file_entries(preview)
        iso_entries = []
        non_iso_video_entries = []
        for entry in entries:
            if entry.get("is_dir"):
                continue
            file_name = str(entry.get("name") or "")
            if not file_name:
                continue
            if is_iso_filename(file_name) or is_iso_resource(file_name):
                iso_entries.append(entry)
            elif is_video_filename(file_name):
                non_iso_video_entries.append(entry)
        if iso_entries and not non_iso_video_entries:
            return {
                "available": True,
                "all_iso": True,
                "iso_count": len(iso_entries),
                "total_count": len(entries),
            }
        season = self._effective_tv_season(sub)
        share_eps: set[int] = set()
        episode_files: list[tuple[set[int], str]] = []
        for entry in entries:
            if entry.get("is_dir"):
                continue
            name = entry.get("name") or ""
            if not name or not is_video_filename(name):
                continue
            eps = set(parse_episode_numbers(name, season=season))
            if not eps:
                continue
            share_eps.update(eps)
            file_id = str(entry.get("file_id") or "")
            if file_id:
                episode_files.append((eps, file_id))
        existing_set = {int(ep) for ep in existing_eps if int(ep) > 0}
        total_episodes = _safe_int(sub.get("total_episodes"), 0)
        start_episode = max(1, _safe_int(sub.get("start_episode"), 1))
        new_eps = {ep for ep in share_eps - existing_set if ep >= start_episode}
        if total_episodes > 0:
            new_eps = {ep for ep in new_eps if ep <= total_episodes}
        file_ids: list[str] = []
        for eps, fid in episode_files:
            if eps & new_eps and fid not in file_ids:
                file_ids.append(fid)
        return {
            "available": True,
            "share_episodes": sorted(share_eps),
            "new_episodes": sorted(new_eps),
            "file_ids": file_ids,
        }

    def _mark_movie_completed(self, sub: dict[str, Any], *, reason: str) -> None:
        sub_id = str(sub.get("id") or "")
        already = str(sub.get("status") or "").lower() == "completed" and not bool(sub.get("enabled"))
        sub["status"] = "completed"
        sub["enabled"] = False
        if sub_id:
            try:
                self.store.update_subscription_stats(sub_id, status="completed", enabled=False)
            except Exception:
                logger.warning(
                    "[PanHub] 更新订阅完成状态失败: sub_id=%s", sub_id, exc_info=True,
                )
        if not already:
            logger.info(
                "[PanHub] 电影订阅转存完成且未开启洗版，自动结束追更: "
                "sub_id=%s title=%s reason=%s",
                sub_id, sub.get("title") or "", reason,
            )

    def _run_one(
        self,
        sub: dict[str, Any],
        *,
        force: bool = False,
        auto_transfer: Optional[bool] = None,
    ) -> dict[str, Any]:
        sub_id = str(sub["id"])
        errors: list[str] = []
        sub_title = str(sub.get("title") or "").strip()
        original_title = str(sub.get("original_title") or "").strip()
        sub_keywords = list(sub.get("keywords") or [])
        exclude_keywords = [str(k).lower() for k in (sub.get("exclude_keywords") or []) if str(k).strip()]
        sub_media = str(sub.get("media_type") or "movie").strip().lower()
        sub_year = sub.get("year")
        sub_season = sub.get("season")
        sub_provider = str(sub.get("provider") or "p115").strip().lower() or "p115"
        is_tv = sub_media == "tv"
        rules = normalize_quality_rules(
            sub.get("quality_rules") or {}, media_type=sub_media
        )
        upgrade_enabled = bool(rules.get("upgrade_enabled", False))
        min_quality_rank = _QUALITY_RANK.get(_QUALITY_ALIASES.get(rules.get("min_quality", ""), ""), 0)
        min_size_mb = _safe_int(sub.get("min_size_mb"), 0)
        max_size_mb = _safe_int(sub.get("max_size_mb"), 0)

        best_quality = _safe_int(sub.get("best_quality_score"), 0)
        best_episodes = _safe_int(sub.get("best_episode_count"), 0)
        transferred_total = _safe_int(sub.get("transferred_count"), 0)
        hit_count_total = _safe_int(sub.get("hit_count"), 0)
        run_count = _safe_int(sub.get("run_count"), 0) + 1

        # 追更前：剧集订阅刷新 TMDB 季总集数并核对 115 目标目录实际文件，
        # 若旧目标区间已齐集则立即 completed 并结束追更，不再搜索。
        existing_eps: set[int] = set()
        completed_flag = False
        if is_tv:
            allow_positive_refresh = True
            current_total = _safe_int(sub.get("total_episodes"), 0)
            if current_total > 0 and sub_id in self._manual_total_ids:
                allow_positive_refresh = False
            existing_list, completed_before = self.refresh_tv_progress(
                sub, refresh_tmdb=True,
                allow_positive_total=allow_positive_refresh,
                use_cache=True, persist=True,
            )
            existing_eps = set(existing_list)
            if completed_before:
                finished = _now()
                self.store.update_subscription_stats(
                    sub_id,
                    run_count=run_count,
                    hit_count=hit_count_total,
                    transferred_count=transferred_total,
                    best_quality_score=best_quality,
                    best_episode_count=best_episodes,
                    last_run_at=finished,
                    last_run_status="success",
                    last_error=None,
                )
                updated_sub = self.store.get_subscription(sub_id) or sub
                return {
                    "sub_id": sub_id,
                    "searched": 0,
                    "matched": 0,
                    "transferred": 0,
                    "hits": [],
                    "errors": [],
                    "status": "success",
                    "completed": True,
                    "skipped_duplicate": 0,
                    "skipped_lower_quality": 0,
                    "skipped_invalid": 0,
                    "skipped_no_new_episodes": 0,
                    "skipped_iso": 0,
                    "subscription": updated_sub,
                }

        # 搜索关键词：仅使用 title 或显式 keywords，绝不拼接年份
        keywords = sub_keywords or [sub_title]
        match_titles = [t for t in [sub_title, original_title, *sub_keywords] if t]

        searched = 0
        matched = 0
        transferred = 0
        new_hits_count = 0
        skipped_duplicate = 0
        skipped_lower_quality = 0
        skipped_no_new_episodes = 0
        skipped_iso = 0
        hits: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []

        for keyword in keywords:
            kw = str(keyword or "").strip()
            if not kw:
                continue
            request = SearchRequest(
                keyword=kw,
                cloud_types=list(sub.get("cloud_types") or []),
                sources=list(sub.get("sources") or []),
                media_type=sub_media if sub_media in {"movie", "tv", "mixed"} else None,
                year=int(sub_year) if sub_year not in (None, "") else None,
                season=int(sub_season) if sub_season not in (None, "") else None,
                refresh=bool(force),
                limit=int(_cfg(self.config, "search", "max_results", 100) or 100),
                page=1,
                page_size=100,
                provider=sub_provider or "",
            )
            try:
                response = self.search_service.search(request)
            except Exception as exc:
                errors.append(f"搜索失败({kw}): {exc}")
                continue
            if isinstance(response, dict):
                raw_items = response.get("items") or []
            elif isinstance(response, (list, tuple)):
                raw_items = list(response)
            else:
                raw_items = []
            for item in raw_items:
                item_dict = self._item_to_dict(item)
                item_dict["_matched_keyword"] = kw
                candidates.append(item_dict)
            searched += len(raw_items)

        # 预过滤 + 画质评分（核心匹配与规则过滤分开，保留匹配池用于防滤空兜底）
        matched_core: list[dict[str, Any]] = []

        def evaluate_candidate(item: dict[str, Any], *, relaxed: bool) -> Optional[dict[str, Any]]:
            nonlocal skipped_iso
            title = str(item.get("title") or "")
            if not title:
                return None
            tags = list(item.get("tags") or [])
            description = str(item.get("description") or "")
            filename = str(item.get("file_name") or item.get("filename") or "")
            if (
                is_iso_resource(title, tags)
                or is_iso_filename(title)
                or (filename and is_iso_resource(filename))
            ):
                if not item.get("_iso_filtered"):
                    item["_iso_filtered"] = True
                    skipped_iso += 1
                    logger.info(
                        "[PanHub] 跳过 ISO 格式资源: sub_id=%s title=%s",
                        sub_id, title,
                    )
                return None
            item_media = str(item.get("media_type") or "").strip().lower()
            if not item_media:
                item_media = infer_media_type(title, tags)
            if sub_media in {"movie", "tv"} and item_media in {"movie", "tv"} and item_media != sub_media:
                return None
            if not title_matches(
                match_titles, title, year=sub_year, season=sub_season
            ):
                return None
            item["_media_type"] = item_media or sub_media
            if item not in matched_core:
                matched_core.append(item)
            haystack = " ".join([title, description, *[str(t) for t in tags]]).lower()
            # relaxed 模式放宽非核心画质/体积/排除标签限制，只保留核心影片匹配
            if not relaxed and exclude_keywords and any(ex in haystack for ex in exclude_keywords):
                return None
            size_bytes = _safe_int(item.get("size_bytes"), 0)
            if size_bytes <= 0 and item.get("size_text"):
                size_bytes = parse_size_bytes(item.get("size_text"))
            size_mb = (size_bytes / (1024 * 1024)) if size_bytes > 0 else 0.0
            if not relaxed:
                if size_mb > 0 and min_size_mb > 0 and size_mb < min_size_mb:
                    return None
                if size_mb > 0 and max_size_mb > 0 and size_mb > max_size_mb:
                    return None
            info = parse_quality_info(title, tags)
            resolution = str(info.get("resolution") or "")
            medium = str(info.get("medium") or "")
            dynamic_range = str(info.get("dynamic_range") or "")
            quality_score = int(info.get("quality_score") or 0)
            episode_count = int(info.get("episode_count") or 0)
            if not relaxed and min_quality_rank > 0 and _resolution_rank(resolution) < min_quality_rank:
                return None
            # 电影候选显式加权：4K Remux 最高，其次 4K 与 Remux，明显高于 1080p WEB-DL/WEBRip
            if (item_media or sub_media) == "movie":
                if resolution == "2160p" and medium == "remux":
                    quality_score += 160
                elif resolution == "2160p":
                    quality_score += 80
                elif medium == "remux":
                    quality_score += 60
            if rules.get("prefer_4k") and resolution == "2160p":
                quality_score += 40
            if rules.get("prefer_remux") and medium == "remux":
                quality_score += 40
            # 排序核心优先级：Remux > HDR(DV/HDR10+/HDR10) > 4K(2160p)
            priority_score = 0
            if medium == "remux":
                priority_score += 300
            if dynamic_range:
                priority_score += 200
            if resolution == "2160p":
                priority_score += 100
            item["_quality_score"] = quality_score
            item["_priority_score"] = priority_score
            item["_episode_count"] = episode_count
            item["_resolution"] = resolution
            item["_dynamic_range"] = dynamic_range
            item["_medium"] = medium
            item["_size_bytes"] = size_bytes
            item["_media_type"] = item_media or sub_media
            return item

        def sort_candidates(items: list[dict[str, Any]]) -> None:
            # 先按 Remux / HDR / 4K 档位，再按文件体积降序（核心次级条件），
            # 同档同体积再比较质量分与集数；绝不因帧率标注进行过滤。
            items.sort(
                key=lambda x: (
                    int(x.get("_priority_score") or 0),
                    int(x.get("_size_bytes") or 0),
                    int(x.get("_quality_score") or 0),
                    int(x.get("_episode_count") or 0),
                ),
                reverse=True,
            )

        scored = []
        for item in candidates:
            evaluated = evaluate_candidate(item, relaxed=False)
            if evaluated is not None:
                item["_strict_scored"] = True
                scored.append(evaluated)
        sort_candidates(scored)

        # 转存前按当次验活结果实时过滤明确失效链接（不持久化黑名单）：
        # 仅跳过 invalid，valid 与 unknown 均保留，验活异常时降级保留全部候选。
        scored, skipped_invalid = self._prefilter_invalid_candidates(sub_id, scored)

        # 防滤空兜底：规则过滤（含画质/体积/排除标签/失效链接过滤）后无候选，
        # 但原始搜索中仍有匹配影片的资源时，放宽非核心限制按
        # 「Remux / HDR / 4K → 体积较大」择优，绝不因过严规则导致什么都下载不到。
        if not scored and matched_core:
            fallback_candidates: list[dict[str, Any]] = []
            for item in matched_core:
                if item.get("_strict_scored"):
                    continue
                evaluated = evaluate_candidate(item, relaxed=True)
                if evaluated is not None:
                    fallback_candidates.append(evaluated)
            sort_candidates(fallback_candidates)
            fallback_candidates, fallback_invalid = self._prefilter_invalid_candidates(
                sub_id, fallback_candidates,
            )
            if fallback_candidates:
                logger.info(
                    "[PanHub] 订阅规则过滤后无可用候选，触发防滤空兜底选片: "
                    "sub_id=%s title=%s matched=%d fallback_candidates=%d invalid=%d "
                    "selected=%s size=%s",
                    sub_id, sub_title, len(matched_core), len(fallback_candidates),
                    fallback_invalid,
                    fallback_candidates[0].get("title") or "-",
                    int(fallback_candidates[0].get("_size_bytes") or 0),
                )
                scored = fallback_candidates
                skipped_invalid += fallback_invalid
            else:
                logger.info(
                    "[PanHub] 订阅规则过滤后无可用候选，已尝试防滤空兜底但无有效匹配资源: "
                    "sub_id=%s title=%s matched=%d fallback_invalid=%d",
                    sub_id, sub_title, len(matched_core), fallback_invalid,
                )

        eff_auto_transfer = (
            bool(auto_transfer)
            if auto_transfer is not None
            else bool(sub.get("auto_transfer", True))
        )

        for candidate in scored:
            matched += 1
            keyword = str(candidate.get("_matched_keyword") or "")
            quality_score = int(candidate.get("_quality_score") or 0)
            episode_count = int(candidate.get("_episode_count") or 0)

            # 1) 同链接去重：先插入 hit；已存在返回 None
            hit_record, dedupe_key = self._build_hit(
                sub, candidate, keyword=keyword, status="new"
            )
            existing_hit = self.store.find_subscription_hit(sub_id, dedupe_key)
            inserted = self.store.insert_subscription_hit(hit_record)
            if inserted is None:
                existing_hit = existing_hit or self.store.find_subscription_hit(
                    sub_id, dedupe_key
                )
                # v0.9.0：追更中的剧集同分享链接不再一刀切跳过，先查分享快照新增集数
                if (
                    is_tv
                    and eff_auto_transfer
                    and existing_hit is not None
                    and str(existing_hit.get("status") or "") in {"transferred", "skipped_duplicate"}
                ):
                    share_url = str(candidate.get("share_url") or candidate.get("url") or "")
                    share_password = str(candidate.get("password") or "")
                    inc = self._inspect_incremental_share(
                        sub, share_url, share_password, sorted(existing_eps),
                    )
                    if inc.get("available"):
                        if inc.get("all_iso"):
                            now = _now()
                            self.store.update_subscription_hit(
                                existing_hit["id"], last_seen_at=now,
                            )
                            logger.info(
                                "[PanHub] 跳过 ISO 格式资源: sub_id=%s title=%s "
                                "share_code=%s iso_files=%d",
                                sub_id, sub_title,
                                candidate.get("share_code") or "-",
                                int(inc.get("iso_count") or 0),
                            )
                            skipped_iso += 1
                            continue
                        new_eps = list(inc.get("new_episodes") or [])
                        now = _now()
                        if not new_eps:
                            self.store.update_subscription_hit(
                                existing_hit["id"], last_seen_at=now,
                            )
                            logger.info(
                                "[PanHub] 同分享链接无新增剧集，跳过转存: sub_id=%s title=%s "
                                "share_code=%s existing=%s",
                                sub_id, sub_title,
                                candidate.get("share_code") or "-",
                                sorted(existing_eps),
                            )
                            skipped_duplicate += 1
                            skipped_no_new_episodes += 1
                            continue
                        if not share_url:
                            errors.append("增量追更缺少可转存链接")
                            skipped_duplicate += 1
                            continue
                        inc_payload = self._make_transfer_payload(
                            sub, candidate,
                            sub_id=sub_id, sub_title=sub_title, sub_media=sub_media,
                            sub_year=sub_year, sub_season=sub_season,
                            sub_provider=sub_provider, hit_id=str(existing_hit["id"]),
                            extra={
                                "file_ids": list(inc.get("file_ids") or []),
                                "incremental": True,
                                "new_episodes": new_eps,
                                "_share_iso_checked": True,
                            },
                        )
                        logger.info(
                            "[PanHub] 同分享链接检测到新增剧集，执行增量转存: sub_id=%s "
                            "title=%s new_episodes=%s files=%d",
                            sub_id, sub_title, new_eps,
                            len(inc_payload.get("file_ids") or []),
                        )
                        try:
                            outcome = self.transfer_service.execute(inc_payload)
                        except Exception as exc:
                            message = str(getattr(exc, "message", "") or exc)
                            errors.append(f"增量转存失败: {message}")
                            self.store.update_subscription_hit(
                                existing_hit["id"], status="failed", last_seen_at=now,
                            )
                            existing_hit["status"] = "failed"
                            existing_hit["last_seen_at"] = now
                            continue
                        record = outcome.get("record") or {}
                        duplicate = bool(outcome.get("duplicate")) or bool(outcome.get("skipped"))
                        rec_status = str(record.get("status") or "")
                        if duplicate or rec_status == "skipped":
                            self.store.update_subscription_hit(
                                existing_hit["id"], last_seen_at=now,
                                transfer_id=record.get("id"),
                            )
                            skipped_duplicate += 1
                            continue
                        if rec_status == "success":
                            transferred += 1
                            transferred_total += 1
                            best_episodes = max(best_episodes, max(new_eps))
                            self.store.update_subscription_hit(
                                existing_hit["id"], status="transferred",
                                transfer_id=record.get("id"), last_seen_at=now,
                            )
                            existing_hit["status"] = "transferred"
                            existing_hit["transfer_id"] = record.get("id")
                            existing_hit["last_seen_at"] = now
                            hits.append(existing_hit)
                            sub_state = self.store.get_subscription(sub_id) or sub
                            existing_list, tv_completed = self.refresh_tv_progress(
                                sub_state, refresh_tmdb=False, persist=True,
                            )
                            existing_eps = set(existing_list)
                            sub = sub_state
                            if tv_completed:
                                completed_flag = True
                                break
                        else:
                            message = str(record.get("error_message") or "增量转存写入失败")
                            errors.append(f"增量转存失败: {message}")
                            self.store.update_subscription_hit(
                                existing_hit["id"], status="failed",
                                transfer_id=record.get("id"), last_seen_at=now,
                            )
                            existing_hit["status"] = "failed"
                            existing_hit["transfer_id"] = record.get("id")
                            existing_hit["last_seen_at"] = now
                        continue
                    # 无法查询分享快照时保持兼容：跳过重复链接
                    skipped_duplicate += 1
                    continue
                skipped_duplicate += 1
                continue

            existing_transferred = (
                transferred_total > 0 or best_quality > 0 or best_episodes > 0
            )
            if existing_transferred:
                if is_tv:
                    allow_refresh = (
                        episode_count > best_episodes
                        or (upgrade_enabled and quality_score > best_quality)
                    )
                else:
                    allow_refresh = upgrade_enabled and quality_score > best_quality
                if not allow_refresh:
                    self.store.update_subscription_hit(inserted["id"], status="skipped_lower_quality")
                    inserted["status"] = "skipped_lower_quality"
                    hits.append(inserted)
                    new_hits_count += 1
                    skipped_lower_quality += 1
                    continue

            new_hits_count += 1
            hits.append(inserted)
            if not eff_auto_transfer:
                continue

            share_url = str(candidate.get("share_url") or candidate.get("url") or "")
            if not share_url:
                self.store.update_subscription_hit(inserted["id"], status="failed")
                inserted["status"] = "failed"
                errors.append("命中缺少可转存链接")
                continue
            share_password = str(candidate.get("password") or "")
            iso_check = self._inspect_share_iso(sub, share_url, share_password)
            if iso_check.get("all_iso"):
                logger.info(
                    "[PanHub] 跳过 ISO 格式资源: sub_id=%s title=%s share_code=%s "
                    "iso_files=%d",
                    sub_id, sub_title,
                    candidate.get("share_code") or "-",
                    int(iso_check.get("iso_count") or 0),
                )
                self.store.update_subscription_hit(inserted["id"], status="skipped")
                inserted["status"] = "skipped"
                skipped_iso += 1
                continue
            extra_payload: dict[str, Any] = {}
            if iso_check.get("available"):
                extra_payload["_share_iso_checked"] = True
                if iso_check.get("mixed"):
                    video_ids = list(iso_check.get("video_file_ids") or [])
                    if video_ids:
                        extra_payload["file_ids"] = video_ids
                    logger.info(
                        "[PanHub] 分享文件列表过滤 ISO 格式资源: sub_id=%s title=%s "
                        "share_code=%s iso_files=%d retained_files=%d",
                        sub_id, sub_title,
                        candidate.get("share_code") or "-",
                        int(iso_check.get("iso_count") or 0),
                        len(video_ids),
                    )
            transfer_payload = self._make_transfer_payload(
                sub, candidate,
                sub_id=sub_id, sub_title=sub_title, sub_media=sub_media,
                sub_year=sub_year, sub_season=sub_season,
                sub_provider=sub_provider, hit_id=str(inserted["id"]),
                extra=extra_payload or None,
            )
            try:
                outcome = self.transfer_service.execute(transfer_payload)
            except Exception as exc:
                message = str(getattr(exc, "message", "") or exc)
                errors.append(f"转存失败: {message}")
                self.store.update_subscription_hit(inserted["id"], status="failed")
                inserted["status"] = "failed"
                continue
            record = outcome.get("record") or {}
            duplicate = bool(outcome.get("duplicate")) or bool(outcome.get("skipped"))
            rec_status = str(record.get("status") or "")
            if duplicate or rec_status == "skipped":
                self.store.update_subscription_hit(
                    inserted["id"], status="skipped_duplicate", transfer_id=record.get("id")
                )
                inserted["status"] = "skipped_duplicate"
                inserted["transfer_id"] = record.get("id")
                skipped_duplicate += 1
                continue
            if rec_status == "success":
                transferred += 1
                transferred_total += 1
                best_quality = max(best_quality, quality_score)
                best_episodes = max(best_episodes, episode_count)
                self.store.update_subscription_hit(
                    inserted["id"], status="transferred", transfer_id=record.get("id")
                )
                inserted["status"] = "transferred"
                inserted["transfer_id"] = record.get("id")
                if is_tv:
                    # 每次转存完成后核对 115 实际落盘集数，齐集自动结束订阅
                    sub_state = self.store.get_subscription(sub_id) or sub
                    existing_list, tv_completed = self.refresh_tv_progress(
                        sub_state, refresh_tmdb=False, persist=True,
                    )
                    existing_eps = set(existing_list)
                    sub = sub_state
                    if tv_completed:
                        completed_flag = True
                        break
                elif not upgrade_enabled:
                    # 电影默认不洗版：成功转存后自动 completed，避免每小时重复扫描
                    self._mark_movie_completed(
                        sub, reason="transfer_success_upgrade_disabled",
                    )
                    completed_flag = True
            else:
                message = str(record.get("error_message") or "转存写入失败")
                errors.append(f"转存失败: {message}")
                self.store.update_subscription_hit(
                    inserted["id"], status="failed", transfer_id=record.get("id")
                )
                inserted["status"] = "failed"

        if errors:
            last_status = "partial" if (transferred > 0 or new_hits_count > 0) else "failed"
        else:
            last_status = "success"
        finished = _now()
        self.store.update_subscription_stats(
            sub_id,
            run_count=run_count,
            hit_count=hit_count_total + new_hits_count,
            transferred_count=transferred_total,
            best_quality_score=best_quality,
            best_episode_count=best_episodes,
            last_run_at=finished,
            last_run_status=last_status,
            last_error="; ".join(errors)[:500] if errors else None,
        )
        updated_sub = self.store.get_subscription(sub_id) or sub
        return {
            "sub_id": sub_id,
            "searched": searched,
            "matched": matched,
            "transferred": transferred,
            "hits": hits,
            "errors": errors,
            "status": last_status,
            "completed": completed_flag,
            "skipped_duplicate": skipped_duplicate,
            "skipped_lower_quality": skipped_lower_quality,
            "skipped_invalid": skipped_invalid,
            "skipped_no_new_episodes": skipped_no_new_episodes,
            "skipped_iso": skipped_iso,
            "subscription": updated_sub,
        }

    def _prefilter_invalid_candidates(
        self, sub_id: str, candidates: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], int]:
        """按本次实时验活结果过滤明确失效的候选链接。

        复用 ``search.link_check.link_checker`` 的只读批量验活接口，分批调用以适配
        单批上限；仅当状态明确为 ``invalid`` 时跳过，``valid`` 与 ``unknown`` 均保留。
        验活过程中出现任何异常都降级保留全部候选，不阻断订阅追更与转存。
        """
        if not candidates:
            return candidates, 0
        links = [
            {
                "url": str(candidate.get("share_url") or candidate.get("url") or "").strip(),
                "password": str(candidate.get("password") or ""),
            }
            for candidate in candidates
        ]
        verdicts: list[dict[str, Any]] = []
        try:
            for start in range(0, len(links), MAX_BATCH):
                chunk = links[start:start + MAX_BATCH]
                chunk_verdicts = link_checker.check(chunk)
                if (
                    not isinstance(chunk_verdicts, (list, tuple))
                    or len(chunk_verdicts) != len(chunk)
                ):
                    raise ValueError("验活返回数量与请求不一致")
                verdicts.extend(chunk_verdicts)
        except Exception as exc:
            logger.warning(
                "PanHub 订阅候选链接验活异常，降级保留全部候选继续转存: "
                "sub_id=%s candidates=%d error=%s",
                sub_id, len(candidates), exc,
            )
            return candidates, 0

        kept: list[dict[str, Any]] = []
        invalid_reasons: Counter[str] = Counter()
        valid_count = 0
        unknown_count = 0
        for candidate, verdict in zip(candidates, verdicts):
            status = str(
                (verdict.get("status") if isinstance(verdict, dict) else "unknown") or "unknown"
            ).strip().lower()
            if status == "invalid":
                reason = str(verdict.get("reason") or "链接已失效").strip() or "链接已失效"
                invalid_reasons[reason] += 1
                continue
            if status == "valid":
                valid_count += 1
            else:
                unknown_count += 1
            kept.append(candidate)
        invalid_count = sum(invalid_reasons.values())
        reason_text = ""
        if invalid_reasons:
            reason_text = " reasons=" + ",".join(
                f"{reason}x{count}" for reason, count in invalid_reasons.most_common()
            )
        logger.info(
            "PanHub 订阅候选链接验活过滤: sub_id=%s candidates=%d filtered_invalid=%d "
            "valid=%d unknown=%d%s",
            sub_id, len(candidates), invalid_count, valid_count, unknown_count, reason_text,
        )
        return kept, invalid_count

    def _notify_run_summary(self, run: dict[str, Any]) -> None:
        if not (run.get("matched") or run.get("transferred") or run.get("errors")):
            return
        sub = run.get("subscription") or {}
        title = str(sub.get("title") or run.get("sub_id") or "")
        self._notify(
            "PanHub 订阅更新",
            f"{title}: 搜索 {run.get('searched', 0)} 条，匹配 {run.get('matched', 0)} 条，"
            f"新增命中 {len(run.get('hits') or [])} 条，转存 {run.get('transferred', 0)} 条"
            + (f"，错误 {len(run.get('errors') or [])} 条" if run.get("errors") else ""),
        )

    def _notify_aggregate(self, aggregate: dict[str, Any]) -> None:
        if not (
            aggregate.get("total_matched")
            or aggregate.get("total_transferred")
            or aggregate.get("errors")
        ):
            return
        self._notify(
            "PanHub 订阅批量执行完成",
            f"执行 {len(aggregate.get('runs') or [])} 个订阅，搜索 {aggregate.get('total_searched', 0)} 条，"
            f"匹配 {aggregate.get('total_matched', 0)} 条，转存 {aggregate.get('total_transferred', 0)} 条"
            + (f"，错误 {len(aggregate.get('errors') or [])} 条" if aggregate.get("errors") else ""),
        )

    # ------------------------------------------------------------------
    # 在途防重与新增订阅后台立即搜索
    # ------------------------------------------------------------------
    def is_run_in_flight(self, sub_id: str) -> bool:
        """判断指定订阅当前是否有执行中的任务（含后台立即搜索）。"""
        sid = str(sub_id or "").strip()
        if not sid:
            return False
        with self._run_guard_lock:
            return sid in self._run_owners

    def _acquire_run_guard(self, sub_id: str) -> bool:
        """按 subscription_id 获取可重入的非阻塞执行锁。"""
        sid = str(sub_id or "").strip()
        if not sid:
            return False
        ident = threading.get_ident()
        with self._run_guard_lock:
            entry = self._run_owners.get(sid)
            if entry is None:
                self._run_owners[sid] = {"owner": ident, "count": 1}
                return True
            if int(entry.get("owner") or 0) == ident:
                entry["count"] = int(entry.get("count") or 1) + 1
                return True
            return False

    def _release_run_guard(self, sub_id: str) -> None:
        sid = str(sub_id or "").strip()
        if not sid:
            return
        with self._run_guard_lock:
            entry = self._run_owners.get(sid)
            if entry is None:
                return
            count = int(entry.get("count") or 1) - 1
            if count <= 0:
                self._run_owners.pop(sid, None)
            else:
                entry["count"] = count

    def wait_immediate_searches(self, timeout: float = 5.0) -> bool:
        """等待已调度的后台立即搜索线程结束（主要用于测试/优雅收尾）。"""
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            with self._immediate_threads_lock:
                threads = list(self._immediate_threads)
            pending = [t for t in threads if t.is_alive()]
            if not pending:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            pending[0].join(remaining)

    def trigger_immediate_search(self, sub_id: str, *, reason: str = "create") -> bool:
        """新增活跃订阅后，在后台守护线程中异步执行一次搜索与自动转存。

        该方法只做轻量检查并启动线程，搜索/转存耗时不会阻塞创建接口返回；
        任何异常均在内部捕获记录，绝不影响调用方返回值。
        """
        sid = str(sub_id or "").strip()
        if not sid:
            return False
        title = ""
        try:
            sub = self.store.get_subscription(sid)
            if sub is None:
                logger.info(
                    "PanHub 新增订阅触发后台立即搜索跳过: sub_id=%s reason=not_found", sid,
                )
                return False
            title = str(sub.get("title") or "")
            if not _is_active_subscription_record(sub):
                logger.info(
                    "PanHub 新增订阅触发后台立即搜索跳过: sub_id=%s title=%s reason=inactive status=%s enabled=%s",
                    sid, title, sub.get("status"), sub.get("enabled"),
                )
                return False
            if self.is_run_in_flight(sid):
                logger.info(
                    "PanHub 新增订阅触发后台立即搜索跳过: sub_id=%s title=%s reason=already_running",
                    sid, title,
                )
                return False
            thread = threading.Thread(
                target=self._immediate_search_worker,
                args=(sid, title, str(reason or "create")),
                name=f"panhub-immediate-search-{sid[:8]}",
                daemon=True,
            )
            with self._immediate_threads_lock:
                self._immediate_threads.add(thread)
            try:
                thread.start()
            except Exception:
                with self._immediate_threads_lock:
                    self._immediate_threads.discard(thread)
                raise
            return True
        except Exception as exc:
            logger.warning(
                "PanHub 新增订阅触发后台立即搜索调度失败: sub_id=%s title=%s error=%s",
                sid, title, exc, exc_info=True,
            )
            return False

    def _immediate_search_worker(self, sub_id: str, title: str, reason: str) -> None:
        sid = str(sub_id)
        current = threading.current_thread()
        started = False
        try:
            if not self._acquire_run_guard(sid):
                logger.info(
                    "PanHub 新增订阅触发后台立即搜索跳过: sub_id=%s title=%s reason=already_running",
                    sid, title,
                )
                return
            try:
                sub = self.store.get_subscription(sid)
                if sub is None:
                    logger.info(
                        "PanHub 新增订阅触发后台立即搜索跳过: sub_id=%s title=%s reason=not_found",
                        sid, title,
                    )
                    return
                if not _is_active_subscription_record(sub):
                    logger.info(
                        "PanHub 新增订阅触发后台立即搜索跳过: sub_id=%s title=%s reason=inactive status=%s enabled=%s",
                        sid, title, sub.get("status"), sub.get("enabled"),
                    )
                    return
                started = True
                logger.info(
                    "PanHub 新增订阅触发后台立即搜索开始: sub_id=%s title=%s reason=%s",
                    sid, title, reason,
                )
                # worker 已持有可重入执行锁，run_one 会沿用同一所有权；
                # 这样既保持公共单条执行逻辑一致，也便于测试替换 run_one。
                result = self.run_one(sid)
                status = str((result or {}).get("status") or "")
                errors = list((result or {}).get("errors") or [])
                if status == "skipped":
                    logger.info(
                        "PanHub 新增订阅触发后台立即搜索跳过: sub_id=%s title=%s reason=skipped",
                        sid, title,
                    )
                else:
                    logger.info(
                        "PanHub 新增订阅触发后台立即搜索完成: sub_id=%s title=%s "
                        "status=%s searched=%d matched=%d transferred=%d hits=%d "
                        "filtered_invalid=%d errors=%d",
                        sid,
                        title,
                        status,
                        int((result or {}).get("searched") or 0),
                        int((result or {}).get("matched") or 0),
                        int((result or {}).get("transferred") or 0),
                        len((result or {}).get("hits") or []),
                        int((result or {}).get("skipped_invalid") or 0),
                        len(errors),
                    )
            finally:
                self._release_run_guard(sid)
        except Exception as exc:
            logger.warning(
                "PanHub 新增订阅触发后台立即搜索异常: sub_id=%s title=%s started=%s error=%s",
                sid, title, started, exc, exc_info=True,
            )
        finally:
            with self._immediate_threads_lock:
                self._immediate_threads.discard(current)

    def run_one(
        self,
        sub_id: str,
        *,
        force: bool = False,
        auto_transfer: Optional[bool] = None,
    ) -> dict[str, Any]:
        """单条订阅执行入口（手动追更 / 后台立即搜索共用）。"""
        sid = str(sub_id)
        sub = self.store.get_subscription(sid)
        if sub is None:
            raise SubscriptionError("订阅不存在", 4404)
        if not force and not sub.get("enabled"):
            return {
                "sub_id": sid,
                "searched": 0,
                "matched": 0,
                "transferred": 0,
                "hits": [],
                "errors": ["订阅未启用（paused/completed），如需强制执行请传 force=true"],
                "status": "skipped",
                "skipped_duplicate": 0,
                "skipped_lower_quality": 0,
                "subscription": sub,
            }
        if not self._acquire_run_guard(sid):
            logger.info(
                "PanHub 订阅执行跳过: sub_id=%s title=%s reason=already_running",
                sid, sub.get("title") or "",
            )
            return {
                "sub_id": sid,
                "searched": 0,
                "matched": 0,
                "transferred": 0,
                "hits": [],
                "errors": ["该订阅已有执行中的任务，跳过本次执行"],
                "status": "skipped",
                "skipped_duplicate": 0,
                "skipped_lower_quality": 0,
                "subscription": sub,
            }
        try:
            result = self._run_one(sub, force=force, auto_transfer=auto_transfer)
        finally:
            self._release_run_guard(sid)
        self._notify_run_summary(result)
        logger.info(
            "PanHub 订阅执行完成: rules=1 success=%d failed=%d matched=%d transferred=%d",
            0 if result.get("status") == "failed" else 1,
            1 if result.get("status") == "failed" else 0,
            int(result.get("matched") or 0),
            int(result.get("transferred") or 0),
        )
        return result

    def run(
        self,
        sub_id: Optional[str] = None,
        *,
        ids: Optional[list[str]] = None,
        force: bool = False,
        auto_transfer: Optional[bool] = None,
    ) -> dict[str, Any]:
        if sub_id:
            return self.run_one(
                str(sub_id), force=force, auto_transfer=auto_transfer,
            )

        # 指定 ids 或全部启用订阅
        target_id_list: list[str] = []
        pre_errors: list[str] = []
        if ids is not None:
            for item in ids:
                sid = str(item or "").strip()
                if sid and sid not in target_id_list:
                    target_id_list.append(sid)
        else:
            max_per_run = max(1, _safe_int(self.sub_config.get("max_per_run"), 20))
            page_size = min(500, max_per_run)
            subs, _total = self.store.list_subscriptions(
                enabled=True, page=1, page_size=page_size
            )
            target_id_list = [str(s["id"]) for s in subs][:max_per_run]

        runs: list[dict[str, Any]] = []
        for sid in target_id_list:
            sub = self.store.get_subscription(sid)
            if sub is None:
                pre_errors.append(f"订阅不存在: {sid}")
                continue
            if not force and not sub.get("enabled"):
                runs.append({
                    "sub_id": sid,
                    "searched": 0,
                    "matched": 0,
                    "transferred": 0,
                    "hits": [],
                    "errors": ["订阅未启用"],
                    "status": "skipped",
                })
                continue
            if not self._acquire_run_guard(sid):
                logger.info(
                    "PanHub 订阅批量执行跳过: sub_id=%s title=%s reason=already_running",
                    sid, sub.get("title") or "",
                )
                runs.append({
                    "sub_id": sid,
                    "searched": 0,
                    "matched": 0,
                    "transferred": 0,
                    "hits": [],
                    "errors": ["该订阅已有执行中的任务，跳过本次执行"],
                    "status": "skipped",
                    "skipped_duplicate": 0,
                    "skipped_lower_quality": 0,
                })
                continue
            try:
                run_result = self._run_one(sub, force=force, auto_transfer=auto_transfer)
            except Exception as exc:
                pre_errors.append(f"{sid}: {exc}")
                try:
                    self.store.update_subscription_stats(
                        sid, last_run_at=_now(), last_run_status="failed",
                        last_error=str(exc)[:500],
                    )
                except Exception:
                    pass
                runs.append({
                    "sub_id": sid, "searched": 0, "matched": 0, "transferred": 0,
                    "hits": [], "errors": [str(exc)], "status": "failed",
                })
                continue
            finally:
                self._release_run_guard(sid)
            runs.append(run_result)

        all_errors = [*pre_errors]
        for run_result in runs:
            all_errors.extend(run_result.get("errors") or [])
        aggregate = {
            "runs": runs,
            "total_searched": sum(int(r.get("searched") or 0) for r in runs),
            "total_matched": sum(int(r.get("matched") or 0) for r in runs),
            "total_transferred": sum(int(r.get("transferred") or 0) for r in runs),
            "errors": all_errors,
        }
        self._notify_aggregate(aggregate)
        failed_runs = sum(1 for item in runs if item.get("status") == "failed") + len(pre_errors)
        success_runs = sum(
            1
            for item in runs
            if item.get("status") not in ("failed", "skipped")
        )
        logger.info(
            "PanHub 订阅执行汇总: rules=%d success=%d failed=%d matched=%d transferred=%d",
            len(runs),
            success_runs,
            failed_runs,
            aggregate["total_matched"],
            aggregate["total_transferred"],
        )
        return aggregate

    def run_all(self, *, force: bool = False) -> dict[str, Any]:
        return self.run(ids=None, force=force)


__all__ = [
    "SubscriptionError",
    "SubscriptionService",
    "normalize_quality_rules",
    "subscription_dedupe_key",
]
