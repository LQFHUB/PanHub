# SPDX-License-Identifier: GPL-3.0-or-later
"""STRM 全量/增量同步引擎。

职责红线：
- 只生成/清理本地 ``.strm`` 文件并维护资产表，绝不做硬链接整理、重命名与刮削；
- 绝不调用任何网盘删除接口；
- 所有文件写入与清理均通过 ``Path.resolve()`` + ``is_relative_to()`` 校验，
  拦截 ``..``、绝对路径注入、恶意文件名与符号链接逃逸。
"""
from __future__ import annotations

import fnmatch
import json
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional, Union

try:  # pragma: no cover - 取决于导入方式
    from ..core.asset_store import AssetStore
    from ..core.logging import logger as _DEFAULT_LOGGER
    from ..core.models import (
        AssetRecord,
        AuthCredential,
        AuthSession,
        ChangeEvent,
        ChangePage,
        CloudFile,
        PanHubConfig,
    )
    from ..gateway.direct_link import DirectLinkGateway
except ImportError:  # pragma: no cover
    from core.asset_store import AssetStore
    from core.logging import logger as _DEFAULT_LOGGER
    from core.models import (
        AssetRecord,
        AuthCredential,
        AuthSession,
        ChangeEvent,
        ChangePage,
        CloudFile,
        PanHubConfig,
    )
    from gateway.direct_link import DirectLinkGateway

_CREATE_EVENTS = {
    "create",
    "created",
    "add",
    "added",
    "upload",
    "uploaded",
    "file_created",
    "file_add",
    "copy",
    "copied",
    "transfercomplete",
    "downloadfilecomplete",
    "movecomplete",
}
_DELETE_EVENTS = {
    "delete",
    "deleted",
    "remove",
    "removed",
    "trash",
    "trashed",
    "erase",
    "erased",
    "media_deleted",
    "file_deleted",
}
_MOVE_EVENTS = {"move", "moved", "rename", "renamed", "file_moved", "file_renamed"}
_UPDATE_EVENTS = {"update", "updated", "modify", "modified", "change", "changed", "file_changed"}


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """兼容字典/对象读取字段。"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        value = obj.get(name, default)
    else:
        value = getattr(obj, name, default)
    return default if value is None else value


def _has(obj: Any, name: str) -> bool:
    """判断字典或对象是否显式包含指定字段。"""
    if obj is None:
        return False
    if isinstance(obj, dict):
        return name in obj
    return hasattr(obj, name)


def _pick(obj: Any, names: Iterable[str], default: Any = None) -> Any:
    """按候选字段名顺序读取首个非空字段值。"""
    for name in names:
        if _has(obj, name):
            value = _get(obj, name, None)
            if value is not None and value != "":
                return value
    return default


def _normalize_remote_path(path: str) -> str:
    """规范化云端路径为以 ``/`` 开头的规范形式。"""
    raw = str(path or "/").replace("\\", "/").strip()
    parts = [p for p in raw.split("/") if p and p != "."]
    return "/" + "/".join(parts) if parts else "/"


def _validate_component(name: str) -> str:
    """校验单个路径分量，拒绝穿越、分隔符注入与空字符。"""
    text = str(name or "")
    if not text or text in (".", "..") or "\x00" in text:
        raise ValueError(f"非法文件名: {name!r}")
    if "/" in text or "\\" in text:
        raise ValueError(f"文件名包含路径分隔符: {name!r}")
    pure = Path(text)
    if pure.is_absolute() or len(pure.parts) != 1 or pure.name != text:
        raise ValueError(f"非法路径分量: {name!r}")
    return text


class StrmSyncService:
    """STRM 全量/增量同步与生活事件实时落盘服务。"""

    def __init__(
        self,
        config: Optional[Union[PanHubConfig, dict[str, Any]]] = None,
        store: Optional[AssetStore] = None,
        registry: Any = None,
        gateway: Optional[DirectLinkGateway] = None,
        media_refresh: Any = None,
        *,
        provider_registry: Any = None,
        providers: Optional[dict[Any, Any]] = None,
        sessions: Optional[dict[Any, Any]] = None,
        session_resolver: Any = None,
        provider_factory: Any = None,
        cascade_delete: Any = None,
        logger: Any = None,
    ) -> None:
        """初始化资产库、驱动注册表、302 网关与媒体刷新服务引用。"""
        self.config = config
        self.store = store if store is not None else AssetStore(":memory:")
        try:
            self.store.ensure_initialized()
        except Exception:
            pass
        self.registry = registry if registry is not None else provider_registry
        self.gateway = gateway or DirectLinkGateway(_get(config, "gateway", None))
        self.media_refresh = media_refresh
        self.providers = providers if providers is not None else {}
        self.sessions = sessions if sessions is not None else {}
        self.session_resolver = session_resolver
        self.provider_factory = provider_factory
        self.cascade_delete = cascade_delete
        self.logger = logger if logger is not None else _DEFAULT_LOGGER
        self._session_cache: dict[tuple[str, str], AuthSession] = {}
        self._last_result: Optional[dict[str, Any]] = None
        self._sync_lock = __import__("threading").RLock()

    # ------------------------------------------------------------------
    # 配置与驱动解析
    # ------------------------------------------------------------------
    def _mappings(self) -> list[Any]:
        """读取当前配置中的 STRM 映射列表。"""
        raw = _get(self.config, "strm_mappings", []) or []
        return list(raw)

    def _mapping_info(self, mapping: Any) -> dict[str, Any]:
        """将映射配置（对象或字典）归一化为内部字段字典。"""
        local_raw = _pick(mapping, ("local_strm_dir", "local_path", "local_dir"), "/")
        remote_raw = _pick(mapping, ("remote_dir", "cloud_dir", "remote_path", "remote_dir_path"), "/")
        extensions_raw = _pick(mapping, ("extensions",), None)
        if extensions_raw is None:
            extensions_raw = [".mkv", ".mp4", ".ts", ".iso"]
        extensions = []
        for ext in extensions_raw:
            text = str(ext or "").strip().lower()
            if not text:
                continue
            if not text.startswith("."):
                text = "." + text
            extensions.append(text)
        excludes = _pick(mapping, ("exclude_patterns", "exclude"), []) or []
        cleanup = _pick(mapping, ("cleanup_orphan", "clean_orphan_strm", "clean_orphan"), False)
        remote_cid = str(_pick(mapping, ("remote_cid", "cloud_cid"), "") or "").strip()
        return {
            "id": str(_pick(mapping, ("id", "mapping_id"), "") or ""),
            "provider": str(_pick(mapping, ("provider",), "p115")),
            "account_id": str(_pick(mapping, ("account_id",), "")),
            "remote_path": _normalize_remote_path(str(remote_raw)),
            "remote_cid": remote_cid,
            "local_path": str(local_raw or "/"),
            "media_type": str(_pick(mapping, ("media_type",), "mixed")),
            "recursive": bool(_pick(mapping, ("recursive",), True)),
            "extensions": extensions,
            "exclude_patterns": [str(p) for p in excludes],
            "url_mode": str(_pick(mapping, ("url_mode",), "gateway_302")),
            "conflict": str(_pick(mapping, ("conflict",), "overwrite")),
            "cleanup_orphan": bool(cleanup),
            "enabled": bool(_pick(mapping, ("enabled",), True)),
            "_raw": mapping,
        }

    def _select_mappings(
        self,
        mapping_ids: Optional[Iterable[str]] = None,
        account_ids: Optional[Iterable[str]] = None,
        explicit: Optional[Iterable[Any]] = None,
    ) -> list[dict[str, Any]]:
        """按启用状态、映射 ID 与账号过滤映射列表。"""
        source = list(explicit) if explicit is not None else self._mappings()
        mapping_id_set = {str(x) for x in (mapping_ids or []) if x}
        account_set = {str(x) for x in (account_ids or []) if x}
        result: list[dict[str, Any]] = []
        for raw in source:
            info = self._mapping_info(raw)
            if not info["enabled"]:
                continue
            if mapping_id_set and info["id"] not in mapping_id_set:
                continue
            if account_set and info["account_id"] not in account_set:
                continue
            result.append(info)
        return result

    def _config_account(self, account_id: str) -> Any:
        """按账号 ID 查找账号配置对象。"""
        accounts = _get(self.config, "accounts", []) or []
        for account in accounts:
            if str(_get(account, "id", "")) == str(account_id):
                return account
        return None

    def _get_provider(self, provider_id: str, account_id: str) -> Any:
        """解析账号级驱动运行时实例。"""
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
        if callable(self.provider_factory):
            try:
                instance = self.provider_factory(provider_id, str(account_id))
            except TypeError:
                try:
                    instance = self.provider_factory(provider_id)
                except Exception:
                    instance = None
            if instance is not None:
                return instance
        registry = self.registry
        if registry is not None:
            for method in ("get_instance", "get_runtime"):
                fn = getattr(registry, method, None)
                if callable(fn):
                    try:
                        instance = fn(provider_id, str(account_id))
                    except Exception:
                        instance = None
                    if instance is not None:
                        return instance
            fn = getattr(registry, "get_cached_instance", None)
            if callable(fn):
                try:
                    instance = fn(provider_id, str(account_id))
                except Exception:
                    instance = None
                if instance is not None:
                    return instance
        return None

    def _get_session(self, provider_obj: Any, provider_id: str, account_id: str) -> AuthSession:
        """解析或构建账号认证会话。"""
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
        if key in self._session_cache:
            return self._session_cache[key]
        account = self._config_account(account_id)
        cookie = ""
        user_agent = ""
        if account is not None:
            auth = _get(account, "auth", None)
            cookie = str(_get(auth, "cookie", "") or "")
            user_agent = str(_get(auth, "user_agent", "") or "")
        credential = AuthCredential(
            provider=str(provider_id),
            account_id=str(account_id),
            cookie=cookie or None,
            extra={"user_agent": user_agent} if user_agent else {},
        )
        validator = getattr(provider_obj, "validate_auth", None)
        if callable(validator):
            try:
                session = validator(credential)
                if session is not None:
                    self._session_cache[key] = session
                    return session
            except Exception:
                pass
        session = AuthSession(
            provider=str(provider_id),
            account_id=str(account_id),
            authenticated=True,
            credential=credential,
        )
        self._session_cache[key] = session
        return session

    def _get_provider_and_session(self, provider_id: str, account_id: str) -> tuple[Any, AuthSession]:
        """同时解析驱动实例与会话，缺失时抛出明确异常。"""
        provider_obj = self._get_provider(provider_id, account_id)
        if provider_obj is None:
            raise RuntimeError(f"未找到网盘驱动实例: {provider_id}/{account_id}")
        session = self._get_session(provider_obj, provider_id, account_id)
        return provider_obj, session

    # ------------------------------------------------------------------
    # 路径安全
    # ------------------------------------------------------------------
    def _safe_root(self, local_path: str) -> Path:
        """解析并返回映射根目录的绝对规范路径。"""
        if not local_path:
            raise ValueError("STRM 本地根目录未配置")
        return Path(str(local_path)).expanduser().resolve(strict=False)

    @staticmethod
    def _strm_component(name: str) -> str:
        """校验原始媒体文件名并转换为对应的 ``.strm`` 文件名。"""
        safe_name = _validate_component(name)
        return Path(safe_name).with_suffix(".strm").name

    @staticmethod
    def _sanitize_local_segment(name: str) -> str:
        """将合法的云端单段名称清洗为安全的本地文件系统路径段。

        先执行严格恶意路径拦截（空、``.``/``..``、空字节、绝对路径、含 ``..`` 子段），
        再对 115 允许但本地文件系统不允许的分隔符/控制字符做可逆清洗。
        """
        text = str(name or "")
        if not text or text in (".", "..") or "\x00" in text:
            raise ValueError(f"非法文件名: {name!r}")
        if text.startswith("/") or text.startswith("\\"):
            raise ValueError(f"非法路径分量: {name!r}")
        for piece in text.replace("\\", "/").split("/"):
            if piece == "..":
                raise ValueError(f"非法路径分量: {name!r}")
        cleaned = text.replace("/", "\uff0f").replace("\\", "_")
        cleaned = "".join(ch for ch in cleaned if ord(ch) >= 32)
        if not cleaned or cleaned in (".", ".."):
            raise ValueError(f"非法文件名: {name!r}")
        return _validate_component(cleaned)

    def _local_strm_parts(self, rel_parts: Iterable[str]) -> list[str]:
        """将云端相对路径分量逐段清洗并转换为本地 ``.strm`` 相对路径分量。"""
        parts = [str(p) for p in rel_parts]
        if not parts:
            raise ValueError("目标路径为空")
        sanitized = [self._sanitize_local_segment(p) for p in parts[:-1]]
        sanitized.append(self._strm_component(self._sanitize_local_segment(parts[-1])))
        return sanitized

    def _safe_target_path(self, root: Path, rel_parts: Iterable[str]) -> Path:
        """在根目录内安全构造目标路径，拦截穿越与符号链接逃逸。"""
        parts = [_validate_component(str(p)) for p in rel_parts]
        if not parts:
            raise ValueError("目标路径为空")
        candidate = root.joinpath(*parts)
        parent_resolved = candidate.parent.resolve(strict=False)
        if not parent_resolved.is_relative_to(root):
            raise ValueError("目标路径逃逸出 STRM 根目录")
        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(root) or resolved == root:
            raise ValueError("目标路径逃逸出 STRM 根目录")
        if candidate.is_symlink():
            raise ValueError("拒绝写入符号链接路径")
        return candidate

    def _allocate_unique_strm_target(
        self,
        root: Path,
        rel_parts: Iterable[str],
        file_id: str,
        used_targets: dict[str, str],
    ) -> tuple[Path, list[str]]:
        """在根目录内为目标文件分配唯一的 ``.strm`` 本地路径。

        同时检查本次同步内的 ``used_targets`` 与资产表中已登记的 ``strm_path``，
        若同名路径归属不同 ``file_id`` 则依次追加 ``[file_id[:8]]``、``[file_id]``、
        ``[file_id_idx]`` 消歧，确保全量同步与增量事件落盘行为完全一致。
        """
        local_parts = self._local_strm_parts(rel_parts)
        parent_parts = list(local_parts[:-1])
        base_name = local_parts[-1]
        stem = base_name[:-5] if base_name.lower().endswith(".strm") else Path(base_name).stem
        fid_token = str(file_id or "").replace("/", "_").replace("\\", "_").replace("\x00", "")
        candidates: list[str] = []

        def add_candidate(name: str) -> None:
            try:
                safe_name = self._sanitize_local_segment(name)
            except ValueError:
                return
            if safe_name not in candidates:
                candidates.append(safe_name)

        add_candidate(base_name)
        if fid_token:
            add_candidate(f"{stem} [{fid_token[:8]}].strm")
            add_candidate(f"{stem} [{fid_token}].strm")
            idx = 1
            while len(candidates) < 1000:
                add_candidate(f"{stem} [{fid_token}_{idx}].strm")
                idx += 1
        else:
            idx = 1
            while len(candidates) < 1000:
                add_candidate(f"{stem} [unknown_{idx}].strm")
                idx += 1

        def is_conflict(target: Path, resolved_key: str) -> bool:
            owner = used_targets.get(resolved_key)
            if owner is not None and str(owner) != str(file_id):
                return True
            for probe in dict.fromkeys((str(target), resolved_key)):
                try:
                    asset = self.store.get_by_strm_path(probe)
                except Exception:
                    asset = None
                if asset is not None and str(asset.file_id) != str(file_id):
                    return True
            return False

        for candidate in candidates:
            candidate_parts = parent_parts + [candidate]
            target = self._safe_target_path(root, candidate_parts)
            resolved_key = str(target.resolve(strict=False))
            if is_conflict(target, resolved_key):
                continue
            used_targets[resolved_key] = str(file_id)
            return target, candidate_parts
        raise ValueError(f"无法为 {base_name} 分配唯一的 STRM 目标路径")

    def _safe_remove_file(self, root: Path, path_or_text: Union[str, Path]) -> bool:
        """仅在目标位于根目录内且为普通文件时安全删除本地文件。"""
        if not path_or_text:
            return False
        try:
            path = Path(str(path_or_text))
            if not path.is_absolute():
                return False
            if path.is_symlink():
                return False
            resolved = path.resolve(strict=False)
            if resolved == root or not resolved.is_relative_to(root):
                return False
            if not resolved.exists() or not resolved.is_file():
                return False
            cascade = getattr(self, "cascade_delete", None)
            if cascade is not None:
                try:
                    register = getattr(cascade, "register_sync_suppression", None)
                    if callable(register):
                        register([str(resolved)])
                except Exception:
                    pass
            resolved.unlink()
            return True
        except (OSError, ValueError):
            return False

    def _prune_empty_dirs(self, root: Path, directories: Iterable[Path]) -> int:
        """自底向上清理空目录，绝不删除映射根目录。"""
        removed = 0
        candidates: set[Path] = set()
        for directory in directories:
            current = Path(directory)
            try:
                current = current.resolve(strict=False)
            except OSError:
                continue
            while current != root and current.is_relative_to(root):
                candidates.add(current)
                current = current.parent
        for directory in sorted(candidates, key=lambda p: len(p.parts), reverse=True):
            try:
                if directory == root or directory.is_symlink():
                    continue
                if directory.is_dir() and not any(directory.iterdir()):
                    directory.rmdir()
                    removed += 1
            except OSError:
                continue
        return removed

    # ------------------------------------------------------------------
    # 同步版本与摘要
    # ------------------------------------------------------------------
    def _next_sync_version(self) -> int:
        """原子递增并持久化同步版本号。"""
        with self._sync_lock:
            current = self.store.get_kv("panhub", "strm_sync_version")
            try:
                version = int(current or 0) + 1
            except (TypeError, ValueError):
                version = 1
            try:
                self.store.set_kv("panhub", "strm_sync_version", version)
            except Exception:
                pass
            return version

    @staticmethod
    def _new_summary(mode: str, run_id: Optional[str] = None) -> dict[str, Any]:
        """创建统一同步摘要结构。"""
        return {
            "run_id": run_id or f"sync_{uuid.uuid4().hex[:20]}",
            "mode": mode,
            "status": "running",
            "total": 0,
            "created": 0,
            "updated": 0,
            "cleaned": 0,
            "deleted": 0,
            "skipped": 0,
            "failed": 0,
            "errors": [],
            "warnings": [],
            "changed_paths": [],
            "started_at": int(time.time()),
            "finished_at": None,
            "duration_ms": 0,
            "duration": 0.0,
        }

    def _finalize_summary(
        self,
        summary: dict[str, Any],
        started_mono: float,
        *,
        error: Optional[str] = None,
    ) -> dict[str, Any]:
        """补全耗时、状态并记录同步运行摘要。"""
        elapsed = max(0.0, time.monotonic() - started_mono)
        summary["finished_at"] = int(time.time())
        summary["duration"] = round(elapsed, 4)
        summary["duration_ms"] = int(elapsed * 1000)
        if error:
            summary["errors"].append(error)
        summary["failed"] = max(summary["failed"], len(summary["errors"]))
        if isinstance(summary.get("warnings"), list):
            summary["warnings"] = sorted(set(str(item) for item in summary["warnings"] if str(item)))
        summary["deleted"] = summary["cleaned"]
        summary["removed"] = summary["cleaned"]
        summary["status"] = "succeeded" if not summary["errors"] else "partial"
        summary["changed_paths"] = sorted(set(summary.get("changed_paths", [])))
        self._last_result = dict(summary)
        try:
            if error:
                self.logger.warning(
                    "PanHub STRM 同步异常: mode=%s run_id=%s error=%s",
                    summary.get("mode"),
                    summary.get("run_id"),
                    str(error)[:200],
                )
            self.logger.info(
                "PanHub STRM 同步完成: mode=%s run_id=%s status=%s total=%d created=%d updated=%d skipped=%d failed=%d",
                summary.get("mode"),
                summary.get("run_id"),
                summary.get("status"),
                int(summary.get("total", 0) or 0),
                int(summary.get("created", 0) or 0),
                int(summary.get("updated", 0) or 0),
                int(summary.get("skipped", 0) or 0),
                int(summary.get("failed", 0) or 0),
            )
        except Exception:
            pass
        try:
            self.store.record_sync_run(
                {
                    "id": summary["run_id"],
                    "mode": summary["mode"],
                    "status": summary["status"],
                    "total": summary["total"],
                    "skipped": summary["skipped"],
                    "failed": summary["failed"],
                    "created": summary["created"],
                    "updated": summary["updated"],
                    "started_at": summary["started_at"],
                    "finished_at": summary["finished_at"],
                    "error": "; ".join(summary["errors"]) if summary["errors"] else None,
                    "summary": summary,
                }
            )
        except Exception:
            pass
        return summary

    def last_result(self) -> Optional[dict[str, Any]]:
        """返回最近一次同步结果摘要。"""
        return dict(self._last_result) if self._last_result else None

    def _notify_refresh(self, paths: Iterable[str], mode: Optional[str] = None) -> None:
        """安全投递媒体库刷新请求，绝不向上抛出异常。"""
        items = [str(p) for p in paths if p]
        if not items or self.media_refresh is None:
            return
        try:
            enqueue = getattr(self.media_refresh, "enqueue", None)
            if callable(enqueue):
                try:
                    enqueue(items, mode=mode) if mode else enqueue(items)
                except TypeError:
                    enqueue(items)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 媒体文件过滤与扫描
    # ------------------------------------------------------------------
    def _is_excluded(self, info: dict[str, Any], name: str, remote_path: str) -> bool:
        """根据 exclude_patterns 判断文件是否排除。"""
        for pattern in info["exclude_patterns"]:
            if not pattern:
                continue
            if fnmatch.fnmatchcase(name, pattern) or fnmatch.fnmatchcase(remote_path, pattern):
                return True
        return False

    def _matches_media(self, info: dict[str, Any], name: str, remote_path: str) -> bool:
        """判断文件名后缀是否符合映射媒体扩展名过滤。"""
        lowered = name.lower()
        if not any(lowered.endswith(ext) for ext in info["extensions"]):
            return False
        return not self._is_excluded(info, name, remote_path)

    def _scan_tree(
        self,
        info: dict[str, Any],
        provider_obj: Any,
        session: AuthSession,
        start_dir_id: str,
        start_remote_path: str,
        rel_prefix: Iterable[str],
        errors: list[str],
        include_hidden: bool = False,
    ) -> list[tuple[CloudFile, list[str], str]]:
        """从指定云盘目录递归扫描媒体文件，返回文件、映射内相对路径与云端路径。"""
        results: list[tuple[CloudFile, list[str], str]] = []
        stack: list[tuple[str, str, tuple[str, ...]]] = [
            (str(start_dir_id or "0"), start_remote_path, tuple(rel_prefix))
        ]
        visited_dirs: set[str] = set()
        while stack:
            current_id, current_remote, current_rel = stack.pop()
            if not current_id:
                errors.append(f"目录扫描缺少 file_id: {current_remote}")
                continue
            if current_id in visited_dirs:
                continue
            visited_dirs.add(current_id)
            cursor: Optional[str] = None
            while True:
                try:
                    page = provider_obj.list_dir(session, current_id, cursor=cursor, limit=200)
                except Exception as exc:
                    errors.append(f"list_dir({current_id}) 失败: {type(exc).__name__}: {exc}")
                    break
                items = list(_get(page, "items", page if isinstance(page, list) else []) or [])
                for item in items:
                    name = str(_get(item, "name", "") or "")
                    if not name:
                        continue
                    if (
                        not include_hidden
                        and name.startswith(".")
                        and name not in (".", "..")
                        and "/" not in name
                        and "\\" not in name
                    ):
                        continue
                    child_remote = (
                        f"{current_remote.rstrip('/')}/{name}" if current_remote not in ("/", "") else f"/{name}"
                    )
                    is_dir = bool(_get(item, "is_dir", False))
                    if is_dir:
                        if info["recursive"]:
                            stack.append((
                                str(_get(item, "file_id", "")),
                                child_remote,
                                current_rel + (name,),
                            ))
                        continue
                    if not self._matches_media(info, name, child_remote):
                        continue
                    try:
                        if hasattr(item, "path_segments"):
                            item.path_segments = list(current_rel) + [name]
                    except Exception:
                        pass
                    results.append((item, list(current_rel) + [name], child_remote))
                next_cursor = _get(page, "next_cursor", None) if not isinstance(page, list) else None
                if not next_cursor or next_cursor == cursor:
                    break
                cursor = str(next_cursor)
        return results

    def _scan_mapping(
        self,
        info: dict[str, Any],
        provider_obj: Any,
        session: AuthSession,
        errors: list[str],
        include_hidden: bool = False,
    ) -> list[tuple[CloudFile, list[str], str]]:
        """递归扫描映射的云端目录，返回媒体文件、相对路径分量与云端路径列表。"""
        remote_root = info["remote_path"]
        remote_cid = str(info.get("remote_cid") or "").strip()
        dir_id = "0"
        if remote_cid:
            dir_id = remote_cid
        elif remote_root not in ("/", ""):
            root_file = None
            find_error: Optional[str] = None
            find_by_path = getattr(provider_obj, "find_by_path", None)
            if callable(find_by_path):
                try:
                    root_file = find_by_path(session, remote_root)
                except Exception as exc:
                    find_error = f"{type(exc).__name__}: {exc}"
                    errors.append(f"映射 {info['id']} find_by_path({remote_root}) 失败: {find_error}")
            if root_file is not None:
                if not bool(_get(root_file, "is_dir", False)):
                    errors.append(
                        f"映射 {info['id']} 远端路径不是目录: {remote_root}（find_by_path 返回文件）"
                    )
                    return []
                dir_id = str(_get(root_file, "file_id", dir_id))
                if not dir_id or dir_id == "None":
                    root_file = None
            if root_file is None:
                if not find_error:
                    errors.append(
                        f"映射 {info['id']} 远端路径解析失败: {remote_root}（find_by_path 未找到且未提供有效 remote_cid）"
                    )
                return []
        return self._scan_tree(
            info, provider_obj, session, dir_id, remote_root, (), errors, include_hidden
        )

    # ------------------------------------------------------------------
    # 单个文件写入与资产 upsert
    # ------------------------------------------------------------------
    def _build_url(
        self,
        info: dict[str, Any],
        provider_id: str,
        account_id: str,
        cloud_file: Any,
        *,
        user_agent: Optional[str] = None,
    ) -> str:
        """按映射 url_mode 生成写入 STRM 的 302 网关地址。"""
        file_id = str(_get(cloud_file, "file_id", ""))
        pickcode = _get(cloud_file, "pickcode", None)
        if info["url_mode"] == "direct_302":
            try:
                link = self.gateway.resolve_direct_link(
                    provider_id,
                    account_id,
                    file_id,
                    pickcode=pickcode,
                    user_agent=user_agent,
                )
                url = getattr(link, "url", None) or (link.get("url") if isinstance(link, dict) else None)
                if url:
                    return str(url)
            except Exception:
                pass
        base_url = self._resolve_public_base_url()
        return self.gateway.build_strm_url(
            provider_id,
            account_id,
            file_id,
            pickcode=pickcode,
            user_agent=user_agent,
            base_url=base_url or None,
        )

    def _is_same_gateway_target(self, existing: str, new_url: str) -> bool:
        """判断两条 STRM URL 是否指向同一网盘文件且无需升级格式。

        仅当既有 URL 已是当前密钥签名的 v2 稳定标识时才允许跳过重写；
        旧 v1/已过期/非法签名/旧格式 URL 必须重写为新的稳定标识。
        """
        parse = getattr(self.gateway, "parse_token", None)
        if not callable(parse):
            return False
        try:
            upgrade_check = getattr(self.gateway, "strm_url_needs_upgrade", None)
            if callable(upgrade_check) and upgrade_check(existing):
                return False
            old_payload = parse(existing, verify=False)
            new_payload = parse(new_url, verify=False)
        except Exception:
            return False
        if not isinstance(old_payload, dict) or not isinstance(new_payload, dict):
            return False
        return all(
            old_payload.get(key) == new_payload.get(key)
            for key in ("p", "a", "f", "pc")
        )

    def _is_stale_managed_strm(self, path: Path) -> bool:
        """判断现有 STRM 是否为需要升级/重新签名的托管网关旧链接。"""
        try:
            if not path.exists() or path.is_dir():
                return False
            existing = path.read_text(encoding="utf-8").strip()
        except Exception:
            return False
        if not existing:
            return False
        check = getattr(self.gateway, "strm_url_needs_upgrade", None)
        if callable(check):
            try:
                return bool(check(existing))
            except Exception:
                return False
        return False

    def _write_strm(
        self,
        root: Path,
        target: Path,
        url: str,
        *,
        conflict: str = "overwrite",
        cloud_mtime: Optional[int] = None,
        dry_run: bool = False,
    ) -> str:
        """在安全校验后写入 STRM 文件，返回 ``created``/``updated``/``skipped``。"""
        if not target.resolve(strict=False).is_relative_to(root):
            raise ValueError("目标路径逃逸出 STRM 根目录")
        exists = target.exists()
        if exists:
            try:
                existing = target.read_text(encoding="utf-8").strip()
            except Exception:
                existing = ""
            upgrade_check = getattr(self.gateway, "strm_url_needs_upgrade", None)
            stale_managed = False
            if existing and callable(upgrade_check):
                try:
                    stale_managed = bool(upgrade_check(existing))
                except Exception:
                    stale_managed = False
            if conflict == "skip" and not stale_managed:
                return "skipped"
            if conflict == "newer" and cloud_mtime is not None and not stale_managed:
                try:
                    if target.stat().st_mtime > float(cloud_mtime):
                        return "skipped"
                except OSError:
                    pass
            if existing == url.strip():
                return "skipped"
            # v2 稳定 token 的 nonce 不同但指向同一资产时视为未变化，跳过重写；
            # 旧 v1/过期/非法签名已由 _is_same_gateway_target 判定为必须升级重写。
            if existing and self._is_same_gateway_target(existing, url.strip()):
                return "skipped"
            if not dry_run:
                target.write_text(url.rstrip("\n") + "\n", encoding="utf-8")
            return "updated"
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            parent_resolved = target.parent.resolve(strict=False)
            if not parent_resolved.is_relative_to(root):
                raise ValueError("目标目录逃逸出 STRM 根目录")
            if target.is_symlink():
                raise ValueError("拒绝写入符号链接路径")
            target.write_text(url.rstrip("\n") + "\n", encoding="utf-8")
        return "created"

    def _upsert_asset(
        self,
        provider_id: str,
        account_id: str,
        info: dict[str, Any],
        cloud_file: Any,
        strm_path: str,
        cloud_path: str,
        sync_version: int,
        *,
        status: str = "active",
        dry_run: bool = False,
    ) -> None:
        """写入或更新单条资产记录，保留既有硬链接与扩展字段。"""
        if dry_run:
            return
        file_id = str(_get(cloud_file, "file_id", ""))
        existing = None
        try:
            existing = self.store.get_by_cloud_key(provider_id, account_id, file_id)
        except Exception:
            existing = None
        extra = dict(existing.extra) if existing is not None else {}
        extra.setdefault("url_mode", info["url_mode"])
        record: dict[str, Any] = {
            "provider": provider_id,
            "account_id": account_id,
            "file_id": file_id,
            "parent_id": _get(cloud_file, "parent_id", None),
            "sha1": _get(cloud_file, "sha1", None) or (existing.sha1 if existing else None),
            "cloud_path": cloud_path,
            "file_name": str(_get(cloud_file, "name", "") or Path(cloud_path).name),
            "file_size": _get(cloud_file, "size", None),
            "is_dir": False,
            "strm_path": str(strm_path),
            "hardlink_paths": list(existing.hardlink_paths) if existing else [],
            "media_type": info["media_type"],
            "mapping_id": info["id"] or None,
            "pickcode": _get(cloud_file, "pickcode", None) or (existing.pickcode if existing else None),
            "etag": _get(cloud_file, "etag", None) or (existing.etag if existing else None),
            "mtime": _get(cloud_file, "mtime", None),
            "extra": extra,
            "status": status,
            "sync_version": sync_version,
            "deleted_at": existing.deleted_at if existing else None,
            "delete_source": existing.delete_source if existing else None,
            "delete_cooldown_until": existing.delete_cooldown_until if existing else None,
            "cascade_state": existing.cascade_state if existing else "none",
        }
        try:
            self.store.upsert_assets([record])
        except Exception:
            pass

    def _resolve_public_base_url(self) -> str:
        """解析 STRM 使用的绝对站点地址：配置优先，其次宿主 APP_DOMAIN。"""
        base = str(getattr(self.gateway, "public_base_url", "") or "").strip().rstrip("/")
        if not base:
            base = str(_get(_get(self.config, "gateway", None), "public_base_url", "") or "").strip().rstrip("/")
        if base.startswith(("http://", "https://")):
            return base
        try:
            from app.core.config import settings as host_settings  # type: ignore

            app_domain = str(getattr(host_settings, "APP_DOMAIN", "") or "").strip().rstrip("/")
            if app_domain.startswith(("http://", "https://")):
                return app_domain
        except Exception:
            pass
        return ""

    def _append_base_url_warnings(self, info_list: list[dict[str, Any]], summary: dict[str, Any]) -> None:
        """public_base_url 缺失且无法推导时在同步摘要中给出明确警告。"""
        gateway_used = any(str(info.get("url_mode") or "gateway_302") == "gateway_302" for info in info_list)
        if not gateway_used:
            return
        base = self._resolve_public_base_url()
        if base:
            if not str(getattr(self.gateway, "public_base_url", "") or "").strip():
                try:
                    self.logger.info("PanHub STRM 生成使用推导出的站点地址: %s", base)
                except Exception:
                    pass
            return
        warning = "gateway.public_base_url 未配置，无法推导 MoviePilot 绝对访问地址，生成的 .strm 可能为相对链接而无法播放"
        warnings = summary.setdefault("warnings", [])
        if warning not in warnings:
            warnings.append(warning)
        try:
            self.logger.warning("PanHub STRM 同步警告: %s", warning)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 全量同步
    # ------------------------------------------------------------------
    def sync_full(
        self,
        mappings: Optional[Iterable[Any]] = None,
        *,
        mapping_ids: Optional[Iterable[str]] = None,
        account_ids: Optional[Iterable[str]] = None,
        dry_run: bool = False,
        force: bool = False,
        run_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """执行全量 STRM 同步、孤立清理、资产 upsert 与媒体刷新投递。"""
        started = time.monotonic()
        summary = self._new_summary("full", run_id)
        errors: list[str] = summary["errors"]
        try:
            info_list = self._select_mappings(mapping_ids, account_ids, mappings)
            self.logger.info(
                "PanHub STRM 同步开始: mode=full run_id=%s mappings=%d dry_run=%s",
                summary.get("run_id"),
                len(info_list),
                bool(dry_run),
            )
            version = self._next_sync_version()
            include_hidden = bool(_get(_get(self.config, "sync", None), "include_hidden", False))
            self._append_base_url_warnings(info_list, summary)
            changed_paths: list[str] = summary["changed_paths"]
            for info in info_list:
                provider_id = info["provider"]
                account_id = info["account_id"]
                try:
                    root = self._safe_root(info["local_path"])
                except Exception as exc:
                    errors.append(f"映射 {info['id']} 本地路径非法: {exc}")
                    continue
                try:
                    provider_obj, session = self._get_provider_and_session(provider_id, account_id)
                except Exception as exc:
                    errors.append(f"映射 {info['id']} 驱动不可用: {exc}")
                    continue
                if not dry_run:
                    try:
                        root.mkdir(parents=True, exist_ok=True)
                    except OSError as exc:
                        errors.append(f"映射 {info['id']} 无法创建本地目录: {exc}")
                        continue
                scanned = self._scan_mapping(info, provider_obj, session, errors, include_hidden)
                summary["total"] += len(scanned)
                expected_paths: set[str] = set()
                seen_file_ids: set[str] = set()
                used_targets: dict[str, str] = {}
                account_cfg = self._config_account(account_id)
                user_agent = str(_get(_get(account_cfg, "auth", None), "user_agent", "") or "") or None
                for cloud_file, rel_parts, cloud_path in scanned:
                    file_id = str(_get(cloud_file, "file_id", "") or "")
                    if not file_id:
                        errors.append(f"映射 {info['id']} 文件缺少 file_id: {cloud_path}")
                        continue
                    seen_file_ids.add(file_id)
                    try:
                        target, strm_rel = self._allocate_unique_strm_target(
                            root, rel_parts, file_id, used_targets
                        )
                        resolved_key = str(target.resolve(strict=False))
                        expected_paths.add(resolved_key)
                        if (
                            target.exists()
                            and info["conflict"] == "skip"
                            and not force
                            and not self._is_stale_managed_strm(target)
                        ):
                            summary["skipped"] += 1
                            self._upsert_asset(
                                provider_id, account_id, info, cloud_file, str(target), cloud_path, version,
                                dry_run=dry_run,
                            )
                            continue
                        url = self._build_url(info, provider_id, account_id, cloud_file, user_agent=user_agent)
                        action = self._write_strm(
                            root,
                            target,
                            url,
                            conflict="overwrite" if force else info["conflict"],
                            cloud_mtime=_get(cloud_file, "mtime", None),
                            dry_run=dry_run,
                        )
                        if action == "created":
                            summary["created"] += 1
                            changed_paths.append(str(target))
                        elif action == "updated":
                            summary["updated"] += 1
                            changed_paths.append(str(target))
                        else:
                            summary["skipped"] += 1
                        self._upsert_asset(
                            provider_id, account_id, info, cloud_file, str(target), cloud_path, version,
                            dry_run=dry_run,
                        )
                    except Exception as exc:
                        summary["failed"] += 1
                        errors.append(f"映射 {info['id']} 写入 {cloud_path} 失败: {type(exc).__name__}: {exc}")
                if info["cleanup_orphan"] and not dry_run:
                    self._cleanup_orphans(
                        info,
                        root,
                        seen_file_ids,
                        expected_paths,
                        version,
                        summary,
                        changed_paths,
                    )
                elif info["cleanup_orphan"] and dry_run:
                    pass
            self._finalize_summary(summary, started)
            if not dry_run and changed_paths:
                self._notify_refresh(changed_paths)
            return summary
        except Exception as exc:  # pragma: no cover - 最终安全兜底
            return self._finalize_summary(summary, started, error=f"同步异常: {type(exc).__name__}: {exc}")

    def sync_directory(
        self,
        provider: Any,
        account_id: Optional[str],
        remote_path: Optional[str],
        *,
        directory_id: Optional[str] = None,
        mappings: Optional[Iterable[Any]] = None,
        dry_run: bool = False,
        summary: Optional[dict[str, Any]] = None,
        notify: bool = True,
        session: Optional[AuthSession] = None,
        provider_obj: Any = None,
        include_hidden: Optional[bool] = None,
    ) -> dict[str, Any]:
        """定向递归扫描单个云盘目录并生成映射范围内的 STRM 与资产记录。

        用于目录事件递归落盘与转存成功后的异步定向同步；严格拒绝映射目录外的路径，
        递归使用 ``visited_dirs`` 防止目录循环，单个文件/映射失败不会中断其他任务。
        """
        started = time.monotonic()
        provider_id = str(provider or "").strip()
        account_text = str(account_id or "").strip()
        own_summary = summary is None
        result = summary if summary is not None else self._new_summary("directory")
        errors: list[str] = result.setdefault("errors", [])
        changed_paths: list[str] = result.setdefault("changed_paths", [])
        if not provider_id or not account_text:
            if own_summary:
                result["status"] = "ignored"
                result["reason"] = "missing provider or account_id"
            return result
        remote_text = str(remote_path or "").strip()
        if not remote_text:
            if own_summary:
                result["status"] = "ignored"
                result["reason"] = "missing remote directory path"
            return result
        normalized_remote = _normalize_remote_path(remote_text)
        directory_matches = self._matching_directory_mappings(
            provider_id, account_text, normalized_remote, mappings
        )
        if not directory_matches:
            if own_summary:
                result["status"] = "ignored"
                result["reason"] = "directory path outside configured mappings"
            return result
        if provider_obj is None or session is None:
            try:
                resolved_provider, resolved_session = self._get_provider_and_session(
                    provider_id, account_text
                )
                provider_obj = provider_obj or resolved_provider
                session = session or resolved_session
            except Exception as exc:
                errors.append(f"驱动不可用 {provider_id}/{account_text}: {exc}")
        if provider_obj is None or session is None or not callable(getattr(provider_obj, "list_dir", None)):
            if not errors:
                errors.append(f"驱动不可用或未实现 list_dir: {provider_id}/{account_text}")
            if own_summary:
                result["status"] = "partial"
                result["failure_reason"] = errors[0]
                self._last_result = dict(result)
            return result
        if include_hidden is None:
            include_hidden = bool(_get(_get(self.config, "sync", None), "include_hidden", False))
        version = self._next_sync_version() if not dry_run else int(
            self.store.get_kv("panhub", "strm_sync_version") or 1
        )
        account_cfg = self._config_account(account_text)
        user_agent = str(
            _get(_get(account_cfg, "auth", None), "user_agent", "") or ""
        ) or None
        resolved_dir_id = str(directory_id or "").strip()
        if not resolved_dir_id:
            find_by_path = getattr(provider_obj, "find_by_path", None)
            if not callable(find_by_path):
                errors.append(f"驱动不支持 find_by_path，无法解析目录: {normalized_remote}")
            else:
                try:
                    dir_file = find_by_path(session, normalized_remote)
                except Exception as exc:
                    dir_file = None
                    errors.append(
                        f"目录解析失败 {normalized_remote}: {type(exc).__name__}: {exc}"
                    )
                if dir_file is not None:
                    if not bool(_get(dir_file, "is_dir", False)):
                        errors.append(f"事件路径不是目录: {normalized_remote}")
                    else:
                        resolved_dir_id = str(_get(dir_file, "file_id", "") or "")
                elif not errors:
                    errors.append(f"目录不存在或无法解析: {normalized_remote}")
        if resolved_dir_id:
            for info, rel_base in directory_matches:
                try:
                    root = self._safe_root(info["local_path"])
                    if not dry_run:
                        root.mkdir(parents=True, exist_ok=True)
                except Exception as exc:
                    errors.append(f"映射 {info['id']} 本地路径非法: {exc}")
                    continue
                scanned = self._scan_tree(
                    info,
                    provider_obj,
                    session,
                    resolved_dir_id,
                    normalized_remote,
                    rel_base,
                    errors,
                    include_hidden=bool(include_hidden),
                )
                used_targets: dict[str, str] = {}
                for cloud_file, rel_parts, cloud_path in scanned:
                    result["total"] = int(result.get("total", 0) or 0) + 1
                    file_id = str(_get(cloud_file, "file_id", "") or "")
                    if not file_id:
                        errors.append(f"映射 {info['id']} 文件缺少 file_id: {cloud_path}")
                        result["failed"] = int(result.get("failed", 0) or 0) + 1
                        continue
                    try:
                        target, _strm_rel = self._allocate_unique_strm_target(
                            root, rel_parts, file_id, used_targets
                        )
                        url = self._build_url(
                            info, provider_id, account_text, cloud_file, user_agent=user_agent
                        )
                        action = self._write_strm(
                            root,
                            target,
                            url,
                            conflict=info["conflict"],
                            cloud_mtime=_get(cloud_file, "mtime", None),
                            dry_run=dry_run,
                        )
                        if action == "created":
                            result["created"] = int(result.get("created", 0) or 0) + 1
                            changed_paths.append(str(target))
                        elif action == "updated":
                            result["updated"] = int(result.get("updated", 0) or 0) + 1
                            changed_paths.append(str(target))
                        else:
                            result["skipped"] = int(result.get("skipped", 0) or 0) + 1
                        self._upsert_asset(
                            provider_id,
                            account_text,
                            info,
                            cloud_file,
                            str(target),
                            cloud_path,
                            version,
                            dry_run=dry_run,
                        )
                    except Exception as exc:
                        result["failed"] = int(result.get("failed", 0) or 0) + 1
                        errors.append(
                            f"映射 {info['id']} 写入 {cloud_path} 失败: {type(exc).__name__}: {exc}"
                        )
        if notify and not dry_run and changed_paths:
            self._notify_refresh(changed_paths)
        if own_summary:
            if errors:
                result["status"] = "partial"
                result["finished_at"] = int(time.time())
                result["duration"] = round(max(0.0, time.monotonic() - started), 4)
                result["duration_ms"] = int(result["duration"] * 1000)
                result["failed"] = max(int(result.get("failed", 0) or 0), len(errors))
                self._last_result = dict(result)
                try:
                    self.logger.warning(
                        "PanHub 定向 STRM 同步部分失败: provider=%s account=%s target=%s errors=%d",
                        provider_id,
                        account_text,
                        normalized_remote,
                        len(errors),
                    )
                except Exception:
                    pass
            else:
                self._finalize_summary(result, started)
        return result

    def _cleanup_orphans(
        self,
        info: dict[str, Any],
        root: Path,
        seen_file_ids: set[str],
        expected_paths: set[str],
        sync_version: int,
        summary: dict[str, Any],
        changed_paths: list[str],
    ) -> None:
        """仅清理本映射根目录内受资产表管理的孤立 STRM 并标记 missing。"""
        removed_paths: set[str] = set()
        dirs_to_prune: list[Path] = []
        existing_assets: list[AssetRecord] = []
        try:
            if info["id"]:
                existing_assets = self.store.list_assets(mapping_id=info["id"], status="active")
            else:
                existing_assets = [
                    a
                    for a in self.store.list_assets(
                        provider=info["provider"], account_id=info["account_id"], status="active"
                    )
                    if a.strm_path
                ]
        except Exception:
            existing_assets = []
        known_paths: set[str] = set()
        for asset in existing_assets:
            if asset.strm_path:
                try:
                    known_paths.add(str(Path(asset.strm_path).resolve(strict=False)))
                except OSError:
                    known_paths.add(str(asset.strm_path))
        for asset in existing_assets:
            if asset.strm_path:
                resolved_text = str(Path(asset.strm_path).resolve(strict=False))
                if asset.file_id in seen_file_ids and resolved_text in expected_paths:
                    continue
            if asset.strm_path and self._safe_remove_file(root, asset.strm_path):
                removed_paths.add(str(Path(asset.strm_path).resolve(strict=False)))
                changed_paths.append(str(asset.strm_path))
                dirs_to_prune.append(Path(asset.strm_path).parent)
                summary["cleaned"] += 1
            self._mark_asset_missing(asset, sync_version)
        # 文件系统扫描：仅处理位于根目录内且受资产表/PanHub 内容托管的孤立 .strm
        try:
            for strm_file in root.rglob("*.strm"):
                try:
                    resolved_text = str(strm_file.resolve(strict=False))
                except OSError:
                    continue
                if resolved_text in expected_paths or resolved_text in removed_paths:
                    continue
                managed = resolved_text in known_paths
                if not managed:
                    try:
                        content = strm_file.read_text(encoding="utf-8", errors="ignore")
                        managed = "PanHub/direct-link" in content or "/direct-link/" in content
                    except OSError:
                        managed = False
                if not managed:
                    continue
                if self._safe_remove_file(root, strm_file):
                    removed_paths.add(resolved_text)
                    changed_paths.append(str(strm_file))
                    dirs_to_prune.append(strm_file.parent)
                    summary["cleaned"] += 1
                    try:
                        asset = self.store.get_by_strm_path(str(strm_file))
                        if asset is not None and asset.status == "active":
                            self._mark_asset_missing(asset, sync_version)
                    except Exception:
                        pass
        except OSError:
            pass
        if dirs_to_prune:
            self._prune_empty_dirs(root, dirs_to_prune)

    def _mark_asset_missing(self, asset: AssetRecord, sync_version: Optional[int] = None) -> None:
        """将资产记录状态标记为 missing（仅改本地资产表，不动网盘）。"""
        try:
            record = {
                "provider": asset.provider,
                "account_id": asset.account_id,
                "file_id": asset.file_id,
                "parent_id": asset.parent_id,
                "sha1": asset.sha1,
                "cloud_path": asset.cloud_path,
                "file_name": asset.file_name,
                "file_size": asset.file_size,
                "is_dir": asset.is_dir,
                "strm_path": asset.strm_path,
                "hardlink_paths": list(asset.hardlink_paths or []),
                "media_type": asset.media_type,
                "mapping_id": asset.mapping_id,
                "pickcode": asset.pickcode,
                "etag": asset.etag,
                "mtime": asset.mtime,
                "extra": dict(asset.extra or {}),
                "status": "missing",
                "sync_version": sync_version if sync_version is not None else asset.sync_version,
                "deleted_at": asset.deleted_at,
                "delete_source": "sync",
                "delete_cooldown_until": asset.delete_cooldown_until,
                "cascade_state": asset.cascade_state or "none",
            }
            self.store.upsert_assets([record])
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 增量同步与事件处理
    # ------------------------------------------------------------------
    @staticmethod
    def _event_get(event: Any, *names: str, default: Any = None) -> Any:
        """按候选字段读取事件属性或 payload 字段。"""
        payload = _get(event, "payload", {}) if not isinstance(event, dict) else event.get("payload", {})
        for name in names:
            if isinstance(event, dict) and event.get(name) is not None:
                return event.get(name)
            if not isinstance(event, dict) and hasattr(event, name):
                value = getattr(event, name)
                if value is not None:
                    return value
            if isinstance(payload, dict) and payload.get(name) is not None:
                return payload.get(name)
        return default

    def _relative_parts(self, mapping_remote: str, remote_path: str) -> Optional[list[str]]:
        """计算云端文件相对映射根目录的路径分量，不在根目录下返回 None。"""
        remote = _normalize_remote_path(remote_path)
        root = _normalize_remote_path(mapping_remote)
        if root == "/":
            rel = remote.lstrip("/")
        elif remote == root:
            return None
        elif remote.startswith(root.rstrip("/") + "/"):
            rel = remote[len(root.rstrip("/")) + 1 :]
        else:
            return None
        parts = [p for p in rel.split("/") if p]
        return parts or None

    def _find_matching_mappings(
        self,
        provider_id: str,
        account_id: str,
        remote_path: Optional[str],
        explicit: Optional[Iterable[dict[str, Any]]] = None,
    ) -> list[tuple[dict[str, Any], Optional[list[str]]]]:
        """查找该账号下与事件路径匹配的映射及相对路径分量。"""
        candidates = (
            [self._mapping_info(m) if "_raw" not in m else m for m in explicit]
            if explicit is not None
            else self._select_mappings(account_ids=[account_id])
        )
        result: list[tuple[dict[str, Any], Optional[list[str]]]] = []
        for info in candidates:
            if info["provider"] != str(provider_id):
                continue
            if remote_path is None:
                result.append((info, None))
                continue
            rel = self._relative_parts(info["remote_path"], remote_path)
            if rel is not None:
                result.append((info, rel))
        return result

    def _matching_directory_mappings(
        self,
        provider_id: str,
        account_id: str,
        remote_path: Optional[str],
        explicit: Optional[Iterable[Any]] = None,
    ) -> list[tuple[dict[str, Any], list[str]]]:
        """查找覆盖指定云盘目录的映射（包含等于映射根目录的场景）。"""
        if remote_path is None or not str(remote_path).strip():
            return []
        candidates = (
            [self._mapping_info(m) if "_raw" not in m else m for m in explicit]
            if explicit is not None
            else self._select_mappings(account_ids=[account_id])
        )
        remote = _normalize_remote_path(str(remote_path))
        result: list[tuple[dict[str, Any], list[str]]] = []
        for info in candidates:
            if info["provider"] != str(provider_id):
                continue
            if str(info.get("account_id") or "") and str(info.get("account_id")) != str(account_id):
                continue
            root = _normalize_remote_path(info["remote_path"])
            if remote == root:
                result.append((info, []))
                continue
            rel = self._relative_parts(root, remote)
            if rel is not None:
                result.append((info, rel))
        return result

    def _resolve_event_file(
        self,
        event: Any,
        provider_id: str,
        account_id: str,
        remote_path: Optional[str],
        provider_obj: Any = None,
        session: AuthSession = None,
        existing: Optional[AssetRecord] = None,
    ) -> dict[str, Any]:
        """从事件、既有资产或驱动 stat 提取文件元数据。"""
        file_id = self._event_get(event, "file_id", "fid", "id")
        if not file_id and existing is not None:
            file_id = existing.file_id
        name = self._event_get(event, "name", "file_name")
        if not name and remote_path:
            name = Path(remote_path).name
        if not name and existing is not None:
            name = existing.file_name
        is_dir = self._event_get(event, "is_dir", default=False)
        size = self._event_get(event, "size", "file_size")
        pickcode = self._event_get(event, "pickcode", "pc")
        sha1 = self._event_get(event, "sha1")
        mtime = self._event_get(event, "mtime")
        parent_id = self._event_get(event, "parent_id", "pid")
        if existing is not None:
            pickcode = pickcode or existing.pickcode
            sha1 = sha1 or existing.sha1
            if size is None:
                size = existing.file_size
            if mtime is None:
                mtime = existing.mtime
            parent_id = parent_id or existing.parent_id
            remote_path = remote_path or existing.cloud_path
        if (not name or size is None or not pickcode or not remote_path) and provider_obj is not None and file_id:
            stat_fn = getattr(provider_obj, "stat", None)
            if callable(stat_fn):
                try:
                    stat_result = stat_fn(session, str(file_id))
                except Exception:
                    stat_result = None
                if stat_result is not None:
                    name = name or _get(stat_result, "name", None)
                    size = size if size is not None else _get(stat_result, "size", None)
                    pickcode = pickcode or _get(stat_result, "pickcode", None)
                    sha1 = sha1 or _get(stat_result, "sha1", None)
                    mtime = mtime if mtime is not None else _get(stat_result, "mtime", None)
                    parent_id = parent_id or _get(stat_result, "parent_id", None)
                    if not remote_path:
                        candidate_path = _get(stat_result, "path", None) or _get(stat_result, "cloud_path", None)
                        if candidate_path:
                            remote_path = str(candidate_path)
            if not remote_path and name:
                find_fn = getattr(provider_obj, "find_by_path", None)
                # 仅当现有路径不足以定位时尝试通过根目录拼接
                if callable(find_fn) and str(name) not in ("", "."):
                    pass
        return {
            "file_id": str(file_id) if file_id else "",
            "name": str(name or ""),
            "is_dir": bool(is_dir),
            "size": size,
            "pickcode": pickcode,
            "sha1": sha1,
            "mtime": mtime,
            "parent_id": parent_id,
            "remote_path": remote_path,
        }

    def _event_rel_parts(
        self,
        info: dict[str, Any],
        remote_path: Optional[str],
        raw_name: Any,
        event_segments: Optional[list[str]],
    ) -> Optional[list[str]]:
        """计算事件相对映射根目录的路径分量，优先使用 path_segments 并保留含分隔符文件名。"""
        if event_segments:
            return list(event_segments)
        if not remote_path:
            return None
        rel = self._relative_parts(info["remote_path"], remote_path)
        if rel is None:
            return None
        name_text = str(raw_name or "")
        if name_text and ("/" in name_text or "\\" in name_text):
            name_parts = [p for p in name_text.replace("\\", "/").split("/") if p and p != "."]
            if name_parts and len(rel) >= len(name_parts) and rel[-len(name_parts):] == name_parts:
                return list(rel[:-len(name_parts)]) + [name_text]
        return rel

    def apply_event(
        self,
        provider: Any,
        account_id: Optional[str] = None,
        event: Any = None,
        *,
        session: Optional[AuthSession] = None,
        provider_obj: Any = None,
        mappings: Optional[Iterable[Any]] = None,
        dry_run: bool = False,
        summary: Optional[dict[str, Any]] = None,
        notify: bool = True,
    ) -> dict[str, Any]:
        """处理单条变更事件：仅更新本地 STRM 与资产表并触发局部刷新。"""
        if event is None and account_id is not None and (
            hasattr(account_id, "event_type") or (isinstance(account_id, dict) and "event_type" in account_id)
        ):
            event = account_id
            account_id = self._event_get(event, "account_id")
        elif event is None and account_id is None and (
            hasattr(provider, "event_type") or (isinstance(provider, dict) and "event_type" in provider)
        ):
            event = provider
            provider = self._event_get(event, "provider", default="")
            account_id = self._event_get(event, "account_id")
        if event is None:
            return {"status": "ignored", "reason": "event is None"}
        provider_id = str(provider or self._event_get(event, "provider", default=""))
        account_id = str(account_id or self._event_get(event, "account_id", default=""))
        raw_type = str(self._event_get(event, "event_type", "type", default="")).strip()
        event_type = raw_type.lower()
        if event_type in _DELETE_EVENTS or "delete" in event_type or "remove" in event_type:
            action = "delete"
        elif event_type in _MOVE_EVENTS or "move" in event_type or "rename" in event_type:
            action = "move"
        elif event_type in _CREATE_EVENTS or event_type.startswith("add") or event_type.startswith("create"):
            action = "create"
        elif event_type in _UPDATE_EVENTS or "update" in event_type or "modify" in event_type:
            action = "update"
        else:
            return {"status": "ignored", "reason": f"unsupported event_type: {raw_type}"}

        own_summary = summary is None
        result = summary if summary is not None else self._new_summary("event")
        changed_paths: list[str] = result.setdefault("changed_paths", [])
        errors: list[str] = result.setdefault("errors", [])
        file_id_raw = self._event_get(event, "file_id", "fid", "id")
        file_id = str(file_id_raw) if file_id_raw else ""
        remote_path = self._event_get(event, "remote_path", "path", "cloud_path")
        if remote_path:
            remote_path = _normalize_remote_path(str(remote_path))
        name_hint = self._event_get(event, "name", "file_name")
        path_segments_raw = self._event_get(event, "path_segments", "segments")
        event_segments: Optional[list[str]] = None
        if isinstance(path_segments_raw, (list, tuple)) and path_segments_raw:
            parsed_segments = [str(part) for part in path_segments_raw if str(part or "").strip()]
            if parsed_segments:
                event_segments = parsed_segments
        existing = None
        if file_id:
            try:
                existing = self.store.get_by_cloud_key(provider_id, account_id, file_id)
            except Exception:
                existing = None
        if not remote_path and existing is not None:
            remote_path = existing.cloud_path
        if not remote_path and name_hint:
            matched_any = False
            for info in self._select_mappings(account_ids=[account_id]):
                if info["provider"] == provider_id:
                    matched_any = True
                    root = info["remote_path"].rstrip("/") or ""
                    remote_path = f"{root}/{name_hint}" if root else f"/{name_hint}"
                    break
            if not matched_any:
                remote_path = f"/{name_hint}"
        if not remote_path and event_segments:
            for info in self._select_mappings(account_ids=[account_id]):
                if info["provider"] == provider_id:
                    root = info["remote_path"].rstrip("/") or ""
                    remote_path = _normalize_remote_path(root + "/" + "/".join(event_segments))
                    break

        mapping_matches = self._find_matching_mappings(provider_id, account_id, remote_path, mappings)
        if existing is not None and existing.mapping_id and not mapping_matches:
            info = self._mapping_info({"id": existing.mapping_id, "account_id": account_id, "provider": provider_id, "local_path": "", "remote_path": "/"})
            mapping_matches = []
        # 本地删除（云端删除事件只删本地 STRM，绝不调用网盘删除）
        if action == "delete":
            removed = False
            candidate_paths: list[str] = []
            if existing is not None and existing.strm_path:
                candidate_paths.append(existing.strm_path)
            roots: list[tuple[Path, dict[str, Any], Optional[list[str]]]] = []
            for info, rel in mapping_matches:
                try:
                    root = self._safe_root(info["local_path"])
                except Exception as exc:
                    errors.append(str(exc))
                    continue
                effective_rel = self._event_rel_parts(info, remote_path, name_hint, event_segments)
                roots.append((root, info, effective_rel))
                if remote_path and effective_rel:
                    try:
                        target_rel = self._local_strm_parts(effective_rel)
                        candidate_paths.append(str(self._safe_target_path(root, target_rel)))
                    except Exception as exc:
                        errors.append(f"清理路径非法: {exc}")
            for candidate in dict.fromkeys(candidate_paths):
                for root, _info, _rel in roots:
                    if self._safe_remove_file(root, candidate):
                        resolved_text = str(Path(candidate).resolve(strict=False))
                        changed_paths.append(candidate)
                        self._prune_empty_dirs(root, [Path(candidate).parent])
                        removed = True
                        result["cleaned"] = int(result.get("cleaned", 0) or 0) + 1
                        break
                else:
                    # 若没有匹配映射，仅当存在可确认的配置根目录时清理
                    if not roots:
                        for info in self._select_mappings(account_ids=[account_id]):
                            if info["provider"] != provider_id:
                                continue
                            try:
                                root = self._safe_root(info["local_path"])
                            except Exception:
                                continue
                            if self._safe_remove_file(root, candidate):
                                changed_paths.append(candidate)
                                self._prune_empty_dirs(root, [Path(candidate).parent])
                                removed = True
                                result["cleaned"] = int(result.get("cleaned", 0) or 0) + 1
                                break
            if existing is not None:
                self._mark_asset_missing(existing, existing.sync_version)
                result["updated"] = int(result.get("updated", 0) or 0) + (0 if removed else 1)
            if not removed and existing is None and not mapping_matches:
                if own_summary:
                    result["status"] = "ignored"
                    result["reason"] = "delete event outside configured mappings"
                return result
            if not removed and existing is None:
                result["skipped"] = int(result.get("skipped", 0) or 0) + 1
            result["total"] = int(result.get("total", 0) or 0) + 1
            if own_summary:
                result["status"] = "succeeded" if not errors else "partial"
                self._last_result = dict(result)
            if notify:
                self._notify_refresh(changed_paths, mode="delete")
            return result

        # create / update / move
        if session is None or provider_obj is None:
            try:
                resolved_provider, resolved_session = self._get_provider_and_session(provider_id, account_id)
                provider_obj = provider_obj or resolved_provider
                session = session or resolved_session
            except Exception:
                pass
        meta = self._resolve_event_file(
            event, provider_id, account_id, remote_path, provider_obj, session, existing
        )
        remote_path = meta["remote_path"] or remote_path
        if meta["is_dir"]:
            # 新增/转存/移入/复制目录事件：递归扫描目录内视频并生成长效 v2 STRM。
            if not remote_path:
                result["skipped"] = int(result.get("skipped", 0) or 0) + 1
                return result
            directory_matches = self._matching_directory_mappings(
                provider_id, account_id, remote_path, mappings
            )
            if not directory_matches:
                if own_summary:
                    result["status"] = "ignored"
                    result["reason"] = "directory event path outside configured mappings"
                    self._last_result = dict(result)
                return result
            try:
                self.sync_directory(
                    provider_id,
                    account_id,
                    remote_path,
                    directory_id=meta["file_id"] or None,
                    mappings=mappings,
                    dry_run=dry_run,
                    summary=result,
                    notify=False,
                    session=session,
                    provider_obj=provider_obj,
                )
            except Exception as exc:
                result["failed"] = int(result.get("failed", 0) or 0) + 1
                errors.append(
                    f"目录事件递归扫描失败 {remote_path}: {type(exc).__name__}: {exc}"
                )
            if own_summary:
                result["status"] = "succeeded" if not errors else "partial"
                result["failed"] = max(int(result.get("failed", 0) or 0), len(errors))
                self._last_result = dict(result)
            if notify and changed_paths and not dry_run:
                self._notify_refresh(changed_paths)
            return result
        if not remote_path:
            result["skipped"] = int(result.get("skipped", 0) or 0) + 1
            return result
        if not meta["file_id"]:
            result["failed"] = int(result.get("failed", 0) or 0) + 1
            errors.append(f"事件缺少 file_id: {remote_path}")
            return result
        mapping_matches = self._find_matching_mappings(provider_id, account_id, remote_path, mappings)
        if not mapping_matches:
            if own_summary:
                result["status"] = "ignored"
                result["reason"] = "event path outside configured mappings"
            return result
        # move/rename：若事件携带旧路径或资产已有旧 strm_path，先清理旧本地文件
        old_paths: list[str] = []
        if action == "move":
            if existing is not None and existing.strm_path:
                old_paths.append(existing.strm_path)
            old_remote = self._event_get(
                event, "old_remote_path", "old_path", "old_remote", "previous_path"
            )
            old_name = self._event_get(event, "old_name", "previous_name")
            payload = _get(event, "payload", {}) if not isinstance(event, dict) else event.get("payload", {})
            if isinstance(payload, dict):
                old_remote = old_remote or payload.get("old_remote_path") or payload.get("old_path")
                old_name = old_name or payload.get("old_name")
            if old_remote:
                old_remote = _normalize_remote_path(str(old_remote))
                for info in self._select_mappings(account_ids=[account_id]):
                    if info["provider"] != provider_id:
                        continue
                    old_rel = self._relative_parts(info["remote_path"], old_remote)
                    if old_rel:
                        try:
                            root = self._safe_root(info["local_path"])
                            old_target_rel = self._local_strm_parts(old_rel)
                            old_paths.append(str(self._safe_target_path(root, old_target_rel)))
                        except Exception:
                            pass
            elif old_name and mapping_matches:
                for info, rel in mapping_matches:
                    if rel:
                        try:
                            root = self._safe_root(info["local_path"])
                            old_rel = list(rel[:-1]) + [str(old_name)]
                            old_target_rel = self._local_strm_parts(old_rel)
                            old_paths.append(str(self._safe_target_path(root, old_target_rel)))
                        except Exception:
                            pass
        version = self._next_sync_version() if not dry_run else int(
            self.store.get_kv("panhub", "strm_sync_version") or 1
        )
        new_targets: set[str] = set()
        cloud_file = CloudFile(
            provider=provider_id,
            file_id=meta["file_id"],
            parent_id=meta["parent_id"],
            name=meta["name"] or Path(remote_path).name,
            is_dir=False,
            size=meta["size"],
            sha1=meta["sha1"],
            pickcode=meta["pickcode"],
            path=remote_path,
            mtime=meta["mtime"],
        )
        used_targets: dict[str, str] = {}
        for info, rel in mapping_matches:
            effective_rel = self._event_rel_parts(info, remote_path, cloud_file.name, event_segments)
            if not effective_rel:
                continue
            if not self._matches_media(info, cloud_file.name, remote_path):
                continue
            try:
                if info["extensions"] and not any(cloud_file.name.lower().endswith(ext) for ext in info["extensions"]):
                    continue
                root = self._safe_root(info["local_path"])
                target, strm_rel = self._allocate_unique_strm_target(
                    root, effective_rel, meta["file_id"], used_targets
                )
                new_targets.add(str(target.resolve(strict=False)))
                url = self._build_url(info, provider_id, account_id, cloud_file)
                write_action = self._write_strm(
                    root,
                    target,
                    url,
                    conflict="overwrite" if action == "move" else info["conflict"],
                    cloud_mtime=cloud_file.mtime,
                    dry_run=dry_run,
                )
                if write_action == "created":
                    result["created"] = int(result.get("created", 0) or 0) + 1
                    changed_paths.append(str(target))
                elif write_action == "updated":
                    result["updated"] = int(result.get("updated", 0) or 0) + 1
                    changed_paths.append(str(target))
                else:
                    result["skipped"] = int(result.get("skipped", 0) or 0) + 1
                if not dry_run:
                    self._upsert_asset(
                        provider_id, account_id, info, cloud_file, str(target), remote_path, version
                    )
            except Exception as exc:
                result["failed"] = int(result.get("failed", 0) or 0) + 1
                errors.append(f"事件落盘失败 {remote_path}: {type(exc).__name__}: {exc}")
        # 清理 move/rename 的旧 STRM（新路径相同则跳过）
        for old_target in dict.fromkeys(old_paths):
            try:
                resolved_old = str(Path(old_target).resolve(strict=False))
            except OSError:
                continue
            if resolved_old in new_targets:
                continue
            for info in self._select_mappings(account_ids=[account_id]):
                if info["provider"] != provider_id:
                    continue
                try:
                    root = self._safe_root(info["local_path"])
                except Exception:
                    continue
                if self._safe_remove_file(root, old_target):
                    changed_paths.append(old_target)
                    self._prune_empty_dirs(root, [Path(old_target).parent])
                    result["cleaned"] = int(result.get("cleaned", 0) or 0) + 1
                    break
        result["total"] = int(result.get("total", 0) or 0) + 1
        if own_summary:
            result["status"] = "succeeded" if not errors else "partial"
            self._last_result = dict(result)
        if notify:
            self._notify_refresh(changed_paths)
        return result

    def handle_change_event(self, provider: Any, account_id: Optional[str] = None, event: Any = None, **kwargs: Any) -> dict[str, Any]:
        """``apply_event`` 的语义别名，供生活事件监听器调用。"""
        return self.apply_event(provider, account_id, event, **kwargs)

    @staticmethod
    def _cursor_watermark(cursor: Optional[str]) -> Optional[int]:
        """从持久化游标中提取时间水位（兼容纯数字与 off:<offset>:<orig>:<latest>）。"""
        text = str(cursor or "").strip()
        if not text:
            return None
        if text.isdigit():
            return int(text)
        if text.startswith(("off:", "offset:")):
            parts = text.split(":")
            for index in (2, 3):
                if len(parts) > index and str(parts[index]).strip().isdigit():
                    return int(str(parts[index]).strip())
            return None
        if text.lower().startswith("watermark:"):
            _, _, value = text.partition(":")
            return int(value) if value.strip().isdigit() else None
        return None

    @classmethod
    def _event_fingerprint(cls, provider_id: str, account_id: str, event: Any) -> str:
        """构造增量事件去重指纹（优先 115 事件 ID，其次稳定字段组合）。"""
        event_id = cls._event_get(event, "event_id", "id")
        if event_id is None:
            payload = _get(event, "payload", {}) if not isinstance(event, dict) else event.get("payload", {})
            if isinstance(payload, dict):
                event_id = payload.get("event_id") or payload.get("id")
        if event_id:
            return f"id:{provider_id}:{account_id}:{event_id}"
        parts = [
            str(provider_id),
            str(account_id),
            str(cls._event_get(event, "event_type", "type", default="") or ""),
            str(cls._event_get(event, "file_id", "fid", default="") or ""),
            str(cls._event_get(event, "remote_path", "path", default="") or ""),
            str(cls._event_get(event, "name", "file_name", default="") or ""),
            str(cls._event_get(event, "occurred_at", "occurred", "time", default="") or ""),
            str(cls._event_get(event, "is_dir", default="") or ""),
        ]
        return "fp:" + "|".join(parts)

    def _load_seen_event_fingerprints(self, provider_id: str, account_id: str) -> list[str]:
        """读取持久化的增量事件指纹窗口，避免同秒边界事件重复处理。"""
        try:
            raw = self.store.get_kv("panhub", f"incremental_event_fps:{provider_id}:{account_id}")
        except Exception:
            return []
        if not isinstance(raw, list):
            return []
        return [str(item) for item in raw if str(item or "").strip()]

    def _save_seen_event_fingerprints(
        self, provider_id: str, account_id: str, fingerprints: Iterable[str]
    ) -> None:
        """保存有界增量事件指纹窗口（写入失败不影响主流程）。"""
        try:
            ordered = list(dict.fromkeys(str(fp) for fp in fingerprints if str(fp).strip()))
            if len(ordered) > 2048:
                ordered = ordered[-2048:]
            self.store.set_kv("panhub", f"incremental_event_fps:{provider_id}:{account_id}", ordered)
        except Exception:
            pass

    def _finalize_incremental_cursor(
        self,
        candidate: Optional[str],
        *,
        original_watermark: Optional[int],
        latest_watermark: Optional[int],
        had_events: bool,
    ) -> Optional[str]:
        """收尾增量游标：同秒边界事件处理后将水位推进到下一整数秒，避免永久重放。"""
        text = str(candidate).strip() if candidate is not None else ""
        if not text:
            if latest_watermark is None:
                return None
            text = str(int(latest_watermark))
        watermark = self._cursor_watermark(text)
        if watermark is None:
            # off: 分页游标等非纯水位格式原样保留
            return text
        if original_watermark is not None and had_events:
            if int(watermark) == int(original_watermark):
                return str(int(original_watermark) + 1)
            if int(watermark) < int(original_watermark):
                # 旧事件/重复事件不应让游标倒退
                return str(int(original_watermark))
        if latest_watermark is not None and int(watermark) < int(latest_watermark):
            watermark = int(latest_watermark)
            if original_watermark is not None and had_events and int(watermark) == int(original_watermark):
                return str(int(original_watermark) + 1)
            return str(watermark)
        return str(watermark)

    def _reconcile_missing_strm_for_mapping(
        self,
        info: dict[str, Any],
        provider_obj: Any,
        session: AuthSession,
        summary: dict[str, Any],
        *,
        dry_run: bool = False,
    ) -> int:
        """核对当前映射下 active 资产，补全本地缺失的 .strm 文件。

        仅在云端事件已消费完成后调用，因此云端删除事件已先把资产标记 missing，
        不会把云端已删文件误补回本地。目标路径始终经由映射根目录安全计算。
        """
        provider_id = str(info["provider"])
        account_id = str(info["account_id"])
        changed_paths: list[str] = summary.setdefault("changed_paths", [])
        errors: list[str] = summary.setdefault("errors", [])
        try:
            root = self._safe_root(info["local_path"])
        except Exception as exc:
            errors.append(f"映射 {info['id']} 本地路径非法: {exc}")
            return 0
        if not dry_run:
            try:
                root.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                errors.append(f"映射 {info['id']} 无法创建本地目录: {exc}")
                return 0
        assets: list[AssetRecord] = []
        try:
            if info["id"]:
                assets = list(self.store.list_assets(mapping_id=info["id"], status="active"))
                # 兼容历史未写入 mapping_id 的 active 记录：仅补当前映射 remote_path 下的记录
                try:
                    legacy = [
                        a for a in self.store.list_assets(
                            provider=provider_id, account_id=account_id, status="active"
                        )
                        if not a.mapping_id and a.strm_path
                        and self._relative_parts(info["remote_path"], a.cloud_path or "") is not None
                    ]
                except Exception:
                    legacy = []
                seen_keys = {(a.provider, a.account_id, a.file_id) for a in assets}
                for item in legacy:
                    key = (item.provider, item.account_id, item.file_id)
                    if key not in seen_keys:
                        assets.append(item)
                        seen_keys.add(key)
            else:
                assets = [
                    a for a in self.store.list_assets(
                        provider=provider_id, account_id=account_id, status="active"
                    )
                    if a.strm_path
                    and self._relative_parts(info["remote_path"], a.cloud_path or "") is not None
                ]
        except Exception as exc:
            errors.append(f"映射 {info['id']} 读取资产索引失败: {type(exc).__name__}: {exc}")
            return 0
        if not assets:
            return 0
        account_cfg = self._config_account(account_id)
        user_agent = str(_get(_get(account_cfg, "auth", None), "user_agent", "") or "") or None
        used_targets: dict[str, str] = {}
        version: Optional[int] = None
        recreated = 0
        for asset in assets:
            cloud_path = str(asset.cloud_path or "").strip()
            if not cloud_path:
                continue
            rel = self._relative_parts(info["remote_path"], cloud_path)
            if not rel:
                continue
            name = str(asset.file_name or Path(cloud_path).name or "")
            if not self._matches_media(info, name, cloud_path):
                continue
            try:
                target, _strm_rel = self._allocate_unique_strm_target(
                    root, rel, str(asset.file_id), used_targets
                )
                resolved = target.resolve(strict=False)
                if not resolved.is_relative_to(root):
                    raise ValueError("目标路径逃逸出 STRM 根目录")
                if target.exists():
                    continue
                cloud_file = CloudFile(
                    provider=provider_id,
                    file_id=str(asset.file_id),
                    parent_id=asset.parent_id,
                    name=name,
                    is_dir=False,
                    size=asset.file_size,
                    sha1=asset.sha1,
                    pickcode=asset.pickcode,
                    path=cloud_path,
                    mtime=asset.mtime,
                )
                url = self._build_url(
                    info, provider_id, account_id, cloud_file, user_agent=user_agent
                )
                action = self._write_strm(
                    root,
                    target,
                    url,
                    conflict="overwrite",
                    cloud_mtime=asset.mtime,
                    dry_run=dry_run,
                )
                if action == "created":
                    recreated += 1
                    summary["created"] = int(summary.get("created", 0) or 0) + 1
                    summary["total"] = int(summary.get("total", 0) or 0) + 1
                    changed_paths.append(str(target))
                    if not dry_run:
                        if version is None:
                            version = self._next_sync_version()
                        self._upsert_asset(
                            provider_id,
                            account_id,
                            info,
                            cloud_file,
                            str(target),
                            cloud_path,
                            version,
                        )
                elif action == "updated":
                    summary["updated"] = int(summary.get("updated", 0) or 0) + 1
                    summary["total"] = int(summary.get("total", 0) or 0) + 1
                    changed_paths.append(str(target))
                else:
                    summary["skipped"] = int(summary.get("skipped", 0) or 0) + 1
            except Exception as exc:
                summary["failed"] = int(summary.get("failed", 0) or 0) + 1
                errors.append(
                    f"映射 {info['id']} 补全 {cloud_path} 失败: {type(exc).__name__}: {exc}"
                )
        return recreated

    def sync_incremental(
        self,
        mappings: Optional[Iterable[Any]] = None,
        *,
        mapping_ids: Optional[Iterable[str]] = None,
        account_ids: Optional[Iterable[str]] = None,
        dry_run: bool = False,
        force: bool = False,
        run_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """基于持久化游标执行增量同步并推进游标、触发局部刷新。"""
        started = time.monotonic()
        summary = self._new_summary("incremental", run_id)
        errors: list[str] = summary["errors"]
        try:
            info_list = self._select_mappings(mapping_ids, account_ids, mappings)
            self.logger.info(
                "PanHub STRM 同步开始: mode=incremental run_id=%s mappings=%d dry_run=%s",
                summary.get("run_id"),
                len(info_list),
                bool(dry_run),
            )
            self._append_base_url_warnings(info_list, summary)
            groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for info in info_list:
                groups.setdefault((info["provider"], info["account_id"]), []).append(info)
            for (provider_id, account_id), group_infos in groups.items():
                try:
                    provider_obj, session = self._get_provider_and_session(provider_id, account_id)
                except Exception as exc:
                    errors.append(f"驱动不可用 {provider_id}/{account_id}: {exc}")
                    continue
                list_changes = getattr(provider_obj, "list_changes", None)
                if not callable(list_changes):
                    errors.append(f"驱动不支持增量变更: {provider_id}/{account_id}")
                    summary["skipped"] += 1
                    continue
                cursor = self.store.get_sync_cursor(provider_id, account_id)
                since: Optional[int] = self._cursor_watermark(cursor)
                original_since: Optional[int] = since
                persisted_cursor = str(cursor) if cursor is not None else None
                seen_fps: list[str] = self._load_seen_event_fingerprints(provider_id, account_id)
                seen_set = set(seen_fps)
                events_consumed_ok = True
                poll_had_events = False
                pages = 0
                while True:
                    pages += 1
                    if pages > 100:
                        errors.append(f"增量分页过多，已中止 {provider_id}/{account_id}")
                        events_consumed_ok = False
                        break
                    try:
                        try:
                            page = list_changes(session, since=original_since, cursor=cursor)
                        except TypeError:
                            try:
                                page = list_changes(session, cursor=cursor)
                            except TypeError:
                                page = list_changes(session)
                    except NotImplementedError:
                        errors.append(f"驱动未实现增量变更: {provider_id}/{account_id}")
                        events_consumed_ok = False
                        break
                    except Exception as exc:
                        errors.append(f"list_changes 失败 {provider_id}/{account_id}: {type(exc).__name__}: {exc}")
                        events_consumed_ok = False
                        break
                    events = list(_get(page, "items", page if isinstance(page, list) else []) or [])
                    if events:
                        poll_had_events = True
                    for ev in events:
                        fingerprint = self._event_fingerprint(provider_id, account_id, ev)
                        if fingerprint in seen_set:
                            # 同秒边界重放/重复事件按事件 ID 或字段指纹跳过，不重复计入统计
                            continue
                        try:
                            self.apply_event(
                                provider_id,
                                account_id,
                                ev,
                                session=session,
                                provider_obj=provider_obj,
                                mappings=group_infos,
                                dry_run=dry_run,
                                summary=summary,
                                notify=False,
                            )
                            seen_set.add(fingerprint)
                            seen_fps.append(fingerprint)
                        except Exception as exc:
                            summary["failed"] += 1
                            errors.append(f"处理事件失败: {type(exc).__name__}: {exc}")
                    next_cursor = _get(page, "next_cursor", None) if not isinstance(page, list) else None
                    has_more = bool(_get(page, "has_more", False)) if not isinstance(page, list) else False
                    latest_time = _get(page, "latest_time", None) if not isinstance(page, list) else None
                    if latest_time is not None:
                        try:
                            latest_int = int(latest_time)
                        except (TypeError, ValueError):
                            latest_int = None
                        if latest_int is not None:
                            since = latest_int if since is None else max(int(since), latest_int)
                    if has_more:
                        if next_cursor is not None and str(next_cursor) != str(cursor):
                            cursor = str(next_cursor)
                        if next_cursor is None:
                            break
                        continue
                    # 全部页完成：收尾游标，同秒边界已处理事件后推进到下一整数秒
                    candidate = next_cursor
                    if candidate is None and since is not None:
                        candidate = str(since)
                    final_cursor = self._finalize_incremental_cursor(
                        candidate,
                        original_watermark=original_since,
                        latest_watermark=since,
                        had_events=poll_had_events,
                    )
                    if final_cursor is not None:
                        cursor = final_cursor
                        if not dry_run and final_cursor != persisted_cursor:
                            try:
                                self.store.set_sync_cursor(provider_id, account_id, final_cursor)
                            except Exception:
                                pass
                            persisted_cursor = final_cursor
                    break
                if not dry_run and seen_fps:
                    self._save_seen_event_fingerprints(provider_id, account_id, seen_fps)
                # 关键顺序：先消费完云盘行为事件（含删除/移动），再核对 active 索引补全本地缺失 STRM
                if events_consumed_ok:
                    for info in group_infos:
                        try:
                            self._reconcile_missing_strm_for_mapping(
                                info,
                                provider_obj,
                                session,
                                summary,
                                dry_run=dry_run,
                            )
                        except Exception as exc:
                            errors.append(
                                f"映射 {info['id']} 补全本地缺失 STRM 失败: {type(exc).__name__}: {exc}"
                            )
            self._finalize_summary(summary, started)
            if not dry_run and summary["changed_paths"]:
                self._notify_refresh(summary["changed_paths"])
            return summary
        except Exception as exc:  # pragma: no cover - 最终安全兜底
            return self._finalize_summary(summary, started, error=f"增量同步异常: {type(exc).__name__}: {exc}")

    def status(self) -> dict[str, Any]:
        """返回最近一次同步摘要状态。"""
        return {
            "last_result": dict(self._last_result) if self._last_result else None,
            "last_sync_at": self._last_result.get("finished_at") if self._last_result else None,
        }


__all__ = ["StrmSyncService"]
