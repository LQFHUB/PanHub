# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub v0.4.1 宿主日志桥接与脱敏日志单元测试。"""
from __future__ import annotations

import logging
import re
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import panhub as panhub_module
import panhub.core.logging as bridge_module
import panhub.providers.p115.checkin as checkin_module
import panhub.services.chart_subscriptions as chart_module
import panhub.services.subscriptions as subscription_module
import panhub.services.transfer as transfer_module
from panhub import PanHub
from panhub.core import AuthSession, CheckinResult, CloudFile, ProviderCapabilities, TransferResult
from panhub.core.logging import resolve_logger
from panhub.providers.p115.checkin import P115CheckinService
from panhub.services.chart_subscriptions import ChartSubscriptionService
from panhub.services.subscriptions import SubscriptionService


class RecordingLogger:
    """捕获日志调用的轻量假日志器。"""

    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def _record(self, level: str, msg: Any, *args: Any, **kwargs: Any) -> None:
        if args:
            try:
                text = str(msg) % args
            except Exception:
                text = f"{msg} {args}"
        else:
            text = str(msg)
        if kwargs.get("exc_info"):
            text += " [exc_info]"
        self.records.append((level, text))

    def debug(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._record("debug", msg, *args, **kwargs)

    def info(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._record("info", msg, *args, **kwargs)

    def warning(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._record("warning", msg, *args, **kwargs)

    def error(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._record("error", msg, *args, **kwargs)

    def exception(self, msg: Any, *args: Any, **kwargs: Any) -> None:
        self._record("error", msg, *args, **kwargs)

    def messages(self, level: str | None = None) -> list[str]:
        return [
            text
            for lvl, text in self.records
            if level is None or lvl == level
        ]

    def all_text(self) -> str:
        return "\n".join(text for _lvl, text in self.records)


def _install_fake_module(monkeypatch: pytest.MonkeyPatch, name: str, **attrs: Any) -> types.ModuleType:
    mod = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    monkeypatch.setitem(sys.modules, name, mod)
    return mod


# ---------------------------------------------------------------------------
# 1. resolve_logger 三级回退优先级
# ---------------------------------------------------------------------------
def test_resolve_logger_prefers_sdk_over_legacy_and_stdlib(monkeypatch):
    sdk_logger = object()
    legacy_logger = object()
    app = _install_fake_module(monkeypatch, "app")
    app.__path__ = []  # type: ignore[attr-defined]
    sdk_pkg = _install_fake_module(monkeypatch, "app.sdk")
    sdk_pkg.__path__ = []  # type: ignore[attr-defined]
    sdk_mod = _install_fake_module(monkeypatch, "app.sdk.logging", logger=sdk_logger)
    legacy_mod = _install_fake_module(monkeypatch, "app.log", logger=legacy_logger)
    app.sdk = sdk_pkg  # type: ignore[attr-defined]
    sdk_pkg.logging = sdk_mod  # type: ignore[attr-defined]
    app.log = legacy_mod  # type: ignore[attr-defined]

    assert resolve_logger() is sdk_logger


def test_resolve_logger_falls_back_to_legacy_alias(monkeypatch):
    legacy_logger = object()
    app = _install_fake_module(monkeypatch, "app")
    app.__path__ = []  # type: ignore[attr-defined]
    legacy_mod = _install_fake_module(monkeypatch, "app.log", logger=legacy_logger)
    app.log = legacy_mod  # type: ignore[attr-defined]
    monkeypatch.delitem(sys.modules, "app.sdk", raising=False)
    monkeypatch.delitem(sys.modules, "app.sdk.logging", raising=False)

    assert resolve_logger() is legacy_logger


def test_resolve_logger_falls_back_to_stdlib_with_null_handler(monkeypatch):
    app = _install_fake_module(monkeypatch, "app")
    app.__path__ = []  # type: ignore[attr-defined]
    for name in ("app.sdk", "app.sdk.logging", "app.log"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    target = logging.getLogger("panhub")
    original_handlers = list(target.handlers)
    target.handlers = []
    try:
        resolved = resolve_logger()
        assert resolved is target
        assert any(isinstance(handler, logging.NullHandler) for handler in resolved.handlers)
    finally:
        target.handlers = original_handlers


def test_sdk_log_emits_once_per_destination_with_system_mirror(monkeypatch, tmp_path):
    class HostLogger(RecordingLogger):
        def _write_file_log(self, level, text, path, exc_info=None):
            path = tmp_path / path
            path.parent.mkdir(exist_ok=True)
            with path.open("a", encoding="utf-8") as target:
                target.write(f"{level} {text}\n")
                if exc_info:
                    target.write(f"{exc_info[0].__name__}: {exc_info[1]}\n")

        def _record(self, level, msg, *args, **kwargs):
            if getattr(logging, level.upper()) < logging.INFO or kwargs.get("scope_only"):
                return
            super()._record(level, msg, *args, **kwargs)
            self._write_file_log(level.upper(), str(msg) % args if args else str(msg), Path("plugins/panhub.log"))

        def exception(self, msg, *args, **kwargs):
            self.error(msg, *args, exc_info=kwargs.pop("exc_info", True), **kwargs)

    host = HostLogger()
    app = _install_fake_module(monkeypatch, "app", __path__=[])
    app.sdk = _install_fake_module(monkeypatch, "app.sdk", __path__=[])
    app.sdk.logging = _install_fake_module(monkeypatch, "app.sdk.logging", logger=host)
    app.runtime = _install_fake_module(monkeypatch, "app.runtime", __path__=[])
    app.runtime.log = _install_fake_module(
        monkeypatch, "app.runtime.log", logger=host,
        _effective_context_log_level=lambda: logging.INFO,
        _normalize_exc_info=lambda value: sys.exc_info() if value is True else value,
    )
    monkeypatch.setattr(bridge_module, "__name__", "app.plugins.panhub.core.logging")
    bridged = resolve_logger()
    bridged.info("初始化完成: 账号=%d", 1)
    bridged.debug("不应被 INFO 记录")
    bridged.info("只记入资源日志", scope_only=True)
    try:
        raise RuntimeError("模拟异常")
    except RuntimeError:
        bridged.exception("签到失败")

    main = (tmp_path / "moviepilot.log").read_text(encoding="utf-8")
    plugin = (tmp_path / "plugins/panhub.log").read_text(encoding="utf-8")
    for text in ("[PanHub] 初始化完成: 账号=1", "[PanHub] 签到失败"):
        assert main.count(text) == plugin.count(text) == host.all_text().count(text) == 1
    assert "RuntimeError: 模拟异常" in main
    assert "不应被 INFO 记录" not in main
    assert "只记入资源日志" not in main


# ---------------------------------------------------------------------------
# 2. 静态扫描：除 core/logging.py 外禁止裸 logging.getLogger
# ---------------------------------------------------------------------------
def test_no_bare_logging_getlogger_outside_bridge(plugin_root: Path):
    pattern = re.compile(r"\blogging\s*\.\s*getLogger\s*\(")
    bridge = plugin_root / "core" / "logging.py"
    assert bridge.is_file()
    offenders: list[str] = []
    for path in plugin_root.rglob("*.py"):
        if path.resolve() == bridge.resolve():
            continue
        if pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(str(path.relative_to(plugin_root)))
    assert offenders == []
    assert "logger" in (plugin_root / "core" / "logging.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 3. init_plugin 正常路径日志与脱敏
# ---------------------------------------------------------------------------
def _init_config(tmp_path: Path) -> tuple[dict[str, Any], str, str]:
    strm_root = tmp_path / "strm"
    strm_root.mkdir(exist_ok=True)
    cookie_secret = "UID=900000001; CID=secret-cid-value; SEID=secret-seid-value"
    sign_secret = "unit-test-sign-secret-value"
    config = {
        "enabled": True,
        "accounts": [{
            "id": "acc1",
            "provider": "p115",
            "name": "测试账号",
            "enabled": True,
            "auth": {"type": "cookie", "cookie": cookie_secret, "user_agent": ""},
            "checkin": {"enabled": False, "cron": "10 8 * * *"},
        }],
        "strm_mappings": [{
            "id": "m1",
            "account_id": "acc1",
            "provider": "p115",
            "remote_path": "/media",
            "local_path": str(strm_root),
            "media_type": "mixed",
            "extensions": [".mkv"],
            "enabled": True,
        }],
        "life_events": {"enabled": False},
        "gateway": {
            "enabled": True,
            "public_base_url": "https://media.offline.test",
            "sign_secret": sign_secret,
        },
        "mediawarp": {"enabled": False, "managed": False},
        "media_refresh": {"enabled": False, "debounce_seconds": 0},
        "search": {"pansou_enabled": False, "tg_enabled": False},
        "transfer": {
            "enabled": True,
            "default_target_path": "/电影",
            "skip_existing": True,
            "auto_strm_sync": False,
        },
        "subscriptions": {"enabled": False},
        "charts": {"enabled": False},
        "notify": {"enabled": False, "webhook_url": "", "webhook_token": "webhook-token-secret"},
    }
    return config, cookie_secret, sign_secret


def test_init_plugin_logs_summary_and_no_secrets(monkeypatch, tmp_path: Path):
    fake_logger = RecordingLogger()
    monkeypatch.setattr(panhub_module, "_LOGGER", fake_logger)
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    config, cookie_secret, sign_secret = _init_config(tmp_path)
    instance = PanHub()
    try:
        instance.init_plugin(config)
        infos = fake_logger.messages("info")
        assert any(
            "初始化完成" in text
            and "version=" in text
            and "accounts=1" in text
            and "mappings=1" in text
            for text in infos
        )
        all_text = fake_logger.all_text()
        for secret in (cookie_secret, sign_secret, "webhook-token-secret", "secret-cid-value"):
            assert secret not in all_text
        lowered = all_text.lower()
        for sensitive in ("cookie", "token", "password"):
            assert sensitive not in lowered
    finally:
        instance.stop_service()


# ---------------------------------------------------------------------------
# 4. 关键业务路径日志（签到 / 转存 / 榜单 / 订阅 / 目录浏览）
# ---------------------------------------------------------------------------
def test_checkin_service_and_plugin_summary_logs_redacted(monkeypatch, tmp_path: Path):
    # 115 签到服务单账号结果日志
    checkin_logger = RecordingLogger()
    monkeypatch.setattr(checkin_module, "logger", checkin_logger)
    cookie_secret = "UID=900000002; CID=checkin-cookie-secret"
    service = P115CheckinService(
        checkin_fn=lambda **kwargs: {
            "state": True,
            "data": {"reward": "50MB", "points": 10, "message": "签到成功"},
        }
    )
    result = service.perform_checkin(
        "acc1",
        account_name="测试账号",
        cookie=cookie_secret,
        today="2026-01-01",
    )
    assert result.success is True
    checkin_text = checkin_logger.all_text()
    assert "115 签到开始" in checkin_text
    assert "115 签到结果" in checkin_text
    assert "status=success" in checkin_text
    assert "reward=50MB" in checkin_text
    assert cookie_secret not in checkin_text
    assert "checkin-cookie-secret" not in checkin_text

    # 插件入口签到开始/结果/汇总日志
    plugin_logger = RecordingLogger()
    monkeypatch.setattr(panhub_module, "_LOGGER", plugin_logger)
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data-checkin"))
    config, plugin_cookie, _sign = _init_config(tmp_path)
    instance = PanHub()
    try:
        instance.init_plugin(config)
        plugin_logger.records.clear()

        class FakeProvider:
            def checkin(self, session: Any) -> CheckinResult:
                return CheckinResult(
                    account_id="acc1",
                    success=True,
                    reward="50MB",
                    points_delta=10,
                    message="签到成功",
                    checked_at=int(time.time()),
                )

        session = AuthSession(provider="p115", account_id="acc1", authenticated=True)
        monkeypatch.setattr(instance, "_get_provider_status", lambda account: (FakeProvider(), session))
        response = instance.api_checkin({"account_id": "acc1"})
        assert response["code"] == 0
        assert response["data"]["success_count"] == 1
        text = plugin_logger.all_text()
        assert "签到任务开始" in text
        assert "签到结果" in text
        assert "status=success" in text
        assert "签到汇总: total=1 success=1 skipped=0 failed=0" in text
        assert plugin_cookie not in text
        assert "checkin-cookie-secret" not in text
    finally:
        instance.stop_service()


def test_transfer_logs_success_skip_and_failure_redacted(monkeypatch, tmp_path: Path):
    transfer_logger = RecordingLogger()
    monkeypatch.setattr(transfer_module, "logger", transfer_logger)
    plugin_logger = RecordingLogger()
    monkeypatch.setattr(panhub_module, "_LOGGER", plugin_logger)
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data-transfer"))
    config, cookie_secret, _sign = _init_config(tmp_path)
    instance = PanHub()
    try:
        instance.init_plugin(config)

        class FakeTransferProvider:
            def __init__(self) -> None:
                self.fail = False

            def capabilities(self) -> ProviderCapabilities:
                return ProviderCapabilities(transfer=True)

            def transfer(self, session: Any, request: Any) -> TransferResult:
                if self.fail:
                    raise RuntimeError("上游失败 password=sharepass-secret")
                return TransferResult(
                    success=True,
                    task_id="task-1",
                    transferred=[CloudFile(
                        provider="p115", file_id="f1", parent_id="0",
                        name="示例电影.mkv", is_dir=False, size=2048,
                    )],
                    message="转存成功",
                )

        provider = FakeTransferProvider()
        instance._transfer_service._get_provider = lambda provider_id, account_id: provider
        payload = {
            "url": "https://115.com/s/swsuccess?password=sharepass-secret",
            "title": "示例电影",
            "media_type": "movie",
            "account_id": "acc1",
            "target_dir_id": "dir-123",
            "target_path": "/电影",
        }
        ok_resp = instance.api_transfer_execute(payload)
        assert ok_resp["code"] == 0, ok_resp
        assert ok_resp["data"]["record"]["status"] == "success"

        dup_resp = instance.api_transfer_execute(dict(payload, title="示例电影"))
        assert dup_resp["code"] == 0
        assert dup_resp["data"]["duplicate"] is True

        provider.fail = True
        fail_resp = instance.api_transfer_execute({
            "url": "https://115.com/s/swfail?password=sharepass-secret",
            "title": "失败电影",
            "media_type": "movie",
            "account_id": "acc1",
            "target_dir_id": "dir-456",
            "target_path": "/电影",
        })
        assert fail_resp["code"] != 0

        text = transfer_logger.all_text()
        assert "转存结果: status=success" in text
        assert "duplicate=false" in text
        assert "files=1" in text
        assert "status=skipped duplicate=true" in text
        assert "转存失败" in text
        assert "error_code=" in text
        assert "sharepass-secret" not in text
        assert cookie_secret not in text
    finally:
        instance.stop_service()


def test_chart_sync_and_subscription_run_log_summaries(monkeypatch):
    chart_logger = RecordingLogger()
    monkeypatch.setattr(chart_module, "logger", chart_logger)

    class ChartStore:
        def ensure_initialized(self) -> None:
            pass

        def list_chart_subscriptions(self, **kwargs: Any) -> list[dict[str, Any]]:
            return [{"id": "chart-1", "source": "douban", "chart_key": "movie-hot", "name": "热门"}]

    chart_service = ChartSubscriptionService(
        {},
        ChartStore(),
        SimpleNamespace(),
        douban_client=SimpleNamespace(),
        tmdb_client=SimpleNamespace(),
        discover_service=SimpleNamespace(),
    )
    chart_service._execute_chart = lambda chart, force=False, run_after_sync=None: {  # type: ignore[method-assign]
        "log": {
            "chart_id": chart["id"],
            "status": "success",
            "items_total": 3,
            "items_new": 1,
            "subscriptions_created": 2,
            "transferred_count": 0,
        },
        "subscriptions": [{"id": "s1"}, {"id": "s2"}],
    }
    chart_result = chart_service.sync(force=True)
    assert chart_result["summary"]["subscriptions_created"] == 2
    chart_text = chart_logger.all_text()
    assert "榜单同步汇总" in chart_text
    assert "rules=1" in chart_text
    assert "success=1" in chart_text
    assert "failed=0" in chart_text
    assert "subscriptions_created=2" in chart_text

    sub_logger = RecordingLogger()
    monkeypatch.setattr(subscription_module, "logger", sub_logger)

    class SubStore:
        def ensure_initialized(self) -> None:
            pass

        def list_subscriptions(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
            return [{"id": "sub-1", "enabled": True, "status": "active", "title": "示例订阅"}], 1

        def get_subscription(self, sid: str) -> dict[str, Any]:
            return {"id": sid, "enabled": True, "status": "active", "title": "示例订阅"}

    sub_service = SubscriptionService({}, SubStore(), SimpleNamespace(), SimpleNamespace())
    sub_service._run_one = lambda sub, force=False, auto_transfer=None: {  # type: ignore[method-assign]
        "sub_id": sub["id"],
        "searched": 2,
        "matched": 1,
        "transferred": 1,
        "hits": [],
        "errors": [],
        "status": "success",
    }
    aggregate = sub_service.run_all(force=True)
    assert aggregate["total_matched"] == 1
    sub_text = sub_logger.all_text()
    assert "订阅执行汇总" in sub_text
    assert "rules=1" in sub_text
    assert "success=1" in sub_text
    assert "failed=0" in sub_text
    assert "matched=1" in sub_text
    assert "transferred=1" in sub_text


def test_browse_local_logs_counts_without_exposing_path(monkeypatch, tmp_path: Path):
    fake_logger = RecordingLogger()
    monkeypatch.setattr(panhub_module, "_LOGGER", fake_logger)
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data-browse"))
    config, cookie_secret, _sign = _init_config(tmp_path)
    instance = PanHub()
    try:
        instance.init_plugin(config)
        fake_logger.records.clear()
        local_root = tmp_path / "private-local-dir"
        (local_root / "子目录A").mkdir(parents=True)
        (local_root / "子目录B").mkdir(parents=True)
        response = instance.api_browse_local(str(local_root))
        assert response["code"] == 0
        assert response["data"]["dirs"]
        text = fake_logger.all_text()
        assert "op=local_browse" in text
        assert "items=2" in text
        assert "private-local-dir" not in text
        assert str(tmp_path) not in text
        assert cookie_secret not in text
    finally:
        instance.stop_service()
