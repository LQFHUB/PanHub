# SPDX-License-Identifier: GPL-3.0-or-later
"""生活事件监听服务：后台轮询、指数退避重连、滑动窗口去重与实时 STRM 联动。"""
from __future__ import annotations

import inspect
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Iterable, Optional, Union

try:  # pragma: no cover - 取决于导入方式
    from ..core.logging import logger as _DEFAULT_LOGGER
    from ..core.models import ChangeEvent, LifeEventConfig
except ImportError:  # pragma: no cover
    from core.logging import logger as _DEFAULT_LOGGER
    from core.models import ChangeEvent, LifeEventConfig


def _cfg_value(config: Any, name: str, default: Any = None) -> Any:
    """兼容 Pydantic 对象 / 字典 / None 读取配置字段。"""
    if config is None:
        return default
    if isinstance(config, dict):
        value = config.get(name, default)
    else:
        value = getattr(config, name, default)
    return default if value is None else value


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    """兼容字典/对象读取事件字段。"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        value = obj.get(name, default)
    else:
        value = getattr(obj, name, default)
    return default if value is None else value


_EVENT_ALIAS_GROUPS = {
    "create": {
        "create", "created", "add", "added", "upload", "uploaded", "copy", "copied",
        "transfercomplete", "downloadfilecomplete", "receive_files", "new_folder",
        "copy_folder", "copy_file", "file_created", "file_add",
    },
    "delete": {
        "delete", "deleted", "remove", "removed", "trash", "trashed", "erase",
        "mediadeleted", "file_deleted",
    },
    "move": {
        "move", "moved", "rename", "renamed", "file_moved", "file_renamed",
        "movecomplete", "folder_rename", "file_rename",
    },
    "update": {"update", "updated", "modify", "modified", "change", "changed", "file_changed"},
}


def _canonical_event_type(value: Any) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    for canonical, aliases in _EVENT_ALIAS_GROUPS.items():
        if text == canonical or text in aliases:
            return canonical
    return text


def _clip_error_text(text: Any, limit: int = 280) -> str:
    """去除 HTML 标签/换行并截断超长上游报错，避免刷爆日志。"""
    raw = str(text or "")
    raw = raw.replace("\r", " ").replace("\n", " ")
    raw = __import__("re").sub(r"<[^>]{0,200}>", " ", raw)
    raw = raw.replace("\t", " ")
    raw = __import__("re").sub(r"\s+", " ", raw).strip()
    if not raw:
        return "unknown error"
    if len(raw) > limit:
        return raw[: max(1, limit - 3)] + "..."
    return raw


class LifeEventWatcher:
    """网盘生活事件后台监听器（仅更新本地 STRM 与资产表，绝不反删网盘）。"""

    def __init__(
        self,
        config: Optional[Union[LifeEventConfig, dict[str, Any]]] = None,
        strm_sync: Any = None,
        *,
        sync_service: Any = None,
        event_fetcher: Optional[Callable[..., Any]] = None,
        fetch_events: Optional[Callable[..., Any]] = None,
        event_source: Optional[Callable[..., Any]] = None,
        poll_interval: float = 2.0,
        accounts: Optional[Iterable[Any]] = None,
        registry: Any = None,
        store: Any = None,
        providers: Optional[dict[Any, Any]] = None,
        session_resolver: Any = None,
        dedup_window: int = 2048,
        dedup_ttl: float = 600.0,
        base_backoff: float = 0.5,
        max_backoff: float = 60.0,
        logger: Any = None,
    ) -> None:
        """初始化事件源、去重窗口与后台线程状态。"""
        self.config = config
        self.strm_sync = strm_sync or sync_service
        self.event_fetcher = event_fetcher or fetch_events or event_source
        self.poll_interval = max(0.005, float(poll_interval))
        self.registry = registry
        self.store = store if store is not None else getattr(self.strm_sync, "store", None)
        self.providers = providers if providers is not None else {}
        self.session_resolver = session_resolver
        self.logger = logger if logger is not None else _DEFAULT_LOGGER

        if config is None:
            self.enabled = True
            self.watch_events = [
                "TransferComplete",
                "DownloadFileComplete",
                "MediaDeleted",
                "create",
                "add",
                "move",
                "rename",
                "delete",
            ]
        else:
            self.enabled = bool(_cfg_value(config, "enabled", True))
            events = _cfg_value(config, "watch_events", None)
            if events is None:
                events = [
                    "TransferComplete",
                    "DownloadFileComplete",
                    "MediaDeleted",
                    "create",
                    "add",
                    "move",
                    "rename",
                    "delete",
                ]
            self.watch_events = [str(e) for e in events]
        self.dedup_window = max(16, int(dedup_window))
        self.dedup_ttl = max(0.0, float(dedup_ttl))
        self.base_backoff = max(0.01, float(base_backoff))
        self.max_backoff = max(self.base_backoff, float(max_backoff))

        self._sources: list[tuple[str, str, Optional[Callable[..., Any]]]] = []
        self._parse_accounts(accounts)
        self._cursors: dict[tuple[str, str], str] = {}
        self._dedup: "OrderedDict[str, float]" = OrderedDict()
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._processed = 0
        self._deduplicated = 0
        self._errors = 0
        self._fetched = 0
        self._last_error: Optional[str] = None
        self._last_event_at: Optional[int] = None
        self._last_poll_at: Optional[int] = None
        self._retry_count = 0
        self._current_backoff = self.base_backoff
        self._recent_events: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # 账号 / 事件源解析
    # ------------------------------------------------------------------
    def _parse_accounts(self, accounts: Optional[Iterable[Any]]) -> None:
        """解析监听账号与可选自定义事件抓取器。"""
        raw_accounts = accounts
        if raw_accounts is None:
            if self.config is not None:
                raw_accounts = _cfg_value(self.config, "accounts", None)
            if raw_accounts is None and self.strm_sync is not None:
                raw_accounts = getattr(getattr(self.strm_sync, "config", None), "accounts", None)
            if isinstance(raw_accounts, dict) and "accounts" in raw_accounts:
                raw_accounts = raw_accounts.get("accounts")
        if raw_accounts is None:
            if self.event_fetcher is not None:
                raw_accounts = [("p115", "default")]
            else:
                raw_accounts = []
        for item in raw_accounts or []:
            if isinstance(item, (list, tuple)):
                if len(item) >= 3:
                    provider_id, account_id, fetcher = item[0], item[1], item[2]
                elif len(item) == 2:
                    provider_id, account_id, fetcher = item[0], item[1], None
                elif len(item) == 1:
                    provider_id, account_id, fetcher = "p115", str(item[0]), None
                else:
                    continue
                provider_id = str(provider_id or "p115")
                account_id = str(account_id or "")
                if fetcher is None and provider_id in self.providers and isinstance(self.providers[provider_id], (list, tuple, dict)):
                    pass
                if fetcher is None and isinstance(self.providers.get(provider_id), (list, tuple, dict)):
                    pass
                self._sources.append((provider_id, account_id, fetcher if callable(fetcher) else None))
            elif isinstance(item, dict):
                if "fetcher" in item or "event_fetcher" in item:
                    fetcher = item.get("fetcher") or item.get("event_fetcher")
                    provider_id = str(item.get("provider") or item.get("provider_id") or "p115")
                    account_id = str(item.get("id") or item.get("account_id") or "")
                    self._sources.append((provider_id, account_id, fetcher if callable(fetcher) else None))
                elif any(k in item for k in ("provider", "provider_id", "id", "account_id")):
                    provider_id = str(item.get("provider") or item.get("provider_id") or "p115")
                    account_id = str(item.get("id") or item.get("account_id") or "")
                    if account_id or item.get("enabled", True):
                        self._sources.append((provider_id, account_id, None))
            else:
                provider_id = str(_attr(item, "provider", "p115"))
                account_id = str(_attr(item, "id", _attr(item, "account_id", "")))
                fetcher = _attr(item, "event_fetcher", None)
                self._sources.append((provider_id, account_id, fetcher if callable(fetcher) else None))
        if not self._sources and self.event_fetcher is not None:
            self._sources.append(("p115", "default", self.event_fetcher))
        if not self._sources and self.strm_sync is not None:
            # 从同步服务配置兜底发现账号
            cfg = getattr(self.strm_sync, "config", None)
            for acc in _cfg_value(cfg, "accounts", []) or []:
                provider_id = str(_attr(acc, "provider", "p115"))
                account_id = str(_attr(acc, "id", ""))
                if account_id:
                    self._sources.append((provider_id, account_id, None))

    def update_accounts(self, accounts: Optional[Iterable[Any]]) -> int:
        """热更新监听账号列表（扫码/导入/删除账号后同步，不清空游标与去重窗口）。"""
        with self._lock:
            self._sources = []
            self._parse_accounts(accounts)
            return len(self._sources)

    # 兼容别名
    refresh_accounts = update_accounts
    set_accounts = update_accounts

    def _resolve_provider_and_session(self, provider_id: str, account_id: str) -> tuple[Any, Any]:
        """通过同步服务/注册表/注入映射解析驱动与会话。"""
        if self.strm_sync is not None and hasattr(self.strm_sync, "_get_provider_and_session"):
            try:
                return self.strm_sync._get_provider_and_session(provider_id, account_id)
            except Exception:
                pass
        provider_obj = self.providers.get((provider_id, account_id)) or self.providers.get(account_id) or self.providers.get(provider_id)
        if provider_obj is None and self.registry is not None:
            for method in ("get_instance", "get_runtime"):
                fn = getattr(self.registry, method, None)
                if callable(fn):
                    try:
                        provider_obj = fn(provider_id, account_id)
                    except Exception:
                        provider_obj = None
                    if provider_obj is not None:
                        break
        session = None
        if self.strm_sync is not None and hasattr(self.strm_sync, "_get_session") and provider_obj is not None:
            try:
                session = self.strm_sync._get_session(provider_obj, provider_id, account_id)
            except Exception:
                session = None
        if session is None and callable(self.session_resolver):
            try:
                session = self.session_resolver(provider_id, account_id)
            except Exception:
                session = None
        return provider_obj, session

    def _call_fetcher(self, fetcher: Callable[..., Any], provider_id: str, account_id: str, cursor: Optional[str]) -> Any:
        """按签名自适应调用事件抓取函数。"""
        try:
            signature = inspect.signature(fetcher)
            params = list(signature.parameters.values())
            names = [p.name for p in params]
            if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
                kwargs: dict[str, Any] = {}
                if any(n in names for n in ("provider", "provider_id")):
                    kwargs["provider_id" if "provider_id" in names else "provider"] = provider_id
                if any(n in names for n in ("account_id", "account")):
                    kwargs["account_id" if "account_id" in names else "account"] = account_id
                if "cursor" in names:
                    kwargs["cursor"] = cursor
                return fetcher(**kwargs)
            if any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params):
                return fetcher(provider_id, account_id, cursor)
            positional = [
                p
                for p in params
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            if len(positional) == 0:
                return fetcher()
            if len(positional) == 1:
                name = positional[0].name
                if name in ("cursor", "since"):
                    return fetcher(cursor)
                if name in ("provider", "provider_id"):
                    return fetcher(provider_id)
                if name in ("account", "account_id"):
                    return fetcher(account_id)
                return fetcher(provider_id)
            args: list[Any] = []
            for param in positional[:3]:
                if param.name in ("provider", "provider_id"):
                    args.append(provider_id)
                elif param.name in ("account", "account_id", "account"):
                    args.append(account_id)
                elif param.name in ("cursor", "since"):
                    args.append(cursor)
                else:
                    args.append(provider_id if len(args) == 0 else account_id)
            return fetcher(*args)
        except (ValueError, TypeError):
            try:
                return fetcher(provider_id, account_id)
            except TypeError:
                return fetcher()

    @staticmethod
    def _cursor_watermark(cursor: Optional[str]) -> Optional[int]:
        """从游标文本中提取数字时间水位。"""
        text = str(cursor or "").strip()
        if not text:
            return None
        if text.isdigit():
            return int(text)
        if text.lower().startswith("watermark:"):
            _, _, value = text.partition(":")
            return int(value) if value.strip().isdigit() else None
        if text.startswith(("off:", "offset:")):
            parts = text.split(":")
            for index in (2, 3):
                if len(parts) > index and str(parts[index]).strip().isdigit():
                    return int(str(parts[index]).strip())
        return None

    def _advance_cursor(
        self,
        previous_cursor: Optional[str],
        next_cursor: Optional[str],
        events: list[Any],
    ) -> Optional[str]:
        """推进生活事件游标：同秒边界处理后前进到下一整数秒，且绝不倒退。"""
        if next_cursor is None:
            return previous_cursor
        candidate = str(next_cursor).strip()
        if candidate.startswith(("off:", "offset:")):
            return candidate
        new_wm = self._cursor_watermark(candidate)
        old_wm = self._cursor_watermark(previous_cursor)
        if new_wm is None:
            return candidate
        if old_wm is not None and events:
            if int(new_wm) == int(old_wm):
                return str(int(old_wm) + 1)
            if int(new_wm) < int(old_wm):
                return str(int(old_wm))
        if old_wm is not None and int(new_wm) < int(old_wm):
            return str(int(old_wm))
        return str(new_wm)

    def _load_persisted_fingerprints(self, provider_id: str, account_id: str) -> list[str]:
        """读取持久化事件指纹窗口（用于跨重启/跨轮询去重）。"""
        if self.store is None:
            return []
        get_kv = getattr(self.store, "get_kv", None)
        if not callable(get_kv):
            return []
        try:
            raw = get_kv("life_events", f"fingerprints:{provider_id}:{account_id}")
        except Exception:
            return []
        if not isinstance(raw, list):
            return []
        return [str(item) for item in raw if str(item or "").strip()]

    def _save_persisted_fingerprints(
        self, provider_id: str, account_id: str, fingerprints: list[str]
    ) -> None:
        """保存有界事件指纹窗口，失败不影响主流程。"""
        if self.store is None:
            return
        set_kv = getattr(self.store, "set_kv", None)
        if not callable(set_kv):
            return
        try:
            ordered = list(dict.fromkeys(str(x) for x in fingerprints if str(x).strip()))
            if len(ordered) > 4096:
                ordered = ordered[-4096:]
            set_kv("life_events", f"fingerprints:{provider_id}:{account_id}", ordered)
        except Exception:
            pass

    def _fetch_source(
        self,
        provider_id: str,
        account_id: str,
        fetcher: Optional[Callable[..., Any]],
    ) -> tuple[list[Any], Optional[str]]:
        """拉取单个账号的事件列表与下一页游标。"""
        key = (provider_id, account_id)
        cursor = self._cursors.get(key)
        if cursor is None and self.store is not None:
            try:
                stored = self.store.get_kv("life_events", f"cursor:{provider_id}:{account_id}")
                if stored:
                    cursor = str(stored)
            except Exception:
                pass
        if fetcher is not None:
            page = self._call_fetcher(fetcher, provider_id, account_id, cursor)
        else:
            provider_obj, session = self._resolve_provider_and_session(provider_id, account_id)
            if provider_obj is None:
                raise RuntimeError(f"未找到可监听账号驱动: {provider_id}/{account_id}")
            list_changes = getattr(provider_obj, "list_changes", None)
            if not callable(list_changes):
                raise NotImplementedError(f"驱动不支持生活事件: {provider_id}")
            try:
                page = list_changes(session, cursor=cursor)
            except TypeError:
                page = list_changes(session)
        if isinstance(page, list):
            return list(page), None
        if isinstance(page, tuple) and len(page) == 2:
            return list(page[0] or []), page[1]
        items = _attr(page, "items", None)
        if items is None and isinstance(page, dict):
            items = page.get("items") or page.get("events") or []
        next_cursor = _attr(page, "next_cursor", None)
        if next_cursor is None and isinstance(page, dict):
            next_cursor = page.get("next_cursor") or page.get("cursor")
        return list(items or []), (str(next_cursor) if next_cursor is not None else None)

    # ------------------------------------------------------------------
    # 去重与事件处理
    # ------------------------------------------------------------------
    def _fingerprint(self, provider_id: str, account_id: str, event: Any) -> str:
        """构造用于滑动窗口去重的事件指纹（优先事件 ID）。"""
        payload = _attr(event, "payload", {}) or {}
        event_id = _attr(event, "event_id", None)
        if event_id is None and isinstance(payload, dict):
            event_id = payload.get("event_id") or payload.get("id")
        if event_id:
            return f"id:{provider_id}:{account_id}:{event_id}"
        parts = [
            provider_id,
            account_id,
            str(_attr(event, "event_type", _attr(event, "type", ""))),
            str(_attr(event, "file_id", "")),
            str(_attr(event, "remote_path", _attr(event, "path", ""))),
            str(_attr(event, "name", "")),
            str(_attr(event, "occurred_at", "")),
        ]
        return "fp:" + "|".join(parts)

    def _is_duplicate(self, fingerprint: str) -> bool:
        """判断指纹是否仍在滑动窗口内，并维护窗口容量与 TTL。"""
        now = time.monotonic()
        with self._lock:
            while self._dedup:
                oldest_key, oldest_ts = next(iter(self._dedup.items()))
                if self.dedup_ttl > 0 and now - oldest_ts > self.dedup_ttl:
                    self._dedup.pop(oldest_key, None)
                    continue
                break
            if fingerprint in self._dedup:
                return True
            self._dedup[fingerprint] = now
            while len(self._dedup) > self.dedup_window:
                self._dedup.popitem(last=False)
            return False

    def clear_dedup(self) -> None:
        """清空事件去重窗口。"""
        with self._lock:
            self._dedup.clear()

    def _event_matches_watch(self, event: Any) -> bool:
        """按 watch_events 配置判断事件是否需要处理。"""
        watched = [str(item).strip() for item in (self.watch_events or []) if str(item).strip()]
        if not watched:
            return True
        raw_type = str(_attr(event, "event_type", _attr(event, "type", "")) or "").strip()
        if not raw_type:
            payload = _attr(event, "payload", {}) or {}
            if isinstance(payload, dict):
                raw_type = str(payload.get("type") or payload.get("event_type") or "").strip()
        canonical = _canonical_event_type(raw_type)
        raw_lower = raw_type.lower()
        for token in watched:
            token_lower = token.lower()
            if token_lower in (raw_lower, canonical):
                return True
            if _canonical_event_type(token) == canonical and canonical:
                return True
            if token_lower in raw_lower:
                return True
        return False

    def _record_event(self, provider_id: str, account_id: str, event: Any) -> None:
        """尽力将生活事件写入资产库事件表，失败不影响主流程。"""
        if self.store is None or not hasattr(self.store, "record_life_event"):
            return
        try:
            self.store.record_life_event(
                str(_attr(event, "event_type", "unknown")),
                provider=provider_id,
                account_id=account_id,
                file_id=str(_attr(event, "file_id", "") or "") or None,
                remote_path=_attr(event, "remote_path", None),
                payload=dict(_attr(event, "payload", {}) or {}),
            )
        except Exception:
            pass

    def handle_event(
        self,
        event: ChangeEvent,
        provider_id: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """去重并分发单条生活事件到 STRM 同步服务。"""
        if not isinstance(event, ChangeEvent) and isinstance(event, dict) and "event_type" in event:
            try:
                event = ChangeEvent(**{k: v for k, v in event.items() if k in ChangeEvent.__dataclass_fields__})
            except Exception:
                pass
        provider_id = str(provider_id or _attr(event, "provider", "") or "")
        account_id = str(account_id or _attr(event, "account_id", "") or "")
        event_id = _attr(event, "event_id", None)
        if not self._event_matches_watch(event):
            return {
                "status": "filtered",
                "event_type": str(_attr(event, "event_type", _attr(event, "type", "")) or ""),
                "watch_events": list(self.watch_events),
            }
        fingerprint = self._fingerprint(provider_id, account_id, event)
        persisted_fingerprints = self._load_persisted_fingerprints(provider_id, account_id)
        if self._is_duplicate(fingerprint) or fingerprint in set(persisted_fingerprints):
            with self._lock:
                self._deduplicated += 1
            return {"status": "duplicate", "fingerprint": fingerprint}
        self._record_event(provider_id, account_id, event)
        persisted_fingerprints.append(fingerprint)
        self._save_persisted_fingerprints(provider_id, account_id, persisted_fingerprints)
        event_type = str(_attr(event, "event_type", _attr(event, "type", "")))
        result: dict[str, Any]
        try:
            if self.strm_sync is None:
                result = {"status": "recorded", "event_type": event_type}
            else:
                apply_fn = getattr(self.strm_sync, "apply_event", None)
                if callable(apply_fn):
                    result = apply_fn(provider_id, account_id, event)
                else:
                    handle_fn = getattr(self.strm_sync, "handle_change_event", None)
                    if callable(handle_fn):
                        result = handle_fn(provider_id, account_id, event)
                    else:
                        result = {"status": "recorded", "event_type": event_type}
            if not isinstance(result, dict):
                result = {"status": "processed", "result": result}
            with self._lock:
                self._processed += 1
                self._last_event_at = int(time.time())
                self._recent_events.insert(
                    0,
                    {
                        "event_type": event_type,
                        "provider": provider_id,
                        "account_id": account_id,
                        "file_id": _attr(event, "file_id", None),
                        "remote_path": _attr(event, "remote_path", None),
                        "event_id": event_id,
                        "handled_at": int(time.time()),
                    },
                )
                if len(self._recent_events) > 50:
                    self._recent_events = self._recent_events[:50]
            return result
        except Exception as exc:
            message = _clip_error_text(f"{type(exc).__name__}: {exc}")
            with self._lock:
                self._errors += 1
                self._last_error = message
            return {"status": "error", "error": message, "event_type": event_type}

    # ------------------------------------------------------------------
    # 轮询 / 启停 / 状态
    # ------------------------------------------------------------------
    def poll_once(self) -> dict[str, Any]:
        """执行一次同步轮询，抓取所有账号事件并分发给同步服务。"""
        fetched = 0
        processed = 0
        duplicates = 0
        filtered = 0
        errors = 0
        for provider_id, account_id, fetcher in list(self._sources):
            if self._stop_event.is_set():
                break
            try:
                key = (provider_id, account_id)
                previous_cursor = self._cursors.get(key)
                if previous_cursor is None and self.store is not None:
                    try:
                        previous_cursor = self.store.get_kv(
                            "life_events", f"cursor:{provider_id}:{account_id}"
                        )
                    except Exception:
                        previous_cursor = None
                events, next_cursor = self._fetch_source(provider_id, account_id, fetcher or self.event_fetcher if fetcher is None else fetcher)
                fetched += len(events)
                for event in events:
                    if self._stop_event.is_set():
                        break
                    if not self._event_matches_watch(event):
                        filtered += 1
                        continue
                    result = self.handle_event(event, provider_id=provider_id, account_id=account_id)
                    if result.get("status") == "duplicate":
                        duplicates += 1
                    elif result.get("status") == "filtered":
                        filtered += 1
                    elif result.get("status") == "error":
                        errors += 1
                    else:
                        processed += 1
                if next_cursor is not None:
                    advanced_cursor = self._advance_cursor(previous_cursor, next_cursor, events)
                    if advanced_cursor is not None:
                        self._cursors[key] = advanced_cursor
                        if self.store is not None:
                            try:
                                self.store.set_kv(
                                    "life_events", f"cursor:{provider_id}:{account_id}", advanced_cursor
                                )
                            except Exception:
                                pass
            except Exception as exc:
                errors += 1
                with self._lock:
                    self._errors += 1
                    self._last_error = _clip_error_text(
                        f"{provider_id}/{account_id}: {type(exc).__name__}: {exc}"
                    )
        with self._lock:
            self._fetched += fetched
            self._last_poll_at = int(time.time())
        return {
            "fetched": fetched,
            "processed": processed,
            "filtered": filtered,
            "duplicates": duplicates,
            "errors": errors,
            "had_error": errors > 0,
        }

    def _run(self) -> None:
        """后台守护线程主循环，异常时指数退避重连。"""
        backoff = self.base_backoff
        while not self._stop_event.is_set():
            if self._stop_event.wait(self.poll_interval):
                break
            try:
                result = self.poll_once()
                if result.get("had_error"):
                    with self._lock:
                        self._retry_count += 1
                        self._current_backoff = backoff
                    if self._stop_event.wait(backoff):
                        break
                    backoff = min(self.max_backoff, backoff * 2)
                else:
                    backoff = self.base_backoff
                    with self._lock:
                        self._retry_count = 0
                        self._current_backoff = self.base_backoff
            except Exception as exc:  # pragma: no cover - 防御性兜底
                with self._lock:
                    self._errors += 1
                    self._last_error = _clip_error_text(f"watcher loop: {type(exc).__name__}: {exc}")
                    self._retry_count += 1
                    self._current_backoff = backoff
                if self._stop_event.wait(backoff):
                    break
                backoff = min(self.max_backoff, backoff * 2)

    def start(self) -> bool:
        """启动后台监听守护线程（幂等）。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self._running = True
                return True
            self.enabled = True
            self._stop_event.clear()
            self._running = True
            thread = threading.Thread(target=self._run, name="panhub-life-events", daemon=True)
            self._thread = thread
            thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> bool:
        """优雅停止监听线程并等待其退出。"""
        with self._lock:
            self._running = False
            self._stop_event.set()
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=max(0.1, float(timeout)))
        return True

    def stop_service(self) -> bool:
        """插件卸载时的清理入口，等价于 ``stop``。"""
        return self.stop()

    def status(self) -> dict[str, Any]:
        """返回监听启停状态、去重统计、错误与最近事件。"""
        with self._lock:
            thread = self._thread
            alive = bool(thread is not None and thread.is_alive())
            return {
                "enabled": self.enabled,
                "running": self._running and alive,
                "thread_alive": alive,
                "poll_interval": self.poll_interval,
                "sources": [
                    {"provider": p, "account_id": a, "has_fetcher": f is not None or self.event_fetcher is not None}
                    for p, a, f in self._sources
                ],
                "account_count": len(self._sources),
                "watch_events": list(self.watch_events),
                "processed": self._processed,
                "deduplicated": self._deduplicated,
                "fetched": self._fetched,
                "errors": self._errors,
                "last_error": self._last_error,
                "last_event_at": self._last_event_at,
                "last_poll_at": self._last_poll_at,
                "retry_count": self._retry_count,
                "current_backoff": self._current_backoff,
                "dedup_window_entries": len(self._dedup),
                "recent_events": list(self._recent_events[:10]),
            }

    get_status = status


__all__ = ["LifeEventWatcher"]
