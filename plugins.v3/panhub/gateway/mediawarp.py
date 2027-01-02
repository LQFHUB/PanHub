# SPDX-License-Identifier: GPL-3.0-or-later
"""MediaWarp 通用配置渲染与外部进程托管。

合规说明：本模块不内嵌、不复制任何 MediaWarp 源码，仅通过自有 YAML 模板
渲染通用配置，并以外部二进制进程管理与 HTTP 健康探测方式与之互操作。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional, Union

try:  # pragma: no cover - 取决于导入方式
    from ..core.host_emby import resolve_effective_emby
    from ..core.logging import logger as _DEFAULT_LOGGER
    from ..core.models import MediaWarpConfig
except ImportError:  # pragma: no cover
    from core.host_emby import resolve_effective_emby
    from core.logging import logger as _DEFAULT_LOGGER
    from core.models import MediaWarpConfig

_SENSITIVE_KEY_HINTS = (
    "password", "secret", "token", "api_key", "apikey", "cookie",
    "authorization", "auth", "credential",
)
_UNSET = object()

# MediaWarp 0.1.12 的 Web.Head 会被原样注入 </head> 之前。旧 PanHub 模板默认打开
# emby-crx/ActorPlus/FanartShow，其中 emby-crx 的 .misty-loading 全屏遮罩与
# Emby 4.10.3.0 冲突会导致首页一直转圈；共同观影注入的 2gether 外链脚本同步
# 阻塞首屏且右下角会悬浮 loading/小图标/推广面板。这里通过默认关闭冲突模块、
# 注入隐藏样式与轻量异步加载器，在不关闭 Web.VideoTogether 的前提下根治问题。
MEDIAWARP_WEB_HEAD_STYLE_ID = "panhub-hide-videotogether"
MEDIAWARP_WEB_HEAD_CSP_ID = "panhub-vt-csp"
MEDIAWARP_WEB_HEAD_CSP_HTML = (
    f'<meta id="{MEDIAWARP_WEB_HEAD_CSP_ID}" http-equiv="Content-Security-Policy" '
    "content=\"script-src-elem 'self' 'unsafe-inline' blob: data: "
    "https://videotogether.github.io https://fastly.jsdelivr.net "
    "https://videotogether.oss-cn-hangzhou.aliyuncs.com "
    "https://raw.githubusercontent.com\">"
)
MEDIAWARP_WEB_HEAD_STYLE_HTML = (
    f'<style id="{MEDIAWARP_WEB_HEAD_STYLE_ID}">'
    "#videoTogetherLoading,#videoTogetherLoadingwrap,#videoTogetherSamllIcon,"
    "#VideoTogetherWrapper,#videoTogetherFlyPannel,#videoTogetherExtension"
    "{display:none!important;}"
    "</style>"
)
MEDIAWARP_WEB_HEAD_LOADER_HTML = (
    "<script>(function(){if(window.__panhubVtAsyncLoader)return;"
    "window.__panhubVtAsyncLoader=true;"
    "var c=window.AbortController?new AbortController():null;"
    "var t=setTimeout(function(){try{c&&c.abort()}catch(e){}},8000);"
    'fetch("https://videotogether.github.io/release/extension.website.user.js",'
    '{mode:"cors",credentials:"omit",signal:c&&c.signal})'
    '.then(function(r){if(!r.ok)throw new Error("HTTP "+r.status);return r.text()})'
    ".then(function(x){clearTimeout(t);(0,eval)(x)})"
    ".catch(function(){clearTimeout(t)});})();</script>"
)
MEDIAWARP_WEB_HEAD_HTML = (
    MEDIAWARP_WEB_HEAD_CSP_HTML
    + MEDIAWARP_WEB_HEAD_STYLE_HTML
    + MEDIAWARP_WEB_HEAD_LOADER_HTML
)


def _ensure_mediawarp_web_head(raw_head: Any = "") -> str:
    """保留已有自定义 Head，并确保注入去广告/防阻塞所需的最小片段。"""
    text = "" if raw_head is None else str(raw_head)
    parts: list[str] = []
    if MEDIAWARP_WEB_HEAD_CSP_ID not in text:
        parts.append(MEDIAWARP_WEB_HEAD_CSP_HTML)
    if MEDIAWARP_WEB_HEAD_STYLE_ID not in text:
        parts.append(MEDIAWARP_WEB_HEAD_STYLE_HTML)
    if "__panhubVtAsyncLoader" not in text:
        parts.append(MEDIAWARP_WEB_HEAD_LOADER_HTML)
    if not parts:
        return text
    return text + "".join(parts)


def _cfg_value(config: Any, name: str, default: Any = None) -> Any:
    """兼容 Pydantic 对象 / 字典 / None 读取配置字段。"""
    if config is None:
        return default
    if isinstance(config, dict):
        value = config.get(name, default)
    else:
        value = getattr(config, name, default)
    return default if value is None else value


def _cfg_bool(config: Any, name: str, default: bool = False) -> bool:
    """兼容字符串 / 布尔值读取配置开关。"""
    value = _cfg_value(config, name, default)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("", "0", "false", "no", "off", "disabled"):
            return False
        if text in ("1", "true", "yes", "on", "enabled"):
            return True
        return default
    return bool(value)


def _deep_merge(base: dict[str, Any], override: Optional[dict[str, Any]]) -> dict[str, Any]:
    """递归合并两份字典，不修改入参。"""
    result = dict(base)
    if not isinstance(override, dict):
        return result
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _is_sensitive_key(key: str) -> bool:
    """判断配置键是否属于应脱敏字段。"""
    lowered = str(key).lower()
    return any(hint in lowered for hint in _SENSITIVE_KEY_HINTS)


def _yaml_scalar(value: Any) -> str:
    """将标量渲染为安全 YAML 文本（字符串统一 JSON 双引号转义）。"""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return json.dumps(str(value), ensure_ascii=False)


def _render_yaml_lines(data: Any, indent: int = 0, *, mask_sensitive: bool = False) -> list[str]:
    """递归将字典/列表渲染为稳定、可读的 YAML 行列表。"""
    lines: list[str] = []
    prefix = " " * indent
    if isinstance(data, dict):
        if not data:
            return [f"{prefix}{{}}"]
        for key, value in data.items():
            safe_key = str(key)
            if mask_sensitive and _is_sensitive_key(safe_key) and value:
                value = "***"
            if isinstance(value, dict):
                if value:
                    lines.append(f"{prefix}{safe_key}:")
                    lines.extend(_render_yaml_lines(value, indent + 2, mask_sensitive=mask_sensitive))
                else:
                    lines.append(f"{prefix}{safe_key}: {{}}")
            elif isinstance(value, (list, tuple)):
                if value:
                    lines.append(f"{prefix}{safe_key}:")
                    lines.extend(_render_yaml_lines(list(value), indent + 2, mask_sensitive=mask_sensitive))
                else:
                    lines.append(f"{prefix}{safe_key}: []")
            else:
                lines.append(f"{prefix}{safe_key}: {_yaml_scalar(value)}")
        return lines
    if isinstance(data, (list, tuple)):
        if not data:
            return [f"{prefix}[]"]
        for item in data:
            if isinstance(item, dict):
                if not item:
                    lines.append(f"{prefix}- {{}}")
                    continue
                sub_lines = _render_yaml_lines(item, indent + 2, mask_sensitive=mask_sensitive)
                if sub_lines:
                    first = sub_lines[0]
                    lines.append(f"{prefix}- {first.strip()}")
                    lines.extend(sub_lines[1:])
            elif isinstance(item, (list, tuple)):
                lines.append(f"{prefix}-")
                lines.extend(_render_yaml_lines(list(item), indent + 2, mask_sensitive=mask_sensitive))
            else:
                lines.append(f"{prefix}- {_yaml_scalar(item)}")
        return lines
    return [f"{prefix}{_yaml_scalar(data)}"]


def normalize_mediawarp_prefixes(prefixes: Any) -> list[str]:
    """规范化 MediaWarp HTTPStrm PrefixList 路径并去重保序。"""
    result: list[str] = []
    if prefixes is None:
        return result
    if isinstance(prefixes, (str, Path)):
        values = [prefixes]
    else:
        try:
            values = list(prefixes)
        except TypeError:
            values = [prefixes]
    for raw in values:
        if raw is None:
            continue
        text = str(raw).strip()
        if not text or not text.startswith("/"):
            continue
        if len(text) > 1:
            text = text.rstrip("/")
        if text == "/":
            # 根路径会匹配所有流量，不作为自动前缀写入
            continue
        if text not in result:
            result.append(text)
    return result


def collect_mediawarp_prefixes(config: Any) -> list[str]:
    """从 PanHub 全局配置收集已配置的 STRM 本地路径与硬链接根目录。

    供内置 MediaWarp 的 ``HTTPStrm.PrefixList`` 自动补齐，确保 MediaWarp 能
    识别 PanHub 生成的 STRM 目录以及硬链接/媒体库路径并触发 302。
    """
    prefixes: list[str] = []
    if config is None:
        return prefixes
    mappings = _cfg_value(config, "strm_mappings", []) or []
    if isinstance(mappings, (str, dict)):
        mappings = [mappings]
    for mapping in mappings:
        if isinstance(mapping, dict):
            raw = mapping.get("local_path") or mapping.get("local_strm_dir") or mapping.get("local_dir")
        else:
            raw = getattr(mapping, "local_path", None)
        if raw:
            prefixes.append(raw)
    cascade = _cfg_value(config, "cascade_delete", None)
    if cascade is not None:
        roots = _cfg_value(cascade, "hardlink_roots", []) or []
        if isinstance(roots, str):
            roots = [roots]
        prefixes.extend(roots or [])
    # 兼容直接传入包含 PanHub 全局字段的字典/对象的场景
    for key in ("hardlink_roots", "strm_prefixes", "mediawarp_prefixes"):
        extra = _cfg_value(config, key, None)
        if isinstance(extra, str):
            extra = [extra]
        if isinstance(extra, (list, tuple)):
            prefixes.extend(extra)
    return normalize_mediawarp_prefixes(prefixes)


class MediaWarpConfigRenderer:
    """MediaWarp 通用 ``config.yaml`` 纯文本渲染器（无 PyYAML 也可工作）。"""

    def __init__(
        self,
        config: Optional[Union[MediaWarpConfig, dict[str, Any]]] = None,
        *,
        host_servers: Any = _UNSET,
        emby_resolver: Optional[Callable[[Any], dict[str, Any]]] = None,
        prefixes: Optional[Any] = None,
    ) -> None:
        """保存配置对象并初始化宿主 Emby 解析能力与自动 STRM 前缀。"""
        self.config = config
        self.host_servers = host_servers
        self.emby_resolver = emby_resolver
        if prefixes is None:
            self.prefixes = collect_mediawarp_prefixes(config)
        else:
            self.prefixes = normalize_mediawarp_prefixes(prefixes)

    def resolve_emby(self) -> dict[str, Any]:
        """解析当前生效的 Emby 配置（默认复用宿主，可被自定义覆盖）。"""
        if callable(self.emby_resolver):
            try:
                resolved = self.emby_resolver(self.config)
                if isinstance(resolved, dict):
                    return resolved
            except Exception:
                pass
        servers = None if self.host_servers is _UNSET else self.host_servers
        try:
            return resolve_effective_emby(self.config, servers)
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

    def _listen_port(self) -> int:
        """读取配置的监听端口（非法值回退 9099）。"""
        try:
            port = int(_cfg_value(self.config, "listen_port", 9099) or 9099)
        except (TypeError, ValueError):
            port = 9099
        if port < 1 or port > 65535:
            port = 9099
        return port

    def default_config(self) -> dict[str, Any]:
        """构造符合 MediaWarp 0.1.12 真实 config.yaml schema 的默认配置。"""
        listen_port = self._listen_port()
        return {
            "Port": listen_port,
            "MediaServer": {
                "Type": "Emby",
                "ADDR": "",
                "AUTH": "",
            },
            "Logger": {
                "AccessLogger": {"Console": False, "File": True},
                "ServiceLogger": {"Console": True, "File": True},
            },
            "Web": {
                "Enable": True,
                "Custom": True,
                "Index": False,
                "Head": MEDIAWARP_WEB_HEAD_HTML,
                "Crx": False,
                "ActorPlus": False,
                "FanartShow": False,
                "ExternalPlayerUrl": True,
                "Danmaku": False,
                "VideoTogether": True,
            },
            "ClientFilter": {
                "Enable": False,
                "Mode": "BlackList",
                "ClientList": [],
            },
            "HTTPStrm": {
                "Enable": True,
                "TransCode": False,
                "FinalURL": True,
                "PrefixList": list(self.prefixes),
            },
            "AlistStrm": {
                "Enable": False,
                "TransCode": False,
                "RawURL": False,
                "List": [],
            },
            "Subtitle": {
                "Enable": True,
                "SRT2ASS": False,
                "ASSStyle": [
                    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
                    "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
                    "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
                    "Style: Default,楷体,20,&H03FFFFFF,&H00FFFFFF,&H00000000,&H02000000,-1,0,0,0,100,100,0,0,"
                    "1,1,0,2,10,10,10,1",
                ],
            },
        }

    @staticmethod
    def _bool(value: Any, default: bool = False) -> bool:
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        text = str(value).strip().lower()
        if text in {"1", "true", "yes", "on", "enabled"}:
            return True
        if text in {"0", "false", "no", "off", "disabled"}:
            return False
        return default

    @staticmethod
    def _apply_legacy_overrides(target: dict[str, Any], overrides: dict[str, Any]) -> None:
        """把旧版 PanHub 模板 overrides 映射到 MediaWarp 0.1.12 真实 schema。"""
        if not isinstance(overrides, dict):
            return
        legacy_server = overrides.get("server")
        if isinstance(legacy_server, dict):
            if "port" in legacy_server:
                try:
                    target["Port"] = int(legacy_server.get("port"))
                except (TypeError, ValueError):
                    pass
            if legacy_server.get("emby_url"):
                target["MediaServer"]["ADDR"] = str(legacy_server.get("emby_url") or "").strip().rstrip("/")
        legacy_proxy = overrides.get("proxy")
        if isinstance(legacy_proxy, dict):
            if legacy_proxy.get("enable") is not None:
                target["Web"]["Enable"] = MediaWarpConfigRenderer._bool(legacy_proxy.get("enable"), True)
            if legacy_proxy.get("emby_url"):
                target["MediaServer"]["ADDR"] = str(legacy_proxy.get("emby_url") or "").strip().rstrip("/")
            if legacy_proxy.get("emby_api_key"):
                target["MediaServer"]["AUTH"] = str(legacy_proxy.get("emby_api_key") or "")
        legacy_strm = overrides.get("strm")
        if isinstance(legacy_strm, dict):
            if legacy_strm.get("enable") is not None:
                target["HTTPStrm"]["Enable"] = MediaWarpConfigRenderer._bool(legacy_strm.get("enable"), True)
        legacy_custom = overrides.get("custom")
        if isinstance(legacy_custom, dict):
            for legacy_key, new_key in (
                ("external_player", "ExternalPlayerUrl"),
                ("external_player_enable", "ExternalPlayerUrl"),
                ("video_together", "VideoTogether"),
                ("video_together_enable", "VideoTogether"),
            ):
                if legacy_key not in legacy_custom:
                    continue
                raw = legacy_custom.get(legacy_key)
                if isinstance(raw, dict):
                    raw = raw.get("enable", raw.get("Enable"))
                if raw is not None:
                    target["Web"][new_key] = MediaWarpConfigRenderer._bool(raw, False)
        # 扁平兼容字段
        if "listen_port" in overrides:
            try:
                target["Port"] = int(overrides.get("listen_port"))
            except (TypeError, ValueError):
                pass
        if "emby_url" in overrides and overrides.get("emby_url") is not None:
            target["MediaServer"]["ADDR"] = str(overrides.get("emby_url") or "").strip().rstrip("/")
        if "emby_api_key" in overrides and overrides.get("emby_api_key") is not None:
            target["MediaServer"]["AUTH"] = str(overrides.get("emby_api_key") or "")
        if "external_player_enable" in overrides:
            target["Web"]["ExternalPlayerUrl"] = MediaWarpConfigRenderer._bool(
                overrides.get("external_player_enable"), False
            )
        if "video_together_enable" in overrides:
            target["Web"]["VideoTogether"] = MediaWarpConfigRenderer._bool(
                overrides.get("video_together_enable"), False
            )

    def build_config(
        self,
        overrides: Optional[dict[str, Any]] = None,
        *,
        existing: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """合并默认模板、既有真实配置、配置内 overrides 与调用方 overrides。"""
        merged = self.default_config()
        existing_prefixes: list[Any] = []
        if isinstance(existing, dict) and existing:
            existing_http = existing.get("HTTPStrm")
            if isinstance(existing_http, dict):
                raw_existing_prefixes = existing_http.get("PrefixList")
                if isinstance(raw_existing_prefixes, (list, tuple, set)):
                    existing_prefixes.extend(raw_existing_prefixes)
                elif isinstance(raw_existing_prefixes, str):
                    existing_prefixes.append(raw_existing_prefixes)
            # 仅迁移真实 schema（或部分真实顶层键），保留用户已有配置
            real_top_keys = {"Port", "MediaServer", "Logger", "Web", "ClientFilter", "HTTPStrm", "AlistStrm", "Subtitle"}
            if any(key in existing for key in real_top_keys):
                merged = _deep_merge(merged, existing)
                if "Port" in merged:
                    try:
                        merged["Port"] = int(str(merged["Port"]).strip())
                    except (TypeError, ValueError):
                        pass
        real_top_keys = ("Port", "MediaServer", "Logger", "Web", "ClientFilter", "HTTPStrm", "AlistStrm", "Subtitle")

        def merge_real(source: Optional[dict[str, Any]]) -> None:
            nonlocal merged
            if not isinstance(source, dict):
                return
            self._apply_legacy_overrides(merged, source)
            clean: dict[str, Any] = {}
            for key in real_top_keys:
                if key not in source:
                    continue
                value = source.get(key)
                if isinstance(value, dict) and isinstance(merged.get(key), dict):
                    merged[key] = _deep_merge(merged[key], value)
                elif key == "Port":
                    try:
                        merged["Port"] = int(value)
                    except (TypeError, ValueError):
                        pass
                else:
                    merged[key] = value
            return None

        configured = _cfg_value(self.config, "overrides", {})
        configured_dict = configured if isinstance(configured, dict) else None
        call_overrides_dict = overrides if isinstance(overrides, dict) else None
        merge_real(configured_dict)
        merge_real(call_overrides_dict)

        # Web 冲突模块安全默认：旧版 PanHub 模板写入的 Crx/ActorPlus/FanartShow=true
        # 会在热更新时从既有 config.yaml 合并回来，导致 emby-crx 遮罩继续卡死首页。
        # 仅当调用方/插件 overrides 显式给出该开关时才尊重其值，否则统一强制 false。
        web_section = merged.setdefault("Web", {})
        if not isinstance(web_section, dict):
            web_section = {}
            merged["Web"] = web_section
        explicit_web: dict[str, Any] = {}
        for source in (configured_dict, call_overrides_dict):
            if not isinstance(source, dict):
                continue
            section = source.get("Web")
            if isinstance(section, dict):
                explicit_web.update(section)
        for toggle in ("Crx", "ActorPlus", "FanartShow"):
            if toggle in explicit_web:
                web_section[toggle] = self._bool(explicit_web[toggle], False)
            else:
                web_section[toggle] = False
        if "Head" in explicit_web:
            head_base = explicit_web.get("Head")
        else:
            head_base = web_section.get("Head")
        web_section["Head"] = _ensure_mediawarp_web_head(head_base)

        # 显式配置的 listen_port 应覆盖既有 config.yaml 中的旧端口（迁移保护仅在
        # 用户未显式配置端口时保留旧文件 Port），避免改端口保存后仍监听旧端口。
        def _has_port_override(source: Optional[dict[str, Any]]) -> bool:
            if not isinstance(source, dict):
                return False
            if "listen_port" in source or "Port" in source:
                return True
            server_section = source.get("server")
            return isinstance(server_section, dict) and "port" in server_section

        configured_port_raw: Any = None
        if isinstance(self.config, dict):
            if "listen_port" in self.config:
                configured_port_raw = self.config.get("listen_port")
        elif self.config is not None and hasattr(self.config, "listen_port"):
            fields_set = getattr(self.config, "model_fields_set", None)
            raw_port = getattr(self.config, "listen_port", None)
            if (fields_set is None) or ("listen_port" in fields_set) or raw_port not in (None, 9099):
                configured_port_raw = raw_port
        if (
            configured_port_raw is not None
            and not _has_port_override(configured_dict)
            and not _has_port_override(call_overrides_dict)
        ):
            try:
                candidate_port = int(configured_port_raw)
                if 1 <= candidate_port <= 65535:
                    merged["Port"] = candidate_port
            except (TypeError, ValueError):
                pass

        # 补齐 HTTPStrm 302 必需项：FinalURL 默认强制开启（除非调用方显式覆盖），
        # PrefixList 合并自动收集的 STRM/硬链路径与既有/覆盖配置中的前缀。
        http_strm = merged.setdefault("HTTPStrm", {})
        if not isinstance(http_strm, dict):
            http_strm = {}
            merged["HTTPStrm"] = http_strm
        explicit_final: Optional[bool] = None
        for source in (configured_dict, call_overrides_dict):
            if not isinstance(source, dict):
                continue
            section = source.get("HTTPStrm")
            if isinstance(section, dict) and "FinalURL" in section:
                explicit_final = self._bool(section.get("FinalURL"), True)
        http_strm["FinalURL"] = True if explicit_final is None else explicit_final
        combined_prefixes: list[Any] = []
        for source in (
            self.prefixes,
            collect_mediawarp_prefixes(self.config),
            existing_prefixes,
            http_strm.get("PrefixList"),
        ):
            if isinstance(source, str):
                combined_prefixes.append(source)
            elif isinstance(source, (list, tuple, set)):
                combined_prefixes.extend(source)
        http_strm["PrefixList"] = normalize_mediawarp_prefixes(combined_prefixes)
        effective = self.resolve_emby()
        if effective.get("source") in ("host", "custom") and effective.get("host"):
            emby_host = str(effective.get("host") or "").strip().rstrip("/")
            emby_key = str(effective.get("apikey") or "").strip()
            server_section = merged.setdefault("MediaServer", {})
            server_section.setdefault("Type", "Emby")
            server_section["ADDR"] = emby_host
            server_section["AUTH"] = emby_key
            if str(effective.get("server_name") or "").lower().find("jellyfin") >= 0:
                server_section["Type"] = "Jellyfin"
        return merged

    def render(
        self,
        overrides: Optional[dict[str, Any]] = None,
        *,
        mask_sensitive: bool = False,
        config: Optional[dict[str, Any]] = None,
        existing: Optional[dict[str, Any]] = None,
    ) -> str:
        """渲染 YAML 文本；``mask_sensitive=True`` 时对敏感字段值脱敏。"""
        data = self.build_config(overrides, existing=existing)
        if isinstance(config, dict):
            data = _deep_merge(data, config)
        if mask_sensitive:
            data = self._mask_dict(data)
        lines = _render_yaml_lines(data, 0, mask_sensitive=False)
        return "\n".join(lines) + "\n"

    render_yaml = render

    def render_preview(
        self,
        overrides: Optional[dict[str, Any]] = None,
        *,
        existing: Optional[dict[str, Any]] = None,
    ) -> str:
        """渲染脱敏预览文本。"""
        return self.render(overrides, mask_sensitive=True, existing=existing)

    def _mask_dict(self, data: Any) -> Any:
        """递归脱敏字典中的密码、Token、API Key 等字段。"""
        if isinstance(data, dict):
            result: dict[str, Any] = {}
            for key, value in data.items():
                if _is_sensitive_key(str(key)) and isinstance(value, (str, int, float)) and value:
                    result[key] = "***"
                else:
                    result[key] = self._mask_dict(value)
            return result
        if isinstance(data, list):
            return [self._mask_dict(item) for item in data]
        return data

    def config_hash(self, text: str) -> str:
        """计算渲染文本的 SHA-256 配置哈希。"""
        return "sha256:" + hashlib.sha256(str(text).encode("utf-8")).hexdigest()


class MediaWarpManager:
    """MediaWarp 外部二进制进程生命周期与健康状态托管器。"""

    def __init__(
        self,
        config: Optional[Union[MediaWarpConfig, dict[str, Any]]] = None,
        *,
        renderer: Optional[MediaWarpConfigRenderer] = None,
        host_servers: Any = _UNSET,
        emby_resolver: Optional[Callable[[Any], dict[str, Any]]] = None,
        prefixes: Optional[Any] = None,
        data_dir: Optional[Union[str, Path]] = None,
        http_probe: Optional[Callable[..., Any]] = None,
        process_factory: Optional[Callable[..., Any]] = None,
        health_timeout: float = 2.0,
        stop_timeout: float = 5.0,
        watchdog_interval: float = 5.0,
        auto_restart: bool = True,
        restart_backoff_base: float = 1.0,
        restart_backoff_max: float = 30.0,
        startup_check_delay: float = 0.6,
        logger: Any = None,
    ) -> None:
        """初始化托管器配置、探测函数与进程管理状态。"""
        self.config = config
        self.data_dir: Optional[Path] = (
            Path(str(data_dir)).expanduser() if data_dir not in (None, "") else None
        )
        self.prefixes = normalize_mediawarp_prefixes(
            prefixes if prefixes is not None else collect_mediawarp_prefixes(config)
        )
        self.renderer = renderer or MediaWarpConfigRenderer(
            config,
            host_servers=host_servers,
            emby_resolver=emby_resolver,
            prefixes=self.prefixes,
        )
        self.enabled = _cfg_bool(config, "enabled", False)
        # 统一内置托管：缺失 managed 时默认 True，显式 false 仍向后兼容不自动拉起进程。
        self.managed = _cfg_bool(config, "managed", True)
        self.legacy_base_url = str(_cfg_value(config, "base_url", "") or "").strip().rstrip("/")
        raw_config_dir = str(_cfg_value(config, "config_dir", "") or "").strip()
        self._config_dir_auto = not bool(raw_config_dir)
        self.config_dir = raw_config_dir or str(self.default_config_dir())
        raw_binary_path = str(_cfg_value(config, "binary_path", "") or "").strip()
        self._binary_configured = bool(raw_binary_path)
        self._binary_auto = not self._binary_configured
        self.binary_path = raw_binary_path
        if not self.binary_path:
            discovered = self.discover_binary()
            if discovered:
                self.binary_path = discovered
        self.overrides: dict[str, Any] = {}
        configured = _cfg_value(config, "overrides", {})
        if isinstance(configured, dict):
            self.overrides = dict(configured)
        self.http_probe = http_probe
        self._process_factory = process_factory
        self.health_timeout = max(0.05, float(health_timeout))
        self.stop_timeout = max(0.1, float(stop_timeout))
        self.watchdog_interval = max(0.05, float(watchdog_interval))
        self.auto_restart = bool(auto_restart)
        self.restart_backoff_base = max(0.01, float(restart_backoff_base))
        self.restart_backoff_max = max(self.restart_backoff_base, float(restart_backoff_max))
        self.startup_check_delay = max(0.0, float(startup_check_delay))
        self.logger = logger if logger is not None else _DEFAULT_LOGGER

        self._lock = threading.RLock()
        self._process: Any = None
        self._watchdog_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._manual_stop = False
        self._last_error: Optional[str] = None
        self._last_applied_at: Optional[int] = None
        self._config_hash: Optional[str] = None
        self._restarts = 0
        self._started_at: Optional[int] = None
        self._last_health: Optional[bool] = None
        self._last_health_at: Optional[int] = None
        self._version: Optional[str] = None

    def _listen_port(self) -> int:
        """读取渲染后生效的本机监听端口（包含既有 config.yaml 的 Port 迁移值）。"""
        try:
            rendered = self.renderer.build_config(
                dict(self.overrides),
                existing=self._read_existing_config(),
            )
            raw_port = rendered.get("Port")
            if raw_port in (None, ""):
                raw_port = (rendered.get("server") or {}).get("port", 9099)
            port = int(raw_port or 9099)
            if 1 <= port <= 65535:
                return port
        except Exception:
            pass
        try:
            port = int(_cfg_value(self.config, "listen_port", 9099) or 9099)
            if 1 <= port <= 65535:
                return port
        except (TypeError, ValueError):
            pass
        return 9099

    @property
    def base_url(self) -> str:
        """本机 MediaWarp 监听地址（不再使用外部 base_url）。"""
        return f"http://127.0.0.1:{self._listen_port()}"

    @base_url.setter
    def base_url(self, value: Any) -> None:
        """兼容旧赋值：仅记录为历史 base_url，不参与健康检查。"""
        self.legacy_base_url = str(value or "").strip().rstrip("/")

    # ------------------------------------------------------------------
    # 平台与二进制校验
    # ------------------------------------------------------------------
    @staticmethod
    def detect_platform() -> dict[str, str]:
        """检测本机操作系统与 CPU 架构（映射为 linux/amd64/arm64 等通用标识）。"""
        raw_os = sys.platform.lower()
        if raw_os.startswith("linux"):
            os_name = "linux"
        elif raw_os == "darwin":
            os_name = "darwin"
        elif raw_os.startswith("win"):
            os_name = "windows"
        else:
            os_name = platform.system().lower() or raw_os
        machine = (platform.machine() or "").lower()
        arch_map = {
            "x86_64": "amd64",
            "amd64": "amd64",
            "x64": "amd64",
            "aarch64": "arm64",
            "arm64": "arm64",
            "armv7l": "arm",
            "armv6l": "arm",
            "i386": "386",
            "i686": "386",
        }
        return {"os": os_name, "arch": arch_map.get(machine, machine or "unknown")}

    def default_data_dir(self) -> Path:
        """返回 PanHub 插件数据目录（显式参数 > 环境变量 > 本地通用回退）。"""
        if self.data_dir is not None:
            return self.data_dir
        override = str(os.environ.get("PANHUB_DATA_DIR", "") or "").strip()
        if override:
            return Path(override).expanduser()
        return Path.cwd() / "data" / "plugins" / "PanHub"

    def default_config_dir(self) -> Path:
        """返回 PanHub 专属隔离的 MediaWarp 配置目录 ``<data_path>/mediawarp``。"""
        return self.default_data_dir() / "mediawarp"

    def binary_candidates(self) -> list[str]:
        """按优先级返回标准插件目录约定与 PATH 中的 MediaWarp 二进制候选路径。"""
        names = ["MediaWarp", "mediawarp"]
        if os.name == "nt":
            names = ["MediaWarp.exe", "mediawarp.exe", "MediaWarp", "mediawarp"]
        bases: list[Path] = []
        for base in (self.data_dir, self.default_data_dir()):
            if base is not None and base not in bases:
                bases.append(base)
        candidates: list[str] = []
        seen: set[str] = set()

        def add(path: Path) -> None:
            text = str(path)
            if text and text not in seen:
                seen.add(text)
                candidates.append(text)

        for base in bases:
            for name in names:
                add(base / name)
                add(base / "mediawarp" / name)
                add(base / "MediaWarp" / name)
                add(base / "bin" / name)
                add(base / "plugins" / "mediawarp" / name)
                add(base / "plugins" / "MediaWarp" / name)
                # 兼容 MoviePilot 标准插件目录：与 PanHub 数据目录同级的独立插件目录
                add(base.parent / "mediawarp" / name)
                add(base.parent / "MediaWarp" / name)
        for fixed in (
            Path("/config/plugins/mediawarp"),
            Path("/config/plugins/MediaWarp"),
            Path("/app/app/plugins/mediawarp"),
            Path("/app/plugins/mediawarp"),
        ):
            for name in names:
                add(fixed / name)
        for name in names:
            found = shutil.which(name)
            if found:
                add(Path(found))
        return candidates

    def discover_binary(self) -> str:
        """按优先级探测当前环境中已存在的可执行 MediaWarp 二进制。"""
        for candidate in self.binary_candidates():
            try:
                if self.validate_binary(candidate):
                    return str(Path(candidate).expanduser())
            except Exception:
                continue
        return ""

    def ensure_binary_path(self) -> str:
        """当配置未显式指定 binary_path 时，自动探测并缓存可用二进制。"""
        if not self.binary_path and self._binary_auto:
            discovered = self.discover_binary()
            if discovered:
                self.binary_path = discovered
        return self.binary_path

    def ensure_config_dir(self) -> Path:
        """确保默认独立配置目录已解析并创建，返回可写目录路径。"""
        if not self.config_dir:
            self.config_dir = str(self.default_config_dir())
            self._config_dir_auto = True
        path = Path(self.config_dir).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            raise NotADirectoryError(str(path))
        return path

    def _log(self, level: str, msg: str, *args: Any) -> None:
        """通过注入的 PanHub 统一日志器记录运行事件，日志异常绝不影响主流程。"""
        writer = getattr(self.logger, level, None)
        if not callable(writer):
            return
        try:
            writer(msg, *args)
        except Exception:
            pass

    @property
    def last_error(self) -> Optional[str]:
        """返回最近一次失败原因（线程安全副本）。"""
        with self._lock:
            return self._last_error

    def validate_binary(self, binary_path: Optional[str] = None) -> bool:
        """校验外部二进制路径存在、为普通文件且具备可执行权限。"""
        raw = binary_path if binary_path is not None else self.binary_path
        if not raw:
            return False
        try:
            path = Path(str(raw)).expanduser()
            if not path.exists() or not path.is_file():
                return False
            if os.name == "nt":
                return True
            return os.access(path, os.X_OK)
        except OSError:
            return False

    def binary_info(self) -> dict[str, Any]:
        """返回二进制校验与平台探测信息。"""
        self.ensure_binary_path()
        path_text = self.binary_path
        return {
            "binary_path": path_text,
            "binary_valid": self.validate_binary(path_text),
            "platform": self.detect_platform(),
            "resolved_binary": str(Path(path_text).expanduser().resolve()) if path_text else "",
            "which": shutil.which(path_text) if path_text and not os.path.sep in path_text else None,
        }

    def validate_config_dir(self) -> bool:
        """判断托管配置目录是否已配置且可作为目录使用。"""
        if not self.config_dir:
            return False
        try:
            path = Path(self.config_dir).expanduser()
            if path.exists() and not path.is_dir():
                return False
            return True
        except OSError:
            return False

    # ------------------------------------------------------------------
    # 配置渲染与写入
    # ------------------------------------------------------------------
    def _read_existing_config(self) -> Optional[dict[str, Any]]:
        """读取现有真实 MediaWarp 配置，用于迁移保护与保留未知字段。"""
        target = self.config_path()
        if target is None or not target.exists():
            return None
        try:
            text = target.read_text(encoding="utf-8")
        except Exception:
            return None
        try:
            import yaml  # type: ignore

            data = yaml.safe_load(text)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return None

    def render_config(
        self,
        overrides: Optional[dict[str, Any]] = None,
        *,
        mask_sensitive: bool = False,
    ) -> str:
        """渲染 MediaWarp 配置文本，合并当前托管 overrides 与既有真实配置。"""
        merged = dict(self.overrides)
        if isinstance(overrides, dict):
            merged = _deep_merge(merged, overrides)
        existing = self._read_existing_config()
        return self.renderer.render(
            merged,
            mask_sensitive=mask_sensitive,
            existing=existing,
        )

    def config_path(self) -> Optional[Path]:
        """返回托管目录下 ``config.yaml`` 路径，未配置目录时返回 None。"""
        if not self.config_dir:
            return None
        return Path(self.config_dir).expanduser() / "config.yaml"

    def apply_config(
        self,
        overrides: Optional[dict[str, Any]] = None,
        *,
        write_file: bool = True,
    ) -> dict[str, Any]:
        """校验并写入 MediaWarp 配置；运行中配置变化时自动重启进程。"""
        if isinstance(overrides, dict):
            self.overrides = _deep_merge(self.overrides, overrides)
        try:
            self.ensure_config_dir()
        except Exception as exc:
            self._last_error = f"failed to prepare config_dir: {type(exc).__name__}: {exc}"
            self._log("error", "PanHub MediaWarp 配置目录准备失败: %s", self._last_error)
            return {
                "written": False,
                "changed": False,
                "restarted": False,
                "config_hash": "",
                "last_applied_at": int(time.time()),
                "path": "",
                "error": self._last_error,
            }
        text = self.render_config()
        digest = self.renderer.config_hash(text)
        previous_hash = self._config_hash
        changed = previous_hash is not None and previous_hash != digest
        now = int(time.time())
        result: dict[str, Any] = {
            "written": False,
            "changed": changed,
            "restarted": False,
            "config_hash": digest,
            "last_applied_at": now,
            "path": "",
            "error": None,
        }
        if not write_file:
            self._config_hash = digest
            self._last_applied_at = now
            return result
        target = self.config_path()
        if target is None:
            result["error"] = "config_dir not configured"
            self._last_error = result["error"]
            self._log("error", "PanHub MediaWarp 配置写入失败: %s", result["error"])
            return result
        try:
            base_dir = target.parent.resolve()
            base_dir.mkdir(parents=True, exist_ok=True)
            resolved = (base_dir / "config.yaml").resolve()
            if not resolved.is_relative_to(base_dir):
                raise ValueError("config path escapes config_dir")
            temp_path = resolved.with_suffix(".yaml.tmp")
            temp_path.write_text(text, encoding="utf-8")
            temp_path.replace(resolved)
            result["written"] = True
            result["path"] = str(resolved)
            self._config_hash = digest
            self._last_applied_at = now
            self._last_error = None
        except Exception as exc:  # pragma: no cover - 依赖文件系统权限
            result["error"] = f"{type(exc).__name__}: {exc}"
            self._last_error = result["error"]
            self._log("error", "PanHub MediaWarp 配置写入失败: %s", self._last_error)
            return result
        if changed and self.enabled and self.managed and self._process_alive(self._process):
            result["restarted"] = self._restart_service_for_config_change()
        return result

    def _restart_service_for_config_change(self) -> bool:
        """配置发生实际变更后重启托管进程，使新配置立即生效。"""
        try:
            self.stop()
            return bool(self.start())
        except Exception as exc:
            self._last_error = f"restart after config change failed: {type(exc).__name__}: {exc}"
            self._log("error", "PanHub MediaWarp 配置变更后重启失败: %s", self._last_error)
            return False

    # ------------------------------------------------------------------
    # 健康探测
    # ------------------------------------------------------------------
    def _probe_url(self) -> str:
        """返回健康检查目标 URL。"""
        return self.base_url.rstrip("/") + "/"

    def _default_http_probe(self, url: str, timeout: float) -> bool:
        """使用标准库执行轻量 HTTP GET 健康探测。"""
        request = urllib.request.Request(url, method="GET", headers={"User-Agent": "PanHub-HealthCheck"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 用户配置地址
                status = int(getattr(response, "status", 200) or 200)
                return status < 500
        except urllib.error.HTTPError as exc:
            return int(getattr(exc, "code", 500) or 500) < 500
        except Exception:
            return False

    @staticmethod
    def _interpret_probe_result(raw: Any) -> bool:
        """将探测函数返回值归一化为布尔结果。"""
        if isinstance(raw, bool):
            return raw
        if raw is None:
            return False
        if isinstance(raw, (int, float)):
            return 0 < int(raw) < 500
        if isinstance(raw, dict):
            if "ok" in raw:
                return bool(raw.get("ok"))
            if "reachable" in raw:
                return bool(raw.get("reachable"))
            status = raw.get("status", raw.get("status_code"))
            if status is not None:
                return 0 < int(status) < 500
            return bool(raw)
        status_code = getattr(raw, "status_code", None)
        if status_code is not None:
            return 0 < int(status_code) < 500
        ok_method = getattr(raw, "is_success", None)
        if isinstance(ok_method, bool):
            return ok_method
        return bool(raw)

    def health_check(self) -> bool:
        """执行健康检查：统一探测本机 ``127.0.0.1:<listen_port>``。"""
        url = self._probe_url()
        probe = self.http_probe or self._default_http_probe
        try:
            try:
                raw = probe(url, timeout=self.health_timeout)
            except TypeError:
                raw = probe(url)
            healthy = self._interpret_probe_result(raw)
        except Exception as exc:
            healthy = False
            with self._lock:
                self._last_error = f"health check failed: {type(exc).__name__}: {exc}"
        if not healthy and self.http_probe is None:
            # 离线/未注入探测器时，本机进程存活作为回退信号（保持原托管兼容）。
            with self._lock:
                process = self._process
            try:
                healthy = bool(process is not None and process.poll() is None)
            except Exception:
                healthy = False
        self._last_health = healthy
        self._last_health_at = int(time.time())
        return healthy

    # ------------------------------------------------------------------
    # 进程管理
    # ------------------------------------------------------------------
    def _build_command(self) -> list[str]:
        """构造外部进程启动命令参数。"""
        binary = str(Path(self.binary_path).expanduser())
        cmd = [binary]
        cfg = self.config_path()
        if cfg is not None and cfg.exists():
            cmd.extend(["-config", str(cfg)])
        return cmd

    def _create_process(self, cmd: list[str]) -> Any:
        """通过注入工厂或 subprocess.Popen 创建外部进程。"""
        cwd = self.config_dir if self.config_dir and Path(self.config_dir).expanduser().is_dir() else None
        factory = self._process_factory
        if factory is not None:
            try:
                return factory(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except TypeError:
                try:
                    return factory(cmd, cwd=cwd)
                except TypeError:
                    return factory(cmd)
        process = subprocess.Popen(  # noqa: S603 - 路径由用户显式配置
            cmd,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            close_fds=os.name != "nt",
        )
        self._attach_stderr_drain(process)
        return process

    @staticmethod
    def _attach_stderr_drain(process: Any, buffer_limit: int = 8192) -> None:
        """为真实子进程启动后台 stderr 消费线程，保留尾部环形缓冲避免管道写满阻塞。"""
        stream = getattr(process, "stderr", None)
        if stream is None:
            return
        buffer = bytearray()
        lock = threading.Lock()
        done = threading.Event()
        try:
            process._panhub_stderr_buffer = buffer  # type: ignore[attr-defined]
            process._panhub_stderr_lock = lock  # type: ignore[attr-defined]
            process._panhub_stderr_done = done  # type: ignore[attr-defined]
        except Exception:
            return

        def _drain() -> None:
            try:
                fd = None
                try:
                    fd = stream.fileno()
                except Exception:
                    fd = None
                while True:
                    if fd is not None:
                        chunk = os.read(fd, 1024)
                    else:
                        read_fn = getattr(stream, "read", None)
                        if not callable(read_fn):
                            break
                        chunk = read_fn(1024)
                    if not chunk:
                        break
                    if isinstance(chunk, str):
                        chunk = chunk.encode("utf-8", errors="replace")
                    with lock:
                        buffer.extend(chunk)
                        if len(buffer) > buffer_limit:
                            del buffer[: len(buffer) - buffer_limit]
            except Exception:
                pass
            finally:
                done.set()

        thread = threading.Thread(
            target=_drain,
            name="panhub-mediawarp-stderr",
            daemon=True,
        )
        thread.start()

    def _process_alive(self, process: Any) -> bool:
        """判断进程对象是否仍在运行。"""
        if process is None:
            return False
        try:
            if hasattr(process, "poll"):
                return process.poll() is None
            return bool(getattr(process, "running", False))
        except Exception:
            return False

    def _spawn_locked(self) -> bool:
        """在持锁状态下启动外部进程（不启动守护线程）。"""
        if self._process is not None:
            try:
                self._close_process_handles(self._process)
            except Exception:
                pass
            self._process = None
        self.ensure_binary_path()
        if not self.validate_binary():
            self._last_error = "binary path is missing or not executable"
            self._log(
                "warning",
                "PanHub MediaWarp 无法启动: %s (binary_path=%s, config_dir=%s)",
                self._last_error,
                self.binary_path or "<empty>",
                self.config_dir or "<empty>",
            )
            return False
        try:
            process = self._create_process(self._build_command())
        except Exception as exc:
            self._last_error = f"failed to start process: {type(exc).__name__}: {exc}"
            self._log("error", "PanHub MediaWarp 进程启动失败: %s", self._last_error)
            return False
        if process is None:
            self._last_error = "process factory returned None"
            self._log("error", "PanHub MediaWarp 进程启动失败: %s", self._last_error)
            return False
        self._process = process
        self._started_at = int(time.time())
        self._last_error = None
        return True

    @staticmethod
    def _read_process_error(process: Any, limit: int = 600) -> str:
        """有界读取子进程 stderr 诊断信息，绝不因后代进程持有管道而无限阻塞。"""
        text = ""
        buffer = getattr(process, "_panhub_stderr_buffer", None)
        if buffer is not None:
            done = getattr(process, "_panhub_stderr_done", None)
            if done is not None and not done.is_set():
                try:
                    done.wait(timeout=0.15)
                except Exception:
                    pass
            lock = getattr(process, "_panhub_stderr_lock", None)
            try:
                if lock is not None:
                    with lock:
                        raw_buffer = bytes(buffer[-max(limit * 4, 1024):])
                else:
                    raw_buffer = bytes(buffer[-max(limit * 4, 1024):])
                text = raw_buffer.decode("utf-8", "replace")
            except Exception:
                text = ""
        else:
            stream = getattr(process, "stderr", None)
            if stream is not None:
                try:
                    if isinstance(stream, (str, bytes, bytearray)):
                        text = stream.decode("utf-8", "replace") if isinstance(stream, (bytes, bytearray)) else stream
                    elif hasattr(stream, "read"):
                        readable = True
                        try:
                            if callable(getattr(stream, "fileno", None)):
                                import select

                                readable = bool(select.select([stream], [], [], 0.05)[0])
                        except Exception:
                            readable = True
                        if readable:
                            raw = stream.read(limit * 4)
                            if isinstance(raw, (bytes, bytearray)):
                                text = raw.decode("utf-8", "replace")
                            elif raw is not None:
                                text = str(raw)
                except Exception:
                    text = ""
        text = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split()).strip()
        if len(text) > limit:
            text = text[: max(1, limit - 3)] + "..."
        return text

    def _verify_process_startup(self, process: Any) -> bool:
        """启动后短暂检查存活状态，捕获秒退进程的 stderr 并记录错误。"""
        deadline = time.monotonic() + self.startup_check_delay
        while True:
            if not self._process_alive(process):
                code = None
                try:
                    if hasattr(process, "poll"):
                        code = process.poll()
                except Exception:
                    code = None
                stderr_text = self._read_process_error(process)
                detail = f"process exited immediately (code={code})"
                if stderr_text:
                    detail = f"{detail}: {stderr_text}"
                self._last_error = detail
                self._log("error", "PanHub MediaWarp 启动后立即退出: %s", detail)
                self._close_process_handles(process)
                self._process = None
                return False
            if time.monotonic() >= deadline:
                return True
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
            if not self.startup_check_delay:
                return self._process_alive(process)

    def start(self) -> bool:
        """启动托管服务；启动前自动渲染写入 ``config.yaml`` 再拉起/重载进程。"""
        with self._lock:
            self.enabled = True
            if not self.managed:
                self._manual_stop = False
                return True
            self._manual_stop = False
            self._stop_event.clear()
            self.ensure_binary_path()
            if self._process_alive(self._process):
                # 已运行：重新渲染配置，发生实际变更时由 apply_config 自动重启
                self.apply_config(write_file=True)
                return self._process_alive(self._process)
            apply_result = self.apply_config(write_file=True)
            if apply_result.get("error"):
                self._last_error = f"failed to write config: {apply_result.get('error')}"
                self._log("error", "PanHub MediaWarp 启动前写入配置失败: %s", self._last_error)
                return False
            ok = self._spawn_locked()
            if not ok:
                return False
            process = self._process
            if not self._verify_process_startup(process):
                return False
            self._ensure_watchdog_locked()
            return True

    def _ensure_watchdog_locked(self) -> None:
        """确保守护线程已启动（调用方需持锁）。"""
        if not self.auto_restart:
            return
        if self._watchdog_thread is not None and self._watchdog_thread.is_alive():
            return
        thread = threading.Thread(
            target=self._watchdog_loop,
            name="panhub-mediawarp-watchdog",
            daemon=True,
        )
        self._watchdog_thread = thread
        thread.start()

    def _watchdog_loop(self) -> None:
        """守护线程：在非主动停止时以指数退避策略异常拉起进程。"""
        backoff = self.restart_backoff_base
        while not self._stop_event.is_set():
            if self._stop_event.wait(self.watchdog_interval):
                break
            if self._manual_stop or not self.managed or not self.enabled:
                continue
            with self._lock:
                process = self._process
                alive = self._process_alive(process)
                if alive:
                    backoff = self.restart_backoff_base
                    continue
                if process is not None:
                    self._last_error = "process exited unexpectedly"
                    self._close_process_handles(process)
                    self._process = None
                if self._stop_event.is_set() or self._manual_stop:
                    break
                if self._spawn_locked():
                    process = self._process
                    if self._verify_process_startup(process):
                        self._restarts += 1
                        backoff = self.restart_backoff_base
                        continue
                    try:
                        self.logger.warning(
                            "PanHub MediaWarp 守护重启后立即退出: %s",
                            self._last_error or "unknown",
                        )
                    except Exception:
                        pass
                wait_seconds = backoff
                backoff = min(self.restart_backoff_max, backoff * 2)
            self._stop_event.wait(wait_seconds)

    @staticmethod
    def _close_process_handles(process: Any) -> None:
        """尽力关闭进程对象的管道句柄。"""
        for attr in ("stdout", "stderr", "stdin"):
            handle = getattr(process, attr, None)
            if handle is not None and hasattr(handle, "close"):
                try:
                    handle.close()
                except Exception:
                    pass

    def _terminate_process(self, process: Any, timeout: Optional[float] = None) -> None:
        """先 SIGTERM 优雅终止，超时后 SIGKILL 强杀进程。"""
        if process is None:
            return
        wait_timeout = self.stop_timeout if timeout is None else max(0.05, float(timeout))
        try:
            if not self._process_alive(process):
                return
        except Exception:
            return
        try:
            if hasattr(process, "terminate"):
                process.terminate()
            elif hasattr(process, "send_signal"):
                process.send_signal(signal.SIGTERM)
        except Exception:
            pass
        deadline = time.monotonic() + wait_timeout
        while time.monotonic() < deadline:
            if not self._process_alive(process):
                return
            time.sleep(0.02)
        try:
            if hasattr(process, "kill"):
                process.kill()
            elif hasattr(process, "send_signal"):
                process.send_signal(signal.SIGKILL)
        except Exception:
            pass
        try:
            if hasattr(process, "wait"):
                process.wait(timeout=1.0)
        except Exception:
            pass

    def stop(self, timeout: Optional[float] = None) -> bool:
        """主动停止托管进程与守护线程，确保资源干净释放。"""
        self._manual_stop = True
        self._stop_event.set()
        with self._lock:
            thread = self._watchdog_thread
            self._watchdog_thread = None
            process = self._process
            self._process = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self._terminate_process(process, timeout=timeout)
        if process is not None:
            self._close_process_handles(process)
        self._stop_event.clear()
        return True

    def stop_service(self) -> bool:
        """插件卸载/服务关闭时的清理入口，等价于 ``stop``。"""
        return self.stop()

    def restart(self, timeout: Optional[float] = None) -> bool:
        """重启托管进程，返回启动是否成功。"""
        was_managed = self.managed
        self.stop(timeout=timeout)
        if not was_managed:
            return True
        return self.start()

    def version(self) -> Optional[str]:
        """尽力读取外部二进制版本信息（失败返回 None，不抛出异常）。"""
        if not self.validate_binary():
            return None
        if self._version:
            return self._version
        try:
            completed = subprocess.run(  # noqa: S603 - 用户配置路径
                [str(Path(self.binary_path).expanduser()), "--version"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            output = (completed.stdout or completed.stderr or "").strip().splitlines()
            if output:
                self._version = output[0][:120]
                return self._version
        except Exception:
            return None
        return None

    def status(self) -> dict[str, Any]:
        """返回托管状态、PID、最近错误与健康检查结果。"""
        with self._lock:
            process = self._process
            running = self._process_alive(process)
            pid = getattr(process, "pid", None) if process is not None else None
            last_error = self._last_error
            restarts = self._restarts
            started_at = self._started_at
            last_applied_at = self._last_applied_at
            config_hash = self._config_hash
            enabled = self.enabled
            managed = self.managed
        reachable = self.health_check()
        if reachable:
            state = "healthy"
        elif running:
            state = "running"
        elif enabled:
            state = "unhealthy"
        else:
            state = "stopped"
        info = self.binary_info()
        listen_port = self._listen_port()
        return {
            "enabled": enabled,
            "managed": managed,
            "running": running,
            "pid": pid,
            "state": state,
            "base_url": self.base_url,
            "listen_port": listen_port,
            "health_url": self._probe_url(),
            "legacy_base_url": self.legacy_base_url,
            "reachable": reachable,
            "healthy": reachable,
            "health_check": reachable,
            "last_health_at": self._last_health_at,
            "last_error": last_error,
            "restarts": restarts,
            "started_at": started_at,
            "config_hash": config_hash,
            "last_applied_at": last_applied_at,
            "platform": info["platform"],
            "binary_path": info["binary_path"],
            "binary_valid": info["binary_valid"],
            "config_dir": self.config_dir,
            "version": self._version,
        }

    get_status = status

    def __enter__(self) -> "MediaWarpManager":
        """上下文管理器入口：启动托管服务。"""
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        """上下文管理器出口：停止托管服务。"""
        self.stop()


__all__ = ["MediaWarpConfigRenderer", "MediaWarpManager"]
