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

_SENSITIVE_KEY_HINTS = ("password", "secret", "token", "api_key", "apikey", "cookie", "authorization")
_UNSET = object()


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


class MediaWarpConfigRenderer:
    """MediaWarp 通用 ``config.yaml`` 纯文本渲染器（无 PyYAML 也可工作）。"""

    def __init__(
        self,
        config: Optional[Union[MediaWarpConfig, dict[str, Any]]] = None,
        *,
        host_servers: Any = _UNSET,
        emby_resolver: Optional[Callable[[Any], dict[str, Any]]] = None,
    ) -> None:
        """保存配置对象并初始化宿主 Emby 解析能力。"""
        self.config = config
        self.host_servers = host_servers
        self.emby_resolver = emby_resolver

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
        """构造不包含任何个人信息的通用默认配置结构。"""
        base_url = str(_cfg_value(self.config, "base_url", "") or "").strip()
        config_dir = str(_cfg_value(self.config, "config_dir", "") or "").strip()
        listen_port = self._listen_port()
        return {
            "server": {
                "host": "0.0.0.0",
                "port": listen_port,
                "base_url": base_url,
                "config_dir": config_dir,
                "emby_url": "",
                "emby_proxy_url": "",
            },
            "proxy": {
                "enable": True,
                "emby_url": "",
                "emby_proxy_url": "",
                "emby_api_key": "",
            },
            "strm": {
                "enable": True,
                "direct_link": True,
                "url_mode": "302",
                "listen_port": listen_port,
                "gateway_prefix": "/api/v1/plugin/PanHub/direct-link",
            },
            "custom": {
                "external_player": {"enable": True},
                "video_together": {"enable": False},
                "external_player_enable": True,
                "video_together_enable": False,
            },
            "filter": {"rules": []},
            "logger": {"level": "info"},
        }

    def build_config(self, overrides: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """合并默认模板、配置内 overrides 与调用方 overrides 后返回配置字典。"""
        merged = self.default_config()
        configured = _cfg_value(self.config, "overrides", {})
        if isinstance(configured, dict):
            merged = _deep_merge(merged, configured)
        if isinstance(overrides, dict):
            merged = _deep_merge(merged, overrides)
        # 兼容扁平开关参数：映射到对应嵌套键
        if isinstance(overrides, dict):
            if "emby_url" in overrides:
                merged.setdefault("server", {})["emby_url"] = overrides["emby_url"]
                merged.setdefault("proxy", {})["emby_url"] = overrides["emby_url"]
            if "emby_proxy_url" in overrides:
                merged.setdefault("server", {})["emby_proxy_url"] = overrides["emby_proxy_url"]
                merged.setdefault("proxy", {})["emby_proxy_url"] = overrides["emby_proxy_url"]
            if "listen_port" in overrides:
                merged.setdefault("server", {})["port"] = overrides["listen_port"]
            if "external_player_enable" in overrides:
                merged.setdefault("custom", {})["external_player_enable"] = bool(
                    overrides["external_player_enable"]
                )
                merged["custom"].setdefault("external_player", {})["enable"] = bool(
                    overrides["external_player_enable"]
                )
            if "video_together_enable" in overrides:
                merged.setdefault("custom", {})["video_together_enable"] = bool(
                    overrides["video_together_enable"]
                )
                merged["custom"].setdefault("video_together", {})["enable"] = bool(
                    overrides["video_together_enable"]
                )
        effective = self.resolve_emby()
        if effective.get("source") in ("host", "custom") and effective.get("host"):
            emby_host = str(effective.get("host") or "").strip().rstrip("/")
            emby_key = str(effective.get("apikey") or "").strip()
            play_host = str(effective.get("play_host") or "").strip().rstrip("/")
            server_section = merged.setdefault("server", {})
            proxy_section = merged.setdefault("proxy", {})
            server_section["emby_url"] = emby_host
            proxy_section["emby_url"] = emby_host
            proxy_section["emby_api_key"] = emby_key
            if play_host:
                server_section["emby_proxy_url"] = play_host
                proxy_section["emby_proxy_url"] = play_host
        return merged

    def render(
        self,
        overrides: Optional[dict[str, Any]] = None,
        *,
        mask_sensitive: bool = False,
        config: Optional[dict[str, Any]] = None,
    ) -> str:
        """渲染 YAML 文本；``mask_sensitive=True`` 时对敏感字段值脱敏。"""
        data = self.build_config(overrides)
        if isinstance(config, dict):
            data = _deep_merge(data, config)
        if mask_sensitive:
            data = self._mask_dict(data)
        lines = _render_yaml_lines(data, 0, mask_sensitive=False)
        return "\n".join(lines) + "\n"

    render_yaml = render

    def render_preview(self, overrides: Optional[dict[str, Any]] = None) -> str:
        """渲染脱敏预览文本。"""
        return self.render(overrides, mask_sensitive=True)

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
        http_probe: Optional[Callable[..., Any]] = None,
        process_factory: Optional[Callable[..., Any]] = None,
        health_timeout: float = 2.0,
        stop_timeout: float = 5.0,
        watchdog_interval: float = 5.0,
        auto_restart: bool = True,
        restart_backoff_base: float = 1.0,
        restart_backoff_max: float = 30.0,
        logger: Any = None,
    ) -> None:
        """初始化托管器配置、探测函数与进程管理状态。"""
        self.config = config
        self.renderer = renderer or MediaWarpConfigRenderer(
            config, host_servers=host_servers, emby_resolver=emby_resolver
        )
        self.enabled = _cfg_bool(config, "enabled", False)
        # 统一内置托管：缺失 managed 时默认 True，显式 false 仍向后兼容不自动拉起进程。
        self.managed = _cfg_bool(config, "managed", True)
        self.legacy_base_url = str(_cfg_value(config, "base_url", "") or "").strip().rstrip("/")
        self.config_dir = str(_cfg_value(config, "config_dir", "") or "").strip()
        self.binary_path = str(_cfg_value(config, "binary_path", "") or "").strip()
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
        """读取渲染后生效的本机监听端口。"""
        try:
            rendered = self.renderer.build_config(dict(self.overrides))
            port = int(((rendered.get("server") or {}).get("port", 9099)) or 9099)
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
    def render_config(
        self,
        overrides: Optional[dict[str, Any]] = None,
        *,
        mask_sensitive: bool = False,
    ) -> str:
        """渲染 MediaWarp 配置文本，合并当前托管 overrides。"""
        merged = dict(self.overrides)
        if isinstance(overrides, dict):
            merged = _deep_merge(merged, overrides)
        return self.renderer.render(merged, mask_sensitive=mask_sensitive)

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
        """校验并写入 MediaWarp 配置，返回写入状态与配置哈希。"""
        if isinstance(overrides, dict):
            self.overrides = _deep_merge(self.overrides, overrides)
        text = self.render_config()
        digest = self.renderer.config_hash(text)
        now = int(time.time())
        result: dict[str, Any] = {
            "written": False,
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
        return result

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
            cmd.extend(["-c", str(cfg)])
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
        return subprocess.Popen(  # noqa: S603 - 路径由用户显式配置
            cmd,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=os.name != "nt",
        )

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
        if not self.validate_binary():
            self._last_error = "binary path is missing or not executable"
            return False
        try:
            process = self._create_process(self._build_command())
        except Exception as exc:
            self._last_error = f"failed to start process: {type(exc).__name__}: {exc}"
            return False
        if process is None:
            self._last_error = "process factory returned None"
            return False
        self._process = process
        self._started_at = int(time.time())
        self._last_error = None
        return True

    def start(self) -> bool:
        """启动托管服务；``managed=False`` 时仅置为启用状态不拉起进程。"""
        with self._lock:
            self.enabled = True
            if not self.managed:
                self._manual_stop = False
                return True
            if self._process_alive(self._process):
                return True
            self._manual_stop = False
            self._stop_event.clear()
            ok = self._spawn_locked()
            if not ok:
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
                    self._restarts += 1
                    backoff = self.restart_backoff_base
                    continue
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
