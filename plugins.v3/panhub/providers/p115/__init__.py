# SPDX-License-Identifier: GPL-3.0-or-later
"""115 网盘驱动包：导出实现类并自动注册到全局 ProviderRegistry。"""
from __future__ import annotations

from typing import Any

try:  # pragma: no cover
    from ...core.registry import default_registry
except ImportError:  # pragma: no cover
    from core.registry import default_registry

from .auth import (
    DEFAULT_CLIENT_TYPE,
    QR_CLIENT_TYPES,
    P115QRLoginError,
    P115QRLoginManager,
    build_cookie,
    mask_cookie,
    normalize_client_type,
    normalize_cookie_fields,
    parse_cookie_fields,
    validate_cookie,
    validate_cookie_credential,
)
from .checkin import P115CheckinService, format_checkin_message, local_date_str
from .client import P115ClientManager, P115RateLimitedClient, get_sdk_status
from .provider import P115Provider
from .transfer import P115ShareService, P115TransferError, ShareSnapshot

__all__ = [
    "P115Provider",
    "P115QRLoginError",
    "P115QRLoginManager",
    "QR_CLIENT_TYPES",
    "DEFAULT_CLIENT_TYPE",
    "P115ShareService",
    "P115TransferError",
    "ShareSnapshot",
    "P115CheckinService",
    "P115ClientManager",
    "P115RateLimitedClient",
    "build_cookie",
    "format_checkin_message",
    "get_sdk_status",
    "local_date_str",
    "mask_cookie",
    "normalize_client_type",
    "normalize_cookie_fields",
    "parse_cookie_fields",
    "register_p115",
    "validate_cookie",
    "validate_cookie_credential",
]


def register_p115(registry: Any = None) -> type:
    """将 P115Provider 注册到指定注册表（默认全局注册表），幂等可重复调用。"""
    target = registry if registry is not None else default_registry
    return target.register("p115", P115Provider)


# 模块导入时自动注册
register_p115()
