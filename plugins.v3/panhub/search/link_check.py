# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only share checks independent of search, transfers and stored accounts."""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

import httpx

from .link_parser import extract_password_from_url

MAX_BATCH = 20
TIMEOUT = 5.0
MAX_BODY = 256 * 1024
HOSTS = {
    '115.com': '115', 'www.115.com': '115', '115cdn.com': '115', 'www.115cdn.com': '115',
    'anxia.com': '115', 'www.anxia.com': '115', 'pan.quark.cn': 'quark',
    'www.alipan.com': 'aliyun', 'alipan.com': 'aliyun',
    'www.aliyundrive.com': 'aliyun', 'aliyundrive.com': 'aliyun',
    'pan.baidu.com': 'baidu', 'yun.baidu.com': 'baidu', 'cloud.189.cn': 'tianyi',
}


@dataclass(frozen=True)
class Share:
    provider: str
    code: str
    password: str = ''


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str = ''


VALID = Verdict('valid')
UNKNOWN = Verdict('unknown', '暂无法确认链接状态')


def parse_target(item: dict) -> Share | None:
    # The host, not the caller's cloud_type hint, determines the protocol. Never
    # request the supplied URL itself or forward its host, port, query or fragment.
    url = item.get('url')
    if not isinstance(url, str) or not url.strip() or len(url) > 2048:
        return None
    url = url.strip()
    try:
        parsed = urlsplit(url if '://' in url else 'https://' + url)
        if (parsed.scheme not in ('http', 'https') or parsed.username is not None
                or parsed.password is not None or parsed.port is not None):
            return None
        provider = HOSTS.get(parsed.hostname)
    except ValueError:
        return None
    prefix = r'/(?:s|t)/' if provider == 'tianyi' else r'/s/'
    chars = r'[A-Za-z0-9]' if provider == '115' else r'[A-Za-z0-9_-]'
    match = re.fullmatch(prefix + '(' + chars + r'{1,128})/?', parsed.path)
    if not provider or not match:
        return None
    password = item.get('password') or extract_password_from_url(url)
    if not isinstance(password, str) or not re.fullmatch(r'[A-Za-z0-9]{0,32}', password.strip()):
        return None
    return Share(provider, match[1], password.strip())


def invalid_message(text: str) -> Verdict | None:
    for pattern, reason in (
        (r'(?:分享|链接|文件|资源|访问|有效期).{0,12}(?:已过期|已超时|已到期)|^已过期$|^分享过期$', '分享已过期'),
        (r'(?:分享|链接).{0,12}(?:已被?取消|被取消|已撤回)|取消了分享|^已取消$', '分享已取消'),
        (r'(?:分享|链接|文件|资源).{0,12}(?:不存在|已被?删除|已删除|找不到)|^不存在$', '分享或文件不存在'),
        (r'(?:分享|链接).{0,12}(?:已失效|已经失效|无效)|^已失效$', '分享已失效'),
    ):
        if re.search(pattern, text):
            return Verdict('invalid', reason)
    return None


def classify_json(share: Share, payload: object) -> Verdict:
    if not isinstance(payload, dict):
        return UNKNOWN
    data = payload.get('data')
    data = data if isinstance(data, dict) else {}
    errno = str(payload.get('errno', payload.get('code', '')))
    if share.provider == '115':
        if errno == '4100010':  # Confirmed by the public endpoint: 分享已取消
            return Verdict('invalid', '分享已取消')
        if errno == '4100012':
            return Verdict('unknown', '需要提取码')
        if errno == '4100008':
            return Verdict('unknown', '提取码错误')
        info = data.get('shareinfo')
        if isinstance(info, dict):
            # Share states used by the 115 public share page, not HTTP codes.
            reason = {'4': '分享已取消', '5': '分享或文件不存在', '7': '分享已过期'}.get(str(info.get('share_state')))
            if reason:
                return Verdict('invalid', reason)
            if str(info.get('share_state', '1')) != '1':
                return UNKNOWN
        if payload.get('state') is True and isinstance(data.get('list'), list):
            return VALID
    elif share.provider == 'quark':
        if str(payload.get('status')) == '200' and errno == '0' and data.get('stoken'):
            return VALID
    elif share.provider == 'aliyun':
        reason = {'ShareLink.Cancelled': '分享已取消', 'ShareLink.Expired': '分享已过期',
                  'NotFound.ShareLink': '分享或文件不存在'}.get(errno)
        if reason:
            return Verdict('invalid', reason)
        if payload.get('share_token'):
            return VALID
    elif share.provider == 'tianyi':
        if payload.get('res_code') == 'ShareInfoNotFound':
            return Verdict('invalid', '分享或文件不存在')
        if str(payload.get('res_code')) == '0' and payload.get('shareId') and payload.get('fileId'):
            if str(payload.get('shareMode')) == '2':
                return Verdict('unknown', '需要验证提取码')
            return VALID
    # Read only protocol message fields, never recursively scan file names or data.
    for field in ('error', 'message', 'msg', 'error_msg', 'res_message'):
        message = payload.get(field)
        if isinstance(message, str):
            if re.search(r'(?:提取码|访问码|密码).{0,12}(?:错误|不正确)|(?:需要|请输入).{0,6}(?:提取码|访问码|密码)', message):
                return Verdict('unknown', '需要验证提取码')
            verdict = invalid_message(message)
            if verdict:
                return verdict
    return UNKNOWN


def classify_baidu(body: bytearray, status: int) -> Verdict:
    text = body.decode('utf-8', errors='replace')
    title = re.search(r'<title[^>]*>([^<]+)</title>', text, re.I)
    if title:
        if status in (404, 410) and title[1].strip() == '页面不存在':
            return Verdict('invalid', '分享或文件不存在')
        verdict = invalid_message(title[1].strip())
        if verdict:
            return verdict
    # Baidu embeds the snapshot as JSON in locals.mset(...). Do not execute
    # JavaScript or consider a 200 shell (including password forms) valid.
    marker = re.search(r'\blocals\.mset\(\s*(?=\{)', text)
    if status == 200 and marker:
        try:
            page, _ = json.JSONDecoder().raw_decode(text, marker.end())
        except (ValueError, RecursionError):
            return UNKNOWN
        if (isinstance(page, dict) and page.get('shareid') and page.get('uk')
                and isinstance(page.get('file_list'), list) and page['file_list']):
            return VALID
    return UNKNOWN


def probe(share: Share) -> Verdict:
    try:
        return asyncio.run(asyncio.wait_for(_probe(share), timeout=TIMEOUT))
    except (asyncio.TimeoutError, httpx.TimeoutException):
        return Verdict('unknown', '检测超时')
    except (httpx.HTTPError, ValueError):
        return UNKNOWN


async def _probe(share: Share) -> Verdict:
    code, password = share.code, share.password
    method, kwargs = 'GET', {}
    if share.provider == '115':
        url = 'https://webapi.115.com/share/snap'
        kwargs = {'params': {'share_code': code, 'receive_code': password, 'cid': 0, 'limit': 1, 'offset': 0},
                  'headers': {'Referer': 'https://115cdn.com/', 'Origin': 'https://115cdn.com'}}
    elif share.provider == 'quark':
        method, url = 'POST', 'https://drive-pc.quark.cn/1/clouddrive/share/sharepage/token'
        kwargs = {'params': {'pr': 'ucpro', 'fr': 'pc'}, 'json': {'pwd_id': code, 'passcode': password},
                  'headers': {'Referer': 'https://pan.quark.cn/', 'Origin': 'https://pan.quark.cn'}}
    elif share.provider == 'aliyun':
        method, url = 'POST', 'https://api.alipan.com/v2/share_link/get_share_token'
        kwargs = {'json': {'share_id': code, 'share_pwd': password}}
    elif share.provider == 'tianyi':
        url = 'https://cloud.189.cn/api/open/share/getShareInfoByCode.action'
        kwargs = {'params': {'shareCode': code}, 'headers': {'Accept': 'application/json;charset=UTF-8'}}
    elif share.provider == 'baidu':
        url = f'https://pan.baidu.com/s/{code}'
    else:
        return UNKNOWN

    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False,
                                 headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json, text/html',
                                          'Accept-Encoding': 'identity'}) as client:
        async with client.stream(method, url, **kwargs) as response:
            # Never follow a redirect (including masked login/anti-bot redirects).
            if response.is_redirect:
                return UNKNOWN
            status = response.status_code
            if status in (401, 403, 408, 429) or status >= 500:
                return UNKNOWN
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=4096):
                if len(body) + len(chunk) > MAX_BODY:
                    return UNKNOWN
                body.extend(chunk)
    try:
        return classify_json(share, json.loads(body))
    except (ValueError, RecursionError):
        return classify_baidu(body, status) if share.provider == 'baidu' else UNKNOWN


class LinkChecker:
    """Bounded process-wide pool and TTL/LRU; coalesce concurrent identical probes."""

    def __init__(self, transport=probe, *, workers=5, ttl=420, unknown_ttl=45, capacity=2048):
        self.transport = transport
        self.ttl = ttl
        self.unknown_ttl = unknown_ttl
        self.capacity = capacity
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='panhub-link')
        self.batch_timeout = ((MAX_BATCH + workers - 1) // workers) * TIMEOUT + 1
        self.lock = threading.Lock()
        self.cache: OrderedDict[Share, tuple[float, Verdict]] = OrderedDict()
        self.pending: dict[Share, Future] = {}

    def _run(self, share: Share) -> Verdict:
        try:
            result = self.transport(share)
        except Exception:
            result = UNKNOWN
        with self.lock:
            ttl = self.unknown_ttl if result.status == 'unknown' else self.ttl
            self.cache[share] = (time.monotonic() + ttl, result)
            self.cache.move_to_end(share)
            while len(self.cache) > self.capacity:
                self.cache.popitem(last=False)
            self.pending.pop(share, None)
        return result

    def _schedule(self, share: Share) -> Future | Verdict:
        with self.lock:
            entry = self.cache.get(share)
            if entry:
                if entry[0] > time.monotonic():
                    self.cache.move_to_end(share)
                    return entry[1]
                del self.cache[share]
            if share in self.pending:
                return self.pending[share]
            if len(self.pending) >= MAX_BATCH:
                return Verdict('unknown', '检测繁忙')
            future = self.pool.submit(self._run, share)
            self.pending[share] = future
            return future

    def check(self, links: list) -> list[dict]:
        if len(links) > MAX_BATCH:
            raise ValueError('链接数量超出单批上限')
        results = []
        for item in links:
            target = parse_target(item) if isinstance(item, dict) else None
            results.append(self._schedule(target) if target else Verdict('unknown', '暂不支持此链接'))
        futures = {result for result in results if isinstance(result, Future)}
        wait(futures, timeout=self.batch_timeout)
        return [asdict(result.result() if result.done() else Verdict('unknown', '检测超时'))
                if isinstance(result, Future) else asdict(result) for result in results]


link_checker = LinkChecker()
