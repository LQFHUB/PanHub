# SPDX-License-Identifier: GPL-3.0-or-later
"""媒体库局部刷新服务：防抖合并路径、前缀映射并通知 Emby/Webhook/自定义回调。"""
from __future__ import annotations

import inspect
import json
import threading
import time
import urllib.request
from typing import Any, Callable, Iterable, Optional, Union

try:  # pragma: no cover - 取决于导入方式
    from ..core.host_emby import resolve_effective_emby
    from ..core.logging import logger as _DEFAULT_LOGGER
    from ..core.models import MediaRefreshConfig
except ImportError:  # pragma: no cover
    from core.host_emby import resolve_effective_emby
    from core.logging import logger as _DEFAULT_LOGGER
    from core.models import MediaRefreshConfig


def _cfg_value(config: Any, name: str, default: Any = None) -> Any:
    """兼容 Pydantic 对象 / 字典 / None 读取配置字段。"""
    if config is None:
        return default
    if isinstance(config, dict):
        value = config.get(name, default)
    else:
        value = getattr(config, name, default)
    return default if value is None else value


def parse_path_prefix_map(raw: str) -> list[tuple[str, str]]:
    """解析多行路径前缀映射文本。

    每行支持 ``src => dst`` 或 ``src=dst`` 语法，忽略空行与 ``#`` 注释行。
    返回 ``(local_prefix, server_prefix)`` 二元组列表；无法解析的行直接跳过。
    """
    if not raw:
        return []
    pairs: list[tuple[str, str]] = []
    for line in str(raw).splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        if "=>" in text:
            source, target = text.split("=>", 1)
        elif "=" in text:
            source, target = text.split("=", 1)
        else:
            continue
        source = source.strip()
        target = target.strip()
        if not source or not target:
            continue
        pairs.append((source.rstrip("/") or "/", target.rstrip("/") or "/"))
    return pairs


def _normalize_mapping_pair(item: Any) -> Optional[tuple[str, str]]:
    """将映射项归一化为 ``(local_prefix, server_prefix)`` 二元组。"""
    if isinstance(item, (list, tuple)) and len(item) >= 2:
        return str(item[0]).rstrip("/") or "/", str(item[1]).rstrip("/") or "/"
    if isinstance(item, dict):
        local = item.get("local") or item.get("local_prefix") or item.get("from")
        remote = item.get("remote") or item.get("server") or item.get("server_prefix") or item.get("to")
        if local is not None and remote is not None:
            return str(local).rstrip("/") or "/", str(remote).rstrip("/") or "/"
    return None


class MediaRefreshService:
    """媒体库刷新调度器：短时间路径防抖去重、可选前缀映射与安全通知。"""

    def __init__(
        self,
        config: Optional[Union[MediaRefreshConfig, dict[str, Any]]] = None,
        *,
        debounce_seconds: Optional[float] = None,
        path_mappings: Optional[Iterable[Any]] = None,
        path_prefix_map: Optional[str] = None,
        refresh_callback: Optional[Callable[..., Any]] = None,
        callback: Optional[Callable[..., Any]] = None,
        http_post: Optional[Callable[..., Any]] = None,
        emby_url: Optional[str] = None,
        api_key: Optional[str] = None,
        webhook_url: Optional[str] = None,
        server_type: Optional[str] = None,
        mode: Optional[str] = None,
        enabled: Optional[bool] = None,
        batch_size: Optional[int] = None,
        mediawarp_config: Optional[Any] = None,
        logger: Any = None,
    ) -> None:
        """初始化防抖队列、路径映射与通知通道。"""
        self.config = config
        self.refresh_callback = refresh_callback or callback
        self.http_post = http_post
        self.logger = logger if logger is not None else _DEFAULT_LOGGER

        if config is None:
            default_enabled = bool(
                self.refresh_callback or emby_url or webhook_url or _cfg_value(config, "webhook_url", "")
            )
        else:
            default_enabled = bool(_cfg_value(config, "enabled", False))
        self.enabled = bool(enabled) if enabled is not None else default_enabled
        if debounce_seconds is not None:
            self.debounce_seconds = max(0.0, float(debounce_seconds))
        else:
            self.debounce_seconds = max(0.0, float(_cfg_value(config, "debounce_seconds", 5.0)))
        self.mode = str(mode or _cfg_value(config, "mode", "partial"))
        self.server_type = str(server_type or _cfg_value(config, "server_type", "webhook"))
        self.webhook_url = str(webhook_url or _cfg_value(config, "webhook_url", "") or "").strip()
        configured_emby_url = str(emby_url or "").strip()
        if not configured_emby_url and isinstance(config, dict):
            configured_emby_url = str(config.get("emby_url") or "").strip()
        elif not configured_emby_url and config is not None:
            configured_emby_url = str(_cfg_value(config, "emby_url", "") or "").strip()
        resolved_api_key = str(
            api_key if api_key is not None else _cfg_value(config, "api_key", "") or ""
        ).strip()
        self.emby_source = "none" if not (configured_emby_url or self.webhook_url) else "custom"
        self.host_emby_reused = False
        resolved_emby = configured_emby_url
        if not resolved_emby and self.server_type in ("emby", "jellyfin") and self.webhook_url:
            resolved_emby = self.webhook_url
        if not resolved_emby and not self.webhook_url:
            # 默认复用 MediaWarp 解析出的宿主 Emby（无显式自定义刷新渠道时）。
            try:
                effective = resolve_effective_emby(mediawarp_config)
            except Exception:
                effective = {}
            if effective.get("source") in ("host", "custom") and effective.get("host"):
                resolved_emby = str(effective.get("host") or "")
                if not resolved_api_key:
                    resolved_api_key = str(effective.get("apikey") or "")
                self.emby_source = str(effective.get("source") or "host")
                self.host_emby_reused = self.emby_source == "host"
                if self.server_type == "webhook":
                    self.server_type = "emby"
        self.emby_url = str(resolved_emby or "").strip().rstrip("/")
        self.api_key = resolved_api_key
        self.libraries = list(_cfg_value(config, "libraries", []) or [])
        self.roots = list(_cfg_value(config, "roots", []) or [])
        self.batch_size = max(1, int(batch_size or _cfg_value(config, "batch_size", 50)))

        mappings: list[tuple[str, str]] = []
        if path_mappings is not None:
            for item in path_mappings:
                pair = _normalize_mapping_pair(item)
                if pair is not None:
                    mappings.append(pair)
        configured_mappings = _cfg_value(config, "path_mappings", None)
        if isinstance(configured_mappings, (list, tuple)):
            for item in configured_mappings:
                pair = _normalize_mapping_pair(item)
                if pair is not None:
                    mappings.append(pair)
        raw_prefix_map = path_prefix_map if path_prefix_map is not None else _cfg_value(config, "path_prefix_map", "")
        for pair in parse_path_prefix_map(str(raw_prefix_map or "")):
            mappings.append(pair)
        # 最长前缀优先
        self.path_mappings: list[tuple[str, str]] = sorted(
            mappings, key=lambda pair: len(pair[0]), reverse=True
        )

        self._lock = threading.RLock()
        self._flush_lock = threading.Lock()
        self._pending: set[str] = set()
        self._timer: Optional[threading.Timer] = None
        self._stopped = False
        self._last_error: Optional[str] = None
        self._last_flush_at: Optional[int] = None
        self._last_result: dict[str, Any] = {}
        self._request_library_ids: list[str] = []
        self._processed_count = 0
        self._skipped_count = 0
        self._error_count = 0
        self._flush_count = 0
        self._debounce_started_at: Optional[float] = None

    # ------------------------------------------------------------------
    # 路径映射
    # ------------------------------------------------------------------
    def map_path(self, path: str) -> str:
        """将本地 STRM 路径按最长前缀映射为媒体服务器路径；无匹配则原样透传。"""
        raw = str(path or "")
        if not raw:
            return raw
        normalized = raw.replace("\\", "/")
        for local_prefix, server_prefix in self.path_mappings:
            base = local_prefix.rstrip("/")
            if not base:
                if normalized.startswith("/"):
                    return server_prefix.rstrip("/") + normalized
                continue
            if normalized == base:
                return server_prefix
            if normalized.startswith(base + "/"):
                suffix = normalized[len(base):]
                return server_prefix.rstrip("/") + suffix
        return raw

    def map_paths(self, paths: Iterable[str]) -> list[str]:
        """批量映射路径并保持去重顺序。"""
        result: list[str] = []
        seen: set[str] = set()
        for path in paths:
            mapped = self.map_path(path)
            if mapped and mapped not in seen:
                seen.add(mapped)
                result.append(mapped)
        return result

    # ------------------------------------------------------------------
    # 入队与防抖
    # ------------------------------------------------------------------
    def enqueue(
        self,
        paths: Union[str, Iterable[str]],
        *,
        mode: Optional[str] = None,
    ) -> int:
        """加入待刷新路径并重置防抖定时器，返回本次新入队路径数。"""
        if isinstance(paths, str):
            items = [paths]
        else:
            items = [str(p) for p in (paths or []) if p]
        items = [p for p in items if p]
        if not items:
            return 0
        with self._lock:
            if self._stopped:
                return 0
            added = 0
            for item in items:
                if item not in self._pending:
                    self._pending.add(item)
                    added += 1
            if mode:
                self.mode = str(mode)
            if self.debounce_seconds <= 0:
                immediate = True
            else:
                immediate = False
                if self._timer is not None:
                    self._timer.cancel()
                self._debounce_started_at = time.monotonic()
                timer = threading.Timer(self.debounce_seconds, self._on_timer)
                timer.daemon = True
                self._timer = timer
                timer.start()
        if immediate:
            self.flush()
        return added

    def queue_paths(self, paths: Union[str, Iterable[str]], *, mode: Optional[str] = None) -> int:
        """``enqueue`` 的兼容别名。"""
        return self.enqueue(paths, mode=mode)

    def _on_timer(self) -> None:
        """定时器回调：到达防抖窗口后执行刷新。"""
        try:
            self.flush()
        except Exception as exc:  # pragma: no cover - 安全兜底
            self._record_error(f"timer flush failed: {type(exc).__name__}: {exc}")

    def pending_paths(self) -> list[str]:
        """返回当前待刷新路径快照。"""
        with self._lock:
            return sorted(self._pending)

    def _record_error(self, message: str) -> None:
        """记录最近一次错误并递增错误计数。"""
        with self._lock:
            self._last_error = message
            self._error_count += 1

    # ------------------------------------------------------------------
    # 刷新执行
    # ------------------------------------------------------------------
    def _invoke_callback(self, callback: Callable[..., Any], mapped_paths: list[str], mode: str) -> Any:
        """按回调签名自适应调用自定义刷新回调。"""
        target = getattr(callback, "refresh", None) if not callable(callback) else callback
        if not callable(target):
            raise TypeError("refresh_callback is not callable")
        try:
            signature = inspect.signature(target)
            params = list(signature.parameters.values())
            has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
            names = [p.name for p in params]
            positional = [
                p
                for p in params
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            if "paths" in names and ("mode" in names or has_varkw):
                return target(paths=mapped_paths, mode=mode)
            if "mode" in names and has_varkw:
                return target(mapped_paths, mode=mode)
            if has_varargs:
                return target(mapped_paths, mode)
            if len(positional) == 0:
                return target()
            if len(positional) == 1:
                return target(mapped_paths)
            return target(mapped_paths, mode)
        except (TypeError, ValueError):
            return target(mapped_paths)

    def _http_post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> Any:
        """发送 JSON POST 请求，优先使用注入实现，否则走标准库 HTTP。"""
        if callable(self.http_post):
            try:
                return self.http_post(url, json=payload, headers=headers)
            except TypeError:
                try:
                    return self.http_post(url, payload, headers)
                except TypeError:
                    return self.http_post(url, payload)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", **headers},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5.0) as response:  # noqa: S310 - 用户配置地址
            return int(getattr(response, "status", 200) or 200)

    def _dispatch_batch(self, mapped_paths: list[str], mode: str) -> bool:
        """派发单批刷新请求；未配置通道时记录跳过而非抛异常。"""
        if self.refresh_callback is not None:
            self._invoke_callback(self.refresh_callback, mapped_paths, mode)
            return True
        if self.server_type in ("emby", "jellyfin") and self.emby_url:
            url = self.emby_url.rstrip("/") + "/Library/Media/Updated"
            payload = {
                "Updates": [
                    {
                        "Path": path,
                        "UpdateType": "Deleted" if mode == "delete" else "Created",
                    }
                    for path in mapped_paths
                ]
            }
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["X-Emby-Token"] = self.api_key
            self._http_post_json(url, payload, headers)
            return True
        if self.webhook_url:
            payload = {
                "mode": mode,
                "paths": mapped_paths,
                "libraries": self.libraries,
                "roots": self.roots,
                "library_ids": list(self._request_library_ids),
            }
            self._http_post_json(self.webhook_url, payload, {"Content-Type": "application/json"})
            return True
        return False

    def flush(self) -> dict[str, Any]:
        """立即取消防抖计时并同步刷新当前待处理路径，返回本次刷新摘要。"""
        with self._flush_lock:
            with self._lock:
                if self._timer is not None:
                    self._timer.cancel()
                    self._timer = None
                self._debounce_started_at = None
                if not self._pending:
                    summary = {
                        "processed": 0,
                        "batches": 0,
                        "skipped": True,
                        "errors": 0,
                        "paths": [],
                        "error": self._last_error,
                    }
                    self._last_result = summary
                    return summary
                paths = sorted(self._pending)
                self._pending.clear()
            mapped = self.map_paths(paths)
            result: dict[str, Any] = {
                "processed": len(paths),
                "mapped": len(mapped),
                "batches": 0,
                "skipped": False,
                "errors": 0,
                "paths": mapped,
                "error": None,
            }
            if not self.enabled:
                with self._lock:
                    self._skipped_count += len(paths)
                    self._last_flush_at = int(time.time())
                    self._last_result = result
                return result
            errors: list[str] = []
            dispatched = 0
            for start in range(0, max(1, len(mapped)), self.batch_size):
                batch = mapped[start : start + self.batch_size]
                if not batch:
                    continue
                result["batches"] += 1
                try:
                    handled = self._dispatch_batch(batch, self.mode)
                    if not handled:
                        dispatched += 1
                        if self.logger is not None:
                            try:
                                self.logger.info("PanHub media refresh skipped: no channel configured")
                            except Exception:
                                pass
                except Exception as exc:
                    message = f"media refresh failed: {type(exc).__name__}: {exc}"
                    errors.append(message)
                    self._record_error(message)
            with self._lock:
                self._processed_count += len(paths)
                self._flush_count += 1
                if errors:
                    result["errors"] = len(errors)
                    result["error"] = "; ".join(errors)
                self._last_flush_at = int(time.time())
                self._last_result = result
            return result

    def run(
        self,
        mode: Optional[str] = None,
        targets: Optional[Iterable[str]] = None,
        *,
        library_ids: Optional[Iterable[str]] = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """手动触发一次刷新：可指定模式、目标路径、媒体库与是否强制立即刷新。"""
        if mode:
            self.mode = str(mode)
        if library_ids is not None:
            if isinstance(library_ids, str):
                requested_libs = [library_ids]
            else:
                requested_libs = [str(item) for item in library_ids if item]
            self._request_library_ids = requested_libs
        target_list = [str(item) for item in (targets or []) if item]
        result: dict[str, Any]
        if target_list:
            if force or self.debounce_seconds <= 0:
                # 立即加入队列并取消防抖窗口，随后同步 flush
                with self._lock:
                    if not self._stopped:
                        for item in target_list:
                            self._pending.add(item)
                result = self.flush()
            else:
                self.enqueue(target_list, mode=mode)
                queued = len(self.pending_paths())
                result = {
                    "processed": 0,
                    "mapped": 0,
                    "batches": 0,
                    "skipped": False,
                    "errors": 0,
                    "paths": [],
                    "error": None,
                    "pending": queued,
                    "debounced": True,
                }
        else:
            result = self.flush()
        result = dict(result)
        result["force"] = bool(force)
        result["library_ids"] = list(self._request_library_ids)
        self._last_result = result
        return result

    def stop(self, timeout: Optional[float] = None) -> None:
        """优雅停止服务：取消防抖定时器并完成最后一次刷新。"""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._stopped = True
        try:
            self.flush()
        except Exception:
            pass

    def status(self) -> dict[str, Any]:
        """返回刷新队列与处理统计状态。"""
        with self._lock:
            total = self._processed_count + self._skipped_count
            return {
                "enabled": self.enabled,
                "mode": self.mode,
                "server_type": self.server_type,
                "debounce_seconds": self.debounce_seconds,
                "batch_size": self.batch_size,
                "pending": len(self._pending),
                "pending_paths": sorted(self._pending),
                "processed": self._processed_count,
                "skipped": self._skipped_count,
                "errors": self._error_count,
                "flush_count": self._flush_count,
                "last_flush_at": self._last_flush_at,
                "last_error": self._last_error,
                "last_result": dict(self._last_result),
                "has_callback": self.refresh_callback is not None,
                "emby_configured": bool(self.emby_url),
                "emby_source": self.emby_source,
                "host_emby_reused": bool(self.host_emby_reused),
                "webhook_configured": bool(self.webhook_url),
                "path_mappings": [list(pair) for pair in self.path_mappings],
                "library_ids": list(self._request_library_ids),
                "total": total,
            }

    get_status = status


__all__ = ["MediaRefreshService", "parse_path_prefix_map"]
