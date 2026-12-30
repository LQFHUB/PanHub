# SPDX-License-Identifier: GPL-3.0-or-later
"""STRM 本地文件删除监听器：优先 watchdog，缺失时优雅降级定时快照比对。"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Union

try:  # pragma: no cover - 取决于导入方式
    from ..core.logging import logger as _DEFAULT_LOGGER
except ImportError:  # pragma: no cover
    from core.logging import logger as _DEFAULT_LOGGER


def _cfg_value(config: Any, name: str, default: Any = None) -> Any:
    if config is None:
        return default
    if isinstance(config, dict):
        value = config.get(name, default)
    else:
        value = getattr(config, name, default)
    return default if value is None else value


def _normalize_roots(roots: Iterable[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in roots or []:
        text = str(raw or "").strip()
        if not text:
            continue
        try:
            path = str(Path(text).expanduser().resolve(strict=False))
        except Exception:
            path = text
        if not path or path == "/":
            continue
        if path in seen:
            continue
        seen.add(path)
        result.append(path)
    return sorted(result)


try:  # pragma: no cover - 取决于环境是否安装 watchdog
    from watchdog.observers import Observer as _WatchdogObserver  # type: ignore
    from watchdog.events import FileSystemEventHandler as _WatchdogEventHandler  # type: ignore

    WATCHDOG_AVAILABLE = True
except Exception:  # pragma: no cover - 当前常见降级路径
    _WatchdogObserver = None
    _WatchdogEventHandler = object
    WATCHDOG_AVAILABLE = False


class StrmFsWatcher:
    """监听托管目录中的 ``.strm`` 删除事件并回调级联删除服务。"""

    def __init__(
        self,
        config: Any = None,
        roots: Optional[Iterable[Any]] = None,
        callback: Optional[Callable[[str], Any]] = None,
        on_deleted: Optional[Callable[[str], Any]] = None,
        on_change: Optional[Callable[[str], Any]] = None,
        cascade_delete: Any = None,
        poll_interval: Optional[float] = None,
        poll_interval_seconds: Optional[float] = None,
        debounce_seconds: float = 0.5,
        logger: Any = None,
    ) -> None:
        self.config = config
        self.callback = callback or on_deleted or on_change
        self.cascade_delete = cascade_delete
        self.logger = logger if logger is not None else _DEFAULT_LOGGER
        if roots is not None:
            self._roots = _normalize_roots(roots)
        else:
            self._roots = _normalize_roots(self._extract_config_roots(config))
        interval = (
            poll_interval
            if poll_interval is not None
            else poll_interval_seconds
            if poll_interval_seconds is not None
            else _cfg_value(_cascade_section(config), "poll_interval_seconds", 15)
        )
        try:
            self.poll_interval_seconds = max(0.05, float(interval))
        except (TypeError, ValueError):
            self.poll_interval_seconds = 15.0
        try:
            self.debounce_seconds = max(0.0, float(debounce_seconds))
        except (TypeError, ValueError):
            self.debounce_seconds = 0.5
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._observer: Any = None
        self._running = False
        self._backend = "watchdog" if WATCHDOG_AVAILABLE else "polling"
        self._snapshot: set[str] = set()
        self._debounce: dict[str, float] = {}
        self._triggered_count = 0
        self._last_triggered_path: Optional[str] = None
        self._last_error: Optional[str] = None

    # ------------------------------------------------------------------
    # 配置与根目录
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_config_roots(config: Any) -> list[str]:
        roots: list[str] = []
        if config is None:
            return roots
        roots.extend(str(x) for x in (_cfg_value(config, "roots", []) or []))
        mappings = _cfg_value(config, "strm_mappings", None)
        if mappings:
            for mapping in mappings or []:
                local = _cfg_value(mapping, "local_path", "")
                if local:
                    roots.append(str(local))
        section = _cascade_section(config)
        # 仅监听映射目录与 hardlink_roots；protected_roots 只是删除边界白名单，绝不当监听根
        roots.extend(str(x) for x in (_cfg_value(section, "hardlink_roots", []) or []))
        return roots

    def update_roots(self, roots: Iterable[Any]) -> list[str]:
        """热更新监听根目录；运行中先安全停止再重扫，绝不泄漏线程。"""
        new_roots = _normalize_roots(roots)
        with self._lock:
            was_running = self._running
        if was_running:
            self.stop()
        with self._lock:
            self._roots = new_roots
            self._snapshot = self._scan_roots()
        if was_running:
            self.start()
        with self._lock:
            return list(self._roots)

    @property
    def backend(self) -> str:
        return str(self._backend)

    @property
    def running(self) -> bool:
        return bool(self._running)

    @property
    def watched_dirs(self) -> list[str]:
        return self.watched_roots()

    def watched_roots(self) -> list[str]:
        with self._lock:
            return list(self._roots)

    # ------------------------------------------------------------------
    # 扫描与触发
    # ------------------------------------------------------------------
    def _scan_roots(self) -> set[str]:
        snapshot: set[str] = set()
        for root_text in self.watched_roots():
            root = Path(root_text)
            try:
                if not root.exists() or not root.is_dir():
                    continue
                for path in root.rglob("*.strm"):
                    try:
                        if path.is_symlink():
                            continue
                        if path.is_file():
                            snapshot.add(str(path.resolve(strict=False)))
                    except OSError:
                        continue
            except OSError:
                continue
        return snapshot

    def _is_debounced(self, path: str) -> bool:
        now = time.monotonic()
        with self._lock:
            last = self._debounce.get(path)
            if last is not None and (now - last) < self.debounce_seconds:
                return True
            self._debounce[path] = now
            if len(self._debounce) > 4096:
                cutoff = now - max(60.0, self.debounce_seconds * 10)
                self._debounce = {k: v for k, v in self._debounce.items() if v >= cutoff}
        return False

    def _trigger_path(self, path: Any) -> None:
        text = str(path or "").strip()
        if not text or not text.lower().endswith(".strm"):
            return
        try:
            normalized = str(Path(text).resolve(strict=False))
        except Exception:
            normalized = text
        if self._is_debounced(normalized):
            return
        with self._lock:
            self._triggered_count += 1
            self._last_triggered_path = normalized
        callback = self.callback
        if callback is None and self.cascade_delete is not None:
            handler = getattr(self.cascade_delete, "handle_local_delete", None)
            if callable(handler):
                def callback(p: str) -> Any:  # type: ignore[no-redef]
                    return handler(p, trigger_source="fs_watcher")
        if not callable(callback):
            return
        try:
            callback(normalized)
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            try:
                self.logger.warning("PanHub STRM 文件监听回调失败: %s", self._last_error)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 启停
    # ------------------------------------------------------------------
    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True
            self._stop_event = threading.Event()
            self._snapshot = self._scan_roots()
            self._last_error = None
            observer_started = False
            if WATCHDOG_AVAILABLE:
                try:
                    observer = self._start_watchdog()
                    if observer is not None:
                        observer_started = True
                        self._observer = observer
                        self._backend = "watchdog"
                except Exception as exc:
                    self._last_error = f"{type(exc).__name__}: {exc}"
                    self._observer = None
            if not observer_started:
                self._backend = "polling"
                thread = threading.Thread(
                    target=self._poll_loop,
                    name="panhub-strm-fs-watcher",
                    daemon=True,
                )
                self._thread = thread
                self._running = True
                thread.start()
                return True
            self._running = True
            return True

    def _start_watchdog(self) -> Any:  # pragma: no cover - 依赖可选 watchdog
        roots = [root for root in self.watched_roots() if Path(root).is_dir()]
        if not roots:
            return None
        watcher = self

        class _Handler(_WatchdogEventHandler):  # type: ignore[misc,valid-type]
            def on_deleted(self, event: Any) -> None:
                if bool(getattr(event, "is_directory", False)):
                    return
                watcher._trigger_path(getattr(event, "src_path", ""))

            def on_moved(self, event: Any) -> None:
                if bool(getattr(event, "is_directory", False)):
                    return
                src = str(getattr(event, "src_path", "") or "")
                dest = str(getattr(event, "dest_path", "") or "")
                if src.lower().endswith(".strm") and not dest.lower().endswith(".strm"):
                    watcher._trigger_path(src)

        observer = _WatchdogObserver()
        handler = _Handler()
        for root in roots:
            observer.schedule(handler, root, recursive=True)
        observer.daemon = True
        observer.start()
        return observer

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            if self._stop_event.wait(self.poll_interval_seconds):
                break
            try:
                current = self._scan_roots()
                with self._lock:
                    removed = self._snapshot - current
                    self._snapshot = current
                for path in sorted(removed):
                    if self._stop_event.is_set():
                        break
                    self._trigger_path(path)
            except Exception as exc:  # pragma: no cover - 兜底避免线程退出
                self._last_error = f"{type(exc).__name__}: {exc}"

    def stop(self) -> bool:
        with self._lock:
            was_running = self._running
            self._running = False
            try:
                self._stop_event.set()
            except Exception:
                pass
            thread = self._thread
            self._thread = None
            observer = self._observer
            self._observer = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        if observer is not None:
            try:
                observer.stop()
            except Exception:
                pass
            try:
                observer.join(timeout=2.0)
            except Exception:
                pass
        return bool(was_running or thread is not None or observer is not None)

    def status(self) -> dict[str, Any]:
        with self._lock:
            roots = list(self._roots)
            thread = self._thread
            observer = self._observer
            running = bool(self._running)
            return {
                "running": running,
                "backend": self._backend,
                "watched_dirs": roots,
                "watched_dirs_count": len(roots),
                "poll_interval_seconds": self.poll_interval_seconds,
                "debounce_seconds": self.debounce_seconds,
                "thread_alive": bool(thread.is_alive()) if thread is not None else running and observer is not None,
                "triggered_count": self._triggered_count,
                "last_triggered_path": self._last_triggered_path,
                "last_error": self._last_error,
            }


def _cascade_section(config: Any) -> Any:
    if config is None:
        return None
    if isinstance(config, dict):
        section = config.get("cascade_delete")
        return section if section is not None else config
    section = getattr(config, "cascade_delete", None)
    return section if section is not None else config


__all__ = ["StrmFsWatcher", "WATCHDOG_AVAILABLE"]
