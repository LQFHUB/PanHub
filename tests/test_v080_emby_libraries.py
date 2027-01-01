# SPDX-License-Identifier: GPL-3.0-or-later
from types import SimpleNamespace

import httpx
import pytest

from panhub import PanHub
from panhub.search.emby_libraries import EmbyLibraryLabels


CONN = {"host": "http://emby.example/emby/", "apikey": "test-only-token"}


def movie(name="星际探险", tmdb="123", kind="Movie", year=2025):
    result = {"Type": kind, "Name": name, "OriginalTitle": "Space Voyage", "ProductionYear": year}
    if tmdb:
        result["ProviderIds"] = {"Tmdb": tmdb}
    return result


def mock_emby(monkeypatch, handler):
    requests = []
    real_client = httpx.Client

    def dispatch(request):
        requests.append(request)
        return handler(request)

    def factory(**kwargs):
        assert kwargs["follow_redirects"] is False
        return real_client(transport=httpx.MockTransport(dispatch), **kwargs)

    monkeypatch.setattr(httpx, "Client", factory)
    return requests


def test_discover_enriches_with_real_virtual_folder_names_and_deduplicates(monkeypatch):
    def handler(req):
        if req.url.path == "/emby/Library/VirtualFolders/Query":
            folders = [
                {"ItemId": 10, "Name": " 典藏电影 "}, {"Id": "20", "Name": "家庭影厅"},
                {"ItemId": "10", "Name": "重复项目 ID 不采用"}, {"ItemId": "30", "Name": "典藏电影"},
                {"ItemId": "40", "Name": ""}, {"Name": "无 ID"},
            ]
            start = int(req.url.params["StartIndex"])
            return httpx.Response(200, json={"Items": folders[start:start + 1], "TotalRecordCount": len(folders)})
        if req.url.path == "/emby/Items":
            by_parent = {
                "10": [movie(), movie(tmdb="123"), movie("同名但不同影片", "999")],
                "20": [movie("外语标题", "123"), movie("同名但不同影片", "999"), movie(kind="Series")],
                "30": [movie()],
            }
            rows = by_parent[req.url.params["ParentId"]]
            start = int(req.url.params["StartIndex"])
            return httpx.Response(200, json={"Items": rows[start:start + 1], "TotalRecordCount": len(rows)})
        return httpx.Response(404)

    calls = mock_emby(monkeypatch, handler)
    chart = [
        {"media_type": "movie", "title": "译名不同", "tmdb_id": "123"},
        {"media_type": "movie", "title": "Space Voyage", "year": 2025, "douban_id": "555"},
        {"media_type": "tv", "title": "译名不同", "tmdb_id": "123"},
        {"media_type": "movie", "title": "同名但不同影片", "year": 2025, "tmdb_id": "456"},
        {"media_type": "movie", "title": "星际探险", "year": 2024},
        {"media_type": "movie", "title": "星际探险"},
    ]
    plugin = PanHub()
    plugin._discover_service = SimpleNamespace(query=lambda **_: {"items": [dict(row) for row in chart]})
    monkeypatch.setattr(plugin, "_resolve_effective_emby_safe", lambda: CONN)
    plugin._emby_library_labels.page_size = 1
    response = plugin.api_discover()
    assert response["code"] == 0
    assert [item["emby_library_names"] for item in response["data"]["items"]] == [
        ["典藏电影", "家庭影厅"], ["典藏电影", "家庭影厅"], ["家庭影厅"], [], [], ["典藏电影"],
    ]
    assert len(calls) == 13  # 六页库列表，三个库共七页条目
    assert all(req.headers.get("X-Emby-Token") == CONN["apikey"] for req in calls)
    assert all("test-only-token" not in str(req.url) for req in calls)
    assert all(req.url.params["Recursive"] == "true" for req in calls[6:])
    assert all(req.url.params["Fields"] == "ProviderIds,OriginalTitle,ProductionYear" for req in calls[6:])
    plugin.api_discover()
    assert len(calls) == 13  # 多次切换筛选复用索引


def test_without_config_or_movies_does_not_request_emby(monkeypatch):
    requests = mock_emby(monkeypatch, lambda _: httpx.Response(500))
    labels = EmbyLibraryLabels()
    labels.annotate([], CONN)
    items = [{"media_type": "movie", "emby_library_names": ["旧占位"]}]
    labels.annotate(items, {"host": CONN["host"]})
    assert items[0]["emby_library_names"] == []
    assert not requests


@pytest.mark.parametrize("mode", ["empty", "bad_shape", "unauthorized", "timeout", "redirect"])
def test_emby_empty_or_error_gracefully_falls_back_and_is_cached(monkeypatch, mode):
    def handler(req):
        if mode == "empty":
            return httpx.Response(200, json={"Items": [], "TotalRecordCount": 0})
        if mode == "bad_shape":
            return httpx.Response(200, json={"unexpected": [{"Name": "不猜测"}]})
        if mode == "unauthorized":
            return httpx.Response(401)
        if mode == "redirect":
            return httpx.Response(302, headers={"Location": "http://other.example/"})
        raise httpx.ReadTimeout("test timeout", request=req)

    calls = mock_emby(monkeypatch, handler)
    labels = EmbyLibraryLabels()
    items = [{"media_type": "movie", "title": "星际探险", "tmdb_id": "123"}]
    labels.annotate(items, CONN)
    labels.annotate(items, CONN)
    assert items[0]["emby_library_names"] == []
    assert len(calls) == 1


def test_one_failed_library_preserves_other_results_and_config_change_reloads(monkeypatch):
    def handler(req):
        if req.url.host == "other.example":
            return httpx.Response(200, json={"Items": []})
        if req.url.path.endswith("VirtualFolders/Query"):
            return httpx.Response(200, json={"Items": [{"Id": "bad", "Name": "坏库"}, {"Id": "ok", "Name": "好库"}]})
        if req.url.params["ParentId"] == "bad":
            return httpx.Response(500)
        return httpx.Response(200, json={"Items": [movie()]})

    calls = mock_emby(monkeypatch, handler)
    labels = EmbyLibraryLabels()
    items = [{"media_type": "movie", "tmdb_id": "123"}]
    labels.annotate(items, CONN)
    assert items[0]["emby_library_names"] == ["好库"]
    labels.annotate(items, {**CONN, "host": "https://other.example"})
    assert items[0]["emby_library_names"] == []
    assert len(calls) == 4


def test_yearless_douban_title_has_real_library_but_does_not_guess_remakes(monkeypatch):
    def handler(req):
        if req.url.path.endswith("VirtualFolders/Query"):
            return httpx.Response(200, json={"Items": [{"Id": "3", "Name": "电影"}]})
        return httpx.Response(200, json={"Items": [
            {"Name": "欢迎来龙餐馆", "Type": "Movie", "ProductionYear": 2026, "ProviderIds": {"Tmdb": "1391021"}},
            {"Name": "同名电影", "Type": "Movie", "ProductionYear": 2010, "ProviderIds": {"Tmdb": "7060"}},
            {"Name": "同名电影", "Type": "Movie", "ProductionYear": 2020, "ProviderIds": {"Tmdb": "9060"}},
        ]})

    mock_emby(monkeypatch, handler)
    items = [
        {"title": "欢迎来龙餐馆", "media_type": "movie", "year": None, "douban_id": "35811064"},
        {"title": "同名电影", "media_type": "movie"},
        {"title": "同名电影", "media_type": "movie", "year": 2020},
        {"title": "欢迎来龙餐馆", "media_type": "tv"},
        {"title": "欢迎来龙餐馆", "media_type": "movie", "tmdb_id": "123"},
    ]
    EmbyLibraryLabels().annotate(items, CONN)
    assert [item["emby_library_names"] for item in items] == [["电影"], [], ["电影"], [], []]


def test_legacy_virtual_folders_route_is_used_on_404(monkeypatch):
    def handler(req):
        if req.url.path.endswith("/Query"):
            return httpx.Response(404)
        if req.url.path.endswith("/VirtualFolders"):
            return httpx.Response(200, json=[{"ItemId": "old", "Name": "早期服务器的馆藏"}])
        return httpx.Response(200, json={"Items": [movie()]})

    calls = mock_emby(monkeypatch, handler)
    items = [{"media_type": "movie", "tmdb_id": "123"}]
    EmbyLibraryLabels().annotate(items, CONN)
    assert items[0]["emby_library_names"] == ["早期服务器的馆藏"]
    assert len(calls) == 3
