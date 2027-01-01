#!/usr/bin/env python3
"""Chromium smoke test for PanHub's synthetic Vite preview (no live services).

Run `npm run dev -- --host 127.0.0.1 --port 4180` in frontend/, then
`python3 frontend/tests/discover_playwright.py` from the repository root.
Requires Python Playwright with Chromium installed.
"""
import json
import math
import os
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("PANHUB_PREVIEW_URL", "http://127.0.0.1:4180/")
DIST = Path(__file__).resolve().parents[2] / "plugins.v3/panhub/dist/assets"
EMBY_FIXTURE = os.environ.get("PANHUB_EMBY_FIXTURE")


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), page.viewport_size
    assert page.locator(".ph-page:visible").evaluate_all(
        "nodes => nodes.every(n => n.scrollWidth <= n.clientWidth + 1)"
    ), page.viewport_size


def assert_icon(button):
    label = button.get_attribute("aria-label")
    assert label
    expect(button).to_have_attribute("title", label)
    assert not button.inner_text().strip()
    expect(button.locator(".v-icon")).to_be_visible()


def poster_contract(page, mobile=False):
    card = page.locator(".ph-discover-poster").first
    poster = card.locator(".ph-discover-poster__image")
    expect(poster.locator("img")).to_be_visible()
    expect(card.locator(".ph-library-badge")).to_have_text(["家庭影院", "高画质馆藏", "用于验证截断的超长媒体库显示名称示例"])
    rating = card.locator(".ph-discover-poster__rating")
    expect(rating).to_have_text("★ 8.4")
    no_badges = page.locator(".ph-discover-poster").nth(1).locator(".ph-discover-poster__rating, .ph-library-stack")
    expect(no_badges).to_have_count(0)
    expect(page.get_by_role("textbox", name="搜索网盘资源")).to_have_count(0)
    dims = poster.bounding_box()
    badges = card.locator(".ph-library-stack").bounding_box()
    assert math.isclose(dims["width"] / dims["height"], 2 / 3, abs_tol=.004), dims
    assert dims["width"] >= (104 if mobile else 144), dims
    assert 0 < badges["x"] - dims["x"] <= 8 and 0 < badges["y"] - dims["y"] <= 8
    assert badges["width"] < dims["width"] * .75 and badges["height"] < dims["height"] * .37
    score = rating.bounding_box()
    assert 0 < dims["x"] + dims["width"] - score["x"] - score["width"] <= 8
    assert 0 < score["y"] - dims["y"] <= 8 and badges["x"] + badges["width"] < score["x"]
    return card


def desktop(page):
    page.goto(BASE)
    first = poster_contract(page)
    expect(page.get_by_role("tab", name="豆瓣")).to_have_attribute("aria-selected", "true")
    for label in ("排序", "题材", "地区", "年份", "评分"):
        expect(page.get_by_role("group", name=label, exact=True)).to_be_visible()
    details = first.get_by_role("button", name="查看《豆瓣电影 · 样片 1》详情")
    search = first.get_by_role("button", name="搜网盘资源")
    subscribe = first.get_by_role("button", name="未订阅 · 追更订阅")
    expect(search).to_have_css("opacity", "0")
    first.hover()
    expect(search).to_have_css("opacity", "1")
    expect(subscribe).to_have_css("opacity", "1")
    assert_icon(search)
    assert_icon(subscribe)
    image_box = first.locator(".ph-discover-poster__image").bounding_box()
    left, right = search.bounding_box(), subscribe.bounding_box()
    assert 0 < left["x"] - image_box["x"] <= 8
    assert 0 < image_box["x"] + image_box["width"] - right["x"] - right["width"] <= 8
    for button in (left, right):
        assert 0 < image_box["y"] + image_box["height"] - button["y"] - button["height"] <= 8
    neutral = subscribe.evaluate("node => getComputedStyle(node).color")
    subscribe.click()
    subscribed = first.get_by_role("button", name="已订阅 · 管理订阅")
    assert_icon(subscribed)
    assert neutral != subscribed.evaluate("node => getComputedStyle(node).color")
    subscribed.click()
    confirm = page.get_by_role("dialog").filter(has_text="取消追更订阅")
    confirm.get_by_role("button", name="保留订阅").click()
    expect(confirm).not_to_be_visible()
    expect(subscribed).to_be_focused()
    subscribed.click()
    confirm.get_by_role("button", name="取消追更", exact=True).click()
    expect(subscribe).to_be_attached()
    page.mouse.move(1270, 50)
    details.focus()
    expect(search).to_have_css("opacity", "1")
    details.press("Enter")
    dialog = page.get_by_role("dialog", name="豆瓣电影 · 样片 1 · 影片详情")
    expect(dialog.get_by_role("heading", name="剧情简介")).to_be_visible()
    expect(dialog.get_by_text("用于验证截断的超长媒体库显示名称示例")).to_be_visible()
    expect(dialog.get_by_text("PT 搜索")).to_have_count(0)
    dialog.get_by_role("button", name="追更订阅").click()
    expect(dialog.get_by_role("button", name="已订阅")).to_be_disabled()
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(details).to_be_focused()

    page.get_by_role("tab", name="TMDB").click()
    expect(page.get_by_role("tab", name="TMDB")).to_have_attribute("aria-selected", "true")
    page.get_by_role("button", name="剧集", exact=True).click()
    expect(page.get_by_role("button", name="查看《TMDB剧集 · 样片 1》详情")).to_be_visible()
    region = page.get_by_role("group", name="地区", exact=True).get_by_role("button", name="日本")
    region.click()
    expect(region).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_role("button", name="查看《TMDB剧集 · 样片 1》详情")).to_be_visible()
    no_overflow(page)

    first.hover()
    search.click()
    expect(page.get_by_role("heading", name="资源搜索结果")).to_be_focused()
    expect(page.get_by_text("TMDB剧集 · 样片 1 · 网盘示例资源")).to_be_visible()
    expect(page.get_by_role("button", name="一键转存")).to_be_visible()
    assert_icon(page.get_by_role("button", name="清空搜索缓存"))
    assert_icon(page.get_by_role("button", name="转存历史"))
    page.get_by_role("button", name="返回影视榜单").click()
    expect(search).to_be_focused()
    expect(page.get_by_role("tab", name="TMDB")).to_have_attribute("aria-selected", "true")
    expect(region).to_have_attribute("aria-pressed", "true")

    page.mouse.move(800, 500)
    page.mouse.wheel(0, 2200)
    expect(page.get_by_role("button", name="查看《TMDB剧集 · 样片 31》详情")).to_be_attached()
    selected = page.get_by_role("button", name="查看《TMDB剧集 · 样片 31》详情")
    selected.scroll_into_view_if_needed()
    scroll_before = page.evaluate("window.scrollY")
    assert scroll_before > 0
    selected.click()
    page.get_by_role("dialog").get_by_role("button", name="搜网盘资源").click()
    expect(page.get_by_text("TMDB剧集 · 样片 31 · 网盘示例资源")).to_be_visible()
    expect(page.get_by_role("button", name="剧集")).to_have_attribute("aria-pressed", "true")
    page.get_by_role("button", name="返回影视榜单").click()
    assert abs(page.evaluate("window.scrollY") - scroll_before) < 4
    no_overflow(page)

    page.get_by_role("button", name="侧栏搜索").click()
    expect(page.get_by_role("heading", name="网盘搜索")).to_be_visible()
    assert_icon(page.get_by_role("button", name="全部类型"))
    keyword = page.get_by_role("textbox", name="搜索关键词")
    keyword.fill("星海")
    keyword.press("Enter")
    expect(page.get_by_role("heading", name="资源搜索结果")).to_be_visible()
    expect(page.get_by_text("星海 · 网盘示例资源")).to_be_visible()
    page.get_by_role("button", name="侧栏订阅").click()
    follow = page.get_by_role("button", name="追更订阅", exact=True)
    chart = page.get_by_role("button", name="自动榜单", exact=True)
    assert_icon(follow)
    assert_icon(chart)
    expect(follow).to_have_attribute("aria-pressed", "true")
    chart.click()
    expect(chart).to_have_attribute("aria-pressed", "true")
    follow.click()
    expect(follow).to_have_attribute("aria-pressed", "true")
    no_overflow(page)

    page.get_by_role("button", name="插件配置", exact=True).click()
    tabs = page.locator(".panhub-modal-tabs")
    expect(tabs).to_be_visible()
    assert tabs.get_by_role("tab").first.bounding_box()["height"] == 46
    tabs.get_by_role("tab", name="302 与 MediaWarp").click()
    body = page.locator(".panhub-modal-body")
    page.wait_for_function("""() => {
      const node = document.querySelector('.panhub-modal-body');
      return node.scrollHeight > node.clientHeight && !node.querySelector('.v-window--is-transitioning');
    }""")
    body.hover()
    for _ in range(4):
        page.mouse.wheel(0, 350)
        page.wait_for_timeout(150)
        if body.evaluate("node => node.scrollTop > 0"):
            break
    assert body.evaluate("node => node.scrollTop > 0")
    page.locator('button[value="page"]').click()
    expect(page.locator(".panhub-modal-shell")).to_be_visible()


def phone(page):
    page.goto(BASE)
    card = poster_contract(page, mobile=True)
    filters = page.get_by_role("button", name="筛选", exact=True)
    expect(filters).to_have_attribute("aria-expanded", "false")
    expect(page.get_by_role("group", name="评分")).not_to_be_visible()
    filters.click()
    expect(page.get_by_role("group", name="评分")).to_be_visible()
    page.get_by_role("button", name="8.5+").click()
    expect(page.get_by_role("button", name="8.5+")).to_have_attribute("aria-pressed", "true")
    no_overflow(page)
    search = card.get_by_role("button", name="搜网盘资源")
    subscribe = card.get_by_role("button", name="未订阅 · 追更订阅")
    for action in (search, subscribe):
        expect(action).to_have_css("opacity", "1")
        assert action.bounding_box()["width"] >= 44
    subscribe.tap()
    expect(card.get_by_role("button", name="已订阅 · 管理订阅")).to_be_visible()
    search.tap()
    expect(page.get_by_role("heading", name="资源搜索结果")).to_be_visible()
    expect(page.get_by_role("button", name="一键转存")).to_be_visible()
    no_overflow(page)
    page.get_by_role("button", name="返回影视榜单").click()
    expect(page.get_by_role("button", name="8.5+")).to_have_attribute("aria-pressed", "true")
    no_overflow(page)


def federation(page):
    def serve_asset(route):
        asset = DIST / Path(urlparse(route.request.url).path).name
        if asset.is_file():
            route.fulfill(path=asset)
        else:
            route.abort()

    page.route("**/__panhub_release/**", serve_asset)
    page.goto(BASE)
    items = json.loads(Path(EMBY_FIXTURE).read_text()) if EMBY_FIXTURE else [
        {"id": 1, "title": "联邦构建示例", "media_type": "movie", "source": "douban", "emby_library_names": ["示例媒体库"]},
    ]
    names = page.evaluate("""async items => {
      const vue = await import('/node_modules/.vite/deps/vue.js');
      const vuetify = await import('/node_modules/.vite/deps/vuetify.js');
      const components = await import('/node_modules/.vite/deps/vuetify_components.js');
      const directives = await import('/node_modules/.vite/deps/vuetify_directives.js');
      const remote = await import('/__panhub_release/remoteEntry.js');
      const share = value => ({ '0.0.0': { get: async () => () => value } });
      remote.init({ vue: share(vue), vuetify: share(vuetify), 'vuetify/styles': share({}) });
      const exposed = ['Page', 'Config', 'Dashboard', 'AppPage', 'AppPageSearch', 'AppPageSubscribe'];
      const exports = await Promise.all(exposed.map(async name => (await remote.get('./' + name))()));
      if (exports.some(value => typeof value.setup !== 'function')) throw new Error('无效的联邦导出');
      const mount = document.createElement('div');
      mount.id = 'release-smoke';
      document.body.append(mount);
      const api = { get: async () => ({ code: 0, data: { items } }) };
      vue.createApp({ render: () => vue.h(components.VApp, null, { default: () => vue.h(exports[3], { api }) }) })
        .use(vuetify.createVuetify({ components, directives })).mount(mount);
      return exposed;
    }""", items)
    assert len(names) == 6
    release = page.locator("#release-smoke")
    for item in items:
        button = release.get_by_role("button", name=f"查看《{item['title']}》详情", exact=True)
        expect(button).to_be_visible()
        badges = button.locator(".ph-library-badge")
        library_names = item["emby_library_names"]
        if library_names:
            expect(badges).to_have_text(library_names)
        else:
            expect(badges).to_have_count(0)
    no_overflow(page)


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    for name, viewport, test in [("桌面", {"width": 1280, "height": 900}, desktop),
                                 ("触屏", {"width": 320, "height": 700}, phone),
                                 ("生产联邦", {"width": 1280, "height": 900}, federation)]:
        page = browser.new_page(viewport=viewport, has_touch=name == "触屏", is_mobile=name == "触屏")
        failures = []
        page.on("pageerror", lambda error: failures.append(str(error)))
        page.on("console", lambda message: failures.append(message.text) if message.type == "error" else None)
        test(page)
        assert not failures, failures
        print(f"{name} Chromium 验收通过：无 console.error 或 pageerror")
        page.close()
    browser.close()
