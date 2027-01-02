# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub Phase 2 转存编排服务。

职责：
- 解析分享链接并选择多网盘账号（保留 ``provider`` + ``account_id`` 扩展性，不写死 115）；
- 解析/校验目标目录（拒绝路径穿越），按配置或请求创建安全子目录；
- 按 ``conflict_policy`` 做同分享同目标去重（``skip`` 时记录 ``skipped/duplicate``）；
- 调用 ``CloudProvider.transfer()``，落库 ``transfer_history`` 并回写订阅命中；
- 可选触发宿主通知与增量 STRM 同步回调（仅触发 STRM 同步，不做硬链接/重命名/刮削）。
"""
from __future__ import annotations

import hashlib
import inspect
import re
import threading
import time
from typing import Any, Callable, Optional

from ..core.provider import (
    ProviderAuthError,
    ProviderError,
    ProviderNotSupportedError,
    ProviderRiskControlError,
)
from ..core.models import TransferRequest, TransferResult
from ..search.link_parser import (
    SUPPORTED_RESOURCE_TYPES,
    append_share_password,
    normalize_dedupe_key,
    parse_share_link,
    provider_from_resource_type,
)

try:  # 相对导入（作为插件包加载）
    from ..core.logging import logger
except ImportError:  # pragma: no cover - 兼容插件目录直接加入 sys.path
    from core.logging import logger


_TRANSFER_CFG_DEFAULT = {
    "enabled": True,
    "default_account_id": "",
    "default_target_path": "/",
    "movie_target_path": "",
    "tv_target_path": "",
    "default_target_cid": "",
    "movie_target_cid": "",
    "tv_target_cid": "",
    "create_subdir": False,
    "conflict_policy": "skip",
    "skip_existing": True,
    "auto_strm_sync": True,
    "max_concurrent": 2,
    "timeout_seconds": 120,
    "notify": True,
}
_ILLEGAL_SUBDIR_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]+')


class TransferServiceError(RuntimeError):
    """转存业务错误，携带契约错误码（4201..4207 / 4404）。"""

    def __init__(self, message: str, code: int = 4206) -> None:
        super().__init__(str(message))
        self.message = str(message)
        self.code = int(code)


def _safe_log_fragment(value: Any, *, limit: int = 120) -> str:
    """脱敏并截断日志片段，避免泄露凭据与换行注入。"""
    text = str(value if value is not None else "")
    text = re.sub(
        r"(?i)(cookie|token|password|passwd|pwd|receive_code|sign_secret|api_key)\s*[=:]\s*[^\s&;]+",
        r"\1=***",
        text,
    )
    text = re.sub(r"[\r\n\t]+", " ", text).strip()
    if not text:
        return "-"
    if len(text) > limit:
        return text[:limit] + "..."
    return text


def _now() -> int:
    return int(time.time())


def _section(config: Any, name: str) -> dict[str, Any]:
    if config is None:
        return {}
    if isinstance(config, dict):
        sec = config.get(name)
    else:
        sec = getattr(config, name, None)
    if sec is None:
        return {}
    if isinstance(sec, dict):
        return dict(sec)
    dump = getattr(sec, "model_dump", None)
    if callable(dump):
        try:
            return dict(dump())
        except Exception:
            pass
    if hasattr(sec, "__dict__"):
        return {k: v for k, v in vars(sec).items() if not k.startswith("_")}
    return {}


def _cfg(config: Any, section: str, key: str, default: Any = None) -> Any:
    data = _section(config, section)
    value = data.get(key, default)
    return default if value is None else value


def _obj_field(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        for name in names:
            if name in obj and obj[name] is not None:
                return obj[name]
        return default
    for name in names:
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                return value
    return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _sanitize_subdir(name: str) -> str:
    raw = str(name or "")
    if _has_control_chars(raw):
        raw = "".join(" " if (ord(ch) < 32 or ord(ch) == 127) else ch for ch in raw)
    text = raw.strip()
    if not text:
        return ""
    text = _ILLEGAL_SUBDIR_RE.sub(" ", text).replace("..", " ")
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text or text in {".", ".."} or _has_control_chars(text):
        return ""
    return text[:120]


def validate_target_path(path: Any) -> str:
    """校验远端目标路径，拒绝相对路径、``..`` 穿越、控制字符与反斜杠。"""
    raw_input = str(path or "")
    if not raw_input:
        return "/"
    if _has_control_chars(raw_input):
        raise TransferServiceError(f"目标路径非法（不允许控制字符）: {raw_input!r}", 4207)
    raw = raw_input.strip()
    if not raw:
        return "/"
    if not raw.startswith("/"):
        raise TransferServiceError(f"目标路径必须以 / 开头: {raw}", 4207)
    if "\\" in raw or ".." in raw:
        raise TransferServiceError(f"目标路径非法（不允许路径穿越）: {raw}", 4207)
    segments = [seg for seg in raw.split("/") if seg]
    if any(seg in {".", ".."} for seg in segments):
        raise TransferServiceError(f"目标路径非法: {raw}", 4207)
    return "/" + "/".join(segments)


class TransferService:
    """转存编排服务（独立于 115 协议细节，可对接任意实现 transfer 的驱动）。"""

    def __init__(
        self,
        config: Any,
        store: Any,
        registry: Any,
        *,
        session_resolver: Callable[[str, str], Any],
        accounts_provider: Callable[[], list[Any]],
        notification: Optional[Callable[[str, str, str], None]] = None,
        on_transfer_success: Optional[Callable[[str, str, str], None]] = None,
    ) -> None:
        self.config = config
        self.store = store
        self.registry = registry
        self.session_resolver = session_resolver
        self.accounts_provider = accounts_provider
        self.notification = notification
        self.on_transfer_success = on_transfer_success
        self._semaphore_lock = threading.Lock()
        self._semaphore: Optional[threading.Semaphore] = None
        self._semaphore_limit = 0
        try:
            self.store.ensure_initialized()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 配置与账号/驱动解析
    # ------------------------------------------------------------------
    @property
    def transfer_config(self) -> dict[str, Any]:
        merged = dict(_TRANSFER_CFG_DEFAULT)
        merged.update(_section(self.config, "transfer"))
        return merged

    def _ensure_transfer_enabled(self) -> None:
        if not bool(self.transfer_config.get("enabled", True)):
            raise TransferServiceError("转存功能已禁用", 4205)

    def _get_semaphore(self) -> threading.Semaphore:
        raw_limit = self.transfer_config.get("max_concurrent", 2)
        try:
            limit = int(raw_limit if raw_limit not in (None, "") else 2)
        except (TypeError, ValueError):
            limit = 2
        limit = max(1, limit)
        with self._semaphore_lock:
            if self._semaphore is None or self._semaphore_limit != limit:
                self._semaphore = threading.Semaphore(limit)
                self._semaphore_limit = limit
            return self._semaphore

    def _transfer_timeout(self) -> float:
        raw_timeout = self.transfer_config.get("timeout_seconds", 120)
        try:
            timeout = float(raw_timeout if raw_timeout not in (None, "") else 120)
        except (TypeError, ValueError):
            timeout = 120.0
        return timeout if timeout > 0 else 120.0

    def _call_with_timeout(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        timeout = self._transfer_timeout()
        holder: dict[str, Any] = {}

        def _runner() -> None:
            try:
                holder["result"] = fn(*args, **kwargs)
            except BaseException as exc:  # noqa: BLE001 - 透传上游异常
                holder["error"] = exc

        thread = threading.Thread(target=_runner, daemon=True)
        thread.start()
        thread.join(timeout)
        if thread.is_alive():
            raise TransferServiceError(f"转存超时（超过 {timeout:g} 秒）", 4206)
        if "error" in holder:
            raise holder["error"]
        return holder.get("result")

    def _notify(self, title: str, text: str) -> None:
        if self.notification is None:
            return
        if not bool(_cfg(self.config, "notify", "enabled", True)):
            return
        if not bool(self.transfer_config.get("notify", True)):
            return
        mtype = str(_cfg(self.config, "notify", "mtype", "Plugin") or "Plugin")
        try:
            fn = self.notification
            try:
                params = list(inspect.signature(fn).parameters.values())
                first_name = params[0].name if params else ""
            except (TypeError, ValueError):
                first_name = ""
            if first_name in {"mtype", "type", "msg_type"}:
                fn(mtype, title, text)  # type: ignore[misc]
            else:
                fn(title, text, mtype)  # type: ignore[misc]
        except Exception:
            logger.warning("PanHub 转存通知发送失败", exc_info=True)

    def _accounts(self) -> list[dict[str, Any]]:
        try:
            raw = self.accounts_provider() or []
        except Exception:
            logger.warning("读取账号列表失败", exc_info=True)
            raw = []
        result: list[dict[str, Any]] = []
        for acc in raw:
            acc_id = str(_obj_field(acc, "id", "account_id", default="") or "").strip()
            if not acc_id:
                continue
            provider = str(_obj_field(acc, "provider", default="p115") or "p115").strip().lower()
            enabled = bool(_obj_field(acc, "enabled", default=True))
            name = str(_obj_field(acc, "name", default=acc_id) or acc_id)
            result.append({
                "id": acc_id,
                "name": name,
                "provider": provider,
                "enabled": enabled,
                "_raw": acc,
            })
        return result

    def _get_provider(self, provider: str, account_id: str) -> Any:
        registry = self.registry
        if registry is None:
            raise TransferServiceError(f"驱动注册表不可用: {provider}", 4205)
        try:
            get_instance = getattr(registry, "get_instance", None) or getattr(registry, "get_runtime", None)
            if callable(get_instance):
                return get_instance(provider, account_id)
            getter = getattr(registry, "get", None)
            if callable(getter):
                cls = getter(provider)
                if cls is None:
                    raise KeyError(provider)
                try:
                    return cls(account_id=account_id)
                except TypeError:
                    return cls()
        except TransferServiceError:
            raise
        except Exception as exc:
            raise TransferServiceError(f"不支持的网盘驱动 {provider}: {exc}", 4205) from exc
        raise TransferServiceError(f"不支持的网盘驱动 {provider}", 4205)

    @staticmethod
    def _provider_supports_transfer(provider_obj: Any) -> bool:
        try:
            caps = provider_obj.capabilities()
        except Exception:
            return False
        if caps is None:
            return False
        if isinstance(caps, dict):
            return bool(caps.get("transfer"))
        return bool(getattr(caps, "transfer", False))

    def _select_account(self, account_id: Optional[str] = None, *, provider_hint: str = "") -> dict[str, Any]:
        accounts = self._accounts()
        if not accounts:
            raise TransferServiceError("未配置可用转存账号", 4203)
        explicit = str(account_id or "").strip()
        if explicit:
            for acc in accounts:
                if acc["id"] != explicit:
                    continue
                if not acc["enabled"]:
                    raise TransferServiceError(f"账号未启用: {explicit}", 4203)
                if provider_hint and acc["provider"] != provider_hint:
                    raise TransferServiceError(
                        f"账号 {explicit} 的网盘类型({acc['provider']})与分享链接({provider_hint})不匹配",
                        4201,
                    )
                provider_obj = self._get_provider(acc["provider"], acc["id"])
                if not self._provider_supports_transfer(provider_obj):
                    raise TransferServiceError(f"驱动不支持转存: {acc['provider']}", 4205)
                return acc
            raise TransferServiceError(f"账号不存在: {explicit}", 4203)

        default_id = str(self.transfer_config.get("default_account_id") or "").strip()
        if default_id:
            for acc in accounts:
                if acc["id"] == default_id and acc["enabled"]:
                    if provider_hint and acc["provider"] != provider_hint:
                        break
                    try:
                        provider_obj = self._get_provider(acc["provider"], acc["id"])
                    except TransferServiceError:
                        break
                    if self._provider_supports_transfer(provider_obj):
                        return acc
                    break
            if provider_hint:
                raise TransferServiceError(f"默认账号不可用或不支持该网盘类型: {default_id}", 4203)
            raise TransferServiceError(f"默认账号不存在或未启用: {default_id}", 4203)

        candidates = [acc for acc in accounts if acc["enabled"]]
        if provider_hint:
            candidates.sort(key=lambda a: 0 if a["provider"] == provider_hint else 1)
        for acc in candidates:
            if provider_hint and acc["provider"] != provider_hint:
                continue
            try:
                provider_obj = self._get_provider(acc["provider"], acc["id"])
            except TransferServiceError:
                continue
            if self._provider_supports_transfer(provider_obj):
                return acc
        if provider_hint:
            raise TransferServiceError("没有支持该网盘类型且已启用的转存账号", 4203)
        raise TransferServiceError("没有已启用且支持转存的账号", 4203)

    def _resolve_session(self, provider: str, account_id: str) -> Any:
        try:
            return self.session_resolver(provider, account_id)
        except TransferServiceError:
            raise
        except Exception as exc:
            raise TransferServiceError(f"账号 {account_id} 会话不可用: {exc}", 4203) from exc

    # ------------------------------------------------------------------
    # 选项 / 预览
    # ------------------------------------------------------------------
    def options(self) -> dict[str, Any]:
        accounts_out: list[dict[str, Any]] = []
        for acc in self._accounts():
            if not acc["enabled"]:
                continue
            transfer_capable = False
            try:
                provider_obj = self._get_provider(acc["provider"], acc["id"])
                transfer_capable = self._provider_supports_transfer(provider_obj)
            except Exception:
                transfer_capable = False
            accounts_out.append({
                "id": acc["id"],
                "name": acc["name"],
                "provider": acc["provider"],
                "enabled": True,
                "transfer": transfer_capable,
            })
        cfg = self.transfer_config
        return {
            "accounts": accounts_out,
            "default_account_id": str(cfg.get("default_account_id") or ""),
            "default_target_path": str(cfg.get("default_target_path") or "/"),
            "movie_target_path": str(cfg.get("movie_target_path") or ""),
            "tv_target_path": str(cfg.get("tv_target_path") or ""),
            "default_target_cid": str(cfg.get("default_target_cid") or ""),
            "movie_target_cid": str(cfg.get("movie_target_cid") or ""),
            "tv_target_cid": str(cfg.get("tv_target_cid") or ""),
            "create_subdir": bool(cfg.get("create_subdir", False)),
            "conflict_policy": str(cfg.get("conflict_policy") or "skip"),
            "auto_strm_sync": bool(cfg.get("auto_strm_sync", True)),
        }

    @staticmethod
    def _parse_link(url: str, password: str = "") -> Any:
        parsed = parse_share_link(str(url or "").strip(), "")
        if not parsed.valid:
            raise TransferServiceError(parsed.message or "分享链接无效", 4201)
        if parsed.resource_type not in SUPPORTED_RESOURCE_TYPES:
            raise TransferServiceError(f"不支持的网盘类型: {parsed.resource_type}", 4201)
        pwd = str(password or "").strip() or parsed.password
        if pwd and pwd != parsed.password:
            parsed.password = pwd
            parsed.share_url = append_share_password(parsed.resource_type, parsed.url, pwd)
        return parsed

    def preview(self, url: str, password: str = "", account_id: Optional[str] = None) -> dict[str, Any]:
        self._ensure_transfer_enabled()
        parsed = self._parse_link(url, password)
        provider_id = provider_from_resource_type(parsed.resource_type) or "p115"
        account = self._select_account(account_id, provider_hint=provider_id)
        provider_obj = self._get_provider(account["provider"], account["id"])
        session = self._resolve_session(account["provider"], account["id"])
        preview_fn = getattr(provider_obj, "preview_share", None)
        if not callable(preview_fn):
            raise TransferServiceError(
                f"驱动 {account['provider']} 不支持分享预览", 4205
            )
        try:
            with self._get_semaphore():
                snapshot = self._call_with_timeout(
                    preview_fn, session, parsed.share_url, parsed.password
                )
        except Exception as exc:
            raise self._map_provider_error(exc, default_code=4202) from exc
        files_raw = _obj_field(snapshot, "files", default=[]) or []
        files: list[dict[str, Any]] = []
        total_size = _safe_int(_obj_field(snapshot, "total_size", default=0), 0)
        for item in files_raw:
            fid = str(_obj_field(item, "file_id", "id", default="") or "")
            name = str(_obj_field(item, "name", "file_name", default="") or "")
            is_dir = bool(_obj_field(item, "is_dir", default=False))
            size = _safe_int(
                _obj_field(item, "size_bytes", "size", "file_size", default=0), 0
            )
            files.append({"file_id": fid, "name": name, "is_dir": is_dir, "size_bytes": size})
        if total_size <= 0 and files:
            total_size = sum(int(f["size_bytes"] or 0) for f in files)
        return {
            "share_code": str(_obj_field(snapshot, "share_code", default=parsed.share_code) or parsed.share_code),
            "title": str(_obj_field(snapshot, "title", default="") or ""),
            "total_size": total_size,
            "files": files,
        }

    # ------------------------------------------------------------------
    # 分享快照 / 目标目录视频扫描（订阅追更判定使用）
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_snapshot_files(snapshot: Any) -> list[dict[str, Any]]:
        files_raw = _obj_field(snapshot, "files", default=[]) or []
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in files_raw:
            fid = str(_obj_field(item, "file_id", "id", default="") or "")
            name = str(_obj_field(item, "name", "file_name", default="") or "")
            is_dir = bool(_obj_field(item, "is_dir", default=False))
            size = _safe_int(
                _obj_field(item, "size_bytes", "size", "file_size", default=0), 0
            )
            key = fid or name
            if not key or key in seen:
                continue
            seen.add(key)
            out.append({
                "file_id": fid,
                "name": name,
                "is_dir": is_dir,
                "size_bytes": size,
            })
        return out

    def _call_preview(
        self,
        provider_obj: Any,
        session: Any,
        parsed: Any,
        *,
        cid: str = "",
    ) -> Any:
        preview_fn = getattr(provider_obj, "preview_share", None)
        if not callable(preview_fn):
            raise TransferServiceError(f"驱动不支持分享预览: {getattr(provider_obj, 'provider_id', '-')}", 4205)
        with self._get_semaphore():
            if cid:
                try:
                    return self._call_with_timeout(
                        preview_fn, session, parsed.share_url, parsed.password, cid=cid,
                    )
                except TypeError:
                    return self._call_with_timeout(
                        preview_fn, session, parsed.share_url, parsed.password,
                    )
            return self._call_with_timeout(
                preview_fn, session, parsed.share_url, parsed.password,
            )

    def _collect_share_files(
        self,
        provider_obj: Any,
        session: Any,
        parsed: Any,
        *,
        recursive: bool = True,
        max_depth: int = 2,
    ) -> dict[str, Any]:
        """通过分享快照接口列出分享内文件（必要时递归子目录，不重复选账号）。"""
        first = self._call_preview(provider_obj, session, parsed)
        root_files = self._normalize_snapshot_files(first)
        all_files: list[dict[str, Any]] = []
        seen: set[str] = set()

        def add_entries(entries: list[dict[str, Any]], path: str = "") -> None:
            for entry in entries:
                key = entry.get("file_id") or entry.get("name") or ""
                if not key or key in seen:
                    continue
                seen.add(key)
                copied = dict(entry)
                if path:
                    copied["path"] = f"{path.rstrip('/')}/{entry.get('name') or ''}".strip("/")
                else:
                    copied["path"] = entry.get("name") or ""
                all_files.append(copied)

        add_entries(root_files, "")
        if recursive and max_depth > 0:
            pending: list[tuple[str, int, str]] = [
                (str(item.get("file_id") or ""), 1, str(item.get("name") or ""))
                for item in root_files
                if item.get("is_dir") and item.get("file_id")
            ]
            visited_dirs: set[str] = set()
            while pending:
                dir_id, depth, dir_path = pending.pop(0)
                if not dir_id or dir_id in visited_dirs or depth > max_depth:
                    continue
                visited_dirs.add(dir_id)
                try:
                    sub_snapshot = self._call_preview(
                        provider_obj, session, parsed, cid=dir_id,
                    )
                except Exception as exc:
                    logger.warning(
                        "PanHub 分享快照子目录展开失败（忽略继续）: share_code=%s cid=%s error=%s",
                        parsed.share_code, dir_id, _safe_log_fragment(exc),
                    )
                    continue
                entries = self._normalize_snapshot_files(sub_snapshot)
                add_entries(entries, dir_path)
                for entry in entries:
                    if entry.get("is_dir") and entry.get("file_id"):
                        pending.append((
                            str(entry.get("file_id")),
                            depth + 1,
                            f"{dir_path}/{entry.get('name') or ''}".strip("/"),
                        ))
        return {
            "share_code": str(_obj_field(first, "share_code", default=parsed.share_code) or parsed.share_code),
            "title": str(_obj_field(first, "title", default="") or ""),
            "total_size": _safe_int(_obj_field(first, "total_size", default=0), 0),
            "files": all_files,
        }

    def list_share_files(
        self,
        url: str,
        password: str = "",
        account_id: Optional[str] = None,
        *,
        recursive: bool = True,
        max_depth: int = 2,
    ) -> dict[str, Any]:
        """通过分享快照接口列出分享内文件（必要时递归子目录）。"""
        self._ensure_transfer_enabled()
        parsed = self._parse_link(url, password)
        provider_id = provider_from_resource_type(parsed.resource_type) or "p115"
        account = self._select_account(account_id, provider_hint=provider_id)
        provider_obj = self._get_provider(account["provider"], account["id"])
        session = self._resolve_session(account["provider"], account["id"])
        return self._collect_share_files(
            provider_obj, session, parsed, recursive=recursive, max_depth=max_depth,
        )

    @staticmethod
    def _classify_share_iso(entries: list[dict[str, Any]]) -> dict[str, Any]:
        """区分分享文件列表中的 ISO 资源与正常可播放视频文件。"""
        from ..search.matching import is_iso_filename, is_iso_resource, is_video_filename

        iso_entries: list[dict[str, Any]] = []
        video_entries: list[dict[str, Any]] = []
        for entry in entries or ():
            if bool(entry.get("is_dir")):
                continue
            name = str(entry.get("name") or "")
            if not name:
                continue
            if is_iso_filename(name) or is_iso_resource(name):
                iso_entries.append(entry)
            elif is_video_filename(name):
                video_entries.append(entry)
        has_iso = bool(iso_entries)
        return {
            "has_iso": has_iso,
            "all_iso": bool(has_iso and not video_entries),
            "mixed": bool(has_iso and video_entries),
            "iso_entries": iso_entries,
            "video_entries": video_entries,
        }

    def _skip_iso_result(
        self,
        data: dict[str, Any],
        parsed: Any,
        account: dict[str, Any],
        *,
        resource_type: str,
        provider: str,
        share_url: str,
        password: str,
        effective_path: str,
        dedupe_key: str,
        iso_count: int,
        total_count: int,
    ) -> dict[str, Any]:
        """记录并跳过仅包含 ISO 资源的分享转存。"""
        now = _now()
        record = self._new_record(
            data, parsed, account,
            resource_type=resource_type, provider=provider, share_url=share_url,
            password=password, effective_path=effective_path, status="skipped",
            dedupe_key=dedupe_key, duplicate=False, started_at=now, finished_at=now,
        )
        record["error_message"] = "跳过 ISO 格式资源：分享内仅包含 .iso 文件"
        record_id = self.store.insert_transfer_history(record)
        if data.get("hit_id"):
            self.store.update_subscription_hit(
                str(data["hit_id"]), status="skipped", transfer_id=record_id
            )
        saved = self.store.get_transfer_history(record_id) or {**record, "id": record_id}
        logger.info(
            "[PanHub] 跳过 ISO 格式资源: title=%s share_code=%s iso_files=%d media_files=%d",
            _safe_log_fragment(data.get("title") or "-"),
            _safe_log_fragment(parsed.share_code if parsed is not None else "-"),
            iso_count,
            total_count,
        )
        return {
            "record": saved,
            "duplicate": False,
            "skipped": True,
            "iso_skipped": True,
        }

    @staticmethod
    def _coerce_dir_items(page: Any) -> tuple[list[Any], Optional[str]]:
        if isinstance(page, dict):
            items = page.get("items") or page.get("files") or []
            cursor = page.get("next_cursor")
        else:
            items = getattr(page, "items", None) or []
            cursor = getattr(page, "next_cursor", None)
        if isinstance(items, dict):
            items = items.get("items") or items.get("files") or []
        return list(items or []), (str(cursor) if cursor not in (None, "") else None)

    def _list_provider_dir(
        self, provider_obj: Any, session: Any, dir_id: str, *, limit: int = 200
    ) -> list[Any]:
        list_dir = getattr(provider_obj, "list_dir", None)
        if not callable(list_dir):
            return []
        items: list[Any] = []
        cursor: Optional[str] = None
        seen_cursors: set[str] = set()
        for _ in range(200):
            try:
                page = list_dir(session, str(dir_id), cursor=cursor, limit=limit)
            except TypeError:
                page = list_dir(session, str(dir_id))
            batch, next_cursor = self._coerce_dir_items(page)
            items.extend(batch)
            if not next_cursor or next_cursor == cursor or next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        return items

    @staticmethod
    def _entry_field(item: Any, *names: str, default: Any = None) -> Any:
        if isinstance(item, dict):
            for name in names:
                if item.get(name) is not None:
                    return item.get(name)
            return default
        for name in names:
            value = getattr(item, name, None)
            if value is not None:
                return value
        return default

    def _resolve_provider_dir_id(
        self, provider_obj: Any, session: Any, target_path: str
    ) -> str:
        path = validate_target_path(target_path or "/")
        if path == "/":
            return "0"
        find_by_path = getattr(provider_obj, "find_by_path", None)
        if callable(find_by_path):
            try:
                found = find_by_path(session, path)
            except Exception:
                found = None
            if found is not None:
                if isinstance(found, str):
                    return found
                found_id = self._entry_field(found, "file_id", "id", "cid", default="")
                is_dir = self._entry_field(found, "is_dir", default=True)
                if found_id not in (None, "") and bool(is_dir):
                    return str(found_id)
        # 回退：从根目录按路径逐级匹配
        current_id = "0"
        for segment in [seg for seg in path.split("/") if seg]:
            matched = None
            for item in self._list_provider_dir(provider_obj, session, current_id):
                name = str(self._entry_field(item, "name", "file_name", default="") or "")
                is_dir = bool(self._entry_field(item, "is_dir", default=False))
                if is_dir and name == segment:
                    matched = item
                    break
            if matched is None:
                raise TransferServiceError(f"目标目录不存在: {path}", 4204)
            matched_id = self._entry_field(matched, "file_id", "id", "cid", default="")
            if matched_id in (None, ""):
                raise TransferServiceError(f"目标目录缺少 ID: {path}", 4204)
            current_id = str(matched_id)
        return current_id

    def list_remote_video_files(
        self,
        *,
        provider: str = "p115",
        account_id: Optional[str] = None,
        target_path: str = "/",
        media_type: str = "tv",
        title: str = "",
        original_title: str = "",
        season: Optional[int] = None,
        max_depth: int = 4,
    ) -> list[dict[str, Any]]:
        """递归列出订阅目标目录（及片名/季子目录）下的实际视频文件。"""
        from ..search.matching import is_video_filename, normalize_title

        provider_hint = str(provider or "p115").strip().lower() or "p115"
        try:
            account = self._select_account(account_id, provider_hint=provider_hint)
        except TransferServiceError:
            accounts = [a for a in self._accounts() if a.get("enabled")]
            if provider_hint:
                accounts = [a for a in accounts if a.get("provider") == provider_hint] or accounts
            if account_id:
                matched = [a for a in accounts if a.get("id") == str(account_id)]
                accounts = matched or accounts
            if not accounts:
                raise
            account = accounts[0]
        provider_obj = self._get_provider(account["provider"], account["id"])
        session = self._resolve_session(account["provider"], account["id"])
        base_path = validate_target_path(target_path or "/")
        if not str(target_path or "").strip():
            cfg = self.transfer_config
            if str(media_type or "").lower() == "tv":
                base_path = validate_target_path(
                    str(cfg.get("tv_target_path") or "").strip()
                    or str(cfg.get("default_target_path") or "/")
                )
            elif str(media_type or "").lower() == "movie":
                base_path = validate_target_path(
                    str(cfg.get("movie_target_path") or "").strip()
                    or str(cfg.get("default_target_path") or "/")
                )
            else:
                base_path = validate_target_path(str(cfg.get("default_target_path") or "/"))
        base_id = self._resolve_provider_dir_id(provider_obj, session, base_path)
        title_keys = [
            key for key in (
                normalize_title(title), normalize_title(original_title),
            ) if key
        ]
        base_segments = [seg for seg in base_path.split("/") if seg]
        base_relevant = bool(
            title_keys and base_segments
            and any(key in normalize_title(base_segments[-1]) for key in title_keys)
        )
        results: list[dict[str, Any]] = []
        seen_files: set[str] = set()

        def add_file(item: Any, parent_path: str) -> None:
            name = str(self._entry_field(item, "name", "file_name", default="") or "")
            if not name or not is_video_filename(name):
                return
            fid = str(self._entry_field(item, "file_id", "id", "cid", default="") or "")
            key = fid or f"{parent_path}/{name}"
            if key in seen_files:
                return
            seen_files.add(key)
            results.append({
                "file_id": fid,
                "name": name,
                "is_dir": False,
                "size_bytes": _safe_int(
                    self._entry_field(item, "size", "size_bytes", "file_size", default=0), 0
                ),
                "path": f"{parent_path.rstrip('/')}/{name}" if parent_path else name,
            })

        def dir_relevant(name: str) -> bool:
            child_norm = normalize_title(name)
            if any(key in child_norm or (child_norm and child_norm in key) for key in title_keys):
                return True
            if title_keys and season not in (None, "", 0):
                try:
                    s = int(season)
                except (TypeError, ValueError):
                    s = 0
                if s and re.search(
                    rf"(?:S0?{s}(?!\d)|Season[\s._-]*0?{s}(?!\d)|第\s*0?{s}\s*季)",
                    name, re.IGNORECASE,
                ):
                    return True
            return False

        def scan(dir_id: str, dir_path: str, depth: int, inherited: bool) -> None:
            if depth > max_depth:
                return
            entries = self._list_provider_dir(provider_obj, session, dir_id)
            root_filter = bool(not inherited and depth == 0 and title_keys and not base_relevant)
            has_matching_child = False
            if root_filter:
                for item in entries:
                    if not bool(self._entry_field(item, "is_dir", default=False)):
                        continue
                    name = str(self._entry_field(item, "name", "file_name", default="") or "")
                    if dir_relevant(name):
                        has_matching_child = True
                        break
            for item in entries:
                is_dir = bool(self._entry_field(item, "is_dir", default=False))
                name = str(self._entry_field(item, "name", "file_name", default="") or "")
                if not is_dir:
                    if root_filter and has_matching_child:
                        name_norm = normalize_title(name)
                        if not any(key in name_norm for key in title_keys):
                            continue
                    add_file(item, dir_path)
                    continue
                child_path = f"{dir_path.rstrip('/')}/{name}" if dir_path else name
                if inherited or base_relevant or dir_relevant(name):
                    child_id = self._entry_field(item, "file_id", "id", "cid", default="")
                    if child_id not in (None, ""):
                        scan(str(child_id), child_path, depth + 1, True)

        scan(base_id, "", 0, base_relevant)
        return results

    # ------------------------------------------------------------------
    # 目标目录解析
    # ------------------------------------------------------------------
    def _resolve_target_cid(self, payload: dict[str, Any]) -> Optional[str]:
        """解析前端目录选择器写入或配置的目标目录 CID。"""
        explicit = payload.get("target_dir_id")
        if explicit not in (None, ""):
            return str(explicit)
        cfg = self.transfer_config
        media_type = str(payload.get("media_type") or "").strip().lower()
        if media_type == "movie":
            chosen = str(cfg.get("movie_target_cid") or "").strip() or str(cfg.get("default_target_cid") or "").strip()
        elif media_type == "tv":
            chosen = str(cfg.get("tv_target_cid") or "").strip() or str(cfg.get("default_target_cid") or "").strip()
        else:
            chosen = str(cfg.get("default_target_cid") or "").strip()
        return chosen or None

    def _resolve_target_path(self, payload: dict[str, Any]) -> tuple[str, str]:
        """返回 ``(base_path, effective_path)``；effective 含可选子目录。"""
        cfg = self.transfer_config
        raw_path = payload.get("target_path")
        if raw_path not in (None, ""):
            base_path = validate_target_path(raw_path)
        else:
            media_type = str(payload.get("media_type") or "").strip().lower()
            if media_type == "movie":
                chosen = str(cfg.get("movie_target_path") or "").strip() or str(
                    cfg.get("default_target_path") or "/"
                )
            elif media_type == "tv":
                chosen = str(cfg.get("tv_target_path") or "").strip() or str(
                    cfg.get("default_target_path") or "/"
                )
            else:
                chosen = str(cfg.get("default_target_path") or "/")
            base_path = validate_target_path(chosen or "/")

        create_subdir = payload.get("create_subdir")
        if create_subdir is None:
            create_subdir = bool(cfg.get("create_subdir", False))
        effective = base_path
        subdir_name = ""
        if bool(create_subdir):
            subdir_name = str(payload.get("subdir_name") or "").strip()
            if not subdir_name:
                title = str(payload.get("title") or "").strip()
                season = payload.get("season")
                if title:
                    base_name = _sanitize_subdir(title)
                    if base_name and season not in (None, "", 0, "0"):
                        try:
                            subdir_name = f"{base_name} S{int(season):02d}"
                        except (TypeError, ValueError):
                            subdir_name = base_name
                    else:
                        subdir_name = base_name
            subdir_name = _sanitize_subdir(subdir_name)
            if subdir_name:
                effective = validate_target_path(
                    f"{base_path.rstrip('/')}/{subdir_name}"
                )
        payload["_create_subdir"] = bool(create_subdir and subdir_name)
        payload["_subdir_name"] = subdir_name
        return base_path, effective

    def _build_share_url(self, payload: dict[str, Any], parsed: Any) -> Any:
        if parsed is not None:
            return parsed
        share_code = str(payload.get("share_code") or "").strip()
        if not share_code:
            raise TransferServiceError("缺少分享链接或分享码", 4201)
        resource_type = str(payload.get("resource_type") or "115").strip().lower()
        provider_id = provider_from_resource_type(resource_type)
        password = str(payload.get("password") or "").strip()
        if resource_type == "115":
            url = f"https://115.com/s/{share_code}"
            if password:
                url = f"{url}?password={password}"
            parsed = parse_share_link(url, "")
            if not parsed.valid:
                raise TransferServiceError(parsed.message or "分享链接无效", 4201)
            return parsed
        if not provider_id:
            raise TransferServiceError(f"不支持的网盘类型: {resource_type}", 4201)
        raise TransferServiceError(
            f"缺少分享链接，且无法为网盘类型 {resource_type} 构造链接", 4201
        )

    # ------------------------------------------------------------------
    # 错误映射
    # ------------------------------------------------------------------
    @staticmethod
    def _map_provider_error(exc: Exception, *, default_code: int = 4202) -> TransferServiceError:
        if isinstance(exc, TransferServiceError):
            return exc
        message = str(exc) or type(exc).__name__
        if isinstance(exc, ProviderAuthError):
            return TransferServiceError(message, 4203)
        if isinstance(exc, ProviderNotSupportedError) or isinstance(exc, NotImplementedError):
            return TransferServiceError(message or "驱动不支持转存", 4205)
        if isinstance(exc, ProviderRiskControlError):
            return TransferServiceError(message, 4202)
        if isinstance(exc, ProviderError):
            if "目录不存在" in message or "目标路径不是目录" in message:
                return TransferServiceError(message, 4204)
            if "不支持" in message:
                return TransferServiceError(message, 4205)
            if "部分" in message or "转存失败" in message or "写入" in message:
                return TransferServiceError(message, 4206)
            return TransferServiceError(message, default_code)
        return TransferServiceError(message, 4206)

    # ------------------------------------------------------------------
    # 转存执行
    # ------------------------------------------------------------------
    @staticmethod
    def _cloud_file_to_dict(item: Any) -> dict[str, Any]:
        return {
            "file_id": str(_obj_field(item, "file_id", "id", default="") or ""),
            "name": str(_obj_field(item, "name", "file_name", default="") or ""),
            "is_dir": bool(_obj_field(item, "is_dir", default=False)),
            "size": _safe_int(_obj_field(item, "size", "file_size", "size_bytes", default=0), 0),
        }

    def _new_record(self, payload: dict[str, Any], parsed: Any, account: dict[str, Any], *,
                    resource_type: str, provider: str, share_url: str, password: str,
                    effective_path: str, status: str, dedupe_key: str,
                    duplicate: bool = False, started_at: Optional[int] = None,
                    finished_at: Optional[int] = None) -> dict[str, Any]:
        now = _now()
        return {
            "resource_type": resource_type,
            "provider": provider,
            "account_id": account["id"],
            "share_url": share_url,
            "original_url": payload.get("original_url") or payload.get("url") or share_url,
            "share_code": parsed.share_code if parsed is not None else payload.get("share_code"),
            "password": password,
            "title": payload.get("title") or "",
            "media_type": payload.get("media_type"),
            "year": payload.get("year"),
            "season": payload.get("season"),
            "source": payload.get("source") or "manual",
            "source_channel": payload.get("source_channel") or "",
            "source_url": payload.get("source_url") or "",
            "target_dir_id": payload.get("target_dir_id"),
            "target_path": effective_path,
            "status": status,
            "duplicate": bool(duplicate),
            "task_id": None,
            "transferred_files": [],
            "file_count": 0,
            "total_size": _safe_int(payload.get("size_bytes"), 0),
            "error_message": None,
            "subscription_id": payload.get("subscription_id"),
            "hit_id": payload.get("hit_id"),
            "dedupe_key": dedupe_key,
            "created_at": now,
            "started_at": started_at,
            "finished_at": finished_at,
            "updated_at": now,
        }

    def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_transfer_enabled()
        data = dict(payload or {})
        parsed = None
        if str(data.get("url") or "").strip():
            parsed = self._parse_link(str(data["url"]), str(data.get("password") or ""))
        parsed = self._build_share_url(data, parsed)
        resource_type = parsed.resource_type
        password = parsed.password or str(data.get("password") or "").strip()
        share_url = parsed.share_url
        provider_id = provider_from_resource_type(resource_type) or "p115"
        if data.get("provider"):
            provider_id = str(data.get("provider") or "").strip().lower() or provider_id

        account = self._select_account(data.get("account_id"), provider_hint=provider_id)
        provider = account["provider"]
        resolved_cid = self._resolve_target_cid(data)
        if resolved_cid and data.get("target_dir_id") in (None, ""):
            data["target_dir_id"] = resolved_cid
        base_path, effective_path = self._resolve_target_path(data)
        create_subdir = bool(data.get("_create_subdir"))
        subdir_name = str(data.get("_subdir_name") or "")

        conflict_policy = str(
            data.get("conflict_policy")
            or self.transfer_config.get("conflict_policy")
            or "skip"
        ).strip().lower()
        if conflict_policy not in {"skip", "overwrite", "allow"}:
            conflict_policy = "skip"
        skip_existing = bool(self.transfer_config.get("skip_existing", True))
        if conflict_policy == "skip" and not skip_existing and "conflict_policy" not in data:
            conflict_policy = "allow"

        dedupe_key = normalize_dedupe_key(resource_type, share_url, parsed.share_code, password)
        if not dedupe_key:
            dedupe_key = hashlib.sha1(
                f"{resource_type}|{share_url}|{password}".encode("utf-8")
            ).hexdigest()

        # 1) 去重跳过（同分享增量追更明确声明 incremental 时允许再次转存新文件）
        incremental_transfer = bool(data.get("incremental"))
        if conflict_policy == "skip" and not incremental_transfer:
            existing = self.store.find_successful_transfer(
                provider, account["id"], parsed.share_code or "", effective_path
            )
            if existing is not None:
                now = _now()
                record = self._new_record(
                    data, parsed, account,
                    resource_type=resource_type, provider=provider, share_url=share_url,
                    password=password, effective_path=effective_path, status="skipped",
                    dedupe_key=dedupe_key, duplicate=True, started_at=now, finished_at=now,
                )
                record["error_message"] = "已存在成功转存记录，按 skip 策略跳过"
                record_id = self.store.insert_transfer_history(record)
                if data.get("hit_id"):
                    self.store.update_subscription_hit(
                        str(data["hit_id"]), status="skipped_duplicate", transfer_id=record_id
                    )
                saved = self.store.get_transfer_history(record_id) or {**record, "id": record_id}
                logger.info(
                    "PanHub 转存结果: status=skipped duplicate=true title=%s target=%s files=0",
                    _safe_log_fragment(data.get("title") or "-"),
                    _safe_log_fragment(data.get("target_dir_id") or effective_path or "-"),
                )
                return {"record": saved, "duplicate": True, "skipped": True}

        # 1.5) v0.9.1：分享快照 ISO 过滤（仅包含 .iso 时拒绝；混有时只保留正常视频）
        if not bool(data.get("_share_iso_checked")):
            try:
                provider_pre = self._get_provider(provider, account["id"])
                session_pre = self._resolve_session(provider, account["id"])
                if callable(getattr(provider_pre, "preview_share", None)):
                    snapshot_info = self._collect_share_files(
                        provider_pre, session_pre, parsed, recursive=True, max_depth=2,
                    )
                    entries = list(snapshot_info.get("files") or [])
                    if entries:
                        iso_info = self._classify_share_iso(entries)
                        if iso_info["all_iso"]:
                            return self._skip_iso_result(
                                data, parsed, account,
                                resource_type=resource_type, provider=provider,
                                share_url=share_url, password=password,
                                effective_path=effective_path, dedupe_key=dedupe_key,
                                iso_count=len(iso_info["iso_entries"]),
                                total_count=len(entries),
                            )
                        if iso_info["mixed"]:
                            iso_ids = {
                                str(entry.get("file_id") or "")
                                for entry in iso_info["iso_entries"]
                                if entry.get("file_id") not in (None, "")
                            }
                            video_ids: list[str] = []
                            for entry in iso_info["video_entries"]:
                                fid = str(entry.get("file_id") or "")
                                if fid and fid not in video_ids:
                                    video_ids.append(fid)
                            explicit_ids = [
                                str(fid) for fid in (data.get("file_ids") or [])
                                if fid not in (None, "")
                            ]
                            if explicit_ids:
                                kept_ids = [fid for fid in explicit_ids if fid not in iso_ids]
                                if not kept_ids:
                                    return self._skip_iso_result(
                                        data, parsed, account,
                                        resource_type=resource_type, provider=provider,
                                        share_url=share_url, password=password,
                                        effective_path=effective_path, dedupe_key=dedupe_key,
                                        iso_count=len(iso_ids),
                                        total_count=len(entries),
                                    )
                                data["file_ids"] = kept_ids
                            else:
                                data["file_ids"] = video_ids
                            logger.info(
                                "[PanHub] 分享文件列表过滤 ISO 格式资源: title=%s "
                                "share_code=%s iso_files=%d retained_files=%d",
                                _safe_log_fragment(data.get("title") or "-"),
                                _safe_log_fragment(parsed.share_code if parsed is not None else "-"),
                                len(iso_ids),
                                len(data.get("file_ids") or []),
                            )
            except Exception as exc:
                logger.debug(
                    "PanHub 分享快照 ISO 预检失败（忽略继续）: share_code=%s error=%s",
                    _safe_log_fragment(parsed.share_code if parsed is not None else "-"),
                    _safe_log_fragment(exc),
                )

        # 2) 插入 running 记录
        now = _now()
        record = self._new_record(
            data, parsed, account,
            resource_type=resource_type, provider=provider, share_url=share_url,
            password=password, effective_path=effective_path, status="running",
            dedupe_key=dedupe_key, duplicate=False, started_at=now, finished_at=None,
        )
        record_id = self.store.insert_transfer_history(record)

        # 3) 调用驱动
        partial_files: list[dict[str, Any]] = []
        partial_size = 0
        partial_task_id: Any = None
        try:
            provider_obj = self._get_provider(provider, account["id"])
            if not self._provider_supports_transfer(provider_obj):
                raise TransferServiceError(f"驱动不支持转存: {provider}", 4205)
            session = self._resolve_session(provider, account["id"])
            request = TransferRequest(
                source_url=share_url,
                target_dir_id=data.get("target_dir_id"),
                target_path=base_path,
                file_ids=list(data.get("file_ids") or []),
                receive_code=password,
                title=str(data.get("title") or ""),
                create_subdir=create_subdir,
                subdir_name=subdir_name,
                conflict_policy=conflict_policy,
            )
            try:
                with self._get_semaphore():
                    result = self._call_with_timeout(provider_obj.transfer, session, request)
            except Exception as exc:
                raise self._map_provider_error(exc, default_code=4206) from exc
            success = bool(_obj_field(result, "success", default=False))
            message = str(_obj_field(result, "message", default="") or "")
            transferred_raw = _obj_field(result, "transferred", default=[]) or []
            task_id = _obj_field(result, "task_id", default=None)
            if not success:
                partial_files = [
                    self._cloud_file_to_dict(item) for item in transferred_raw
                ]
                partial_size = sum(int(item.get("size") or 0) for item in partial_files)
                if partial_size <= 0:
                    partial_size = _safe_int(data.get("size_bytes"), 0)
                partial_task_id = task_id
                raise TransferServiceError(message or "转存写入失败", 4206)
        except Exception as exc:
            err = self._map_provider_error(exc, default_code=4206)
            finished = _now()
            failure_fields: dict[str, Any] = {
                "status": "failed",
                "error_message": err.message[:500],
                "finished_at": finished,
                "updated_at": finished,
            }
            if partial_files:
                failure_fields.update({
                    "transferred_files": partial_files,
                    "file_count": len(partial_files),
                    "total_size": partial_size,
                })
            if partial_task_id is not None:
                failure_fields["task_id"] = partial_task_id
            self.store.update_transfer_history(record_id, **failure_fields)
            if data.get("hit_id"):
                self.store.update_subscription_hit(
                    str(data["hit_id"]), status="failed", transfer_id=record_id
                )
            logger.warning(
                "PanHub 转存失败: error_code=%s title=%s target=%s files=%d reason=%s",
                getattr(err, "code", None),
                _safe_log_fragment(data.get("title") or "-"),
                _safe_log_fragment(data.get("target_dir_id") or effective_path or "-"),
                len(partial_files),
                _safe_log_fragment(getattr(err, "message", "") or str(err)),
            )
            raise err from exc

        files = [self._cloud_file_to_dict(item) for item in transferred_raw]
        file_count = len(files)
        total_size = sum(int(item.get("size") or 0) for item in files)
        if total_size <= 0:
            total_size = _safe_int(data.get("size_bytes"), 0)
        finished = _now()
        self.store.update_transfer_history(
            record_id,
            status="success",
            duplicate=0,
            task_id=task_id,
            transferred_files=files,
            file_count=file_count,
            total_size=total_size,
            finished_at=finished,
            updated_at=finished,
            error_message=None,
        )
        if data.get("hit_id"):
            self.store.update_subscription_hit(
                str(data["hit_id"]), status="transferred", transfer_id=record_id
            )
        saved = self.store.get_transfer_history(record_id) or {
            **record, "id": record_id, "status": "success",
            "transferred_files": files, "file_count": file_count,
            "total_size": total_size, "finished_at": finished,
        }

        logger.info(
            "PanHub 转存结果: status=success duplicate=false title=%s target=%s files=%d",
            _safe_log_fragment(data.get("title") or "-"),
            _safe_log_fragment(
                saved.get("target_dir_id") or data.get("target_dir_id") or effective_path or "-"
            ),
            file_count,
        )

        # 4) 通知（不抛出）
        title = str(data.get("title") or parsed.share_code or "").strip()
        self._notify(
            "PanHub 转存成功",
            f"{title or '分享资源'} 已转存到 {effective_path}（{file_count} 个文件）",
        )

        # 5) 增量 STRM 同步回调（仅触发 STRM 同步，不做硬链接/重命名/刮削）
        if bool(self.transfer_config.get("auto_strm_sync", True)) and callable(self.on_transfer_success):
            try:
                self.on_transfer_success(account["id"], provider, effective_path)
            except Exception:
                logger.warning("PanHub 转存后触发 STRM 同步失败", exc_info=True)

        return {"record": saved, "duplicate": False, "skipped": False}

    def retry(self, record_id: str, payload: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        self._ensure_transfer_enabled()
        record = self.store.get_transfer_history(str(record_id))
        if record is None:
            raise TransferServiceError("转存记录不存在", 4404)
        logger.info(
            "PanHub 转存重试开始: record_id=%s title=%s",
            _safe_log_fragment(record_id),
            _safe_log_fragment(record.get("title") or "-"),
        )
        overrides = dict(payload or {})
        url = str(overrides.get("url") or record.get("original_url") or record.get("share_url") or "")
        data: dict[str, Any] = {
            "url": url,
            "password": overrides.get("password", record.get("password") or ""),
            "title": overrides.get("title", record.get("title") or ""),
            "media_type": overrides.get("media_type", record.get("media_type")),
            "year": overrides.get("year", record.get("year")),
            "season": overrides.get("season", record.get("season")),
            "resource_type": overrides.get("resource_type", record.get("resource_type") or "115"),
            "provider": overrides.get("provider", record.get("provider") or ""),
            "account_id": overrides.get("account_id") or record.get("account_id"),
            "target_dir_id": overrides.get("target_dir_id", record.get("target_dir_id")),
            "target_path": overrides.get("target_path", record.get("target_path")),
            "source": record.get("source") or "manual",
            "source_channel": record.get("source_channel") or "",
            "source_url": record.get("source_url") or "",
            "subscription_id": record.get("subscription_id"),
            "hit_id": record.get("hit_id"),
            "size_bytes": record.get("total_size") or 0,
            "conflict_policy": "allow",
        }
        data.update({k: v for k, v in overrides.items() if v is not None})
        # 重试保持记录中已解析出的有效目标路径，除非显式覆盖
        if "target_path" not in overrides and record.get("target_path"):
            data["target_path"] = record.get("target_path")
        data["conflict_policy"] = str(overrides.get("conflict_policy") or "allow")
        return self.execute(data)

    # ------------------------------------------------------------------
    # 历史记录
    # ------------------------------------------------------------------
    def history(self, **filters: Any) -> dict[str, Any]:
        page = max(1, _safe_int(filters.get("page"), 1))
        page_size = max(1, min(500, _safe_int(filters.get("page_size"), 50)))
        items, total = self.store.list_transfer_history(
            status=filters.get("status") or None,
            account_id=filters.get("account_id") or None,
            source=filters.get("source") or None,
            keyword=filters.get("keyword") or None,
            from_ts=filters.get("from_ts"),
            to_ts=filters.get("to_ts"),
            page=page,
            page_size=page_size,
        )
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    def get_history(self, record_id: str) -> Optional[dict[str, Any]]:
        return self.store.get_transfer_history(str(record_id))

    def delete_history(self, record_id: str) -> bool:
        return bool(self.store.delete_transfer_history(str(record_id)))


__all__ = [
    "TransferServiceError",
    "TransferService",
    "validate_target_path",
]
