# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 3 多网盘安全级联同步删除核心引擎。

七重安全防护铁律：
1. 默认安全关闭 + 默认 Dry-Run + 默认回收站；
2. Protected Roots 自动白名单与托管根目录边界校验，拒绝符号链接；
3. 系统同步抑制令牌，STRM 同步清理绝不反删网盘；
4. 主动删除冷却表，防止本地监听触发死循环；
5. 滑动窗口批量熔断器，状态持久化至 kv_store；
6. 四重级联清理（硬链 / 网盘源文件 / 同 stem 副文件 / 严格判空目录）；
7. 完整 Dry-Run 预览与 SQLite cascade_delete_logs 审计日志。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Union

try:  # pragma: no cover - 取决于导入方式
    from ..core.logging import logger as _DEFAULT_LOGGER
    from ..core.models import DeleteResult
except ImportError:  # pragma: no cover
    from core.logging import logger as _DEFAULT_LOGGER
    from core.models import DeleteResult


SYSTEM_PROTECTED_ROOTS: tuple[str, ...] = (
    "/", "/media", "/data", "/mnt", "/downloads", "/config",
    "/etc", "/usr", "/var", "/home", "/root",
)

# 常见视频扩展名（与映射扩展名合并后用于目录判空）
COMMON_VIDEO_EXTENSIONS: tuple[str, ...] = (
    ".mkv", ".mp4", ".ts", ".iso", ".avi", ".mov", ".wmv", ".m4v",
    ".rmvb", ".flv", ".webm", ".mpg", ".mpeg", ".m2ts", ".vob", ".3gp",
)

# 目录级孤立刮削文件（仅在 clean_orphan_metadata=True 时允许清理）
ORPHAN_METADATA_NAMES: frozenset[str] = frozenset({
    "season.nfo", "tvshow.nfo", "poster.jpg", "fanart.jpg", "clearlogo.png",
    "banner.jpg", "landscape.jpg", "disc.png", "folder.jpg", "backdrop.jpg",
})

DEFAULT_SIDECAR_EXTENSIONS: tuple[str, ...] = (
    ".nfo", ".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup",
    ".jpg", ".jpeg", ".png", ".webp",
)

_BREAKER_NAMESPACE = "panhub"
_BREAKER_KEY = "cascade_delete_circuit"
_SYNC_SUPPRESS_NAMESPACE = "panhub"
_SYNC_SUPPRESS_KEY = "cascade_sync_suppress"
_SYNC_SUPPRESS_ALIAS_KEY = "panhub_cascade_sync_suppress"
_SYNC_SUPPRESS_PERSIST_TTL = 86400  # 持久化保留 24 小时
_SYNC_SUPPRESS_MAX_ENTRIES = 2000


def _cfg_value(config: Any, name: str, default: Any = None) -> Any:
    if config is None:
        return default
    if isinstance(config, dict):
        value = config.get(name, default)
    else:
        value = getattr(config, name, default)
    return default if value is None else value


def _to_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "y", "on"):
            return True
        if text in ("0", "false", "no", "n", "off", ""):
            return False
    return bool(value)


def _to_int(value: Any, default: int, minimum: Optional[int] = None, maximum: Optional[int] = None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def _parse_prefix_map(raw: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    if not raw:
        return pairs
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
    return sorted(pairs, key=lambda pair: len(pair[0]), reverse=True)


class CascadeDeleteService:
    """多网盘安全级联同步删除服务。"""

    def __init__(
        self,
        config: Any = None,
        store: Any = None,
        registry: Any = None,
        providers: Optional[dict[Any, Any]] = None,
        session_resolver: Any = None,
        notification: Optional[Callable[..., Any]] = None,
        logger: Any = None,
        strm_sync: Any = None,
        sessions: Optional[dict[Any, Any]] = None,
    ) -> None:
        self.config = config
        self.root_config = None
        section = config
        if config is not None:
            if isinstance(config, dict):
                if isinstance(config.get("cascade_delete"), dict):
                    section = config["cascade_delete"]
                    self.root_config = config
                elif any(k in config for k in ("strm_mappings", "accounts")):
                    self.root_config = config
                    section = config.get("cascade_delete") or {}
                elif any(k in config for k in ("enabled", "dry_run", "strm_mappings")):
                    section = config
            else:
                section_obj = getattr(config, "cascade_delete", None)
                if section_obj is not None:
                    section = section_obj
                    self.root_config = config
                elif hasattr(config, "strm_mappings") or hasattr(config, "accounts"):
                    self.root_config = config
        self.cascade_config = section
        self.store = store
        self.registry = registry
        self.providers = providers if providers is not None else {}
        self.session_resolver = session_resolver
        self.sessions = sessions if sessions is not None else {}
        self.notification = notification
        self.strm_sync = strm_sync
        self.logger = logger if logger is not None else _DEFAULT_LOGGER

        self.enabled = _to_bool(_cfg_value(section, "enabled", False), False)
        self.dry_run = _to_bool(_cfg_value(section, "dry_run", True), True)
        self.to_recycle = _to_bool(_cfg_value(section, "to_recycle", True), True)
        self.emby_enabled = _to_bool(_cfg_value(section, "emby_enabled", True), True)
        self.watchdog_enabled = _to_bool(_cfg_value(section, "watchdog_enabled", True), True)
        self.user_protected_roots = [str(x) for x in (_cfg_value(section, "protected_roots", []) or [])]
        self.hardlink_roots = [str(x) for x in (_cfg_value(section, "hardlink_roots", []) or [])]
        self.emby_path_prefix_map = str(_cfg_value(section, "emby_path_prefix_map", "") or "")
        self.webhook_secret = str(_cfg_value(section, "webhook_secret", "") or "")
        self.cooldown_seconds = _to_int(_cfg_value(section, "cooldown_seconds", 60), 60, 0, 3600)
        self.circuit_window_seconds = _to_int(
            _cfg_value(section, "circuit_window_seconds", 300), 300, 10, 86400
        )
        self.max_batch_delete = _to_int(_cfg_value(section, "max_batch_delete", 10), 10, 1, 1000)
        self.delete_sidecars = _to_bool(_cfg_value(section, "delete_sidecars", True), True)
        self.sidecar_extensions = self._normalize_extensions(
            _cfg_value(section, "sidecar_extensions", None), DEFAULT_SIDECAR_EXTENSIONS
        )
        self.delete_empty_dirs = _to_bool(_cfg_value(section, "delete_empty_dirs", True), True)
        self.clean_orphan_metadata = _to_bool(
            _cfg_value(section, "clean_orphan_metadata", False), False
        )
        self.notify_enabled = _to_bool(_cfg_value(section, "notify", True), True)

        import threading

        self._lock = threading.RLock()
        self._sync_suppression: dict[str, float] = {}
        self._cooldown: dict[str, float] = {}
        self._trigger_events: list[tuple[float, int]] = []
        self._window_trigger_count = 0
        self._window_file_count = 0
        self._closed = False
        self.circuit_open = False
        self.circuit_reason = ""
        self.circuit_opened_at: Optional[int] = None
        self._load_breaker_state()
        self._load_sync_suppression()

    # ------------------------------------------------------------------
    # 基础工具
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_extensions(value: Any, default: Iterable[str]) -> list[str]:
        raw = list(value) if isinstance(value, (list, tuple, set)) else list(default)
        if not raw:
            return []
        result: list[str] = []
        seen: set[str] = set()
        for item in raw:
            text = str(item or "").strip().lower()
            if not text:
                continue
            if not text.startswith("."):
                text = "." + text
            if text not in seen:
                seen.add(text)
                result.append(text)
        return result

    def _norm(self, path: Any) -> str:
        text = str(path or "").strip()
        if not text:
            return ""
        try:
            return str(Path(text).expanduser().resolve(strict=False))
        except Exception:
            return text

    def _mappings(self) -> list[Any]:
        if self.root_config is None:
            return []
        raw = _cfg_value(self.root_config, "strm_mappings", []) or []
        return list(raw)

    def _mapping_roots(self) -> list[str]:
        roots: list[str] = []
        for mapping in self._mappings():
            local = str(_cfg_value(mapping, "local_path", "") or "").strip()
            if local:
                roots.append(local)
        return roots

    def _managed_roots(self) -> list[str]:
        roots: list[str] = []
        seen: set[str] = set()
        for raw in [*self._mapping_roots(), *self.hardlink_roots]:
            norm = self._norm(raw)
            if not norm or norm == "/" or norm in seen:
                continue
            seen.add(norm)
            roots.append(norm)
        return roots

    def protected_roots(self) -> list[str]:
        """返回自动合并后的全部受保护根目录列表。"""
        roots: list[str] = []
        seen: set[str] = set()
        for raw in [
            *SYSTEM_PROTECTED_ROOTS,
            *self._mapping_roots(),
            *self.hardlink_roots,
            *self.user_protected_roots,
        ]:
            norm = self._norm(raw)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            roots.append(norm)
        if "/volume*" not in roots:
            roots.append("/volume*")
        return sorted(roots)

    def is_protected_root(self, path: Any) -> bool:
        """判断路径是否为受保护根目录（精确匹配，支持 /volume* 顶层目录）。"""
        norm = self._norm(path)
        if not norm:
            return False
        for root in self.protected_roots():
            if root == "/volume*":
                continue
            if norm == root:
                return True
        try:
            candidate = Path(norm)
            if candidate.parent == Path("/") and candidate.name.startswith("volume"):
                return True
        except Exception:
            pass
        return False

    def is_within_managed_roots(self, path: Any) -> bool:
        norm = self._norm(path)
        if not norm or norm == "/":
            return False
        for root in self._managed_roots():
            if root == "/":
                continue
            if norm == root or norm.startswith(root.rstrip("/") + "/"):
                return True
        return False

    def watch_roots(self) -> list[str]:
        """返回需要监听的 STRM 映射目录与硬链接根目录。"""
        roots: list[str] = []
        seen: set[str] = set()
        for raw in [*self._mapping_roots(), *self.hardlink_roots]:
            norm = self._norm(raw)
            if norm and norm != "/" and norm not in seen:
                seen.add(norm)
                roots.append(norm)
        return sorted(roots)

    def _check_target_safe(self, path: Any, *, require_exists: bool = False, kind: str = "file") -> tuple[bool, str]:
        text = str(path or "").strip()
        if not text:
            return False, "路径为空"
        raw = Path(text)
        if not raw.is_absolute():
            return False, "路径必须为绝对路径"
        try:
            if raw.is_symlink():
                return False, "拒绝符号链接"
        except OSError:
            pass
        norm = self._norm(raw)
        if self.is_protected_root(norm):
            return False, "受保护根目录不可删除"
        if not self.is_within_managed_roots(norm):
            return False, "路径不在托管根目录范围内"
        # 检查从托管根到目标之间的父级链是否存在符号链接目录
        try:
            norm_parent = self._norm(raw.parent)
            for root in self._managed_roots():
                if norm == root or norm.startswith(root.rstrip("/") + "/"):
                    current = raw.parent
                    guard = 0
                    while guard < 256:
                        guard += 1
                        if current.is_symlink():
                            return False, "拒绝符号链接路径"
                        if self._norm(current) == root or current.parent == current:
                            break
                        current = current.parent
                    break
        except OSError:
            pass
        if require_exists:
            try:
                if not raw.exists():
                    return False, "目标不存在"
                if kind == "file" and not raw.is_file():
                    return False, "目标不是普通文件"
                if kind == "dir" and not raw.is_dir():
                    return False, "目标不是目录"
            except OSError:
                return False, "目标不可访问"
        return True, ""

    # ------------------------------------------------------------------
    # 系统同步抑制令牌
    # ------------------------------------------------------------------
    def _load_sync_suppression(self) -> None:
        store = self.store
        if store is None:
            return
        now = time.time()
        loaded: dict[str, float] = {}
        for key in (_SYNC_SUPPRESS_KEY, _SYNC_SUPPRESS_ALIAS_KEY):
            try:
                state = store.get_kv(_SYNC_SUPPRESS_NAMESPACE, key)
            except Exception:
                state = None
            if isinstance(state, dict):
                for path_key, expiry in state.items():
                    try:
                        expiry_value = float(expiry)
                    except (TypeError, ValueError):
                        continue
                    if expiry_value > now:
                        loaded[str(path_key)] = max(loaded.get(str(path_key), 0.0), expiry_value)
        if loaded:
            with self._lock:
                for path_key, expiry_value in loaded.items():
                    current = self._sync_suppression.get(path_key)
                    if current is None or expiry_value > current:
                        self._sync_suppression[path_key] = expiry_value

    def _persist_sync_suppression_locked(self) -> None:
        store = self.store
        if store is None:
            return
        now = time.time()
        self._prune_expiring_locked(self._sync_suppression, now)
        # 持久化副本保留至少 24 小时 TTL，并按容量清理过期/最旧项
        persisted: dict[str, float] = {}
        for path_key, expiry in self._sync_suppression.items():
            persisted[path_key] = max(float(expiry), now + float(_SYNC_SUPPRESS_PERSIST_TTL))
        if len(persisted) > _SYNC_SUPPRESS_MAX_ENTRIES:
            ordered = sorted(persisted.items(), key=lambda item: item[1], reverse=True)
            persisted = dict(ordered[:_SYNC_SUPPRESS_MAX_ENTRIES])
        for key in (_SYNC_SUPPRESS_KEY, _SYNC_SUPPRESS_ALIAS_KEY):
            try:
                store.set_kv(_SYNC_SUPPRESS_NAMESPACE, key, persisted)
            except Exception:
                pass

    def register_sync_suppression(self, paths: Iterable[Any], ttl_seconds: int = 120) -> int:
        if isinstance(paths, (str, Path)):
            items = [paths]
        else:
            items = list(paths or [])
        expiry = time.time() + max(0.0, float(ttl_seconds))
        count = 0
        with self._lock:
            for raw in items:
                norm = self._norm(raw)
                if not norm:
                    continue
                self._sync_suppression[norm] = expiry
                count += 1
            self._prune_expiring_locked(self._sync_suppression, time.time())
            self._persist_sync_suppression_locked()
        return count

    def is_sync_suppressed(self, path: Any) -> bool:
        norm = self._norm(path)
        if not norm:
            return False
        now = time.time()
        with self._lock:
            self._prune_expiring_locked(self._sync_suppression, now)
            expiry = self._sync_suppression.get(norm)
            return bool(expiry is not None and expiry > now)

    # ------------------------------------------------------------------
    # 主动删除冷却
    # ------------------------------------------------------------------
    def mark_cooldown(self, paths: Iterable[Any]) -> int:
        if isinstance(paths, (str, Path)):
            items = [paths]
        else:
            items = list(paths or [])
        expiry = time.time() + max(0, self.cooldown_seconds)
        count = 0
        with self._lock:
            for raw in items:
                norm = self._norm(raw)
                if not norm:
                    continue
                self._cooldown[norm] = expiry
                count += 1
            self._prune_expiring_locked(self._cooldown, time.time())
        return count

    def is_in_cooldown(self, path: Any) -> bool:
        norm = self._norm(path)
        if not norm:
            return False
        now = time.time()
        with self._lock:
            self._prune_expiring_locked(self._cooldown, now)
            expiry = self._cooldown.get(norm)
            return bool(expiry is not None and expiry > now)

    @staticmethod
    def _prune_expiring_locked(table: dict[str, float], now: float) -> None:
        expired = [key for key, expiry in table.items() if expiry <= now]
        for key in expired:
            table.pop(key, None)

    # ------------------------------------------------------------------
    # 滑动窗口熔断器
    # ------------------------------------------------------------------
    def _load_breaker_state(self) -> None:
        store = self.store
        if store is None:
            return
        try:
            state = store.get_kv(_BREAKER_NAMESPACE, _BREAKER_KEY)
        except Exception:
            state = None
        if isinstance(state, dict) and bool(state.get("open") or state.get("circuit_open")):
            self.circuit_open = True
            self.circuit_reason = str(state.get("reason") or state.get("circuit_reason") or "")
            opened = state.get("opened_at", state.get("circuit_opened_at"))
            try:
                self.circuit_opened_at = int(opened) if opened is not None else int(time.time())
            except (TypeError, ValueError):
                self.circuit_opened_at = int(time.time())

    def _persist_breaker(self) -> None:
        store = self.store
        if store is None:
            return
        state = {
            "open": bool(self.circuit_open),
            "circuit_open": bool(self.circuit_open),
            "reason": self.circuit_reason,
            "circuit_reason": self.circuit_reason,
            "opened_at": self.circuit_opened_at,
            "circuit_opened_at": self.circuit_opened_at,
            "updated_at": int(time.time()),
        }
        try:
            store.set_kv(_BREAKER_NAMESPACE, _BREAKER_KEY, state)
        except Exception:
            pass

    def _prune_window_locked(self, now: float) -> None:
        cutoff = now - float(self.circuit_window_seconds)
        self._trigger_events = [(ts, count) for ts, count in self._trigger_events if ts >= cutoff]
        self._window_trigger_count = len(self._trigger_events)
        self._window_file_count = sum(count for _, count in self._trigger_events)

    def _record_trigger(self, file_count: int) -> bool:
        """记录一次触发；返回是否因超过阈值或已打开而处于熔断状态。"""
        opened_now = False
        now = time.time()
        with self._lock:
            if self.circuit_open:
                return True
            self._prune_window_locked(now)
            self._trigger_events.append((now, max(1, int(file_count or 1))))
            self._prune_window_locked(now)
            if (
                self._window_trigger_count > self.max_batch_delete
                or self._window_file_count > self.max_batch_delete
            ):
                self.circuit_open = True
                self.circuit_reason = (
                    f"滑动窗口内触发次数({self._window_trigger_count})或待删文件数"
                    f"({self._window_file_count})超过阈值 {self.max_batch_delete}"
                )
                self.circuit_opened_at = int(now)
                self._persist_breaker()
                opened_now = True
            result = bool(self.circuit_open)
        if opened_now:
            self._notify(
                "PanHub 级联删除熔断器已触发",
                f"{self.circuit_reason}，后续自动级联删除已暂停，请人工确认后调用 reset-breaker 解除。",
            )
        return result

    def reset_breaker(self) -> dict[str, Any]:
        """手动解除熔断器并清空滑动窗口计数。"""
        with self._lock:
            self.circuit_open = False
            self.circuit_reason = ""
            self.circuit_opened_at = None
            self._trigger_events = []
            self._window_trigger_count = 0
            self._window_file_count = 0
            self._persist_breaker()
            return {
                "reset": True,
                "circuit_open": False,
                "circuit_reason": "",
                "circuit_opened_at": None,
                "window_count": 0,
                "window_file_count": 0,
                "window_seconds": self.circuit_window_seconds,
                "max_batch_delete": self.max_batch_delete,
            }

    def _notify(self, title: str, text: str) -> None:
        if not self.notify_enabled:
            return
        callback = self.notification
        if not callable(callback):
            return
        try:
            callback(title, text)
            return
        except TypeError:
            pass
        except Exception:
            return
        try:
            callback(text)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 审计日志与统计
    # ------------------------------------------------------------------
    def _log(
        self,
        *,
        trigger_source: str,
        trigger_path: str,
        asset: Any = None,
        dry_run: bool,
        status: str,
        deleted_hardlinks: Optional[list[str]] = None,
        deleted_sidecars: Optional[list[str]] = None,
        deleted_dirs: Optional[list[str]] = None,
        cloud_deleted: bool = False,
        message: str = "",
        to_recycle: Optional[bool] = None,
    ) -> int:
        if self.store is None:
            return 0
        entry = {
            "trigger_source": trigger_source,
            "trigger_path": str(trigger_path or ""),
            "provider": getattr(asset, "provider", None) if asset is not None else None,
            "account_id": getattr(asset, "account_id", None) if asset is not None else None,
            "cloud_file_id": getattr(asset, "file_id", None) if asset is not None else None,
            "cloud_path": getattr(asset, "cloud_path", None) if asset is not None else None,
            "dry_run": bool(dry_run),
            "to_recycle": bool(self.to_recycle if to_recycle is None else to_recycle),
            "status": status,
            "deleted_hardlinks": list(deleted_hardlinks or []),
            "deleted_sidecars": list(deleted_sidecars or []),
            "deleted_dirs": list(deleted_dirs or []),
            "cloud_deleted": bool(cloud_deleted),
            "message": str(message or ""),
        }
        try:
            return int(self.store.record_cascade_delete_log(entry))
        except Exception:
            return 0

    def stats(self) -> dict[str, Any]:
        if self.store is None:
            return {
                "total": 0, "planned": 0, "succeeded": 0, "skipped": 0,
                "blocked": 0, "circuit_open": 0, "failed": 0,
            }
        try:
            return dict(self.store.get_cascade_delete_stats())
        except Exception:
            return {
                "total": 0, "planned": 0, "succeeded": 0, "skipped": 0,
                "blocked": 0, "circuit_open": 0, "failed": 0,
            }

    def status(self) -> dict[str, Any]:
        with self._lock:
            self._prune_window_locked(time.time())
            window_trigger = self._window_trigger_count
            window_files = self._window_file_count
            return {
                "enabled": bool(self.enabled),
                "dry_run": bool(self.dry_run),
                "to_recycle": bool(self.to_recycle),
                "emby_enabled": bool(self.emby_enabled),
                "watchdog_enabled": bool(self.watchdog_enabled),
                "protected_roots": self.protected_roots(),
                "managed_roots": self._managed_roots(),
                "circuit_open": bool(self.circuit_open),
                "circuit_reason": self.circuit_reason,
                "circuit_opened_at": self.circuit_opened_at,
                "window_seconds": self.circuit_window_seconds,
                "window_count": window_trigger,
                "window_file_count": window_files,
                "max_batch_delete": self.max_batch_delete,
                "cooldown_seconds": self.cooldown_seconds,
                "webhook_secret_configured": bool(self.webhook_secret),
                "stats": self.stats(),
            }

    # ------------------------------------------------------------------
    # 硬链 / 副文件 / 目录扫描
    # ------------------------------------------------------------------
    def _video_extensions(self) -> set[str]:
        exts = {ext.lower() for ext in COMMON_VIDEO_EXTENSIONS}
        for mapping in self._mappings():
            raw = _cfg_value(mapping, "extensions", []) or []
            for item in raw:
                text = str(item or "").strip().lower()
                if not text:
                    continue
                if not text.startswith("."):
                    text = "." + text
                exts.add(text)
        return exts

    def _find_hardlinks(self, path: str, asset: Any) -> list[str]:
        norm_trigger = self._norm(path)
        if not norm_trigger:
            return []
        candidates: list[str] = []
        seen: set[str] = set()

        def add_candidate(raw: Any) -> None:
            text = str(raw or "").strip()
            if not text:
                return
            norm = self._norm(text)
            if not norm or norm == norm_trigger or norm in seen:
                return
            ok, _reason = self._check_target_safe(text, require_exists=True, kind="file")
            if not ok:
                return
            seen.add(norm)
            candidates.append(str(Path(text)))

        for registered in getattr(asset, "hardlink_paths", None) or []:
            add_candidate(registered)

        relative: Optional[Path] = None
        for root in self._mapping_roots():
            root_norm = self._norm(root)
            if not root_norm or root_norm == "/":
                continue
            if norm_trigger.startswith(root_norm.rstrip("/") + "/"):
                try:
                    relative = Path(norm_trigger).relative_to(Path(root_norm))
                except ValueError:
                    relative = None
                break
        base_name = Path(norm_trigger).name
        for hardlink_root in self.hardlink_roots:
            root_path = Path(str(hardlink_root)).expanduser()
            if relative is not None:
                add_candidate(root_path / relative)
            add_candidate(root_path / base_name)
        return candidates

    def _find_sidecars(self, source_paths: Iterable[str]) -> list[str]:
        if not self.delete_sidecars:
            return []
        allowed = set(self.sidecar_extensions)
        if not allowed:
            return []
        results: list[str] = []
        seen: set[str] = set()
        for source in source_paths:
            if not source:
                continue
            src_path = Path(str(source))
            directory = src_path.parent
            try:
                if not directory.exists() or not directory.is_dir():
                    continue
                entries = list(directory.iterdir())
            except OSError:
                continue
            stem = src_path.stem
            if not stem:
                continue
            for entry in entries:
                try:
                    if entry.is_symlink() or not entry.is_file():
                        continue
                except OSError:
                    continue
                name = entry.name
                if name == src_path.name or not name.startswith(stem):
                    continue
                rest = name[len(stem):]
                if not rest:
                    continue
                if not (rest.startswith(".") or rest.startswith("-thumb.")):
                    continue
                lowered = name.lower()
                if not any(lowered.endswith(ext) for ext in allowed):
                    continue
                ok, _reason = self._check_target_safe(str(entry), require_exists=True, kind="file")
                if not ok:
                    continue
                norm = self._norm(entry)
                if not norm or norm in seen:
                    continue
                seen.add(norm)
                results.append(str(entry))
        return results

    def _scan_cleanup_tree(
        self,
        directory: Path,
        allowed_removed: set[str],
        video_exts: set[str],
    ) -> tuple[bool, list[Path], list[Path]]:
        """递归检查目录及其子目录：返回 (是否可删, 孤立刮削文件, 可删目录自底向上)。"""
        orphans: list[Path] = []
        dirs: list[Path] = []

        def walk(current: Path) -> bool:
            try:
                entries = list(current.iterdir())
            except OSError:
                return False
            for entry in entries:
                try:
                    if entry.is_symlink():
                        return False
                    if entry.is_dir():
                        if not walk(entry):
                            return False
                        dirs.append(entry)
                    elif entry.is_file():
                        norm = self._norm(entry)
                        if norm in allowed_removed:
                            continue
                        lower = entry.name.lower()
                        ext = entry.suffix.lower()
                        if ext == ".strm" or ext in video_exts:
                            return False
                        if self.clean_orphan_metadata and lower in ORPHAN_METADATA_NAMES:
                            orphans.append(entry)
                        else:
                            return False
                    else:
                        return False
                except OSError:
                    return False
            dirs.append(current)
            return True

        ok = walk(directory)
        if not ok:
            return False, [], []
        return True, orphans, dirs

    def _preview_dirs(
        self,
        start_dirs: Iterable[Path],
        allowed_removed: set[str],
    ) -> tuple[list[str], list[str]]:
        planned: list[str] = []
        orphan_metadata: list[str] = []
        seen: set[str] = set()
        seen_orphans: set[str] = set()
        video_exts = self._video_extensions()
        virtual_removed = set(allowed_removed)
        for start in start_dirs:
            try:
                cur = Path(self._norm(start))
            except Exception:
                continue
            guard = 0
            while guard < 256:
                guard += 1
                if self.is_protected_root(cur):
                    break
                if not self.is_within_managed_roots(cur):
                    break
                try:
                    if not cur.exists() or not cur.is_dir() or cur.is_symlink():
                        break
                except OSError:
                    break
                ok, orphans, dirs = self._scan_cleanup_tree(cur, virtual_removed, video_exts)
                if not ok:
                    break
                for orphan in orphans:
                    text = str(orphan)
                    if text not in seen_orphans:
                        seen_orphans.add(text)
                        orphan_metadata.append(text)
                for directory in dirs:
                    if self.is_protected_root(directory) or not self.is_within_managed_roots(directory):
                        continue
                    text = str(directory)
                    if text not in seen:
                        seen.add(text)
                        planned.append(text)
                    virtual_removed.add(self._norm(directory))
                cur = cur.parent
        return planned, orphan_metadata

    def _cleanup_empty_dirs(self, start_dirs: Iterable[Path]) -> list[str]:
        deleted_dirs: list[str] = []
        deleted_seen: set[str] = set()
        video_exts = self._video_extensions()
        starts: list[Path] = []
        seen_starts: set[str] = set()
        for start in start_dirs:
            norm = self._norm(start)
            if norm and norm not in seen_starts:
                seen_starts.add(norm)
                starts.append(Path(norm))
        for start in starts:
            cur = start
            guard = 0
            while guard < 256:
                guard += 1
                if self.is_protected_root(cur):
                    break
                if not self.is_within_managed_roots(cur):
                    break
                try:
                    if not cur.exists() or not cur.is_dir() or cur.is_symlink():
                        break
                except OSError:
                    break
                ok, orphans, dirs = self._scan_cleanup_tree(cur, set(), video_exts)
                if not ok:
                    break
                for orphan in orphans:
                    safe, _reason = self._check_target_safe(str(orphan), require_exists=True, kind="file")
                    if not safe:
                        continue
                    self.mark_cooldown([str(orphan)])
                    try:
                        orphan.unlink()
                    except OSError:
                        continue
                removed_cur = False
                for directory in dirs:
                    if self.is_protected_root(directory) or not self.is_within_managed_roots(directory):
                        continue
                    try:
                        if directory.is_symlink() or not directory.is_dir():
                            continue
                        if any(directory.iterdir()):
                            continue
                        directory.rmdir()
                    except OSError:
                        continue
                    text = str(directory)
                    if text not in deleted_seen:
                        deleted_seen.add(text)
                        deleted_dirs.append(text)
                    if text == str(cur):
                        removed_cur = True
                if not removed_cur:
                    break
                cur = cur.parent
        return deleted_dirs

    # ------------------------------------------------------------------
    # 预览计划
    # ------------------------------------------------------------------
    @staticmethod
    def _asset_public(asset: Any) -> Optional[dict[str, Any]]:
        if asset is None:
            return None
        return {
            "id": getattr(asset, "id", None),
            "provider": getattr(asset, "provider", None),
            "account_id": getattr(asset, "account_id", None),
            "file_id": getattr(asset, "file_id", None),
            "file_name": getattr(asset, "file_name", None),
            "cloud_path": getattr(asset, "cloud_path", None),
            "strm_path": getattr(asset, "strm_path", None),
            "hardlink_paths": list(getattr(asset, "hardlink_paths", None) or []),
            "status": getattr(asset, "status", None),
            "cascade_state": getattr(asset, "cascade_state", None),
        }

    @staticmethod
    def _matched_asset_summary(asset: Any) -> Optional[dict[str, Any]]:
        if asset is None:
            return None
        return {
            "provider": getattr(asset, "provider", None),
            "account_id": getattr(asset, "account_id", None),
            "file_id": getattr(asset, "file_id", None),
            "file_name": getattr(asset, "file_name", None),
            "cloud_path": getattr(asset, "cloud_path", None),
            "strm_path": getattr(asset, "strm_path", None),
            "status": getattr(asset, "status", None),
        }

    def _cloud_file_summary(self, asset: Any) -> Optional[dict[str, Any]]:
        if asset is None:
            return None
        return {
            "provider": getattr(asset, "provider", None),
            "account_id": getattr(asset, "account_id", None),
            "file_id": getattr(asset, "file_id", None),
            "cloud_path": getattr(asset, "cloud_path", None),
            "file_name": getattr(asset, "file_name", None),
            "size": getattr(asset, "file_size", None),
            "to_recycle": bool(self.to_recycle),
        }

    def _build_plan(self, path: str, asset: Any) -> dict[str, Any]:
        trigger = Path(path)
        normalized_path = self._norm(path)
        deleted_strm: Optional[str] = str(trigger) if trigger.exists() and trigger.is_file() else None
        hardlinks = self._find_hardlinks(path, asset)
        sidecars = self._find_sidecars([path, *hardlinks])
        removed_norm = {self._norm(p) for p in [deleted_strm, *hardlinks, *sidecars] if p}
        start_dirs = [trigger.parent] + [Path(hl).parent for hl in hardlinks]
        dirs, orphan_metadata = self._preview_dirs(start_dirs, removed_norm)
        blocked_reasons: list[str] = []
        if self.is_protected_root(path):
            blocked_reasons.append("目标路径为受保护根目录")
        if not self.is_within_managed_roots(path):
            blocked_reasons.append("路径不在托管根目录范围内")
        if self.is_sync_suppressed(path):
            blocked_reasons.append("命中系统同步抑制令牌")
        if self.is_in_cooldown(path):
            blocked_reasons.append("路径处于主动删除冷却期内")
        if self.circuit_open:
            blocked_reasons.append(f"熔断器已打开: {self.circuit_reason}")
        return {
            "path": str(path),
            "normalized_path": normalized_path,
            "mapped_local_path": normalized_path,
            "dry_run": True,
            "status": "planned",
            "asset": self._asset_public(asset),
            "matched_asset": self._matched_asset_summary(asset),
            "cloud_file": self._cloud_file_summary(asset),
            "provider": getattr(asset, "provider", None),
            "account_id": getattr(asset, "account_id", None),
            "file_id": getattr(asset, "file_id", None),
            "cloud_path": getattr(asset, "cloud_path", None),
            "cloud_delete": {
                "provider": getattr(asset, "provider", None),
                "account_id": getattr(asset, "account_id", None),
                "file_id": getattr(asset, "file_id", None),
                "cloud_path": getattr(asset, "cloud_path", None),
                "to_recycle": bool(self.to_recycle),
                "enabled": bool(self.enabled),
            },
            "deleted_strm": deleted_strm,
            "hardlinks": hardlinks,
            "sidecars": sidecars,
            "dirs": dirs,
            "empty_dirs": dirs,
            "orphan_metadata": orphan_metadata,
            "blocked_reasons": blocked_reasons,
            "would_execute": bool(not blocked_reasons),
            "protected_root": False,
            "within_managed_roots": True,
            "suppressed": False,
            "in_cooldown": False,
            "circuit_open": bool(self.circuit_open),
            "message": "Dry-Run 预览：未执行任何实际删除",
        }

    def _blocked_result(self, path: str, status: str, message: str) -> dict[str, Any]:
        normalized_path = self._norm(path)
        reason_text = str(message or "")
        return {
            "path": str(path or ""),
            "normalized_path": normalized_path,
            "mapped_local_path": normalized_path,
            "dry_run": True,
            "status": status,
            "asset": None,
            "matched_asset": None,
            "cloud_file": None,
            "provider": None,
            "account_id": None,
            "file_id": None,
            "cloud_path": None,
            "cloud_delete": None,
            "deleted_strm": None,
            "hardlinks": [],
            "sidecars": [],
            "dirs": [],
            "empty_dirs": [],
            "orphan_metadata": [],
            "blocked_reasons": [reason_text] if reason_text else [],
            "would_execute": False,
            "protected_root": self.is_protected_root(path),
            "within_managed_roots": self.is_within_managed_roots(path),
            "suppressed": self.is_sync_suppressed(path),
            "in_cooldown": self.is_in_cooldown(path),
            "circuit_open": bool(self.circuit_open),
            "message": message,
        }

    # ------------------------------------------------------------------
    # Dry-Run 演练
    # ------------------------------------------------------------------
    def dry_run_path(self, path: str) -> dict[str, Any]:
        """只读演练：无论 enabled 是否开启均可调用，返回完整预览计划并记审计日志。"""
        raw_path = str(path or "").strip()
        if not raw_path:
            result = self._blocked_result(raw_path, "blocked", "路径为空")
            result["log_id"] = self._log(
                trigger_source="manual_dry_run", trigger_path=raw_path, dry_run=True,
                status="blocked", message=result["message"],
            )
            return result
        ok, reason = self._check_target_safe(raw_path, require_exists=False)
        if not ok:
            result = self._blocked_result(raw_path, "blocked", reason)
            result["log_id"] = self._log(
                trigger_source="manual_dry_run", trigger_path=raw_path, dry_run=True,
                status="blocked", message=reason,
            )
            return result
        if self.is_sync_suppressed(raw_path):
            result = self._blocked_result(raw_path, "skipped", "命中系统同步抑制令牌，跳过")
            result["suppressed"] = True
            result["log_id"] = self._log(
                trigger_source="manual_dry_run", trigger_path=raw_path, dry_run=True,
                status="skipped", message=result["message"],
            )
            return result
        if self.is_in_cooldown(raw_path):
            result = self._blocked_result(raw_path, "skipped", "路径处于主动删除冷却期内，跳过")
            result["in_cooldown"] = True
            result["log_id"] = self._log(
                trigger_source="manual_dry_run", trigger_path=raw_path, dry_run=True,
                status="skipped", message=result["message"],
            )
            return result
        matched_assets = self._find_matching_assets(raw_path)
        conflict_reason = self._active_conflict_reason(matched_assets)
        if conflict_reason:
            result = self._blocked_result(raw_path, "blocked", conflict_reason)
            if matched_assets:
                result["asset"] = self._asset_public(matched_assets[0])
                result["matched_asset"] = self._matched_asset_summary(matched_assets[0])
            result["log_id"] = self._log(
                trigger_source="manual_dry_run", trigger_path=raw_path, dry_run=True,
                status="blocked", message=conflict_reason,
            )
            return result
        asset = None
        for item in matched_assets:
            if str(getattr(item, "status", "") or "") == "active":
                asset = item
                break
        if asset is None and matched_assets:
            asset = matched_assets[0]
        if asset is None:
            result = self._blocked_result(raw_path, "skipped", "未找到关联资产记录，跳过")
            result["log_id"] = self._log(
                trigger_source="manual_dry_run", trigger_path=raw_path, dry_run=True,
                status="skipped", message=result["message"],
            )
            return result
        plan = self._build_plan(raw_path, asset)
        plan["trigger_source"] = "manual_dry_run"
        plan["log_id"] = self._log(
            trigger_source="manual_dry_run",
            trigger_path=raw_path,
            asset=asset,
            dry_run=True,
            status="planned",
            message=plan["message"],
        )
        return plan

    # ------------------------------------------------------------------
    # 网盘删除与资产状态
    # ------------------------------------------------------------------
    def _resolve_provider(self, provider_id: str, account_id: str) -> Any:
        keys: list[Any] = [
            (provider_id, str(account_id)),
            f"{provider_id}:{account_id}",
            str(account_id),
            provider_id,
        ]
        for key in keys:
            if key in self.providers:
                candidate = self.providers[key]
                if isinstance(candidate, type):
                    try:
                        return candidate(account_id=account_id)
                    except TypeError:
                        return candidate()
                return candidate
        registry = self.registry
        if registry is not None:
            for method in ("get_instance", "get_runtime", "get_cached_instance"):
                fn = getattr(registry, method, None)
                if callable(fn):
                    try:
                        instance = fn(provider_id, str(account_id))
                    except Exception:
                        instance = None
                    if instance is not None:
                        return instance
        return None

    def _resolve_session(self, provider_obj: Any, provider_id: str, account_id: str) -> Any:
        key = (str(provider_id), str(account_id))
        if key in self.sessions:
            return self.sessions[key]
        if callable(self.session_resolver):
            try:
                session = self.session_resolver(provider_id, str(account_id))
            except TypeError:
                session = self.session_resolver(provider_obj, str(account_id))
            if session is not None:
                return session
        return None

    def _mark_asset_cascade_done(self, asset: Any, status: str, source: str) -> None:
        if self.store is None or asset is None:
            return
        now = int(time.time())
        try:
            with self.store.transaction() as conn:
                conn.execute(
                    """
                    UPDATE assets SET
                        status=?, deleted_at=?, delete_source=?, cascade_state='completed', updated_at=?
                    WHERE provider=? AND account_id=? AND file_id=?
                    """,
                    (
                        status, now, source, now,
                        getattr(asset, "provider", ""),
                        getattr(asset, "account_id", ""),
                        str(getattr(asset, "file_id", "")),
                    ),
                )
        except Exception:
            pass

    def _delete_cloud_file(self, asset: Any, trigger_source: str) -> tuple[bool, str, Optional[bool]]:
        provider_id = str(getattr(asset, "provider", "") or "")
        account_id = str(getattr(asset, "account_id", "") or "")
        file_id = str(getattr(asset, "file_id", "") or "")
        if not provider_id or not account_id or not file_id:
            return False, "资产缺少 provider/account_id/file_id，无法删除网盘文件", None
        provider_obj = self._resolve_provider(provider_id, account_id)
        if provider_obj is None:
            return False, f"未找到网盘驱动实例: {provider_id}/{account_id}", None
        session = self._resolve_session(provider_obj, provider_id, account_id)
        if session is None:
            return False, f"未找到账号认证会话: {provider_id}/{account_id}", None
        delete_files = getattr(provider_obj, "delete_files", None)
        if not callable(delete_files):
            return False, "当前驱动不支持文件删除", None
        try:
            result = delete_files(session, [file_id], to_recycle=self.to_recycle)
        except Exception as exc:
            return False, f"网盘删除失败: {type(exc).__name__}: {exc}", None
        success = False
        message = ""
        actual_to_recycle: Optional[bool] = None
        if isinstance(result, dict):
            success = bool(result.get("success"))
            if result.get("to_recycle") is not None:
                actual_to_recycle = bool(result.get("to_recycle"))
            failed = result.get("failed") or {}
            if isinstance(failed, dict) and failed:
                success = False
                detail = "; ".join(f"{k}: {v}" for k, v in list(failed.items())[:3])
                message = f"网盘删除部分失败: {detail}"
            else:
                message = str(result.get("message") or "")
        elif isinstance(result, DeleteResult) or hasattr(result, "success"):
            success = bool(getattr(result, "success", False))
            if getattr(result, "to_recycle", None) is not None:
                actual_to_recycle = bool(getattr(result, "to_recycle"))
            failed = getattr(result, "failed", None) or {}
            if isinstance(failed, dict) and failed:
                success = False
                message = "; ".join(f"{k}: {v}" for k, v in list(failed.items())[:3])
        if not success:
            return False, message or "网盘删除返回失败", actual_to_recycle
        effective_recycle = self.to_recycle if actual_to_recycle is None else bool(actual_to_recycle)
        status = "recycled" if effective_recycle else "deleted"
        self._mark_asset_cascade_done(asset, status, trigger_source)
        return True, message or ("已移入回收站" if effective_recycle else "已删除"), effective_recycle

    # ------------------------------------------------------------------
    # 级联删除入口
    # ------------------------------------------------------------------
    def _find_matching_assets(self, raw_path: str) -> list[Any]:
        if self.store is None:
            return []
        finder = getattr(self.store, "find_assets_by_local_path", None)
        if callable(finder):
            try:
                matches = list(finder(raw_path) or [])
                if matches:
                    return matches
            except Exception:
                pass
        try:
            single = self.store.find_asset_by_local_path(raw_path)
        except Exception:
            single = None
        return [single] if single is not None else []

    def _active_conflict_reason(self, assets: list[Any]) -> str:
        distinct: list[str] = []
        for item in assets:
            if str(getattr(item, "status", "") or "") != "active":
                continue
            file_id = str(getattr(item, "file_id", "") or "")
            if file_id and file_id not in distinct:
                distinct.append(file_id)
        if len(distinct) > 1:
            return (
                f"本地路径同时命中多个不同 file_id 的 active 资产（{', '.join(distinct)}），"
                "存在资产冲突，已拒绝自动级联删除"
            )
        return ""

    def handle_local_delete(
        self,
        path: str,
        *,
        trigger_source: str = "fs_watcher",
        dry_run: Optional[bool] = None,
    ) -> dict[str, Any]:
        """监听/手工触发的级联删除主入口（仅 enabled 且非 dry_run 时真正执行）。"""
        raw_path = str(path or "").strip()
        if not raw_path:
            result = self._blocked_result(raw_path, "blocked", "路径为空")
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path, dry_run=True,
                status="blocked", message=result["message"],
            )
            return result

        # 安全铁律：全局配置 dry_run=True 时绝不允许内部调用用 dry_run=False 绕过
        effective_dry_run = True if self.dry_run else bool(dry_run)

        if not self.enabled:
            result = self._blocked_result(raw_path, "skipped", "级联删除未启用，已跳过")
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path, dry_run=True,
                status="skipped", message=result["message"],
            )
            return result

        if self.circuit_open:
            message = f"熔断器已打开，暂停自动级联删除: {self.circuit_reason}"
            result = self._blocked_result(raw_path, "circuit_open", message)
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path,
                dry_run=effective_dry_run,
                status="circuit_open", message=message,
            )
            return result

        ok, reason = self._check_target_safe(raw_path, require_exists=False)
        if not ok:
            result = self._blocked_result(raw_path, "blocked", reason)
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path,
                dry_run=effective_dry_run,
                status="blocked", message=reason,
            )
            return result

        if self.is_sync_suppressed(raw_path):
            message = "命中系统同步抑制令牌，跳过级联删除以防误删网盘"
            result = self._blocked_result(raw_path, "skipped", message)
            result["suppressed"] = True
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path,
                dry_run=effective_dry_run,
                status="skipped", message=message,
            )
            return result

        if self.is_in_cooldown(raw_path):
            message = "路径处于主动删除冷却期内，跳过以避免死循环"
            result = self._blocked_result(raw_path, "skipped", message)
            result["in_cooldown"] = True
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path,
                dry_run=effective_dry_run,
                status="skipped", message=message,
            )
            return result

        matched_assets = self._find_matching_assets(raw_path)
        conflict_reason = self._active_conflict_reason(matched_assets)
        if conflict_reason:
            result = self._blocked_result(raw_path, "blocked", conflict_reason)
            if matched_assets:
                result["asset"] = self._asset_public(matched_assets[0])
                result["matched_asset"] = self._matched_asset_summary(matched_assets[0])
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path,
                dry_run=effective_dry_run,
                status="blocked", message=conflict_reason,
            )
            return result

        asset: Any = None
        for item in matched_assets:
            if str(getattr(item, "status", "") or "") == "active":
                asset = item
                break
        if asset is None and matched_assets:
            asset = matched_assets[0]
        if asset is None:
            message = "未找到关联资产记录，跳过级联删除"
            result = self._blocked_result(raw_path, "skipped", message)
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path,
                dry_run=effective_dry_run,
                status="skipped", message=message,
            )
            return result

        if trigger_source in ("emby_webhook", "fs_watcher"):
            guard_assets = matched_assets or [asset]
            if any(
                str(getattr(item, "status", "") or "") == "missing"
                or str(getattr(item, "delete_source", "") or "") == "sync"
                for item in guard_assets
            ):
                message = "资产已由系统同步标记为 missing，跳过自动级联删除以防误删网盘"
                result = self._blocked_result(raw_path, "skipped", message)
                result["asset"] = self._asset_public(asset)
                result["matched_asset"] = self._matched_asset_summary(asset)
                result["log_id"] = self._log(
                    trigger_source=trigger_source, trigger_path=raw_path, asset=asset,
                    dry_run=effective_dry_run,
                    status="skipped", message=message,
                )
                return result

        if str(getattr(asset, "status", "") or "") in ("recycled", "deleted"):
            message = "关联资产已处于回收站/已删除状态，跳过重复级联删除"
            result = self._blocked_result(raw_path, "skipped", message)
            result["asset"] = self._asset_public(asset)
            result["matched_asset"] = self._matched_asset_summary(asset)
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path, asset=asset,
                dry_run=effective_dry_run,
                status="skipped", message=message,
            )
            return result

        plan = self._build_plan(raw_path, asset)
        pending_count = 1 + len(plan["hardlinks"]) + len(plan["sidecars"])
        if self._record_trigger(pending_count):
            message = f"熔断器已打开，暂停自动级联删除: {self.circuit_reason}"
            result = self._blocked_result(raw_path, "circuit_open", message)
            result["asset"] = self._asset_public(asset)
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path, asset=asset,
                dry_run=effective_dry_run,
                status="circuit_open", message=message,
            )
            return result

        if effective_dry_run:
            result = dict(plan)
            result["trigger_source"] = trigger_source
            result["dry_run"] = True
            result["message"] = "Dry-Run 模式：仅生成预览计划，未执行任何实际删除"
            result["log_id"] = self._log(
                trigger_source=trigger_source, trigger_path=raw_path, asset=asset,
                dry_run=True, status="planned", message=result["message"],
            )
            return result

        return self._execute_cascade(raw_path, asset, plan, trigger_source)

    # 兼容常见别名调用
    def process_deleted_path(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self.handle_local_delete(path, **kwargs)

    def handle_path(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self.handle_local_delete(path, **kwargs)

    def on_local_file_deleted(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self.handle_local_delete(path, **kwargs)

    def handle_deleted_path(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self.handle_local_delete(path, **kwargs)

    def cascade_delete_path(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self.handle_local_delete(path, **kwargs)

    def delete_local_path(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self.handle_local_delete(path, **kwargs)

    def _execute_cascade(
        self,
        raw_path: str,
        asset: Any,
        plan: dict[str, Any],
        trigger_source: str,
    ) -> dict[str, Any]:
        deleted_hardlinks: list[str] = []
        deleted_sidecars: list[str] = []
        deleted_dirs: list[str] = []
        deleted_strm: Optional[str] = None
        messages: list[str] = []
        # 主动删除前先写入冷却表，避免监听回调再次触发形成死循环
        self.mark_cooldown([raw_path])

        # Step 1a：若本地 .strm 仍存在则纳入清理（触发文件通常已被外部删除）
        try:
            trigger = Path(raw_path)
            if trigger.exists() and trigger.is_file():
                safe, reason = self._check_target_safe(raw_path, require_exists=True, kind="file")
                if safe:
                    trigger.unlink()
                    deleted_strm = raw_path
                else:
                    messages.append(f"本地 STRM 未删除: {reason}")
        except OSError as exc:
            messages.append(f"本地 STRM 删除失败: {exc}")

        # Step 1：关联硬链接清理
        for hardlink in plan.get("hardlinks") or []:
            safe, reason = self._check_target_safe(hardlink, require_exists=True, kind="file")
            if not safe:
                messages.append(f"硬链跳过({hardlink}): {reason}")
                continue
            self.mark_cooldown([hardlink])
            try:
                Path(hardlink).unlink()
                deleted_hardlinks.append(hardlink)
            except OSError as exc:
                messages.append(f"硬链删除失败({hardlink}): {exc}")

        # Step 2：网盘源文件删除
        cloud_deleted, cloud_message, actual_to_recycle = self._delete_cloud_file(asset, trigger_source)
        effective_to_recycle = self.to_recycle if actual_to_recycle is None else bool(actual_to_recycle)
        if cloud_message:
            messages.append(cloud_message)

        # Step 3：同 stem 关联副文件清理
        if self.delete_sidecars:
            sources = [raw_path, *deleted_hardlinks]
            sidecars = self._find_sidecars(sources)
            for sidecar in sidecars:
                safe, reason = self._check_target_safe(sidecar, require_exists=True, kind="file")
                if not safe:
                    messages.append(f"副文件跳过({sidecar}): {reason}")
                    continue
                self.mark_cooldown([sidecar])
                try:
                    Path(sidecar).unlink()
                    deleted_sidecars.append(sidecar)
                except OSError as exc:
                    messages.append(f"副文件删除失败({sidecar}): {exc}")

        # Step 4：严格判空后的空目录逐级清理
        if self.delete_empty_dirs:
            start_dirs = [Path(raw_path).parent] + [Path(hl).parent for hl in deleted_hardlinks]
            try:
                deleted_dirs = self._cleanup_empty_dirs(start_dirs)
            except Exception as exc:
                messages.append(f"空目录清理异常: {type(exc).__name__}: {exc}")

        status = "succeeded" if cloud_deleted else "failed"
        if status == "succeeded":
            target_desc = "已移入回收站" if effective_to_recycle else "已标记删除"
            main_message = f"级联删除成功：{asset.provider}/{asset.file_id} {target_desc}"
        else:
            main_message = f"级联删除未完成：{cloud_message or '网盘删除失败'}"
        if messages:
            main_message = main_message + "；" + "；".join(dict.fromkeys(messages))
        log_id = self._log(
            trigger_source=trigger_source,
            trigger_path=raw_path,
            asset=asset,
            dry_run=False,
            status=status,
            deleted_hardlinks=deleted_hardlinks,
            deleted_sidecars=deleted_sidecars,
            deleted_dirs=deleted_dirs,
            cloud_deleted=cloud_deleted,
            to_recycle=effective_to_recycle,
            message=main_message,
        )
        if status == "succeeded" and self.strm_sync is not None:
            try:
                notify = getattr(self.strm_sync, "_notify_refresh", None)
                if callable(notify):
                    notify([raw_path, *deleted_hardlinks], mode="delete")
            except Exception:
                pass
        return {
            "path": raw_path,
            "normalized_path": self._norm(raw_path),
            "dry_run": False,
            "status": status,
            "asset": self._asset_public(asset),
            "provider": getattr(asset, "provider", None),
            "account_id": getattr(asset, "account_id", None),
            "file_id": getattr(asset, "file_id", None),
            "cloud_path": getattr(asset, "cloud_path", None),
            "cloud_deleted": bool(cloud_deleted),
            "to_recycle": bool(effective_to_recycle),
            "deleted_strm": deleted_strm,
            "deleted_hardlinks": deleted_hardlinks,
            "deleted_sidecars": deleted_sidecars,
            "deleted_dirs": deleted_dirs,
            "message": main_message,
            "log_id": log_id,
        }

    # ------------------------------------------------------------------
    # Emby Webhook 解析
    # ------------------------------------------------------------------
    _EVENT_KEYS_PREFERRED = ("Event", "event", "event_type", "EventType")
    _EVENT_KEYS_FALLBACK = ("NotificationType", "notification_type", "type")
    _EVENT_KEYS = (*_EVENT_KEYS_PREFERRED, *_EVENT_KEYS_FALLBACK)
    _PATH_KEYS = (
        "item_path", "path", "file_path", "filepath", "media_path",
        "itempath", "mediapath",
    )

    @staticmethod
    def _maybe_json_object(value: Any) -> Any:
        if not isinstance(value, str):
            return None
        text = value.strip()
        if not text or text[0] not in ("{", "["):
            return None
        try:
            return json.loads(text)
        except Exception:
            return None

    @classmethod
    def _as_mapping(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return value
        if value is None or isinstance(value, (str, bytes, int, float, bool, list, tuple, set)):
            return None
        for method_name in ("model_dump", "dict"):
            method = getattr(value, method_name, None)
            if callable(method):
                try:
                    dumped = method()
                except Exception:
                    dumped = None
                if isinstance(dumped, dict):
                    return dumped
        try:
            attrs = vars(value)
            if isinstance(attrs, dict):
                return {k: v for k, v in attrs.items() if not str(k).startswith("_")}
        except Exception:
            pass
        return None

    @classmethod
    def _extract_event_name_with_keys(
        cls,
        payload: Any,
        keys: tuple[str, ...],
        depth: int = 0,
    ) -> str:
        if depth > 6 or payload is None:
            return ""
        node = cls._as_mapping(payload)
        if not isinstance(node, dict):
            return ""
        for key in keys:
            if key in node:
                value = node.get(key)
                if isinstance(value, (str, int)):
                    text = str(value or "").strip()
                    if text:
                        return text
        for nested_key in ("data", "payload", "Data", "Payload", "event_data"):
            nested = node.get(nested_key)
            if nested is None:
                continue
            if isinstance(nested, str):
                nested = cls._maybe_json_object(nested)
            if nested is not None:
                found = cls._extract_event_name_with_keys(nested, keys, depth + 1)
                if found:
                    return found
        return ""

    @classmethod
    def _extract_event_name(cls, payload: Any, depth: int = 0) -> str:
        for keys in (cls._EVENT_KEYS_PREFERRED, cls._EVENT_KEYS_FALLBACK):
            found = cls._extract_event_name_with_keys(payload, keys, depth)
            if found:
                return found
        return ""

    @classmethod
    def _is_delete_event(cls, name: str) -> bool:
        lower = str(name or "").strip().lower()
        if not lower:
            return False
        normalized = lower.replace("_", ".").replace(" ", "")
        if normalized in {
            "library.deleted", "library.delete", "librarydeleted",
            "item.removed", "item.removed", "itemremoved", "itemremoved",
            "item.deleted", "itemdeleted", "media.deleted", "mediadeleted",
            "delete", "deleted", "remove", "removed",
        }:
            return True
        if "library" in lower and ("delet" in lower or "remov" in lower):
            return True
        if "item" in lower and ("delet" in lower or "remov" in lower):
            return True
        return False

    @classmethod
    def _extract_paths(cls, payload: Any, depth: int = 0) -> list[str]:
        paths: list[str] = []

        def add(value: Any) -> None:
            if isinstance(value, str):
                text = value.strip()
                if text and text not in paths:
                    paths.append(text)

        def walk(node: Any, level: int) -> None:
            if level > 8 or node is None:
                return
            if isinstance(node, list):
                for item in node:
                    walk(item, level + 1)
                return
            mapped = cls._as_mapping(node)
            if isinstance(mapped, dict):
                node = mapped
            if isinstance(node, dict):
                for key, value in node.items():
                    lower_key = str(key).lower()
                    if lower_key in cls._PATH_KEYS:
                        add(value)
                        continue
                    if lower_key in ("data", "payload", "event_data") and isinstance(value, str):
                        parsed = cls._maybe_json_object(value)
                        if parsed is not None:
                            walk(parsed, level + 1)
                            continue
                    if value is None or isinstance(value, (str, bytes, int, float, bool)):
                        continue
                    walk(value, level + 1)

        walk(payload, depth)
        return paths

    def _map_emby_path(self, path: str) -> str:
        text = str(path or "")
        if not text:
            return text
        for source, target in _parse_prefix_map(self.emby_path_prefix_map):
            if text == source:
                return target
            prefix = source.rstrip("/") + "/"
            if text.startswith(prefix):
                return target.rstrip("/") + text[len(source.rstrip("/")):]
        return text

    def handle_emby_webhook(self, payload: Any) -> dict[str, Any]:
        """解析 MoviePilot / Emby Webhook 并级联处理被删除媒体路径。"""
        event_name = self._extract_event_name(payload)
        raw_paths = self._extract_paths(payload)
        if not self.emby_enabled:
            return {
                "event": event_name,
                "processed": 0,
                "matched": 0,
                "paths": [],
                "results": [],
                "skipped": True,
                "message": "Emby Webhook 级联删除未启用",
            }
        if not self._is_delete_event(event_name):
            return {
                "event": event_name,
                "processed": 0,
                "matched": 0,
                "paths": [],
                "results": [],
                "skipped": True,
                "message": f"非媒体删除事件，已忽略: {event_name or 'unknown'}",
            }
        mapped_paths = [self._map_emby_path(path) for path in raw_paths]
        mapped_paths = list(dict.fromkeys(mapped_paths))
        results: list[dict[str, Any]] = []
        for path in mapped_paths:
            results.append(
                self.handle_local_delete(path, trigger_source="emby_webhook")
            )
        return {
            "event": event_name,
            "processed": len(results),
            "matched": len(mapped_paths),
            "raw_paths": raw_paths,
            "paths": mapped_paths,
            "results": results,
        }

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def stop(self) -> None:
        self._closed = True


__all__ = ["CascadeDeleteService"]
