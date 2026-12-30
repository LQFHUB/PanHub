# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub 宿主日志桥接模块。

MoviePilot v3.1.x 宿主仅将通过 ``app.sdk.logging.logger``（兼容别名
``app.log.logger``）输出的日志按调用栈路由到 ``LOG_PATH/plugins/panhub.log``，
不会预创建空日志文件。本模块直接导出宿主 ``logger`` 对象本身（不做自定义
包装类或转发函数），确保宿主 ``_get_caller()`` 调用栈检查能准确识别
``app.plugins.panhub.*`` 调用点；在离线/单测环境下回退到标准库
``logging.getLogger("panhub")``。
"""
from __future__ import annotations

import logging
from typing import Any

__all__ = ["logger", "resolve_logger"]


def resolve_logger() -> Any:
    """按优先级解析可用的日志器。

    解析顺序：
    1. ``app.sdk.logging.logger``（MoviePilot v3 推荐公开入口）；
    2. ``app.log.logger``（旧版兼容别名）；
    3. 标准库 ``logging.getLogger("panhub")``（离线/单测环境兜底，无 handler
       时附加 ``logging.NullHandler()``，避免触发标准库最后兜底输出）。
    """
    try:
        from app.sdk.logging import logger as host_logger
    except Exception:
        host_logger = None
    if host_logger is not None:
        return host_logger

    try:
        from app.log import logger as legacy_logger
    except Exception:
        legacy_logger = None
    if legacy_logger is not None:
        return legacy_logger

    fallback_logger = logging.getLogger("panhub")
    if not fallback_logger.handlers:
        fallback_logger.addHandler(logging.NullHandler())
    return fallback_logger


logger = resolve_logger()
