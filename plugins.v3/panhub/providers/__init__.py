# SPDX-License-Identifier: GPL-3.0-or-later
"""内置驱动包：导入时自动注册 115 首发驱动。"""
from __future__ import annotations

from typing import Any

try:  # pragma: no cover
    from ..core.registry import default_registry
except ImportError:  # pragma: no cover
    from core.registry import default_registry

from .p115 import P115Provider, register_p115
from .p115.auth import P115QRLoginManager
from .p115.checkin import P115CheckinService
from .p115.client import P115ClientManager, P115RateLimitedClient, get_sdk_status

__all__ = [
    "P115Provider",
    "P115QRLoginManager",
    "P115CheckinService",
    "P115ClientManager",
    "P115RateLimitedClient",
    "get_sdk_status",
    "register_builtin_providers",
    "register_p115",
]


def register_builtin_providers(registry: Any = None) -> list[str]:
    """注册所有内置驱动，返回已注册的 provider_id 列表。"""
    register_p115(registry if registry is not None else default_registry)
    return ["p115"]


# 导入 providers 即完成内置驱动注册
register_builtin_providers()
