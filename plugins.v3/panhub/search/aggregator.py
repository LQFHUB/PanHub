# SPDX-License-Identifier: GPL-3.0-or-later
"""搜索聚合服务：并发调用多搜索源、去重、过滤、排序、分页、缓存与源级诊断。"""
from __future__ import annotations

import copy
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import asdict
from typing import Any, Optional

from ..core.models import normalize_tg_channels
from .base import SearchServiceError, SearchSource
from .http import SearchHttpClient
from .link_parser import (
    SUPPORTED_RESOURCE_TYPES,
    parse_share_link,
    provider_from_resource_type,
)
from .matching import (
    dedupe_results,
    infer_media_type,
    normalize_title,
    parse_quality_info,
)
from .pansou import PanSouSearchSource
from .telegram import TelegramSearchSource
from .types import SearchRequest, SearchResult, config_section_dict, config_value

CLOUD_TYPE_OPTIONS: list[tuple[str, str]] = [
    ("115", "115网盘"),
    ("aliyun", "阿里云盘"),
    ("quark", "夸克网盘"),
    ("123", "123云盘"),
    ("tianyi", "天翼云盘"),
    ("thunder", "迅雷云盘"),
    ("baidu", "百度网盘"),
    ("uc", "UC网盘"),
    ("mobile", "移动云盘"),
    ("magnet", "磁力链接"),
    ("ed2k", "ED2K 链接"),
    ("guangya", "光鸭云盘"),
    ("yun139", "移动云盘(139)"),
]
CLOUD_TYPE_VALUES = {v for v, _ in CLOUD_TYPE_OPTIONS} | set(SUPPORTED_RESOURCE_TYPES)
_CLOUD_ALIASES = {
    "ali": "aliyun",
    "alipan": "aliyun",
    "xunlei": "thunder",
    "189": "tianyi",
    "p115": "115",
    "uc": "uc",
    "mobile": "mobile",
}


def _normalize_cloud_types(values: list[str]) -> list[str]:
    out: list[str] = []
    for value in values or []:
        item = str(value or "").strip().lower()
        if not item:
            continue
        item = _CLOUD_ALIASES.get(item, item)
        if item not in out:
            out.append(item)
    return out


def _parse_year_from_text(text: str) -> Optional[int]:
    import re

    m = re.search(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)", str(text or ""))
    return int(m.group(1)) if m else None


def _parse_season_from_text(text: str) -> Optional[int]:
    import re

    s = str(text or "")
    for pattern in (r"[Ss](\d{1,2})(?:[Ee]\d{1,3})?", r"第\s*(\d{1,2})\s*季", r"[Ss]eason\s*(\d{1,2})"):
        m = re.search(pattern, s)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                continue
    return None


class SearchService:
    def __init__(
        self,
        config: Any,
        *,
        pansou: Optional[PanSouSearchSource] = None,
        tg: Optional[TelegramSearchSource] = None,
        http: Optional[SearchHttpClient] = None,
        source_timeout: Optional[float] = None,
        max_workers: int = 4,
    ) -> None:
        self.config = config
        self.http = http
        self.pansou = pansou if pansou is not None else PanSouSearchSource(config, http=http)
        self.tg = tg if tg is not None else TelegramSearchSource(config, http=http)
        self.sources: dict[str, SearchSource] = {}
        # 允许注入自定义源（按 source_id 注册）
        for source in (self.pansou, self.tg):
            sid = str(getattr(source, "source_id", "") or "").strip()
            if sid:
                self.sources[sid] = source
        self.max_workers = max(1, int(max_workers or 4))
        default_timeout = float(config_value(config, "search", "pansou_timeout_seconds", 30) or 30)
        self.source_timeout = float(source_timeout or max(default_timeout, 15.0))
        self.cache_ttl = max(0, int(config_value(config, "search", "cache_ttl_seconds", 900) or 0))
        self.max_results = max(1, int(config_value(config, "search", "max_results", 100) or 100))
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._cache_lock = threading.Lock()

    # ------------------------------------------------------------------
    # 元信息与工具
    # ------------------------------------------------------------------
    def options(self) -> dict[str, Any]:
        source_options: list[dict[str, Any]] = []
        for sid, source in self.sources.items():
            if hasattr(source, "options"):
                try:
                    source_options.append(source.options())
                    continue
                except Exception:
                    pass
            source_options.append({
                "id": sid,
                "label": getattr(source, "label", sid) or sid,
                "enabled": bool(source.is_configured()),
                "configured": bool(source.is_configured()),
            })
        default_cloud = _normalize_cloud_types(
            list(config_value(self.config, "search", "pansou_cloud_types", ["115"]) or ["115"])
        )
        tg_channels = normalize_tg_channels(config_value(self.config, "search", "tg_channels", []))
        return {
            "sources": source_options,
            "cloud_types": [{"value": v, "label": label} for v, label in CLOUD_TYPE_OPTIONS],
            "default_cloud_types": default_cloud,
            "limits": {
                "max_results": self.max_results,
                "pansou_result_limit": int(config_value(self.config, "search", "pansou_result_limit", 50) or 50),
                "tg_max_messages": int(config_value(self.config, "search", "tg_max_messages", 40) or 40),
            },
            "tg_channels": [item["channel"] for item in tg_channels],
            "tg_channel_options": tg_channels,
        }

    def parse_link(self, url: str, text: str = "") -> dict[str, Any]:
        parsed = parse_share_link(url, text)
        return {
            "resource_type": parsed.resource_type,
            "url": parsed.url,
            "share_url": parsed.share_url,
            "share_code": parsed.share_code,
            "password": parsed.password,
            "valid": parsed.valid,
            "message": parsed.message,
        }

    def clear_cache(self) -> int:
        with self._cache_lock:
            count = len(self._cache)
            self._cache.clear()
        return count

    # ------------------------------------------------------------------
    # 缓存
    # ------------------------------------------------------------------
    def _cache_key(self, request: SearchRequest, active_ids: list[str], cloud_types: list[str]) -> str:
        return repr((
            str(request.keyword or "").strip(),
            list(cloud_types),
            list(active_ids),
            request.media_type or "",
            request.year,
            request.season,
            request.limit,
            request.page,
            request.page_size,
            request.provider,
            request.quality,
            request.sort_by,
            request.min_quality_score,
        ))

    def _cache_get(self, key: str) -> Optional[dict[str, Any]]:
        if self.cache_ttl <= 0:
            return None
        now = time.monotonic()
        with self._cache_lock:
            entry = self._cache.get(key)
            if not entry:
                return None
            expires_at, value = entry
            if expires_at <= now:
                self._cache.pop(key, None)
                return None
            return copy.deepcopy(value)

    def _cache_set(self, key: str, value: dict[str, Any]) -> None:
        if self.cache_ttl <= 0:
            return
        with self._cache_lock:
            self._cache[key] = (time.monotonic() + self.cache_ttl, copy.deepcopy(value))

    # ------------------------------------------------------------------
    # 搜索执行
    # ------------------------------------------------------------------
    def _run_source(self, source: SearchSource, request: SearchRequest) -> tuple[list[SearchResult], int]:
        started = time.perf_counter()
        results = source.search(request)
        took_ms = int((time.perf_counter() - started) * 1000)
        return list(results or []), took_ms

    def _select_sources(self, request: SearchRequest) -> list[SearchSource]:
        requested = [str(s).strip() for s in (request.sources or []) if str(s).strip()]
        if requested:
            selected = [self.sources[sid] for sid in requested if sid in self.sources]
        else:
            selected = list(self.sources.values())
        active = [s for s in selected if s.is_configured()]
        return active

    def search(self, request: SearchRequest) -> dict[str, Any]:
        started_all = time.perf_counter()
        keyword = str(request.keyword or "").strip()
        if not keyword:
            raise SearchServiceError("搜索关键词不能为空", code=4101)

        requested_cloud_types = [str(c).strip() for c in (request.cloud_types or []) if str(c).strip()]
        cloud_types = _normalize_cloud_types(requested_cloud_types)
        invalid = [c for c in cloud_types if c not in CLOUD_TYPE_VALUES]
        if invalid:
            raise SearchServiceError(f"不支持的网盘类型: {', '.join(invalid)}", code=4104)

        active_sources = self._select_sources(request)
        if not active_sources:
            raise SearchServiceError("无可用搜索源", code=4102)
        active_ids = [str(getattr(s, "source_id", "") or "") for s in active_sources]
        effective_cloud_types = cloud_types or _normalize_cloud_types(
            list(config_value(self.config, "search", "pansou_cloud_types", []) or [])
        )

        cache_key = self._cache_key(request, active_ids, cloud_types)
        cached_response = None if request.refresh else self._cache_get(cache_key)
        if cached_response is not None:
            cached_response["cached"] = True
            cached_response["took_ms"] = int((time.perf_counter() - started_all) * 1000)
            return cached_response

        # 并发执行各源，单源失败/超时不影响其他源
        source_results: dict[str, list[SearchResult]] = {}
        source_stats: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        futures: dict[Any, SearchSource] = {}
        executor = ThreadPoolExecutor(max_workers=min(self.max_workers, max(1, len(active_sources))))
        try:
            for source in active_sources:
                futures[executor.submit(self._run_source, source, request)] = source
            done, not_done = wait(list(futures.keys()), timeout=self.source_timeout)
            for future in not_done:
                future.cancel()
            for future, source in futures.items():
                sid = str(getattr(source, "source_id", "") or "")
                label = str(getattr(source, "label", sid) or sid)
                if future in not_done:
                    source_stats.append({
                        "source": sid, "label": label, "took_ms": int(self.source_timeout * 1000),
                        "hit_count": 0, "error": "请求超时",
                    })
                    errors.append({"source": sid, "message": "请求超时"})
                    source_results[sid] = []
                    continue
                try:
                    results, took_ms = future.result(timeout=0)
                except Exception as exc:
                    message = str(exc) or type(exc).__name__
                    source_stats.append({
                        "source": sid, "label": label, "took_ms": 0,
                        "hit_count": 0, "error": message,
                    })
                    errors.append({"source": sid, "message": message})
                    source_results[sid] = []
                    continue
                source_results[sid] = results
                stat = {
                    "source": sid, "label": label, "took_ms": took_ms,
                    "hit_count": len(results), "error": "",
                }
                # 源级诊断（如 TG 单频道错误摘要）
                channel_errors: list[str] = []
                if hasattr(source, "diagnostics"):
                    try:
                        diag = source.diagnostics() or {}
                    except Exception:
                        diag = {}
                    for item in diag.get("errors") or []:
                        if not isinstance(item, dict):
                            continue
                        channel = str(item.get("channel") or "")
                        msg = str(item.get("message") or "")
                        channel_name = str(item.get("channel_name") or channel)
                        text = f"{channel_name}: {msg}" if channel_name else msg
                        if text:
                            channel_errors.append(text)
                            errors.append({
                                "source": sid,
                                "channel": channel,
                                "channel_name": channel_name,
                                "message": text,
                            })
                if channel_errors:
                    stat["error"] = "; ".join(channel_errors)
                source_stats.append(stat)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        merged: list[SearchResult] = []
        for sid in active_ids:
            merged.extend(source_results.get(sid) or [])

        # 过滤：网盘类型 / provider / 画质 / 质量分 / 媒体类型 / 年份 / 季
        filtered: list[SearchResult] = []
        cloud_set = set(cloud_types)
        for item in merged:
            if not item.media_type:
                item.media_type = infer_media_type(item.title, item.tags)
            if cloud_set and item.resource_type not in cloud_set and item.cloud_type not in cloud_set:
                continue
            if request.provider:
                want = str(request.provider).strip().lower()
                item_provider = (item.provider or provider_from_resource_type(item.resource_type)).lower()
                if want not in {item_provider, item.resource_type.lower()}:
                    continue
            if request.quality:
                if not self._matches_quality(item, request.quality):
                    continue
            if request.min_quality_score:
                info = parse_quality_info(item.title, item.tags)
                if int(info.get("quality_score") or 0) < int(request.min_quality_score):
                    continue
            if request.media_type and request.media_type not in {"mixed", "all"}:
                if item.media_type and item.media_type != request.media_type:
                    continue
            if request.year is not None:
                cand_year = item.year if item.year is not None else _parse_year_from_text(item.title)
                if cand_year is not None and abs(int(cand_year) - int(request.year)) > 1:
                    continue
            if request.season is not None:
                cand_season = item.season if item.season is not None else _parse_season_from_text(
                    f"{item.title} {item.description}"
                )
                if cand_season is not None and int(cand_season) != int(request.season):
                    continue
            filtered.append(item)

        deduped = dedupe_results(filtered)
        sorted_items = self._sort_results(deduped, request)

        # 总体上限 + 分页
        limit = int(request.limit or 0)
        if limit <= 0:
            limit = self.max_results
        cap = min(limit, self.max_results)
        capped = sorted_items[:cap] if cap > 0 else sorted_items
        total = len(capped)
        page = max(1, int(request.page or 1))
        page_size = max(1, int(request.page_size or cap or 50))
        start = (page - 1) * page_size
        page_items = capped[start:start + page_size]

        took_ms = int((time.perf_counter() - started_all) * 1000)
        response: dict[str, Any] = {
            "items": [item.to_dict() for item in page_items],
            "total": total,
            "page": page,
            "page_size": page_size,
            "took_ms": took_ms,
            "cached": False,
            "errors": errors,
            "source_stats": source_stats,
            "query": {
                "keyword": keyword,
                "cloud_types": cloud_types,
                "sources": active_ids if not request.sources else [
                    s for s in request.sources if s in active_ids
                ],
                "media_type": request.media_type,
                "year": request.year,
                "season": request.season,
            },
        }
        self._cache_set(cache_key, response)
        return response

    @staticmethod
    def _matches_quality(item: SearchResult, quality: str) -> bool:
        q = str(quality or "").strip().lower()
        if not q:
            return True
        info = parse_quality_info(item.title, item.tags)
        resolution = str(info.get("resolution") or "")
        medium = str(info.get("medium") or "")
        dynamic = str(info.get("dynamic_range") or "")
        codec = str(info.get("codec") or "")
        if q in {"4k", "2160p", "uhd"}:
            return resolution == "2160p"
        if q in {"1080p", "fhd"}:
            return resolution == "1080p"
        if q in {"720p"}:
            return resolution == "720p"
        if q in {"remux"}:
            return medium == "remux"
        if q in {"bluray", "blu-ray", "蓝光", "蓝光原盘"}:
            return medium in {"remux", "bluray"}
        if q in {"webdl", "web-dl"}:
            return medium == "web-dl"
        if q in {"hdtv"}:
            return medium == "hdtv"
        if q in {"hdr", "hdr10", "hdr10+", "dv", "dolbyvision"}:
            return bool(dynamic)
        if q in {"hevc", "h265", "h.265"}:
            return codec == "HEVC"
        if q == "av1":
            return codec == "AV1"
        return q in f"{item.title} {' '.join(item.tags)}".lower()

    def _sort_results(self, items: list[SearchResult], request: SearchRequest) -> list[SearchResult]:
        sort_by = str(request.sort_by or "relevance").strip().lower()
        keyword_norm = normalize_title(request.keyword)

        def relevance_score(item: SearchResult) -> int:
            if not keyword_norm:
                return 0
            title_norm = normalize_title(item.title)
            desc_norm = normalize_title(item.description)
            score = 0
            if keyword_norm in title_norm:
                score += 3
            if keyword_norm in desc_norm:
                score += 1
            if title_norm.startswith(keyword_norm):
                score += 1
            return score

        if sort_by == "quality":
            return sorted(
                items,
                key=lambda i: (
                    int(parse_quality_info(i.title, i.tags).get("quality_score") or 0),
                    relevance_score(i),
                    i.size_bytes,
                ),
                reverse=True,
            )
        if sort_by == "time":
            return sorted(
                items,
                key=lambda i: (str(i.published_at or ""), relevance_score(i)),
                reverse=True,
            )
        if sort_by == "size":
            return sorted(
                items,
                key=lambda i: (int(i.size_bytes or 0), relevance_score(i)),
                reverse=True,
            )
        return sorted(
            items,
            key=lambda i: (
                relevance_score(i),
                int(parse_quality_info(i.title, i.tags).get("quality_score") or 0),
                str(i.published_at or ""),
            ),
            reverse=True,
        )

    def register_source(self, source: SearchSource) -> None:
        sid = str(getattr(source, "source_id", "") or "").strip()
        if sid:
            self.sources[sid] = source


__all__ = [
    "SearchService",
    "SearchServiceError",
    "CLOUD_TYPE_OPTIONS",
    "CLOUD_TYPE_VALUES",
]
