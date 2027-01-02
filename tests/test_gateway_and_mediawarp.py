# SPDX-License-Identifier: GPL-3.0-or-later
"""302 直链网关与 MediaWarp 渲染/托管离线测试。"""
from __future__ import annotations

import os
import stat
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from panhub.core import AuthSession, CloudFile, DirectLink, GatewayConfig, ProviderError
from panhub.gateway import DirectLinkGateway, MediaWarpConfigRenderer, MediaWarpManager


# ---------------------------------------------------------------------------
# DirectLinkGateway
# ---------------------------------------------------------------------------
class CountingProvider:
    provider_id = "p115"

    def __init__(self, link_url: str = "https://offline.invalid/real-link"):
        self.calls: list[dict[str, Any]] = []
        self.link_url = link_url

    def get_direct_link(self, session, file, *, user_agent=None):
        self.calls.append({"file_id": file.file_id, "pickcode": file.pickcode, "user_agent": user_agent})
        return DirectLink(url=self.link_url, expires_at=123456, user_agent=user_agent,
                          headers={"User-Agent": user_agent or "default"})


def _gateway(**kwargs) -> DirectLinkGateway:
    clock = kwargs.pop("clock", None)
    mono = kwargs.pop("monotonic_clock", None)
    return DirectLinkGateway(
        GatewayConfig(enabled=True, public_base_url="https://media.offline.test",
                      sign_secret="offline-sign-secret", token_ttl_seconds=300,
                      link_cache_ttl_seconds=180, cache_max_entries=100),
        clock=clock,
        monotonic_clock=mono,
        **kwargs,
    )


def test_gateway_hmac_sign_verify_tamper_expiry_and_url():
    now = [1000.0]
    gw = _gateway(clock=lambda: now[0])
    token = gw.issue_token("p115", "acc1", "f1", pickcode="pc1", user_agent="UA-1")
    assert gw.verify_signature(token) is True
    payload = gw.parse_token(token)
    assert payload is not None
    assert payload["p"] == "p115" and payload["a"] == "acc1" and payload["f"] == "f1"
    assert payload["pc"] == "pc1"
    assert payload["exp"] == 1300
    assert "ua" in payload and len(payload["ua"]) == 16
    assert gw.token_payload(token) == payload

    # 完整 URL 形式也可验签
    url = gw.build_strm_url("p115", "acc1", "f1", pickcode="pc1")
    assert url.startswith("https://media.offline.test/api/v1/plugin/PanHub/direct-link/")
    assert gw.verify_signature(url) is True
    assert gw.token_payload(url)["f"] == "f1"

    # 篡改载荷 / 签名被拒绝
    encoded, signature = token.split(".")
    tampered_payload = encoded[:-1] + ("A" if encoded[-1] != "A" else "B")
    assert gw.verify_signature(f"{tampered_payload}.{signature}") is False
    assert gw.verify_signature(f"{encoded}.{'A' * len(signature)}") is False
    assert gw.verify_signature("not-a-token") is False
    assert gw.verify_signature("") is False
    assert gw.verify_signature(f"{encoded}.{signature}.extra") is False
    assert gw.parse_token(f"{encoded}.{signature}", verify=True) is not None
    assert gw.parse_token(f"{tampered_payload}.{signature}") is None
    # 使用错误密钥验签失败
    assert gw.verify_signature(token, secret="wrong-secret") is False

    # 过期拒绝
    assert gw.verify_signature(token, now=1299.0) is True
    assert gw.verify_signature(token, now=1300.0) is False
    assert gw.verify_signature(token, now=2000.0) is False
    assert gw.verify_signature(token, check_expiry=False, now=99999.0) is True
    now[0] = 1301.0
    assert gw.verify_signature(token) is False
    assert gw.token_payload(token) is None
    expired_issue = gw.issue_token("p115", "acc1", "f1", ttl_seconds=-10)
    assert gw.verify_signature(expired_issue) is False
    # 缺字段/非法 base64 载荷
    assert gw.parse_token("abc.def", verify=False) is None
    bad = gw._sign("!!!!")
    assert gw.parse_token(f"!!!!.{bad}", verify=False) is None

    # 状态中不泄露签名密钥
    status = gw.status()
    assert status["sign_secret_configured"] is True
    assert "offline-sign-secret" not in str(status)
    assert gw.sign_secret == "offline-sign-secret"
    with pytest.raises(ValueError):
        gw.set_sign_secret("")
    gw.set_sign_secret("new-secret")
    assert gw.verify_signature(token) is False


def test_gateway_cache_hit_ua_differentiation_expiry_and_cleanup():
    mono = [100.0]
    provider = CountingProvider()
    gw = DirectLinkGateway(
        {"enabled": True, "sign_secret": "s", "link_cache_ttl_seconds": 60, "cache_max_entries": 100},
        providers={("p115", "acc1"): provider},
        monotonic_clock=lambda: mono[0],
        clock=lambda: 1000.0,
    )
    first = gw.resolve_direct_link("p115", "acc1", "f1", pickcode="pc1", user_agent="UA-A")
    second = gw.resolve_direct_link("p115", "acc1", "f1", pickcode="pc1", user_agent="UA-A")
    assert first is second
    assert len(provider.calls) == 1
    stats = gw.cache_stats()
    assert stats["entries"] == 1
    assert stats["hits"] == 1 and stats["misses"] == 1
    assert stats["hit_rate"] == 0.5
    assert gw.get_cache_stats() == stats

    # 按 UA 区分缓存
    third = gw.resolve_direct_link("p115", "acc1", "f1", pickcode="pc1", user_agent="UA-B")
    assert third is not first
    assert len(provider.calls) == 2
    assert provider.calls[1]["user_agent"] == "UA-B"
    # 按 pickcode 区分缓存
    gw.resolve_direct_link("p115", "acc1", "f1", pickcode="pc2", user_agent="UA-A")
    assert len(provider.calls) == 3
    assert gw.cache_stats()["entries"] == 3

    # 超过 TTL 后重新命中 miss 并重新解析
    mono[0] += 61.0
    refetched = gw.resolve_direct_link("p115", "acc1", "f1", pickcode="pc1", user_agent="UA-A")
    assert len(provider.calls) == 4
    assert refetched.url == provider.link_url

    # cleanup_cache 清理过期条目
    mono[0] += 61.0
    removed = gw.cleanup_cache()
    assert removed == 3
    assert gw.cache_stats()["entries"] == 0
    assert gw.clean_expired() == 0

    # 清空缓存
    gw.resolve_direct_link("p115", "acc1", "f2", user_agent="UA-A")
    assert gw.clear_cache() == 1
    assert gw.cache_stats()["entries"] == 0

    # 未知驱动报错
    with pytest.raises(ProviderError, match="not available"):
        gw.resolve_direct_link("p115", "missing", "f9")


def test_gateway_cache_lru_and_disabled_cache():
    mono = [0.0]
    provider = CountingProvider()
    gw = DirectLinkGateway(
        {"enabled": True, "sign_secret": "s", "cache_max_entries": 2, "link_cache_ttl_seconds": 30},
        providers={("p115", "acc1"): provider},
        monotonic_clock=lambda: mono[0],
    )
    gw.resolve_direct_link("p115", "acc1", "f1")
    gw.resolve_direct_link("p115", "acc1", "f2")
    # 访问 f1 刷新 LRU，再写入 f3 淘汰 f2
    gw.resolve_direct_link("p115", "acc1", "f1")
    gw.resolve_direct_link("p115", "acc1", "f3")
    assert gw.cache_stats()["entries"] == 2
    calls_before = len(provider.calls)
    gw.resolve_direct_link("p115", "acc1", "f1")
    assert len(provider.calls) == calls_before  # f1 仍在缓存
    gw.resolve_direct_link("p115", "acc1", "f2")
    assert len(provider.calls) == calls_before + 1  # f2 已被淘汰

    # 关闭缓存（ttl=0）
    no_cache = DirectLinkGateway(
        {"enabled": True, "link_cache_ttl_seconds": 0},
        providers={("p115", "acc1"): provider},
    )
    no_cache.resolve_direct_link("p115", "acc1", "f1")
    no_cache.resolve_direct_link("p115", "acc1", "f1")
    assert len(provider.calls) == calls_before + 3
    assert no_cache.cache_stats()["entries"] == 0

    # 驱动返回字符串/字典也能归一化
    class StrProvider:
        provider_id = "p115"
        def get_direct_link(self, session, file, *, user_agent=None):
            return "https://offline.invalid/str"
    assert gw._coerce_direct_link("https://x", "UA").url == "https://x"
    assert gw._coerce_direct_link({"url": "https://d", "expires_at": 1}, "UA").expires_at == 1
    assert gw._coerce_direct_link(StrProvider().get_direct_link(None, None), "UA").url.endswith("/str")
    with pytest.raises(ProviderError):
        gw._coerce_direct_link(123, "UA")


# ---------------------------------------------------------------------------
# MediaWarpConfigRenderer
# ---------------------------------------------------------------------------
def test_mediawarp_renderer_render_features_and_masking():
    cfg = {
        "enabled": True,
        "base_url": "http://127.0.0.1:9099",
        "config_dir": "/tmp/mediawarp",
        "overrides": {
            "proxy": {"emby_url": "http://emby.offline.test:8096", "emby_api_key": "secret-emby-token"},
            "strm": {"enable": True, "direct_link": True, "url_mode": "302"},
            "custom": {"external_player": {"enable": True}, "video_together": {"enable": True}},
        },
    }
    renderer = MediaWarpConfigRenderer(cfg)
    defaults = renderer.default_config()
    assert defaults["Port"] == 9099
    assert set(defaults) >= {
        "Port", "MediaServer", "Logger", "Web", "ClientFilter",
        "HTTPStrm", "AlistStrm", "Subtitle",
    }
    assert defaults["HTTPStrm"]["Enable"] is True
    assert defaults["MediaServer"] == {"Type": "Emby", "ADDR": "", "AUTH": ""}

    yaml_text = renderer.render(overrides={
        "emby_url": "http://emby.offline.test:8096",
        "emby_proxy_url": "http://media.offline.test:8096",
        "listen_port": 9100,
        "external_player_enable": True,
        "video_together_enable": True,
        "MediaServer": {"Type": "Emby", "AUTH": "emby-api-key-value"},
    })
    assert "Port: 9100" in yaml_text
    assert 'ADDR: "http://emby.offline.test:8096"' in yaml_text
    assert 'AUTH: "emby-api-key-value"' in yaml_text
    assert "ExternalPlayerUrl: true" in yaml_text
    assert "VideoTogether: true" in yaml_text
    assert "HTTPStrm:" in yaml_text
    assert "AlistStrm:" in yaml_text
    assert "emby-api-key-value" in yaml_text

    preview = renderer.render_preview(overrides={
        "MediaServer": {"ADDR": "http://emby.offline.test:8096", "AUTH": "emby-api-key-value"},
        "AlistStrm": {"Enable": True, "List": [{"ADDR": "http://alist.offline.test:5244", "Password": "super-secret-password"}]},
    })
    assert "emby-api-key-value" not in preview
    assert "super-secret-password" not in preview
    assert 'AUTH: "***"' in preview
    assert 'Password: "***"' in preview

    # 旧版扁平开关兼容映射
    flat = renderer.build_config({"external_player_enable": False, "video_together_enable": False})
    assert flat["Web"]["ExternalPlayerUrl"] is False
    assert flat["Web"]["VideoTogether"] is False

    # 渲染结果确定性哈希
    text = renderer.render()
    assert renderer.render() == text
    assert renderer.config_hash(text).startswith("sha256:")
    assert renderer.config_hash(text) == renderer.config_hash(text)
    assert renderer.render_yaml() == text
    assert text.endswith("\n")


# ---------------------------------------------------------------------------
# MediaWarpManager
# ---------------------------------------------------------------------------
class FakeProcess:
    _next_pid = 4000

    def __init__(self, cmd, cwd=None, **kwargs):
        FakeProcess._next_pid += 1
        self.pid = FakeProcess._next_pid
        self.cmd = cmd
        self.cwd = cwd
        self.kwargs = kwargs
        self.returncode = None
        self.terminated = False
        self.killed = False
        self.stdout = None
        self.stderr = None
        self.stdin = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


def _make_executable(path: Path, body: str = "#!/bin/sh\necho 'mediawarp 1.0.0'\n") -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def test_mediawarp_manager_binary_detection_and_platform(tmp_path: Path):
    exe = _make_executable(tmp_path / "mediawarp-bin")
    non_exec = tmp_path / "noexec"
    non_exec.write_text("#!/bin/sh\n", encoding="utf-8")
    non_exec.chmod(0o644)

    manager = MediaWarpManager({"enabled": True, "managed": False, "binary_path": str(exe),
                                "config_dir": str(tmp_path / "cfg")})
    assert manager.validate_binary() is True
    assert manager.validate_binary(str(non_exec)) is False
    assert manager.validate_binary(str(tmp_path / "missing")) is False
    assert manager.validate_binary("") is False

    platform_info = MediaWarpManager.detect_platform()
    assert platform_info["os"] in {"linux", "darwin", "windows"} or platform_info["os"]
    assert platform_info["arch"] in {"amd64", "arm64", "arm", "386"} or platform_info["arch"]

    info = manager.binary_info()
    assert info["binary_valid"] is True
    assert info["binary_path"] == str(exe)
    assert info["resolved_binary"] == str(exe.resolve())
    assert info["platform"]["os"] == platform_info["os"]

    # 无二进制路径
    empty = MediaWarpManager({})
    assert empty.validate_binary() is False
    assert empty.binary_info()["resolved_binary"] == ""

    # 配置目录校验与渲染/写入
    cfg_dir = tmp_path / "cfg"
    writer = MediaWarpManager({"enabled": True, "managed": False,
                               "config_dir": str(cfg_dir), "binary_path": str(exe),
                               "overrides": {"server": {"port": 9200}}})
    assert writer.validate_config_dir() is True
    assert writer.config_path() == cfg_dir / "config.yaml"
    apply_result = writer.apply_config({"proxy": {"emby_url": "http://emby.offline.test"}}, write_file=True)
    assert apply_result["written"] is True
    assert apply_result["error"] is None
    assert apply_result["path"] == str((cfg_dir / "config.yaml").resolve())
    text = (cfg_dir / "config.yaml").read_text(encoding="utf-8")
    assert "Port: 9200" in text
    assert 'ADDR: "http://emby.offline.test"' in text
    assert writer.status()["config_hash"].startswith("sha256:")

    dry = writer.apply_config(write_file=False)
    assert dry["written"] is False
    assert dry["error"] is None
    auto_dir = tmp_path / "auto-data"
    auto_writer = MediaWarpManager(
        {"enabled": True, "managed": False, "binary_path": str(exe)},
        data_dir=auto_dir,
    )
    assert auto_writer.config_dir == str(auto_dir / "mediawarp")
    auto_result = auto_writer.apply_config()
    assert auto_result["written"] is True
    assert (auto_dir / "mediawarp" / "config.yaml").exists()

    # 无托管时 start 仅启用；版本读取本地脚本
    assert writer.start() is True
    assert writer.enabled is True
    assert writer.version() == "mediawarp 1.0.0"
    assert writer.stop() is True


def test_mediawarp_manager_process_lifecycle_health_and_restart(tmp_path: Path):
    exe = _make_executable(tmp_path / "mediawarp")
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    spawned: list[FakeProcess] = []

    def factory(cmd, cwd=None, **kwargs):
        proc = FakeProcess(cmd, cwd=cwd, **kwargs)
        spawned.append(proc)
        return proc

    probes = [True]
    probe_calls = []

    def probe(url, timeout=None):
        probe_calls.append((url, timeout))
        return probes[0]

    manager = MediaWarpManager(
        {"enabled": True, "managed": True, "binary_path": str(exe),
         "config_dir": str(cfg_dir), "base_url": "http://127.0.0.1:9099"},
        process_factory=factory,
        http_probe=probe,
        auto_restart=False,
        health_timeout=0.2,
        stop_timeout=0.2,
    )
    assert manager.health_check() is True  # 注入探测返回 True
    assert probe_calls

    # 启动进程
    assert manager.start() is True
    assert len(spawned) == 1
    assert spawned[0].cmd[0] == str(exe)
    # 配置存在时附加 -c 参数
    assert manager.apply_config({"server": {"port": 9099}})["written"] is True
    status = manager.status()
    assert status["running"] is True
    assert status["managed"] is True
    assert status["enabled"] is True
    assert status["pid"] == spawned[0].pid
    assert status["state"] == "healthy"
    assert status["reachable"] is True
    assert status["binary_valid"] is True
    assert status["platform"]["os"]

    # 健康检查失败时的状态映射
    probes[0] = {"status_code": 503}
    assert manager.health_check() is False
    probes[0] = {"ok": False}
    assert manager.health_check() is False
    probes[0] = {"status": 200}
    assert manager.health_check() is True
    probes[0] = 200
    assert manager.health_check() is True
    probes[0] = lambda: True  # 不应被调用
    probes[0] = True
    assert manager.health_check() is True
    probes[0] = {"weird": True}
    assert manager.health_check() is True
    # 健康探测异常时优雅返回 False
    manager.http_probe = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down"))
    assert manager.health_check() is False
    assert "health check failed" in (manager._last_error or "")
    manager.http_probe = probe

    # 重复 start 不重复拉起
    assert manager.start() is True
    assert len(spawned) == 1

    # 重启：终止旧进程并拉起新进程
    assert manager.restart() is True
    assert spawned[0].terminated is True
    assert len(spawned) == 2
    assert manager.status()["running"] is True

    # 优雅停止
    assert manager.stop() is True
    assert spawned[1].terminated is True
    assert manager.status()["running"] is False
    assert manager.status()["pid"] is None
    assert manager.stop_service() is True

    # 二进制缺失时启动失败
    bad = MediaWarpManager({"enabled": True, "managed": True, "binary_path": str(tmp_path / "missing")},
                           process_factory=factory, data_dir=tmp_path / "bad-data")
    assert bad.start() is False
    assert "binary" in (bad.status()["last_error"] or "")

    # 工厂返回 None 启动失败
    none_mgr = MediaWarpManager({"enabled": True, "managed": True, "binary_path": str(exe)},
                                process_factory=lambda *a, **k: None, data_dir=tmp_path / "none-data")
    assert none_mgr.start() is False

    # 无 base_url 时通过进程存活判断健康
    no_url = MediaWarpManager({"enabled": True, "managed": True, "binary_path": str(exe)},
                              process_factory=factory, auto_restart=False, stop_timeout=0.2,
                              data_dir=tmp_path / "no-url-data")
    assert no_url.health_check() is False
    assert no_url.start() is True
    assert no_url.health_check() is True
    assert no_url.status()["state"] == "healthy"
    no_url.stop()


def test_mediawarp_manager_watchdog_auto_restart(tmp_path: Path):
    exe = _make_executable(tmp_path / "mediawarp")
    spawned: list[FakeProcess] = []

    def factory(cmd, cwd=None, **kwargs):
        proc = FakeProcess(cmd, cwd=cwd, **kwargs)
        spawned.append(proc)
        return proc

    manager = MediaWarpManager(
        {"enabled": True, "managed": True, "binary_path": str(exe)},
        process_factory=factory,
        auto_restart=True,
        watchdog_interval=0.03,
        restart_backoff_base=0.01,
        stop_timeout=0.2,
        data_dir=tmp_path / "watchdog-data",
    )
    try:
        assert manager.start() is True
        assert len(spawned) == 1
        # 模拟进程异常退出，守护线程应自动拉起
        spawned[0].returncode = 1
        deadline = time.time() + 2.0
        while time.time() < deadline and len(spawned) < 2:
            time.sleep(0.01)
        assert len(spawned) >= 2
        assert manager.status()["restarts"] >= 1
        assert manager.status()["running"] is True
    finally:
        manager.stop()
    assert spawned[-1].terminated is True

    # 上下文管理器自动启停
    with MediaWarpManager({"enabled": True, "managed": True, "binary_path": str(exe)},
                          process_factory=factory, auto_restart=False, stop_timeout=0.2,
                          data_dir=tmp_path / "ctx-data") as mgr:
        assert mgr.status()["running"] is True
    assert mgr.status()["running"] is False
