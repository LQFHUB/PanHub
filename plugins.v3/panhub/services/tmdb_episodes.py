# SPDX-License-Identifier: GPL-3.0-or-later
"""TMDB 剧集季总集数查询服务（复用 MoviePilot 宿主 TMDB 配置与代理）。

仅作为订阅追更的增强能力：任何网络/配置/响应异常均安全回退为 0，
绝不阻断订阅创建、编辑或追更流程。
"""
from __future__ import annotations

import time
from typing import Any, Optional

from ..search import discover as discover_module
from ..search.discover import _UNSET, resolve_tmdb_settings
from ..search.http import SearchHttpClient

try:  # 相对导入（作为插件包加载）
    from ..core.logging import logger
except ImportError:  # pragma: no cover
    from core.logging import logger


class TmdbEpisodeClient:
    """通过 TMDB ``/tv/{id}/season/{season}`` 获取该季 episode_count。"""

    DEFAULT_API_BASE = "https://api.themoviedb.org/3"

    def __init__(
        self,
        config: Any,
        *,
        http: Optional[Any] = None,
        host_settings: Any = _UNSET,
        cache_ttl: float = 6 * 3600,
        clock: Any = time.time,
    ) -> None:
        self.config = config
        self.http = http
        self.host_settings = host_settings
        self.cache_ttl = max(0.0, float(cache_ttl))
        self._clock = clock
        self._cache: dict[tuple[int, int], tuple[float, int]] = {}

    def _settings(self) -> dict[str, Any]:
        resolver = getattr(discover_module, "resolve_tmdb_settings", resolve_tmdb_settings)
        try:
            settings = resolver(self.config, self.host_settings)
        except Exception:
            try:
                settings = resolve_tmdb_settings(self.config, self.host_settings)
            except Exception:
                settings = {}
        return settings if isinstance(settings, dict) else {}

    def is_configured(self) -> bool:
        settings = self._settings()
        return bool(settings.get("api_key") or settings.get("bearer_token"))

    def _client(self, settings: dict[str, Any]) -> Any:
        if self.http is not None:
            return self.http
        return SearchHttpClient(timeout=12.0, proxy=str(settings.get("proxy") or ""))

    def _get_json(self, settings: dict[str, Any], path: str, params: dict[str, Any]) -> Any:
        api_base = str(settings.get("api_base") or self.DEFAULT_API_BASE).rstrip("/")
        url = f"{api_base}/{path.lstrip('/')}"
        request_params = dict(params)
        request_params.setdefault("language", str(settings.get("language") or "zh-CN"))
        headers = {"Accept": "application/json"}
        bearer = str(settings.get("bearer_token") or "").strip()
        api_key = str(settings.get("api_key") or "").strip()
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        elif api_key:
            request_params["api_key"] = api_key
        client = self._client(settings)
        if hasattr(client, "get_json"):
            return client.get_json(url, params=request_params, headers=headers)
        if hasattr(client, "request_json"):
            return client.request_json("GET", url, params=request_params, headers=headers)
        if hasattr(client, "get"):
            resp = client.get(url, params=request_params, headers=headers)
            if isinstance(resp, dict):
                return resp
            if hasattr(resp, "json"):
                return resp.json()
        raise RuntimeError("HTTP 客户端不支持 JSON 请求")

    def resolve_tmdb_id(
        self,
        title: str,
        *,
        year: Any = None,
        season: int = 1,
    ) -> Optional[int]:
        """无 tmdb_id 时按标题 + 年份反查 TMDB 剧集 ID。"""
        name = str(title or "").strip()
        if not name:
            return None
        settings = self._settings()
        if not (settings.get("api_key") or settings.get("bearer_token")):
            return None
        params: dict[str, Any] = {"query": name}
        if year not in (None, ""):
            try:
                params["year"] = int(year)
            except (TypeError, ValueError):
                pass
        payload = self._get_json(settings, "search/tv", params)
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            return None
        for entry in results:
            if not isinstance(entry, dict):
                continue
            try:
                tmdb_id = int(entry.get("id"))
            except (TypeError, ValueError):
                continue
            if tmdb_id > 0:
                return tmdb_id
        return None

    def fetch_season_episode_count(
        self,
        *,
        tmdb_id: Optional[int] = None,
        season: Any = 1,
        title: str = "",
        year: Any = None,
        use_cache: bool = True,
    ) -> int:
        """返回指定 TMDB 剧集季的 episode_count；失败或未配置返回 0。"""
        try:
            season_i = int(season) if season not in (None, "") else 1
        except (TypeError, ValueError):
            season_i = 1
        if season_i < 0:
            season_i = 1
        try:
            tmdb_id_i = int(tmdb_id) if tmdb_id not in (None, "") else 0
        except (TypeError, ValueError):
            tmdb_id_i = 0
        settings = self._settings()
        if not (settings.get("api_key") or settings.get("bearer_token")):
            return 0
        if tmdb_id_i <= 0:
            try:
                tmdb_id_i = int(self.resolve_tmdb_id(title, year=year, season=season_i) or 0)
            except Exception:
                tmdb_id_i = 0
        if tmdb_id_i <= 0:
            return 0
        cache_key = (tmdb_id_i, season_i)
        now = float(self._clock())
        if use_cache and self.cache_ttl > 0:
            cached = self._cache.get(cache_key)
            if cached is not None and now - cached[0] <= self.cache_ttl:
                return int(cached[1])
        try:
            payload = self._get_json(
                settings, f"tv/{tmdb_id_i}/season/{season_i}", {},
            )
        except Exception as exc:
            logger.warning(
                "[PanHub] TMDB 季详情获取失败（已安全回退）: tmdb_id=%s season=%s error=%s",
                tmdb_id_i, season_i, exc,
            )
            return 0
        count = 0
        if isinstance(payload, dict):
            try:
                count = int(payload.get("episode_count") or 0)
            except (TypeError, ValueError):
                count = 0
            if count <= 0 and isinstance(payload.get("episodes"), list):
                count = len(payload["episodes"])
        if count < 0:
            count = 0
        if count > 0:
            self._cache[cache_key] = (now, count)
        return count


__all__ = ["TmdbEpisodeClient"]
