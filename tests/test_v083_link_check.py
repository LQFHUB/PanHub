# SPDX-License-Identifier: GPL-3.0-or-later
from concurrent.futures import ThreadPoolExecutor
import asyncio
import threading

import httpx
import pytest

from panhub import PanHub
from panhub.search import link_check as mod


@pytest.fixture
def install_transport(monkeypatch):
    client = httpx.AsyncClient

    def install(handler):
        monkeypatch.setattr(mod.httpx, 'AsyncClient', lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    return install


@pytest.mark.parametrize('url', [
    'https://115.com/s/swabc123xyz?password=a2bc', '115cdn.com/s/swabc123xyz?receive_code=a2bc',
    'https://anxia.com/s/swabc123xyz#?pwd=a2bc',
])
def test_115_probe_uses_fixed_read_only_endpoint_for_all_aliases(install_transport, url):
    def handler(req):
        assert req.method == 'GET'
        assert req.url.host == 'webapi.115.com'
        assert req.url.path == '/share/snap'
        assert req.url.params['share_code'] == 'swabc123xyz'
        assert req.url.params['receive_code'] == 'a2bc'
        assert req.url.params['limit'] == '1'
        assert 'cookie' not in req.headers and 'authorization' not in req.headers
        return httpx.Response(200, json={'state': True, 'errno': 0, 'data': {'shareinfo': {'share_state': 1}, 'list': []}})

    install_transport(handler)
    share = mod.parse_target({'url': url, 'cloud_type': 'quark'})
    assert mod.probe(share) == mod.VALID


@pytest.mark.parametrize(('payload', 'status', 'reason'), [
    ({'state': False, 'errno': 4100010}, 'invalid', '分享已取消'),
    ({'state': False, 'error': '该分享已过期'}, 'invalid', '分享已过期'),
    ({'state': False, 'message': '文件不存在'}, 'invalid', '分享或文件不存在'),
    ({'state': True, 'data': {'shareinfo': {'share_state': '7'}, 'list': []}}, 'invalid', '分享已过期'),
    ({'state': True, 'data': {'shareinfo': {'share_state': 4}, 'list': []}}, 'invalid', '分享已取消'),
    ({'state': True, 'data': {'shareinfo': {'share_state': 5}, 'list': []}}, 'invalid', '分享或文件不存在'),
    ({'state': True, 'data': {'shareinfo': {'share_state': 8}, 'list': []}}, 'unknown', ''),
    ({'state': False, 'errno': '4100012', 'error': '分享失效'}, 'unknown', '需要提取码'),
    ({'state': False, 'errno': 4100008}, 'unknown', '提取码错误'),
    ({'state': False, 'errno': 990002, 'error': '参数错误。'}, 'unknown', ''),
    ({'state': False, 'errno': 911, 'error': '需要安全验证'}, 'unknown', ''),
    ({'state': True, 'data': {}}, 'unknown', ''),
    ({'state': True, 'data': {'list': [{'n': '该分享已过期'}]}}, 'valid', ''),
])
def test_115_distinguishes_protocol_verdicts(payload, status, reason):
    actual = mod.classify_json(mod.Share('115', 'test'), payload)
    assert actual.status == status
    if reason:
        assert actual.reason == reason


def test_password_overrides_url_and_is_part_of_cache_key():
    calls = []
    def fake(share):
        calls.append(share.password)
        return mod.VALID if share.password == 'good' else mod.Verdict('unknown', '提取码错误')
    checker = mod.LinkChecker(fake)
    try:
        verdicts = checker.check([
            {'url': 'https://115.com/s/code?password=bad1'},
            {'url': 'https://115cdn.com/s/code?password=bad1', 'password': 'good'},
            {'url': 'https://anxia.com/s/code?pwd=good'},
        ])
        assert [item['status'] for item in verdicts] == ['unknown', 'valid', 'valid']
        assert sorted(calls) == ['bad1', 'good']
    finally:
        checker.pool.shutdown()


@pytest.mark.parametrize('failure', ['timeout', 'deadline', 'network', 'rate-limit', 'login', 'html'])
def test_115_unreliable_upstream_stays_unknown(install_transport, monkeypatch, failure):
    async def handler(req):
        if failure == 'timeout':
            raise httpx.ReadTimeout('read timeout')
        if failure == 'deadline':
            await asyncio.sleep(1)
        if failure == 'network':
            raise httpx.ConnectError('unreachable')
        if failure == 'rate-limit':
            return httpx.Response(429, json={'state': False, 'error': '分享已取消'})
        if failure == 'login':
            return httpx.Response(302, headers={'Location': 'http://127.0.0.1/'})
        return httpx.Response(200, text='<div>分享已取消</div>')

    install_transport(handler)
    if failure == 'deadline':
        monkeypatch.setattr(mod, 'TIMEOUT', .04)
    result = mod.probe(mod.Share('115', 'test'))
    assert result.status == 'unknown'
    if failure in ('timeout', 'deadline'):
        assert result.reason == '检测超时'


@pytest.mark.parametrize(('url', 'host', 'response', 'status'), [
    ('https://pan.quark.cn/s/test', 'drive-pc.quark.cn', httpx.Response(200, json={'status': 200, 'code': 0, 'data': {'stoken': 'token'}}), 'valid'),
    ('https://pan.quark.cn/s/test', 'drive-pc.quark.cn', httpx.Response(404, json={'status': 404, 'code': 41006, 'message': '分享不存在'}), 'invalid'),
    ('https://www.alipan.com/s/test', 'api.alipan.com', httpx.Response(200, json={'share_token': 'token'}), 'valid'),
    ('https://www.aliyundrive.com/s/test', 'api.alipan.com', httpx.Response(404, json={'code': 'NotFound.ShareLink'}), 'invalid'),
    ('https://cloud.189.cn/t/test', 'cloud.189.cn', httpx.Response(200, json={'res_code': 0, 'shareId': '123', 'fileId': '678', 'shareMode': 2}), 'unknown'),
    ('https://cloud.189.cn/t/test', 'cloud.189.cn', httpx.Response(200, json={'res_code': 0, 'shareId': '123', 'fileId': '678', 'shareMode': 1}), 'valid'),
    ('https://cloud.189.cn/t/test', 'cloud.189.cn', httpx.Response(200, json={'res_code': 'ShareInfoNotFound'}), 'invalid'),
    ('https://pan.baidu.com/s/test', 'pan.baidu.com', httpx.Response(404, text='<title>页面不存在</title>'), 'invalid'),
    ('https://pan.baidu.com/s/test', 'pan.baidu.com', httpx.Response(200, text='<title>百度网盘-链接不存在</title>'), 'invalid'),
    ('https://pan.baidu.com/s/test', 'pan.baidu.com', httpx.Response(200, text='<script>locals.mset({"shareid":1,"uk":2,"file_list":[{"fs_id":3}]});</script>'), 'valid'),
    ('https://pan.baidu.com/s/test', 'pan.baidu.com', httpx.Response(200, text='<title>百度网盘</title>'), 'unknown'),
    ('https://pan.baidu.com/s/test', 'pan.baidu.com', httpx.Response(302, headers={'location': '/share/init?surl=test'}), 'unknown'),
])
def test_provider_specific_basic_fallbacks(install_transport, url, host, response, status):
    def handler(req):
        assert req.url.host == host
        assert 'secret' not in str(req.url) and req.url.port is None
        return response
    install_transport(handler)
    target = mod.parse_target({'url': url + '?irrelevant=secret', 'cloud_type': 'p115'})
    assert mod.probe(target).status == status


@pytest.mark.parametrize('url', ['magnet:?xt=urn:btih:a', 'https://example.com/s/test', 'http://127.0.0.1/s/test',
    'https://115.com.evil.test/s/code', 'https://evil.115.com/s/code', 'https://baidu.com@115.com/s/code',
    'https://115.com:443/s/code', 'https://115.com/s/code%2freceive', 'https://115.com/other/s/code'])
def test_unapproved_targets_are_never_contacted(url):
    assert mod.parse_target({'url': url, 'cloud_type': '115'}) is None


def test_oversized_provider_response_stays_unknown(install_transport, monkeypatch):
    monkeypatch.setattr(mod, 'MAX_BODY', 60)
    install_transport(lambda _: httpx.Response(200, json={'state': True, 'data': {'list': ['x' * 100]}}))
    assert mod.probe(mod.Share('115', 'test')).status == 'unknown'


def test_global_pool_bound_and_concurrent_duplicate_coalescing():
    lock = threading.Lock()
    gate = threading.Event()
    saturated = threading.Event()
    active = high = 0
    seen = []

    def fake(share):
        nonlocal active, high
        with lock:
            active += 1
            seen.append(share.code)
            high = max(high, active)
            if active == 3:
                saturated.set()
        try:
            assert gate.wait(2)
            return mod.VALID
        finally:
            with lock:
                active -= 1

    checker = mod.LinkChecker(fake, workers=3)
    try:
        rows = [{'url': f'https://115.com/s/test{i}'} for i in range(8)]
        with ThreadPoolExecutor(2) as callers:
            a = callers.submit(checker.check, rows)
            b = callers.submit(checker.check, rows[::-1])
            try:
                assert saturated.wait(2)
            finally:
                gate.set()
            assert a.result() == b.result() == [{'status': 'valid', 'reason': ''}] * 8
        assert high == 3
        assert sorted(seen) == [f'test{i}' for i in range(8)]
    finally:
        checker.pool.shutdown()


def test_ttl_and_bounded_cache(monkeypatch):
    now = [1.0]
    monkeypatch.setattr(mod, 'time', type('Clock', (), {'monotonic': staticmethod(lambda: now[0])}))
    calls = []
    def fake(share):
        calls.append(share.code)
        return mod.UNKNOWN if share.code == 'b' else mod.VALID
    checker = mod.LinkChecker(fake, ttl=60, unknown_ttl=5, capacity=2)
    def check(*codes):
        return checker.check([{'url': 'https://115.com/s/' + code} for code in codes])
    try:
        check('a', 'b')
        check('a', 'b')
        assert sorted(calls) == ['a', 'b']
        now[0] += 6
        check('b', 'a')
        assert calls[-1] == 'b' and len(calls) == 3
        check('c')
        assert len(checker.cache) == 2
        now[0] += 60
        check('a')
        assert calls[-1] == 'a' and len(calls) == 5
    finally:
        checker.pool.shutdown()


def test_auth_route_batch_cap_and_mixed_results(monkeypatch):
    checker = mod.LinkChecker(lambda share: mod.VALID)
    monkeypatch.setattr('panhub.link_checker', checker)
    instance = PanHub()
    try:
        route = next(r for r in instance.get_api() if r['path'] == '/search/check-links')
        assert route['auth'] == 'bear' and route['methods'] == ['POST']
        endpoint = route['endpoint']
        for invalid in (None, 'body', {'links': []}, {'links': {}}, {'links': [{}] * (mod.MAX_BATCH + 1)}):
            assert endpoint(invalid)['code'] != 0
        result = endpoint({'links': [None, {'url': 'https://115.com/s/test'}, {'url': 'magnet:?foo'}]})
        assert result['code'] == 0
        assert [row['status'] for row in result['data']['items']] == ['unknown', 'valid', 'unknown']
    finally:
        checker.pool.shutdown()
