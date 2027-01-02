# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub 网盘影视中枢——MoviePilot v3 原生插件主入口。

本模块提供 MoviePilot v3.1.x 原生插件类 :class:`PanHub`，负责：
- 解析与持久化插件配置（:class:`PanHubConfig`）；
- 初始化 SQLite 资产库、网盘驱动注册表、302 直链网关、MediaWarp 托管、
  媒体库局部刷新、STRM 同步与生活事件监听服务；
- 暴露全部前后端一致的 HTTP API 路由（管理接口 ``auth: bear``，
  302 直链跳转 ``auth: none`` 并使用 HMAC 签名保护）；
- 实现定时同步/签到服务、侧边栏导航、仪表板卡片与 ``/panhub`` 命令入口。
"""
from __future__ import annotations

import copy
import dataclasses
import hmac
import json
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from types import SimpleNamespace
from urllib.parse import urlparse
import inspect
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:  # MoviePilot v3 稳定公开入口
    from app.sdk.plugin import _PluginBase
except Exception:  # pragma: no cover - 离线 / 单测环境的优雅降级
    class _PluginBase:  # type: ignore[no-redef]
        """离线与单元测试环境下的最小 ``_PluginBase`` 兼容基类。"""

        plugin_name = ""
        plugin_desc = ""
        plugin_icon = ""
        plugin_version = ""
        plugin_author = ""
        plugin_order = 0

        def __init__(self) -> None:
            """初始化内存态数据与配置容器。"""
            self._offline_data: Dict[str, Any] = {}
            self._offline_config: Dict[str, Any] = {}

        def get_data_path(self, plugin_id: Optional[str] = None) -> Path:
            """返回通用插件数据目录（基于当前工作目录，不含任何个人路径）。"""
            name = plugin_id or self.__class__.__name__
            return Path.cwd() / "data" / "plugins" / name

        def get_data(self, key: Optional[str] = None, plugin_id: Optional[str] = None) -> Any:
            """读取离线内存态插件数据。"""
            if key is None:
                return dict(self._offline_data)
            return self._offline_data.get(key)

        def save_data(self, key: str, value: Any, plugin_id: Optional[str] = None) -> None:
            """写入离线内存态插件数据。"""
            self._offline_data[str(key)] = value

        def del_data(self, key: Optional[str] = None, plugin_id: Optional[str] = None) -> None:
            """删除离线内存态插件数据。"""
            if key is None:
                self._offline_data.clear()
            else:
                self._offline_data.pop(str(key), None)

        def update_config(self, config: Dict[str, Any]) -> bool:
            """保存离线内存态插件配置。"""
            self._offline_config = dict(config or {})
            return True

try:  # 相对导入（作为插件包加载）
    from .core import (
        AccountConfig,
        AccountInfo,
        AssetStore,
        AuthConfig,
        AuthCredential,
        AuthSession,
        CascadeDeleteConfig,
        CheckinResult,
        CheckinScheduleConfig,
        CloudProvider,
        DirectLink,
        GatewayConfig,
        LifeEventConfig,
        MediaRefreshConfig,
        MediaWarpConfig,
        PanHubConfig,
        ProviderAuthError,
        ProviderError,
        ProviderRegistry,
        ProviderRiskControlError,
        RetryConfig,
        StrmMappingConfig,
        SyncConfig,
        mask_credential,
        now_ts,
    )
    from .core.host_emby import (
        host_emby_status,
        list_host_emby_servers,
        list_host_emby_servers_public,
        resolve_effective_emby,
    )
    from .core.models import (
        ChartsConfig,
        NotifyConfig,
        SearchConfig,
        SubscriptionsConfig,
        TransferConfig,
        resolve_auto_sync_host_subscribe,
    )
    from .gateway import DirectLinkGateway, MediaWarpConfigRenderer, MediaWarpManager, is_client_ip_allowed, collect_mediawarp_prefixes
    from .providers.p115 import (
        P115Provider,
        P115QRLoginManager,
        mask_cookie,
        normalize_client_type,
        normalize_cookie_fields,
        validate_cookie,
    )
    from .search import SearchRequest, SearchService, SearchServiceError, SearchSourceError
    from .search.discover import (
        DiscoverService,
        PosterProxyError,
        fetch_poster_image,
        get_discover_meta,
        resolve_tmdb_settings,
        tmdb_host_status,
    )
    from .search.emby_libraries import EmbyLibraryLabels
    from .search.http import validate_http_url
    from .search.link_check import MAX_BATCH, link_checker
    from .services import (
        CascadeDeleteService,
        ChartSubscriptionError,
        ChartSubscriptionService,
        HostSubscribeSyncService,
        LifeEventWatcher,
        MediaRefreshService,
        StrmFsWatcher,
        StrmSyncService,
        SubscriptionError,
        SubscriptionService,
        TransferService,
        TransferServiceError,
    )
except ImportError:  # pragma: no cover - 兼容插件目录直接加入 sys.path
    from core import (
        AccountConfig,
        AccountInfo,
        AssetStore,
        AuthConfig,
        AuthCredential,
        AuthSession,
        CascadeDeleteConfig,
        CheckinResult,
        CheckinScheduleConfig,
        CloudProvider,
        DirectLink,
        GatewayConfig,
        LifeEventConfig,
        MediaRefreshConfig,
        MediaWarpConfig,
        PanHubConfig,
        ProviderAuthError,
        ProviderError,
        ProviderRegistry,
        ProviderRiskControlError,
        RetryConfig,
        StrmMappingConfig,
        SyncConfig,
        mask_credential,
        now_ts,
    )
    from core.host_emby import (
        host_emby_status,
        list_host_emby_servers,
        list_host_emby_servers_public,
        resolve_effective_emby,
    )
    from core.models import (
        ChartsConfig,
        NotifyConfig,
        SearchConfig,
        SubscriptionsConfig,
        TransferConfig,
        resolve_auto_sync_host_subscribe,
    )
    from gateway import DirectLinkGateway, MediaWarpConfigRenderer, MediaWarpManager, is_client_ip_allowed, collect_mediawarp_prefixes
    from providers.p115 import (
        P115Provider,
        P115QRLoginManager,
        mask_cookie,
        normalize_client_type,
        normalize_cookie_fields,
        validate_cookie,
    )
    from search import SearchRequest, SearchService, SearchServiceError, SearchSourceError
    from search.discover import (
        DiscoverService,
        PosterProxyError,
        fetch_poster_image,
        get_discover_meta,
        resolve_tmdb_settings,
        tmdb_host_status,
    )
    from search.emby_libraries import EmbyLibraryLabels
    from search.http import validate_http_url
    from search.link_check import MAX_BATCH, link_checker
    from services import (
        CascadeDeleteService,
        ChartSubscriptionError,
        ChartSubscriptionService,
        HostSubscribeSyncService,
        LifeEventWatcher,
        MediaRefreshService,
        StrmFsWatcher,
        StrmSyncService,
        SubscriptionError,
        SubscriptionService,
        TransferService,
        TransferServiceError,
    )

try:  # MoviePilot 宿主 FastAPI 请求/响应类型（离线环境可为空）
    from fastapi import Request as FastAPIRequest
    from fastapi.responses import (
        JSONResponse,
        RedirectResponse,
        Response as FastAPIResponse,
        StreamingResponse,
    )
except Exception:  # pragma: no cover - 离线 / 无 FastAPI 依赖
    class FastAPIRequest:  # type: ignore[no-redef]
        """离线环境占位类型，仅供类型注解使用。"""

    JSONResponse = None  # type: ignore[assignment]
    RedirectResponse = None  # type: ignore[assignment]
    FastAPIResponse = None  # type: ignore[assignment]
    StreamingResponse = None  # type: ignore[assignment]

try:  # 可选的同步 HTTP 客户端（Webhook 通知禁用自动重定向）
    import httpx
except Exception:  # pragma: no cover - 离线环境无 httpx
    httpx = None  # type: ignore[assignment]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):  # pragma: no cover - 离线辅助
    """urllib 无重定向处理器：拒绝跟随 3xx，避免 Webhook 被重定向到内网。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


# 容器环境中常见的通用挂载点（仅动态探测存在且可读者，绝不包含个人路径）
LOCAL_DIR_QUICK_ROOT_CANDIDATES: Tuple[str, ...] = (
    "/", "/media", "/data", "/mnt", "/downloads", "/config",
)


def _normalize_local_browse_path(raw: Any) -> str:
    """严格校验并规范化本地目录浏览路径，拦截空字节与路径注入。"""
    if raw is None:
        return "/"
    if not isinstance(raw, str):
        raise ValueError("路径必须为字符串")
    text = raw.strip()
    if not text:
        return "/"
    if "\x00" in text:
        raise ValueError("路径包含非法空字节")
    if "\\" in text:
        raise ValueError("路径包含非法反斜杠")
    if not text.startswith("/"):
        raise ValueError("路径必须为绝对路径")
    if len(text) > 2 and text.startswith("/") and ":" in text.split("/")[1]:
        raise ValueError("路径包含非法盘符注入")
    segments: List[str] = []
    for segment in text.split("/"):
        if segment == "":
            continue
        if segment in (".", ".."):
            raise ValueError("路径不允许包含 . 或 .. 路径穿越")
        if any(ord(ch) < 32 for ch in segment):
            raise ValueError("路径包含非法控制字符")
        segments.append(segment)
    return "/" + "/".join(segments)


def _validate_model_constraints(model_cls: Any, value: Any) -> str:
    """兼容无 pydantic 环境：按模型字段 Field(ge/le/min_length...)/Literal 做严格校验。"""
    if value is None:
        return ""
    if not isinstance(value, dict):
        return f"{getattr(model_cls, '__name__', model_cls)} 必须为对象"
    annotations: Dict[str, Any] = {}
    for base in reversed(getattr(model_cls, "__mro__", [])):
        annotations.update(getattr(base, "__annotations__", {}) or {})
    for name in annotations:
        if name.startswith("_") or name == "model_config" or name not in value:
            continue
        raw_value = value.get(name)
        if raw_value is None:
            continue
        field_info = getattr(model_cls, name, None)
        kwargs = getattr(field_info, "kwargs", None)
        if not isinstance(kwargs, dict):
            kwargs = {}
        annotation = annotations.get(name)
        # Literal 校验（fallback shim 不做类型/枚举校验）
        literal_values = getattr(annotation, "__args__", None) if str(annotation).startswith("typing.Literal") else None
        if literal_values and raw_value not in literal_values:
            return f"{model_cls.__name__}.{name} 取值非法: {raw_value!r}"
        if isinstance(annotation, str) and annotation.startswith("Literal["):
            try:
                allowed_text = annotation[len("Literal["):-1]
                allowed = {
                    part.strip().strip("'\"")
                    for part in allowed_text.split(",")
                    if part.strip()
                }
                if allowed and str(raw_value) not in allowed:
                    return f"{model_cls.__name__}.{name} 取值非法: {raw_value!r}"
            except Exception:
                pass
        numeric_keys = ("ge", "le", "gt", "lt")
        if any(k in kwargs for k in numeric_keys):
            try:
                numeric = float(raw_value)
            except (TypeError, ValueError):
                return f"{model_cls.__name__}.{name} 必须为数字"
            if "ge" in kwargs and numeric < float(kwargs["ge"]):
                return f"{model_cls.__name__}.{name} 必须 >= {kwargs['ge']}"
            if "le" in kwargs and numeric > float(kwargs["le"]):
                return f"{model_cls.__name__}.{name} 必须 <= {kwargs['le']}"
            if "gt" in kwargs and numeric <= float(kwargs["gt"]):
                return f"{model_cls.__name__}.{name} 必须 > {kwargs['gt']}"
            if "lt" in kwargs and numeric >= float(kwargs["lt"]):
                return f"{model_cls.__name__}.{name} 必须 < {kwargs['lt']}"
        if isinstance(raw_value, (str, list, tuple, dict)):
            if "min_length" in kwargs and len(raw_value) < int(kwargs["min_length"]):
                return f"{model_cls.__name__}.{name} 长度不能小于 {kwargs['min_length']}"
            if "max_length" in kwargs and len(raw_value) > int(kwargs["max_length"]):
                return f"{model_cls.__name__}.{name} 长度不能大于 {kwargs['max_length']}"
    return ""


def _url_origin(url: str) -> Optional[Tuple[str, str, int]]:
    """归一化 URL 同源标识 ``(scheme, host, port)``。"""
    try:
        parsed = urlparse(str(url or "").strip())
    except Exception:
        return None
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not scheme or not host:
        return None
    try:
        port = parsed.port
    except Exception:
        port = None
    if port is None:
        port = 443 if scheme == "https" else 80 if scheme == "http" else 0
    return scheme, host, int(port)

try:  # 可选 APScheduler 依赖
    from apscheduler.triggers.cron import CronTrigger as _CronTrigger
except Exception:  # pragma: no cover - 无 APScheduler 时优雅降级
    _CronTrigger = None  # type: ignore[assignment]

try:  # 相对导入（作为插件包加载）
    from .core.logging import logger as _LOGGER
except ImportError:  # pragma: no cover - 兼容插件目录直接加入 sys.path
    from core.logging import logger as _LOGGER

_DEFAULT_FULL_CRON = "0 4 * * *"
_DEFAULT_INCREMENTAL_CRON = "*/30 * * * *"
_DEFAULT_CHECKIN_CRON = "10 8 * * *"
def _is_masked_secret(value: Any) -> bool:
    """判断前端回传的敏感字段是否为脱敏占位符。

    空值、``"***"``、``"******"`` 以及任何包含 ``"***"`` 的字符串（包括
    历史部分脱敏格式如 ``abcd***wxyz``、``UID=***xxxx``）均视为“未修改”，
    合并配置时必须保留原有真实凭据。
    """
    text = str(value if value is not None else "").strip()
    if not text:
        return True
    if text in {"***", "******"}:
        return True
    return "***" in text


def _restore_masked_placeholders(old_value: Any, new_value: Any) -> Any:
    """递归用旧配置真实值回填脱敏占位符，支持 dict 与 list（列表按索引对齐）。

    用于 ``mediawarp.overrides`` 等嵌套配置段：前端回传 ``GET /config`` 的脱敏结果
    时，避免 ``"***"`` 覆盖真实旧凭据。
    """
    if isinstance(new_value, dict):
        old_mapping = old_value if isinstance(old_value, dict) else {}
        restored: Dict[str, Any] = {}
        for key, item in new_value.items():
            old_item = old_mapping.get(key)
            if isinstance(item, str) and _is_masked_secret(item) and isinstance(old_item, str) and old_item:
                restored[key] = old_item
            else:
                restored[key] = _restore_masked_placeholders(old_item, item)
        return restored
    if isinstance(new_value, list):
        old_items = old_value if isinstance(old_value, list) else []
        restored_items: List[Any] = []
        for index, item in enumerate(new_value):
            old_item = old_items[index] if index < len(old_items) else None
            if isinstance(item, str) and _is_masked_secret(item) and isinstance(old_item, str) and old_item:
                restored_items.append(old_item)
            else:
                restored_items.append(_restore_masked_placeholders(old_item, item))
        return restored_items
    if isinstance(new_value, str) and _is_masked_secret(new_value) and isinstance(old_value, str) and old_value:
        return old_value
    return copy.deepcopy(new_value)


def _strip_unresolved_masked_values(value: Any) -> Any:
    """递归移除仍未解析的脱敏占位符，避免把 ``***`` 持久化进真实配置。"""
    if isinstance(value, dict):
        cleaned: Dict[str, Any] = {}
        for key, item in value.items():
            if isinstance(item, str) and _is_masked_secret(item):
                continue
            cleaned[key] = _strip_unresolved_masked_values(item)
        return cleaned
    if isinstance(value, list):
        out: List[Any] = []
        for item in value:
            if isinstance(item, str) and _is_masked_secret(item):
                continue
            out.append(_strip_unresolved_masked_values(item))
        return out
    return value


def _first_real_secret(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip() and not _is_masked_secret(value):
            return value
    return ""


def _field(obj: Any, name: str, default: Any = None) -> Any:
    """兼容字典与对象读取字段值。"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        value = obj.get(name, default)
    else:
        value = getattr(obj, name, default)
    return default if value is None else value


def _set_field(obj: Any, name: str, value: Any) -> None:
    """兼容字典与对象写入字段值。"""
    if isinstance(obj, dict):
        obj[name] = value
    else:
        setattr(obj, name, value)


def _coerce_model(value: Any, model_cls: Any) -> Any:
    """将字典或已有对象归一化为指定配置模型实例。"""
    if value is None:
        try:
            return model_cls()
        except Exception:
            return value
    if isinstance(value, model_cls):
        return value
    if isinstance(value, dict):
        try:
            return model_cls(**value)
        except Exception:
            try:
                return model_cls.model_validate(value)
            except Exception:
                return value
    return value


def _serialize_dataclass(obj: Any) -> Dict[str, Any]:
    """将 dataclass / 普通对象安全序列化为可 JSON 化的字典。"""
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return dict(obj)
    if dataclasses.is_dataclass(obj):
        try:
            return dataclasses.asdict(obj)
        except Exception:
            return {}
    result: Dict[str, Any] = {}
    for name in ("account_id", "provider", "name", "nickname", "vip", "space_used", "space_total", "uid"):
        if hasattr(obj, name):
            result[name] = getattr(obj, name)
    return result


class PanHub(_PluginBase):
    """PanHub 网盘影视中枢插件（MoviePilot v3 原生实现）。"""

    plugin_name = "PanHub 网盘影视中枢"
    plugin_desc = (
        "开源多网盘一体化插件：内置 115 网盘驱动，支持多账号管理、扫码/Cookie 登录、"
        "自动签到、STRM 全量与增量同步、302 直链网关、媒体库局部刷新与 MediaWarp 托管；"
        "Phase 2 新增跨源（PanSou/Telegram）资源搜索、115 转存、独立洗版订阅与豆瓣/TMDB 榜单订阅；"
        "Phase 3 新增多网盘安全级联同步删除（默认关闭、Dry-Run 预览、受保护根目录、同步抑制、冷却防循环、滑动窗口熔断与完整审计日志）。"
    )
    plugin_icon = "https://raw.githubusercontent.com/LQFHUB/PanHub/main/icons/panhub.png"
    plugin_version = "0.8.10"
    plugin_author = "LQFHUB"
    plugin_order = 30

    def __init__(self) -> None:
        """初始化插件运行态容器（不启动任何后台服务）。"""
        try:
            super().__init__()
        except Exception:
            pass
        self._config: PanHubConfig = PanHubConfig()
        self._raw_config: Dict[str, Any] = {}
        self._enabled: bool = False
        self._initialized: bool = False
        self._data_dir: Optional[str] = None
        self._store: Optional[AssetStore] = None
        self._registry: Optional[ProviderRegistry] = None
        self.provider_registry: Optional[ProviderRegistry] = None
        self._providers: Dict[Any, Any] = {}
        self._sessions: Dict[Tuple[str, str], AuthSession] = {}
        self._gateway: Optional[DirectLinkGateway] = None
        self._mediawarp: Optional[MediaWarpManager] = None
        self._media_refresh: Optional[MediaRefreshService] = None
        self._strm_sync: Optional[StrmSyncService] = None
        self._cascade_delete: Optional[CascadeDeleteService] = None
        self._fs_watcher: Optional[StrmFsWatcher] = None
        self._host_webhook_registered: bool = False
        self._host_subscribe_registered: bool = False
        self._host_subscribe_handler: Any = None
        self._host_subscribe_event_type: Any = None
        self._host_subscribe_manager: Any = None
        self._host_subscribe_sync: Optional[HostSubscribeSyncService] = None
        self._life_watcher: Optional[LifeEventWatcher] = None
        self._qr_manager: Optional[P115QRLoginManager] = None
        self._search_service: Optional[SearchService] = None
        self._transfer_service: Optional[TransferService] = None
        self._subscription_service: Optional[SubscriptionService] = None
        self._chart_service: Optional[ChartSubscriptionService] = None
        self._discover_service: Optional[DiscoverService] = None
        self._emby_library_labels = EmbyLibraryLabels()
        self._qr_context: Dict[str, Dict[str, Any]] = {}
        self._account_meta: Dict[str, Dict[str, Any]] = {}
        self._state_lock = threading.RLock()
        self._sync_state_lock = threading.RLock()
        self._persist_lock = threading.RLock()
        self._sync_current: Optional[Dict[str, Any]] = None
        self._sync_recent: List[Dict[str, Any]] = []
        self._sync_cancel_event = threading.Event()
        self._sync_worker: Optional[threading.Thread] = None
        self._media_refresh_recent: List[Dict[str, Any]] = []
        self._once_job_ids: List[str] = []
        self._scheduler_job_ids = [
            "PanHub_FullSync",
            "PanHub_IncrementalSync",
            "PanHub_DailyCheckin",
            "PanHub_SubscriptionRun",
            "PanHub_ChartSync",
        ]

    # ------------------------------------------------------------------
    # 生命周期与配置
    # ------------------------------------------------------------------
    def init_plugin(self, config: Optional[Dict[str, Any]] = None) -> None:
        """按宿主传入配置初始化插件全部服务与运行态资源。"""
        try:
            self.stop_service()
        except Exception:
            pass
        with self._state_lock:
            raw = dict(config) if isinstance(config, dict) else {}
            self._raw_config = copy.deepcopy(raw)
            self._config = self._parse_config(raw)
            self._enabled = bool(_field(self._config, "enabled", True))

            data_dir = self._resolve_data_dir()
            self._data_dir = str(data_dir)
            db_path = str(data_dir / "panhub.db")
            try:
                self._store = AssetStore(db_path)
                self._store.ensure_initialized()
            except Exception as exc:
                _LOGGER.warning("PanHub 资产库初始化失败，降级为内存模式: %s", exc)
                try:
                    self._store = AssetStore(":memory:")
                    self._store.ensure_initialized()
                except Exception:
                    self._store = None

            self._registry = ProviderRegistry()
            self.provider_registry = self._registry
            try:
                self._registry.register("p115", P115Provider, overwrite=True)
            except Exception as exc:
                _LOGGER.warning("PanHub 注册 115 驱动失败: %s", exc)
            self._providers = {}
            self._sessions = {}
            self._account_meta = {}

            gateway_cfg = _field(self._config, "gateway", None)
            secret = str(_field(gateway_cfg, "sign_secret", "") or "")
            if not secret and self._store is not None:
                try:
                    secret = str(self._store.get_kv("panhub", "gateway_sign_secret") or "")
                except Exception:
                    secret = ""
            self._gateway = DirectLinkGateway(
                gateway_cfg,
                registry=self._registry,
                providers=self._providers,
                session_resolver=self._resolve_session,
                account_validator=self._gateway_account_allowed,
                sign_secret=secret or None,
            )
            try:
                if not str(_field(gateway_cfg, "sign_secret", "") or ""):
                    _set_field(gateway_cfg, "sign_secret", self._gateway.sign_secret)
                if self._store is not None:
                    self._store.set_kv("panhub", "gateway_sign_secret", self._gateway.sign_secret)
            except Exception:
                pass

            self._media_refresh = MediaRefreshService(
                _field(self._config, "media_refresh", None),
                mediawarp_config=_field(self._config, "mediawarp", None),
                logger=_LOGGER,
            )
            self._mediawarp = MediaWarpManager(
                _field(self._config, "mediawarp", None),
                prefixes=collect_mediawarp_prefixes(self._config),
                data_dir=data_dir,
                logger=_LOGGER,
            )
            self._cascade_delete = CascadeDeleteService(
                self._config,
                store=self._store,
                registry=self._registry,
                providers=self._providers,
                session_resolver=self._resolve_session,
                notification=self._send_notification,
                logger=_LOGGER,
            )
            self._strm_sync = StrmSyncService(
                self._config,
                store=self._store,
                registry=self._registry,
                gateway=self._gateway,
                media_refresh=self._media_refresh,
                providers=self._providers,
                session_resolver=self._resolve_session,
                cascade_delete=self._cascade_delete,
                logger=_LOGGER,
            )
            self._cascade_delete.strm_sync = self._strm_sync
            self._qr_manager = P115QRLoginManager()
            self._qr_context = {}

            for account in list(_field(self._config, "accounts", []) or []):
                try:
                    self._ensure_session(account)
                except Exception:
                    continue

            self._life_watcher = LifeEventWatcher(
                _field(self._config, "life_events", None),
                strm_sync=self._strm_sync,
                accounts=list(_field(self._config, "accounts", []) or []),
                registry=self._registry,
                store=self._store,
                providers=self._providers,
                session_resolver=self._resolve_session,
                logger=_LOGGER,
            )
            self._search_service = SearchService(self._config)
            self._transfer_service = TransferService(
                self._config,
                self._store,
                self._registry,
                session_resolver=self._resolve_session,
                accounts_provider=lambda: list(_field(self._config, "accounts", []) or []),
                notification=self._send_notification,
                on_transfer_success=self._on_transfer_success,
            )
            self._subscription_service = SubscriptionService(
                self._config,
                self._store,
                self._search_service,
                self._transfer_service,
                notification=self._send_notification,
            )
            self._discover_service = DiscoverService(self._config)
            self._chart_service = ChartSubscriptionService(
                self._config,
                self._store,
                self._subscription_service,
                discover_service=self._discover_service,
                notification=self._send_notification,
            )
            self._host_subscribe_sync = HostSubscribeSyncService(
                self._config,
                self._store,
                self._subscription_service,
                logger=_LOGGER,
            )
            self._initialized = True
            _LOGGER.info(
                "PanHub 插件初始化完成: version=%s enabled=%s accounts=%d mappings=%d",
                getattr(self, "plugin_version", "") or "",
                self._enabled,
                len(list(_field(self._config, "accounts", []) or [])),
                len(list(_field(self._config, "strm_mappings", []) or [])),
            )

            if self._enabled and bool(_field(_field(self._config, "life_events", None), "enabled", True)):
                try:
                    self._life_watcher.start()
                except Exception as exc:
                    _LOGGER.warning("PanHub 生活事件监听启动失败: %s", exc)
            if self._enabled and bool(_field(_field(self._config, "mediawarp", None), "enabled", False)):
                try:
                    started = bool(self._mediawarp.start())
                    if not started:
                        _LOGGER.warning(
                            "PanHub MediaWarp 托管启动失败: %s",
                            self._mediawarp.last_error or "unknown",
                        )
                except Exception as exc:
                    _LOGGER.warning("PanHub MediaWarp 托管启动失败: %s", exc)
            cascade_cfg = _field(self._config, "cascade_delete", None)
            if (
                self._enabled
                and self._cascade_delete is not None
                and bool(_field(cascade_cfg, "enabled", False))
                and bool(_field(cascade_cfg, "watchdog_enabled", True))
            ):
                try:
                    self._fs_watcher = StrmFsWatcher(
                        self._config,
                        roots=self._cascade_delete.watch_roots(),
                        cascade_delete=self._cascade_delete,
                        logger=_LOGGER,
                    )
                    self._fs_watcher.start()
                except Exception as exc:
                    _LOGGER.warning("PanHub 级联删除文件监听启动失败: %s", exc)
            self._register_host_webhook_event()
            if self._enabled and resolve_auto_sync_host_subscribe(self._config, True):
                try:
                    self._register_host_subscribe_event()
                except Exception as exc:
                    _LOGGER.warning("PanHub 宿主订阅联动事件注册失败: %s", exc)

    def update_config(self, config: Dict[str, Any]) -> bool:
        """配置更新保存入口：持久化配置后按最新配置同步 MediaWarp 运行态。"""
        saved = True
        parent = getattr(super(), "update_config", None)
        if callable(parent):
            try:
                result = parent(config)
                if result is False:
                    saved = False
            except TypeError:
                try:
                    result = parent(config=config)
                    if result is False:
                        saved = False
                except Exception as exc:
                    _LOGGER.warning("PanHub 保存配置失败: %s", exc)
                    saved = False
            except Exception as exc:
                _LOGGER.warning("PanHub 保存配置失败: %s", exc)
                saved = False
        if saved and getattr(self, "_initialized", False):
            try:
                self._sync_mediawarp_runtime_config(config)
            except Exception as exc:
                _LOGGER.warning("PanHub MediaWarp 配置更新同步失败: %s", exc)
        return saved

    def _sync_mediawarp_runtime_config(self, config_data: Any) -> None:
        """按最新配置同步 MediaWarp 托管器字段，必要时重写 config.yaml 并重启。"""
        manager = getattr(self, "_mediawarp", None)
        if manager is None:
            return
        raw_mw: Any = None
        if isinstance(config_data, dict):
            raw_mw = config_data.get("mediawarp")
            if raw_mw is None and any(
                key in config_data
                for key in ("enabled", "managed", "binary_path", "config_dir", "listen_port", "overrides")
            ):
                raw_mw = config_data
        if raw_mw is None:
            return
        try:
            parsed = (
                MediaWarpConfig.model_validate(raw_mw)
                if hasattr(MediaWarpConfig, "model_validate")
                else MediaWarpConfig(**raw_mw)
            )
        except Exception as exc:
            _LOGGER.warning("PanHub MediaWarp 配置校验失败: %s", exc)
            return
        if hasattr(self._config, "mediawarp"):
            try:
                _set_field(self._config, "mediawarp", parsed)
            except Exception:
                pass
        manager.config = parsed
        manager.enabled = bool(_field(parsed, "enabled", False))
        manager.managed = bool(_field(parsed, "managed", True))
        manager.legacy_base_url = str(_field(parsed, "base_url", "") or "").strip().rstrip("/")
        configured_dir = str(_field(parsed, "config_dir", "") or "").strip()
        if configured_dir:
            manager.config_dir = configured_dir
            manager._config_dir_auto = False
        elif getattr(manager, "_config_dir_auto", False) or not manager.config_dir:
            manager.config_dir = str(manager.default_config_dir())
            manager._config_dir_auto = True
        configured_binary = str(_field(parsed, "binary_path", "") or "").strip()
        if configured_binary:
            manager.binary_path = configured_binary
            manager._binary_configured = True
            manager._binary_auto = False
        elif getattr(manager, "_binary_configured", False):
            manager.binary_path = ""
            manager._binary_configured = False
            manager._binary_auto = True
        if not manager.binary_path:
            manager.ensure_binary_path()
        manager.overrides = dict(_field(parsed, "overrides", {}) or {})
        prefixes = collect_mediawarp_prefixes(self._config)
        manager.prefixes = prefixes
        renderer = getattr(manager, "renderer", None)
        if renderer is not None:
            renderer.config = parsed
            if hasattr(renderer, "prefixes"):
                renderer.prefixes = prefixes
        if not manager.enabled:
            manager.stop()
            return
        result = manager.apply_config(write_file=True)
        if result.get("error"):
            _LOGGER.warning("PanHub MediaWarp 配置写入失败: %s", result.get("error"))
            return
        if result.get("restarted"):
            return
        if not manager._process_alive(manager._process):
            if not manager.start():
                _LOGGER.warning(
                    "PanHub MediaWarp 托管启动失败: %s",
                    manager.last_error or "unknown",
                )

    def get_state(self) -> bool:
        """返回插件当前启用状态。"""
        return bool(self._enabled)

    def stop_service(self) -> None:
        """优雅停止全部后台任务、释放驱动与数据库连接并移除定时任务。"""
        try:
            self._sync_cancel_event.set()
        except Exception:
            pass
        watcher = getattr(self, "_life_watcher", None)
        if watcher is not None:
            try:
                watcher.stop()
            except Exception:
                pass
        fs_watcher = getattr(self, "_fs_watcher", None)
        if fs_watcher is not None:
            try:
                fs_watcher.stop()
            except Exception:
                pass
        cascade_service = getattr(self, "_cascade_delete", None)
        if cascade_service is not None:
            try:
                cascade_service.stop()
            except Exception:
                pass
        try:
            self._unregister_host_webhook_event()
        except Exception:
            pass
        try:
            self._unregister_host_subscribe_event()
        except Exception:
            pass
        refresh = getattr(self, "_media_refresh", None)
        if refresh is not None:
            try:
                refresh.stop(timeout=1.0)
            except Exception:
                pass
        mediawarp = getattr(self, "_mediawarp", None)
        if mediawarp is not None:
            try:
                mediawarp.stop()
            except Exception:
                pass
        qr_manager = getattr(self, "_qr_manager", None)
        if qr_manager is not None:
            try:
                qr_manager.clear()
            except Exception:
                pass
        registry = getattr(self, "_registry", None)
        if registry is not None:
            try:
                registry.close_all()
            except Exception:
                pass
        store = getattr(self, "_store", None)
        if store is not None:
            try:
                store.close()
            except Exception:
                pass
        self._cleanup_scheduler_jobs()
        self._life_watcher = None
        self._fs_watcher = None
        self._cascade_delete = None
        self._media_refresh = None
        self._mediawarp = None
        self._gateway = None
        self._strm_sync = None
        self._search_service = None
        self._transfer_service = None
        self._subscription_service = None
        self._chart_service = None
        self._host_subscribe_sync = None
        self._registry = None
        self.provider_registry = None
        self._store = None
        self._sessions = {}
        self._providers = {}
        self._initialized = False

    def _cleanup_scheduler_jobs(self) -> None:
        """尽力移除宿主调度器中的 PanHub 定时与一次性任务（失败不影响卸载）。"""
        for job_id in list(self._once_job_ids):
            try:
                from app.sdk import scheduler as sdk_scheduler  # type: ignore

                remover = getattr(sdk_scheduler, "remove_plugin_once_job", None)
                if callable(remover):
                    remover(job_id)
            except Exception:
                pass
        self._once_job_ids = []
        try:
            from app.core.scheduler import scheduler as host_scheduler  # type: ignore

            for job_id in list(self._scheduler_job_ids):
                try:
                    if hasattr(host_scheduler, "get_job") and host_scheduler.get_job(job_id) is None:
                        continue
                    if hasattr(host_scheduler, "remove_job"):
                        host_scheduler.remove_job(job_id)
                except Exception:
                    continue
        except Exception:
            pass

    def _parse_config(self, raw: Dict[str, Any]) -> PanHubConfig:
        """解析配置字典：按 section/条目容错，单个字段校验失败仅回退对应 section。

        避免一个越界字段导致 ``accounts`` / ``strm_mappings`` / ``gateway`` 等
        整包被默认空配置覆盖。
        """
        data = dict(raw or {}) if isinstance(raw, dict) else {}
        cfg = PanHubConfig()
        raw_enabled = data.get("enabled", True)
        if isinstance(raw_enabled, str):
            cfg.enabled = raw_enabled.strip().lower() not in {"0", "false", "no", "off", ""}
        else:
            cfg.enabled = bool(raw_enabled)
        cfg.auto_sync_host_subscribe = resolve_auto_sync_host_subscribe(data, True)

        def validate_model(model_cls: Any, value: Any, name: str) -> Any:
            if value is None:
                return model_cls()
            try:
                if hasattr(model_cls, "model_validate"):
                    validated = model_cls.model_validate(value)
                else:
                    validated = model_cls(**value)
            except Exception as exc:
                _LOGGER.warning(
                    "PanHub 配置段 %s 校验失败，仅该段回退默认值: %s", name, exc
                )
                return model_cls()
            constraint_error = _validate_model_constraints(model_cls, value)
            if constraint_error:
                _LOGGER.warning(
                    "PanHub 配置段 %s 校验失败，仅该段回退默认值: %s",
                    name, constraint_error,
                )
                return model_cls()
            return validated

        accounts: List[Any] = []
        raw_accounts = data.get("accounts")
        if isinstance(raw_accounts, list):
            for item in raw_accounts:
                try:
                    account = (
                        AccountConfig.model_validate(item)
                        if hasattr(AccountConfig, "model_validate")
                        else AccountConfig(**(item or {}))
                    )
                except Exception as exc:
                    _LOGGER.warning("PanHub 账号配置校验失败，已跳过该账号: %s", exc)
                    continue
                account_error = _validate_model_constraints(AccountConfig, item)
                if account_error:
                    _LOGGER.warning("PanHub 账号配置校验失败，已跳过该账号: %s", account_error)
                    continue
                if isinstance(account, dict) or hasattr(account, "auth"):
                    _set_field(account, "auth", _coerce_model(_field(account, "auth", None), AuthConfig))
                    _set_field(account, "checkin", _coerce_model(_field(account, "checkin", None), CheckinScheduleConfig))
                accounts.append(account)
        elif raw_accounts is not None:
            _LOGGER.warning("PanHub accounts 配置格式非法，已回退为空列表")
        cfg.accounts = accounts

        mappings: List[Any] = []
        raw_mappings = data.get("strm_mappings")
        if isinstance(raw_mappings, list):
            for item in raw_mappings:
                try:
                    mappings.append(
                        StrmMappingConfig.model_validate(item)
                        if hasattr(StrmMappingConfig, "model_validate")
                        else StrmMappingConfig(**(item or {}))
                    )
                except Exception as exc:
                    _LOGGER.warning("PanHub strm_mappings 条目校验失败，已跳过: %s", exc)
                    continue
        elif raw_mappings is not None:
            _LOGGER.warning("PanHub strm_mappings 配置格式非法，已回退为空列表")
        cfg.strm_mappings = mappings

        cfg.sync = validate_model(SyncConfig, data.get("sync"), "sync")
        if hasattr(cfg.sync, "retry"):
            _set_field(cfg.sync, "retry", _coerce_model(_field(cfg.sync, "retry", None), RetryConfig))
        for name, model_cls in (
            ("life_events", LifeEventConfig),
            ("gateway", GatewayConfig),
            ("mediawarp", MediaWarpConfig),
            ("media_refresh", MediaRefreshConfig),
            ("cascade_delete", CascadeDeleteConfig),
            ("search", SearchConfig),
            ("transfer", TransferConfig),
            ("subscriptions", SubscriptionsConfig),
            ("charts", ChartsConfig),
            ("notify", NotifyConfig),
        ):
            setattr(cfg, name, validate_model(model_cls, data.get(name), name))
        return cfg

    def _validate_config_dict(self, data: Dict[str, Any]) -> str:
        """严格校验完整配置字典；返回空串表示合法，否则返回错误描述。"""
        raw = dict(data or {}) if isinstance(data, dict) else {}
        try:
            if hasattr(PanHubConfig, "model_validate"):
                PanHubConfig.model_validate(raw)
            else:
                PanHubConfig(**raw)
        except Exception as exc:
            return str(exc)
        section_models = (
            ("sync", SyncConfig),
            ("life_events", LifeEventConfig),
            ("gateway", GatewayConfig),
            ("mediawarp", MediaWarpConfig),
            ("media_refresh", MediaRefreshConfig),
            ("cascade_delete", CascadeDeleteConfig),
            ("search", SearchConfig),
            ("transfer", TransferConfig),
            ("subscriptions", SubscriptionsConfig),
            ("charts", ChartsConfig),
            ("notify", NotifyConfig),
        )
        for section_name, model_cls in section_models:
            section_value = raw.get(section_name)
            if section_value is None:
                continue
            error = _validate_model_constraints(model_cls, section_value)
            if error:
                return error
        cascade_raw = raw.get("cascade_delete")
        if cascade_raw is not None:
            hardlink_roots = (
                cascade_raw.get("hardlink_roots")
                if isinstance(cascade_raw, dict)
                else getattr(cascade_raw, "hardlink_roots", None)
            )
            if isinstance(hardlink_roots, (list, tuple, set)):
                for item in hardlink_roots:
                    text = str(item or "").strip()
                    if not text:
                        continue
                    is_root = text == "/"
                    if not is_root:
                        try:
                            is_root = str(Path(text).expanduser().resolve(strict=False)) == "/"
                        except Exception:
                            is_root = False
                    if is_root:
                        return "cascade_delete.hardlink_roots 不允许包含根目录 /"
        for account in raw.get("accounts") or []:
            error = _validate_model_constraints(AccountConfig, account)
            if error:
                return error
        return ""

    def _resolve_data_dir(self) -> Path:
        """确定插件数据目录：环境变量 > 宿主 get_data_path() > 本地通用回退目录。"""
        override = str(os.environ.get("PANHUB_DATA_DIR", "") or "").strip()
        if override:
            return Path(override).expanduser()
        raw: Any = None
        getter = getattr(self, "get_data_path", None)
        if callable(getter):
            try:
                raw = getter()
            except Exception:
                raw = None
        if raw:
            return Path(str(raw)).expanduser()
        return Path.cwd() / "data" / "plugins" / self.__class__.__name__

    def _default_config_dict(self) -> Dict[str, Any]:
        """返回 Vue 联邦配置页使用的默认配置字典（不含任何敏感值）。"""
        try:
            data = PanHubConfig().model_dump()
        except Exception:
            data = {}
        data = copy.deepcopy(data or {})
        data.setdefault("enabled", True)
        data.setdefault("auto_sync_host_subscribe", True)
        data.setdefault("accounts", [])
        data.setdefault("strm_mappings", [])
        data.setdefault("sync", {})
        data["sync"].setdefault("cron", _DEFAULT_FULL_CRON)
        if not str(data["sync"].get("incremental_cron") or "").strip():
            data["sync"]["incremental_cron"] = _DEFAULT_INCREMENTAL_CRON
        data.setdefault("gateway", {})
        data["gateway"].setdefault("sign_enabled", True)
        data.setdefault("media_refresh", {})
        data["media_refresh"].setdefault("path_prefix_map", "")
        data.setdefault("cascade_delete", {})
        data.setdefault("search", {})
        data.setdefault("transfer", {})
        data.setdefault("subscriptions", {})
        charts = data.setdefault("charts", {})
        if isinstance(charts, dict):
            for legacy_key in ("tmdb_api_key", "tmdb_bearer_token", "tmdb_token"):
                charts.pop(legacy_key, None)
        data.setdefault("notify", {})
        return data

    def _dump_config(self) -> Dict[str, Any]:
        """导出包含敏感值的完整配置（合并前端扩展字段以便持久化）。"""
        try:
            data = self._config.model_dump()
        except Exception:
            data = self._default_config_dict()
        data = copy.deepcopy(data or {})

        def merge_extra(target: Dict[str, Any], source: Dict[str, Any]) -> None:
            """递归补齐模型未声明但前端使用的扩展字段。"""
            for key, value in (source or {}).items():
                if key not in target:
                    target[key] = copy.deepcopy(value)
                elif isinstance(target.get(key), dict) and isinstance(value, dict):
                    merge_extra(target[key], value)

        merge_extra(data, self._raw_config or {})
        return data

    def _public_config(self) -> Dict[str, Any]:
        """返回严格脱敏后的配置字典，供配置读取 API 使用。"""
        try:
            return self._config.public_dict()
        except Exception:
            _LOGGER.warning("PanHub 配置脱敏失败，回退默认安全配置", exc_info=True)
            # 异常回退绝不返回含明文凭据的 dump，仅返回默认安全配置
            return self._default_config_dict()

    def _merge_incoming_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """合并前端保存配置，保留未重新填写的已有敏感凭据。"""
        old_config = self._dump_config()
        submitted = copy.deepcopy(payload or {})
        data = {**old_config, **submitted}
        # 精简表单或 API 客户端可只提交可编辑字段。列表、请求头等仍按整项替换，
        # 避免用户明确清空的配置在合并后重新出现。
        for name in ("sync", "life_events", "media_refresh", "search", "transfer", "subscriptions", "charts", "notify"):
            incoming = submitted.get(name)
            previous = old_config.get(name)
            if isinstance(incoming, dict) and isinstance(previous, dict):
                data[name] = {**previous, **incoming}
                if name == "sync" and isinstance(incoming.get("retry"), dict) and isinstance(previous.get("retry"), dict):
                    data[name]["retry"] = {**previous["retry"], **incoming["retry"]}
        existing_accounts = {
            str(_field(acc, "id", "")): acc
            for acc in list(_field(self._config, "accounts", []) or [])
            if str(_field(acc, "id", ""))
        }
        for account in list(data.get("accounts") or []):
            if not isinstance(account, dict):
                continue
            account_id = str(account.get("id") or "")
            old = existing_accounts.get(account_id)
            if old is None:
                continue
            old_auth = _field(old, "auth", None)
            old_cookie = str(_field(old_auth, "cookie", "") or "")
            old_ua = str(_field(old_auth, "user_agent", "") or "")
            auth = account.get("auth")
            if not isinstance(auth, dict):
                auth = {}
                account["auth"] = auth
            cookie_value = str(auth.get("cookie") or "")
            if _is_masked_secret(cookie_value) and old_cookie:
                auth["cookie"] = old_cookie
            if not str(auth.get("user_agent") or "") and old_ua:
                auth["user_agent"] = old_ua

        old_gateway = _field(self._config, "gateway", None)
        old_secret = str(_field(old_gateway, "sign_secret", "") or "")
        gateway = data.get("gateway")
        if isinstance(gateway, dict):
            if _is_masked_secret(gateway.get("sign_secret")) and old_secret:
                gateway["sign_secret"] = old_secret
        elif old_secret:
            data["gateway"] = {"sign_secret": old_secret}

        old_refresh = _field(self._config, "media_refresh", None)
        old_api_key = str(_field(old_refresh, "api_key", "") or "")
        refresh = data.get("media_refresh")
        if isinstance(refresh, dict):
            if _is_masked_secret(refresh.get("api_key")) and old_api_key:
                refresh["api_key"] = old_api_key
        elif old_api_key:
            data["media_refresh"] = {"api_key": old_api_key}

        # Phase 2 配置段与敏感键脱敏防覆盖
        header_secret_tokens = (
            "authorization", "cookie", "token", "secret", "api-key",
            "apikey", "password", "key",
        )

        def section_dict(name: str) -> Dict[str, Any]:
            obj = _field(self._config, name, None)
            if hasattr(obj, "model_dump"):
                try:
                    return copy.deepcopy(dict(obj.model_dump()))
                except Exception:
                    return {}
            if isinstance(obj, dict):
                return copy.deepcopy(obj)
            return {}

        def keep_secret(section_name: str, payload: Dict[str, Any], key: str) -> None:
            old_value = str(section_dict(section_name).get(key) or "")
            new_raw = payload.get(key)
            new_text = str(new_raw if new_raw is not None else "").strip()
            if (new_raw is None or _is_masked_secret(new_text)) and old_value:
                payload[key] = old_value
            elif new_raw is not None and _is_masked_secret(new_text):
                payload[key] = ""

        for section_name in ("search", "transfer", "subscriptions", "charts", "notify", "cascade_delete"):
            old_section = section_dict(section_name)
            incoming = data.get(section_name)
            if not isinstance(incoming, dict):
                data[section_name] = old_section
                continue
            if section_name == "cascade_delete":
                keep_secret("cascade_delete", incoming, "webhook_secret")
            elif section_name == "search":
                keep_secret("search", incoming, "pansou_password")
                keep_secret("search", incoming, "pansou_token")
                old_headers_raw = old_section.get("pansou_headers")
                old_headers = old_headers_raw if isinstance(old_headers_raw, dict) else {}
                new_headers_raw = incoming.get("pansou_headers")
                if new_headers_raw is None:
                    incoming["pansou_headers"] = copy.deepcopy(old_headers)
                elif isinstance(new_headers_raw, dict):
                    merged_headers: Dict[str, Any] = {}
                    old_lookup = {str(k).lower(): (k, v) for k, v in old_headers.items()}
                    for hk, hv in new_headers_raw.items():
                        lowered = str(hk).lower()
                        sensitive_header = any(tok in lowered for tok in header_secret_tokens)
                        if sensitive_header:
                            old_key, old_hv = old_lookup.get(lowered, (None, None))
                            if _is_masked_secret(hv) and old_hv not in (None, ""):
                                merged_headers[str(hk)] = old_hv
                            elif _is_masked_secret(hv):
                                merged_headers[str(hk)] = ""
                            else:
                                merged_headers[str(hk)] = hv
                        else:
                            merged_headers[str(hk)] = hv
                    incoming["pansou_headers"] = merged_headers
                else:
                    incoming["pansou_headers"] = copy.deepcopy(old_headers)
            elif section_name == "charts":
                keep_secret("charts", incoming, "tmdb_api_key")
                keep_secret("charts", incoming, "tmdb_bearer_token")
                keep_secret("charts", incoming, "tmdb_token")
                keep_secret("charts", incoming, "douban_frodo_api_key")
            elif section_name == "notify":
                keep_secret("notify", incoming, "webhook_token")
            data[section_name] = incoming

        old_mediawarp = section_dict("mediawarp")
        incoming_mw = data.get("mediawarp")
        if not isinstance(incoming_mw, dict):
            data["mediawarp"] = old_mediawarp
        else:
            keep_secret("mediawarp", incoming_mw, "emby_api_key")
            for legacy_key in ("base_url",):
                if legacy_key not in incoming_mw and legacy_key in old_mediawarp:
                    incoming_mw[legacy_key] = old_mediawarp[legacy_key]
            old_overrides = old_mediawarp.get("overrides")
            if isinstance(old_overrides, dict):
                new_overrides = incoming_mw.get("overrides")
                if not isinstance(new_overrides, dict):
                    incoming_mw["overrides"] = copy.deepcopy(old_overrides)
                else:
                    incoming_mw["overrides"] = _restore_masked_placeholders(old_overrides, new_overrides)
            data["mediawarp"] = incoming_mw
        return data

    def _persist_config(self) -> None:
        """将当前完整配置写回宿主配置存储（无宿主能力时写入兼容基类内存态）。"""
        with self._persist_lock:
            data = self._dump_config()
            updater = getattr(self, "update_config", None)
            if callable(updater):
                try:
                    result = updater(data)
                    if result is not False:
                        return
                except TypeError:
                    try:
                        updater(config=data)
                        return
                    except Exception:
                        pass
                except Exception:
                    pass
            try:
                self.save_data("config", data)
            except Exception:
                pass

    def _send_notification(self, title: str, text: str, mtype: Optional[str] = None) -> None:
        """统一通知出口：优先宿主 post_message，缺失时回退 Webhook；异常仅记日志。"""
        try:
            if not bool(_field(_field(self._config, "notify", None), "enabled", True)):
                return
            notify_cfg = _field(self._config, "notify", None)
            message_type = str(
                mtype or _field(notify_cfg, "mtype", "Plugin") or "Plugin"
            )
            poster = getattr(self, "post_message", None)
            if callable(poster):
                try:
                    poster(title=title, text=text, mtype=message_type)
                    return
                except TypeError:
                    try:
                        poster(title, text, message_type)
                        return
                    except Exception:
                        _LOGGER.debug("PanHub 宿主通知失败", exc_info=True)
                except Exception:
                    _LOGGER.debug("PanHub 宿主通知失败", exc_info=True)
            webhook_url = str(_field(notify_cfg, "webhook_url", "") or "").strip()
            if not webhook_url:
                return
            try:
                webhook_url = validate_http_url(webhook_url)
            except ValueError as exc:
                _LOGGER.warning("PanHub Webhook 地址不安全，已拒绝发送通知: %s", exc)
                return
            payload = {
                "title": str(title or ""),
                "text": str(text or ""),
                "message": str(text or ""),
                "mtype": message_type,
                "source": "panhub",
                "timestamp": int(time.time()),
            }
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers = {"Content-Type": "application/json", "User-Agent": "PanHub/0.3.0"}
            token = str(_field(notify_cfg, "webhook_token", "") or "").strip()
            if token:
                headers["Authorization"] = f"Bearer {token}"
            if httpx is not None:
                with httpx.Client(follow_redirects=False, timeout=5.0) as client:
                    client.post(webhook_url, content=body, headers=headers)
            else:  # pragma: no cover - 无 httpx 时使用无重定向 opener
                request = urllib.request.Request(
                    webhook_url, data=body, headers=headers, method="POST"
                )
                opener = urllib.request.build_opener(_NoRedirectHandler())
                with opener.open(request, timeout=5) as response:
                    response.read()
        except Exception:
            _LOGGER.warning("PanHub 通知发送失败", exc_info=True)

    def _on_transfer_success(self, account_id: str, provider: str = "p115", target_path: str = "") -> None:
        """转存成功后异步定向扫描目标目录生成 STRM（不阻塞转存接口响应）。"""
        try:
            transfer_cfg = _field(self._config, "transfer", None)
            if not bool(_field(transfer_cfg, "auto_strm_sync", True)):
                return
            service = getattr(self, "_strm_sync", None)
            account_text = str(account_id or "").strip()
            if service is None or not account_text:
                return
            provider_id = str(provider or "p115").strip() or "p115"
            target_path_text = str(target_path or "").strip()

            def _scan_target_directory() -> None:
                try:
                    sync_directory = getattr(service, "sync_directory", None)
                    if callable(sync_directory):
                        summary = sync_directory(
                            provider_id,
                            account_text,
                            target_path_text,
                            notify=True,
                        )
                        _LOGGER.info(
                            "PanHub 转存后定向 STRM 同步完成: account=%s provider=%s target=%s status=%s total=%s created=%s updated=%s skipped=%s failed=%s",
                            account_text,
                            provider_id,
                            target_path_text or "/",
                            summary.get("status") if isinstance(summary, dict) else "-",
                            summary.get("total", 0) if isinstance(summary, dict) else 0,
                            summary.get("created", 0) if isinstance(summary, dict) else 0,
                            summary.get("updated", 0) if isinstance(summary, dict) else 0,
                            summary.get("skipped", 0) if isinstance(summary, dict) else 0,
                            summary.get("failed", 0) if isinstance(summary, dict) else 0,
                        )
                    else:
                        service.sync_incremental(account_ids=[account_text], force=False)
                except Exception:
                    _LOGGER.warning("PanHub 转存后定向 STRM 同步失败", exc_info=True)

            worker = threading.Thread(
                target=_scan_target_directory,
                name="panhub-transfer-strm",
                daemon=True,
            )
            self._transfer_strm_worker = worker
            worker.start()
        except Exception:
            _LOGGER.warning("PanHub 转存后触发 STRM 同步失败", exc_info=True)

    # ------------------------------------------------------------------
    # 账号、驱动与会话运行时
    # ------------------------------------------------------------------
    def _find_account(self, account_id: str) -> Any:
        """按账号 ID 查找账号配置对象。"""
        target = str(account_id or "")
        if not target:
            return None
        for account in list(_field(self._config, "accounts", []) or []):
            if str(_field(account, "id", "")) == target:
                return account
        return None

    def _get_provider(self, provider_id: str, account_id: str, account: Any = None) -> Any:
        """解析或创建账号级网盘驱动运行时实例。"""
        registry = getattr(self, "_registry", None)
        if registry is None:
            return None
        kwargs: Dict[str, Any] = {}
        if account is not None:
            auth = _field(account, "auth", None)
            cookie = str(_field(auth, "cookie", "") or "")
            user_agent = str(_field(auth, "user_agent", "") or "")
            if cookie:
                kwargs["cookie"] = cookie
            if user_agent:
                kwargs["user_agent"] = user_agent
            if self._store is not None:
                kwargs["store"] = self._store
        try:
            return registry.get_instance(str(provider_id or "p115"), str(account_id), **kwargs)
        except Exception as exc:
            _LOGGER.debug("PanHub 获取驱动实例失败: %s", exc)
            return None

    def _refresh_life_watcher_accounts(self) -> None:
        """账号新增/导入/删除后热更新 LifeEventWatcher 监听账号列表。"""
        watcher = getattr(self, "_life_watcher", None)
        if watcher is None:
            return
        accounts = list(_field(self._config, "accounts", []) or [])
        updater = getattr(watcher, "update_accounts", None)
        if not callable(updater):
            updater = getattr(watcher, "refresh_accounts", None)
        if callable(updater):
            try:
                updater(accounts)
            except Exception as exc:
                _LOGGER.warning("刷新生活事件监听账号失败: %s", exc)

    def _rebuild_provider(self, account: Any) -> Any:
        """重建指定账号的驱动运行时实例与会话缓存。"""
        account_id = str(_field(account, "id", "") or "")
        provider_id = str(_field(account, "provider", "p115") or "p115")
        registry = getattr(self, "_registry", None)
        if registry is not None and account_id:
            try:
                registry.pop_instance(provider_id, account_id)
            except Exception:
                pass
        self._sessions.pop((provider_id, account_id), None)
        return self._ensure_session(account)

    def _ensure_session(self, account: Any) -> Optional[AuthSession]:
        """为账号构建并缓存认证会话，同时登记到 302 直链网关。"""
        account_id = str(_field(account, "id", "") or "")
        provider_id = str(_field(account, "provider", "p115") or "p115")
        if not account_id:
            return None
        auth = _field(account, "auth", None)
        cookie = str(_field(auth, "cookie", "") or "")
        user_agent = str(_field(auth, "user_agent", "") or "")
        provider = self._get_provider(provider_id, account_id, account)
        credential = AuthCredential(
            provider=provider_id,
            account_id=account_id,
            cookie=cookie or None,
            extra={"user_agent": user_agent} if user_agent else {},
        )
        session: Optional[AuthSession] = None
        validator = getattr(provider, "validate_auth", None)
        if callable(validator):
            try:
                session = validator(credential)
            except Exception:
                session = None
        if session is None:
            session = AuthSession(
                provider=provider_id,
                account_id=account_id,
                authenticated=bool(cookie),
                credential=credential if cookie else None,
            )
        self._sessions[(provider_id, account_id)] = session
        gateway = getattr(self, "_gateway", None)
        if gateway is not None:
            try:
                gateway.register_session(provider_id, account_id, session)
            except Exception:
                pass
        return session

    def _gateway_account_allowed(self, provider_id: str, account_id: str) -> bool:
        """校验账号存在于当前配置且已启用，供 302 网关拒绝未知/已删除账号。"""
        account = self._find_account(str(account_id or ""))
        if account is None:
            return False
        if not bool(_field(account, "enabled", True)):
            return False
        account_provider = str(_field(account, "provider", "p115") or "p115")
        return account_provider == str(provider_id or "p115")

    def _resolve_session(self, provider_id: str, account_id: str) -> Optional[AuthSession]:
        """供网关与后台服务解析账号会话的回调函数（未知/禁用账号返回 None）。"""
        key = (str(provider_id or "p115"), str(account_id or ""))
        account = self._find_account(key[1])
        if account is None or not bool(_field(account, "enabled", True)):
            self._sessions.pop(key, None)
            return None
        account_provider = str(_field(account, "provider", "p115") or "p115")
        if account_provider != key[0]:
            return None
        if key in self._sessions:
            return self._sessions[key]
        return self._ensure_session(account)

    def _provider_supports(self, provider_id: str, capability: str) -> bool:
        """通过 ProviderRegistry 能力声明检查驱动是否支持指定能力。"""
        target = str(provider_id or "").strip()
        if not target:
            return False
        registry = getattr(self, "_registry", None)
        if registry is not None:
            getter = getattr(registry, "get_capabilities", None)
            if callable(getter):
                try:
                    caps = getter(target)
                except Exception:
                    caps = None
                if isinstance(caps, dict) and capability in caps:
                    return bool(caps.get(capability))
            getter = getattr(registry, "get", None)
            if callable(getter):
                try:
                    cls = getter(target)
                except Exception:
                    cls = None
                caps_attr = getattr(cls, "capabilities", None) if cls is not None else None
                if callable(caps_attr):
                    try:
                        caps_obj = caps_attr()
                        value = getattr(caps_obj, capability, None)
                        if value is not None:
                            return bool(value)
                    except Exception:
                        pass
                if cls is not None and capability in ("checkin", "list_dir"):
                    # 已注册但无法读取能力声明时按已注册驱动处理
                    return True
        return target == "p115" and capability in ("checkin", "list_dir")

    def _get_provider_status(self, account: Any) -> Tuple[Any, Optional[AuthSession]]:
        """同时返回账号驱动实例与认证会话。"""
        account_id = str(_field(account, "id", "") or "")
        provider_id = str(_field(account, "provider", "p115") or "p115")
        provider = self._get_provider(provider_id, account_id, account)
        session = self._sessions.get((provider_id, account_id)) or self._ensure_session(account)
        return provider, session

    def _account_meta_load(self, account_id: str) -> Dict[str, Any]:
        """读取账号运行态元信息（认证状态、空间信息、最近签到等）。"""
        target = str(account_id or "")
        cached = self._account_meta.get(target)
        if isinstance(cached, dict):
            return dict(cached)
        data: Dict[str, Any] = {}
        if self._store is not None:
            try:
                stored = self._store.get_kv("panhub_account", target)
                if isinstance(stored, dict):
                    data = dict(stored)
            except Exception:
                data = {}
        if data:
            self._account_meta[target] = dict(data)
        return data

    def _account_meta_save(self, account_id: str, **fields: Any) -> Dict[str, Any]:
        """合并并持久化账号运行态元信息。"""
        target = str(account_id or "")
        data = self._account_meta_load(target)
        data.update(fields)
        data["updated_at"] = int(time.time())
        self._account_meta[target] = dict(data)
        if self._store is not None:
            try:
                self._store.set_kv("panhub_account", target, data)
            except Exception:
                pass
        return data

    def _account_to_public(self, account: Any) -> Dict[str, Any]:
        """将账号配置与运行态信息转换为严格脱敏的公开字典。"""
        account_id = str(_field(account, "id", "") or "")
        provider_id = str(_field(account, "provider", "p115") or "p115")
        auth = _field(account, "auth", None)
        cookie = str(_field(auth, "cookie", "") or "")
        user_agent = str(_field(auth, "user_agent", "") or "")
        meta = self._account_meta_load(account_id)
        auth_status = str(meta.get("auth_status") or "")
        auth_error = str(meta.get("auth_error") or "") or None
        if not auth_status:
            if not cookie:
                auth_status = "unknown"
            else:
                ok, _fields_map, _error = validate_cookie(cookie)
                auth_status = "valid" if ok else "error"
                if not ok:
                    auth_error = _error or None
        info_raw = meta.get("info") if isinstance(meta.get("info"), dict) else {}
        info = {
            "nickname": str(info_raw.get("nickname") or ""),
            "vip": bool(info_raw.get("vip", False)),
            "space_used": info_raw.get("space_used"),
            "space_total": info_raw.get("space_total"),
            "uid": info_raw.get("uid"),
        }
        checkin = _field(account, "checkin", None)
        return {
            "id": account_id,
            "provider": provider_id,
            "name": str(_field(account, "name", "") or ""),
            "enabled": bool(_field(account, "enabled", True)),
            "auth": {
                "type": "cookie",
                "configured": bool(cookie),
                "cookie_masked": mask_cookie(cookie) if cookie else "",
                "has_user_agent": bool(user_agent),
            },
            "auth_status": auth_status,
            "auth_error": auth_error,
            "last_check_at": meta.get("last_check_at"),
            "info": info,
            "checkin": {
                "enabled": bool(_field(checkin, "enabled", True)),
                "cron": str(_field(checkin, "cron", _DEFAULT_CHECKIN_CRON) or _DEFAULT_CHECKIN_CRON),
            },
            "last_checkin": meta.get("last_checkin"),
        }

    @staticmethod
    def _run_with_timeout(func: Any, *args: Any, timeout: float = 3.0, **kwargs: Any) -> Tuple[bool, Any]:
        """在线程中执行可能阻塞的外部调用，超时或异常时返回失败结果。"""
        holder: Dict[str, Any] = {}

        def runner() -> None:
            """后台线程执行体：捕获返回值与异常。"""
            try:
                holder["result"] = func(*args, **kwargs)
            except Exception as exc:
                holder["error"] = exc

        thread = threading.Thread(target=runner, name="panhub-ext-call", daemon=True)
        thread.start()
        thread.join(timeout=max(0.1, float(timeout)))
        if thread.is_alive():
            return False, "外部请求超时"
        if "error" in holder:
            error = holder["error"]
            return False, f"{type(error).__name__}: {error}"
        return True, holder.get("result")

    @staticmethod
    def _ok(data: Any = None, msg: str = "ok") -> Dict[str, Any]:
        """构造统一成功响应（``code=0``）。"""
        return {"code": 0, "msg": str(msg), "data": {} if data is None else data}

    @staticmethod
    def _err(msg: str, code: int = 1, data: Any = None) -> Dict[str, Any]:
        """构造统一失败响应（``code != 0``）。"""
        return {"code": int(code), "msg": str(msg), "data": data}

    @staticmethod
    def _json_response(payload: Dict[str, Any], status_code: int = 200) -> Any:
        """在 FastAPI 可用时返回 JSONResponse，否则直接返回字典。"""
        if JSONResponse is not None:
            try:
                return JSONResponse(status_code=int(status_code), content=payload)
            except Exception:
                return payload
        return payload

    # ------------------------------------------------------------------
    # 概览与账号管理 API
    # ------------------------------------------------------------------
    def _phase2_status_data(self) -> Dict[str, Any]:
        """统计 Phase 2 转存历史、订阅、榜单订阅与最近同步时间。"""
        result: Dict[str, Any] = {
            "transfer_history_total": 0,
            "subscriptions_total": 0,
            "subscription_hits_total": 0,
            "chart_subscriptions_total": 0,
            "last_transfer_at": None,
            "last_chart_sync_at": None,
        }
        store = getattr(self, "_store", None)
        if store is None:
            return result
        try:
            conn = store.conn
            for key, sql in (
                ("transfer_history_total", "SELECT COUNT(*) FROM transfer_history"),
                ("subscriptions_total", "SELECT COUNT(*) FROM subscriptions"),
                ("subscription_hits_total", "SELECT COUNT(*) FROM subscription_hits"),
                ("chart_subscriptions_total", "SELECT COUNT(*) FROM chart_subscriptions"),
            ):
                try:
                    row = conn.execute(sql).fetchone()
                    result[key] = int(row[0] or 0) if row is not None else 0
                except Exception:
                    result[key] = 0
            try:
                row = conn.execute("SELECT MAX(created_at) FROM transfer_history").fetchone()
                result["last_transfer_at"] = row[0] if row is not None else None
            except Exception:
                result["last_transfer_at"] = None
            try:
                row = conn.execute("SELECT MAX(started_at) FROM chart_sync_logs").fetchone()
                result["last_chart_sync_at"] = row[0] if row is not None else None
            except Exception:
                result["last_chart_sync_at"] = None
        except Exception:
            _LOGGER.debug("PanHub Phase 2 概览统计失败", exc_info=True)
        return result

    def _cascade_delete_status_data(self) -> Dict[str, Any]:
        """汇总 Phase 3 安全级联删除、监听器与熔断器状态。"""
        cfg = _field(self._config, "cascade_delete", None)
        service = getattr(self, "_cascade_delete", None)
        watcher = getattr(self, "_fs_watcher", None)
        service_status: Dict[str, Any] = {}
        if service is not None:
            try:
                service_status = dict(service.status())
            except Exception:
                service_status = {}
        watcher_status: Dict[str, Any] = {}
        if watcher is not None:
            try:
                watcher_status = dict(watcher.status())
            except Exception:
                watcher_status = {}
        watched_dirs = list(watcher_status.get("watched_dirs") or [])
        if not watched_dirs and service is not None:
            try:
                watched_dirs = list(service.watch_roots())
            except Exception:
                watched_dirs = []
        stats = service_status.get("stats")
        if not isinstance(stats, dict):
            store = getattr(self, "_store", None)
            if store is not None:
                try:
                    stats = dict(store.get_cascade_delete_stats())
                except Exception:
                    stats = {}
            else:
                stats = {}
        protected_roots = service_status.get("protected_roots")
        if not isinstance(protected_roots, list):
            protected_roots = []
            if service is not None:
                try:
                    protected_roots = list(service.protected_roots())
                except Exception:
                    protected_roots = []
        return {
            "enabled": bool(_field(cfg, "enabled", False)),
            "dry_run": bool(_field(cfg, "dry_run", True)),
            "to_recycle": bool(_field(cfg, "to_recycle", True)),
            "emby_enabled": bool(_field(cfg, "emby_enabled", True)),
            "watchdog_enabled": bool(_field(cfg, "watchdog_enabled", True)),
            "watcher_running": bool(watcher_status.get("running", False)),
            "watcher_backend": str(watcher_status.get("backend") or "polling"),
            "watched_dirs": watched_dirs,
            "watched_dirs_count": len(watched_dirs),
            "protected_roots": protected_roots,
            "circuit_open": bool(service_status.get("circuit_open", False)),
            "circuit_reason": str(service_status.get("circuit_reason") or ""),
            "circuit_opened_at": service_status.get("circuit_opened_at"),
            "window_seconds": int(service_status.get("window_seconds") or _field(cfg, "circuit_window_seconds", 300) or 300),
            "window_count": int(service_status.get("window_count", 0) or 0),
            "max_batch_delete": int(service_status.get("max_batch_delete") or _field(cfg, "max_batch_delete", 10) or 10),
            "webhook_path": "/api/v1/plugin/PanHub/cascade-delete/webhook/emby",
            "webhook_secret_configured": bool(str(_field(cfg, "webhook_secret", "") or "").strip()),
            "stats": stats,
        }

    def api_cascade_delete_status(self) -> Dict[str, Any]:
        """获取级联删除状态、保护根目录与熔断器统计。"""
        return self._ok(self._cascade_delete_status_data())

    def api_cascade_delete_logs(
        self,
        status: str = "",
        trigger_source: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """分页查询级联删除审计日志。"""
        service = getattr(self, "_cascade_delete", None)
        store = getattr(self, "_store", None) or (service.store if service is not None else None)
        if store is None:
            return self._ok({"items": [], "total": 0, "page": 1, "page_size": 20})
        try:
            result = store.list_cascade_delete_logs(
                status=str(status or ""),
                trigger_source=str(trigger_source or ""),
                page=int(page or 1),
                page_size=int(page_size or 20),
            )
            return self._ok(result)
        except Exception as exc:
            return self._err(f"查询级联删除日志失败: {type(exc).__name__}: {exc}", 5003)

    def api_cascade_delete_dry_run(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """只读 Dry-Run 演练：返回完整级联删除预览计划。"""
        request = payload if isinstance(payload, dict) else {}
        path = request.get("path") or request.get("trigger_path")
        if not path and isinstance(payload, str):
            path = payload
        if not path:
            return self._err("缺少 path 参数", 400)
        service = getattr(self, "_cascade_delete", None)
        if service is None:
            return self._err("级联删除服务未初始化", 5003)
        try:
            result = service.dry_run_path(str(path))
            return self._ok(result, msg=str(result.get("message") or "ok"))
        except Exception as exc:
            return self._err(f"Dry-Run 演练失败: {type(exc).__name__}: {exc}", 5003)

    def api_cascade_delete_reset_breaker(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """手动解除级联删除滑动窗口熔断器。"""
        service = getattr(self, "_cascade_delete", None)
        if service is None:
            return self._err("级联删除服务未初始化", 5003)
        try:
            result = service.reset_breaker()
            return self._ok(result, msg="级联删除熔断器已解除")
        except Exception as exc:
            return self._err(f"解除熔断器失败: {type(exc).__name__}: {exc}", 5003)

    @staticmethod
    def _webhook_header_secret(headers: Any, name: str) -> str:
        if headers is None:
            return ""
        getter = getattr(headers, "get", None)
        if callable(getter):
            try:
                value = getter(name)
                if value:
                    return str(value).strip()
            except Exception:
                pass
        try:
            for key, value in headers.items():
                if str(key).lower() == name.lower() and value:
                    return str(value).strip()
        except Exception:
            pass
        return ""

    def api_cascade_delete_webhook_emby(
        self,
        payload: Optional[Dict[str, Any]] = None,
        request: FastAPIRequest = None,
        secret: Optional[str] = None,
        headers: Optional[Any] = None,
        query: Optional[Any] = None,
    ) -> Any:
        """接收 Emby / MoviePilot Webhook 并强制校验共享密钥。"""
        cfg = _field(self._config, "cascade_delete", None)
        configured = str(_field(cfg, "webhook_secret", "") or "").strip()

        def deny(message: str) -> Any:
            payload_err = self._err(message, 403)
            if request is not None and JSONResponse is not None:
                try:
                    return JSONResponse(status_code=403, content=payload_err)
                except Exception:
                    pass
            return payload_err

        if not configured:
            return deny("未配置 cascade_delete.webhook_secret，已拒绝匿名访问")
        candidates: List[str] = []
        if secret:
            candidates.append(str(secret).strip())
        header_sources = [headers]
        if request is not None:
            header_sources.append(getattr(request, "headers", None))
        for source in header_sources:
            if source is None:
                continue
            for header_name in ("X-PanHub-Secret", "X-Webhook-Secret"):
                value = self._webhook_header_secret(source, header_name)
                if value:
                    candidates.append(value)
            auth_value = self._webhook_header_secret(source, "Authorization")
            if auth_value:
                parts = auth_value.split(None, 1)
                if len(parts) == 2 and parts[0].lower() == "bearer":
                    candidates.append(parts[1].strip())
                else:
                    candidates.append(auth_value.strip())
        query_sources = [query]
        if request is not None:
            query_sources.append(getattr(request, "query_params", None))
        for source in query_sources:
            if source is None:
                continue
            value = None
            getter = getattr(source, "get", None)
            if callable(getter):
                try:
                    value = getter("secret")
                except Exception:
                    value = None
            if not value and isinstance(source, str):
                try:
                    from urllib.parse import parse_qs

                    parsed = parse_qs(source)
                    if parsed.get("secret"):
                        value = parsed["secret"][0]
                except Exception:
                    value = None
            if value:
                candidates.append(str(value).strip())

        def matches(candidate: str) -> bool:
            try:
                return hmac.compare_digest(
                    str(candidate).encode("utf-8"),
                    configured.encode("utf-8"),
                )
            except Exception:
                return False

        authorized = any(matches(candidate) for candidate in candidates if candidate)
        if not authorized:
            return deny("Webhook 密钥校验失败")
        service = getattr(self, "_cascade_delete", None)
        if service is None:
            return self._err("级联删除服务未初始化", 5003)
        event_payload: Any = payload if payload is not None else {}
        try:
            result = service.handle_emby_webhook(event_payload)
            return self._ok(result, msg=str(result.get("message") or "ok"))
        except Exception as exc:
            return self._err(f"处理 Emby Webhook 失败: {type(exc).__name__}: {exc}", 5003)

    @staticmethod
    def _coerce_host_webhook_payload(data: Any) -> Any:
        """将 Pydantic/对象载荷转为 dict，并解包 JSON 字符串形式的 data 字段。"""
        payload: Any = data
        if not isinstance(payload, dict):
            for method_name in ("model_dump", "dict"):
                method = getattr(payload, method_name, None)
                if callable(method):
                    try:
                        dumped = method()
                    except Exception:
                        dumped = None
                    if isinstance(dumped, dict):
                        payload = dumped
                        break
            if not isinstance(payload, dict):
                try:
                    attrs = vars(payload)
                    if isinstance(attrs, dict):
                        payload = {k: v for k, v in attrs.items() if not str(k).startswith("_")}
                except Exception:
                    pass
        if isinstance(payload, dict):
            raw_inner = payload.get("data")
            if isinstance(raw_inner, str):
                text = raw_inner.strip()
                if text.startswith(("{", "[")):
                    try:
                        decoded = json.loads(text)
                    except Exception:
                        decoded = None
                    if isinstance(decoded, dict):
                        merged = dict(decoded)
                        merged.update(payload)
                        payload = merged
        return payload

    def _handle_host_webhook_message(self, event: Any = None) -> Any:
        """MoviePilot EventType.WebhookMessage 事件处理入口。"""
        if not bool(getattr(self, "_enabled", False)):
            return None
        try:
            service = getattr(self, "_cascade_delete", None)
            if service is None:
                return None
            data = getattr(event, "event_data", None)
            if data is None and isinstance(event, dict):
                data = event.get("event_data") or event
            if data is None:
                data = event
            payload = self._coerce_host_webhook_payload(data)
            return service.handle_emby_webhook(payload)
        except Exception as exc:
            _LOGGER.debug("PanHub 处理宿主 WebhookMessage 事件失败: %s", exc)
            return None

    def _register_host_webhook_event(self) -> bool:
        """在可用宿主环境中注册 EventType.WebhookMessage 监听，离线环境安静跳过。"""
        if not bool(getattr(self, "_enabled", False)):
            return False
        if bool(getattr(self, "_host_webhook_registered", False)):
            return True
        try:
            try:
                from app.core.event import eventmanager as host_eventmanager  # type: ignore
            except Exception:
                import importlib

                host_eventmanager = getattr(importlib.import_module("app.core.event"), "eventmanager")
            try:
                from app.schemas.types import EventType  # type: ignore
            except Exception:
                import importlib

                EventType = getattr(importlib.import_module("app.schemas.types"), "EventType")
            webhook_event = getattr(EventType, "WebhookMessage", None)
            if host_eventmanager is None or webhook_event is None:
                return False
            handler = self._handle_host_webhook_message
            add_listener = getattr(host_eventmanager, "add_event_listener", None)
            if callable(add_listener):
                add_listener(webhook_event, handler)
            else:
                register = getattr(host_eventmanager, "register", None)
                if not callable(register):
                    return False
                decorator = register(webhook_event)
                if not callable(decorator):
                    return False
                decorator(handler)
            self._host_webhook_handler = handler
            self._host_webhook_event_type = webhook_event
            self._host_webhook_manager = host_eventmanager
            self._host_webhook_registered = True
            return True
        except Exception:
            return False

    def _unregister_host_webhook_event(self) -> None:
        if not bool(getattr(self, "_host_webhook_registered", False)):
            return
        manager = getattr(self, "_host_webhook_manager", None)
        event_type = getattr(self, "_host_webhook_event_type", None)
        handler = getattr(self, "_host_webhook_handler", None)
        if manager is not None:
            for method_name in (
                "remove_event_listener", "unregister", "deregister", "remove", "off"
            ):
                fn = getattr(manager, method_name, None)
                if callable(fn):
                    try:
                        fn(event_type, handler)
                        break
                    except TypeError:
                        try:
                            fn(handler)
                            break
                        except Exception:
                            continue
                    except Exception:
                        continue
        self._host_webhook_registered = False
        self._host_webhook_handler = None
        self._host_webhook_event_type = None
        self._host_webhook_manager = None

    @staticmethod
    def _resolve_host_event_runtime() -> Tuple[Any, Any]:
        """解析宿主事件总线与 EventType（兼容 v3 新旧模块路径）。"""
        import importlib

        host_eventmanager = None
        for module_name in ("app.core.event", "app.sdk.events", "app.runtime.events"):
            try:
                module = importlib.import_module(module_name)
            except Exception:
                continue
            candidate = getattr(module, "eventmanager", None)
            if candidate is not None:
                host_eventmanager = candidate
                break
        event_type_cls = None
        try:
            from app.schemas.types import EventType  # type: ignore

            event_type_cls = EventType
        except Exception:
            try:
                event_type_cls = getattr(
                    importlib.import_module("app.schemas.types"), "EventType", None,
                )
            except Exception:
                event_type_cls = None
        return host_eventmanager, event_type_cls

    def _handle_host_subscribe_added(self, event: Any = None) -> Any:
        """MoviePilot EventType.SubscribeAdded 事件处理入口。"""
        if not bool(getattr(self, "_enabled", False)):
            return None
        service = getattr(self, "_host_subscribe_sync", None)
        if service is None:
            return None
        try:
            return service.handle_event(event)
        except Exception as exc:
            _LOGGER.warning("PanHub 处理宿主订阅新增事件异常: %s", exc)
            return None

    def _register_host_subscribe_event(self) -> bool:
        """注册 EventType.SubscribeAdded 监听；离线或未启用时安静跳过。"""
        if not bool(getattr(self, "_enabled", False)):
            return False
        if not resolve_auto_sync_host_subscribe(getattr(self, "_config", None), True):
            return False
        if bool(getattr(self, "_host_subscribe_registered", False)):
            return True
        try:
            host_eventmanager, EventType = self._resolve_host_event_runtime()
            subscribe_event = (
                getattr(EventType, "SubscribeAdded", None) if EventType is not None else None
            )
            if host_eventmanager is None or subscribe_event is None:
                return False
            handler = self._handle_host_subscribe_added
            add_listener = getattr(host_eventmanager, "add_event_listener", None)
            if callable(add_listener):
                add_listener(subscribe_event, handler)
            else:
                register = getattr(host_eventmanager, "register", None)
                if not callable(register):
                    return False
                decorator = register(subscribe_event)
                if not callable(decorator):
                    return False
                decorator(handler)
            self._host_subscribe_handler = handler
            self._host_subscribe_event_type = subscribe_event
            self._host_subscribe_manager = host_eventmanager
            self._host_subscribe_registered = True
            return True
        except Exception:
            return False

    def _unregister_host_subscribe_event(self) -> None:
        """从宿主事件总线移除 SubscribeAdded 监听。"""
        if not bool(getattr(self, "_host_subscribe_registered", False)):
            return
        manager = getattr(self, "_host_subscribe_manager", None)
        event_type = getattr(self, "_host_subscribe_event_type", None)
        handler = getattr(self, "_host_subscribe_handler", None)
        if manager is not None:
            for method_name in (
                "remove_event_listener", "unregister", "deregister", "remove", "off"
            ):
                fn = getattr(manager, method_name, None)
                if callable(fn):
                    try:
                        fn(event_type, handler)
                        break
                    except TypeError:
                        try:
                            fn(handler)
                            break
                        except Exception:
                            continue
                    except Exception:
                        continue
        self._host_subscribe_registered = False
        self._host_subscribe_handler = None
        self._host_subscribe_event_type = None
        self._host_subscribe_manager = None

    def api_overview(self) -> Dict[str, Any]:
        """获取仪表板与详情页聚合状态。"""
        accounts = list(_field(self._config, "accounts", []) or [])
        public_accounts = [self._account_to_public(acc) for acc in accounts]
        valid_count = sum(1 for item in public_accounts if item.get("auth_status") == "valid")
        stats = self._asset_stats_data()
        mediawarp_status = self._mediawarp_status_data()
        gateway_status = self._gateway_status_data()
        life_status = self._life_events_status_data()
        refresh_status = self._media_refresh_status_data()
        sync_status = self._sync_status_data()
        host_emby_status_payload = self._host_emby_status_data()
        return self._ok(
            {
                "enabled": bool(self._enabled),
                "initialized": bool(self._initialized),
                "version": self.plugin_version,
                "accounts_total": len(accounts),
                "account_count": len(accounts),
                "accounts_valid": valid_count,
                "assets": {
                    "total_files": stats.get("total_files", 0),
                    "strm_generated": stats.get("strm_generated", 0),
                    "missing": (stats.get("by_status") or {}).get("missing", 0),
                    "total_size": stats.get("total_size", 0),
                },
                "last_sync": sync_status.get("current"),
                "sync": sync_status,
                "life_events": life_status,
                "gateway": gateway_status,
                "mediawarp": mediawarp_status,
                "media_refresh": refresh_status,
                "host_emby": host_emby_status_payload,
                "phase2": self._phase2_status_data(),
                "cascade_delete": self._cascade_delete_status_data(),
            }
        )

    def api_list_accounts(self) -> Dict[str, Any]:
        """获取多网盘账号列表（Cookie 等凭据严格脱敏）。"""
        accounts = [
            self._account_to_public(acc)
            for acc in list(_field(self._config, "accounts", []) or [])
        ]
        return self._ok({"accounts": accounts, "total": len(accounts)})

    def api_import_cookie(self, account_id: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """导入或更新指定账号的 Cookie 并完成本地校验。

        若目标账号不存在但提交了有效 Cookie，则自动创建该账号并落盘绑定，
        避免新用户首次点击「导入 Cookie」快捷入口时收到 4404。
        """
        request = payload if isinstance(payload, dict) else {}
        target_id = str(account_id or "")
        if not target_id:
            return self._err("未找到指定账号", 4404, {"account_id": target_id, "valid": False})
        account = self._find_account(target_id)
        cookie = str(request.get("cookie") or "").strip()
        validate = bool(request.get("validate", True))
        if account is None:
            if not cookie:
                return self._err("未找到指定账号", 4404, {"account_id": target_id, "valid": False})
            ok, _fields_map, error = validate_cookie(cookie)
            if not ok:
                return self._err(
                    f"Cookie 校验失败: {error or '缺少必要字段'}",
                    4001,
                    {
                        "account_id": target_id,
                        "valid": False,
                        "message": f"Cookie 校验失败: {error or '缺少必要字段'}",
                    },
                )
            provider_raw = str(request.get("provider") or "p115").strip()
            if provider_raw.lower() in {"", "115", "p115"}:
                provider_id = "p115"
            else:
                provider_id = provider_raw
            raw_name = str(request.get("name") or "").strip() or "115 网盘账号"
            account = AccountConfig(
                id=target_id,
                provider=provider_id,
                name=raw_name[:64],
                enabled=True,
                auth=AuthConfig(
                    type="cookie",
                    cookie=cookie,
                    user_agent=str(request.get("user_agent") or "").strip(),
                ),
                checkin=CheckinScheduleConfig(enabled=True, cron=_DEFAULT_CHECKIN_CRON),
            )
            accounts = list(_field(self._config, "accounts", []) or [])
            accounts.append(account)
            _set_field(self._config, "accounts", accounts)
        else:
            if not cookie:
                return self._err("Cookie 不能为空", 400, {"account_id": target_id, "valid": False})
            ok, _fields_map, error = validate_cookie(cookie)
            if validate and not ok:
                self._account_meta_save(target_id, auth_status="error", auth_error=error or "Cookie 校验失败")
                return self._err(
                    f"Cookie 校验失败: {error or '缺少必要字段'}",
                    4001,
                    {
                        "account_id": target_id,
                        "valid": False,
                        "message": f"Cookie 校验失败: {error or '缺少必要字段'}",
                    },
                )
        auth = _field(account, "auth", None)
        if auth is None:
            auth = AuthConfig()
            _set_field(account, "auth", auth)
        _set_field(auth, "type", "cookie")
        _set_field(auth, "cookie", cookie)
        user_agent = str(request.get("user_agent") or "").strip()
        if user_agent:
            _set_field(auth, "user_agent", user_agent)
        meta = self._account_meta_save(
            target_id,
            auth_status="valid" if ok else "unknown",
            auth_error=None,
            last_check_at=int(time.time()),
        )
        self._rebuild_provider(account)
        self._persist_config()
        self._refresh_life_watcher_accounts()
        message = "Cookie 校验成功" if ok else "Cookie 已保存"
        return self._ok(
            {
                "account_id": target_id,
                "valid": bool(ok),
                "auth_status": meta.get("auth_status"),
                "info": meta.get("info") or {},
                "message": message,
            },
            msg=message,
        )

    def api_refresh_account(self, account_id: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """刷新指定账号的认证状态、昵称、VIP 与空间配额信息。"""
        account = self._find_account(account_id)
        if account is None:
            return self._err("未找到指定账号", 4404, {"account_id": str(account_id), "valid": False})
        auth = _field(account, "auth", None)
        cookie = str(_field(auth, "cookie", "") or "")
        if not cookie:
            self._account_meta_save(str(account_id), auth_status="unknown", auth_error="未配置 Cookie")
            return self._err("账号尚未配置 Cookie", 4001, {"account_id": str(account_id), "valid": False})
        ok, _fields_map, error = validate_cookie(cookie)
        if not ok:
            self._account_meta_save(str(account_id), auth_status="error", auth_error=error or "Cookie 无效")
            return self._err(f"Cookie 校验失败: {error}", 4001, {"account_id": str(account_id), "valid": False})
        provider, session = self._get_provider_status(account)
        info_data: Dict[str, Any] = {}
        warning = ""
        if provider is not None and session is not None and session.authenticated:
            success, result = self._run_with_timeout(provider.get_account_info, session, timeout=20.0)
            if success and result is not None:
                info_data = self._serialize_account_info(result, session)
            else:
                warning = str(result) if result is not None else "账号信息刷新失败"
        meta = self._account_meta_save(
            str(account_id),
            auth_status="valid",
            auth_error=None,
            last_check_at=int(time.time()),
            info=info_data or (self._account_meta_load(str(account_id)).get("info") or {}),
        )
        message = "账号信息已刷新" if not warning else f"Cookie 校验通过，账号信息刷新失败: {warning}"
        return self._ok(
            {
                "account_id": str(account_id),
                "valid": True,
                "auth_status": meta.get("auth_status"),
                "info": meta.get("info") or {},
                "last_check_at": meta.get("last_check_at"),
                "message": message,
            },
            msg=message,
        )

    def api_delete_account(self, account_id: str) -> Dict[str, Any]:
        """移除指定账号配置（仅清理本地配置与缓存，绝不删除网盘远端文件）。"""
        target = str(account_id or "")
        accounts = list(_field(self._config, "accounts", []) or [])
        remain = [acc for acc in accounts if str(_field(acc, "id", "")) != target]
        if len(remain) == len(accounts):
            return self._err("未找到指定账号", 4404, {"account_id": target, "deleted": False})
        _set_field(self._config, "accounts", remain)
        registry = getattr(self, "_registry", None)
        if registry is not None:
            try:
                registry.pop_instance("p115", target)
            except Exception:
                pass
        self._sessions = {k: v for k, v in self._sessions.items() if k[1] != target}
        self._account_meta.pop(target, None)
        self._persist_config()
        self._refresh_life_watcher_accounts()
        message = "账号已移除（未删除任何网盘远端文件）"
        return self._ok({"account_id": target, "deleted": True, "message": message}, msg=message)

    @staticmethod
    def _serialize_account_info(info: Any, session: Optional[AuthSession] = None) -> Dict[str, Any]:
        """将账号信息对象序列化为公开字典。"""
        if info is None:
            return {}
        if isinstance(info, dict):
            raw = dict(info)
        else:
            raw = {
                "nickname": getattr(info, "nickname", None),
                "vip": bool(getattr(info, "vip", False)),
                "space_used": getattr(info, "space_used", None),
                "space_total": getattr(info, "space_total", None),
                "uid": getattr(info, "uid", None),
            }
        uid = raw.get("uid") or (getattr(session, "user_id", None) if session is not None else None)
        return {
            "nickname": str(raw.get("nickname") or raw.get("name") or ""),
            "vip": bool(raw.get("vip", False)),
            "space_used": raw.get("space_used"),
            "space_total": raw.get("space_total"),
            "uid": uid,
        }

    # ------------------------------------------------------------------
    # 115 扫码登录 API
    # ------------------------------------------------------------------
    def api_generate_qr(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """生成 115 扫码登录二维码会话（纯 HTTP 直连 115 官方扫码接口）。"""
        request = payload if isinstance(payload, dict) else {}
        account_id = str(request.get("account_id") or "").strip()
        existing = self._find_account(account_id) if account_id else None
        if not account_id:
            account_id = str(uuid.uuid4())
        name = str(request.get("name") or _field(existing, "name", "") or "115 网盘账号").strip()
        client_type = normalize_client_type(request.get("client_type"))
        if self._qr_manager is None:
            self._qr_manager = P115QRLoginManager()
        try:
            try:
                session = self._qr_manager.generate_qr(
                    account_id=account_id, client_type=client_type
                )
            except TypeError:  # 兼容旧版注入管理器
                session = self._qr_manager.generate_qr(account_id=account_id)
        except Exception as exc:
            return self._err(f"生成二维码失败: {type(exc).__name__}: {exc}", 5001)
        meta = {}
        meta_fn = getattr(self._qr_manager, "session_meta", None)
        if callable(meta_fn):
            try:
                meta = meta_fn(session.session_id) or {}
            except Exception:
                meta = {}
        effective_client_type = normalize_client_type(meta.get("client_type") or client_type)
        uid = str(meta.get("uid") or "")
        status_raw = str(session.status or "pending")
        status = "waiting" if status_raw in {"pending", "waiting"} else status_raw
        expires_at = int(session.expires_at or 0)
        expires_in = max(0, expires_at - int(time.time()))
        self._qr_context[session.session_id] = {
            "account_id": account_id,
            "name": name,
            "client_type": effective_client_type,
        }
        data = {
            "session_id": session.session_id,
            "provider": "115",
            "account_id": account_id,
            "name": name,
            "client_type": effective_client_type,
            "uid": uid,
            "qr_content": session.qr_content,
            "qr_image_base64": session.qr_image_base64 or "",
            "status": status,
            "expires_at": expires_at,
            "expires_in": expires_in,
            "message": session.message or "请使用 115 App 扫描二维码",
        }
        return self._ok(data)

    def api_poll_qr(self, session_id: str) -> Dict[str, Any]:
        """轮询 115 扫码会话状态；确认登录后自动保存凭据到账号配置并刷新状态。"""
        target = str(session_id or "")
        if self._qr_manager is None:
            return self._ok(
                {
                    "session_id": target,
                    "provider": "115",
                    "client_type": "alipaymini",
                    "status": "error",
                    "message": "扫码管理器未初始化",
                    "expires_at": 0,
                }
            )
        context = self._qr_context.get(target, {})
        account_id = str(context.get("account_id") or "")
        try:
            session = self._qr_manager.poll_qr(target, account_id=account_id)
        except Exception as exc:
            return self._err(f"轮询扫码状态失败: {type(exc).__name__}: {exc}", 5002)
        meta: Dict[str, Any] = {}
        meta_fn = getattr(self._qr_manager, "session_meta", None)
        if callable(meta_fn):
            try:
                meta = meta_fn(target) or {}
            except Exception:
                meta = {}
        client_type = normalize_client_type(
            meta.get("client_type") or context.get("client_type") or "alipaymini"
        )
        status_raw = str(session.status or "pending")
        status_map = {"pending": "waiting", "failed": "error"}
        status = status_map.get(status_raw, status_raw)
        data: Dict[str, Any] = {
            "session_id": session.session_id,
            "provider": "115",
            "client_type": client_type,
            "status": status,
            "message": session.message or "",
            "expires_at": int(session.expires_at or 0),
        }
        cached_confirmed = context.get("confirmed")
        if session.status == "confirmed" and isinstance(cached_confirmed, dict) \
                and cached_confirmed.get("account_id"):
            # 已确认且已落盘绑定过的会话：幂等短路，避免重复写盘
            data.update(cached_confirmed)
            data["status"] = "confirmed"
            return self._ok(data)
        if session.status == "confirmed" and session.credential is not None:
            cookie = str(session.credential.cookie or "")
            if cookie:
                try:
                    saved_id = self._bind_qr_credential(
                        account_id, context.get("name") or "115 网盘账号", cookie
                    )
                    fields = normalize_cookie_fields(cookie)
                    user_id = str(fields.get("UID") or "")
                    if user_id:
                        self._account_meta_save(
                            saved_id,
                            info={
                                **(self._account_meta_load(saved_id).get("info") or {}),
                                "uid": user_id,
                            },
                        )
                    account = self._find_account(saved_id)
                    confirmed_payload = {
                        "account_id": saved_id,
                        "account_name": str(
                            context.get("name") or _field(account, "name", "") or "115 网盘账号"
                        ),
                        "user_id": user_id,
                        "message": session.message or "登录成功",
                    }
                except Exception as exc:
                    return self._err(
                        f"保存扫码登录凭据失败: {type(exc).__name__}: {exc}",
                        5003,
                        data,
                    )
                data.update(confirmed_payload)
                context["confirmed"] = dict(confirmed_payload)
                self._qr_context[target] = context
        elif status == "waiting":
            data["message"] = session.message or "等待扫码确认"
        return self._ok(data)

    def _bind_qr_credential(self, account_id: str, name: str, cookie: str) -> str:
        """将扫码确认后的凭据写入账号配置并刷新运行时缓存。"""
        target_id = str(account_id or "").strip() or str(uuid.uuid4())
        account = self._find_account(target_id)
        if account is None:
            account = AccountConfig(
                id=target_id,
                provider="p115",
                name=(name or "115 网盘账号")[:64],
                enabled=True,
                auth=AuthConfig(type="cookie", cookie=cookie, user_agent=""),
                checkin=CheckinScheduleConfig(enabled=True, cron=_DEFAULT_CHECKIN_CRON),
            )
            accounts = list(_field(self._config, "accounts", []) or [])
            accounts.append(account)
            _set_field(self._config, "accounts", accounts)
        else:
            auth = _field(account, "auth", None)
            if auth is None:
                auth = AuthConfig(type="cookie", cookie=cookie, user_agent="")
                _set_field(account, "auth", auth)
            else:
                _set_field(auth, "cookie", cookie)
        self._account_meta_save(target_id, auth_status="valid", auth_error=None, last_check_at=int(time.time()))
        self._rebuild_provider(account)
        self._persist_config()
        self._refresh_life_watcher_accounts()
        return target_id

    def api_cancel_qr(self, session_id: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """取消指定的 115 扫码登录会话。"""
        target = str(session_id or "")
        if self._qr_manager is None:
            return self._ok({"session_id": target, "status": "canceled", "message": "会话不存在"})
        try:
            session = self._qr_manager.cancel(target, message="已取消扫码登录") if self._qr_manager.get_session(target) else None
        except Exception:
            session = None
        status = session.status if session is not None else "canceled"
        message = "已取消扫码登录"
        self._qr_context.pop(target, None)
        return self._ok({"session_id": target, "status": status, "message": message})

    # ------------------------------------------------------------------
    # 签到 API
    # ------------------------------------------------------------------
    def _run_checkin_accounts(self, account_id: Optional[str] = None) -> Dict[str, Any]:
        """对指定账号或全部启用账号执行签到并返回结构化结果。"""
        accounts = list(_field(self._config, "accounts", []) or [])
        targets: List[Any] = []
        if account_id:
            account = self._find_account(str(account_id))
            if account is None:
                return self._err("未找到指定账号", 4404, {"results": []})
            targets = [account]
        else:
            targets = [
                acc
                for acc in accounts
                if bool(_field(acc, "enabled", True))
                and self._provider_supports(str(_field(acc, "provider", "p115") or "p115"), "checkin")
            ]
        _LOGGER.info(
            "PanHub 签到任务开始: account_id=%s 目标账号数=%d",
            account_id or "all",
            len(targets),
        )
        results: List[Dict[str, Any]] = []
        for account in targets:
            acc_id = str(_field(account, "id", "") or "")
            acc_name = str(_field(account, "name", "") or acc_id or "unknown")
            provider, session = self._get_provider_status(account)
            if provider is None or session is None or not session.authenticated:
                result_dict = {
                    "account_id": acc_id,
                    "success": False,
                    "reward": None,
                    "points_delta": None,
                    "message": "会话未认证或未配置有效 Cookie",
                    "checked_at": int(time.time()),
                }
                results.append(result_dict)
                _LOGGER.info(
                    "PanHub 签到结果: account=%s account_id=%s status=skipped reward=-",
                    acc_name,
                    acc_id,
                )
                continue
            success, result = self._run_with_timeout(provider.checkin, session, timeout=90.0)
            if success and result is not None:
                result_dict = _serialize_dataclass(result)
            else:
                result_dict = {
                    "account_id": acc_id,
                    "success": False,
                    "reward": None,
                    "points_delta": None,
                    "message": f"签到失败: {result}",
                    "checked_at": int(time.time()),
                }
            result_dict.setdefault("account_id", acc_id)
            result_dict["account_id"] = acc_id
            result_dict.setdefault("success", False)
            result_dict.setdefault("checked_at", int(time.time()))
            results.append(result_dict)
            self._account_meta_save(acc_id, last_checkin=result_dict)
            if result_dict.get("success"):
                status_label = "skipped" if "跳过" in str(result_dict.get("message") or "") else "success"
            else:
                status_label = "failed"
            reward = result_dict.get("reward")
            if reward in (None, ""):
                points_delta = result_dict.get("points_delta")
                reward = f"points+{points_delta}" if points_delta not in (None, "") else "-"
            _LOGGER.info(
                "PanHub 签到结果: account=%s account_id=%s status=%s reward=%s",
                acc_name,
                acc_id,
                status_label,
                reward,
            )
        success_count = sum(1 for item in results if item.get("success"))
        skipped_count = sum(
            1
            for item in results
            if item.get("success") and "跳过" in str(item.get("message") or "")
        )
        _LOGGER.info(
            "PanHub 签到汇总: total=%d success=%d skipped=%d failed=%d",
            len(results),
            success_count,
            skipped_count,
            len(results) - success_count,
        )
        message = "签到任务执行完成" if results else "没有可签到的账号"
        return self._ok(
            {"results": results, "total": len(results), "success_count": success_count, "message": message},
            msg=message,
        )

    def api_checkin(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """手动触发 115 签到（可指定账号，缺省签到全部启用账号）。"""
        request = payload if isinstance(payload, dict) else {}
        account_id = request.get("account_id")
        return self._run_checkin_accounts(str(account_id) if account_id else None)

    def api_checkin_history(self, limit: int = 20) -> Dict[str, Any]:
        """查询最近的签到历史记录。"""
        max_rows = max(1, min(int(limit or 20), 200))
        items: List[Dict[str, Any]] = []
        store = getattr(self, "_store", None)
        if store is not None:
            try:
                conn = store.conn
                rows = conn.execute(
                    "SELECT * FROM checkin_state ORDER BY checked_at DESC LIMIT ?",
                    (max_rows,),
                ).fetchall()
                for row in rows:
                    try:
                        payload = json.loads(row["result_json"]) if row["result_json"] else {}
                    except Exception:
                        payload = {}
                    items.append(
                        {
                            "account_id": row["account_id"],
                            "checkin_date": row["checkin_date"],
                            "checked_at": row["checked_at"],
                            "success": bool(row["success"]),
                            "result": payload,
                        }
                    )
            except Exception:
                items = []
        return self._ok({"items": items, "total": len(items)})

    # ------------------------------------------------------------------
    # STRM 同步 API
    # ------------------------------------------------------------------
    def _sync_status_data(self) -> Dict[str, Any]:
        """汇总当前与最近同步任务状态。"""
        with self._sync_state_lock:
            current = copy.deepcopy(self._sync_current) if self._sync_current else None
            recent = copy.deepcopy(self._sync_recent[:10])
        return {"current": current, "recent": recent}

    @staticmethod
    def _normalize_sync_summary(
        result: Any,
        run_id: str,
        mode: str,
        started_at: int,
        canceled: bool = False,
    ) -> Dict[str, Any]:
        """将同步服务返回结果归一化为前端契约字段。"""
        summary = dict(result) if isinstance(result, dict) else {}
        errors = summary.get("errors") if isinstance(summary.get("errors"), list) else []
        failed = int(summary.get("failed", 0) or 0)
        status = str(summary.get("status") or "succeeded")
        if canceled:
            status = "canceled"
        elif status == "partial":
            status = "failed" if failed > 0 else "succeeded"
        elif status not in ("running", "succeeded", "failed", "canceled"):
            status = "failed" if failed > 0 else "succeeded"
        error_text = summary.get("error")
        if not error_text and errors:
            error_text = "; ".join(str(item) for item in errors[:5])
        normalized = {
            "run_id": str(summary.get("run_id") or run_id),
            "mode": str(summary.get("mode") or mode),
            "status": status,
            "total": int(summary.get("total", 0) or 0),
            "created": int(summary.get("created", 0) or 0),
            "updated": int(summary.get("updated", 0) or 0),
            "skipped": int(summary.get("skipped", 0) or 0),
            "failed": failed,
            "cleaned": int(summary.get("cleaned", 0) or 0),
            "started_at": int(summary.get("started_at") or started_at),
            "finished_at": int(summary.get("finished_at") or int(time.time())),
            "duration_ms": int(summary.get("duration_ms", 0) or 0),
            "error": str(error_text) if error_text else None,
        }
        return normalized

    def _run_sync_worker(
        self,
        run_id: str,
        mode: str,
        account_ids: List[str],
        mapping_ids: List[str],
        dry_run: bool,
        force: bool,
        started_at: int,
    ) -> None:
        """后台线程执行全量或增量 STRM 同步并更新状态机。"""
        result: Any = None
        exception_text: Optional[str] = None
        try:
            service = getattr(self, "_strm_sync", None)
            if service is None:
                raise RuntimeError("STRM 同步服务未初始化")
            kwargs = {
                "mapping_ids": list(mapping_ids or []),
                "account_ids": list(account_ids or []),
                "dry_run": bool(dry_run),
                "force": bool(force),
                "run_id": run_id,
            }
            if mode == "full":
                result = service.sync_full(**kwargs)
            else:
                result = service.sync_incremental(**kwargs)
        except Exception as exc:
            exception_text = f"{type(exc).__name__}: {exc}"
            result = {
                "run_id": run_id,
                "mode": mode,
                "status": "failed",
                "failed": 1,
                "errors": [exception_text],
                "started_at": started_at,
                "finished_at": int(time.time()),
            }
        canceled = self._sync_cancel_event.is_set()
        summary = self._normalize_sync_summary(result, run_id, mode, started_at, canceled=canceled)
        if exception_text and not summary.get("error"):
            summary["error"] = exception_text
        if exception_text:
            _LOGGER.warning(
                "PanHub STRM 同步异常: run_id=%s mode=%s error=%s",
                run_id,
                mode,
                exception_text[:200],
            )
        _LOGGER.info(
            "PanHub STRM 同步完成: run_id=%s mode=%s status=%s total=%d created=%d updated=%d skipped=%d failed=%d",
            summary.get("run_id"),
            summary.get("mode"),
            summary.get("status"),
            summary.get("total", 0),
            summary.get("created", 0),
            summary.get("updated", 0),
            summary.get("skipped", 0),
            summary.get("failed", 0),
        )
        with self._sync_state_lock:
            self._sync_current = dict(summary)
            if not self._sync_recent or self._sync_recent[0].get("run_id") != run_id:
                self._sync_recent.insert(0, dict(summary))
                del self._sync_recent[10:]

    def api_trigger_sync(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """触发一次全量或增量 STRM 同步任务。"""
        request = payload if isinstance(payload, dict) else {}
        mode = str(request.get("mode") or "incremental").strip().lower()
        if mode not in ("full", "incremental"):
            return self._err(f"不支持的同步模式: {mode}", 400)
        with self._sync_state_lock:
            current = self._sync_current
            if current and current.get("status") == "running":
                return self._err("已有同步任务正在执行", 409, {"current": dict(current)})
            run_id = str(request.get("run_id") or f"sync_{uuid.uuid4().hex[:20]}")
            started_at = int(time.time())
            account_ids = [str(item) for item in (request.get("account_ids") or []) if item]
            mapping_ids = [str(item) for item in (request.get("mapping_ids") or []) if item]
            dry_run = bool(request.get("dry_run", False))
            force = bool(request.get("force", mode == "full"))
            initial = {
                "run_id": run_id,
                "mode": mode,
                "status": "running",
                "total": 0,
                "created": 0,
                "updated": 0,
                "skipped": 0,
                "failed": 0,
                "started_at": started_at,
                "finished_at": None,
                "error": None,
            }
            if current and current.get("status") != "running":
                if not self._sync_recent or self._sync_recent[0].get("run_id") != current.get("run_id"):
                    self._sync_recent.insert(0, dict(current))
                    del self._sync_recent[10:]
            self._sync_current = dict(initial)
            self._sync_cancel_event = threading.Event()
        _LOGGER.info(
            "PanHub STRM 同步触发: mode=%s run_id=%s mapping_ids=%d mappings=%d dry_run=%s",
            mode,
            run_id,
            len(mapping_ids),
            len(list(_field(self._config, "strm_mappings", []) or [])),
            bool(dry_run),
        )
        worker = threading.Thread(
            target=self._run_sync_worker,
            args=(run_id, mode, account_ids, mapping_ids, dry_run, force, started_at),
            name="panhub-strm-sync",
            daemon=True,
        )
        self._sync_worker = worker
        worker.start()
        return self._ok(dict(initial))

    def api_sync_status(self) -> Dict[str, Any]:
        """获取当前与最近 STRM 同步任务状态。"""
        return self._ok(self._sync_status_data())

    def api_cancel_sync(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """请求取消当前正在执行的 STRM 同步任务。"""
        with self._sync_state_lock:
            current = self._sync_current
            if not current or current.get("status") != "running":
                return self._ok({"canceled": False, "message": "当前没有正在执行的同步任务"})
            self._sync_cancel_event.set()
            current["status"] = "canceled"
            run_id = current.get("run_id")
            self._sync_current = dict(current)
        return self._ok({"canceled": True, "run_id": run_id, "message": "已发送取消同步请求"})

    def api_list_mappings(self) -> Dict[str, Any]:
        """读取当前 STRM 目录映射配置。"""
        mappings: List[Dict[str, Any]] = []
        for item in list(_field(self._config, "strm_mappings", []) or []):
            try:
                mappings.append(item.model_dump() if hasattr(item, "model_dump") else dict(item))
            except Exception:
                mappings.append({})
        return self._ok({"mappings": mappings, "items": mappings, "total": len(mappings)})

    def api_test_mapping(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """校验 STRM 映射的本地路径可写性与远端路径配置合法性。"""
        request = payload if isinstance(payload, dict) else {}
        mapping_id = str(request.get("mapping_id") or "")
        mapping = None
        if mapping_id:
            try:
                mapping = self._config.get_mapping(mapping_id)
            except Exception:
                mapping = None
        local_path = request.get("local_path") or _field(mapping, "local_path", "")
        remote_path = request.get("remote_path") or _field(mapping, "remote_path", "/")
        account_id = str(request.get("account_id") or _field(mapping, "account_id", "") or "")
        provider_id = str(request.get("provider") or _field(mapping, "provider", "p115") or "p115")
        if not local_path:
            return self._err("本地 STRM 目录不能为空", 400)
        ok, detail = self._check_local_writable(str(local_path))
        if not ok:
            return self._err(detail, 4002, {"valid": False, "local_path": str(local_path), "writable": False})
        if not str(remote_path or "").startswith("/"):
            return self._err("远端路径必须以 / 开头", 4003, {"valid": False, "remote_path": str(remote_path)})
        if account_id and self._find_account(account_id) is None:
            return self._err("映射关联的账号不存在", 4404, {"valid": False, "account_id": account_id})
        if not self._provider_supports(provider_id, "list_dir"):
            return self._err(f"不支持的网盘驱动: {provider_id}", 4004, {"valid": False})
        message = "路径可达性与可写性校验通过"
        return self._ok(
            {
                "valid": True,
                "writable": True,
                "local_path": detail,
                "remote_path": str(remote_path),
                "account_id": account_id,
                "provider": provider_id,
                "message": message,
            },
            msg=message,
        )

    @staticmethod
    def _check_local_writable(path_text: str) -> Tuple[bool, str]:
        """检查本地目录（或其最近已存在父目录）是否可写。"""
        try:
            path = Path(str(path_text)).expanduser()
            probe = path
            while not probe.exists() and probe != probe.parent:
                probe = probe.parent
            if not probe.exists() or not probe.is_dir():
                return False, f"本地路径无效: {path}"
            if path.exists() and not path.is_dir():
                return False, f"本地路径不是目录: {path}"
            if not os.access(str(probe), os.W_OK):
                return False, f"本地路径不可写: {probe}"
            return True, str(path)
        except Exception as exc:
            return False, f"本地路径校验失败: {type(exc).__name__}: {exc}"

    # ------------------------------------------------------------------
    # 资产统计与查询 API
    # ------------------------------------------------------------------
    def _asset_stats_data(self) -> Dict[str, Any]:
        """从 SQLite 资产库汇总统计信息，返回前端契约结构。"""
        result: Dict[str, Any] = {
            "total_files": 0,
            "total_dirs": 0,
            "total_size": 0,
            "strm_generated": 0,
            "by_status": {"active": 0, "missing": 0, "pending_delete": 0, "deleted": 0},
            "by_provider": {},
            "by_account": {},
            "by_media_type": {},
            "last_sync_at": None,
        }
        store = getattr(self, "_store", None)
        if store is None:
            return result
        try:
            conn = store.conn
            row = conn.execute(
                "SELECT COUNT(*) AS total, "
                "COALESCE(SUM(CASE WHEN is_dir=0 THEN 1 ELSE 0 END), 0) AS files, "
                "COALESCE(SUM(CASE WHEN is_dir=1 THEN 1 ELSE 0 END), 0) AS dirs, "
                "COALESCE(SUM(CASE WHEN is_dir=0 THEN COALESCE(file_size, size, 0) ELSE 0 END), 0) AS total_size "
                "FROM assets"
            ).fetchone()
            if row is not None:
                result["total_files"] = int(row["files"] or 0)
                result["total_dirs"] = int(row["dirs"] or 0)
                result["total_size"] = int(row["total_size"] or 0)
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM assets WHERE is_dir=0 "
                "AND COALESCE(strm_path, local_strm_path, '') <> '' AND status <> 'deleted'"
            ).fetchone()
            if row is not None:
                result["strm_generated"] = int(row["cnt"] or 0)
            for item in conn.execute("SELECT status, COUNT(*) AS cnt FROM assets GROUP BY status"):
                result["by_status"][str(item["status"] or "unknown")] = int(item["cnt"] or 0)
            result["by_provider"] = {
                str(item["provider"]): int(item["cnt"] or 0)
                for item in conn.execute("SELECT provider, COUNT(*) AS cnt FROM assets GROUP BY provider")
            }
            result["by_account"] = {
                str(item["account_id"]): int(item["cnt"] or 0)
                for item in conn.execute("SELECT account_id, COUNT(*) AS cnt FROM assets GROUP BY account_id")
            }
            result["by_media_type"] = {
                str(item["media_type"] or "unknown"): int(item["cnt"] or 0)
                for item in conn.execute(
                    "SELECT COALESCE(media_type, 'unknown') AS media_type, COUNT(*) AS cnt FROM assets GROUP BY media_type"
                )
            }
            last_row = conn.execute("SELECT MAX(finished_at) AS last_at FROM sync_runs").fetchone()
            last_sync_at = last_row["last_at"] if last_row is not None else None
            sync_current = getattr(self, "_sync_current", None)
            if isinstance(sync_current, dict) and sync_current.get("finished_at"):
                last_sync_at = max(int(last_sync_at or 0), int(sync_current.get("finished_at") or 0))
            result["last_sync_at"] = int(last_sync_at) if last_sync_at else None
        except Exception as exc:
            _LOGGER.debug("PanHub 资产统计查询失败: %s", exc)
        return result

    def api_assets_stats(self) -> Dict[str, Any]:
        """获取资产库统计汇总。"""
        return self._ok(self._asset_stats_data())

    @staticmethod
    def _asset_to_public(asset: Any) -> Dict[str, Any]:
        """将资产记录对象转换为可序列化公开字典。"""
        if asset is None:
            return {}
        if isinstance(asset, dict):
            return dict(asset)
        if dataclasses.is_dataclass(asset):
            try:
                return dataclasses.asdict(asset)
            except Exception:
                pass
        data: Dict[str, Any] = {}
        for name in (
            "id",
            "provider",
            "account_id",
            "file_id",
            "file_name",
            "cloud_path",
            "is_dir",
            "file_size",
            "strm_path",
            "media_type",
            "mapping_id",
            "pickcode",
            "status",
            "sync_version",
            "created_at",
            "updated_at",
            "deleted_at",
        ):
            if hasattr(asset, name):
                data[name] = getattr(asset, name)
        return data

    def api_list_assets(
        self,
        provider: Optional[str] = None,
        account_id: Optional[str] = None,
        status: Optional[str] = None,
        media_type: Optional[str] = None,
        mapping_id: Optional[str] = None,
        keyword: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        """分页查询资产列表，支持按驱动、账号、状态、媒体类型与关键字过滤。"""
        store = getattr(self, "_store", None)
        if store is None:
            return self._ok({"items": [], "total": 0, "page": int(page), "page_size": int(page_size)})
        try:
            records = store.list_assets(
                provider=provider or None,
                account_id=account_id or None,
                status=status or None,
                mapping_id=mapping_id or None,
                media_type=media_type or None,
            )
        except Exception:
            records = []
        if keyword:
            lowered = str(keyword).strip().lower()
            records = [
                rec
                for rec in records
                if lowered in str(getattr(rec, "file_name", "") or "").lower()
                or lowered in str(getattr(rec, "cloud_path", "") or "").lower()
            ]
        current_page = max(1, int(page or 1))
        size = max(1, min(int(page_size or 50), 200))
        total = len(records)
        offset = (current_page - 1) * size
        items = [self._asset_to_public(rec) for rec in records[offset : offset + size]]
        return self._ok({"items": items, "total": total, "page": current_page, "page_size": size})

    def api_asset_detail(self, asset_id: str) -> Dict[str, Any]:
        """按资产主键查询单条资产详情。"""
        store = getattr(self, "_store", None)
        target = str(asset_id or "")
        if store is None:
            return self._err("资产库未初始化", 4404)
        if target.isdigit():
            try:
                conn = store.conn
                row = conn.execute("SELECT * FROM assets WHERE id=?", (int(target),)).fetchone()
                if row is not None:
                    record = store._row_to_record(row) if hasattr(store, "_row_to_record") else None
                    if record is not None:
                        return self._ok({"asset": self._asset_to_public(record)})
            except Exception:
                pass
        try:
            for record in store.list_assets():
                if str(getattr(record, "id", "")) == target or str(getattr(record, "file_id", "")) == target:
                    return self._ok({"asset": self._asset_to_public(record)})
        except Exception:
            pass
        return self._err("未找到指定资产", 4404)

    # ------------------------------------------------------------------
    # 生活事件与媒体库刷新 API
    # ------------------------------------------------------------------
    def _life_events_status_data(self) -> Dict[str, Any]:
        """汇总生活事件监听状态并补齐前端所需字段。"""
        watcher = getattr(self, "_life_watcher", None)
        if watcher is None:
            return {"enabled": False, "running": False, "recent": [], "recent_events": []}
        try:
            status = dict(watcher.status())
        except Exception as exc:
            return {
                "enabled": False,
                "running": False,
                "recent": [],
                "recent_events": [],
                "last_error": f"{type(exc).__name__}: {exc}",
            }
        recent = status.get("recent")
        if not isinstance(recent, list):
            recent = status.get("recent_events")
        if not isinstance(recent, list):
            recent = []
        status["recent"] = list(recent)
        status.setdefault("recent_events", list(recent))
        status.setdefault("enabled", bool(getattr(watcher, "enabled", False)))
        status.setdefault("running", False)
        return status

    def api_life_events_status(self) -> Dict[str, Any]:
        """获取生活事件监听启停状态、统计与最近事件。"""
        return self._ok(self._life_events_status_data())

    def api_start_life_events(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """启动生活事件监听后台线程。"""
        watcher = getattr(self, "_life_watcher", None)
        if watcher is None:
            return self._err("生活事件监听服务未初始化", 5003, self._life_events_status_data())
        try:
            watcher.enabled = True
            watcher.start()
        except Exception as exc:
            return self._err(f"启动生活事件监听失败: {type(exc).__name__}: {exc}", 5003)
        message = "生活事件监听已启动"
        return self._ok({"started": True, "message": message, "status": self._life_events_status_data()}, msg=message)

    def api_stop_life_events(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """停止生活事件监听后台线程。"""
        watcher = getattr(self, "_life_watcher", None)
        if watcher is None:
            return self._ok({"stopped": True, "message": "监听服务未运行", "status": self._life_events_status_data()})
        try:
            watcher.stop()
        except Exception as exc:
            return self._err(f"停止生活事件监听失败: {type(exc).__name__}: {exc}", 5004)
        message = "生活事件监听已停止"
        return self._ok({"stopped": True, "message": message, "status": self._life_events_status_data()}, msg=message)

    def _media_refresh_status_data(self) -> Dict[str, Any]:
        """汇总媒体库局部刷新队列状态。"""
        service = getattr(self, "_media_refresh", None)
        if service is None:
            return {"enabled": False, "pending": 0, "running": 0, "recent": []}
        try:
            status = dict(service.status())
        except Exception:
            status = {"enabled": False, "pending": 0}
        status.setdefault("enabled", False)
        status.setdefault("pending", 0)
        status["running"] = int(status.get("running", 0) or 0)
        if not isinstance(status.get("recent"), list):
            status["recent"] = list(self._media_refresh_recent[:10])
        return status

    def api_media_refresh_status(self) -> Dict[str, Any]:
        """获取媒体库局部刷新队列与处理统计状态。"""
        return self._ok(self._media_refresh_status_data())

    def api_run_media_refresh(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """手动触发一次媒体库局部或全量刷新。"""
        request = payload if isinstance(payload, dict) else {}
        service = getattr(self, "_media_refresh", None)
        if service is None:
            return self._err("媒体库刷新服务未初始化", 5005)
        mode = str(request.get("mode") or "partial").strip().lower()
        targets = request.get("targets") or []
        if isinstance(targets, str):
            targets = [targets]
        target_list = [str(item) for item in targets if item]
        library_ids_raw = request.get("library_ids") or []
        if isinstance(library_ids_raw, str):
            library_ids_raw = [library_ids_raw]
        library_ids = [str(item) for item in library_ids_raw if str(item)]
        force = bool(request.get("force"))
        queued = len(target_list)
        try:
            summary = service.run(mode=mode, targets=target_list, library_ids=library_ids, force=force)
        except Exception as exc:
            return self._err(f"触发媒体库刷新失败: {type(exc).__name__}: {exc}", 5005)
        record = {
            "mode": mode,
            "targets": target_list,
            "library_ids": library_ids,
            "force": force,
            "summary": summary if isinstance(summary, dict) else {},
            "triggered_at": int(time.time()),
        }
        self._media_refresh_recent.insert(0, record)
        del self._media_refresh_recent[10:]
        message = "媒体库刷新任务已提交"
        return self._ok(
            {
                "queued": queued,
                "task_ids": [],
                "mode": mode,
                "targets": target_list,
                "library_ids": library_ids,
                "force": force,
                "result": record["summary"],
                "message": message,
            },
            msg=message,
        )

    def api_test_media_refresh(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """测试媒体服务器或 Webhook 地址连通性（携带已保存或入参 API Key）。"""
        request = payload if isinstance(payload, dict) else {}
        saved_refresh = _field(self._config, "media_refresh", None)
        server_type = str(
            request.get("server_type")
            or _field(saved_refresh, "server_type", "webhook")
            or "webhook"
        ).strip().lower()
        webhook_url = str(request.get("webhook_url") or "").strip()
        effective_emby = self._resolve_effective_emby_safe()
        if not webhook_url and server_type in ("emby", "jellyfin") and effective_emby.get("host"):
            webhook_url = str(effective_emby.get("host") or "").strip()
        if not webhook_url:
            return self._err("未配置媒体服务器或 Webhook 地址", 4006)
        target_origin = _url_origin(webhook_url)
        allowed_private_origins: set = set()
        emby_host_url = str(effective_emby.get("host") or "").strip()
        if emby_host_url:
            origin = _url_origin(emby_host_url)
            if origin is not None:
                allowed_private_origins.add(origin)
        saved_type = str(_field(saved_refresh, "server_type", "") or "").strip().lower()
        saved_configured_url = str(
            _field(saved_refresh, "webhook_url", "")
            or _field(saved_refresh, "server_url", "")
            or ""
        ).strip()
        if saved_type in ("emby", "jellyfin") and saved_configured_url:
            origin = _url_origin(saved_configured_url)
            if origin is not None:
                allowed_private_origins.add(origin)
        allow_private_target = bool(
            server_type in ("emby", "jellyfin")
            and target_origin is not None
            and target_origin in allowed_private_origins
        )
        try:
            webhook_url = validate_http_url(
                webhook_url,
                allow_private=allow_private_target,
            )
        except ValueError as exc:
            return self._err(f"媒体服务器或 Webhook 地址不安全: {exc}", 4006)
        incoming_key = request.get("api_key")
        if incoming_key is not None and not _is_masked_secret(incoming_key):
            api_key = str(incoming_key).strip()
        else:
            saved_api_key = str(_field(saved_refresh, "api_key", "") or "").strip()
            saved_url = str(
                _field(saved_refresh, "webhook_url", "")
                or _field(saved_refresh, "server_url", "")
                or ""
            ).strip()
            same_origin = bool(
                saved_url
                and _url_origin(saved_url) is not None
                and _url_origin(saved_url) == _url_origin(webhook_url)
            )
            # 仅在请求目标与已保存配置同源时才自动附带已保存的 api_key，防止凭据外泄
            api_key = saved_api_key if same_origin else ""
            if not api_key and server_type in ("emby", "jellyfin"):
                host_url = str(effective_emby.get("host") or "").strip()
                host_key = str(effective_emby.get("apikey") or "").strip()
                host_origin = _url_origin(host_url) if host_url else None
                if host_key and host_origin is not None and host_origin == _url_origin(webhook_url):
                    api_key = host_key
        headers = {"User-Agent": "PanHub-Connectivity-Test"}
        token_sent = False
        if api_key and server_type in ("emby", "jellyfin"):
            headers["X-Emby-Token"] = api_key
            token_sent = True
        try:
            probe = urllib.request.Request(webhook_url, method="GET", headers=headers)
            with urllib.request.urlopen(probe, timeout=2.0) as response:  # noqa: S310 - 用户配置地址
                status_code = int(getattr(response, "status", 200) or 200)
            message = f"连通性测试通过（HTTP {status_code}，{server_type}）"
            return self._ok(
                {
                    "reachable": True,
                    "authenticated": True,
                    "auth_failed": False,
                    "token_sent": token_sent,
                    "status_code": status_code,
                    "server_type": server_type,
                    "message": message,
                },
                msg=message,
            )
        except urllib.error.HTTPError as exc:
            status_code = int(getattr(exc, "code", 0) or 0)
            if status_code in (401, 403):
                message = f"鉴权失败（HTTP {status_code}，{server_type}）"
                return self._err(
                    message,
                    4010,
                    {
                        "reachable": True,
                        "authenticated": False,
                        "auth_failed": True,
                        "token_sent": token_sent,
                        "status_code": status_code,
                        "server_type": server_type,
                    },
                )
            if 0 < status_code < 500:
                message = f"服务可达（HTTP {status_code}，{server_type}）"
                return self._ok(
                    {
                        "reachable": True,
                        "authenticated": True,
                        "auth_failed": False,
                        "token_sent": token_sent,
                        "status_code": status_code,
                        "server_type": server_type,
                        "message": message,
                    },
                    msg=message,
                )
            return self._err(f"连通性测试失败: HTTP {status_code}", 4007, {"reachable": False, "status_code": status_code})
        except Exception as exc:
            return self._err(f"连通性测试失败: {type(exc).__name__}: {exc}", 4007, {"reachable": False})

    # ------------------------------------------------------------------
    # 302 直链网关 API
    # ------------------------------------------------------------------
    def _gateway_status_data(self) -> Dict[str, Any]:
        """汇总 302 网关脱敏状态并对齐前端缓存字段。"""
        gateway = getattr(self, "_gateway", None)
        if gateway is None:
            return {
                "enabled": False,
                "cache_size": 0,
                "cached_entries": 0,
                "hit_rate": 0.0,
                "cache": {},
            }
        try:
            status = dict(gateway.status())
        except Exception:
            status = {"enabled": False}
        entries = int(status.get("cache_entries", (status.get("cache") or {}).get("entries", 0)) or 0)
        status["cache_size"] = entries
        status["cached_entries"] = entries
        status["hit_rate"] = float(status.get("hit_rate", 0.0) or 0.0)
        return status

    def api_gateway_status(self) -> Dict[str, Any]:
        """获取 302 直链网关启用状态、缓存命中率与签发统计（脱敏）。"""
        return self._ok(self._gateway_status_data())

    def api_clear_gateway_cache(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """清空 302 直链短期缓存。"""
        gateway = getattr(self, "_gateway", None)
        if gateway is None:
            return self._ok({"cleared": 0, "cache_size": 0, "message": "网关未初始化"})
        try:
            cleared = int(gateway.clear_cache() or 0)
        except Exception as exc:
            return self._err(f"清空直链缓存失败: {type(exc).__name__}: {exc}", 5006)
        message = f"已清空 {cleared} 条直链缓存"
        return self._ok({"cleared": cleared, "cache_size": 0, "message": message}, msg=message)

    @staticmethod
    def _derive_public_base_url(request_obj: Any) -> str:
        """从请求对象推导合法绝对站点地址；失败返回空字符串。"""
        if request_obj is None:
            return ""
        raw = ""
        try:
            base_url = getattr(request_obj, "base_url", None)
            if base_url:
                raw = str(base_url)
        except Exception:
            raw = ""
        if not raw:
            try:
                headers = getattr(request_obj, "headers", None) or {}
                lower = {str(k).lower(): str(v) for k, v in dict(headers).items()}
                host = lower.get("x-forwarded-host") or lower.get("host") or ""
                proto = lower.get("x-forwarded-proto") or "http"
                if host:
                    raw = f"{proto}://{host}"
            except Exception:
                raw = ""
        raw = raw.strip().rstrip("/")
        if not raw:
            return ""
        try:
            parsed = urlparse(raw)
        except Exception:
            return ""
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return ""
        if parsed.username or parsed.password:
            return ""
        return raw.rstrip("/")

    def _resolve_public_base_url(
        self,
        gateway: Any,
        gateway_cfg: Any,
        request_obj: Any = None,
    ) -> tuple[str, list[str]]:
        """解析网关外部访问根地址并返回 (base_url, warnings)。"""
        warnings: List[str] = []
        base = str(getattr(gateway, "public_base_url", "") or "").strip().rstrip("/")
        if base:
            return base, warnings
        try:
            base = str(_field(gateway_cfg, "public_base_url", "") or "").strip().rstrip("/")
        except Exception:
            base = ""
        if base:
            return base, warnings
        derived = self._derive_public_base_url(request_obj)
        if derived:
            _LOGGER.info("PanHub public_base_url 未配置，已从请求地址自动兜底: %s", derived)
            return derived, warnings
        # 宿主配置 APP_DOMAIN 兜底
        try:
            from app.core.config import settings as _host_settings  # type: ignore
            host_domain = str(getattr(_host_settings, "APP_DOMAIN", "") or "").strip().rstrip("/")
        except Exception:
            host_domain = ""
        if host_domain:
            candidate = self._derive_public_base_url(SimpleNamespace(base_url=host_domain))
            if candidate:
                _LOGGER.info("PanHub public_base_url 未配置，已从宿主 APP_DOMAIN 自动兜底: %s", candidate)
                return candidate, warnings
        warning = (
            "gateway.public_base_url 未配置且无法从请求推导绝对地址，"
            "生成的直链为相对路径，Emby/Jellyfin/播放器可能无法直接播放"
        )
        warnings.append(warning)
        _LOGGER.warning("PanHub 302 网关警告: %s", warning)
        return "", warnings

    def api_issue_direct_link(
        self,
        payload: Optional[Dict[str, Any]] = None,
        request: FastAPIRequest = None,
    ) -> Dict[str, Any]:
        """为指定资产签发短时 HMAC 签名 302 直链（调试或前端预览用）。"""
        req_payload = payload if isinstance(payload, dict) else {}
        gateway = getattr(self, "_gateway", None)
        if gateway is None:
            return self._err("302 网关未初始化", 5007)
        gateway_cfg = _field(self._config, "gateway", None)
        if not bool(_field(gateway_cfg, "enabled", True)):
            return self._err("302 直链网关已关闭", 4008)
        provider_id = str(req_payload.get("provider") or "p115")
        account_id = str(req_payload.get("account_id") or "")
        file_id = str(req_payload.get("file_id") or "")
        pickcode = req_payload.get("pickcode")
        asset_id = req_payload.get("asset_id")
        if asset_id and (not account_id or not file_id):
            store = getattr(self, "_store", None)
            if store is not None:
                try:
                    for record in store.list_assets():
                        if str(getattr(record, "id", "")) == str(asset_id):
                            provider_id = str(getattr(record, "provider", provider_id) or provider_id)
                            account_id = str(getattr(record, "account_id", "") or "")
                            file_id = str(getattr(record, "file_id", "") or "")
                            pickcode = getattr(record, "pickcode", pickcode)
                            break
                except Exception:
                    pass
        if not account_id or not file_id:
            return self._err("缺少 account_id 或 file_id", 400)
        user_agent = str(req_payload.get("user_agent") or _field(gateway_cfg, "user_agent", "") or "").strip() or None
        ttl_seconds = req_payload.get("ttl_seconds")
        try:
            token = gateway.issue_token(
                provider_id,
                account_id,
                file_id,
                pickcode=str(pickcode) if pickcode else None,
                user_agent=user_agent,
                ttl_seconds=int(ttl_seconds) if ttl_seconds else None,
            )
            payload_data = gateway.token_payload(token) or {}
            base_url, warnings = self._resolve_public_base_url(gateway, gateway_cfg, request)
            prefix = str(getattr(gateway, "route_prefix", "/api/v1/plugin/PanHub/direct-link")).rstrip("/")
            url = f"{base_url.rstrip('/')}{prefix}/{token}" if base_url else f"{prefix}/{token}"
        except Exception as exc:
            return self._err(f"签发直链失败: {type(exc).__name__}: {exc}", 5007)
        data = {
            "url": url,
            "token": token,
            "expires_at": payload_data.get("exp"),
            "provider": provider_id,
            "account_id": account_id,
            "file_id": file_id,
            "public_base_url": base_url,
            "relative_url": not bool(base_url),
            "warnings": warnings,
        }
        if warnings:
            data["warning"] = warnings[0]
        return self._ok(data)

    def api_direct_link(
        self,
        token: str,
        format: Optional[str] = None,
        client_ip: Optional[str] = None,
        request: FastAPIRequest = None,
        mode: Optional[str] = None,
        range_header: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Any:
        """校验签名 token 并解析直链：自动选择 302 跳转或服务端流式代理。"""
        gateway = getattr(self, "_gateway", None)
        if gateway is None:
            return self._json_response(self._err("302 网关未初始化", 5003), 503)
        gateway_cfg = _field(self._config, "gateway", None)
        config_enabled = bool(_field(gateway_cfg, "enabled", True))
        if not config_enabled or not bool(getattr(gateway, "enabled", True)):
            return self._json_response(self._err("302 直链网关已关闭", 4008), 403)
        if client_ip in (None, "") and request is not None:
            try:
                client_obj = getattr(request, "client", None)
                client_ip = getattr(client_obj, "host", None) if client_obj is not None else None
            except Exception:
                client_ip = None
        configured_cidrs = list(_field(gateway_cfg, "allowed_client_cidrs", []) or [])
        if configured_cidrs:
            allowed_client = is_client_ip_allowed(client_ip, configured_cidrs)
        else:
            allowed_client = gateway.is_client_allowed(client_ip)
        if not allowed_client:
            return self._json_response(self._err("客户端 IP 不在允许的 CIDR 范围内", 4009), 403)
        token_text = str(token or "").strip()
        sign_required = bool(_field(gateway_cfg, "sign_enabled", getattr(gateway, "sign_enabled", True)))
        payload = gateway.token_payload(token_text, require_signature=sign_required)
        if payload is None:
            return self._json_response(self._err("签名无效或已过期", 403), 403)
        provider_id = str(payload.get("p") or "p115")
        account_id = str(payload.get("a") or "")
        file_id = str(payload.get("f") or "")
        pickcode = payload.get("pc")
        account = self._find_account(account_id)
        if account is None or not bool(_field(account, "enabled", True)):
            return self._json_response(self._err("账号不存在或已禁用", 403), 403)
        if str(_field(account, "provider", "p115") or "p115") != provider_id:
            return self._json_response(self._err("账号与网盘类型不匹配", 403), 403)
        req_headers: Dict[str, str] = {}
        if isinstance(headers, dict):
            req_headers.update({str(k): str(v) for k, v in headers.items()})
        if request is not None:
            try:
                raw_req_headers = getattr(request, "headers", None) or {}
                for key, value in dict(raw_req_headers).items():
                    req_headers.setdefault(str(key), str(value))
            except Exception:
                pass
        lower_req_headers = {str(k).lower(): str(v) for k, v in req_headers.items()}
        # 按实际播放器 UA 取链；请求未携带 UA 时才回退到网关配置 UA。
        request_user_agent = str(lower_req_headers.get("user-agent") or "").strip()
        configured_user_agent = str(_field(gateway_cfg, "user_agent", "") or "").strip()
        user_agent = request_user_agent or configured_user_agent or None
        try:
            link = gateway.resolve_direct_link(
                provider_id,
                account_id,
                file_id,
                pickcode=str(pickcode) if pickcode else None,
                user_agent=user_agent,
            )
        except Exception as exc:
            return self._json_response(self._err(f"直链解析失败: {type(exc).__name__}: {exc}", 404), 404)
        link_url = str(getattr(link, "url", "") or "")
        if not link_url:
            return self._json_response(self._err("直链解析结果为空", 404), 404)

        fmt = str(format or "").strip().lower()
        mode_n = str(mode or "").strip().lower()
        requires_proxy = False
        try:
            requires_proxy = bool(gateway.link_requires_proxy(link))
        except Exception:
            requires_proxy = bool(getattr(link, "requires_proxy", False))
        force_proxy = fmt in {"proxy", "stream"} or mode_n in {"proxy", "stream"}
        if requires_proxy and not force_proxy:
            message = "直链仍依赖上游 Cookie/固定 UA 绑定，无法 302 直连；已禁用静默服务端中转"
            return self._json_response(
                self._err(message, 5021, {"requires_proxy": True, "direct": False}),
                502,
            )
        if fmt == "json":
            return self._ok(
                {
                    "url": link_url,
                    "expires_at": getattr(link, "expires_at", None),
                    "user_agent": getattr(link, "user_agent", None),
                    "request_user_agent": request_user_agent or None,
                    "headers": getattr(link, "headers", {}) or {},
                    "requires_proxy": requires_proxy,
                    "status_code": 302,
                }
            )
        use_proxy = force_proxy
        if not use_proxy:
            redirect_headers = {"Cache-Control": "no-store"}
            if RedirectResponse is not None:
                try:
                    return RedirectResponse(url=link_url, status_code=302, headers=redirect_headers)
                except Exception:
                    pass
            return self._ok(
                {
                    "url": link_url,
                    "location": link_url,
                    "status_code": 302,
                    "redirect": True,
                    "expires_at": getattr(link, "expires_at", None),
                    "user_agent": getattr(link, "user_agent", None),
                    "headers": getattr(link, "headers", {}) or {},
                }
            )

        # 仅显式 proxy/stream 调试模式才执行服务端流式代理；
        # 默认绝不静默回退到 NAS 流量中转。
        if not range_header:
            range_header = lower_req_headers.get("range")
        method = "GET"
        if request is not None:
            try:
                method = str(getattr(request, "method", "GET") or "GET").upper()
            except Exception:
                method = "GET"
        if method not in {"GET", "HEAD"}:
            method = "GET"
        try:
            stream = gateway.open_stream(
                link,
                method=method,
                range_header=range_header,
                request_headers=req_headers,
            )
        except Exception as exc:
            return self._json_response(
                self._err(f"直链代理拉流失败: {type(exc).__name__}: {exc}", 502),
                502,
            )
        upstream_headers = getattr(stream, "headers", {}) or {}
        response_headers: Dict[str, str] = {}
        header_name_map = {
            "content-type": "Content-Type",
            "content-length": "Content-Length",
            "content-range": "Content-Range",
            "accept-ranges": "Accept-Ranges",
            "content-disposition": "Content-Disposition",
            "etag": "ETag",
            "last-modified": "Last-Modified",
            "cache-control": "Cache-Control",
        }
        for lowered, title in header_name_map.items():
            value = upstream_headers.get(lowered) or upstream_headers.get(title)
            if value is not None and str(value) != "":
                response_headers[title] = str(value)
        response_headers.setdefault("Accept-Ranges", "bytes")
        response_headers.setdefault("Cache-Control", "no-store")
        status_code = int(getattr(stream, "status_code", 200) or 200)
        media_type = response_headers.pop("Content-Type", "application/octet-stream")
        if StreamingResponse is not None:
            try:
                if method == "HEAD":
                    try:
                        stream.close()
                    except Exception:
                        pass
                    return FastAPIResponse(
                        status_code=status_code,
                        headers=response_headers,
                        media_type=media_type,
                    ) if FastAPIResponse is not None else self._ok(
                        {"proxy": True, "status_code": status_code, "headers": response_headers}
                    )
                return StreamingResponse(
                    stream.iter_chunks(),
                    status_code=status_code,
                    headers=response_headers,
                    media_type=media_type,
                )
            except Exception:
                try:
                    stream.close()
                except Exception:
                    pass
                raise
        # 离线 / 无 FastAPI 环境：返回可诊断的代理响应描述
        try:
            stream.close()
        except Exception:
            pass
        return self._ok(
            {
                "proxy": True,
                "stream": True,
                "status_code": status_code,
                "headers": response_headers,
                "media_type": media_type,
                "url": link_url,
                "requires_proxy": True,
            }
        )

    # ------------------------------------------------------------------
    # MediaWarp 托管 API
    # ------------------------------------------------------------------
    def _resolve_effective_emby_safe(self) -> Dict[str, Any]:
        """内部解析当前生效 Emby 配置（失败时安全返回未配置结构）。"""
        mediawarp_cfg = _field(self._config, "mediawarp", None)
        try:
            return resolve_effective_emby(mediawarp_cfg)
        except Exception:
            return {
                "source": "none",
                "server_name": "",
                "host": "",
                "apikey": "",
                "play_host": "",
                "configured": False,
                "has_api_key": False,
            }

    def _host_emby_status_data(self) -> Dict[str, Any]:
        """返回脱敏后的宿主 Emby 列表与当前解析状态（绝不包含明文密钥）。"""
        mediawarp_cfg = _field(self._config, "mediawarp", None)
        try:
            return host_emby_status(mediawarp_cfg)
        except Exception:
            return {
                "servers": [],
                "host_servers": [],
                "source": "none",
                "active_server_name": "",
                "active_host": "",
                "active_play_host": "",
                "has_api_key": False,
                "configured": False,
                "available": False,
                "host_emby_available": False,
                "emby_server_name": "",
                "use_custom_emby": False,
                "message": "未检测到已启用的 MoviePilot 宿主 Emby 服务",
            }

    def api_get_host_emby(self) -> Dict[str, Any]:
        """获取脱敏后的 MoviePilot 宿主 Emby 列表与当前生效解析状态。"""
        return self._ok(self._host_emby_status_data())

    def _mediawarp_status_data(self) -> Dict[str, Any]:
        """汇总 MediaWarp 托管状态并补全默认字段与宿主 Emby 解析状态。"""
        manager = getattr(self, "_mediawarp", None)
        if manager is None:
            status = {
                "enabled": False,
                "managed": False,
                "reachable": False,
                "healthy": False,
                "running": False,
                "state": "stopped",
                "pid": None,
                "base_url": "",
                "config_hash": "",
                "last_applied_at": None,
            }
        else:
            try:
                status = dict(manager.status())
            except Exception:
                status = {"enabled": False, "managed": False, "state": "stopped"}
            defaults = {
                "enabled": False,
                "managed": False,
                "reachable": False,
                "healthy": False,
                "running": False,
                "state": "stopped",
                "pid": None,
                "base_url": "",
                "config_hash": "",
                "last_applied_at": None,
            }
            for key, value in defaults.items():
                status.setdefault(key, value)
        emby = self._host_emby_status_data()
        status["emby"] = emby
        status["emby_source"] = emby.get("source", "none")
        status["active_server_name"] = emby.get("active_server_name", "")
        status["active_host"] = emby.get("active_host", "")
        status["has_api_key"] = bool(emby.get("has_api_key"))
        status["emby_available"] = bool(emby.get("available"))
        return status

    def api_mediawarp_status(self) -> Dict[str, Any]:
        """获取 MediaWarp 托管开关、可达性与运行状态。"""
        return self._ok(self._mediawarp_status_data())

    def api_mediawarp_start(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """启用并启动 MediaWarp 托管（managed=true 时拉起外部进程）。"""
        manager = getattr(self, "_mediawarp", None)
        if manager is None:
            return self._err("MediaWarp 托管器未初始化", 5008)
        request = payload if isinstance(payload, dict) else {}
        if "managed" in request:
            manager.managed = bool(request.get("managed"))
        if "enabled" in request:
            manager.enabled = bool(request.get("enabled"))
        try:
            ok = bool(manager.start())
        except Exception as exc:
            return self._err(f"启动 MediaWarp 失败: {type(exc).__name__}: {exc}", 5008)
        mediawarp_cfg = _field(self._config, "mediawarp", None)
        if ok:
            _set_field(mediawarp_cfg, "enabled", True)
            _set_field(mediawarp_cfg, "managed", bool(getattr(manager, "managed", False)))
            self._persist_config()
        status = self._mediawarp_status_data()
        if not ok:
            error_text = str(status.get("last_error") or "请检查二进制路径与托管配置")
            _LOGGER.warning("PanHub MediaWarp 手动启动失败: %s", error_text)
            return self._err(
                f"MediaWarp 启动失败: {error_text}",
                5008,
                {"started": False, "status": status},
            )
        message = "MediaWarp 已启动"
        return self._ok({"started": True, "message": message, "status": status}, msg=message)

    def api_mediawarp_stop(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """停止 MediaWarp 托管进程并置为停用状态。"""
        manager = getattr(self, "_mediawarp", None)
        if manager is None:
            return self._ok({"stopped": True, "message": "托管器未运行", "status": self._mediawarp_status_data()})
        try:
            manager.stop()
            manager.enabled = False
        except Exception as exc:
            return self._err(f"停止 MediaWarp 失败: {type(exc).__name__}: {exc}", 5009)
        mediawarp_cfg = _field(self._config, "mediawarp", None)
        _set_field(mediawarp_cfg, "enabled", False)
        self._persist_config()
        message = "MediaWarp 已停止"
        return self._ok({"stopped": True, "message": message, "status": self._mediawarp_status_data()}, msg=message)

    def api_mediawarp_restart(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """重启 MediaWarp 托管服务。"""
        manager = getattr(self, "_mediawarp", None)
        if manager is None:
            return self._err("MediaWarp 托管器未初始化", 5009)
        request = payload if isinstance(payload, dict) else {}
        if "managed" in request:
            manager.managed = bool(request.get("managed"))
        manager.enabled = True
        try:
            ok = bool(manager.restart())
        except Exception as exc:
            return self._err(f"重启 MediaWarp 失败: {type(exc).__name__}: {exc}", 5009)
        mediawarp_cfg = _field(self._config, "mediawarp", None)
        _set_field(mediawarp_cfg, "enabled", True)
        self._persist_config()
        status = self._mediawarp_status_data()
        if not ok:
            error_text = str(status.get("last_error") or "未知错误")
            _LOGGER.warning("PanHub MediaWarp 重启失败: %s", error_text)
            return self._err(
                f"MediaWarp 重启失败: {error_text}",
                5009,
                {"restarted": False, "status": status},
            )
        message = "MediaWarp 已重启"
        return self._ok({"restarted": True, "message": message, "status": status}, msg=message)

    def api_mediawarp_config_render(self, format: str = "yaml") -> Dict[str, Any]:
        """渲染脱敏后的 MediaWarp 配置预览文本。"""
        manager = getattr(self, "_mediawarp", None)
        prefixes = collect_mediawarp_prefixes(self._config)
        if manager is None:
            renderer = MediaWarpConfigRenderer(
                _field(self._config, "mediawarp", None),
                prefixes=prefixes,
            )
            text = renderer.render_preview()
        else:
            try:
                text = manager.render_config(mask_sensitive=True)
            except Exception:
                renderer = (
                    manager.renderer
                    if hasattr(manager, "renderer")
                    else MediaWarpConfigRenderer(
                        _field(self._config, "mediawarp", None),
                        prefixes=prefixes,
                    )
                )
                text = renderer.render_preview()
        digest = MediaWarpConfigRenderer(
            _field(self._config, "mediawarp", None),
            prefixes=prefixes,
        ).config_hash(text)
        return self._ok({"yaml": text, "content": text, "config_hash": digest, "masked": True})

    def api_mediawarp_config_apply(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """校验并写入 MediaWarp 配置，可选重启托管服务。"""
        manager = getattr(self, "_mediawarp", None)
        if manager is None:
            return self._err("MediaWarp 托管器未初始化", 5010)
        request = payload if isinstance(payload, dict) else {}
        overrides_raw = request.get("overrides")
        if isinstance(overrides_raw, dict):
            old_mediawarp = _field(self._config, "mediawarp", None)
            old_overrides = _field(old_mediawarp, "overrides", None)
            old_override_map = old_overrides if isinstance(old_overrides, dict) else {}
            overrides = _restore_masked_placeholders(
                old_override_map,
                overrides_raw,
            )
            if isinstance(overrides, dict):
                old_media_server = old_override_map.get("MediaServer")
                old_proxy = old_override_map.get("proxy")
                old_new_auth = (
                    old_media_server.get("AUTH")
                    if isinstance(old_media_server, dict)
                    else ""
                )
                old_legacy_auth = (
                    old_proxy.get("emby_api_key")
                    if isinstance(old_proxy, dict)
                    else ""
                )
                try:
                    effective_emby = self._resolve_effective_emby_safe()
                except Exception:
                    effective_emby = {}
                effective_auth = str(effective_emby.get("apikey") or "")
                media_server = overrides.get("MediaServer")
                if (
                    isinstance(media_server, dict)
                    and isinstance(media_server.get("AUTH"), str)
                    and _is_masked_secret(media_server.get("AUTH"))
                ):
                    fallback_auth = _first_real_secret(
                        old_new_auth,
                        old_legacy_auth,
                        _field(old_mediawarp, "emby_api_key", ""),
                        effective_auth,
                    )
                    if fallback_auth:
                        media_server["AUTH"] = fallback_auth
                proxy_section = overrides.get("proxy")
                if (
                    isinstance(proxy_section, dict)
                    and isinstance(proxy_section.get("emby_api_key"), str)
                    and _is_masked_secret(proxy_section.get("emby_api_key"))
                ):
                    fallback_legacy = _first_real_secret(
                        old_legacy_auth,
                        old_new_auth,
                        _field(old_mediawarp, "emby_api_key", ""),
                        effective_auth,
                    )
                    if fallback_legacy:
                        proxy_section["emby_api_key"] = fallback_legacy
                overrides = _strip_unresolved_masked_values(overrides)
        else:
            overrides = None
        write_file = bool(request.get("write_file", True))
        restart = bool(request.get("restart", False))
        try:
            result = manager.apply_config(overrides, write_file=write_file)
        except Exception as exc:
            return self._err(f"应用 MediaWarp 配置失败: {type(exc).__name__}: {exc}", 5010)
        restarted = bool((result or {}).get("restarted"))
        if restart and not restarted and not (result or {}).get("error"):
            try:
                restarted = bool(manager.restart())
            except Exception:
                restarted = False
        data = dict(result or {})
        data["restarted"] = restarted
        if data.get("error"):
            _LOGGER.warning("PanHub MediaWarp 配置应用失败: %s", data.get("error"))
            return self._err(f"应用 MediaWarp 配置失败: {data.get('error')}", 5010, data)
        mediawarp_cfg = _field(self._config, "mediawarp", None)
        if mediawarp_cfg is not None:
            try:
                _set_field(
                    mediawarp_cfg,
                    "overrides",
                    copy.deepcopy(dict(getattr(manager, "overrides", {}) or {})),
                )
                self._persist_config()
            except Exception as exc:
                _LOGGER.warning("PanHub MediaWarp 配置持久化失败: %s", exc)
        message = "MediaWarp 配置已应用"
        data["message"] = message
        return self._ok(data, msg=message)

    # ------------------------------------------------------------------
    # Phase 2 搜索 / 转存 / 订阅 / 榜单 API
    # ------------------------------------------------------------------
    @staticmethod
    def _domain_error(exc: Exception, default_code: int = 5001) -> Dict[str, Any]:
        """将 Phase 2 域异常转换为统一错误响应。"""
        code = int(getattr(exc, "code", default_code) or default_code)
        data = getattr(exc, "data", None)
        return PanHub._err(str(exc) or type(exc).__name__, code, data)

    @staticmethod
    def _optional_bool(value: Any) -> Optional[bool]:
        if value in (None, ""):
            return None
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off"}:
            return False
        return bool(value)

    def api_search_options(self) -> Dict[str, Any]:
        """获取搜索源、网盘类型与结果上限选项。"""
        service = self._search_service
        if service is None:
            return self._err("搜索服务未初始化", 5001)
        try:
            return self._ok(service.options())
        except Exception as exc:
            return self._domain_error(exc)

    def api_search_query(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """执行跨源关键词搜索（year/season 仅后置过滤，绝不拼入关键词）。"""
        if not isinstance(payload, dict):
            return self._err("请求体必须为 JSON 对象", 400)
        service = self._search_service
        if service is None:
            return self._err("搜索服务未初始化", 5001)
        try:
            def opt_int(name: str, default: Optional[int] = None) -> Optional[int]:
                value = payload.get(name)
                if value in (None, ""):
                    return default
                return int(value)

            year = opt_int("year")
            season = opt_int("season")
            page = opt_int("page", 1) or 1
            page_size = opt_int("page_size", 50) or 50
            limit = opt_int("limit", 0) or 0
        except (TypeError, ValueError):
            return self._err("year/season/page/page_size/limit 参数非法", 400)
        if page < 1 or page_size < 1 or limit < 0:
            return self._err("分页参数非法", 400)
        cloud_types = payload.get("cloud_types")
        sources = payload.get("sources")
        if cloud_types is not None and not isinstance(cloud_types, list):
            return self._err("cloud_types 必须为数组", 400)
        if sources is not None and not isinstance(sources, list):
            return self._err("sources 必须为数组", 400)
        media_type = payload.get("media_type")
        request = SearchRequest(
            keyword=str(payload.get("keyword") or ""),
            cloud_types=[str(item) for item in (cloud_types or []) if str(item).strip()],
            sources=[str(item) for item in (sources or []) if str(item).strip()],
            media_type=str(media_type).strip() if media_type not in (None, "") else None,
            year=year,
            season=season,
            refresh=bool(payload.get("refresh", False)),
            limit=limit,
            page=page,
            page_size=page_size,
            provider=str(payload.get("provider") or ""),
            quality=str(payload.get("quality") or ""),
            sort_by=str(payload.get("sort_by") or "relevance"),
        )
        try:
            result = service.search(request)
            _LOGGER.info("网盘搜索完成: hits=%d errors=%d cached=%s took_ms=%d",
                         result.get("total", 0), len(result.get("errors") or []),
                         bool(result.get("cached")), result.get("took_ms", 0))
            return self._ok(result)
        except (SearchServiceError, SearchSourceError) as exc:
            _LOGGER.warning("网盘搜索未完成: error=%s", type(exc).__name__)
            return self._domain_error(exc)
        except Exception as exc:
            _LOGGER.error("网盘搜索异常: error=%s", type(exc).__name__)
            return self._domain_error(exc)

    def api_search_check_links(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Return one read-only verification verdict per share, in request order."""
        links = payload.get("links") if isinstance(payload, dict) else None
        if not isinstance(links, list) or not 1 <= len(links) <= MAX_BATCH:
            return self._err(f"links 必须为包含 1–{MAX_BATCH} 项的数组", 400)
        items = link_checker.check(links)
        counts = {status: sum(item.get("status") == status for item in items)
                  for status in ("valid", "invalid", "unknown")}
        _LOGGER.info("网盘链接验活完成: total=%d valid=%d invalid=%d unknown=%d",
                     len(items), counts["valid"], counts["invalid"], counts["unknown"])
        return self._ok({"items": items})

    def api_search_parse_link(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """解析分享链接并提取网盘类型、分享码与提取码。"""
        if not isinstance(payload, dict):
            return self._err("请求体必须为 JSON 对象", 400)
        url = str(payload.get("url") or "").strip()
        if not url:
            return self._err("url 不能为空", 400)
        service = self._search_service
        if service is None:
            return self._err("搜索服务未初始化", 5001)
        try:
            result = service.parse_link(url, str(payload.get("text") or ""))
        except Exception as exc:
            return self._domain_error(exc)
        if not result.get("valid"):
            return self._err(str(result.get("message") or "分享链接无效"), 4201, result)
        return self._ok(result)

    def api_search_cache_clear(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """清空搜索结果内存缓存。"""
        service = self._search_service
        if service is None:
            return self._err("搜索服务未初始化", 5001)
        try:
            count = int(service.clear_cache())
        except Exception as exc:
            return self._domain_error(exc)
        return self._ok({"cleared": True, "count": count})

    def api_transfer_options(self) -> Dict[str, Any]:
        """获取可转存账号与默认目标目录配置。"""
        service = self._transfer_service
        if service is None:
            return self._err("转存服务未初始化", 5001)
        try:
            return self._ok(service.options())
        except Exception as exc:
            return self._domain_error(exc)

    def api_transfer_preview(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """预览 115 分享内容（标题与文件列表）。"""
        if not isinstance(payload, dict):
            return self._err("请求体必须为 JSON 对象", 400)
        url = str(payload.get("url") or "").strip()
        if not url:
            return self._err("url 不能为空", 400)
        service = self._transfer_service
        if service is None:
            return self._err("转存服务未初始化", 5001)
        try:
            result = service.preview(
                url,
                str(payload.get("password") or ""),
                str(payload.get("account_id") or "").strip() or None,
            )
            return self._ok(result)
        except (TransferServiceError, SearchSourceError) as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_transfer_execute(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """执行转存（解析链接、选账号、去重、写历史、可选通知/增量 STRM）。"""
        if not isinstance(payload, dict):
            return self._err("请求体必须为 JSON 对象", 400)
        if not str(payload.get("url") or "").strip() and not str(payload.get("share_code") or "").strip():
            return self._err("缺少分享链接或分享码", 400)
        file_ids = payload.get("file_ids")
        if file_ids is not None and not isinstance(file_ids, list):
            return self._err("file_ids 必须为数组", 400)
        service = self._transfer_service
        if service is None:
            return self._err("转存服务未初始化", 5001)
        try:
            return self._ok(service.execute(dict(payload)))
        except TransferServiceError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_transfer_history(
        self,
        page: Any = 1,
        page_size: Any = 50,
        status: Optional[str] = None,
        account_id: Optional[str] = None,
        source: Optional[str] = None,
        keyword: Optional[str] = None,
        from_ts: Any = None,
        to_ts: Any = None,
    ) -> Dict[str, Any]:
        """分页查询转存历史。"""
        service = self._transfer_service
        if service is None:
            return self._err("转存服务未初始化", 5001)
        try:
            page_i = int(page or 1)
            size_i = int(page_size or 50)
            from_i = int(from_ts) if from_ts not in (None, "") else None
            to_i = int(to_ts) if to_ts not in (None, "") else None
        except (TypeError, ValueError):
            return self._err("分页或时间筛选参数非法", 400)
        if page_i < 1 or size_i < 1:
            return self._err("分页参数非法", 400)
        try:
            return self._ok(service.history(
                page=page_i,
                page_size=size_i,
                status=status,
                account_id=account_id,
                source=source,
                keyword=keyword,
                from_ts=from_i,
                to_ts=to_i,
            ))
        except Exception as exc:
            return self._domain_error(exc)

    def api_transfer_history_detail(self, record_id: str) -> Dict[str, Any]:
        """查询单条转存历史详情。"""
        service = self._transfer_service
        if service is None:
            return self._err("转存服务未初始化", 5001)
        try:
            record = service.get_history(str(record_id))
        except Exception as exc:
            return self._domain_error(exc)
        if record is None:
            return self._err("转存记录不存在", 4404)
        return self._ok({"record": record})

    def api_transfer_history_retry(self, record_id: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """重试指定转存记录。"""
        service = self._transfer_service
        if service is None:
            return self._err("转存服务未初始化", 5001)
        request = payload if isinstance(payload, dict) else {}
        try:
            result = service.retry(str(record_id), request)
        except TransferServiceError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)
        record = result.get("record") if isinstance(result, dict) else result
        data: Dict[str, Any] = {"record": record}
        if isinstance(result, dict):
            if "duplicate" in result:
                data["duplicate"] = result.get("duplicate")
            if "skipped" in result:
                data["skipped"] = result.get("skipped")
        return self._ok(data)

    def api_transfer_history_delete(self, record_id: str) -> Dict[str, Any]:
        """删除指定转存历史记录（不触碰网盘文件）。"""
        service = self._transfer_service
        if service is None:
            return self._err("转存服务未初始化", 5001)
        try:
            deleted = bool(service.delete_history(str(record_id)))
        except Exception as exc:
            return self._domain_error(exc)
        if not deleted:
            return self._err("转存记录不存在", 4404)
        return self._ok({"deleted": True})

    def api_list_subscriptions(
        self,
        enabled: Any = None,
        keyword: Optional[str] = None,
        status: Optional[str] = None,
        page: Any = 1,
        page_size: Any = 50,
    ) -> Dict[str, Any]:
        """分页列出独立订阅（支持 status=active/paused/completed 服务端过滤）。"""
        service = self._subscription_service
        if service is None:
            return self._err("订阅服务未初始化", 5001)
        try:
            page_i = int(page or 1)
            size_i = int(page_size or 50)
        except (TypeError, ValueError):
            return self._err("分页参数非法", 400)
        if page_i < 1 or size_i < 1:
            return self._err("分页参数非法", 400)
        try:
            return self._ok(service.list(
                enabled=self._optional_bool(enabled),
                keyword=str(keyword or ""),
                status=str(status or "").strip() or None,
                page=page_i,
                page_size=size_i,
            ))
        except Exception as exc:
            return self._domain_error(exc)

    def api_create_subscription(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """创建独立订阅。"""
        if not isinstance(payload, dict):
            return self._err("请求体必须为 JSON 对象", 400)
        service = self._subscription_service
        if service is None:
            return self._err("订阅服务未初始化", 5001)
        try:
            sub = service.create(dict(payload))
        except SubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)
        # 落库后立即在后台异步搜索一次，绝不阻塞创建接口返回；
        # 仅活跃订阅（enabled=True 且 status=active）会触发。
        try:
            trigger = getattr(service, "trigger_immediate_search", None)
            if callable(trigger) and isinstance(sub, dict) and sub.get("id"):
                trigger(str(sub.get("id")), reason="api_create")
        except Exception as exc:
            _LOGGER.warning(
                "PanHub 新增订阅触发后台立即搜索异常（不影响创建返回）: %s", exc,
            )
        return self._ok({"subscription": sub})

    def api_get_subscription(self, sub_id: str) -> Dict[str, Any]:
        """获取单个订阅及其最近命中记录。"""
        service = self._subscription_service
        if service is None:
            return self._err("订阅服务未初始化", 5001)
        try:
            sub = service.get(str(sub_id))
            if sub is None:
                return self._err("订阅不存在", 4404)
            hits = service.list_hits(str(sub_id), page=1, page_size=50).get("items") or []
            return self._ok({"subscription": sub, "hits": hits})
        except SubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_update_subscription(self, sub_id: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """局部更新独立订阅。"""
        if not isinstance(payload, dict):
            return self._err("请求体必须为 JSON 对象", 400)
        service = self._subscription_service
        if service is None:
            return self._err("订阅服务未初始化", 5001)
        try:
            sub = service.update(str(sub_id), dict(payload))
            return self._ok({"subscription": sub})
        except SubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_delete_subscription(self, sub_id: str) -> Dict[str, Any]:
        """删除独立订阅。"""
        service = self._subscription_service
        if service is None:
            return self._err("订阅服务未初始化", 5001)
        try:
            deleted = bool(service.delete(str(sub_id)))
        except Exception as exc:
            return self._domain_error(exc)
        if not deleted:
            return self._err("订阅不存在", 4404)
        return self._ok({"deleted": True})

    def api_run_subscription(self, sub_id: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """立即执行单个订阅的搜索与自动转存。"""
        service = self._subscription_service
        if service is None:
            return self._err("订阅服务未初始化", 5001)
        request = payload if isinstance(payload, dict) else {}
        auto_transfer = request.get("auto_transfer")
        try:
            run = service.run(
                str(sub_id),
                force=bool(request.get("force", False)),
                auto_transfer=self._optional_bool(auto_transfer),
            )
            return self._ok({"run": run})
        except SubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_run_subscriptions(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """批量执行订阅（ids 可选；否则执行全部启用订阅）。"""
        service = self._subscription_service
        if service is None:
            return self._err("订阅服务未初始化", 5001)
        request = payload if isinstance(payload, dict) else {}
        ids_raw = request.get("ids")
        if ids_raw is not None and not isinstance(ids_raw, list):
            return self._err("ids 必须为数组", 400)
        ids = [str(item) for item in (ids_raw or []) if str(item).strip()] if ids_raw is not None else None
        try:
            result = service.run(
                ids=ids,
                force=bool(request.get("force", False)),
                auto_transfer=self._optional_bool(request.get("auto_transfer")),
            )
            return self._ok(result)
        except SubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_subscription_hits(
        self,
        sub_id: str,
        status: Optional[str] = None,
        page: Any = 1,
        page_size: Any = 50,
    ) -> Dict[str, Any]:
        """分页查询订阅命中记录。"""
        service = self._subscription_service
        if service is None:
            return self._err("订阅服务未初始化", 5001)
        try:
            page_i = int(page or 1)
            size_i = int(page_size or 50)
        except (TypeError, ValueError):
            return self._err("分页参数非法", 400)
        if page_i < 1 or size_i < 1:
            return self._err("分页参数非法", 400)
        try:
            return self._ok(service.list_hits(
                str(sub_id), status=str(status or ""), page=page_i, page_size=size_i
            ))
        except SubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    # ------------------------------------------------------------------
    # 网盘 / 本地目录浏览 API（目录选择器）
    # ------------------------------------------------------------------
    @staticmethod
    def _local_quick_roots() -> List[Dict[str, str]]:
        """动态探测实际存在且可读的通用容器挂载点。"""
        roots: List[Dict[str, str]] = []
        for candidate in LOCAL_DIR_QUICK_ROOT_CANDIDATES:
            try:
                if not os.path.isdir(candidate):
                    continue
                if not os.access(candidate, os.R_OK | os.X_OK):
                    continue
            except Exception:
                continue
            name = "/" if candidate == "/" else os.path.basename(candidate.rstrip("/")) or candidate
            roots.append({"name": name, "path": candidate})
        return roots

    @staticmethod
    def _local_browse_breadcrumbs(current_path: str) -> List[Dict[str, str]]:
        crumbs: List[Dict[str, str]] = [{"name": "/", "path": "/"}]
        acc = ""
        for segment in [seg for seg in current_path.split("/") if seg]:
            acc = f"{acc}/{segment}"
            crumbs.append({"name": segment, "path": acc})
        return crumbs

    def api_browse_cloud(
        self,
        account_id: Optional[str] = None,
        provider: Optional[str] = None,
        parent_id: Any = "0",
        path: Any = "/",
        limit: Any = 200,
        offset: Any = 0,
    ) -> Dict[str, Any]:
        """浏览网盘目录（仅返回文件夹），支持分页与排序回退。"""
        if isinstance(account_id, dict):
            req = account_id
            account_id = req.get("account_id")
            provider = req.get("provider", provider)
            parent_id = req.get("parent_id", parent_id)
            path = req.get("path", path)
            limit = req.get("limit", limit)
            offset = req.get("offset", offset)
        try:
            limit_i = int(limit if limit not in (None, "") else 200)
            offset_i = int(offset if offset not in (None, "") else 0)
        except (TypeError, ValueError):
            return self._err("分页参数非法", 400)
        if limit_i < 1 or limit_i > 500:
            limit_i = max(1, min(500, limit_i))
        if offset_i < 0:
            offset_i = 0
        provider_param = str(provider or "").strip()
        if provider_param.lower() in {"", "115", "p115"}:
            provider_norm = "p115" if provider_param else ""
        else:
            provider_norm = provider_param

        account = None
        if account_id not in (None, ""):
            account = self._find_account(str(account_id))
            if account is None:
                return self._err("未找到指定账号", 4404, {"account_id": str(account_id)})
        else:
            candidates = [
                acc for acc in list(_field(self._config, "accounts", []) or [])
                if bool(_field(acc, "enabled", True))
            ]
            for acc in candidates:
                acc_provider = str(_field(acc, "provider", "p115") or "p115")
                if provider_norm and acc_provider != provider_norm:
                    continue
                auth = _field(acc, "auth", None)
                if str(_field(auth, "cookie", "") or "").strip():
                    account = acc
                    break
            if account is None and candidates:
                if provider_norm:
                    account = next(
                        (acc for acc in candidates if str(_field(acc, "provider", "p115") or "p115") == provider_norm),
                        None,
                    )
                else:
                    account = candidates[0]
            if account is None:
                return self._err("未找到可用的网盘账号", 4404, {"account_id": "", "dirs": []})

        account_id_str = str(_field(account, "id", "") or account_id or "")
        account_provider = str(_field(account, "provider", "p115") or "p115")
        if provider_norm and provider_norm != account_provider:
            return self._err(f"账号 {account_id_str} 不支持网盘类型 {provider_norm}", 400)
        account_name = str(_field(account, "name", "") or account_id_str)
        provider_obj, session = self._get_provider_status(account)
        if provider_obj is None:
            return self._err("网盘驱动未初始化", 5001)
        if session is None or not getattr(session, "authenticated", False):
            return self._err("账号会话未认证或 Cookie 无效", 4001, {"account_id": account_id_str})
        list_dirs = getattr(provider_obj, "list_dirs", None)
        if not callable(list_dirs):
            return self._err("当前驱动不支持目录列举", 5001, {"account_id": account_id_str})
        try:
            result = list_dirs(
                session,
                parent_id=str(parent_id if parent_id not in (None, "") else "0"),
                path=str(path or "/"),
                limit=limit_i,
                offset=offset_i,
            )
        except ProviderAuthError as exc:
            return self._err(str(exc) or "Cookie 已失效", 4001, {"account_id": account_id_str})
        except ProviderRiskControlError as exc:
            return self._err(str(exc) or "115 风控拦截", 429, {"account_id": account_id_str})
        except ProviderError as exc:
            return self._err(str(exc), 5002, {"account_id": account_id_str})
        except Exception as exc:
            return self._err(f"目录列举失败: {type(exc).__name__}: {exc}", 5001, {"account_id": account_id_str})

        current_id_default = str(parent_id if parent_id not in (None, "") else "0")
        data: Dict[str, Any] = {
            "provider": str(getattr(provider_obj, "provider_id", "") or account_provider),
            "account_id": account_id_str,
            "account_name": account_name,
            "current_id": current_id_default,
            "current_path": str(path or "/"),
            "parent_id": "0" if current_id_default == "0" else current_id_default,
            "breadcrumbs": [],
            "dirs": [],
            "total": 0,
            "has_more": False,
            "offset": offset_i,
            "limit": limit_i,
        }
        provider_parent_id: Optional[str] = None
        if isinstance(result, dict):
            if result.get("parent_id") not in (None, ""):
                provider_parent_id = str(result.get("parent_id"))
            for key in (
                "current_id", "current_path", "breadcrumbs", "dirs",
                "total", "has_more", "offset", "limit", "provider", "account_id", "account_name",
            ):
                if key in result and result[key] is not None:
                    data[key] = result[key]
        current_id_val = str(data.get("current_id") or current_id_default)
        breadcrumbs_val = data.get("breadcrumbs") if isinstance(data.get("breadcrumbs"), list) else []
        resolved_parent_id = provider_parent_id
        if resolved_parent_id in (None, ""):
            if current_id_val == "0":
                resolved_parent_id = "0"
            elif len(breadcrumbs_val) >= 2 and isinstance(breadcrumbs_val[-2], dict):
                resolved_parent_id = str(breadcrumbs_val[-2].get("id") or "0")
            else:
                resolved_parent_id = "0"
        if current_id_val != "0" and resolved_parent_id == current_id_val:
            resolved_parent_id = "0"
        data["current_id"] = current_id_val
        data["parent_id"] = resolved_parent_id or "0"
        _LOGGER.info(
            "PanHub 目录浏览: op=cloud_browse provider=%s account_id=%s items=%d",
            str(data.get("provider") or account_provider),
            account_id_str,
            len(data.get("dirs") or []),
        )
        return self._ok(data)

    def api_browse_local(self, path: Any = "/") -> Dict[str, Any]:
        """安全浏览服务器本地目录（仅返回目录，严格拦截非法路径）。"""
        if isinstance(path, dict):
            path = path.get("path", "/")
        try:
            current = _normalize_local_browse_path(path)
        except ValueError as exc:
            return self._err(
                f"非法路径: {exc}",
                400,
                {"current_path": "", "dirs": [], "quick_roots": self._local_quick_roots()},
            )
        quick_roots = self._local_quick_roots()
        try:
            if not os.path.exists(current):
                return self._err(
                    "目录不存在",
                    4404,
                    {"current_path": current, "parent_path": "/", "breadcrumbs": [],
                     "dirs": [], "quick_roots": quick_roots},
                )
            if not os.path.isdir(current):
                return self._err(
                    "目标路径不是目录",
                    400,
                    {"current_path": current, "parent_path": "/", "breadcrumbs": [],
                     "dirs": [], "quick_roots": quick_roots},
                )
        except (OSError, ValueError) as exc:
            return self._err(f"目录不可访问: {exc}", 403, {"current_path": current, "dirs": []})
        dirs: List[Dict[str, str]] = []
        try:
            with os.scandir(current) as iterator:
                entries = list(iterator)
        except PermissionError:
            return self._err(
                "无权限访问该目录",
                403,
                {"current_path": current, "parent_path": "/",
                 "breadcrumbs": self._local_browse_breadcrumbs(current),
                 "dirs": [], "quick_roots": quick_roots},
            )
        except OSError as exc:
            return self._err(
                f"目录读取失败: {exc}",
                403,
                {"current_path": current, "parent_path": "/",
                 "breadcrumbs": self._local_browse_breadcrumbs(current),
                 "dirs": [], "quick_roots": quick_roots},
            )
        for entry in entries:
            try:
                name = str(getattr(entry, "name", "") or "")
                if not name or "\x00" in name:
                    continue
                if not entry.is_dir():
                    continue
                full_path = f"/{name}" if current == "/" else f"{current.rstrip('/')}/{name}"
                # 真实存在的目录若不可读则安全跳过；隐藏 MockEntry 无真实路径时不做存在性误判
                try:
                    if os.path.exists(full_path) and not os.access(full_path, os.R_OK | os.X_OK):
                        continue
                except Exception:
                    continue
                dirs.append({"name": name, "path": full_path})
            except (PermissionError, OSError, ValueError):
                continue
            except Exception:
                continue
        dirs.sort(key=lambda item: item["name"].lower())
        parent_path = "/" if current == "/" else (os.path.dirname(current) or "/")
        _LOGGER.info("PanHub 目录浏览: op=local_browse provider=local items=%d", len(dirs))
        return self._ok({
            "current_path": current,
            "parent_path": parent_path,
            "breadcrumbs": self._local_browse_breadcrumbs(current),
            "dirs": dirs,
            "quick_roots": quick_roots,
        })

    # ------------------------------------------------------------------
    # 影视榜单发现与海报安全代理 API
    # ------------------------------------------------------------------
    def api_discover_meta(self) -> Dict[str, Any]:
        """获取豆瓣/TMDB 实时榜单筛选元数据。"""
        try:
            return self._ok(get_discover_meta(self._config))
        except Exception as exc:
            return self._err(f"获取筛选元数据失败: {type(exc).__name__}: {exc}", 5001)

    def _mark_subscribed(self, items: List[Dict[str, Any]]) -> None:
        if not items:
            return
        fields = ("douban_id", "tmdb_id", "title")

        def text(row, key):
            return str(row.get(key) or "").strip().casefold()

        index: dict[tuple[str, str, str], list[dict]] = {}
        store = self._store
        complete = True
        page = 1
        while store is not None:
            try:
                batch, total = store.list_subscriptions(page=page, page_size=200)
            except Exception:
                complete = False
                break
            for sub in batch or []:
                for field in fields:
                    value = text(sub, field)
                    if value:
                        index.setdefault((text(sub, "media_type"), field, value), []).append(sub)
            if not batch or page * 200 >= int(total or 0):
                break
            page += 1

        for item in items:
            if not isinstance(item, dict):
                continue
            ids = {field: text(item, field) for field in fields[:2] if text(item, field)}
            year = text(item, "year")
            matches = {}
            for field in fields:
                for sub in index.get((text(item, "media_type"), field, text(item, field)), []):
                    if any(text(sub, key) not in ("", value) for key, value in ids.items()):
                        continue
                    sub_year = text(sub, "year")
                    if field == "title" and year and sub_year and year != sub_year:
                        continue
                    sub_id = str(sub.get("id") or "")
                    if sub_id:
                        matches[sub_id] = matches.get(sub_id, False) or (
                            field != "title" or bool(year and sub_year == year)
                        )
            item["subscribed"] = bool(matches)
            # 同名但无年份、或匹配到多个订阅时不从海报直接执行删除。
            item["subscription_id"] = (
                next(iter(matches)) if complete and len(matches) == 1 and any(matches.values()) else None
            )

    def api_discover(
        self,
        source: Any = "douban",
        media_type: Any = "movie",
        region: Any = "all",
        year: Any = "all",
        year_min: Any = None,
        year_max: Any = None,
        min_rating: Any = 0,
        genre: Any = "all",
        sort: Any = "hot",
        page: Any = 1,
        page_size: Any = 30,
    ) -> Dict[str, Any]:
        """筛选豆瓣 / TMDB 影视榜单，标注订阅状态和 Emby 媒体库名称。"""
        service = self._discover_service
        if service is None:
            try:
                service = DiscoverService(self._config)
                self._discover_service = service
            except Exception as exc:
                return self._err(f"发现服务未初始化: {exc}", 5001)
        try:
            result = service.query(
                source=str(source or "douban"),
                media_type=str(media_type or "movie"),
                region=str(region or "all"),
                year=year,
                year_min=year_min,
                year_max=year_max,
                min_rating=min_rating,
                genre=str(genre or "all"),
                sort=str(sort or "hot"),
                page=page,
                page_size=page_size,
            )
        except Exception as exc:
            code = int(getattr(exc, "code", 0) or 4504)
            return self._err(getattr(exc, "message", None) or str(exc), code)
        items = result.get("items") or []
        self._mark_subscribed(items)
        if items:
            self._emby_library_labels.annotate(items, self._resolve_effective_emby_safe())
        return self._ok(result)

    def api_poster_proxy(self, url: Any = "") -> Any:
        """公开只读海报图片代理（严格白名单 + SSRF 防护 + 5MB 上限）。"""
        target = url.get("url", "") if isinstance(url, dict) else url
        try:
            content, media_type = fetch_poster_image(target, config=self._config)
        except PosterProxyError as exc:
            return self._err(exc.message, exc.status_code)
        except Exception as exc:
            return self._err(f"海报代理失败: {type(exc).__name__}: {exc}", 5001)
        headers = {
            "Cache-Control": "public, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        }
        if FastAPIResponse is not None:
            try:
                return FastAPIResponse(content=content, media_type=media_type, headers=headers)
            except Exception:
                pass
        return self._ok({"content": content, "media_type": media_type, "headers": headers})

    def api_charts_catalog(self) -> Dict[str, Any]:
        """获取豆瓣/TMDB 榜单目录与配置状态。"""
        service = self._chart_service
        if service is None:
            return self._err("榜单服务未初始化", 5001)
        try:
            return self._ok(service.catalog())
        except Exception as exc:
            return self._domain_error(exc)

    def api_charts_preview(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """预览指定榜单（按年份区间、最低评分等过滤，不落库）。"""
        if not isinstance(payload, dict):
            return self._err("请求体必须为 JSON 对象", 400)
        service = self._chart_service
        if service is None:
            return self._err("榜单服务未初始化", 5001)
        filters = payload.get("filters")
        if filters is not None and not isinstance(filters, dict):
            return self._err("filters 必须为对象", 400)
        try:
            limit = int(payload.get("limit") or 20)
        except (TypeError, ValueError):
            return self._err("limit 参数非法", 400)
        try:
            result = service.preview(
                str(payload.get("source") or ""),
                str(payload.get("chart_key") or ""),
                media_type=str(payload.get("media_type") or "all"),
                limit=limit,
                filters=dict(filters or {}),
            )
            return self._ok(result)
        except ChartSubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_list_chart_subscriptions(
        self,
        enabled: Any = None,
        source: Optional[str] = None,
    ) -> Dict[str, Any]:
        """列出榜单订阅规则。"""
        service = self._chart_service
        if service is None:
            return self._err("榜单服务未初始化", 5001)
        try:
            return self._ok(service.list_subscriptions(
                enabled=self._optional_bool(enabled),
                source=str(source or ""),
            ))
        except ChartSubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_create_chart_subscription(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """创建榜单订阅规则。"""
        if not isinstance(payload, dict):
            return self._err("请求体必须为 JSON 对象", 400)
        service = self._chart_service
        if service is None:
            return self._err("榜单服务未初始化", 5001)
        try:
            chart = service.create(dict(payload))
            return self._ok({"subscription": chart})
        except ChartSubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_update_chart_subscription(self, chart_id: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """局部更新榜单订阅规则。"""
        if not isinstance(payload, dict):
            return self._err("请求体必须为 JSON 对象", 400)
        service = self._chart_service
        if service is None:
            return self._err("榜单服务未初始化", 5001)
        try:
            chart = service.update(str(chart_id), dict(payload))
            return self._ok({"subscription": chart})
        except ChartSubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_delete_chart_subscription(self, chart_id: str) -> Dict[str, Any]:
        """删除榜单订阅规则。"""
        service = self._chart_service
        if service is None:
            return self._err("榜单服务未初始化", 5001)
        try:
            deleted = bool(service.delete(str(chart_id)))
        except Exception as exc:
            return self._domain_error(exc)
        if not deleted:
            return self._err("榜单订阅不存在", 4404)
        return self._ok({"deleted": True})

    def api_run_chart_subscription(self, chart_id: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """立即抓取单个榜单规则并写入同步日志。"""
        service = self._chart_service
        if service is None:
            return self._err("榜单服务未初始化", 5001)
        request = payload if isinstance(payload, dict) else {}
        try:
            result = service.run_one(
                str(chart_id),
                force=bool(request.get("force", False)),
                run_after_sync=self._optional_bool(request.get("run_after_sync")),
            )
            return self._ok(result)
        except ChartSubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_sync_charts(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """批量同步启用榜单规则。"""
        service = self._chart_service
        if service is None:
            return self._err("榜单服务未初始化", 5001)
        request = payload if isinstance(payload, dict) else {}
        ids_raw = request.get("ids")
        if ids_raw is not None and not isinstance(ids_raw, list):
            return self._err("ids 必须为数组", 400)
        ids = [str(item) for item in (ids_raw or []) if str(item).strip()] if ids_raw is not None else None
        try:
            result = service.sync(
                ids=ids,
                source=str(request.get("source") or ""),
                force=bool(request.get("force", False)),
                run_after_sync=self._optional_bool(request.get("run_after_sync")),
            )
            return self._ok({
                "logs": result.get("logs") or [],
                "summary": result.get("summary") or {},
            })
        except ChartSubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    def api_chart_logs(
        self,
        chart_id: Optional[str] = None,
        source: Optional[str] = None,
        status: Optional[str] = None,
        page: Any = 1,
        page_size: Any = 50,
    ) -> Dict[str, Any]:
        """分页查询榜单同步日志。"""
        service = self._chart_service
        if service is None:
            return self._err("榜单服务未初始化", 5001)
        try:
            page_i = int(page or 1)
            size_i = int(page_size or 50)
        except (TypeError, ValueError):
            return self._err("分页参数非法", 400)
        if page_i < 1 or size_i < 1:
            return self._err("分页参数非法", 400)
        try:
            return self._ok(service.logs(
                chart_id=str(chart_id or ""),
                source=str(source or ""),
                status=str(status or ""),
                page=page_i,
                page_size=size_i,
            ))
        except ChartSubscriptionError as exc:
            return self._domain_error(exc)
        except Exception as exc:
            return self._domain_error(exc)

    # ------------------------------------------------------------------
    # 配置读取 / 保存 API（兼容前端显式调用）
    # ------------------------------------------------------------------
    def api_get_config(self) -> Dict[str, Any]:
        """获取脱敏后的插件配置（含只读 TMDB 宿主配置状态）。"""
        try:
            status = tmdb_host_status(resolve_tmdb_settings(self._config))
        except Exception:
            status = tmdb_host_status(False)
        return self._ok({
            "config": self._public_config(),
            "enabled": bool(self._enabled),
            "tmdb_host_status": status,
            "host_emby": self._host_emby_status_data(),
        })

    def api_save_config(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """保存并重新加载插件配置（保留未重新填写的敏感凭据）。"""
        request = payload if isinstance(payload, dict) else {}
        if isinstance(request.get("config"), dict) and len(request) <= 2:
            request = request["config"]
        merged = self._merge_incoming_config(request)
        validation_error = self._validate_config_dict(merged)
        if validation_error:
            _LOGGER.warning("PanHub 配置校验失败，已拒绝保存: %s", validation_error)
            return self._err(f"配置校验失败: {validation_error}", 400)
        self.init_plugin(merged)
        self._persist_config()
        message = "配置已保存并生效"
        return self._ok({"saved": True, "config": self._public_config(), "message": message}, msg=message)

    # ------------------------------------------------------------------
    # MoviePilot v3 扩展点
    # ------------------------------------------------------------------
    @staticmethod
    def get_render_mode() -> Tuple[str, str]:
        """声明前端使用 Vue 模块联邦模式渲染。"""
        return "vue", "dist/assets"

    def get_form(self) -> Tuple[Optional[List[dict]], Dict[str, Any]]:
        """Vue 联邦模式：表单 JSON 返回 None，同时给出默认配置字典。"""
        return None, self._default_config_dict()

    def get_page(self) -> Optional[List[dict]]:
        """Vue 联邦模式：详情页由前端组件渲染，无需后端页面 JSON。"""
        return None

    def get_api(self) -> List[Dict[str, Any]]:
        """返回前端与外部调用所需的完整插件 API 路由清单。"""
        return [
            {
                "path": "/overview",
                "endpoint": self.api_overview,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取仪表板与详情页聚合状态",
            },
            {
                "path": "/config",
                "endpoint": self.api_get_config,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取脱敏插件配置",
            },
            {
                "path": "/host/emby",
                "endpoint": self.api_get_host_emby,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取脱敏后的 MoviePilot 宿主 Emby 列表与当前解析状态",
            },
            {
                "path": "/config",
                "endpoint": self.api_save_config,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "保存并重新加载插件配置",
            },
            {
                "path": "/accounts",
                "endpoint": self.api_list_accounts,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取多网盘账号列表（凭据脱敏）",
            },
            {
                "path": "/accounts/{account_id}/cookie",
                "endpoint": self.api_import_cookie,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "导入或更新账号 Cookie 并校验",
            },
            {
                "path": "/accounts/{account_id}/refresh",
                "endpoint": self.api_refresh_account,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "刷新账号信息与空间配额",
            },
            {
                "path": "/accounts/{account_id}",
                "endpoint": self.api_delete_account,
                "methods": ["DELETE"],
                "auth": "bear",
                "summary": "移除账号配置（不删除远端文件）",
            },
            {
                "path": "/auth/p115/qrcode",
                "endpoint": self.api_generate_qr,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "生成 115 扫码登录二维码",
            },
            {
                "path": "/auth/p115/qrcode/{session_id}",
                "endpoint": self.api_poll_qr,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "轮询 115 扫码登录状态",
            },
            {
                "path": "/auth/p115/qrcode/{session_id}/cancel",
                "endpoint": self.api_cancel_qr,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "取消 115 扫码登录会话",
            },
            {
                "path": "/checkin/p115",
                "endpoint": self.api_checkin,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "手动触发 115 签到",
            },
            {
                "path": "/checkin/history",
                "endpoint": self.api_checkin_history,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "查询最近签到历史",
            },
            {
                "path": "/sync/strm",
                "endpoint": self.api_trigger_sync,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "触发全量或增量 STRM 同步",
            },
            {
                "path": "/sync/status",
                "endpoint": self.api_sync_status,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取当前与最近同步任务状态",
            },
            {
                "path": "/sync/strm/cancel",
                "endpoint": self.api_cancel_sync,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "取消正在执行的 STRM 同步任务",
            },
            {
                "path": "/strm/mappings",
                "endpoint": self.api_list_mappings,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "读取 STRM 目录映射配置",
            },
            {
                "path": "/strm/mappings/test",
                "endpoint": self.api_test_mapping,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "校验 STRM 映射路径可达性与可写性",
            },
            {
                "path": "/life-events/status",
                "endpoint": self.api_life_events_status,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取生活事件监听状态",
            },
            {
                "path": "/life-events/start",
                "endpoint": self.api_start_life_events,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "启动生活事件监听",
            },
            {
                "path": "/life-events/stop",
                "endpoint": self.api_stop_life_events,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "停止生活事件监听",
            },
            {
                "path": "/media-refresh/status",
                "endpoint": self.api_media_refresh_status,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取媒体库局部刷新状态",
            },
            {
                "path": "/media-refresh/run",
                "endpoint": self.api_run_media_refresh,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "手动触发媒体库刷新",
            },
            {
                "path": "/media-refresh/test",
                "endpoint": self.api_test_media_refresh,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "测试媒体服务器/Webhook 连通性",
            },
            {
                "path": "/assets/stats",
                "endpoint": self.api_assets_stats,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取资产统计汇总",
            },
            {
                "path": "/assets",
                "endpoint": self.api_list_assets,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "分页查询资产列表",
            },
            {
                "path": "/assets/{asset_id}",
                "endpoint": self.api_asset_detail,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "查询单条资产详情",
            },
            {
                "path": "/direct-link/{token}",
                "endpoint": self.api_direct_link,
                "methods": ["GET"],
                "auth": "none",
                "allow_anonymous": True,
                "summary": "校验 HMAC 签名并解析 302 直链跳转/流式代理",
            },
            {
                "path": "/direct-link/issue",
                "endpoint": self.api_issue_direct_link,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "为指定资产签发短时签名直链",
            },
            {
                "path": "/gateway/status",
                "endpoint": self.api_gateway_status,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取 302 网关脱敏状态与缓存统计",
            },
            {
                "path": "/gateway/cache/clear",
                "endpoint": self.api_clear_gateway_cache,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "清空 302 直链缓存",
            },
            {
                "path": "/mediawarp/status",
                "endpoint": self.api_mediawarp_status,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取 MediaWarp 托管状态",
            },
            {
                "path": "/mediawarp/start",
                "endpoint": self.api_mediawarp_start,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "启动 MediaWarp 托管",
            },
            {
                "path": "/mediawarp/stop",
                "endpoint": self.api_mediawarp_stop,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "停止 MediaWarp 托管",
            },
            {
                "path": "/mediawarp/restart",
                "endpoint": self.api_mediawarp_restart,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "重启 MediaWarp 托管",
            },
            {
                "path": "/mediawarp/config/render",
                "endpoint": self.api_mediawarp_config_render,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "渲染脱敏的 MediaWarp 配置预览",
            },
            {
                "path": "/mediawarp/config/preview",
                "endpoint": self.api_mediawarp_config_render,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "渲染脱敏的 MediaWarp 配置预览（render 别名）",
            },
            {
                "path": "/mediawarp/config/apply",
                "endpoint": self.api_mediawarp_config_apply,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "校验并应用 MediaWarp 配置",
            },
            # ---- Phase 2: 搜索 ----
            {
                "path": "/search/options",
                "endpoint": self.api_search_options,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取搜索源、网盘类型与结果上限选项",
            },
            {
                "path": "/search/query",
                "endpoint": self.api_search_query,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "执行跨源关键词搜索（年份仅后置过滤）",
            },
            {
                "path": "/search/check-links",
                "endpoint": self.api_search_check_links,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "批量检测网盘分享链接有效性",
            },
            {
                "path": "/search/parse-link",
                "endpoint": self.api_search_parse_link,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "解析分享链接提取网盘类型/分享码/提取码",
            },
            {
                "path": "/search/cache/clear",
                "endpoint": self.api_search_cache_clear,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "清空搜索结果缓存",
            },
            # ---- Phase 2: 转存 ----
            {
                "path": "/transfer/options",
                "endpoint": self.api_transfer_options,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取可转存账号与默认目标目录配置",
            },
            {
                "path": "/transfer/preview",
                "endpoint": self.api_transfer_preview,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "预览分享链接内容（文件列表）",
            },
            {
                "path": "/transfer/execute",
                "endpoint": self.api_transfer_execute,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "执行转存并写入转存历史",
            },
            {
                "path": "/transfer/history",
                "endpoint": self.api_transfer_history,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "分页查询转存历史",
            },
            {
                "path": "/transfer/history/{record_id}",
                "endpoint": self.api_transfer_history_detail,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "查询单条转存历史详情",
            },
            {
                "path": "/transfer/history/{record_id}/retry",
                "endpoint": self.api_transfer_history_retry,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "重试指定转存记录",
            },
            {
                "path": "/transfer/history/{record_id}",
                "endpoint": self.api_transfer_history_delete,
                "methods": ["DELETE"],
                "auth": "bear",
                "summary": "删除转存历史记录（不删除网盘文件）",
            },
            # ---- Phase 2: 独立订阅 ----
            {
                "path": "/subscriptions",
                "endpoint": self.api_list_subscriptions,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "分页列出独立订阅",
            },
            {
                "path": "/subscriptions",
                "endpoint": self.api_create_subscription,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "创建独立订阅",
            },
            {
                "path": "/subscriptions/run",
                "endpoint": self.api_run_subscriptions,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "批量执行订阅",
            },
            {
                "path": "/subscriptions/{sub_id}",
                "endpoint": self.api_get_subscription,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取订阅详情与最近命中",
            },
            {
                "path": "/subscriptions/{sub_id}",
                "endpoint": self.api_update_subscription,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "局部更新独立订阅",
            },
            {
                "path": "/subscriptions/{sub_id}",
                "endpoint": self.api_update_subscription,
                "methods": ["PUT"],
                "auth": "bear",
                "summary": "更新独立订阅（PUT 别名）",
            },
            {
                "path": "/subscriptions/{sub_id}",
                "endpoint": self.api_update_subscription,
                "methods": ["PATCH"],
                "auth": "bear",
                "summary": "局部更新独立订阅（PATCH 别名）",
            },
            {
                "path": "/subscriptions/{sub_id}",
                "endpoint": self.api_delete_subscription,
                "methods": ["DELETE"],
                "auth": "bear",
                "summary": "删除独立订阅",
            },
            {
                "path": "/subscriptions/{sub_id}/run",
                "endpoint": self.api_run_subscription,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "立即执行单个订阅搜索与转存",
            },
            {
                "path": "/subscriptions/{sub_id}/hits",
                "endpoint": self.api_subscription_hits,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "分页查询订阅命中记录",
            },
            # ---- v0.4.0: 目录选择器（网盘 / 本地） ----
            {
                "path": "/browse/cloud",
                "endpoint": self.api_browse_cloud,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "浏览网盘目录（仅返回文件夹）",
            },
            {
                "path": "/browse/local",
                "endpoint": self.api_browse_local,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "安全浏览服务器本地目录（仅返回文件夹）",
            },
            # ---- v0.3.0: 影视榜单发现与海报代理 ----
            {
                "path": "/discover/meta",
                "endpoint": self.api_discover_meta,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取豆瓣/TMDB 榜单筛选元数据",
            },
            {
                "path": "/discover",
                "endpoint": self.api_discover,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "实时多维筛选豆瓣/TMDB 网盘榜单",
            },
            {
                "path": "/poster-proxy",
                "endpoint": self.api_poster_proxy,
                "methods": ["GET"],
                "auth": "none",
                "allow_anonymous": True,
                "summary": "公开只读海报图片安全代理（域名白名单 + SSRF 防护）",
            },
            # ---- Phase 2: 榜单订阅 ----
            {
                "path": "/charts/catalog",
                "endpoint": self.api_charts_catalog,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取豆瓣/TMDB 榜单目录",
            },
            {
                "path": "/charts/preview",
                "endpoint": self.api_charts_preview,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "预览榜单内容（按年份区间/最低评分过滤）",
            },
            {
                "path": "/charts/subscriptions",
                "endpoint": self.api_list_chart_subscriptions,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "列出榜单订阅规则",
            },
            {
                "path": "/charts/subscriptions",
                "endpoint": self.api_create_chart_subscription,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "创建榜单订阅规则",
            },
            {
                "path": "/charts/subscriptions/{chart_id}",
                "endpoint": self.api_update_chart_subscription,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "局部更新榜单订阅规则",
            },
            {
                "path": "/charts/subscriptions/{chart_id}",
                "endpoint": self.api_delete_chart_subscription,
                "methods": ["DELETE"],
                "auth": "bear",
                "summary": "删除榜单订阅规则",
            },
            {
                "path": "/charts/subscriptions/{chart_id}/run",
                "endpoint": self.api_run_chart_subscription,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "立即抓取单个榜单规则",
            },
            {
                "path": "/charts/sync",
                "endpoint": self.api_sync_charts,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "批量同步启用榜单规则",
            },
            {
                "path": "/charts/logs",
                "endpoint": self.api_chart_logs,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "分页查询榜单同步日志",
            },
            # ---- v0.6.0 Phase 3: 安全级联同步删除 ----
            {
                "path": "/cascade-delete/status",
                "endpoint": self.api_cascade_delete_status,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取安全级联删除状态与熔断器统计",
            },
            {
                "path": "/cascade-delete/logs",
                "endpoint": self.api_cascade_delete_logs,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "分页查询级联删除审计日志",
            },
            {
                "path": "/cascade-delete/dry-run",
                "endpoint": self.api_cascade_delete_dry_run,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "只读 Dry-Run 演练级联删除预览计划",
            },
            {
                "path": "/cascade-delete/reset-breaker",
                "endpoint": self.api_cascade_delete_reset_breaker,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "手动解除级联删除滑动窗口熔断器",
            },
            {
                "path": "/cascade-delete/webhook/emby",
                "endpoint": self.api_cascade_delete_webhook_emby,
                "methods": ["POST"],
                "auth": "none",
                "allow_anonymous": True,
                "summary": "Emby/MoviePilot Webhook 回调入口（强制共享密钥校验）",
            },
        ]

    @staticmethod
    def _cron_valid(expression: str) -> bool:
        """粗略校验五段式 Crontab 表达式合法性。"""
        text = str(expression or "").strip()
        if not text:
            return False
        parts = text.split()
        if len(parts) != 5:
            return False
        try:
            for part in parts:
                int(part)
            return True
        except ValueError:
            return True

    @classmethod
    def _make_cron_trigger(cls, cron: str, default: str) -> Any:
        """根据 Crontab 生成 APScheduler 触发器；无 APScheduler 时返回字典描述。"""
        expression = str(cron or "").strip()
        if not cls._cron_valid(expression):
            expression = default
        if _CronTrigger is not None:
            try:
                return _CronTrigger.from_crontab(expression)
            except Exception:
                try:
                    return _CronTrigger.from_crontab(default)
                except Exception:
                    pass
        return {"type": "cron", "cron": expression}

    def get_service(self) -> List[Dict[str, Any]]:
        """返回全量同步、增量同步与每日自动签到定时服务定义。"""
        if not self._enabled:
            return []
        sync_cfg = _field(self._config, "sync", None)
        full_cron = str(_field(sync_cfg, "cron", _DEFAULT_FULL_CRON) or _DEFAULT_FULL_CRON)
        raw_sync = self._raw_config.get("sync") if isinstance(self._raw_config.get("sync"), dict) else {}
        incremental_cron = str(
            _field(sync_cfg, "incremental_cron", "") or raw_sync.get("incremental_cron") or _DEFAULT_INCREMENTAL_CRON
        )
        checkin_cron = _DEFAULT_CHECKIN_CRON
        for account in list(_field(self._config, "accounts", []) or []):
            checkin = _field(account, "checkin", None)
            if bool(_field(checkin, "enabled", True)):
                candidate = str(_field(checkin, "cron", "") or "")
                if candidate:
                    checkin_cron = candidate
                    break
        services: List[Dict[str, Any]] = []
        if bool(_field(sync_cfg, "full_enabled", True)):
            services.append({
                "id": "PanHub_FullSync",
                "name": "PanHub 全量 STRM 同步",
                "trigger": self._make_cron_trigger(full_cron, _DEFAULT_FULL_CRON),
                "func": self.run_full_sync_job,
                "kwargs": {},
            })
        if bool(_field(sync_cfg, "incremental_enabled", True)):
            services.append({
                "id": "PanHub_IncrementalSync",
                "name": "PanHub 增量 STRM 同步",
                "trigger": self._make_cron_trigger(incremental_cron, _DEFAULT_INCREMENTAL_CRON),
                "func": self.run_incremental_sync_job,
                "kwargs": {},
            })
        services.append({
            "id": "PanHub_DailyCheckin",
            "name": "PanHub 每日自动签到",
            "trigger": self._make_cron_trigger(checkin_cron, _DEFAULT_CHECKIN_CRON),
            "func": self.run_daily_checkin_job,
            "kwargs": {},
        })
        sub_cfg = _field(self._config, "subscriptions", None)
        if bool(_field(sub_cfg, "enabled", True)):
            sub_cron = str(_field(sub_cfg, "cron", "0 * * * *") or "0 * * * *")
            services.append({
                "id": "PanHub_SubscriptionRun",
                "name": "PanHub 独立订阅自动追更",
                "trigger": self._make_cron_trigger(sub_cron, "0 * * * *"),
                "func": self.run_subscriptions_job,
                "kwargs": {},
            })
        charts_cfg = _field(self._config, "charts", None)
        if bool(_field(charts_cfg, "enabled", False)):
            charts_cron = str(_field(charts_cfg, "cron", "0 8 * * *") or "0 8 * * *")
            services.append({
                "id": "PanHub_ChartSync",
                "name": "PanHub 榜单订阅自动同步",
                "trigger": self._make_cron_trigger(charts_cron, "0 8 * * *"),
                "func": self.run_chart_sync_job,
                "kwargs": {},
            })
        return services

    def run_full_sync_job(self) -> Dict[str, Any]:
        """定时任务入口：触发全量 STRM 同步。"""
        return self.api_trigger_sync({"mode": "full", "force": True})

    def run_incremental_sync_job(self) -> Dict[str, Any]:
        """定时任务入口：触发增量 STRM 同步。"""
        return self.api_trigger_sync({"mode": "incremental", "force": False})

    def run_daily_checkin_job(self) -> Dict[str, Any]:
        """定时任务入口：对全部启用账号执行每日自动签到。"""
        return self._run_checkin_accounts(None)

    def run_subscriptions_job(self) -> Dict[str, Any]:
        """定时任务入口：执行全部启用独立订阅的一轮搜索与转存。"""
        service = getattr(self, "_subscription_service", None)
        if service is None:
            return {"error": "订阅服务未初始化"}
        try:
            return service.run_all(force=False)
        except Exception as exc:
            _LOGGER.warning("PanHub 订阅定时任务执行失败: %s", exc, exc_info=True)
            return {"error": str(exc)}

    def run_chart_sync_job(self) -> Dict[str, Any]:
        """定时任务入口：同步全部启用榜单订阅规则。"""
        service = getattr(self, "_chart_service", None)
        if service is None:
            return {"error": "榜单服务未初始化"}
        try:
            return service.sync(source="", force=False)
        except Exception as exc:
            _LOGGER.warning("PanHub 榜单定时任务执行失败: %s", exc, exc_info=True)
            return {"error": str(exc)}

    def get_sidebar_nav(self) -> List[Dict[str, Any]]:
        """返回 MoviePilot v3 侧边栏整页导航定义（网盘榜单 / 网盘订阅两个启用入口）。"""
        if not self._enabled:
            return []
        return [
            {
                "nav_key": "main",
                "title": "网盘榜单",
                "icon": "mdi-movie-filter-outline",
                "section": "discovery",
                "permission": "discovery",
                "order": 30,
            },
            {
                "nav_key": "subscribe",
                "title": "网盘订阅",
                "icon": "mdi-bookmark-check-outline",
                "section": "subscribe",
                "permission": "subscribe",
                "order": 32,
            },
        ]

    def get_dashboard_meta(self) -> List[Dict[str, str]]:
        """返回仪表板卡片元信息列表。"""
        if not self._enabled:
            return []
        return [
            {"key": "overview", "name": "PanHub 网盘中枢"},
            {"key": "assets", "name": "PanHub 资产统计"},
        ]

    def get_dashboard(self, key: str = "overview", **kwargs: Any) -> Any:
        """返回指定仪表板卡片的布局与属性元信息。"""
        if not self._enabled:
            return None
        cards = {
            "overview": {
                "key": "overview",
                "title": "PanHub 网盘中枢",
                "subtitle": "账号 · STRM · MediaWarp",
                "dashboard": "overview",
            },
            "assets": {
                "key": "assets",
                "title": "PanHub 资产统计",
                "subtitle": "资产总数 · STRM 生成 · 缺失统计",
                "dashboard": "assets",
            },
        }
        attrs = cards.get(str(key or "overview"))
        if attrs is None:
            return None
        layout = {"cols": 12, "sm": 6, "md": 4}
        attrs = {**attrs, "refresh": 30, "border": True}
        return layout, attrs, None

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        """返回远程控制命令入口，提供 /panhub 快捷命令。"""
        event_type: Any = "PluginAction"
        try:
            from app.schemas.types import EventType  # type: ignore

            event_type = EventType.PluginAction
        except Exception:
            pass
        return [
            {
                "cmd": "/panhub",
                "event": event_type,
                "desc": "PanHub 网盘中枢快捷入口（查看状态与触发同步）",
                "category": "网盘中枢",
                "data": {"action": "panhub"},
            }
        ]


__all__ = ["PanHub"]
