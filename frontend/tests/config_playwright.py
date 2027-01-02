#!/usr/bin/env python3
"""Chromium regression for the Config.vue preview; start `npm run dev` first."""
import os
from urllib.parse import urljoin

from playwright.sync_api import expect, sync_playwright

BASE = os.getenv("PANHUB_PREVIEW_URL", "http://127.0.0.1:4180/")


def button_pair(left, right):
    for button in (left, right):
        expect(button).to_be_visible()
        button.hover()
        assert button.evaluate("""el => {
          const r = el.getBoundingClientRect();
          return r.width >= 32 && r.height >= 32 &&
            el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
        }""")
    gap = right.evaluate("el => el.getBoundingClientRect().left") - left.evaluate("el => el.getBoundingClientRect().right")
    assert gap >= 6, gap
    return gap


def check_config(page, mobile):
    page.goto(urljoin(BASE, "?config-fixture"))
    page.get_by_role("button", name="插件配置", exact=True).click()
    shell = page.locator(".panhub-modal-shell")
    tabs = shell.locator(".panhub-modal-tabs")
    body = shell.locator(".panhub-modal-body")
    footer = shell.locator(".panhub-modal-footer")
    initial = shell.bounding_box()
    if mobile:
        assert abs(initial["height"] - page.viewport_size["height"] * .88) < 2, initial
    else:
        assert initial["height"] == 760 and initial["width"] == 1080, initial

    def select_tab(name):
        tab = tabs.get_by_role("tab", name=name, exact=True)
        tab.click()
        expect(tab).to_have_attribute("aria-selected", "true")
        expect(body.locator(".v-window-item:visible")).to_have_count(1)
        expect(body.locator('.v-window-item[class*="-enter-active"], .v-window-item[class*="-leave-active"]')).to_have_count(0)
        current = shell.bounding_box()
        assert (current["width"], current["height"]) == (initial["width"], initial["height"]), current
        assert all(rect["height"] == 46 for rect in tabs.get_by_role("tab").evaluate_all(
            "nodes => nodes.map(n => n.getBoundingClientRect().toJSON())"))
        assert tab.evaluate("""el => {
          const r = el.getBoundingClientRect();
          const slider = el.querySelector('.v-tab__slider').getBoundingClientRect();
          const clip = el.closest('.v-slide-group__container').getBoundingClientRect();
          return slider.height > 0 && slider.bottom <= r.bottom && r.bottom <= clip.bottom;
        }""")
        assert body.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), name
        expect(footer.get_by_role("button", name="保存配置")).to_be_in_viewport()
        expect(body.get_by_text("高级设置", exact=False)).to_have_count(0)

    def wheel_if_needed(required=False):
        expect(body).to_have_js_property("scrollTop", 0)
        overflowing = body.evaluate("el => el.scrollHeight > el.clientHeight + 2")
        assert overflowing or not required
        if overflowing:
            body.hover(position={"x": 90, "y": 70})
            page.mouse.wheel(0, 360)
            page.wait_for_function("document.querySelector('.panhub-modal-body').scrollTop > 0", timeout=3000)
            expect(footer.get_by_role("button", name="保存配置")).to_be_in_viewport()
        return overflowing

    account = body.locator(".ph-acc-card")
    edit = account.get_by_role("button", name="编辑账号与签到计划")
    delete = account.get_by_role("button", name="删除账号")
    gap = button_pair(edit, delete)
    edit.click()
    expect(page.get_by_role("dialog").get_by_text("编辑网盘账号")).to_be_visible()
    page.get_by_role("dialog").get_by_role("button", name="取消", exact=True).click()
    delete.click()
    confirm = page.get_by_role("dialog")
    expect(confirm).to_contain_text("115 网盘")
    confirm.get_by_role("button", name="取消").click()

    select_tab("STRM 与刷新")
    expect(body.get_by_text("STRM 目录映射列表")).to_be_visible()
    expect(body.get_by_text("115 生活事件实时增量")).to_be_visible()
    expect(body.get_by_text("同步后自动刷新媒体库")).to_be_visible()
    expect(body.get_by_label("定时全量同步")).to_be_attached()
    expect(body.get_by_label("增量同步 Cron")).to_be_attached()
    wheel_if_needed(required=mobile)
    button_pair(body.get_by_role("button", name="编辑映射"), body.get_by_role("button", name="删除映射"))
    expect(body.get_by_text("同步并发任务数")).to_have_count(0)

    select_tab("榜单与通知")
    expect(body.get_by_text("榜单定时同步")).to_be_visible()
    expect(body.get_by_text("追更定时检查")).to_be_visible()
    expect(body.get_by_role("combobox", name="通知消息渠道分类")).to_be_visible()
    expect(body.get_by_text("默认最低评分")).to_have_count(0)
    wheel_if_needed()

    select_tab("搜索与转存")
    expect(body.get_by_text("默认转存目标")).to_be_attached()
    expect(body.get_by_text("PanSou 请求超时（秒）")).to_have_count(0)
    wheel_if_needed(required=mobile)
    channels = body.get_by_role("list", name="Telegram 频道列表")
    legacy = channels.get_by_role("listitem").filter(has_text="legacy_channel")
    expect(legacy).to_have_count(1)
    expect(channels).to_contain_text("已有中文名")
    button_pair(legacy.get_by_role("button", name="编辑频道"), legacy.get_by_role("button", name="删除频道"))
    body.get_by_role("button", name="添加频道").click()
    dialog = page.get_by_role("dialog", name="添加 Telegram 频道")
    dialog.get_by_label("频道标识").fill("https://t.me/s/news_channel?before=5")
    dialog.get_by_label("中文名 / 显示名称（可选）").fill("某某 115 资源频道")
    dialog.get_by_role("button", name="确定").click()
    new = channels.get_by_role("listitem").filter(has_text="某某 115 资源频道")
    expect(new).to_contain_text("https://t.me/s/news_channel?before=5")
    new.get_by_role("button", name="编辑频道").click()
    dialog = page.get_by_role("dialog", name="编辑 Telegram 频道")
    dialog.get_by_label("中文名 / 显示名称（可选）").fill("中文资源发布频道")
    dialog.get_by_role("button", name="确定").click()
    channels.get_by_role("listitem").filter(has_text="已有中文名").get_by_role("button", name="删除频道").click()
    footer.get_by_role("button", name="保存配置").click()
    expect(footer).to_contain_text("当前配置已是最新")

    page.get_by_role("button", name="侧栏搜索", exact=True).click()
    page.get_by_role("textbox", name="搜索关键词").fill("频道来源")
    page.get_by_role("button", name="提交网盘资源搜索").click()
    expect(page.get_by_text("中文资源发布频道", exact=True)).to_be_visible()
    expect(page.get_by_text("legacy_channel", exact=True)).to_be_visible()
    expect(page.get_by_text("已有中文名", exact=True)).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if not mobile:
        page.get_by_role("button", name="状态概览", exact=True).click()
        page.get_by_role("button", name="运行日志", exact=True).click()
        expect(page.get_by_role("dialog").get_by_text("示例独立运行日志")).to_be_visible()
    print(f"{page.viewport_size}：账号图标间距 {gap:g}px；固定弹窗、46px 标签、滚轮、Telegram 新增/编辑/删除及结果标签通过")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for viewport in ({"width": 1280, "height": 940}, {"width": 390, "height": 760}):
            page = browser.new_page(viewport=viewport)
            errors = []
            page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: errors.append(str(error)))
            check_config(page, viewport["width"] < 960)
            assert not errors, errors
            page.close()
        browser.close()
        print("无 console.error 或 pageerror")
