# SPDX-License-Identifier: GPL-3.0-or-later
"""PanSou 搜索客户端与搜索源适配器。

硬性红线：发送给 PanSou 的 ``kw`` 永远是纯净关键词，绝不拼接 year/season。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from .base import SearchSource, SearchSourceError
from .http import SearchHttpClient, is_safe_http_url
from .link_parser import (
    normalize_dedupe_key,
    parse_share_link,
    provider_from_resource_type,
    resource_type_from_url,
)
from .matching import extract_size_text, infer_media_type, parse_size_bytes
from .types import SearchRequest, SearchResult, config_value

# extra_params 禁止覆盖的核心字段
PROTECTED_BODY_KEYS = {"kw", "refresh", "res", "src", "cloud_types"}

_LINK_TYPE_ALIASES = {
    "ali": "aliyun",
    "aliyun": "aliyun",
    "alipan": "aliyun",
    "quark": "quark",
    "115": "115",
    "p115": "115",
    "123": "123",
    "tianyi": "tianyi",
    "189": "tianyi",
    "xunlei": "thunder",
    "thunder": "thunder",
    "baidu": "baidu",
    "magnet": "magnet",
    "ed2k": "ed2k",
    "uc": "uc",
    "mobile": "mobile",
}


def _normalize_link_type(value: Any) -> str:
    key = str(value or "").strip().lower()
    return _LINK_TYPE_ALIASES.get(key, key)


def _as_str_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    out: list[str] = []
    for item in value:
        s = str(item or "").strip()
        if s:
            out.append(s)
    return out


def _make_id(prefix: str, key: str) -> str:
    digest = hashlib.md5(key.encode("utf-8", errors="replace")).hexdigest()[:10]
    return f"{prefix}:{digest}"


class PanSouClient:
    def __init__(self, config: Any, http: Optional[SearchHttpClient] = None) -> None:
        self.config = config
        self.base_url = str(config_value(config, "search", "pansou_url", "") or "").strip().rstrip("/")
        self.static_token = str(config_value(config, "search", "pansou_token", "") or "").strip()
        self.auth_enabled = bool(config_value(config, "search", "pansou_auth_enabled", False))
        self.username = str(config_value(config, "search", "pansou_username", "") or "").strip()
        self.password = str(config_value(config, "search", "pansou_password", "") or "")
        raw_headers = config_value(config, "search", "pansou_headers", {}) or {}
        self.custom_headers = (
            {str(k): str(v) for k, v in raw_headers.items() if str(k).strip()}
            if isinstance(raw_headers, dict) else {}
        )
        raw_extra = config_value(config, "search", "pansou_extra_params", {}) or {}
        self.extra_params = (
            dict(raw_extra) if isinstance(raw_extra, dict) else {}
        )
        self.channels = _as_str_list(config_value(config, "search", "pansou_channels", []))
        self.plugins = _as_str_list(config_value(config, "search", "pansou_plugins", []))
        self.cloud_types = _as_str_list(config_value(config, "search", "pansou_cloud_types", ["115"]))
        self.filter_include = _as_str_list(config_value(config, "search", "pansou_filter_include", []))
        self.filter_exclude = _as_str_list(config_value(config, "search", "pansou_filter_exclude", []))
        self.default_refresh = bool(config_value(config, "search", "pansou_refresh", True))
        self.result_limit = int(config_value(config, "search", "pansou_result_limit", 50) or 50)
        self.timeout = float(config_value(config, "search", "pansou_timeout_seconds", 30) or 30)
        proxy = str(config_value(config, "search", "http_proxy", "") or "").strip()
        # PanSou 是用户显式配置的后端服务，允许局域网/回环地址（仍拒绝云元数据与非法协议）。
        # 对注入的共享 HTTP 客户端做浅拷贝并单独开启 allow_private，绝不污染调用方对象。
        if http is None:
            self.http = SearchHttpClient(timeout=self.timeout, proxy=proxy, allow_private=True)
        else:
            self.http = http
            if hasattr(http, "allow_private"):
                try:
                    import copy as _copy

                    self.http = _copy.copy(http)
                    self.http.allow_private = True
                except Exception:
                    self.http = http
        self._login_token = ""
        self._login_expires_at = 0.0

    # ------------------------------------------------------------------
    def _require_base(self) -> str:
        if not self.base_url:
            raise SearchSourceError("PanSou 地址未配置", source="pansou")
        if not is_safe_http_url(self.base_url, allow_private=True):
            raise SearchSourceError(f"PanSou 地址无效: {self.base_url}", source="pansou")
        return self.base_url

    def _headers(self, *, include_auth: bool = True) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        headers.update(self.custom_headers)
        if include_auth:
            has_auth = any(k.lower() == "authorization" for k in headers)
            token = self.static_token
            if not token and not has_auth and self.auth_enabled:
                token = self._ensure_login_token()
            if token and not has_auth:
                headers["Authorization"] = f"Bearer {token}"
        return headers

    def _ensure_login_token(self) -> str:
        import time

        if self._login_token and (self._login_expires_at <= 0 or time.time() < self._login_expires_at - 30):
            return self._login_token
        base = self._require_base()
        if not self.username or not self.password:
            raise SearchSourceError("PanSou 登录模式缺少用户名或密码", source="pansou")
        try:
            payload = self.http.request_json(
                "POST",
                f"{base}/api/auth/login",
                data={"username": self.username, "password": self.password},
                headers=self._headers(include_auth=False),
            )
        except Exception as exc:
            raise SearchSourceError(f"PanSou 登录失败: {exc}", source="pansou") from exc
        token = ""
        expires_at = 0.0
        if isinstance(payload, dict):
            token = str(payload.get("token") or "").strip()
            data = payload.get("data")
            if not token and isinstance(data, dict):
                token = str(data.get("token") or "").strip()
                expires_at = float(data.get("expires_at") or 0)
            if not expires_at:
                try:
                    expires_at = float(payload.get("expires_at") or 0)
                except (TypeError, ValueError):
                    expires_at = 0.0
        if not token:
            raise SearchSourceError("PanSou 登录未返回 token", source="pansou")
        self._login_token = token
        self._login_expires_at = expires_at
        return token

    def health(self) -> dict[str, Any]:
        base = self._require_base()
        try:
            payload = self.http.request_json("GET", f"{base}/api/health", headers=self._headers(include_auth=False))
        except Exception as exc:
            raise SearchSourceError(f"PanSou 健康检查失败: {exc}", source="pansou") from exc
        return payload if isinstance(payload, dict) else {}

    def build_payload(
        self,
        keyword: str,
        *,
        cloud_types: Optional[list[str]] = None,
        channels: Optional[list[str]] = None,
        plugins: Optional[list[str]] = None,
        filter_include: Optional[list[str]] = None,
        filter_exclude: Optional[list[str]] = None,
        refresh: Optional[bool] = None,
        concurrency: Optional[int] = None,
        response_mode: str = "merge",
    ) -> dict[str, Any]:
        """构造请求体；kw 始终为纯关键词，extra_params 不可覆盖核心字段。"""
        kw = str(keyword or "").strip()
        if not kw:
            raise SearchSourceError("搜索关键词不能为空", code=4101, source="pansou")
        mode = str(response_mode or "merge").strip().lower()
        if mode not in {"results", "merge"}:
            mode = "merge"

        body: dict[str, Any] = {}
        # 先铺 extra_params，再用核心字段覆盖，确保核心字段不可被覆盖
        body.update(self.extra_params)
        for key in PROTECTED_BODY_KEYS:
            body.pop(key, None)
        body["kw"] = kw
        body["refresh"] = bool(self.default_refresh if refresh is None else refresh)
        body["res"] = mode
        body["src"] = "all"

        effective_cloud = self.cloud_types if cloud_types is None else list(cloud_types or [])
        if effective_cloud:
            # PanHub 的迅雷标识是 thunder，PanSou 则使用 xunlei。
            body["cloud_types"] = list(dict.fromkeys(
                "xunlei" if kind == "thunder" else kind
                for kind in map(_normalize_link_type, effective_cloud)
            ))
        else:
            body.pop("cloud_types", None)

        effective_channels = self.channels if channels is None else list(channels or [])
        if effective_channels:
            body["channels"] = effective_channels
        effective_plugins = self.plugins if plugins is None else list(plugins or [])
        if effective_plugins:
            body["plugins"] = effective_plugins
        if concurrency is not None:
            try:
                conc = max(1, min(100, int(concurrency)))
                body["conc"] = conc
            except (TypeError, ValueError):
                pass
        include = self.filter_include if filter_include is None else list(filter_include or [])
        exclude = self.filter_exclude if filter_exclude is None else list(filter_exclude or [])
        if include or exclude:
            body["filter"] = {"include": include, "exclude": exclude}
        return body

    def search(
        self,
        keyword: str,
        *,
        cloud_types: Optional[list[str]] = None,
        channels: Optional[list[str]] = None,
        plugins: Optional[list[str]] = None,
        filter_include: Optional[list[str]] = None,
        filter_exclude: Optional[list[str]] = None,
        refresh: bool = False,
        concurrency: Optional[int] = None,
        response_mode: str = "merge",
    ) -> list[SearchResult]:
        base = self._require_base()
        body = self.build_payload(
            keyword,
            cloud_types=cloud_types,
            channels=channels,
            plugins=plugins,
            filter_include=filter_include,
            filter_exclude=filter_exclude,
            refresh=refresh if refresh else self.default_refresh,
            concurrency=concurrency,
            response_mode=response_mode,
        )
        try:
            payload = self.http.request_json(
                "POST", f"{base}/api/search", data=body, headers=self._headers(),
            )
        except SearchSourceError:
            raise
        except Exception as exc:
            raise SearchSourceError(f"PanSou 请求失败: {exc}", source="pansou") from exc
        if not isinstance(payload, dict):
            raise SearchSourceError("PanSou 响应格式非法", source="pansou")
        code = payload.get("code", 0)
        if code not in (0, "0", None):
            message = str(payload.get("message") or payload.get("msg") or "PanSou 返回错误")
            raise SearchSourceError(f"PanSou 搜索失败({code}): {message}", source="pansou")
        # res=results on some PanSou builds still returns every cloud type.
        # Enforce the selection locally before the result cap, even on legacy responses.
        return self._parse_payload(payload, body["kw"], body.get("cloud_types", []))

    def _parse_payload(
        self, payload: dict[str, Any], keyword: str, cloud_types: list[str],
    ) -> list[SearchResult]:
        data = payload.get("data")
        if isinstance(data, dict):
            raw_results = data.get("results")
            merged = data.get("merged_by_type")
        else:
            raw_results = payload.get("results")
            merged = payload.get("merged_by_type")

        items: list[Any] = []
        if isinstance(merged, dict) and merged:
            # PanSou 的 merge 模式已按网盘类型分组、过滤并去重；note 是资源标题。
            for rtype, entries in merged.items():
                if not isinstance(entries, list):
                    continue
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    item = dict(entry)
                    item["title"] = entry.get("work_title") or entry.get("title") or entry.get("note") or ""
                    item["links"] = [{
                        "type": rtype,
                        "url": entry.get("url") or "",
                        "password": entry.get("password") or entry.get("pwd") or "",
                        "work_title": entry.get("work_title") or entry.get("title") or "",
                    }]
                    items.append(item)
        elif isinstance(raw_results, list):
            items.extend(raw_results)
        elif isinstance(raw_results, dict):
            items.append(raw_results)

        wanted_clouds = {_normalize_link_type(kind) for kind in cloud_types}
        results: list[SearchResult] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            item_title = str(item.get("title") or "").strip()
            published_at = str(item.get("datetime") or item.get("published_at") or "").strip()
            item_tags = _as_str_list(item.get("tags"))
            links = item.get("links")
            if not isinstance(links, list) or not links:
                # 个别响应把链接平铺在 item 上
                if item.get("url"):
                    links = [{
                        "type": item.get("type") or item.get("cloud_type") or "",
                        "url": item.get("url"),
                        "password": item.get("password") or item.get("pwd") or "",
                        "work_title": item.get("work_title") or item_title,
                    }]
                else:
                    links = []
            for link in links:
                if not isinstance(link, dict):
                    continue
                url = str(link.get("url") or "").strip()
                if not url:
                    continue
                link_password = str(link.get("password") or link.get("pwd") or "").strip()
                work_title = str(link.get("work_title") or link.get("title") or "").strip()
                title = work_title or item_title or keyword
                raw_type = _normalize_link_type(link.get("type") or link.get("cloud_type") or "")
                parsed = parse_share_link(
                    url,
                    f"提取码：{link_password}" if link_password else "",
                )
                rtype = raw_type or parsed.resource_type
                if not rtype:
                    rtype = resource_type_from_url(parsed.url)
                if wanted_clouds and rtype not in wanted_clouds:
                    continue
                password = link_password or parsed.password
                share_url = parsed.share_url or parsed.url
                if password and parsed.password != password:
                    from .link_parser import append_share_password

                    share_url = append_share_password(rtype, parsed.url, password)
                if not parsed.valid and not rtype:
                    continue
                share_code = parsed.share_code
                key = normalize_dedupe_key(rtype, parsed.url or share_url, share_code, password)
                dedupe_key = key or f"url:{share_url}"
                size_text = extract_size_text(title) or extract_size_text(str(item.get("description") or ""))
                size_bytes = parse_size_bytes(size_text)
                if not size_bytes:
                    raw_size = link.get("size") or item.get("size")
                    if raw_size:
                        size_bytes = parse_size_bytes(raw_size)
                        size_text = size_text or extract_size_text(str(raw_size))
                tags = list(item_tags)
                media_type = infer_media_type(title, tags)
                results.append(SearchResult(
                    id=_make_id(f"pansou:{rtype or 'link'}", dedupe_key),
                    title=title,
                    resource_type=rtype,
                    cloud_type=rtype,
                    url=parsed.url or url,
                    share_url=share_url,
                    password=password,
                    share_code=share_code,
                    source="pansou",
                    source_label="PanSou",
                    published_at=published_at,
                    size_bytes=size_bytes,
                    size_text=size_text,
                    media_type=media_type,
                    tags=tags,
                    description=str(item.get("description") or ""),
                    group_key="pansou",
                    group_title="PanSou",
                    provider=provider_from_resource_type(rtype),
                ))
                if len(results) >= self.result_limit:
                    return results
        return results


class PanSouSearchSource(SearchSource):
    source_id = "pansou"
    label = "PanSou"

    def __init__(self, config: Any, http: Optional[SearchHttpClient] = None) -> None:
        self.config = config
        self.client = PanSouClient(config, http=http)
        self.enabled = bool(config_value(config, "search", "pansou_enabled", False))
        self.last_errors: list[dict[str, Any]] = []

    def is_configured(self) -> bool:
        return bool(self.enabled and is_safe_http_url(self.client.base_url, allow_private=True))

    def options(self) -> dict[str, Any]:
        return {
            "id": self.source_id,
            "label": self.label,
            "enabled": self.enabled,
            "configured": self.is_configured(),
        }

    def diagnostics(self) -> dict[str, Any]:
        return {"errors": list(self.last_errors)}

    def search(self, request: SearchRequest) -> list[SearchResult]:
        self.last_errors = []
        keyword = str(request.keyword or "").strip()
        if not keyword:
            return []
        cloud_types = list(request.cloud_types or []) or list(self.client.cloud_types)
        limit = self.client.result_limit
        if request.limit and request.limit > 0:
            limit = min(limit, int(request.limit))
        try:
            results = self.client.search(
                keyword,  # 绝不拼接 year/season
                cloud_types=cloud_types,
                refresh=bool(request.refresh) or self.client.default_refresh,
            )
        except SearchSourceError as exc:
            self.last_errors.append({"source": self.source_id, "message": str(exc)})
            raise
        except Exception as exc:
            self.last_errors.append({"source": self.source_id, "message": str(exc)})
            raise SearchSourceError(f"PanSou 搜索异常: {exc}", source=self.source_id) from exc
        return results[:limit]  # 媒体类型由聚合层统一后置过滤


__all__ = ["PanSouClient", "PanSouSearchSource", "PROTECTED_BODY_KEYS"]
