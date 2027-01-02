#!/usr/bin/env python3
"""Chromium regression for the Config.vue preview; start `npm run dev` first."""
import os
from pathlib import Path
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


def audit_field_rows(container):
    """Measure the actual control boxes, pairing columns on the same grid line."""
    rows = container.locator('.v-row:visible').evaluate_all("""rows => rows.flatMap(row => {
      const lines = new Map();
      for (const col of row.children) {
        const field = col.querySelector('.v-field, .ph-dir-picker-field, .ph-inline-field-switch .v-selection-control, .ph-switch-row__control');
        if (!field?.getClientRects().length) continue;
        const label = col.querySelector('.ph-field-label, .v-label, .ph-switch-row__title')?.textContent.trim();
        const line = Math.round(col.getBoundingClientRect().top);
        const fields = lines.get(line) ?? [];
        fields.push({ label, rect: field.getBoundingClientRect().toJSON() });
        lines.set(line, fields);
      }
      return [...lines.values()].filter(fields => fields.length >= 2);
    })""")
    for fields in rows:
        first = fields[0]["rect"]
        for field in fields[1:]:
            rect = field["rect"]
            assert abs(rect["top"] - first["top"]) <= 1, fields
            assert abs(rect["height"] - first["height"]) <= 2, fields
    return len(rows)


def check_config(page, mobile):
    page.add_init_script("window.addEventListener('panhub:config-saved', event => { window.savedConfig = event.detail; });")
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
        if name != '级联删除':
            expect(body.locator('.v-window-item:visible').get_by_text("高级设置", exact=False)).to_have_count(0)

    audited_rows = 0

    def audit(container=None):
        nonlocal audited_rows
        audited_rows += audit_field_rows(container or body.locator('.v-window-item:visible'))

    def switch(title):
        return body.locator('.ph-switch-row').filter(has=page.get_by_text(title, exact=True)).get_by_role('checkbox')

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

    select_tab("网盘账号")
    audit()
    account = body.locator(".ph-acc-card")
    edit = account.get_by_role("button", name="编辑账号与签到计划")
    delete = account.get_by_role("button", name="删除账号")
    gap = button_pair(edit, delete)
    edit.click()
    expect(page.get_by_role("dialog").get_by_text("编辑网盘账号")).to_be_visible()
    account_dialog = page.get_by_role('dialog').filter(has_text='编辑网盘账号')
    audit(account_dialog)
    account_dialog.get_by_role("button", name="取消", exact=True).click()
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
    edit_mapping = body.get_by_role("button", name="编辑映射")
    button_pair(edit_mapping, body.get_by_role("button", name="删除映射"))
    edit_mapping.click()
    mapping_dialog = page.get_by_role('dialog').filter(has_text='编辑 STRM 目录映射')
    expect(mapping_dialog).to_be_visible()
    audit(mapping_dialog)
    mapping_dialog.get_by_role('button', name='取消', exact=True).click()
    refresh_service = switch('同步后自动刷新媒体库')
    had_refresh_service = refresh_service.is_checked()
    if not had_refresh_service:
        refresh_service.click()
    expect(body.get_by_text('媒体库刷新服务', exact=True)).to_be_attached()
    audit()
    if not had_refresh_service:
        refresh_service.click()
    expect(body.get_by_text("同步并发任务数")).to_have_count(0)

    select_tab('302 与 MediaWarp')
    active = body.locator('.v-window-item:visible')
    expect(active.get_by_role('checkbox')).to_have_count(3)
    expect(active.locator('.v-field')).to_have_count(2)
    expect(active.locator('.v-expansion-panels')).to_have_count(0)
    expect(active.get_by_text('应用配置', exact=True)).to_have_count(0)
    port = active.get_by_label('302 反代监听端口')
    base_url = active.get_by_label('STRM 直链访问基地址')
    mediawarp = active.get_by_role('checkbox', name='启用内置 302 反代')
    external = active.get_by_role('checkbox', name='外置播放器')
    together = active.get_by_role('checkbox', name='共同观影')
    expect(port).to_have_value('8098')  # The canonical override is the active port, not either legacy alias.
    expect(port).to_be_disabled()
    expect(external).to_be_disabled()
    expect(base_url).to_have_value('')
    expect(active.get_by_text('留空自动推断', exact=False)).to_be_visible()
    mediawarp.click()
    expect(external).not_to_be_checked()
    expect(together).not_to_be_checked()
    port.fill('65536')
    footer.get_by_role('button', name='保存配置').click()
    expect(page.get_by_text('302 反代监听端口必须是 1 至 65535 的整数')).to_be_visible()
    assert page.evaluate('window.savedConfig === undefined')
    port.fill('8198')
    external.click()
    base_url.fill('https://mp.example.test/')
    audit(active)
    fields = active.locator('.v-field').evaluate_all('nodes => nodes.map(el => el.getBoundingClientRect().toJSON())')
    if page.viewport_size['width'] >= 600:
        assert fields[0]['top'] == fields[1]['top'] and fields[0]['height'] == fields[1]['height'], fields
    else:
        assert fields[0]['bottom'] < fields[1]['top'], fields
    body.evaluate('el => { el.scrollTop = 0; }')
    wheel_if_needed(required=page.viewport_size['width'] < 600)
    body.evaluate('el => { el.scrollTop = 0; }')
    footer.get_by_role('button', name='保存配置').click()
    expect(footer).to_contain_text('当前配置已是最新')
    saved = page.evaluate('window.savedConfig')
    assert saved['gateway'] == {
        'public_base_url': 'https://mp.example.test', 'enabled': False, 'sign_enabled': False,
        'sign_secret': '***', 'token_ttl_seconds': 720, 'link_cache_ttl_seconds': 45,
        'cache_max_entries': 987, 'user_agent': 'Fixture UA', 'allowed_client_cidrs': ['192.0.2.0/24'],
    }
    assert saved['mediawarp'] == {
        'enabled': True, 'managed': False, 'base_url': 'http://legacy.invalid',
        'config_dir': '/fixture/mediawarp', 'binary_path': '/fixture/bin/mediawarp', 'template': 'config.yaml',
        'emby_server_name': 'MoviePilot Emby', 'use_custom_emby': True, 'emby_host': 'https://legacy-emby.invalid',
        'emby_api_key': '***', 'listen_port': 8198,
        'overrides': {
            'Port': 8198, 'server': {'port': 8097, 'emby_url': 'https://legacy-emby.invalid'},
            'proxy': {'enable': False, 'instances': [{'api_key': '***', 'timeout': 15}]},
            'strm': {'enable': False}, 'custom': {'external_player': {'enable': False}},
            'Web': {'ExternalPlayerUrl': True, 'VideoTogether': False, 'Head': '<meta name=fixture>'},
            'HTTPStrm': {'FinalURL': False, 'PrefixList': ['/fixture/legacy-prefix']},
        },
    }
    if screenshot_dir := os.getenv('PANHUB_SCREENSHOT_DIR'):
        page.screenshot(path=Path(screenshot_dir) / f'gateway-{page.viewport_size["width"]}.png')
    print(f"{page.viewport_size}：302 控件 (top,height) {[(box['top'], box['height']) for box in fields]}；隐藏配置原样回传")

    select_tab('级联删除')
    wheel_if_needed(required=True)
    body.get_by_role('button', name='高级设置').click()
    expect(body.get_by_label('Webhook 密钥（敏感，推荐配置）', exact=True)).to_be_visible()
    audit()

    select_tab("榜单与通知")
    expect(body.get_by_text("榜单定时同步")).to_be_visible()
    expect(body.get_by_text("追更定时检查")).to_be_visible()
    auto_sync = body.get_by_role('checkbox', name='自动同步电影／剧集订阅', exact=True)
    expect(auto_sync).to_be_checked()
    auto_sync.click()
    expect(auto_sync).not_to_be_checked()
    expect(body.get_by_role("combobox", name="通知消息渠道分类")).to_be_visible()
    expect(body.get_by_text("默认最低评分")).to_have_count(0)
    wheel_if_needed()
    audit()

    select_tab("搜索与转存")
    expect(body.get_by_text("默认转存目标")).to_be_attached()
    expect(body.get_by_text("PanSou 请求超时（秒）")).to_have_count(0)
    wheel_if_needed(required=mobile)
    targets = body.locator('.ph-transfer-targets')
    expect(targets.get_by_role('combobox', name='默认转存网盘账号')).to_be_attached()
    expect(targets.get_by_role('button', name='重置为根目录')).to_be_attached()
    field_boxes = targets.locator('.v-field, .ph-dir-picker-field')
    boxes = field_boxes.evaluate_all('nodes => nodes.map(el => el.getBoundingClientRect().toJSON())')
    assert len(boxes) == 4, boxes
    if page.viewport_size['width'] >= 600:
        for left, right in (boxes[:2], boxes[2:]):
            assert abs(left['top'] - right['top']) <= 1, (left, right)
            assert abs(left['height'] - right['height']) <= 2, (left, right)
        assert audited_rows >= 10, audited_rows
    else:
        assert boxes[0]['bottom'] < boxes[1]['top'], boxes
    audit()
    expect(targets.get_by_text('CID: 1234567890123456789')).to_be_visible()
    assert targets.locator('.ph-dir-picker-field').evaluate_all(
        'nodes => nodes.every(el => el.scrollWidth <= el.clientWidth + 1)')
    assert body.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
    targets.get_by_role('button', name='重置为根目录').click()
    root = field_boxes.nth(1).evaluate('el => el.getBoundingClientRect().toJSON()')
    assert abs(root['height'] - boxes[0]['height']) <= 2, root
    print(f"{page.viewport_size}：转存首行 (top,bottom,height) " +
          str([(box['top'], box['bottom'], box['height']) for box in boxes[:2]]) +
          f"；巡检 {audited_rows} 组并排表单")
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
    select_tab('榜单与通知')
    expect(auto_sync).not_to_be_checked()

    page.get_by_role("button", name="独立搜索组件预览", exact=True).click()
    page.get_by_role('group', name='搜索来源').get_by_role('button', name='Telegram 频道').click()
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


def check_nested_host_sync(page, scope):
    page.goto(urljoin(BASE, f'?config-fixture&host-sync-scope={scope}'))
    page.get_by_role('button', name='插件配置', exact=True).click()
    page.get_by_role('tab', name='榜单与通知', exact=True).click()
    auto_sync = page.get_by_role('checkbox', name='自动同步电影／剧集订阅', exact=True)
    footer = page.locator('.panhub-modal-footer')
    save = footer.get_by_role('button', name='保存配置', exact=True)
    expect(auto_sync).to_be_checked()
    auto_sync.click()
    expect(footer).to_contain_text('有未保存更改')
    save.click()
    expect(footer).to_contain_text('当前配置已是最新')
    expect(auto_sync).not_to_be_checked()
    auto_sync.click()
    expect(footer).to_contain_text('有未保存更改')
    save.click()
    expect(footer).to_contain_text('当前配置已是最新')
    expect(auto_sync).to_be_checked()
    print(f'{scope}.auto_sync_host_subscribe：默认开启并可保存关闭与开启')


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for viewport in ({"width": 1280, "height": 940}, {"width": 670, "height": 900}, {"width": 390, "height": 760}):
            page = browser.new_page(viewport=viewport)
            errors = []
            page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: errors.append(str(error)))
            check_config(page, viewport["width"] < 960)
            assert not errors, errors
            page.close()
        for scope in ('subscription', 'discover'):
            page = browser.new_page()
            errors = []
            page.on('console', lambda message: errors.append(message.text) if message.type == 'error' else None)
            page.on('pageerror', lambda error: errors.append(str(error)))
            check_nested_host_sync(page, scope)
            assert not errors, errors
            page.close()
        browser.close()
        print("无 console.error 或 pageerror")
