#!/usr/bin/env python3
"""Chromium smoke test for PanHub's synthetic Vite preview (no live services).

Run `npm run dev -- --host 127.0.0.1 --port 4180` in frontend/, then
`python3 frontend/tests/discover_playwright.py` from the repository root.
Requires Python Playwright with Chromium installed.
"""
import json
import math
import os
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("PANHUB_PREVIEW_URL", "http://127.0.0.1:4180/")
DIST = Path(__file__).resolve().parents[2] / "plugins.v3/panhub/dist/assets"
EMBY_FIXTURE = os.environ.get("PANHUB_EMBY_FIXTURE")
SHOTS = os.environ.get("PANHUB_SCREENSHOTS")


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


def library_contract(poster, names, truncated=()):
    badges = poster.locator(".ph-library-badge")
    expect(badges).to_have_count(len(names))
    if not names:
        expect(poster.locator(".ph-library-stack")).to_have_count(0)
        return

    expect(badges).to_have_text(names)
    dims = poster.bounding_box()
    score = poster.locator(".ph-discover-poster__rating").bounding_box()
    previous_bottom = dims["y"]
    for index, name in enumerate(names):
        badge = badges.nth(index)
        expect(badge).to_have_attribute("title", name)
        expect(badge).to_have_css("backdrop-filter", "blur(8px) saturate(1.15)")
        expect(badge).to_have_css("border-top-style", "solid")
        text = badge.locator(".ph-library-badge__name")
        if index in truncated:
            expect(text).to_have_css("text-overflow", "ellipsis")
            assert text.evaluate("node => node.scrollWidth > node.clientWidth"), name
        box = badge.bounding_box()
        assert 0 < box["x"] - dims["x"] <= 8
        assert box["width"] <= min(144, dims["width"] * .76)
        assert box["y"] > previous_bottom
        previous_bottom = box["y"] + box["height"]
        assert previous_bottom < dims["y"] + dims["height"]
        if score:
            assert box["x"] + box["width"] + 3 <= score["x"]
    if score:
        assert 0 < dims["x"] + dims["width"] - score["x"] - score["width"] <= 8
        assert 0 < score["y"] - dims["y"] <= 8


def poster_contract(page, mobile=False):
    cards = page.locator(".ph-discover-poster")
    card = cards.first
    poster = card.locator(".ph-discover-poster__image")
    expect(poster.locator("img")).to_be_visible()
    expect(poster.locator(".ph-discover-poster__rating")).to_have_text("★ 8.4")
    expect(cards.nth(1).locator(".ph-poster-badges")).to_have_count(0)
    expect(page.get_by_role("textbox", name="搜索网盘资源")).to_have_count(0)
    dims = poster.bounding_box()
    assert math.isclose(dims["width"] / dims["height"], 2 / 3, abs_tol=.004), dims
    assert dims["width"] >= (104 if mobile else 144), dims
    library_contract(poster, ["家庭影院", "高画质馆藏", "用于验证截断的超长媒体库显示名称示例"], truncated=(2,))
    library_contract(cards.nth(1).locator(".ph-discover-poster__image"), [])
    library_contract(cards.nth(2).locator(".ph-discover-poster__image"), ["电影"])
    library_contract(cards.nth(3).locator(".ph-discover-poster__image"),
                     ["这是一个需要截断但仍可查看完整名称的单库媒体库样例"], truncated=(0,))
    return card


def action_state(visible, *actions):
    for action in actions:
        expect(action).to_have_css("opacity", "1" if visible else "0")
        expect(action).to_have_css("pointer-events", "auto" if visible else "none")
        # Check actual hit testing, including the effect of the scrim and its stacking order.
        hit = action.evaluate("""node => {
            const { x, y, width, height } = node.getBoundingClientRect();
            return node.contains(document.elementFromPoint(x + width / 2, y + height / 2));
        }""")
        assert hit == visible


def detail_contract(page, dialog, mobile=False):
    expect(dialog.get_by_role("heading", name="剧情简介")).to_be_visible()
    expect(dialog.get_by_text("用于验证截断的超长媒体库显示名称示例")).to_be_visible()
    expect(dialog.get_by_text("118 分钟", exact=False)).to_be_visible()
    expect(dialog.get_by_text("示例导演", exact=True)).to_be_attached()
    expect(dialog.get_by_text("示例主演", exact=True)).to_be_attached()
    expect(dialog.locator(".ph-detail__rating")).to_contain_text("8.4")
    expect(dialog.get_by_role("button", name="搜索网盘资源")).to_be_visible()
    expect(dialog.get_by_text("PT 搜索")).to_have_count(0)
    hero = dialog.locator(".ph-detail__hero")
    assert hero.evaluate("node => getComputedStyle(node, '::before').backgroundImage.includes('linear-gradient')")
    expect(dialog.locator(".ph-detail__backdrop")).to_have_css("filter", "blur(14px) saturate(0.85)")
    poster = dialog.locator(".ph-detail__poster").bounding_box()
    assert math.isclose(poster["width"] / poster["height"], 2 / 3, abs_tol=.006), poster
    heading = dialog.locator(".ph-detail__heading").bounding_box()
    assert heading["x"] >= poster["x"] + poster["width"]
    scroller = dialog.locator(".ph-detail__scroll")
    assert scroller.evaluate("node => node.scrollWidth <= node.clientWidth + 1")
    no_overflow(page)
    if SHOTS:
        page.screenshot(path=str(Path(SHOTS) / f"detail-{'390' if mobile else '1280'}.png"), animations="disabled")
    if mobile:
        assert scroller.evaluate("node => node.scrollHeight > node.clientHeight")
        scroller.hover()
        page.mouse.wheel(0, 450)
        page.wait_for_function("document.querySelector('.ph-detail__scroll').scrollTop > 0")
        expect(dialog.get_by_role("button", name="关闭详情")).to_be_visible()


def desktop(page):
    page.goto(BASE)
    first = poster_contract(page)
    expect(page.get_by_role("tab", name="豆瓣")).to_have_attribute("aria-selected", "true")
    for label in ("排序", "题材", "地区", "年份", "评分"):
        expect(page.get_by_role("group", name=label, exact=True)).to_be_visible()
    details = first.get_by_role("button", name="查看《豆瓣电影 · 样片 1》详情")
    search = first.get_by_role("button", name="搜网盘资源")
    subscribe = first.get_by_role("button", name="未订阅 · 追更订阅")
    assert page.evaluate("matchMedia('(hover: hover)').matches")
    action_state(False, search, subscribe)
    poster = first.locator(".ph-discover-poster__image")
    scrim_opacity = "node => getComputedStyle(node, '::after').opacity"
    assert poster.evaluate(scrim_opacity) == "0"
    expect(search).to_have_css("transition-duration", "0.18s, 0.18s, 0.15s")
    first.hover()
    action_state(True, search, subscribe)
    assert poster.evaluate(scrim_opacity) == "1"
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
    expect(subscribed).to_be_focused()
    page.mouse.move(1270, 50)
    action_state(False, search, subscribed)
    assert poster.evaluate(scrim_opacity) == "0"
    first.hover()
    action_state(True, search, subscribed)
    subscribed.click()
    confirm = page.get_by_role("dialog").filter(has_text="取消追更订阅")
    confirm.get_by_role("button", name="保留订阅").click()
    expect(confirm).not_to_be_visible()
    expect(subscribed).to_be_focused()
    first.hover()
    subscribed.click()
    confirm.get_by_role("button", name="取消追更", exact=True).click()
    expect(confirm).not_to_be_visible()
    expect(subscribe).to_be_focused()
    page.mouse.move(1270, 50)
    details.focus()
    expect(details).to_be_focused()
    action_state(False, search, subscribe)
    page.keyboard.press("Tab")
    expect(search).to_be_focused()
    action_state(True, search, subscribe)
    page.keyboard.press("Tab")
    expect(subscribe).to_be_focused()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Shift+Tab")
    expect(details).to_be_focused()
    action_state(True, search, subscribe)
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="豆瓣电影 · 样片 1 · 影片详情")
    detail_contract(page, dialog)
    dialog.get_by_role("button", name="添加追更订阅").click()
    expect(dialog.get_by_role("button", name="已订阅追更")).to_be_disabled()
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
    page.get_by_role("button", name="返回网盘榜单").click()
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
    page.get_by_role("dialog").get_by_role("button", name="搜索网盘资源").click()
    expect(page.get_by_text("TMDB剧集 · 样片 31 · 网盘示例资源")).to_be_visible()
    expect(page.get_by_role("button", name="剧集")).to_have_attribute("aria-pressed", "true")
    page.get_by_role("button", name="返回网盘榜单").click()
    assert abs(page.evaluate("window.scrollY") - scroll_before) < 4
    no_overflow(page)

    page.get_by_role("button", name="独立搜索组件预览").click()
    expect(page.get_by_role("heading", name="网盘搜索")).to_be_visible()
    assert_icon(page.get_by_role("button", name="全部类型"))
    keyword = page.get_by_role("textbox", name="搜索关键词")
    keyword.fill("星海")
    keyword.press("Enter")
    expect(page.get_by_role("heading", name="资源搜索结果")).to_be_visible()
    expect(page.get_by_text("星海 · 网盘示例资源")).to_be_visible()
    page.get_by_role("button", name="网盘订阅").click()
    expect(page.get_by_role("heading", name="网盘订阅")).to_be_visible()
    follow = page.get_by_role("button", name="追更订阅", exact=True)
    chart = page.get_by_role("button", name="榜单订阅", exact=True)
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
    expect(page.locator(".panhub-modal-body").get_by_label("302 反代监听端口")).to_be_visible()
    page.locator('button[value="page"]').click()
    expect(page.locator(".panhub-modal-shell")).to_be_visible()


def phone(page):
    page.goto(BASE)
    card = poster_contract(page, mobile=True)
    card.get_by_role("button", name="查看《豆瓣电影 · 样片 1》详情").tap()
    dialog = page.get_by_role("dialog", name="豆瓣电影 · 样片 1 · 影片详情")
    detail_contract(page, dialog, mobile=True)
    dialog.get_by_role("button", name="关闭详情").tap()
    expect(dialog).not_to_be_visible()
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
    assert page.evaluate("matchMedia('(hover: none)').matches")
    card.scroll_into_view_if_needed()
    action_state(True, search, subscribe)
    for action in (search, subscribe):
        assert action.bounding_box()["width"] >= 44
    subscribe.tap()
    expect(card.get_by_role("button", name="已订阅 · 管理订阅")).to_be_visible()
    search.tap()
    expect(page.get_by_role("heading", name="资源搜索结果")).to_be_visible()
    expect(page.get_by_role("button", name="一键转存")).to_be_visible()
    no_overflow(page)
    page.get_by_role("button", name="返回网盘榜单").click()
    expect(page.get_by_role("button", name="8.5+")).to_have_attribute("aria-pressed", "true")
    no_overflow(page)


def link_checks(page):
    page.goto(BASE)
    page.get_by_role("button", name="独立搜索组件预览").click()
    keyword = page.get_by_role("textbox", name="搜索关键词")
    keyword.fill("验活展示")
    keyword.press("Enter")
    active = page.locator('[data-result-list="active"]')
    rows = active.locator(".ph-share-row")
    collapsed = page.get_by_role("button", name="展开查看", exact=True)
    expanded = page.get_by_role("button", name="收起", exact=True)
    disclosure = page.locator(".ph-invalid-disclosure")
    invalid = page.locator('[data-result-list="invalid"] .ph-share-row')
    expect(rows).to_have_count(3)
    expect(page.get_by_text("https://115.com/s/gone", exact=True)).to_be_visible()
    expect(page.get_by_text("检测中", exact=True)).to_have_count(3)
    gone = rows.filter(has_text="验活展示 · gone")
    expect(gone.get_by_role("button", name="一键转存")).to_be_enabled()
    expect(disclosure).to_contain_text("已隐藏 1 条失效链接")
    expect(rows).to_have_count(2)
    expect(gone).to_have_count(0)
    expect(invalid).to_have_count(0)
    assert active.bounding_box()['y'] + active.bounding_box()['height'] <= disclosure.bounding_box()['y']
    expect(collapsed).to_have_attribute("aria-expanded", "false")
    collapsed.focus()
    collapsed.press("Enter")
    expect(expanded).to_have_attribute("aria-expanded", "true")
    expect(invalid).to_have_count(1)
    gone = invalid.filter(has_text="验活展示 · gone")
    expect(gone.get_by_text("已失效", exact=True)).to_have_attribute("title", "分享已取消")
    expect(gone.get_by_text("失效原因：分享已取消", exact=True)).to_be_visible()
    expect(gone).to_have_class(re.compile('ph-share-row--invalid'))
    expect(gone.locator(".ph-result-title")).to_have_css("opacity", "0.72")
    expect(gone.get_by_role("button", name="一键转存")).to_be_disabled()
    expect(gone.get_by_role("button", name="预览")).to_be_disabled()
    expect(rows.filter(has_text="验活展示 · ok").get_by_text("有效", exact=True)).to_be_visible()
    unknown = rows.filter(has_text="验活展示 · maybe")
    expect(unknown.get_by_text("未验证", exact=True)).to_have_attribute("title", "检测超时")
    expect(unknown.get_by_role("button", name="一键转存")).to_be_enabled()
    if SHOTS:
        page.screenshot(path=str(Path(SHOTS) / "link-checks.png"), animations="disabled")

    expanded.click()
    expect(invalid).to_have_count(0)
    collapsed.click()
    page.get_by_role("button", name="体积", exact=True).click()
    expect(invalid).to_have_count(0)
    collapsed.click()
    page.get_by_role("button", name="Telegram 频道", exact=True).click()
    expect(invalid).to_have_count(0)
    collapsed.click()
    keyword.press("Enter")
    expect(disclosure).to_contain_text("已隐藏 1 条失效链接")
    expect(invalid).to_have_count(0)

    collapsed.click()
    keyword.fill("验活全失效")
    expect(invalid).to_have_count(0)
    keyword.press("Enter")
    expect(rows).to_have_count(2)
    expect(disclosure).to_contain_text("当前 2 条结果均已失效")
    expect(rows).to_have_count(0)
    expect(page.get_by_text("未找到匹配资源")).to_have_count(0)
    collapsed.click()
    expect(invalid).to_have_count(2)
    expect(invalid.get_by_text("已失效", exact=True)).to_have_count(2)
    expanded.click()
    expect(invalid).to_have_count(0)

    keyword.fill("验活无结果")
    keyword.press("Enter")
    expect(page.get_by_text("未找到匹配资源")).to_be_visible()
    expect(disclosure).to_have_count(0)

    keyword.fill("验活批次")
    keyword.press("Enter")
    expect(rows).to_have_count(6)
    expect(rows.filter(has_text="验活批次 · second").get_by_text("有效", exact=True)).to_be_visible()
    expect(rows.filter(has_text="验活批次 · first1").get_by_text("检测中", exact=True)).to_be_visible()
    expect(page.get_by_text("有效", exact=True)).to_have_count(6)

    keyword.fill("验活旧词")
    keyword.press("Enter")
    expect(rows.filter(has_text="验活旧词 · race").get_by_text("检测中", exact=True)).to_be_visible()
    keyword.fill("验活新词")
    keyword.press("Enter")
    race = rows.filter(has_text="验活新词 · race")
    expect(race.get_by_text("有效", exact=True)).to_be_visible()
    # Mock transport intentionally ignores AbortSignal; old invalid result must never overwrite the same URL.
    page.wait_for_timeout(2500)
    expect(race.get_by_text("有效", exact=True)).to_be_visible()
    expect(disclosure).to_have_count(0)

    keyword.fill("验活换筛选")
    keyword.press("Enter")
    expect(rows.filter(has_text="验活换筛选 · race").get_by_text("检测中", exact=True)).to_be_visible()
    page.get_by_role("button", name="电影", exact=True).click()
    keyword.press("Enter")
    race = rows.filter(has_text="验活换筛选 · race")
    expect(race.get_by_text("有效", exact=True)).to_be_visible()
    page.wait_for_timeout(2500)
    expect(race.get_by_text("有效", exact=True)).to_be_visible()
    expect(disclosure).to_have_count(0)

    keyword.fill("验活旧词")
    keyword.press("Enter")
    expect(rows.filter(has_text="验活旧词 · race").get_by_text("检测中", exact=True)).to_be_visible()
    page.get_by_role("button", name="网盘榜单").click()
    expect(page.locator(".ph-discover-poster").first).to_be_visible()
    expect(page.get_by_text("检测中", exact=True)).to_have_count(0)
    no_overflow(page)


def search_controls(page):
    page.goto(BASE)
    page.get_by_role('button', name='独立搜索组件预览').click()
    form = page.get_by_role('search')
    media = form.get_by_role('group', name='媒体类型')
    sizes = [media.get_by_role('button', name=name, exact=True).bounding_box() for name in ('全部类型', '电影', '剧集')]
    gaps = [right['x'] - left['x'] - left['width'] for left, right in zip(sizes, sizes[1:])]
    assert all(rect['width'] >= 34 and rect['height'] >= 34 for rect in sizes), sizes
    assert min(gaps) >= 4, gaps
    media_box = media.bounding_box()
    submit = form.get_by_role('button', name='提交网盘资源搜索', exact=True)
    assert submit.bounding_box()['x'] - media_box['x'] - media_box['width'] >= 8
    assert sizes[0]['x'] - media_box['x'] >= 3
    assert media_box['x'] + media_box['width'] - sizes[-1]['x'] - sizes[-1]['width'] >= 3
    keyword = form.get_by_role('textbox', name='搜索关键词')
    input_box = form.locator('.v-field').bounding_box()
    form_gap = (media_box['x'] - input_box['x'] - input_box['width'] if media_box['y'] < input_box['y'] + input_box['height']
                else media_box['y'] - input_box['y'] - input_box['height'])
    assert form_gap >= 8, form_gap

    sources = page.get_by_role('group', name='搜索来源')
    pan = sources.get_by_role('button', name='PanSou', exact=True)
    tg = sources.get_by_role('button', name='Telegram 频道', exact=True)
    expect(pan).to_have_attribute('aria-pressed', 'true')
    expect(tg).to_have_attribute('aria-pressed', 'false')
    keyword.fill('验活换来源')
    submit.click()
    rows = page.locator('.ph-share-row')
    expect(rows).to_have_count(1)
    expect(rows.get_by_text('PanSou', exact=True)).to_be_visible()
    expect(rows.get_by_text('检测中', exact=True)).to_be_visible()
    tg.click()
    expect(pan).to_have_attribute('aria-pressed', 'false')
    expect(tg).to_have_attribute('aria-pressed', 'true')
    expect(rows).to_have_count(2)
    expect(rows.get_by_text('PanSou', exact=True)).to_have_count(0)
    expect(rows.get_by_text('Telegram 频道', exact=True)).to_have_count(2)
    expect(rows.get_by_text('有效', exact=True)).to_have_count(2)
    page.wait_for_timeout(2500)
    expect(rows.get_by_text('有效', exact=True)).to_have_count(2)
    expect(page.locator('.ph-invalid-disclosure')).to_have_count(0)
    tg.click()
    expect(tg).to_have_attribute('aria-pressed', 'true')
    expect(rows).to_have_count(2)

    keyword.fill('验活慢查询')
    pan.click()
    expect(page.get_by_text('正在聚合检索网盘资源...')).to_be_visible()
    expect(rows).to_have_count(0)
    tg.click()
    expect(rows).to_contain_text('fast-query')
    page.wait_for_timeout(2250)
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text('fast-query')
    expect(page.get_by_text('slow-query', exact=False)).to_have_count(0)

    rows.get_by_role('button', name='一键转存').click()
    dialog = page.locator('.ph-transfer-dialog')
    expect(dialog.get_by_text('一键转存到网盘', exact=True)).to_be_visible()
    expect(dialog.locator('xpath=..')).to_have_css('transform', 'none')
    expect(dialog.locator('.v-field-label--floating')).to_have_count(0)
    expect(dialog.locator('.ph-transfer-label')).to_have_count(8)

    def field(role, label):
        return dialog.get_by_role(role, name=label, exact=True).locator('xpath=ancestor::*[contains(@class,"v-field ")][1]')

    def aligned(a, b, side_by_side=True):
        left, right = a.bounding_box(), b.bounding_box()
        assert left and right and abs(left['height'] - right['height']) <= 2, (left, right)
        if side_by_side:
            assert abs(left['y'] - right['y']) <= 1, (left, right)
            assert right['x'] > left['x'] + left['width'], (left, right)
        else:
            assert left['y'] + left['height'] < right['y'], (left, right)
        return [(r['y'], r['y'] + r['height'], r['height']) for r in (left, right)]

    desktop = page.viewport_size['width'] >= 600
    directory = aligned(field('textbox', '目标保存目录'), dialog.get_by_role('button', name='浏览网盘目录'))
    strategy = aligned(field('combobox', '重复冲突策略'), dialog.locator('.ph-transfer-dialog__switch'), desktop)
    aligned(field('textbox', '分享链接'), field('textbox', '提取码'), desktop)
    aligned(field('combobox', '目标网盘账号'), field('combobox', '媒体类型'), desktop)
    dialog.get_by_role('checkbox', name='按片名建子目录').click()
    expect(dialog.get_by_role('textbox', name='子目录名称')).to_be_visible()
    expect(dialog.locator('.v-field-label--floating')).to_have_count(0)
    expect(dialog.get_by_role('button', name='确认转存')).to_be_enabled()
    dialog.get_by_role('button', name='关闭', exact=True).click()
    expect(dialog).not_to_be_visible()
    no_overflow(page)
    print(f"{page.viewport_size}：媒体图标 {sizes[0]['width']:g}×{sizes[0]['height']:g}px、间距 {gaps}px；"
          f"转存控件 (top,bottom,height) 目录 {directory}、冲突策略/建目录 {strategy}")


def host_search(page):
    page.goto(BASE)
    expect(page.locator(".ph-discover-poster").first).to_be_visible()
    # NAS MoviePilot v3.1: Vuetify overlay activator wraps a native input + shortcut badge;
    # mobile instead renders a fullscreen search dialog with a separate submit button.
    page.evaluate("""() => {
      const header = document.createElement('header');
      header.innerHTML = `
        <div id="desktop-host" class="search-desktop-activator" aria-expanded="true">
          <div class="search-input-wrapper">
            <i class="mdi mdi-magnify search-input-icon"></i>
            <input type="text" id="global-media-search" class="search-native-input"
                   aria-label="搜索电影、剧集以及更多..." placeholder="搜索电影、剧集以及更多...">
            <kbd class="search-shortcut-badge">Ctrl+K</kbd>
          </div>
        </div>
        <div id="mobile-host" class="search-dialog" hidden>
          <div class="search-header"><div class="search-input-wrapper">
            <input type="text" id="global-media-search" class="search-native-input">
            <button type="button" class="search-submit-btn"><i class="mdi mdi-magnify"></i></button>
          </div></div>
        </div>
        <input id="unrelated-search" type="search">`;
      document.body.prepend(header);
      window.hubTestHostEvents = [];
      const listen = (nodes, type, fn) => header.querySelectorAll(nodes).forEach(node => node.addEventListener(type, fn));
      listen('input', 'keydown', event => {
        if (event.key === 'Enter') window.hubTestHostEvents.push(event.target.value);
        if (event.key === 'Escape') {
          event.stopPropagation();
          const dialog = event.target.closest('.search-dialog');
          if (dialog) dialog.hidden = true;
          event.target.closest('.search-desktop-activator')?.setAttribute('aria-expanded', 'false');
        }
      });
      listen('.search-submit-btn', 'click', () => window.hubTestHostEvents.push('mobile-click'));
    }""")
    host = page.locator("#desktop-host input")
    events = lambda: page.evaluate("window.hubTestHostEvents")
    heading = page.get_by_role("heading", name="资源搜索结果")
    back = page.get_by_role("button", name="返回网盘榜单")

    # Inputs outside the actual host search markup are not intercepted.
    unrelated = page.locator("#unrelated-search")
    unrelated.fill("其他输入")
    unrelated.press("Enter")
    assert events() == ["其他输入"]
    host.fill("  欢迎来龙餐馆  ")
    composed_enter = host.evaluate("""node => node.dispatchEvent(new KeyboardEvent('keydown', {
        key: 'Enter', bubbles: true, cancelable: true, isComposing: true,
    }))""")
    assert composed_enter  # Don't cancel the IME's own default action.
    expect(heading).to_have_count(0)
    assert events() == ["其他输入"]
    host.press("Enter")
    expect(heading).to_be_focused()
    expect(page.get_by_text("欢迎来龙餐馆 · 网盘示例资源")).to_be_visible()
    expect(page.locator("#desktop-host")).to_have_attribute("aria-expanded", "false")
    assert events() == ["其他输入"]

    # While the results are visible, and again after unmounting, host Enter is untouched.
    host.fill("结果页宿主搜索")
    host.press("Enter")
    assert events() == ["其他输入", "结果页宿主搜索"]
    back.click()
    mobile = page.locator("#mobile-host")
    mobile.evaluate("node => node.hidden = false")
    mobile.locator("input").fill("移动端提交")
    mobile.locator("button i").click()
    expect(page.get_by_text("移动端提交 · 网盘示例资源")).to_be_visible()
    expect(mobile).not_to_be_visible()
    assert events() == ["其他输入", "结果页宿主搜索"]

    back.click()
    # Support submit too if the host wraps this same activator in a form.
    host.evaluate("""node => {
      const activator = node.closest('.search-desktop-activator');
      const form = document.createElement('form');
      activator.before(form);
      form.append(activator);
      form.addEventListener('submit', event => {
        event.preventDefault();
        window.hubTestHostEvents.push('form-submit');
      });
    }""")
    host.fill("表单提交")
    host.evaluate("node => node.form.requestSubmit()")
    expect(page.get_by_text("表单提交 · 网盘示例资源")).to_be_visible()
    assert events() == ["其他输入", "结果页宿主搜索"]
    back.click()
    page.get_by_role("button", name="网盘订阅").click()
    expect(page.get_by_role("heading", name="网盘订阅")).to_be_visible()
    host.fill("卸载后宿主搜索")
    host.press("Enter")
    mobile.evaluate("node => node.hidden = false")
    mobile.locator("button i").click()
    assert events() == ["其他输入", "结果页宿主搜索", "卸载后宿主搜索", "form-submit", "mobile-click"], events()


def subscription_types(page):
    page.add_init_script("""window.subscriptionWrites = [];
        window.addEventListener('panhub:subscription-fixture', event => window.subscriptionWrites.push(event.detail));""")
    page.goto(urljoin(BASE, '?subscription-fixture'))
    page.get_by_role('button', name='网盘订阅', exact=True).click()
    view = page.locator('.panhub-subscriptions')
    types = page.get_by_role('group', name='订阅类型')
    movie = types.get_by_role('button', name='电影')
    tv = types.get_by_role('button', name='电视剧')
    mixed = types.get_by_role('button', name='混合')
    expect(movie).to_have_text('电影 21')
    expect(tv).to_have_text('电视剧 2')
    expect(mixed).to_have_text('混合 1')
    expect(movie).to_have_attribute('aria-pressed', 'true')
    expect(view.get_by_role('article')).to_have_count(20)
    expect(view.get_by_role('article', name='电视剧订阅：群星')).to_have_count(0)
    expect(view.get_by_text('第 9 季', exact=True)).to_have_count(0)
    no_overflow(page)
    view.locator('.v-pagination').get_by_role('button').filter(has_text=re.compile(r'^2$')).click()
    expect(view.get_by_role('article', name='电影订阅 21')).to_be_visible()
    expect(view.get_by_role('article')).to_have_count(1)

    def open_editor(type_title):
        view.get_by_role('button', name='新建订阅', exact=True).first.click()
        dialog = page.get_by_role('dialog').filter(has_text='新建追更订阅')
        expect(dialog.locator('.v-select__selection').first).to_have_text(type_title)
        assert_editor_layout(dialog)
        return dialog

    def assert_editor_layout(dialog):
        assert dialog.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        assert dialog.locator('.v-card-text').evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        expect(dialog.locator('.v-field-label')).to_have_count(0)
        for label in ('原始标题', '关键词', '搜索源', '网盘类型', '最低画质', '最小体积', '最大体积'):
            expect(dialog.get_by_text(label, exact=False)).to_have_count(0)
        expect(dialog.get_by_label('优先 Remux')).to_have_count(0)
        expect(dialog.get_by_label('优先 4K')).to_have_count(0)
        expect(dialog.get_by_text('自动选片优先 Remux、HDR 和 4K', exact=False)).to_be_visible()
        expect(dialog.get_by_label('启用订阅')).to_be_visible()
        expect(dialog.get_by_label('自动洗版升级')).to_be_visible()

    dialog = open_editor('电影')
    expect(dialog.get_by_label('季数')).to_have_count(0)
    expect(dialog.get_by_label('订阅开始集数')).to_have_count(0)
    expect(dialog.get_by_label('自动洗版升级')).not_to_be_checked()
    expect(dialog.get_by_label('启用订阅')).to_be_checked()
    expect(dialog.get_by_text('默认不洗版，转存成功后自动结束订阅；', exact=False)).to_be_visible()
    dialog.get_by_label('订阅标题', exact=True).fill('测试新建电影')
    dialog.get_by_role('button', name='保存订阅').click()
    expect(dialog).not_to_be_visible()
    create_movie = page.evaluate('window.subscriptionWrites.at(-1).patch')
    assert create_movie['quality_rules'] == {'upgrade_enabled': False, 'prefer_remux': True, 'prefer_4k': True}
    assert not {'keywords', 'exclude_keywords', 'min_size_mb', 'sources', 'auto_transfer'} & create_movie.keys()
    tv.click()
    expect(tv).to_have_attribute('aria-pressed', 'true')
    expect(view.get_by_role('article')).to_have_count(2)
    card = view.get_by_role('article', name='电视剧订阅：群星')
    expect(card.get_by_text('第 2 季', exact=True)).to_be_visible()
    expect(card.get_by_text('已收 8 / 24 集', exact=True)).to_be_visible()
    completed = view.get_by_role('article', name='电视剧订阅：海岸')
    expect(completed.get_by_text('已收 20 / 20 集', exact=True)).to_be_visible()
    expect(completed.get_by_text('第 5–24 集 · 共 24 集', exact=True)).to_be_visible()
    expect(completed.get_by_text('已完成', exact=True)).to_be_visible()
    edit = card.get_by_role('button', name='编辑订阅')
    assert_icon(edit)
    assert_icon(card.get_by_role('button', name='删除订阅'))
    no_overflow(page)
    if SHOTS:
        page.screenshot(path=Path(SHOTS) / f'subscription-{page.viewport_size["width"]}.png')

    edit.click()
    dialog = page.get_by_role('dialog', name='编辑追更订阅')
    assert_editor_layout(dialog)
    expect(dialog.get_by_label('媒体类型')).to_have_value('电视剧')
    expect(dialog.get_by_label('媒体类型')).to_have_attribute('readonly', '')
    start = dialog.get_by_role('spinbutton', name='订阅开始集数')
    total = dialog.get_by_text('共 24 集', exact=True)
    expect(total).to_be_visible()
    expect(start).to_have_value('1')
    expect(start).to_have_attribute('min', '1')
    expect(start).to_have_attribute('max', '24')
    expect(dialog.get_by_text('范围：1 ~ 24；默认 1 表示全剧订阅')).to_be_visible()
    field = dialog.locator('.v-text-field').filter(
        has=page.get_by_role('spinbutton', name='订阅开始集数')).locator('.v-field')
    expect(field).to_have_css('height', '44px')
    expect(total).to_have_css('height', '44px')
    assert start.evaluate('node => node.labels[0].getBoundingClientRect().bottom < node.getBoundingClientRect().top')
    season = dialog.get_by_role('spinbutton', name='季数', exact=True)
    season.fill('3')
    expect(dialog.get_by_text('保存后自动获取')).to_be_visible()
    expect(start).not_to_have_attribute('max', '24')
    season.fill('2')
    start.fill('25')
    expect(dialog.get_by_text('开始集数不得超过 24', exact=True)).to_be_visible()
    dialog.get_by_role('button', name='保存订阅').click()
    expect(dialog).to_be_visible()
    start.fill('5')
    dialog.get_by_label('自动洗版升级').click()
    dialog.get_by_label('启用订阅').click()
    dialog.get_by_role('button', name='保存订阅').click()
    expect(dialog).not_to_be_visible()
    write = page.evaluate('window.subscriptionWrites.at(-1)')
    assert write['patch']['start_episode'] == 5
    assert write['patch']['quality_rules'] == {'upgrade_enabled': True}
    assert write['patch']['status'] == 'paused'
    assert not {'media_type', 'original_title', 'tmdb_id', 'sources', 'cloud_types', 'min_size_mb', 'max_size_mb',
                'keywords', 'exclude_keywords', 'cron', 'account_id', 'auto_transfer'} & write['patch'].keys()
    assert write['subscription']['quality_rules'] == {
        'upgrade_enabled': True, 'min_quality': '1080p', 'prefer_remux': False, 'prefer_4k': True,
    }
    expect(card.get_by_text('第 5–24 集 · 共 24 集', exact=True)).to_be_visible()
    expect(card.get_by_text('已暂停', exact=True)).to_be_visible()
    edit.click()
    expect(start).to_have_value('5')
    dialog.get_by_role('button', name='取消', exact=True).click()

    completed.get_by_role('button', name='编辑订阅').click()
    dialog.get_by_role('spinbutton', name='年份').fill('2025')
    dialog.get_by_role('button', name='保存订阅').click()
    expect(dialog).not_to_be_visible()
    expect(completed.get_by_text('已完成', exact=True)).to_be_visible()
    assert 'status' not in page.evaluate('window.subscriptionWrites.at(-1).patch')

    dialog = open_editor('电视剧')
    expect(dialog.get_by_text('保存后自动获取')).to_be_visible()
    start = dialog.get_by_role('spinbutton', name='订阅开始集数')
    expect(start).to_have_value('1')
    start.fill('3')
    dialog.get_by_label('订阅标题', exact=True).fill('测试新建电视剧')
    dialog.get_by_role('spinbutton', name='季数', exact=True).fill('3')
    dialog.get_by_role('button', name='保存订阅').click()
    expect(tv).to_have_text('电视剧 3')
    created = view.get_by_role('article', name='测试新建电视剧')
    expect(created.get_by_text('第 3 季')).to_be_visible()
    expect(created.get_by_text('总集数待获取')).to_be_visible()
    expect(created.get_by_text('从第 3 集起')).to_be_visible()
    expect(movie).to_have_text('电影 22')
    mixed.click()
    expect(view.get_by_role('article', name='历史混合规则')).to_be_visible()

    switcher = page.get_by_role('group', name='订阅视图')
    auto_chart = switcher.get_by_role('button', name='榜单订阅', exact=True)
    follow = switcher.get_by_role('button', name='追更订阅', exact=True)
    for button in (follow, auto_chart):
        assert_icon(button)
    follow.scroll_into_view_if_needed()
    boxes = switcher.evaluate('''group => {
        const rect = node => node.getBoundingClientRect().toJSON();
        return [rect(group), ...[...group.children].flatMap(button => [rect(button), rect(button.querySelector('.v-icon'))])];
    }''')
    group, left, left_icon, right, right_icon = boxes
    for outer, inner in [(group, left), (group, right), (left, left_icon), (right, right_icon)]:
        assert outer['left'] < inner['left'] < inner['right'] < outer['right'], boxes
        assert outer['top'] < inner['top'] < inner['bottom'] < outer['bottom'], boxes
    assert all(rect['width'] >= 36 and rect['height'] >= 36 for rect in (left, right)), boxes
    gap = right['left'] - left['right']
    assert 4 <= gap <= 6, boxes
    print(f"{page.viewport_size}：订阅切换按钮 {left['width']}×{left['height']}px、"
          f"{right['width']}×{right['height']}px，间距 {gap}px")
    for button, icon in ((left, left_icon), (right, right_icon)):
        for a, b in (('left', 'right'), ('top', 'bottom')):
            assert abs((button[a] + button[b]) - (icon[a] + icon[b])) <= 1, boxes
    expect(follow).to_have_attribute('aria-pressed', 'true')
    assert follow.evaluate('node => getComputedStyle(node).backgroundColor') != auto_chart.evaluate(
        'node => getComputedStyle(node).backgroundColor')
    auto_chart.click()
    expect(auto_chart).to_have_attribute('aria-pressed', 'true')
    expect(page.get_by_text('暂无自动榜单订阅', exact=True)).to_be_visible()
    follow.click()
    expect(mixed).to_have_attribute('aria-pressed', 'true')
    movie.click()
    search = view.get_by_role('textbox', name='搜索订阅标题或关键词')
    search.fill('不存在的片名')
    search.press('Enter')
    expect(view.get_by_text('暂无电影订阅', exact=True)).to_be_visible()
    expect(movie).to_have_text('电影 0')
    tv.click()
    expect(view.get_by_text('暂无电视剧订阅', exact=True)).to_be_visible()
    expect(tv).to_have_text('电视剧 0')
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
        expect(badges).to_have_count(len(library_names))
        if library_names:
            expect(badges).to_have_text(library_names)
    card = release.locator(".ph-discover-poster").first
    card.scroll_into_view_if_needed()
    actions = (card.get_by_role("button", name="搜网盘资源"), card.get_by_role("button", name="未订阅 · 追更订阅"))
    action_state(False, *actions)
    card.hover()
    action_state(True, *actions)
    page.mouse.move(1270, 50)
    action_state(False, *actions)
    no_overflow(page)


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    for name, viewport, test in [("桌面", {"width": 1280, "height": 900}, desktop),
                                 ("触屏", {"width": 390, "height": 844}, phone),
                                 ("链接验活", {"width": 1280, "height": 900}, link_checks),
                                 ("搜索控件和转存弹框", {"width": 1280, "height": 900}, search_controls),
                                 ("搜索控件和转存弹框（窄屏）", {"width": 390, "height": 844}, search_controls),
                                 ("宿主搜索", {"width": 1280, "height": 900}, host_search),
                                 ("电影与电视剧订阅", {"width": 1280, "height": 900}, subscription_types),
                                 ("电影与电视剧订阅（窄屏）", {"width": 390, "height": 844}, subscription_types),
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
