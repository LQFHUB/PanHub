# SPDX-License-Identifier: GPL-3.0-or-later
"""MoviePilot 宿主 Emby 媒体服务器配置复用帮助模块。

本模块负责从 MoviePilot v3 宿主配置中读取已配置的 Emby 媒体服务器，
并为 PanHub MediaWarp / 媒体库刷新统一解析当前生效的 Emby 配置。

安全约定：
- ``list_host_emby_servers`` 返回内部使用的真实配置（含 ``apikey``），仅限后端内部使用；
- ``list_host_emby_servers_public`` / ``host_emby_status`` 返回脱敏结果，绝不包含明文密钥；
- 所有宿主模块导入与读取均采用多路径探测并优雅降级，离线环境下返回空列表且不抛异常。
"""
from __future__ import annotations

import importlib
from collections.abc import Mapping
from typing import Any, Optional

_MEDIASERVER_KEY_CANDIDATES = (
    "MediaServers",
    "mediaServers",
    "mediaservers",
    "MEDIASERVERS",
    "media_servers",
)


def _as_mapping(value: Any) -> dict[str, Any]:
    """将 Pydantic 对象 / 字典 / 普通配置对象归一化为字典。"""
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    for method_name in ("model_dump", "dict"):
        method = getattr(value, method_name, None)
        if callable(method):
            try:
                data = method()
            except Exception:
                data = None
            if isinstance(data, Mapping):
                return dict(data)
    try:
        return dict(vars(value))
    except Exception:
        return {}


def _cfg_value(config: Any, name: str, default: Any = None) -> Any:
    """兼容对象 / 字典读取配置字段。"""
    if config is None:
        return default
    if isinstance(config, Mapping):
        value = config.get(name, default)
    else:
        value = getattr(config, name, default)
    return default if value is None else value


def _as_bool(value: Any, default: bool = False) -> bool:
    """将布尔/字符串/数字配置统一转换为布尔值。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("", "0", "false", "no", "off", "disabled"):
            return False
        if text in ("1", "true", "yes", "on", "enabled"):
            return True
        return default
    return bool(value)


def _entries_from_value(value: Any) -> list[Any]:
    """从宿主返回的列表、映射或包装结构中提取原始配置条目。"""
    if value is None:
        return []
    if isinstance(value, Mapping):
        for key in _MEDIASERVER_KEY_CANDIDATES + ("servers", "items", "configs", "data"):
            if key in value:
                return _entries_from_value(value[key])
        # 单个原始配置对象
        single_keys = ("name", "type", "config", "host", "enabled", "apikey", "api_key")
        if any(key in value for key in single_keys):
            return [value]
        # name -> config 映射
        entries: list[Any] = []
        for item in value.values():
            if isinstance(item, Mapping) or hasattr(item, "model_dump") or hasattr(item, "config"):
                entries.append(item)
            elif isinstance(item, (list, tuple)):
                entries.extend(item)
        return entries
    if isinstance(value, (list, tuple, set)):
        return [
            item for item in value
            if isinstance(item, Mapping) or hasattr(item, "model_dump") or hasattr(item, "config")
        ]
    return [value]


def _load_media_servers_key() -> Any:
    """返回宿主 ``SystemConfigKey.MediaServers`` 枚举值（缺失时回退字符串）。"""
    try:
        from app.schemas.types import SystemConfigKey  # type: ignore

        return getattr(SystemConfigKey, "MediaServers", "MediaServers")
    except Exception:
        return "MediaServers"


def _try_collect_service_config_helper() -> list[Any]:
    """优先通过宿主 ServiceConfigHelper 读取媒体服务器配置。"""
    for module_name in (
        "app.runtime.extensions.service",
        "app.helper.service",
        "app.helper.configure",
    ):
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        helper = getattr(module, "ServiceConfigHelper", None)
        if helper is None:
            continue
        getter = getattr(helper, "get_mediaserver_configs", None)
        if callable(getter):
            try:
                entries = _entries_from_value(getter())
            except Exception:
                entries = []
            if entries:
                return entries
        # 兼容通过 get_configs(SystemConfigKey.MediaServers, MediaServerConf) 读取
        get_configs = getattr(helper, "get_configs", None)
        if callable(get_configs):
            try:
                from app.schemas.system import MediaServerConf  # type: ignore

                entries = _entries_from_value(get_configs(_load_media_servers_key(), MediaServerConf))
                if entries:
                    return entries
            except Exception:
                pass
    return []


def _try_collect_mediaserver_helper() -> list[Any]:
    """通过宿主 MediaServerHelper / get_mediaserver_configs 读取媒体服务器配置。"""
    for module_name in (
        "app.application.mediaserver",
        "app.helper.mediaserver",
        "app.helper.media_server",
    ):
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        helper_cls = getattr(module, "MediaServerHelper", None)
        if helper_cls is not None:
            helper = None
            try:
                helper = helper_cls()
            except Exception:
                helper = None
            if helper is not None:
                get_configs = getattr(helper, "get_configs", None)
                if callable(get_configs):
                    for kwargs in ({"include_disabled": True}, {}):
                        try:
                            result = get_configs(**kwargs)
                        except Exception:
                            continue
                        entries = _entries_from_value(result)
                        if entries:
                            return entries
        module_getter = getattr(module, "get_mediaserver_configs", None)
        if callable(module_getter):
            for kwargs in ({"include_disabled": True}, {}):
                try:
                    result = module_getter(**kwargs)
                except Exception:
                    continue
                entries = _entries_from_value(result)
                if entries:
                    return entries
    return []


def _try_collect_system_config() -> list[Any]:
    """通过宿主系统配置服务 / 旧版 settings 读取 MediaServers 配置。"""
    key = _load_media_servers_key()
    for module_name in (
        "app.application.configuration",
        "app.application.settings",
    ):
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        getter = getattr(module, "get_configured_system_config", None)
        if callable(getter):
            try:
                service = getter()
            except Exception:
                service = None
            if service is not None:
                get_method = getattr(service, "get", None)
                if callable(get_method):
                    for query_key in (key, "MediaServers", "mediaservers"):
                        try:
                            entries = _entries_from_value(get_method(query_key))
                        except Exception:
                            entries = []
                        if entries:
                            return entries
                    try:
                        entries = _entries_from_value(get_method())
                    except Exception:
                        entries = []
                    if entries:
                        return entries
    # 旧版 Settings 对象属性路径
    for module_name in (
        "app.core.config",
        "app.runtime.config",
        "app.config",
    ):
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        settings = getattr(module, "settings", None)
        if settings is None:
            continue
        if isinstance(settings, Mapping):
            for attr in _MEDIASERVER_KEY_CANDIDATES:
                if attr in settings:
                    entries = _entries_from_value(settings[attr])
                    if entries:
                        return entries
            continue
        for attr in _MEDIASERVER_KEY_CANDIDATES + ("media_server_configs",):
            if hasattr(settings, attr):
                try:
                    entries = _entries_from_value(getattr(settings, attr))
                except Exception:
                    entries = []
                if entries:
                    return entries
        getter = getattr(settings, "get", None)
        if callable(getter):
            for query_key in (key, "MediaServers", "mediaserver_configs"):
                try:
                    entries = _entries_from_value(getter(query_key))
                except Exception:
                    entries = []
                if entries:
                    return entries
    return []


def _collect_host_emby_configs() -> list[Any]:
    """按兼容性优先级依次探测宿主媒体服务器配置条目。"""
    for loader in (
        _try_collect_service_config_helper,
        _try_collect_mediaserver_helper,
        _try_collect_system_config,
    ):
        try:
            entries = loader()
        except Exception:
            entries = []
        if entries:
            return entries
    return []


def _pick_text(*sources: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    """按给定键名顺序从多个配置映射中读取首个非空字符串。"""
    for key in keys:
        for source in sources:
            value = source.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                return text
    return ""


def _normalize_emby_server(raw: Any) -> Optional[dict[str, Any]]:
    """将宿主媒体服务器配置条目归一化为内部 Emby 实例字典。"""
    data = _as_mapping(raw)
    if not data:
        return None
    nested = _as_mapping(data.get("config"))
    merged = dict(data)
    merged.update(nested)

    server_type = str(
        merged.get("type") or merged.get("server_type") or merged.get("subtype") or ""
    ).strip().lower()
    if server_type and server_type != "emby":
        return None

    name = _pick_text(data, nested, keys=("name", "title", "server_name"))
    host = _pick_text(data, nested, keys=("host", "url", "emby_host", "server_url", "address"))
    apikey = _pick_text(data, nested, keys=("apikey", "api_key", "emby_api_key", "token"))
    play_host = _pick_text(data, nested, keys=("play_host", "playhost", "play_url", "external_host"))
    if not host and not name:
        return None
    enabled = _as_bool(
        merged.get("enabled", merged.get("enable")),
        default=False,
    )
    return {
        "name": name or host,
        "host": host.rstrip("/"),
        "apikey": apikey,
        "play_host": play_host.rstrip("/") if play_host else "",
        "enabled": enabled,
        "type": "emby",
    }


def list_host_emby_servers() -> list[dict[str, Any]]:
    """读取 MoviePilot 宿主已配置的 Emby 实例（内部使用，含真实 apikey）。

    离线环境或宿主模块不可用时返回空列表，不抛出异常。
    """
    try:
        raw_entries = _collect_host_emby_configs()
    except Exception:
        raw_entries = []
    servers: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in raw_entries:
        try:
            server = _normalize_emby_server(raw)
        except Exception:
            server = None
        if not server:
            continue
        dedupe_key = (
            str(server.get("name") or "").lower(),
            str(server.get("host") or "").lower(),
            str(server.get("apikey") or ""),
        )
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        servers.append(server)
    return servers


def list_host_emby_servers_public(host_servers: Optional[Any] = None) -> list[dict[str, Any]]:
    """返回可安全下发给前端的宿主 Emby 脱敏列表（绝不含明文 apikey）。"""
    raw_list = list_host_emby_servers() if host_servers is None else list(host_servers or [])
    result: list[dict[str, Any]] = []
    for raw in raw_list:
        data = _as_mapping(raw)
        if not data:
            continue
        result.append(
            {
                "name": str(data.get("name") or ""),
                "host": str(data.get("host") or ""),
                "play_host": str(data.get("play_host") or ""),
                "enabled": _as_bool(data.get("enabled"), default=False),
                "has_api_key": bool(
                    str(data.get("apikey") or data.get("api_key") or "").strip()
                    or data.get("has_api_key")
                ),
            }
        )
    return result


def _normalize_url(value: Any) -> str:
    """规范化地址用于同服务比较（去掉尾部斜杠，忽略大小写差异）。"""
    return str(value or "").strip().rstrip("/").lower()


def resolve_effective_emby(
    mediawarp_cfg: Any,
    host_servers: Optional[Any] = None,
) -> dict[str, Any]:
    """统一解析当前生效的 Emby 配置。

    默认复用 MoviePilot 宿主 Emby：若配置了 ``emby_server_name`` 优先匹配同名
    已启用实例，否则选择首个已启用实例。仅当 ``use_custom_emby`` 为 True 且填写
    了 ``emby_host`` 时才使用自定义覆盖（自定义密钥留空时尝试回退同地址宿主密钥）。
    """
    servers_raw = list_host_emby_servers() if host_servers is None else list(host_servers or [])
    servers: list[dict[str, Any]] = []
    for raw in servers_raw:
        data = _as_mapping(raw)
        if not data:
            continue
        servers.append(
            {
                "name": str(data.get("name") or ""),
                "host": str(data.get("host") or "").strip().rstrip("/"),
                "apikey": str(data.get("apikey") or data.get("api_key") or "").strip(),
                "play_host": str(data.get("play_host") or "").strip().rstrip("/"),
                "enabled": _as_bool(data.get("enabled", True), default=True),
            }
        )
    enabled_servers = [item for item in servers if item.get("enabled")]

    requested_name = str(_cfg_value(mediawarp_cfg, "emby_server_name", "") or "").strip()
    use_custom = _as_bool(_cfg_value(mediawarp_cfg, "use_custom_emby", False), default=False)
    custom_host = str(_cfg_value(mediawarp_cfg, "emby_host", "") or "").strip().rstrip("/")
    custom_key = str(_cfg_value(mediawarp_cfg, "emby_api_key", "") or "").strip()

    selected: Optional[dict[str, Any]] = None
    if requested_name:
        for item in enabled_servers:
            if str(item.get("name") or "").strip() == requested_name:
                selected = item
                break
    if selected is None and enabled_servers:
        selected = enabled_servers[0]

    if use_custom and custom_host:
        same_host_match: Optional[dict[str, Any]] = None
        for item in enabled_servers:
            if _normalize_url(item.get("host")) == _normalize_url(custom_host):
                same_host_match = item
                break
        apikey = custom_key or (same_host_match.get("apikey") if same_host_match else "")
        play_host = same_host_match.get("play_host", "") if same_host_match else ""
        server_name = (
            same_host_match.get("name", "") if same_host_match
            else (requested_name or "custom")
        )
        configured = bool(custom_host and apikey)
        return {
            "source": "custom",
            "server_name": server_name,
            "host": custom_host,
            "apikey": apikey,
            "play_host": play_host,
            "configured": configured,
            "has_api_key": bool(apikey),
        }

    if selected is not None:
        host = str(selected.get("host") or "")
        apikey = str(selected.get("apikey") or "")
        return {
            "source": "host",
            "server_name": str(selected.get("name") or ""),
            "host": host,
            "apikey": apikey,
            "play_host": str(selected.get("play_host") or ""),
            "configured": bool(host and apikey),
            "has_api_key": bool(apikey),
        }

    return {
        "source": "none",
        "server_name": "",
        "host": "",
        "apikey": "",
        "play_host": "",
        "configured": False,
        "has_api_key": False,
    }


def host_emby_status(
    mediawarp_cfg: Any = None,
    host_servers: Optional[Any] = None,
) -> dict[str, Any]:
    """构造可安全下发前端的宿主 Emby 列表与当前解析状态。"""
    try:
        servers = list_host_emby_servers() if host_servers is None else list(host_servers or [])
    except Exception:
        servers = []
    effective = resolve_effective_emby(mediawarp_cfg, servers)
    public_servers = list_host_emby_servers_public(servers)
    source = str(effective.get("source") or "none")
    host = str(effective.get("host") or "")
    apikey = str(effective.get("apikey") or "")
    available = bool(source != "none" and host and apikey)
    if source == "host":
        message = "已复用 MoviePilot 宿主 Emby 服务"
    elif source == "custom":
        message = "使用自定义 Emby 覆盖配置"
    else:
        message = "未检测到已启用的 MoviePilot 宿主 Emby 服务"
    return {
        "servers": public_servers,
        "host_servers": public_servers,
        "source": source,
        "active_server_name": str(effective.get("server_name") or ""),
        "active_host": host,
        "active_play_host": str(effective.get("play_host") or ""),
        "has_api_key": bool(apikey),
        "configured": bool(effective.get("configured")),
        "available": available,
        "host_emby_available": any(bool(s.get("enabled")) for s in public_servers),
        "emby_server_name": str(_cfg_value(mediawarp_cfg, "emby_server_name", "") or ""),
        "use_custom_emby": _as_bool(_cfg_value(mediawarp_cfg, "use_custom_emby", False), default=False),
        "message": message,
    }


__all__ = [
    "list_host_emby_servers",
    "list_host_emby_servers_public",
    "resolve_effective_emby",
    "host_emby_status",
]
