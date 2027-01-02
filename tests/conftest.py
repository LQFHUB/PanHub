# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub 离线 pytest 公共配置：注入插件包路径，确保无外部网络依赖。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ROOT = REPO_ROOT / "plugins.v3" / "panhub"
PLUGINS_V3 = REPO_ROOT / "plugins.v3"

for _path in (str(PLUGINS_V3), str(PLUGIN_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)


@pytest.fixture
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def plugin_root() -> Path:
    return PLUGIN_ROOT


@pytest.fixture
def strm_root(tmp_path: Path) -> Path:
    path = tmp_path / "strm"
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture(autouse=True)
def _stub_global_link_checker(monkeypatch):
    """离线测试环境默认将全局验活器桩为 unknown，避免订阅用例访问外网。

    需要验证真实过滤行为的用例可自行 monkeypatch ``link_checker`` 为内存实现。
    """
    try:
        from panhub.search.link_check import link_checker
    except Exception:
        yield
        return
    monkeypatch.setattr(
        link_checker,
        "check",
        lambda links: [{"status": "unknown", "reason": "离线测试"} for _ in links],
    )
    yield
