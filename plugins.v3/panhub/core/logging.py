# SPDX-License-Identifier: GPL-3.0-or-later
"""保留 MoviePilot 的插件日志路由，并将 PanHub 日志镜像到系统日志。"""
from __future__ import annotations

import logging
from functools import wraps
from pathlib import Path
from typing import Any

__all__ = ["logger", "resolve_logger"]

_LEVELS = {"debug", "info", "warning", "warn", "error", "exception", "critical"}


class _SystemLogBridge:
    def __init__(self, host_logger: Any, runtime: Any) -> None:
        self._host_logger = host_logger
        self._runtime = runtime
        parts = Path(__file__).parts
        # 非插件命名空间中的调用已由 SDK 直接写入主日志，不再镜像。
        self._routes_to_plugin = __name__.startswith("app.plugins.") or ("app" in parts and "plugins" in parts)

    def __getattr__(self, method: str) -> Any:
        write = getattr(self._host_logger, method)
        if method not in _LEVELS:
            return write
        level = {"exception": "ERROR", "warn": "WARNING"}.get(method, method.upper())

        @wraps(write)
        def emit(msg: Any, *args: Any, **kwargs: Any) -> None:
            text = f"[PanHub] {str(msg).removeprefix('PanHub ')}"
            # SDK 按插件栈帧写入独立文件并打印一次控制台。镜像不再调用 SDK，
            # 而是使用同一宿主 writer，仅追加到主日志，保留滚动、队列和关联 ID。
            write(text, *args, **kwargs)
            if (not self._routes_to_plugin or kwargs.get("scope_only")
                    or getattr(logging, level) < self._runtime._effective_context_log_level()):
                return
            if args:
                try:
                    text = text % args
                except (TypeError, ValueError):
                    text = f"{text} {' '.join(str(arg) for arg in args)}"
            exc_info = kwargs.get("exc_info", method == "exception")
            self._host_logger._write_file_log(
                level, text, Path("moviepilot.log"),
                exc_info=self._runtime._normalize_exc_info(exc_info),
            )

        return emit


def _with_system_log(host_logger: Any) -> Any:
    # 运行时文件写入接口并不是 SDK 契约。宿主不提供该能力时，继续走
    # 原有的 SDK/兼容 logger，不自行打开或轮转宿主日志文件。
    try:
        from app.runtime import log as runtime
    except ImportError:
        return host_logger
    if host_logger is getattr(runtime, "logger", None) and all(callable(fn) for fn in (
        getattr(host_logger, "_write_file_log", None),
        getattr(runtime, "_effective_context_log_level", None),
        getattr(runtime, "_normalize_exc_info", None),
    )):
        return _SystemLogBridge(host_logger, runtime)
    return host_logger


def resolve_logger() -> Any:
    """依次使用 MoviePilot SDK、旧版别名、离线标准库日志。"""
    try:
        from app.sdk.logging import logger as host_logger
    except Exception:
        host_logger = None
    if host_logger is not None:
        return _with_system_log(host_logger)

    try:
        from app.log import logger as legacy_logger
    except Exception:
        legacy_logger = None
    if legacy_logger is not None:
        return _with_system_log(legacy_logger)

    fallback_logger = logging.getLogger("panhub")
    if not fallback_logger.handlers:
        fallback_logger.addHandler(logging.NullHandler())
    return fallback_logger


logger = resolve_logger()
