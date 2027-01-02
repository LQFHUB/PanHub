# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 2 搜索聚合引擎、PanSou/TG 搜索源与豆瓣/TMDB 榜单离线测试。"""
from __future__ import annotations

import json
from typing import Any, Optional

import httpx
import pytest

from panhub.search import (
    ChartError,
    ChartItem,
    DoubanChartClient,
    PanSouClient,
    PanSouSearchSource,
    SearchHttpClient,
    SearchRequest,
    SearchResult,
    SearchService,
    SearchServiceError,
    SearchSource,
    SearchSourceError,
    TelegramChannelClient,
    TelegramSearchSource,
    TmdbChartClient,
    extract_115_share_code,
    extract_password_from_text,
    extract_password_from_url,
    filter_chart_items,
    infer_media_type,
    is_safe_http_url,
    normalize_chart_filters,
    parse_episode_count,
    parse_quality_info,
    parse_share_link,
    parse_size_bytes,
    provider_from_resource_type,
    resource_type_from_url,
    title_matches,
    validate_http_url,
)


# ---------------------------------------------------------------------------
# 测试辅助
# ---------------------------------------------------------------------------
class FakeHttp:
    """离线 HTTP 替身：记录调用并按路由返回预设文本/JSON/异常。"""

    def __init__(self, routes: dict[str, Any] | None = None, *, default: Any = None):
        self.routes = routes or {}
        self.default = default
        self.calls: list[dict[str, Any]] = []

    def _resolve(self, url: str, params: Optional[dict[str, Any]]) -> Any:
        handler = self.routes.get(url)
        if handler is None and self.default is not None:
            handler = self.default
        if handler is None:
            raise AssertionError(f"未预置的请求: {url} params={params}")
        if callable(handler):
            return handler(url, params)
        return handler

    def get_text(self, url: str, *, params=None, headers=None) -> str:
        self.calls.append({"method": "GET_TEXT", "url": url, "params": params, "headers": headers})
        result = self._resolve(url, params)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, (dict, list)):
            return json.dumps(result, ensure_ascii=False)
        return str(result)

    def request_json(self, method: str, url: str, *, params=None, data=None, headers=None, json_body=None) -> Any:
        self.calls.append({
            "method": method, "url": url, "params": params,
            "data": data, "json_body": json_body, "headers": headers,
        })
        result = self._resolve(url, params)
        if isinstance(result, Exception):
            raise result
        return result


def _base_config(**overrides: Any) -> dict[str, Any]:
    search = {
        "pansou_enabled": True,
        "pansou_url": "https://pansou.example.test",
        "pansou_auth_enabled": False,
        "pansou_username": "",
        "pansou_password": "",
        "pansou_token": "",
        "pansou_headers": {},
        "pansou_extra_params": {},
        "pansou_channels": [],
        "pansou_plugins": [],
        "pansou_cloud_types": ["115"],
        "pansou_filter_include": [],
        "pansou_filter_exclude": [],
        "pansou_refresh": True,
        "pansou_result_limit": 50,
        "pansou_timeout_seconds": 30,
        "tg_enabled": True,
        "tg_channels": [],
        "tg_max_messages": 40,
        "tg_request_interval": 0.0,
        "tg_timeout_seconds": 15,
        "cache_ttl_seconds": 900,
        "max_results": 100,
        "http_proxy": "",
    }
    charts = {
        "enabled": False,
        "tmdb_api_key": "",
        "tmdb_bearer_token": "",
        "tmdb_api_base": "https://api.themoviedb.org/3",
        "tmdb_language": "zh-CN",
        "tmdb_region": "CN",
        "douban_mode": "search_subjects",
        "douban_frodo_api_key": "",
        "douban_rsshub_base": "",
        "min_vote": 0.0,
        "min_year": 0,
        "limit": 20,
        "media_type": "all",
        "http_proxy": "",
    }
    search.update(overrides.get("search", {}))
    charts.update(overrides.get("charts", {}))
    return {"search": search, "charts": charts}


# ---------------------------------------------------------------------------
# HTTP 客户端与 URL 安全
# ---------------------------------------------------------------------------
def test_search_http_client_mock_transport_and_url_safety():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/text":
            # 含非法 UTF-8 字节，验证容错解码不抛异常
            return httpx.Response(200, content=b"hello \xff\xfe world")
        return httpx.Response(200, json={"code": 0, "ok": True})

    client = SearchHttpClient(
        timeout=5,
        headers={"X-Test": "1"},
        transport=httpx.MockTransport(handler),
    )
    text = client.get_text("https://example.test/text", params={"q": "流浪地球"})
    assert "hello" in text and "world" in text
    assert seen[0].headers["X-Test"] == "1"
    assert seen[0].url.params["q"] == "流浪地球"

    payload = client.request_json("POST", "https://example.test/api", data={"kw": "test"})
    assert payload == {"code": 0, "ok": True}
    assert seen[1].method == "POST"

    # 协议与白名单校验
    assert is_safe_http_url("https://movie.douban.com/subject/1/") is True
    assert is_safe_http_url("file:///etc/passwd") is False
    assert is_safe_http_url("ftp://example.com/a") is False
    assert is_safe_http_url("http://127.0.0.1/a") is False
    with pytest.raises(ValueError):
        validate_http_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        validate_http_url("https://evil.example.com/list", allowed_domains=["douban.com"])
    assert validate_http_url(
        "https://movie.douban.com/j/search_subjects", allowed_domains=["douban.com"]
    ).startswith("https://movie.douban.com/")


# ---------------------------------------------------------------------------
# 链接与提取码解析
# ---------------------------------------------------------------------------
def test_link_parser_115_and_other_providers():
    parsed = parse_share_link("https://115.com/s/sw3abcd?password=ab12")
    assert parsed.valid and parsed.resource_type == "115"
    assert parsed.share_code == "sw3abcd"
    assert parsed.password == "ab12"
    assert parsed.share_url == "https://115.com/s/sw3abcd?password=ab12"
    assert provider_from_resource_type("115") == "p115"

    # 115cdn / anxia + 正文提取码
    for url in (
        "https://115cdn.com/s/sw3efgh",
        "https://anxia.com/s/sw3efgh",
        "https://anxia.com/s/sw3efgh?pwd=zz99",
    ):
        text = "" if "pwd=" in url else "链接：%s\n提取码：zz99" % url
        p = parse_share_link(url, text)
        assert p.resource_type == "115"
        assert p.share_code == "sw3efgh"
        assert p.password == "zz99"
        assert "password=zz99" in p.share_url
        assert extract_115_share_code(url) == "sw3efgh"

    # 其他网盘类型与 provider 映射
    cases = {
        "https://pan.quark.cn/s/qk123456": ("quark", "pquark"),
        "https://www.alipan.com/s/ali123456": ("aliyun", "paliyun"),
        "https://www.123pan.com/s/abc-123": ("123", "p123"),
        "https://cloud.189.cn/t/tY123456": ("tianyi", "ptianyi"),
        "https://pan.xunlei.com/s/xl123456": ("thunder", "pthunder"),
        "https://pan.baidu.com/s/1abcdef?pwd=1234": ("baidu", "pbaidu"),
    }
    for url, (rtype, provider) in cases.items():
        assert resource_type_from_url(url) == rtype
        p = parse_share_link(url, "提取码：4321" if rtype != "baidu" else "")
        assert p.valid and p.resource_type == rtype
        assert provider_from_resource_type(rtype) == provider
        if rtype == "baidu":
            assert p.password == "1234"  # URL 查询参数优先
        else:
            assert p.password == "4321"

    magnet = parse_share_link("magnet:?xt=urn:btih:ABCDEF123456")
    assert magnet.valid and magnet.resource_type == "magnet"
    assert parse_share_link("https://example.com/not-a-pan").valid is False

    # 提取码噪音过滤
    assert extract_password_from_url("https://115.com/s/abc?receive_code=7777") == "7777"
    assert extract_password_from_text("大小 360GB\n#tag\n@channel\nS01E01\nab12") == "ab12"
    assert extract_password_from_text("提取码：Xy9Z") == "Xy9Z"


# ---------------------------------------------------------------------------
# 匹配、体积、画质评分与集数
# ---------------------------------------------------------------------------
def test_matching_media_size_and_quality():
    assert title_matches(["流浪地球"], "流浪地球2 2023 4K 2160p", year=2023) is True
    assert title_matches(["流浪地球"], "流浪地球2 2023", year=2025) is False  # 差 2 年
    assert title_matches(["流浪地球"], "流浪地球2 2023", year=2025, strict_year=True) is False
    assert title_matches(["流浪地球"], "流浪地球2 2023", year=2023) is True
    assert title_matches(["流浪地球"], "流浪地球2 第2季", season=1) is False
    assert title_matches(["流浪地球"], "流浪地球2 S02", season=2) is True

    assert parse_size_bytes("大小 1.5GB") == int(1.5 * 1024 ** 3)
    assert parse_size_bytes("800MB") == 800 * 1024 ** 2
    assert parse_size_bytes("无体积") == 0

    assert infer_media_type("某剧 S01E01 全24集") == "tv"
    assert infer_media_type("流浪地球2 电影 蓝光原盘") == "movie"
    assert infer_media_type("无提示") == ""

    q4k = parse_quality_info("流浪地球2 2023 2160p WEB-DL HDR10+ HEVC S01E01-E24")
    assert q4k["resolution"] == "2160p"
    assert q4k["medium"] == "web-dl"
    assert q4k["dynamic_range"] == "HDR10+"
    assert q4k["codec"] == "HEVC"
    assert q4k["episode_count"] == 24

    q_remux = parse_quality_info("某电影 1080p 蓝光原盘 Remux DV HEVC")
    assert q_remux["resolution"] == "1080p"
    assert q_remux["medium"] == "remux"
    assert q_remux["dynamic_range"] == "DV"

    q_low = parse_quality_info("某电影 720p HDTV H264")
    assert q_low["resolution"] == "720p"
    assert q_low["medium"] == "hdtv"
    q_1080_webdl = parse_quality_info("某电影 1080p WEB-DL H264")
    assert q_low["quality_score"] < q_1080_webdl["quality_score"]
    assert q_remux["quality_score"] > q_1080_webdl["quality_score"]  # 同分辨率 Remux > WEB-DL
    assert parse_quality_info("某电影 2160p WEB-DL")["quality_score"] > parse_quality_info("某电影 1080p WEB-DL")["quality_score"]
    assert parse_quality_info("某电影 1080p WEB-DL")["quality_score"] > parse_quality_info("某电影 720p WEB-DL")["quality_score"]
    assert parse_quality_info("某电影 1080p 蓝光原盘 Remux")["quality_score"] > q_1080_webdl["quality_score"]
    assert q_1080_webdl["quality_score"] > parse_quality_info("某电影 1080p HDTV")["quality_score"]

    # 集数提取
    assert parse_episode_count("S01E01-E24") == 24
    assert parse_episode_count("全24集") == 24
    assert parse_episode_count("EP01-12") == 12
    assert parse_episode_count("更新至16集") == 16
    assert parse_episode_count("第1-10集") == 10
    assert parse_episode_count("S02E05") == 1
    assert parse_episode_count("无集数") == 0

    # 去重按规范化链接
    from panhub.search import dedupe_results

    a = SearchResult(
        id="1", title="A", resource_type="115", cloud_type="115",
        url="https://115.com/s/sw1?password=aaaa", share_url="https://115.com/s/sw1?password=aaaa",
        password="aaaa", share_code="sw1",
    )
    b = SearchResult(
        id="2", title="A2", resource_type="115", cloud_type="115",
        url="https://115cdn.com/s/sw1", share_url="https://115cdn.com/s/sw1",
        password="aaaa", share_code="sw1",
    )
    assert len(dedupe_results([a, b])) == 1


# ---------------------------------------------------------------------------
# PanSou 客户端与搜索源
# ---------------------------------------------------------------------------
def test_pansou_kw_never_includes_year_and_custom_options():
    search_response = {
        "code": 0,
        "message": "ok",
        "data": {
            "total": 2,
            "results": [
                {
                    "title": "流浪地球2 2023 4K",
                    "datetime": "2026-01-01T00:00:00+08:00",
                    "links": [
                        {
                            "type": "115",
                            "url": "https://115.com/s/sw3aaa",
                            "password": "ab12",
                            "work_title": "流浪地球2 2160p",
                        }
                    ],
                },
                {
                    "title": "流浪地球2 蓝光",
                    "links": [
                        {
                            "type": "quark",
                            "url": "https://pan.quark.cn/s/qk999?pwd=7777",
                            "password": "",
                        }
                    ],
                },
            ],
        },
    }
    config = _base_config(search={
        "pansou_token": "static-token",
        "pansou_headers": {"X-Custom": "trace-1", "X-Other": "yes"},
        "pansou_extra_params": {
            "kw": "hack-year-2099",
            "cloud_types": ["quark"],
            "res": "results",
            "refresh": False,
            "foo": "bar",
        },
        "pansou_cloud_types": ["115"],
        "pansou_filter_include": ["4K"],
        "pansou_filter_exclude": ["枪版"],
    })
    fake = FakeHttp({"https://pansou.example.test/api/search": search_response})
    source = PanSouSearchSource(config, http=fake)
    assert source.is_configured()

    request = SearchRequest(keyword="流浪地球", year=2023, season=1, cloud_types=[])
    results = source.search(request)

    call = fake.calls[-1]
    body = call["data"]
    # 红线：kw 永远是纯净关键词，不拼年份/季
    assert body["kw"] == "流浪地球"
    assert "2023" not in body["kw"]
    assert body["refresh"] is True
    assert body["res"] == "merge"
    assert body["src"] == "all"
    assert body["cloud_types"] == ["115"]
    assert body["foo"] == "bar"
    assert body["filter"] == {"include": ["4K"], "exclude": ["枪版"]}
    # 自定义 header 与静态 Bearer token 生效
    headers = call["headers"]
    assert headers["X-Custom"] == "trace-1"
    assert headers["Authorization"] == "Bearer static-token"

    assert len(results) == 1
    first = results[0]
    assert first.title == "流浪地球2 2160p"
    assert first.resource_type == "115"
    assert first.password == "ab12"
    assert "password=ab12" in first.share_url
    assert first.source == "pansou"
    assert first.provider == "p115"

    # 请求显式指定 cloud_types 时覆盖配置
    fake2 = FakeHttp({"https://pansou.example.test/api/search": search_response})
    client = PanSouClient(config, http=fake2)
    assert [item.resource_type for item in client.search("流浪地球", cloud_types=["115", "quark"])] == ["115", "quark"]
    assert fake2.calls[-1]["data"]["cloud_types"] == ["115", "quark"]
    assert fake2.calls[-1]["data"]["kw"] == "流浪地球"


def test_pansou_legacy_results_filter_before_applying_source_limit():
    fake = FakeHttp({"https://pansou.example.test/api/search": {"code": 0, "data": {"results": [
        {"title": "测试片名", "links": [
            {"type": "quark", "url": "https://pan.quark.cn/s/qk001"},
            {"type": "quark", "url": "https://pan.quark.cn/s/qk002"},
            {"type": "115", "url": "https://115.com/s/sw3aaa"},
        ]},
    ]}}})
    client = PanSouClient(_base_config(search={"pansou_result_limit": 2}), http=fake)
    assert [row.share_code for row in client.search("测试片名", cloud_types=["115"])] == ["sw3aaa"]
    assert client.build_payload("测试片名", cloud_types=["thunder", "xunlei"])["cloud_types"] == ["xunlei"]


def test_pansou_native_merge_response_keeps_115_for_movie_and_preserves_note():
    fake = FakeHttp({"https://pansou.example.test/api/search": {"code": 0, "data": {
        "total": 3,
        "results": [],
        "merged_by_type": {
            "quark": [{"url": "https://pan.quark.cn/s/qk001", "note": "其他网盘"}],
            "115": [
                {"url": "https://115.com/s/sw3aaa", "password": "ab12", "note": "🎬 欢迎来龙餐馆 (2026) 2160p · 8GB",
                 "datetime": "2026-12-30T02:18:51Z"},
                {"url": "https://115.com/s/sw3aab", "note": "电视剧｜同名剧集 S01E01"},
            ],
        },
    }}})
    service = SearchService(_base_config(), http=fake)
    result = service.search(SearchRequest(keyword="欢迎来龙餐馆", cloud_types=["115"], sources=["pansou"], media_type="movie"))
    assert fake.calls[-1]["data"]["res"] == "merge"
    assert result["total"] == 1
    row = result["items"][0]
    assert row["title"] == "🎬 欢迎来龙餐馆 (2026) 2160p · 8GB"
    assert row["cloud_type"] == "115" and row["password"] == "ab12"
    assert row["published_at"] == "2026-12-30T02:18:51Z" and row["size_bytes"] > 0


def test_pansou_login_mode_health_and_error():
    config = _base_config(search={
        "pansou_auth_enabled": True,
        "pansou_username": "user1",
        "pansou_password": "pass1",
        "pansou_token": "",
    })
    fake = FakeHttp({
        "https://pansou.example.test/api/auth/login": {
            "token": "login-token", "expires_at": 9999999999,
        },
        "https://pansou.example.test/api/search": {"code": 0, "data": {"results": []}},
        "https://pansou.example.test/api/health": {"plugins": ["p115"], "channels": ["tg"]},
    })
    client = PanSouClient(config, http=fake)
    assert client.health()["plugins"] == ["p115"]
    client.search("测试")
    login_call = next(c for c in fake.calls if c["url"].endswith("/api/auth/login"))
    search_call = fake.calls[-1]
    assert login_call["url"].endswith("/api/auth/login")
    assert login_call["data"] == {"username": "user1", "password": "pass1"}
    assert search_call["headers"]["Authorization"] == "Bearer login-token"

    # 非 0 code 按失败处理
    fake_err = FakeHttp({
        "https://pansou.example.test/api/search": {"code": 500, "message": "upstream down"},
    })
    err_client = PanSouClient(_base_config(), http=fake_err)
    with pytest.raises(SearchSourceError):
        err_client.search("流浪地球")


# ---------------------------------------------------------------------------
# Telegram 频道解析与搜索源
# ---------------------------------------------------------------------------
TG_PAGE_CHAN1 = """
<html><body>
<div class="tgme_channel_info">
  <div class="tgme_channel_info_header_title">科幻影视频道</div>
  <img class="tgme_page_photo_image" src="https://cdn.example/avatar.jpg" />
</div>
<div class="tgme_widget_message" data-post="chan1/101">
  <div class="tgme_widget_message_text">流浪地球2 2160p 4K 12.5GB<br>链接：<a href="https://115.com/s/sw3one">https://115.com/s/sw3one</a><br>提取码：ab12</div>
  <a class="tgme_widget_message_date" href="https://t.me/chan1/101"><time datetime="2026-01-02T03:04:05+00:00">2026-01-02</time></a>
  <div class="tgme_widget_message_inline_keyboard">
    <a href="https://pan.quark.cn/s/qk777?pwd=8888">夸克备用</a>
  </div>
</div>
<div class="tgme_widget_message" data-post="chan1/102">
  <div class="tgme_widget_message_text">流浪地球2 蓝光原盘 Remux<br>https://115cdn.com/s/sw3two<br>提取码：z9y8</div>
  <a class="tgme_widget_message_date"><time datetime="2026-01-03T03:04:05+00:00">2026-01-03</time></a>
</div>
</body></html>
"""

TG_PAGE_CHAN2 = """
<html><body>
<div class="tgme_page_title">备用频道</div>
<div class="tgme_widget_message" data-post="chan2/201">
  <div class="tgme_widget_message_text">流浪地球2 1080p<br>https://115.com/s/sw3three</div>
  <div class="tgme_widget_message_text_extra"><a href="https://pan.baidu.com/s/1baidu?pwd=1234">百度</a></div>
  <a class="tgme_widget_message_date"><time datetime="2026-01-04T03:04:05+00:00">2026-01-04</time></a>
</div>
</body></html>
"""


def test_telegram_parse_messages_and_115_password():
    messages = TelegramChannelClient.parse_messages(TG_PAGE_CHAN1, "chan1")
    assert len(messages) == 2
    first = messages[0]
    assert first["channel_title"] == "科幻影视频道"
    assert first["message_id"] == "101"
    assert first["message_url"] == "https://t.me/chan1/101"
    assert first["datetime"] == "2026-01-02T03:04:05+00:00"
    assert "https://115.com/s/sw3one" in first["links"]
    assert "https://pan.quark.cn/s/qk777?pwd=8888" in first["links"]
    assert "12.5GB" in first["text"]

    # 从正文提取 115 提取码
    parsed = parse_share_link(first["links"][0], first["text"])
    assert parsed.resource_type == "115"
    assert parsed.share_code == "sw3one"
    assert parsed.password == "ab12"
    assert "password=ab12" in parsed.share_url

    second = messages[1]
    parsed2 = parse_share_link(second["links"][0], second["text"])
    assert parsed2.share_code == "sw3two"
    assert parsed2.password == "z9y8"

    # 频道名归一化与非法校验
    assert TelegramChannelClient.normalize_channel("https://t.me/s/chan1?q=x") == "chan1"
    assert TelegramChannelClient.normalize_channel("@chan_1") == "chan_1"
    assert TelegramChannelClient.normalize_channel("joinchat/ab") == ""
    assert TelegramChannelClient.normalize_channel("bad-channel-name") == ""
    assert TelegramChannelClient.normalize_channel("ab") == ""

    # 正则降级路径
    from panhub.search import telegram as telegram_module

    original_bs4 = telegram_module.BS4_AVAILABLE
    try:
        telegram_module.BS4_AVAILABLE = False
        regex_messages = TelegramChannelClient.parse_messages(TG_PAGE_CHAN1, "chan1")
        assert len(regex_messages) == 2
        assert regex_messages[0]["message_id"] == "101"
        assert "https://115.com/s/sw3one" in regex_messages[0]["links"]
        assert "https://pan.quark.cn/s/qk777?pwd=8888" in regex_messages[0]["links"]
        assert regex_messages[0]["channel_title"] == "科幻影视频道"
    finally:
        telegram_module.BS4_AVAILABLE = original_bs4


def test_telegram_multichannel_failure_isolation_and_pure_keyword(caplog):
    config = _base_config(search={
        "tg_channels": [
            {"channel": "chan1", "name": "某某 115 资源频道"},
            {"username": "@chan2", "label": "失败样例频道"},
            "https://t.me/s/chan3",
        ],
        "tg_max_messages": 10,
        "tg_request_interval": 0.0,
    })

    def route(url: str, params: dict[str, Any]) -> Any:
        if url.endswith("/s/chan1"):
            return TG_PAGE_CHAN1
        if url.endswith("/s/chan2"):
            raise TimeoutError("频道抓取超时")
        if url.endswith("/s/chan3"):
            return TG_PAGE_CHAN2
        raise AssertionError(url)

    fake = FakeHttp(default=route)
    source = TelegramSearchSource(config, http=fake)
    request = SearchRequest(keyword="流浪地球", year=2023, season=1)
    with caplog.at_level("INFO", logger="panhub"):
        results = source.search(request)

    # 两个正常频道均返回，chan2 失败不影响
    channels = {r.channel for r in results}
    assert "chan1" in channels and "chan3" in channels
    # chan1 消息1: 115 + quark；消息2: 115；chan3 消息: 115 => 共 4 条
    assert len(results) == 4
    shares = {(r.channel, r.share_code) for r in results}
    assert ("chan1", "sw3one") in shares
    assert ("chan1", "sw3two") in shares
    assert ("chan3", "sw3three") in shares

    chan1_first = next(r for r in results if r.share_code == "sw3one")
    assert chan1_first.password == "ab12"
    assert chan1_first.channel_name == chan1_first.group_title == "某某 115 资源频道"
    fallback = next(r for r in results if r.channel == "chan3")
    assert fallback.channel_name == fallback.group_title == "chan3"
    assert "channel=某某 115 资源频道" in caplog.text
    assert "channel=失败样例频道" in caplog.text
    assert "channel=chan3" in caplog.text
    assert "流浪地球" not in caplog.text
    assert chan1_first.published_at == "2026-01-02T03:04:05+00:00"
    assert chan1_first.media_type == "tv" or chan1_first.media_type == ""  # 标题含 4K 电影信息时不强求

    # 每个频道请求的 q 都是纯关键词，绝不拼年份
    for call in fake.calls:
        assert call["params"]["q"] == "流浪地球"
        assert "2023" not in call["params"]["q"]

    # 单频道错误摘要记录
    assert len(source.last_errors) == 1
    assert source.last_errors[0]["channel"] == "chan2"
    assert source.last_errors[0]["channel_name"] == "失败样例频道"
    assert "超时" in source.last_errors[0]["message"]
    diag = source.diagnostics()
    assert any(item["channel"] == "chan2" and item["ok"] is False for item in diag["channels"])
    assert any(item["channel"] == "chan1" and item["ok"] is True for item in diag["channels"])


# ---------------------------------------------------------------------------
# 聚合服务：去重/过滤/排序/分页/诊断/缓存
# ---------------------------------------------------------------------------
class FakeSource(SearchSource):
    def __init__(self, source_id: str, label: str, results: list[SearchResult] | None = None,
                 *, fail: Optional[str] = None, configured: bool = True,
                 diag_errors: list[dict[str, Any]] | None = None):
        self.source_id = source_id  # type: ignore[assignment]
        self.label = label
        self._results = results or []
        self._fail = fail
        self._configured = configured
        self._diag_errors = diag_errors or []
        self.seen_requests: list[SearchRequest] = []

    def is_configured(self) -> bool:
        return self._configured

    def options(self) -> dict[str, Any]:
        return {"id": self.source_id, "label": self.label, "enabled": self._configured, "configured": self._configured}

    def diagnostics(self) -> dict[str, Any]:
        return {"errors": list(self._diag_errors)}

    def search(self, request: SearchRequest) -> list[SearchResult]:
        self.seen_requests.append(request)
        if self._fail:
            raise SearchSourceError(self._fail, source=self.source_id)
        return list(self._results)


def _mk_result(
    rid: str,
    title: str,
    *,
    resource_type: str = "115",
    share_code: str = "",
    url: str = "",
    source: str = "pansou",
    media_type: str = "",
    size_bytes: int = 0,
    published_at: str = "",
    year: Optional[int] = None,
) -> SearchResult:
    share_code = share_code or rid
    url = url or f"https://115.com/s/{share_code}" if resource_type == "115" else (url or f"https://pan.quark.cn/s/{share_code}")
    return SearchResult(
        id=rid,
        title=title,
        resource_type=resource_type,
        cloud_type=resource_type,
        url=url,
        share_url=url,
        share_code=share_code,
        source=source,
        source_label=source,
        media_type=media_type,
        size_bytes=size_bytes,
        published_at=published_at,
        year=year,
        provider=provider_from_resource_type(resource_type),
    )


def test_aggregator_dedupe_filter_sort_pagination_diagnostics_and_cache():
    config = _base_config(search={"cache_ttl_seconds": 60, "max_results": 100})
    # 两个源，其中一个失败；同时含重复链接与多类型结果
    pansou_results = [
        _mk_result("p1", "流浪地球2 2160p WEB-DL HDR HEVC 20GB", share_code="sw1",
                   size_bytes=20 * 1024 ** 3, published_at="2026-01-03", year=2023, media_type="movie"),
        _mk_result("p2", "流浪地球2 1080p 蓝光原盘 Remux", share_code="sw2",
                   size_bytes=40 * 1024 ** 3, published_at="2026-01-01", year=2023, media_type="movie"),
        _mk_result("p3", "流浪地球2 720p HDTV", share_code="sw3",
                   size_bytes=5 * 1024 ** 3, published_at="2026-01-02", year=2023, media_type="movie"),
        _mk_result("p4", "流浪地球2 夸克 1080p", resource_type="quark", share_code="qk1",
                   size_bytes=10 * 1024 ** 3, published_at="2026-01-04", year=2023, media_type="movie"),
        _mk_result("p5", "流浪地球2 S01E01-E12 1080p", share_code="sw5",
                   size_bytes=8 * 1024 ** 3, published_at="2026-01-05", media_type="tv", year=2023),
    ]
    tg_results = [
        # 与 pansou sw1 重复（不同域名但同 share_code）
        _mk_result("t1", "流浪地球2 4K 2160p WEB-DL HDR HEVC 20GB", share_code="sw1",
                   source="tg_channel", url="https://115cdn.com/s/sw1",
                   size_bytes=20 * 1024 ** 3, published_at="2026-01-06", year=2023, media_type="movie"),
        _mk_result("t2", "流浪地球2 蓝光 4K", share_code="sw6",
                   source="tg_channel", size_bytes=60 * 1024 ** 3,
                   published_at="2026-01-07", year=2023, media_type="movie"),
    ]
    pansou = FakeSource("pansou", "PanSou", pansou_results)
    tg = FakeSource("tg_channel", "Telegram", tg_results,
                    diag_errors=[{"source": "tg_channel", "channel": "badchan", "message": "频道抓取超时"}])
    service = SearchService(config, pansou=pansou, tg=tg)
    assert service.sources.keys() == {"pansou", "tg_channel"}

    # 原始关键词不含年份：传给源的是完整 request，但 SearchRequest.keyword 必须纯净
    response = service.search(SearchRequest(keyword="流浪地球", year=2023, page=1, page_size=50))
    assert response["page"] == 1
    assert response["page_size"] == 50
    assert response["cached"] is False
    assert isinstance(response["took_ms"], int)
    assert response["query"]["keyword"] == "流浪地球"
    assert response["query"]["year"] == 2023
    assert response["source_stats"] and len(response["source_stats"]) == 2
    stat_pansou = next(s for s in response["source_stats"] if s["source"] == "pansou")
    assert stat_pansou["label"] == "PanSou"
    assert stat_pansou["hit_count"] == 5
    assert stat_pansou["error"] == ""
    stat_tg = next(s for s in response["source_stats"] if s["source"] == "tg_channel")
    assert stat_tg["hit_count"] == 2
    assert "badchan" in stat_tg["error"]
    assert any(e["source"] == "tg_channel" and "badchan" in e["message"] for e in response["errors"])

    # 去重：sw1 只保留一次（5 + 2 - 1 重复 = 6 条）
    assert response["total"] == 6
    titles = [item["title"] for item in response["items"]]
    assert sum(1 for t in titles if "流浪地球2 4K 2160p" in t) == 0  # 重复项保留首次（pansou 版本）
    assert any("2160p WEB-DL" in t for t in titles)
    assert all(r.keyword == "流浪地球" for src in (pansou, tg) for r in src.seen_requests)

    # 缓存命中
    cached = service.search(SearchRequest(keyword="流浪地球", year=2023, page=1, page_size=50))
    assert cached["cached"] is True
    assert cached["total"] == 6
    # refresh 绕过缓存
    refreshed = service.search(SearchRequest(keyword="流浪地球", year=2023, refresh=True, page=1, page_size=50))
    assert refreshed["cached"] is False
    assert service.clear_cache() >= 1
    assert service.clear_cache() == 0

    # cloud_types 过滤（只剩 quark）
    quark_only = service.search(SearchRequest(keyword="流浪地球", cloud_types=["quark"], refresh=True))
    assert quark_only["total"] == 1
    assert quark_only["items"][0]["resource_type"] == "quark"

    # provider 过滤
    by_provider = service.search(SearchRequest(keyword="流浪地球", provider="p115", refresh=True))
    assert by_provider["total"] == 5
    assert all(i["resource_type"] == "115" for i in by_provider["items"])

    # 画质过滤：4k
    only_4k = service.search(SearchRequest(keyword="流浪地球", quality="4k", refresh=True))
    assert only_4k["total"] >= 2
    assert all("2160p" in i["title"] or "4K" in i["title"] for i in only_4k["items"])

    # 媒体类型过滤：tv
    only_tv = service.search(SearchRequest(keyword="流浪地球", media_type="tv", refresh=True))
    assert only_tv["total"] == 1
    assert only_tv["items"][0]["share_code"] == "sw5"

    # 年份过滤：2024 应剔除标注 2023 的条目（差 1 年以内允许，故 2025 剔除）
    year_far = service.search(SearchRequest(keyword="流浪地球", year=2025, refresh=True))
    assert year_far["total"] == 0

    # 排序：质量 / 体积 / 时间
    by_quality = service.search(SearchRequest(keyword="流浪地球", sort_by="quality", refresh=True))
    first_q = parse_quality_info(by_quality["items"][0]["title"])
    last_q = parse_quality_info(by_quality["items"][-1]["title"])
    assert first_q["quality_score"] >= last_q["quality_score"]

    by_size = service.search(SearchRequest(keyword="流浪地球", sort_by="size", refresh=True))
    assert by_size["items"][0]["size_bytes"] >= by_size["items"][-1]["size_bytes"]

    by_time = service.search(SearchRequest(keyword="流浪地球", sort_by="time", refresh=True))
    assert by_time["items"][0]["published_at"] >= by_time["items"][-1]["published_at"]

    # 分页
    page1 = service.search(SearchRequest(keyword="流浪地球", page=1, page_size=2, refresh=True))
    page2 = service.search(SearchRequest(keyword="流浪地球", page=2, page_size=2, refresh=True))
    assert page1["total"] == 6 and page2["total"] == 6
    assert len(page1["items"]) == 2 and len(page2["items"]) == 2
    assert page1["items"][0]["id"] != page2["items"][0]["id"]
    assert page1["page"] == 1 and page2["page"] == 2

    # 单源失败不影响其他源
    failing = FakeSource("pansou", "PanSou", fail="上游 502")
    service_fail = SearchService(config, pansou=failing, tg=FakeSource("tg_channel", "Telegram", tg_results))
    resp_fail = service_fail.search(SearchRequest(keyword="流浪地球", sources=["pansou", "tg_channel"]))
    assert resp_fail["total"] == 2
    f_stat = next(s for s in resp_fail["source_stats"] if s["source"] == "pansou")
    assert "502" in f_stat["error"]
    assert any(e["source"] == "pansou" for e in resp_fail["errors"])

    # 校验错误码
    with pytest.raises(SearchServiceError) as exc_info:
        service.search(SearchRequest(keyword="   "))
    assert exc_info.value.code == 4101
    with pytest.raises(SearchServiceError) as exc_info2:
        service.search(SearchRequest(keyword="流浪地球", cloud_types=["unknown-cloud"]))
    assert exc_info2.value.code == 4104
    unconfigured = SearchService(
        config,
        pansou=FakeSource("pansou", "PanSou", configured=False),
        tg=FakeSource("tg_channel", "Telegram", configured=False),
    )
    with pytest.raises(SearchServiceError) as exc_info3:
        unconfigured.search(SearchRequest(keyword="流浪地球"))
    assert exc_info3.value.code == 4102

    # options 与 parse_link
    options = service.options()
    assert {s["id"] for s in options["sources"]} == {"pansou", "tg_channel"}
    assert options["default_cloud_types"] == ["115"]
    parsed = service.parse_link("https://115.com/s/swabc", "提取码：abcd")
    assert parsed["valid"] and parsed["share_code"] == "swabc" and parsed["password"] == "abcd"
    assert parsed["resource_type"] == "115"


# ---------------------------------------------------------------------------
# 豆瓣榜单
# ---------------------------------------------------------------------------
def test_douban_chart_parse_and_ssrf_guard():
    subjects = {
        "subjects": [
            {"id": "1", "title": "流浪地球2", "rate": "8.3", "cover": "https://img1.doubanio.com/a.jpg",
             "url": "https://movie.douban.com/subject/1/", "is_new": True},
            {"id": "2", "title": "某高分电影 (2021)", "rate": "9.1", "cover": "https://img1.doubanio.com/b.jpg",
             "url": "https://movie.douban.com/subject/2/"},
            {"id": "3", "title": "无评分电影 (2020)", "rate": "", "cover": "", "url": ""},
        ]
    }
    config = _base_config()
    fake = FakeHttp({"https://movie.douban.com/j/search_subjects": subjects})
    client = DoubanChartClient(config, http=fake)
    items = client.fetch("movie-hot", limit=10)
    assert len(items) == 3
    first = items[0]
    assert first.source == "douban" and first.chart_key == "movie-hot"
    assert first.media_type == "movie"
    assert first.douban_id == "1"
    assert first.rating == pytest.approx(8.3)
    assert first.poster.startswith("https://img1.doubanio.com/")
    assert first.rank == 1
    assert items[1].year == 2021
    assert items[2].rating == 0.0

    call = fake.calls[-1]
    assert call["url"] == "https://movie.douban.com/j/search_subjects"
    assert call["params"]["type"] == "movie"
    assert call["params"]["tag"] == "热门"
    assert call["params"]["page_limit"] == 10
    assert call["params"]["page_start"] == 0
    assert "Referer" in call["headers"] and call["headers"]["Referer"] == "https://movie.douban.com/"

    # tv 榜单
    client.fetch("tv-hot", limit=5)
    assert fake.calls[-1]["params"]["type"] == "tv"
    assert fake.calls[-1]["params"]["tag"] == "热门"

    # frodo 模式与 movie-showing 凭据校验
    frodo_payload = {
        "subjects": [
            {
                "id": "35267208", "title": "流浪地球2", "original_title": "The Wandering Earth II",
                "year": "2023", "rating": {"value": 8.3, "count": 1000, "max": 10},
                "pic": {"normal": "https://img1.doubanio.com/n.jpg", "large": "https://img1.doubanio.com/l.jpg"},
                "genres": ["科幻"], "release_date": "2023-01-22",
            }
        ]
    }
    fake_frodo = FakeHttp({"https://frodo.douban.com/api/v2/movie/top250": frodo_payload})
    frodo_config = _base_config(charts={"douban_mode": "frodo", "douban_frodo_api_key": "frodo-key"})
    frodo_client = DoubanChartClient(frodo_config, http=fake_frodo)
    frodo_items = frodo_client.fetch("movie-top250", limit=5)
    assert len(frodo_items) == 1
    assert frodo_items[0].year == 2023
    assert frodo_items[0].rating == pytest.approx(8.3)
    assert frodo_items[0].vote_count == 1000
    assert frodo_items[0].poster == "https://img1.doubanio.com/l.jpg"
    assert fake_frodo.calls[-1]["params"]["apiKey"] == "frodo-key"

    no_key_client = DoubanChartClient(_base_config(charts={"douban_mode": "frodo"}), http=FakeHttp())
    with pytest.raises(ChartError) as exc_info:
        no_key_client.fetch("movie-showing")
    assert exc_info.value.code == 4503

    # 自定义榜单 URL 域名白名单（防 SSRF）
    with pytest.raises(ChartError):
        client.fetch("custom", filters={"custom_url": "https://evil.example.com/steal"})
    with pytest.raises(ChartError):
        client.fetch("custom", filters={"custom_url": "file:///etc/passwd"})
    assert fake.calls[-1]["url"] == "https://movie.douban.com/j/search_subjects"  # 未发起恶意请求

    fake_custom = FakeHttp({
        "https://movie.douban.com/j/search_subjects?type=movie&tag=科幻": subjects,
    })
    custom_client = DoubanChartClient(_base_config(), http=fake_custom)
    custom_items = custom_client.fetch(
        "custom",
        filters={"custom_url": "https://movie.douban.com/j/search_subjects?type=movie&tag=科幻"},
    )
    assert len(custom_items) == 3
    assert fake_custom.calls[-1]["url"] == "https://movie.douban.com/j/search_subjects?type=movie&tag=科幻"

    # 未知榜单
    with pytest.raises(ChartError) as exc_info2:
        client.fetch("not-exists")
    assert exc_info2.value.code == 4502


# ---------------------------------------------------------------------------
# TMDB 榜单
# ---------------------------------------------------------------------------
def test_tmdb_chart_parse_auth_mirror_and_discover_params():
    tmdb_payload = {
        "page": 1,
        "total_pages": 2,
        "results": [
            {
                "id": 842675, "media_type": "movie", "title": "流浪地球2",
                "original_title": "The Wandering Earth II", "release_date": "2023-01-22",
                "poster_path": "/abc.jpg", "vote_average": 8.0, "vote_count": 1000,
                "overview": "概述", "popularity": 100.0,
            },
            {
                "id": 999, "name": "某剧", "original_name": "Some Show",
                "first_air_date": "2021-05-01", "poster_path": "/tv.jpg",
                "vote_average": 7.5, "vote_count": 20, "overview": "tv overview",
            },
            {"id": 111, "media_type": "person", "name": "某演员"},
        ],
    }
    config = _base_config(charts={
        "tmdb_api_base": "https://tmdb.mirror.example/3",
        "tmdb_language": "zh-CN",
        "tmdb_region": "CN",
    })
    from types import SimpleNamespace
    host = SimpleNamespace(TMDB_API_KEY="host-api-key-abc")
    fake = FakeHttp({"https://tmdb.mirror.example/3/trending/all/week": tmdb_payload})
    client = TmdbChartClient(config, http=fake, host_settings=host)
    assert client.is_configured()
    items = client.fetch("trending", limit=10)
    assert len(items) == 2  # person 被跳过
    movie = items[0]
    assert movie.source == "tmdb" and movie.tmdb_id == 842675
    assert movie.media_type == "movie" and movie.title == "流浪地球2"
    assert movie.year == 2023
    assert movie.rating == pytest.approx(8.0)
    assert movie.vote_count == 1000
    assert movie.poster == "https://image.tmdb.org/t/p/w500/abc.jpg"
    assert movie.url == "https://www.themoviedb.org/movie/842675"
    assert movie.rank == 1
    tv = items[1]
    assert tv.media_type == "tv" and tv.title == "某剧" and tv.year == 2021

    call = fake.calls[-1]
    assert call["method"] == "GET"
    assert call["url"] == "https://tmdb.mirror.example/3/trending/all/week"
    assert "Authorization" not in call["headers"]
    assert call["params"]["api_key"] == "host-api-key-abc"
    assert call["params"]["language"] == "zh-CN"
    assert call["params"]["region"] == "CN"

    # api_key 模式 + discover 参数映射 + 后置过滤
    fake2 = FakeHttp({"https://api.themoviedb.org/3/discover/movie": tmdb_payload})
    from types import SimpleNamespace as _SN
    client2 = TmdbChartClient(
        _base_config(), http=fake2, host_settings=_SN(TMDB_API_KEY="api-key-abc"),
    )
    items2 = client2.fetch(
        "discover-movie",
        limit=10,
        filters={
            "sort_by": "vote_average.desc",
            "vote_count_gte": 100,
            "genre_ids": [878, 28],
            "year_min": 2023,
            "year_max": 2023,
            "min_rating": 8.0,
        },
    )
    call2 = fake2.calls[-1]
    assert call2["params"]["api_key"] == "api-key-abc"
    assert call2["params"]["sort_by"] == "vote_average.desc"
    assert call2["params"]["vote_count.gte"] == 100
    assert call2["params"]["with_genres"] == "878,28"
    assert call2["params"]["primary_release_date.gte"] == "2023-01-01"
    assert call2["params"]["primary_release_date.lte"] == "2023-12-31"
    assert call2["params"]["vote_average.gte"] == 8.0
    assert len(items2) == 1
    assert items2[0].tmdb_id == 842675

    # 缺少凭据
    no_auth = TmdbChartClient(_base_config(), http=FakeHttp())
    with pytest.raises(ChartError) as exc_info:
        no_auth.fetch("movie-popular")
    assert exc_info.value.code == 4503

    # 未知榜单
    with pytest.raises(ChartError) as exc_info2:
        client.fetch("bad-chart")
    assert exc_info2.value.code == 4502


# ---------------------------------------------------------------------------
# 榜单统一过滤：严格闭区间边界
# ---------------------------------------------------------------------------
def _filter_items() -> list[ChartItem]:
    def item(rank: int, title: str, *, year=None, rating=0.0, media_type="movie", **kwargs):
        return ChartItem(
            source="test", chart_key="c", media_type=media_type, title=title,
            year=year, rating=rating, rank=rank, **kwargs,
        )

    return [
        item(1, "边界电影A", year=2020, rating=7.0),          # 恰好命中 year_min & min_rating
        item(2, "低0.1分B", year=2021, rating=6.9),           # 评分差 0.1
        item(3, "早1年C", year=2019, rating=7.0),             # 年份差 1
        item(4, "晚1年D", year=2022, rating=8.0),             # 年份超上界 1 年
        item(5, "无评分E", year=2020, rating=0.0),            # 无评分
        item(6, "无年份F", year=None, rating=8.0),            # 无年份
        item(7, "剧集G", year=2020, rating=7.0, media_type="tv"),
        item(8, "上界电影H", year=2021, rating=7.0),          # 恰好命中 year_max
    ]


def test_filter_chart_items_closed_interval_boundaries():
    items = _filter_items()

    # 闭区间 [2020, 2021] 且 rating >= 7.0（恰好等于边界命中）
    result = filter_chart_items(items, year_min=2020, year_max=2021, min_rating=7.0, limit=20)
    titles = [i.title for i in result]
    assert "边界电影A" in titles  # year=2020, rating=7.0 等于双边界
    assert "上界电影H" in titles  # year=2021 等于上界
    assert "剧集G" in titles
    # 超边界/无评分/无年份默认排除
    assert "低0.1分B" not in titles  # 6.9 < 7.0（差 0.1）
    assert "早1年C" not in titles      # 2019 < 2020（差 1 年）
    assert "晚1年D" not in titles      # 2022 > 2021（差 1 年）
    assert "无评分E" not in titles     # 无评分默认过滤
    assert "无年份F" not in titles     # 无年份默认过滤

    # min_rating 恰好等于 6.9 时命中 B（浮点闭区间）
    result_69 = filter_chart_items(items, min_rating=6.9)
    assert "低0.1分B" in [i.title for i in result_69]
    result_701 = filter_chart_items(items, min_rating=7.01)
    assert "边界电影A" not in [i.title for i in result_701]

    # 单侧留空：仅 year_min
    only_min = filter_chart_items(items, year_min=2020, min_rating=0)
    titles_min = [i.title for i in only_min]
    assert "边界电影A" in titles_min and "晚1年D" in titles_min
    assert "早1年C" not in titles_min
    assert "无年份F" not in titles_min  # 设置了年份条件，默认过滤无年份
    # 仅 year_max
    only_max = filter_chart_items(items, year_max=2020, min_rating=0)
    titles_max = [i.title for i in only_max]
    assert "早1年C" in titles_max and "边界电影A" in titles_max
    assert "晚1年D" not in titles_max and "上界电影H" not in titles_max

    # 无年份放行策略
    allow_missing = filter_chart_items(items, year_min=2020, year_max=2021, allow_missing_year=True)
    assert "无年份F" in [i.title for i in allow_missing]

    # 无评分策略：默认 min_rating>0 过滤，allow_unrated=True 放行
    assert "无评分E" not in [i.title for i in filter_chart_items(items, min_rating=7.0)]
    allow_unrated = filter_chart_items(
        items, year_min=2020, year_max=2021, min_rating=7.0, allow_unrated=True, allow_missing_year=True,
    )
    titles_unrated = [i.title for i in allow_unrated]
    assert "无评分E" in titles_unrated
    assert "无年份F" in titles_unrated
    # min_rating 为 None/0 时不启用评分过滤（无评分条目不被误杀）
    assert "无评分E" in [i.title for i in filter_chart_items(items, min_rating=0)]
    assert "无评分E" in [i.title for i in filter_chart_items(items, min_rating=None)]

    # 媒体类型
    only_tv = filter_chart_items(items, media_type="tv", min_rating=0)
    assert [i.title for i in only_tv] == ["剧集G"]

    # 关键词包含/排除
    kw_in = filter_chart_items(items, include_keywords=["边界", "上界"], min_rating=0)
    assert {i.title for i in kw_in} == {"边界电影A", "上界电影H"}
    kw_out = filter_chart_items(items, exclude_keywords=["无评分", "剧集"], min_rating=0)
    assert all("无评分" not in i.title and "剧集" not in i.title for i in kw_out)

    # limit 截断
    assert len(filter_chart_items(items, min_rating=0, limit=2)) == 2
    assert len(filter_chart_items(items, min_rating=0, limit=None)) == len(items)

    # 别名规范化
    normalized = normalize_chart_filters({"min_year": "2020", "max_year": 2021, "min_vote": "7.0"})
    assert normalized["year_min"] == 2020
    assert normalized["year_max"] == 2021
    assert normalized["min_rating"] == pytest.approx(7.0)


def test_chart_clients_apply_closed_interval_filters():
    # 豆瓣榜单：包含边界/超边界/无评分/无年份
    subjects = {
        "subjects": [
            {"id": "1", "title": "边界2020", "rate": "7.0"},
            {"id": "2", "title": "低分2020", "rate": "6.9"},
            {"id": "3", "title": "超界2019", "rate": "8.0"},
            {"id": "4", "title": "超界2022", "rate": "8.0"},
            {"id": "5", "title": "无评分2020", "rate": ""},
            {"id": "6", "title": "无年份", "rate": "8.0"},
            {"id": "7", "title": "上界2021", "rate": "7.0"},
        ]
    }
    fake_douban = FakeHttp({"https://movie.douban.com/j/search_subjects": subjects})
    douban = DoubanChartClient(_base_config(), http=fake_douban)
    items = douban.fetch(
        "movie-hot", limit=20,
        filters={"year_min": 2020, "year_max": 2021, "min_rating": 7.0},
    )
    assert [i.title for i in items] == ["边界2020", "上界2021"]

    items_allow = douban.fetch(
        "movie-hot", limit=20,
        filters={
            "year_min": 2020, "year_max": 2021, "min_rating": 7.0,
            "allow_unrated": True, "allow_missing_year": True,
        },
    )
    assert {i.title for i in items_allow} == {"边界2020", "上界2021", "无评分2020", "无年份"}

    # TMDB 榜单：过滤含精确年份边界、评分 0.1 差与无评分
    tmdb_payload = {
        "results": [
            {"id": 1, "media_type": "movie", "title": "边界", "release_date": "2020-06-01",
             "vote_average": 7.0, "vote_count": 10, "poster_path": None},
            {"id": 2, "media_type": "movie", "title": "低0.1", "release_date": "2020-06-01",
             "vote_average": 6.9, "vote_count": 10},
            {"id": 3, "media_type": "movie", "title": "晚1年", "release_date": "2022-01-01",
             "vote_average": 8.0, "vote_count": 10},
            {"id": 4, "media_type": "movie", "title": "无评分", "release_date": "2020-01-01",
             "vote_average": 0, "vote_count": 0},
            {"id": 5, "media_type": "movie", "title": "无年份", "release_date": "",
             "vote_average": 8.0, "vote_count": 10},
        ]
    }
    fake_tmdb = FakeHttp({"https://api.themoviedb.org/3/movie/popular": tmdb_payload})
    from types import SimpleNamespace as _SN2
    tmdb = TmdbChartClient(
        _base_config(), http=fake_tmdb, host_settings=_SN2(TMDB_API_KEY="k"),
    )
    tmdb_items = tmdb.fetch(
        "movie-popular", limit=20,
        filters={"year_min": 2020, "year_max": 2021, "min_rating": 7.0},
    )
    assert [i.title for i in tmdb_items] == ["边界"]
    tmdb_allow = tmdb.fetch(
        "movie-popular", limit=20,
        filters={"year_min": 2020, "year_max": 2021, "min_rating": 7.0, "allow_unrated": True, "allow_missing_year": True},
    )
    assert {i.title for i in tmdb_allow} == {"边界", "无评分", "无年份"}
