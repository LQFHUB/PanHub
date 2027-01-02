# SPDX-License-Identifier: GPL-3.0-or-later
"""MediaWarp 自动发现二进制、独立配置目录、启动前渲染与配置变更自动重载测试。"""
from __future__ import annotations

import stat
from pathlib import Path
from typing import Any

import pytest

import panhub as panhub_module
from panhub import PanHub
from panhub.core import host_emby
from panhub.gateway import MediaWarpManager


HOST_EMBY_KEY = "autostart-host-emby-key-0001"


class RecordingLogger:
    """记录 MediaWarp 托管器日志的轻量假日志器。"""

    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def _record(self, level: str, msg: Any, *args: Any, **kwargs: Any) -> None:
        text = str(msg) % args if args else str(msg)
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
        return [text for lvl, text in self.records if level is None or lvl == level]


class FakeProcess:
    _next_pid = 7000

    def __init__(self, cmd: list[str], cwd: str | None = None, **kwargs: Any) -> None:
        FakeProcess._next_pid += 1
        self.pid = FakeProcess._next_pid
        self.cmd = list(cmd)
        self.cwd = cwd
        self.kwargs = kwargs
        self.returncode = None
        self.terminated = False
        self.killed = False
        self.stdout = None
        self.stderr = None
        self.stdin = None

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int | None:
        return self.returncode


def _make_executable(path: Path, body: str = "#!/bin/sh\necho 'mediawarp 1.0.0'\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _host_servers() -> list[dict[str, Any]]:
    return [
        {
            "name": "EmbyA",
            "host": "http://emby-a.offline.test:8096",
            "apikey": HOST_EMBY_KEY,
            "play_host": "https://emby-a-play.offline.test",
            "enabled": True,
        }
    ]


# ---------------------------------------------------------------------------
# 1. binary_path 为空时自动探测（数据目录 / 标准插件目录 / PATH）
# ---------------------------------------------------------------------------
def test_mediawarp_auto_discovers_binary_from_data_dir_and_standard_plugin_dir(tmp_path: Path):
    data_dir = tmp_path / "data" / "plugins" / "PanHub"
    local_bin = _make_executable(data_dir / "MediaWarp")
    manager = MediaWarpManager({"enabled": True, "managed": True}, data_dir=data_dir)
    assert manager.binary_path == str(local_bin)
    assert manager.validate_binary() is True

    # 与 PanHub 数据目录同级的独立 MediaWarp 标准插件目录
    sibling_root = tmp_path / "container" / "plugins"
    panhub_data = sibling_root / "PanHub"
    panhub_data.mkdir(parents=True)
    plugin_bin = _make_executable(sibling_root / "mediawarp" / "MediaWarp")
    sibling_manager = MediaWarpManager({"enabled": True, "managed": True}, data_dir=panhub_data)
    assert sibling_manager.binary_path == str(plugin_bin)
    assert sibling_manager.validate_binary() is True

    # 配置显式 binary_path 优先且非法时不会被自动探测覆盖
    explicit_missing = str(tmp_path / "missing-MediaWarp")
    explicit = MediaWarpManager(
        {"enabled": True, "managed": True, "binary_path": explicit_missing},
        data_dir=data_dir,
    )
    assert explicit.binary_path == explicit_missing
    assert explicit.validate_binary() is False


def test_mediawarp_auto_discovers_binary_from_path_and_env_data_dir(monkeypatch, tmp_path: Path):
    path_bin = tmp_path / "bin"
    which_exe = _make_executable(path_bin / "mediawarp")
    monkeypatch.setenv("PATH", f"{path_bin}:/usr/bin:/bin")
    # 使用空目录作为 data_dir，避免本地文件抢先命中
    empty_data = tmp_path / "empty-data"
    manager = MediaWarpManager({"enabled": True, "managed": True}, data_dir=empty_data)
    assert manager.binary_path == str(which_exe)

    env_data = tmp_path / "env-data"
    monkeypatch.setenv("PANHUB_DATA_DIR", str(env_data))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    env_manager = MediaWarpManager({"enabled": True, "managed": True})
    assert env_manager.config_dir == str(env_data / "mediawarp")
    assert env_manager.binary_path == ""


# ---------------------------------------------------------------------------
# 2. config_dir 为空时自动使用 PanHub 专属隔离目录，不覆盖旧插件配置
# ---------------------------------------------------------------------------
def test_mediawarp_default_config_dir_is_isolated_and_auto_created(tmp_path: Path):
    data_dir = tmp_path / "plugins" / "PanHub"
    legacy_dir = tmp_path / "plugins" / "mediawarp"
    legacy_dir.mkdir(parents=True)
    legacy_config = legacy_dir / "config.yaml"
    legacy_config.write_text("Port: 18888\nMediaServer:\n  ADDR: http://legacy.offline.test\n", encoding="utf-8")
    legacy_before = legacy_config.read_text(encoding="utf-8")

    exe = _make_executable(data_dir / "MediaWarp")
    manager = MediaWarpManager(
        {"enabled": True, "managed": False, "binary_path": str(exe)},
        data_dir=data_dir,
    )
    assert manager.config_dir == str(data_dir / "mediawarp")
    assert manager.config_dir != str(legacy_dir)
    assert not (data_dir / "mediawarp").exists()

    result = manager.apply_config(write_file=True)
    assert result["written"] is True
    assert result["error"] is None
    target = data_dir / "mediawarp" / "config.yaml"
    assert target.exists()
    assert result["path"] == str(target.resolve())
    assert legacy_config.read_text(encoding="utf-8") == legacy_before
    assert "18888" not in target.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 3. 启动前自动渲染 config.yaml（端口 / 宿主 Emby / STRM 前缀 / FinalURL）
# ---------------------------------------------------------------------------
def test_mediawarp_start_writes_config_yaml_before_spawning(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: _host_servers())
    data_dir = tmp_path / "data"
    exe = _make_executable(data_dir / "MediaWarp")
    logger = RecordingLogger()
    spawned: list[FakeProcess] = []
    config_at_spawn: list[str] = []

    def factory(cmd: list[str], cwd: str | None = None, **kwargs: Any) -> FakeProcess:
        config_file = Path(cwd) / "config.yaml"
        config_at_spawn.append(config_file.read_text(encoding="utf-8"))
        proc = FakeProcess(cmd, cwd=cwd, **kwargs)
        spawned.append(proc)
        return proc

    manager = MediaWarpManager(
        {
            "enabled": True,
            "managed": True,
            "listen_port": 9333,
            "strm_mappings": [{"local_path": "/media/strm/panhub-auto"}],
            "cascade_delete": {"hardlink_roots": ["/media/link/panhub-auto"]},
        },
        data_dir=data_dir,
        process_factory=factory,
        auto_restart=False,
        startup_check_delay=0.01,
        logger=logger,
    )
    try:
        assert manager.start() is True
        assert len(spawned) == 1
        assert spawned[0].cmd[0] == str(exe)
        assert "-config" in spawned[0].cmd
        assert spawned[0].cmd[spawned[0].cmd.index("-config") + 1].endswith("config.yaml")
        assert spawned[0].cwd == str(data_dir / "mediawarp")
        assert config_at_spawn, "启动子进程前应已写入 config.yaml"
        text = config_at_spawn[0]
        assert "Port: 9333" in text
        assert 'ADDR: "http://emby-a.offline.test:8096"' in text
        assert f'AUTH: "{HOST_EMBY_KEY}"' in text
        assert "FinalURL: true" in text
        assert "/media/strm/panhub-auto" in text
        assert "/media/link/panhub-auto" in text
        status = manager.status()
        assert status["running"] is True
        assert status["config_dir"] == str(data_dir / "mediawarp")
        assert status["binary_path"] == str(exe)
        assert status["listen_port"] == 9333
        assert status["last_error"] is None
    finally:
        manager.stop()


# ---------------------------------------------------------------------------
# 4. 配置改端口自动重写 config.yaml 并重启进程
# ---------------------------------------------------------------------------
def test_mediawarp_config_change_rewrites_and_restarts_process(tmp_path: Path):
    exe = _make_executable(tmp_path / "bin" / "MediaWarp")
    cfg_dir = tmp_path / "cfg"
    spawned: list[FakeProcess] = []
    logger = RecordingLogger()

    def factory(cmd: list[str], cwd: str | None = None, **kwargs: Any) -> FakeProcess:
        proc = FakeProcess(cmd, cwd=cwd, **kwargs)
        spawned.append(proc)
        return proc

    manager = MediaWarpManager(
        {
            "enabled": True,
            "managed": True,
            "binary_path": str(exe),
            "config_dir": str(cfg_dir),
            "listen_port": 9099,
        },
        process_factory=factory,
        auto_restart=False,
        startup_check_delay=0.01,
        stop_timeout=0.2,
        logger=logger,
    )
    try:
        assert manager.start() is True
        assert len(spawned) == 1
        initial_text = (cfg_dir / "config.yaml").read_text(encoding="utf-8")
        assert "Port: 9099" in initial_text

        result = manager.apply_config({"listen_port": 9555}, write_file=True)
        assert result["written"] is True
        assert result["changed"] is True
        assert result["restarted"] is True
        assert len(spawned) == 2
        assert spawned[0].terminated is True
        assert spawned[1].cmd[1:] == ["-config", str((cfg_dir / "config.yaml").resolve())]
        new_text = (cfg_dir / "config.yaml").read_text(encoding="utf-8")
        assert "Port: 9555" in new_text
        assert "Port: 9099" not in new_text
        assert manager.status()["listen_port"] == 9555
        assert manager.status()["pid"] == spawned[1].pid

        # 相同配置重复应用不重启进程
        again = manager.apply_config({"listen_port": 9555}, write_file=True)
        assert again["written"] is True
        assert again["changed"] is False
        assert again["restarted"] is False
        assert len(spawned) == 2
    finally:
        manager.stop()


# ---------------------------------------------------------------------------
# 5. 缺失二进制时记录 warning / last_error，且不抛出异常
# ---------------------------------------------------------------------------
def test_mediawarp_missing_binary_logs_warning_and_records_last_error(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(MediaWarpManager, "binary_candidates", lambda self: [])
    logger = RecordingLogger()
    data_dir = tmp_path / "data"
    manager = MediaWarpManager(
        {"enabled": True, "managed": True, "listen_port": 9099},
        data_dir=data_dir,
        process_factory=lambda *a, **k: FakeProcess(list(a[0])),
        auto_restart=False,
        startup_check_delay=0.01,
        logger=logger,
    )
    try:
        assert manager.start() is False
        status = manager.status()
        assert status["running"] is False
        assert "binary" in (status["last_error"] or "")
        warnings = logger.messages("warning")
        assert warnings, "缺失二进制时必须通过 PanHub 统一日志记录 warning"
        assert any("MediaWarp" in text and "binary" in text for text in warnings)
        # 即使二进制缺失，启动前仍应渲染出默认独立的 config.yaml 供排查
        assert (data_dir / "mediawarp" / "config.yaml").exists()
    finally:
        manager.stop()


# ---------------------------------------------------------------------------
# 6. 插件 init_plugin / update_config / api_save_config 自动拉起与重载
# ---------------------------------------------------------------------------
def _install_fake_process(monkeypatch, spawned: list[FakeProcess]) -> None:
    def fake_create_process(self: MediaWarpManager, cmd: list[str]) -> FakeProcess:
        proc = FakeProcess(cmd, cwd=self.config_dir)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(MediaWarpManager, "_create_process", fake_create_process)
    monkeypatch.setattr(MediaWarpManager, "_verify_process_startup", lambda self, process: True)


def test_plugin_init_autostarts_mediawarp_and_rewrites_on_save(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: _host_servers())
    data_dir = Path(tmp_path / "data")
    exe = _make_executable(data_dir / "mediawarp" / "MediaWarp")
    spawned: list[FakeProcess] = []
    _install_fake_process(monkeypatch, spawned)

    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [{"local_path": "/media/strm/plugin-auto"}],
        "life_events": {"enabled": False},
        "gateway": {"enabled": True, "sign_secret": "s", "public_base_url": "https://media.offline.test"},
        "mediawarp": {
            "enabled": True,
            "managed": True,
            "listen_port": 9099,
            "binary_path": "",
            "config_dir": "",
        },
        "media_refresh": {"enabled": False},
    })
    try:
        assert instance._mediawarp is not None
        assert instance._mediawarp.binary_path == str(exe)
        assert instance._mediawarp.config_dir == str(data_dir / "mediawarp")
        assert len(spawned) == 1
        config_file = data_dir / "mediawarp" / "config.yaml"
        text = config_file.read_text(encoding="utf-8")
        assert "Port: 9099" in text
        assert f'AUTH: "{HOST_EMBY_KEY}"' in text
        assert "FinalURL: true" in text
        assert "/media/strm/plugin-auto" in text
        status = instance.api_mediawarp_status()["data"]
        assert status["running"] is True
        assert status["binary_valid"] is True
        assert status["last_error"] is None

        # 保存配置修改端口：停旧进程、重写 config.yaml、按新端口拉起新进程
        payload = instance._dump_config()
        payload["mediawarp"]["enabled"] = True
        payload["mediawarp"]["managed"] = True
        payload["mediawarp"]["listen_port"] = 9666
        saved = instance.api_save_config(payload)
        assert saved["code"] == 0, saved
        assert len(spawned) == 2
        assert spawned[0].terminated is True
        assert "Port: 9666" in config_file.read_text(encoding="utf-8")
        assert instance.api_mediawarp_status()["data"]["listen_port"] == 9666
        assert instance.api_mediawarp_status()["data"]["running"] is True
    finally:
        instance.stop_service()


def test_plugin_update_config_reloads_running_mediawarp(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: [])
    data_dir = Path(tmp_path / "data")
    _make_executable(data_dir / "MediaWarp")
    spawned: list[FakeProcess] = []
    _install_fake_process(monkeypatch, spawned)

    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {"enabled": True, "managed": True, "listen_port": 9400},
        "media_refresh": {"enabled": False},
    })
    try:
        assert len(spawned) == 1
        config_file = data_dir / "mediawarp" / "config.yaml"
        assert "Port: 9400" in config_file.read_text(encoding="utf-8")

        updated = dict(instance._dump_config())
        updated["mediawarp"] = {
            "enabled": True,
            "managed": True,
            "listen_port": 9500,
        }
        assert instance.update_config(updated) is True
        assert len(spawned) == 2
        assert spawned[0].terminated is True
        assert "Port: 9500" in config_file.read_text(encoding="utf-8")
        assert instance._mediawarp.status()["listen_port"] == 9500
        assert instance._mediawarp.status()["running"] is True
    finally:
        instance.stop_service()


def test_plugin_init_missing_mediawarp_binary_logs_warning_and_status_error(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(host_emby, "list_host_emby_servers", lambda: [])
    monkeypatch.setattr(MediaWarpManager, "binary_candidates", lambda self: [])
    logger = RecordingLogger()
    monkeypatch.setattr(panhub_module, "_LOGGER", logger)

    instance = PanHub()
    instance.init_plugin({
        "enabled": True,
        "accounts": [],
        "strm_mappings": [],
        "life_events": {"enabled": False},
        "mediawarp": {"enabled": True, "managed": True, "listen_port": 9099},
        "media_refresh": {"enabled": False},
    })
    try:
        status = instance.api_mediawarp_status()["data"]
        assert status["running"] is False
        assert status["state"] == "unhealthy"
        assert "binary" in (status["last_error"] or "")
        warnings = logger.messages("warning")
        assert any("MediaWarp" in text and "binary" in text for text in warnings)
        assert (Path(tmp_path / "data") / "mediawarp" / "config.yaml").exists()
    finally:
        instance.stop_service()
