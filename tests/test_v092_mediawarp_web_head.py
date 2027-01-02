# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.9.2：MediaWarp 关闭冲突模块、隐藏共同观影悬浮广告并避免同步脚本阻塞首屏。"""
from __future__ import annotations

from pathlib import Path

from panhub.gateway.mediawarp import (
    MEDIAWARP_WEB_HEAD_CSP_ID,
    MEDIAWARP_WEB_HEAD_STYLE_ID,
    MediaWarpConfigRenderer,
    MediaWarpManager,
)


def _legacy_panhub_config() -> dict:
    return {
        "Port": 9099,
        "MediaServer": {"Type": "Emby", "ADDR": "http://emby.offline.test:8096", "AUTH": "key"},
        "Web": {
            "Enable": True,
            "Custom": True,
            "Index": False,
            "Head": "",
            "Crx": True,
            "ActorPlus": True,
            "FanartShow": True,
            "ExternalPlayerUrl": True,
            "Danmaku": False,
            "VideoTogether": True,
        },
    }


def test_v092_defaults_disable_crx_actorplus_fanart_and_keep_videotogether():
    renderer = MediaWarpConfigRenderer({"enabled": True, "listen_port": 9099})
    web = renderer.default_config()["Web"]
    assert web["Crx"] is False
    assert web["ActorPlus"] is False
    assert web["FanartShow"] is False
    assert web["ExternalPlayerUrl"] is True
    assert web["VideoTogether"] is True

    head = web["Head"]
    assert MEDIAWARP_WEB_HEAD_STYLE_ID in head
    assert MEDIAWARP_WEB_HEAD_CSP_ID in head
    for selector in (
        "#videoTogetherLoading",
        "#videoTogetherLoadingwrap",
        "#videoTogetherSamllIcon",
        "#VideoTogetherWrapper",
        "#videoTogetherFlyPannel",
    ):
        assert selector in head
    assert "display:none!important" in head
    assert "script-src-elem" in head
    assert "2gether.video" not in head
    assert "__panhubVtAsyncLoader" in head
    assert "AbortController" in head

    yaml_text = renderer.render()
    assert "Crx: false" in yaml_text
    assert "ActorPlus: false" in yaml_text
    assert "FanartShow: false" in yaml_text
    assert "VideoTogether: true" in yaml_text
    assert MEDIAWARP_WEB_HEAD_STYLE_ID in yaml_text


def test_v092_migrates_legacy_existing_config_without_losing_videotogether():
    renderer = MediaWarpConfigRenderer({"enabled": True, "listen_port": 9099})
    built = renderer.build_config(existing=_legacy_panhub_config())
    web = built["Web"]
    assert web["Crx"] is False
    assert web["ActorPlus"] is False
    assert web["FanartShow"] is False
    assert web["VideoTogether"] is True
    assert web["ExternalPlayerUrl"] is True
    assert MEDIAWARP_WEB_HEAD_STYLE_ID in web["Head"]
    assert web["Head"].count(MEDIAWARP_WEB_HEAD_STYLE_ID) == 1

    # 既有配置已是新模板时重复渲染保持幂等，不重复拼接 Head。
    built_again = renderer.build_config(existing=built)
    assert built_again["Web"]["Head"] == web["Head"]
    assert built_again["Web"]["Crx"] is False


def test_v092_explicit_overrides_and_custom_head_are_respected():
    renderer = MediaWarpConfigRenderer({
        "enabled": True,
        "listen_port": 9099,
        "overrides": {
            "Web": {
                "Head": '<script src="/custom/legacy.js"></script>',
                "Crx": True,
                "VideoTogether": False,
            },
        },
    })
    built = renderer.build_config(existing=_legacy_panhub_config())
    web = built["Web"]
    assert web["Crx"] is True
    assert web["ActorPlus"] is False
    assert web["FanartShow"] is False
    assert web["VideoTogether"] is False
    assert '<script src="/custom/legacy.js"></script>' in web["Head"]
    assert MEDIAWARP_WEB_HEAD_STYLE_ID in web["Head"]
    assert MEDIAWARP_WEB_HEAD_CSP_ID in web["Head"]


def test_v092_manager_render_config_applies_web_hardening(tmp_path: Path):
    cfg_dir = tmp_path / "mediawarp"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.yaml").write_text(
        "\n".join([
            "Port: 9099",
            "Web:",
            "  Head: \"\"",
            "  Crx: true",
            "  ActorPlus: true",
            "  FanartShow: true",
            "  VideoTogether: true",
        ]) + "\n",
        encoding="utf-8",
    )
    manager = MediaWarpManager(
        {
            "enabled": True,
            "managed": False,
            "listen_port": 9099,
            "config_dir": str(cfg_dir),
        },
        http_probe=lambda url, timeout=None: True,
        auto_restart=False,
    )
    rendered = manager.render_config()
    assert "Crx: false" in rendered
    assert "ActorPlus: false" in rendered
    assert "FanartShow: false" in rendered
    assert "VideoTogether: true" in rendered
    assert MEDIAWARP_WEB_HEAD_STYLE_ID in rendered
    assert "#VideoTogetherWrapper" in rendered
