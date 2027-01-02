# SPDX-License-Identifier: GPL-3.0-or-later
"""MoviePilot v3 插件入口、API 端到端离线测试与全仓安全卫生扫描。"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import pytest

import panhub as panhub_module
from panhub import PanHub
from panhub.core import (
    AuthCredential,
    AuthSession,
    ChangeEvent,
    ChangePage,
    CheckinResult,
    CloudFile,
    DirectLink,
    PageResult,
    PanHubConfig,
)
from panhub.providers.p115 import P115Provider


def _playwright_config(root: Path, *, include_mapping: bool = True) -> dict[str, Any]:
    config: dict[str, Any] = {
        "enabled": True,
        "accounts": [{
            "id": "acc1",
            "provider": "p115",
            "name": "离线账号",
            "enabled": True,
            "auth": {
                "type": "cookie",
                "cookie": "UID=100000001; CID=cid-offline-0001; SEID=seid-offline-0002",
                "user_agent": "",
            },
            "checkin": {"enabled": True, "cron": "10 8 * * *"},
        }],
        "strm_mappings": [{
            "id": "m1",
            "account_id": "acc1",
            "provider": "p115",
            "remote_path": "/media",
            "local_path": str(root),
            "media_type": "mixed",
            "extensions": [".mkv", ".mp4"],
            "recursive": True,
            "url_mode": "gateway_302",
            "conflict": "overwrite",
            "cleanup_orphan": False,
            "enabled": True,
        }] if include_mapping else [],
        "life_events": {"enabled": False},
        "gateway": {
            "enabled": True,
            "public_base_url": "https://media.offline.test",
            "sign_secret": "offline-plugin-sign-secret",
            "token_ttl_seconds": 300,
            "link_cache_ttl_seconds": 180,
        },
        "mediawarp": {
            "enabled": False,
            "managed": False,
            "base_url": "",
            "config_dir": "",
            "binary_path": "",
            "overrides": {
                "proxy": {
                    "enable": True,
                    "emby_url": "http://emby.offline.test:8096",
                    "emby_api_key": "sensitive-mediawarp-token",
                },
            },
        },
        "media_refresh": {"enabled": False, "debounce_seconds": 0},
    }
    return config


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "plugin-data"))
    root = tmp_path / "strm"
    root.mkdir()
    instance = PanHub()
    instance.init_plugin(_playwright_config(root))
    instance._test_strm_root = root  # type: ignore[attr-defined]
    instance._test_tmp_path = tmp_path  # type: ignore[attr-defined]
    try:
        yield instance
    finally:
        try:
            instance.stop_service()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 插件入口与 v3 扩展点
# ---------------------------------------------------------------------------
def test_plugin_instantiation_metadata_and_no_legacy_v2_attrs(monkeypatch, tmp_path):
    monkeypatch.setenv("PANHUB_DATA_DIR", str(tmp_path / "data"))
    instance = PanHub()
    assert instance.plugin_name == "PanHub 网盘影视中枢"
    assert instance.plugin_version == "0.8.10"
    assert instance.plugin_author == "LQFHUB"
    assert instance.plugin_icon == "https://raw.githubusercontent.com/LQFHUB/PanHub/main/icons/panhub.png"
    assert instance.get_state() is False
    assert not instance._initialized
    assert instance.get_service() == []
    assert instance.get_sidebar_nav() == []
    assert instance.get_dashboard_meta() == []
    assert instance.get_dashboard("overview") is None

    # 严禁声明已废弃的 v2 类属性
    for legacy in ("plugin_config_prefix", "auth_level", "plugin_label"):
        assert not hasattr(PanHub, legacy), f"不应声明废弃 v2 属性: {legacy}"
        assert not hasattr(instance, legacy)


def test_plugin_init_services_extensions_and_stop(plugin):
    instance = plugin
    assert instance.get_state() is True
    assert instance._initialized is True
    assert instance._store is not None
    assert instance._registry is not None
    assert instance._registry.get("p115") is not None
    assert instance._gateway is not None
    assert instance._media_refresh is not None
    assert instance._mediawarp is not None
    assert instance._strm_sync is not None
    assert instance._life_watcher is not None
    assert instance._qr_manager is not None
    assert (Path(instance._data_dir) / "panhub.db").exists()

    # 渲染模式与扩展点
    assert PanHub.get_render_mode() == ("vue", "dist/assets")
    assert instance.get_render_mode() == ("vue", "dist/assets")
    assert instance.get_page() is None
    form, default_config = instance.get_form()
    assert form is None
    assert isinstance(default_config, dict)
    assert "accounts" in default_config and "gateway" in default_config
    assert default_config["enabled"] is True

    sidebar = instance.get_sidebar_nav()
    assert isinstance(sidebar, list) and len(sidebar) == 3
    assert [item["nav_key"] for item in sidebar] == ["main", "search", "subscribe"]
    assert [(item["section"], item["permission"]) for item in sidebar] == [
        ("discovery", "discovery"),
        ("discovery", "discovery"),
        ("subscribe", "subscribe"),
    ]
    assert [item["title"] for item in sidebar] == ["影视榜单", "网盘搜索", "订阅管理"]
    assert not any(item.get("reserved") or item.get("disabled") for item in sidebar)

    meta = instance.get_dashboard_meta()
    assert {m["key"] for m in meta} == {"overview", "assets"}
    dashboard = instance.get_dashboard("overview")
    assert isinstance(dashboard, tuple) and len(dashboard) == 3
    layout, attrs, extra = dashboard
    assert layout["cols"] == 12 and attrs["key"] == "overview" and extra is None
    assert instance.get_dashboard("assets")[1]["key"] == "assets"
    assert instance.get_dashboard("unknown") is None

    services = instance.get_service()
    assert [s["id"] for s in services] == [
        "PanHub_FullSync", "PanHub_IncrementalSync", "PanHub_DailyCheckin",
        "PanHub_SubscriptionRun",
    ]
    assert all(callable(s["func"]) for s in services)
    assert all(s["trigger"] for s in services)

    routes = instance.get_api()
    assert isinstance(routes, list) and len(routes) >= 30
    paths = {r["path"] for r in routes}
    for required in (
        "/overview", "/accounts", "/auth/p115/qrcode", "/auth/p115/qrcode/{session_id}",
        "/checkin/p115", "/sync/strm", "/sync/status", "/assets/stats",
        "/direct-link/{token}", "/direct-link/issue", "/gateway/status",
        "/mediawarp/status", "/mediawarp/config/render", "/mediawarp/config/preview", "/config",
    ):
        assert required in paths
    direct = [r for r in routes if r["path"] == "/direct-link/{token}"][0]
    assert direct["auth"] == "none"
    assert direct.get("allow_anonymous") is True
    assert all(
        r["auth"] == "bear"
        for r in routes
        if r["path"] not in {"/direct-link/{token}", "/poster-proxy", "/cascade-delete/webhook/emby"}
    )
    poster_route = [r for r in routes if r["path"] == "/poster-proxy"][0]
    assert poster_route["auth"] == "none" and poster_route.get("allow_anonymous") is True
    assert all(callable(r["endpoint"]) for r in routes)

    cmd = instance.get_command()
    assert isinstance(cmd, list) and len(cmd) == 1
    assert cmd[0]["cmd"] == "/panhub"
    assert cmd[0]["data"]["action"] == "panhub"

    # 停止服务后资源释放
    instance.stop_service()
    assert instance._initialized is False
    assert instance._store is None
    assert instance._registry is None
    assert instance._gateway is None
    assert instance._strm_sync is None
    assert instance._life_watcher is None
    assert instance._mediawarp is None
    # 幂等再次停止
    instance.stop_service()


def test_package_v3_json_and_dist_remote_entry(repo_root: Path):
    package_path = repo_root / "package.v3.json"
    data = json.loads(package_path.read_text(encoding="utf-8"))
    assert set(data.keys()) == {"PanHub"}
    info = data["PanHub"]
    assert PanHub.plugin_version == "0.8.10"
    assert info["version"] == "0.8.10"
    assert info["system_version"] == ">=3.1.0"
    assert info["release"] is False
    assert info["name"]
    assert info["description"]
    assert (repo_root / "plugins.v3" / "panhub" / "dist" / "assets" / "remoteEntry.js").is_file()
    assert (repo_root / "plugins.v3" / "panhub" / "dist" / "assets" / "index.html").is_file()


# ---------------------------------------------------------------------------
# API 路由端到端离线测试
# ---------------------------------------------------------------------------
class PluginFakeProvider:
    provider_id = "p115"

    def __init__(self):
        self.tree: dict[str, list[CloudFile]] = {"root": []}
        self.path_dirs = {"/media": "root"}
        self.changes_pages: list[ChangePage] = []
        self.changes_calls: list[dict[str, Any]] = []
        self.delete_calls: list[Any] = []
        self.direct_calls: list[dict[str, Any]] = []

    def validate_auth(self, auth: AuthCredential) -> AuthSession:
        return AuthSession(provider="p115", account_id=auth.account_id, authenticated=bool(auth.cookie),
                           credential=auth if auth.cookie else None)

    def find_by_path(self, session, remote_path):
        dir_id = self.path_dirs.get(str(remote_path).rstrip("/") or "/")
        if dir_id is None:
            return None
        return CloudFile(provider="p115", file_id=dir_id, parent_id=None,
                         name=str(remote_path).rsplit("/", 1)[-1], is_dir=True)

    def list_dir(self, session, dir_id, *, cursor=None, limit=200):
        return PageResult(items=list(self.tree.get(str(dir_id), [])), next_cursor=None)

    def stat(self, session, file_id):
        return None

    def list_changes(self, session, *, since=None, cursor=None):
        self.changes_calls.append({"since": since, "cursor": cursor})
        if self.changes_pages:
            return self.changes_pages.pop(0)
        return ChangePage(items=[], next_cursor=cursor, has_more=False)

    def get_direct_link(self, session, file, *, user_agent=None):
        self.direct_calls.append({"file_id": file.file_id, "user_agent": user_agent})
        return DirectLink(url=f"https://offline.invalid/play/{file.file_id}",
                          expires_at=1999999999, user_agent=user_agent,
                          headers={"User-Agent": user_agent or "default"})

    def delete_to_recycle(self, session, file_ids, *, dry_run=False):
        self.delete_calls.append(tuple(file_ids))
        raise AssertionError("不应调用网盘删除")


class CheckinFakeClient:
    def __init__(self):
        self.calls = 0

    def set_cookie(self, cookie):
        pass

    def call(self, endpoint, **kwargs):
        self.calls += 1
        assert endpoint == "android/2.0/user/points_sign"
        if str(kwargs.get("method", "GET")).upper() == "GET":
            return {"state": True, "data": {"is_sign_today": 0}}
        return {"state": True, "data": {"reward": "50MB", "points": 10, "message": "签到成功"}}

    def status(self):
        return {"mode": "http_fallback"}

    def close(self):
        pass


def _wait_sync_done(instance: PanHub, timeout: float = 3.0) -> dict[str, Any]:
    worker = instance._sync_worker
    if worker is not None:
        worker.join(timeout=timeout)
    deadline = time.time() + timeout
    while time.time() < deadline:
        current = instance._sync_current or {}
        if current.get("status") != "running":
            return current
        time.sleep(0.01)
    return instance._sync_current or {}


def test_api_accounts_masking_config_and_overview(plugin):
    instance = plugin
    raw_cookie_parts = ("100000001", "cid-offline-0001", "seid-offline-0002")

    listed = instance.api_list_accounts()
    assert listed["code"] == 0
    accounts = listed["data"]["accounts"]
    assert listed["data"]["total"] == 1
    account = accounts[0]
    assert account["id"] == "acc1"
    assert account["auth"]["configured"] is True
    assert account["auth_status"] == "valid"
    assert "***" in account["auth"]["cookie_masked"]
    serialized = json.dumps(listed, ensure_ascii=False)
    for secret in raw_cookie_parts:
        assert secret not in serialized

    config_resp = instance.api_get_config()
    assert config_resp["code"] == 0
    cfg = config_resp["data"]["config"]
    account_cfg = cfg["accounts"][0]
    assert "***" in account_cfg["auth"]["cookie"]
    cfg_text = json.dumps(cfg, ensure_ascii=False)
    for secret in raw_cookie_parts:
        assert secret not in cfg_text
    assert "offline-plugin-sign-secret" not in cfg_text
    assert cfg["gateway"]["sign_secret_masked"] is True

    overview = instance.api_overview()
    assert overview["code"] == 0
    data = overview["data"]
    assert data["version"] == "0.8.10"
    assert data["accounts_total"] == 1
    assert data["accounts_valid"] == 1
    assert "assets" in data and "gateway" in data and "mediawarp" in data

    # Cookie 导入校验：无效 Cookie 被拒绝，有效 Cookie 更新且仍脱敏
    bad = instance.api_import_cookie("acc1", {"cookie": "UID=only"})
    assert bad["code"] == 4001
    assert bad["data"]["valid"] is False
    missing = instance.api_import_cookie("missing", {"cookie": ""})
    assert missing["code"] == 4404

    ok = instance.api_import_cookie(
        "acc1",
        {"cookie": "UID=100000009; CID=cid-imported-777; SEID=seid-imported-888", "validate": True},
    )
    assert ok["code"] == 0 and ok["data"]["valid"] is True
    after = instance.api_list_accounts()["data"]["accounts"][0]
    assert after["auth_status"] == "valid"
    assert "cid-imported-777" not in json.dumps(after, ensure_ascii=False)
    assert "***" in after["auth"]["cookie_masked"]


def test_api_qr_login_flow_generate_poll_confirm_and_cancel(plugin):
    instance = plugin
    # 离线单测注入本地状态机会话管理器，避免依赖真实网络
    from panhub.providers.p115 import P115QRLoginManager
    instance._qr_manager = P115QRLoginManager(offline=True)
    instance._qr_context = {}
    generated = instance.api_generate_qr({"name": "扫码账号"})
    assert generated["code"] == 0
    data = generated["data"]
    session_id = data["session_id"]
    new_account_id = data["account_id"]
    assert data["status"] == "waiting"
    assert data["qr_content"]
    assert data["expires_at"] > 0

    # 初始轮询仍为 pending
    pending = instance.api_poll_qr(session_id)
    assert pending["code"] == 0
    assert pending["data"]["status"] == "waiting"

    # 模拟扫码并确认登录（本地状态机，无需真实网络）
    instance._qr_manager.mark_scanned(session_id)
    scanned = instance.api_poll_qr(session_id)
    assert scanned["data"]["status"] == "scanned"
    confirmed_session = instance._qr_manager.confirm(
        session_id,
        "UID=100000002; CID=cid-qr-login-001; SEID=seid-qr-login-002",
        account_id=new_account_id,
    )
    assert confirmed_session.status == "confirmed"
    polled = instance.api_poll_qr(session_id)
    assert polled["code"] == 0
    assert polled["data"]["status"] == "confirmed"
    assert polled["data"]["account_id"] == new_account_id

    # 确认后账号配置自动创建并脱敏
    accounts = instance.api_list_accounts()["data"]["accounts"]
    added = [a for a in accounts if a["id"] == new_account_id]
    assert len(added) == 1
    assert added[0]["name"] == "扫码账号"
    assert "cid-qr-login-001" not in json.dumps(added, ensure_ascii=False)
    assert "***" in added[0]["auth"]["cookie_masked"]

    # 取消流程
    generated2 = instance.api_generate_qr({})
    cancel = instance.api_cancel_qr(generated2["data"]["session_id"])
    assert cancel["code"] == 0
    assert cancel["data"]["status"] == "canceled"
    # 不存在会话
    nonexistent = instance.api_poll_qr("no-such-session")
    assert nonexistent["code"] == 0
    assert nonexistent["data"]["status"] == "error"


def test_api_checkin_and_history_offline(plugin, monkeypatch):
    instance = plugin
    fake_client = CheckinFakeClient()
    provider = P115Provider(account_id="acc1", client=fake_client, store=instance._store)
    session = AuthSession(
        provider="p115", account_id="acc1", authenticated=True,
        credential=AuthCredential(provider="p115", account_id="acc1",
                                  cookie="UID=100000001; CID=cid-offline-0001; SEID=seid-offline-0002"),
    )
    monkeypatch.setattr(instance, "_get_provider_status", lambda account: (provider, session))

    first = instance.api_checkin({"account_id": "acc1"})
    assert first["code"] == 0
    data = first["data"]
    assert data["total"] == 1 and data["success_count"] == 1
    result = data["results"][0]
    assert result["success"] is True
    assert result["reward"] == "50MB"
    assert result["points_delta"] == 10
    assert fake_client.calls == 2

    # 同日重复签到跳过
    second = instance.api_checkin({"account_id": "acc1"})
    assert second["data"]["results"][0]["success"] is True
    assert "跳过" in second["data"]["results"][0]["message"]
    assert fake_client.calls == 2

    history = instance.api_checkin_history(limit=10)
    assert history["code"] == 0
    assert history["data"]["total"] >= 1
    assert history["data"]["items"][0]["account_id"] == "acc1"
    assert history["data"]["items"][0]["success"] is True

    missing = instance.api_checkin({"account_id": "missing"})
    assert missing["code"] == 4404


def test_api_sync_full_incremental_assets_stats_and_redlines(plugin):
    instance = plugin
    root: Path = instance._test_strm_root  # type: ignore[attr-defined]
    provider = PluginFakeProvider()
    provider.tree["root"] = [
        CloudFile(provider="p115", file_id="f1", parent_id="root", name="movie.mkv",
                  is_dir=False, size=100, pickcode="pc1", sha1="sha1-f1", mtime=1700000000),
        CloudFile(provider="p115", file_id="skip", parent_id="root", name="note.txt", is_dir=False, size=1),
    ]
    instance._providers[("p115", "acc1")] = provider
    instance._sessions[("p115", "acc1")] = AuthSession(
        provider="p115", account_id="acc1", authenticated=True,
        credential=AuthCredential(provider="p115", account_id="acc1",
                                  cookie="UID=100000001; CID=cid-offline-0001; SEID=seid-offline-0002"),
    )

    triggered = instance.api_trigger_sync({"mode": "full", "force": False})
    assert triggered["code"] == 0
    assert triggered["data"]["mode"] == "full"
    summary = _wait_sync_done(instance)
    assert summary["status"] == "succeeded"
    assert summary["created"] == 1
    assert summary["total"] == 1
    assert (root / "movie.strm").exists()
    content = (root / "movie.strm").read_text(encoding="utf-8").strip()
    assert content.startswith("https://media.offline.test/api/v1/plugin/PanHub/direct-link/")

    # 同步状态接口
    status_resp = instance.api_sync_status()
    assert status_resp["code"] == 0
    assert status_resp["data"]["current"]["mode"] == "full"
    assert status_resp["data"]["current"]["status"] == "succeeded"
    assert status_resp["data"]["recent"]

    # 非法模式
    assert instance.api_trigger_sync({"mode": "bogus"})["code"] == 400

    # 增量同步：新增文件事件 + 游标
    provider.tree["root"].append(
        CloudFile(provider="p115", file_id="f2", parent_id="root", name="ep02.mkv",
                  is_dir=False, size=200, pickcode="pc2", sha1="sha1-f2", mtime=1700000010)
    )
    provider.changes_pages = [
        ChangePage(items=[ChangeEvent(
            provider="p115", account_id="acc1", event_type="create", file_id="f2",
            name="ep02.mkv", remote_path="/media/ep02.mkv", size=200,
            payload={"pickcode": "pc2"},
        )], next_cursor="500", has_more=False, latest_time=500),
    ]
    triggered_inc = instance.api_trigger_sync({"mode": "incremental"})
    assert triggered_inc["code"] == 0
    inc_summary = _wait_sync_done(instance)
    assert inc_summary["status"] == "succeeded"
    assert inc_summary["mode"] == "incremental"
    assert (root / "ep02.strm").exists()
    assert instance._store.get_sync_cursor("p115", "acc1") == "500"

    # 资产统计与查询、详情
    stats = instance.api_assets_stats()
    assert stats["code"] == 0
    data = stats["data"]
    assert data["total_files"] == 2
    assert data["strm_generated"] == 2
    assert data["total_size"] == 300
    assert data["by_provider"]["p115"] == 2
    assert data["by_account"]["acc1"] == 2
    assert data["by_status"]["active"] == 2

    listed = instance.api_list_assets(provider="p115", account_id="acc1", keyword="movie")
    assert listed["code"] == 0
    assert listed["data"]["total"] == 1
    asset_item = listed["data"]["items"][0]
    assert asset_item["file_id"] == "f1"
    detail = instance.api_asset_detail(str(asset_item["id"]))
    assert detail["code"] == 0 and detail["data"]["asset"]["file_id"] == "f1"
    by_fid = instance.api_asset_detail("f2")
    assert by_fid["code"] == 0 and by_fid["data"]["asset"]["file_name"] == "ep02.mkv"
    assert instance.api_asset_detail("missing")["code"] == 4404

    # 全量/增量流程绝不调用网盘删除
    assert provider.delete_calls == []
    # 网关状态与缓存清理可用
    gw_status = instance.api_gateway_status()
    assert gw_status["code"] == 0
    assert gw_status["data"]["enabled"] is True
    assert "offline-plugin-sign-secret" not in json.dumps(gw_status, ensure_ascii=False)
    cleared = instance.api_clear_gateway_cache()
    assert cleared["code"] == 0 and "cleared" in cleared["data"]


def test_api_direct_link_signature_issue_resolve_and_reject(plugin):
    instance = plugin
    provider = PluginFakeProvider()
    instance._providers[("p115", "acc1")] = provider
    instance._sessions[("p115", "acc1")] = AuthSession(
        provider="p115", account_id="acc1", authenticated=True,
        credential=AuthCredential(provider="p115", account_id="acc1",
                                  cookie="UID=100000001; CID=cid-offline-0001; SEID=seid-offline-0002"),
    )

    # 签发
    missing = instance.api_issue_direct_link({"account_id": "acc1"})
    assert missing["code"] == 400
    issued = instance.api_issue_direct_link({
        "provider": "p115", "account_id": "acc1", "file_id": "f1", "pickcode": "pc1",
        "user_agent": "TestUA",
    })
    assert issued["code"] == 0
    token = issued["data"]["token"]
    assert issued["data"]["url"].startswith("https://media.offline.test/api/v1/plugin/PanHub/direct-link/")
    assert issued["data"]["expires_at"] > int(time.time())

    # HMAC 验签：合法通过、篡改拒绝
    gateway = instance._gateway
    assert gateway.verify_signature(token) is True
    assert gateway.verify_signature(issued["data"]["url"]) is True
    encoded, signature = token.split(".")
    tampered = encoded[:-1] + ("A" if encoded[-1] != "A" else "B") + "." + signature
    assert gateway.verify_signature(tampered) is False

    # 有效签名解析直链（JSON 格式）
    resolved = instance.api_direct_link(token, format="json")
    assert resolved["code"] == 0
    assert resolved["data"]["url"] == "https://offline.invalid/play/f1"
    assert resolved["data"]["user_agent"] is None
    assert resolved["data"]["status_code"] == 302
    assert provider.direct_calls[-1]["file_id"] == "f1"
    # 默认跳转格式在无 FastAPI 环境返回重定向 JSON 对象
    redirect = instance.api_direct_link(token)
    assert isinstance(redirect, dict)
    if "code" in redirect:
        assert redirect["code"] == 0
        assert redirect["data"]["status_code"] == 302
        assert redirect["data"]["redirect"] is True

    # 缓存命中：第二次解析不再调用驱动
    calls_before = len(provider.direct_calls)
    instance.api_direct_link(token, format="json")
    assert len(provider.direct_calls) == calls_before
    gw_status = instance.api_gateway_status()["data"]
    assert gw_status["cache_size"] >= 1

    # 无效 / 篡改 / 过期签名一律 403 拒绝
    invalid = instance.api_direct_link("invalid.token")
    assert isinstance(invalid, dict)
    assert invalid["code"] == 403
    assert "签名无效或已过期" in invalid["msg"]
    tampered_resp = instance.api_direct_link(tampered)
    assert tampered_resp["code"] == 403
    expired_token = gateway.issue_token("p115", "acc1", "f1", ttl_seconds=-5)
    expired_resp = instance.api_direct_link(expired_token, format="json")
    assert expired_resp["code"] == 403

    # 签发关闭时拒绝
    instance._config.gateway.enabled = False
    disabled_resp = instance.api_issue_direct_link({"account_id": "acc1", "file_id": "f1"})
    assert disabled_resp["code"] == 4008


def test_api_mediawarp_status_and_masked_config_preview(plugin):
    instance = plugin
    status = instance.api_mediawarp_status()
    assert status["code"] == 0
    data = status["data"]
    assert data["enabled"] is False
    assert data["state"] == "stopped"
    assert data["running"] is False

    preview = instance.api_mediawarp_config_render()
    assert preview["code"] == 0
    pdata = preview["data"]
    assert pdata["masked"] is True
    assert pdata["config_hash"].startswith("sha256:")
    yaml_text = pdata["yaml"]
    assert 'ADDR: "http://emby.offline.test:8096"' in yaml_text
    assert "HTTPStrm:" in yaml_text
    assert "sensitive-mediawarp-token" not in yaml_text
    assert 'AUTH: "***"' in yaml_text
    assert yaml_text == pdata["content"]
    preview_alias = instance.api_mediawarp_config_render()
    assert preview_alias["code"] == 0 and preview_alias["data"]["yaml"] == yaml_text

    # 停止/启动托管（未配置二进制时 managed 启动失败返回错误，不抛异常）
    started = instance.api_mediawarp_start({"managed": True, "enabled": True})
    assert started["code"] == 5008
    assert started["data"]["started"] is False
    # 非托管启动成功
    unmanaged = instance.api_mediawarp_start({"managed": False, "enabled": True})
    assert unmanaged["code"] == 0
    assert unmanaged["data"]["started"] is True
    stopped = instance.api_mediawarp_stop()
    assert stopped["code"] == 0 and stopped["data"]["stopped"] is True
    assert instance.api_mediawarp_status()["data"]["enabled"] is False


# ---------------------------------------------------------------------------
# 全仓零个人硬编码安全扫描
# ---------------------------------------------------------------------------
_SKIP_DIRS = {"__pycache__", ".git", "node_modules"}
_SKIP_SUFFIXES = {".pyc", ".pyo", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".lock"}

_PRIVATE_IP_RE = re.compile(
    r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
)
_PERSONAL_PATH_RE = re.compile(r"(?:/mnt/ug/|/volume1/|/root/|/mnt/ug\b|/volume1\b)")
_COOKIE_FIELD_RE = re.compile(r"\b(UID|CID|SEID)=([^;\s\"']+)")
_PRIVATE_REPO_RE = re.compile(
    r"(?:git@github\.com:|ssh://git@|github_pat_[A-Za-z0-9_]{10,}|ghp_[A-Za-z0-9]{10,}|"
    r"sk-[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})"
)
_PLACEHOLDER_HINTS = ("PLACEHOLDER", "EXAMPLE", "YOUR_", "REDACTED", "MASKED", "***", "...")


def _iter_scan_files(repo_root: Path):
    targets: list[Path] = []
    for p in (repo_root / "plugins.v3" / "panhub").rglob("*"):
        if p.is_file() and not any(part in _SKIP_DIRS for part in p.parts) and p.suffix not in _SKIP_SUFFIXES:
            targets.append(p)
    for p in (repo_root / "frontend" / "src").rglob("*"):
        if p.is_file() and not any(part in _SKIP_DIRS for part in p.parts) and p.suffix not in _SKIP_SUFFIXES:
            targets.append(p)
    for extra in (repo_root / "package.v3.json", repo_root / "README.md"):
        if extra.is_file():
            targets.append(extra)
    for p in (repo_root / "docs").rglob("*"):
        if p.is_file() and not any(part in _SKIP_DIRS for part in p.parts) and p.suffix not in _SKIP_SUFFIXES:
            targets.append(p)
    return targets


def _is_placeholder_value(value: str) -> bool:
    cleaned = value.strip().strip("`'\".,;)")
    if not cleaned:
        return True
    if cleaned.startswith("*") or cleaned.startswith("<") or cleaned.startswith("$"):
        return True
    upper = cleaned.upper()
    return any(hint in upper for hint in _PLACEHOLDER_HINTS)


def test_repo_hygiene_no_personal_hardcoding(repo_root: Path):
    files = _iter_scan_files(repo_root)
    assert len(files) > 20
    violations: list[str] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rel = str(path.relative_to(repo_root))
        for match in _PRIVATE_IP_RE.finditer(text):
            violations.append(f"{rel}: 私有内网 IP {match.group(0)!r}")
        for match in _PERSONAL_PATH_RE.finditer(text):
            violations.append(f"{rel}: 个人路径 {match.group(0)!r}")
        for match in _COOKIE_FIELD_RE.finditer(text):
            value = match.group(2)
            if not _is_placeholder_value(value):
                violations.append(f"{rel}: 疑似真实 Cookie 字段 {match.group(0)[:24]!r}")
        for match in _PRIVATE_REPO_RE.finditer(text):
            violations.append(f"{rel}: 疑似私人仓库/密钥 {match.group(0)[:16]!r}")
    assert violations == [], "发现个人硬编码/敏感信息泄露:\n" + "\n".join(violations)


def test_repo_hygiene_allow_masked_and_placeholder_examples(repo_root: Path):
    # 确认扫描规则既不误报文档脱敏占位，也能识别真实硬编码
    assert _is_placeholder_value("***`") is True
    assert _is_placeholder_value("...") is True
    assert _is_placeholder_value("<PLACEHOLDER>") is True
    assert _is_placeholder_value("PLACEHOLDER_UID") is True
    assert _is_placeholder_value("123456789") is False
    assert _PRIVATE_IP_RE.search("http://192.168.1.20:8096") is not None
    assert _PRIVATE_IP_RE.search("http://127.0.0.1:3000") is None
    assert _PERSONAL_PATH_RE.search("/mnt/ug/share/foo") is not None
    assert _PERSONAL_PATH_RE.search("/media/strm/115") is None
    assert _PRIVATE_REPO_RE.search("git@github.com:private/repo.git") is not None
    assert _PRIVATE_REPO_RE.search("https://raw.githubusercontent.com/public/repo/main/README.md") is None
