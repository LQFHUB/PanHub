# SPDX-License-Identifier: GPL-3.0-or-later
"""115 网盘客户端封装：每账号单例、限流、风控退避重试与 SDK 优雅降级。

设计要点：
- 优先尝试导入 ``p115client``；未安装时绝不崩溃，自动降级到轻量 HTTP 传输层；
- 每账号一个 ``P115RateLimitedClient`` 实例（P115ClientManager 管理），内部使用
  ``threading.RLock`` 与最小请求间隔 / 令牌桶限流，避免多模块并发触发风控；
- 风控码、HTTP 429 与网络异常采用指数退避 + 抖动重试，且区分不同异常类型；
- 通过 ``TransportProtocol`` 可注入 Mock 传输层，离线测试无需真实网络与 Cookie。
"""
from __future__ import annotations

import json
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol, runtime_checkable
from urllib.parse import urlencode

try:
    from ...core.provider import ProviderError, ProviderRiskControlError
except ImportError:  # pragma: no cover - 兼容 panhub 根目录直接加入 sys.path
    from core.provider import ProviderError, ProviderRiskControlError

# ---------------------------------------------------------------------------
# 可选 SDK 导入与降级状态
# ---------------------------------------------------------------------------
try:  # pragma: no cover - 取决于环境是否安装 p115client
    import p115client as _p115client  # type: ignore

    P115_SDK_AVAILABLE = True
    SDK_IMPORT_ERROR = ""
except Exception as exc:  # pragma: no cover - 无 SDK 的常见路径
    _p115client = None
    P115_SDK_AVAILABLE = False
    SDK_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"

try:  # pragma: no cover - httpx 为推荐依赖
    import httpx as _httpx

    HTTPX_AVAILABLE = True
except Exception:  # pragma: no cover
    _httpx = None
    HTTPX_AVAILABLE = False

WEBAPI_BASE = "https://webapi.115.com"
QRCODE_BASE = "https://qrcodeapi.115.com"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36 115Browser/27.0"
)

# 115 常见风控 / 限流错误码（不同接口可能以 errno/code/errcode 返回）
# 注意：990001/990002 是"登录超时/未登录"认证错误，不能当作风控重试。
RISK_CONTROL_CODES = {429, 40100003, 40100004, 50003, 50004, 50020, 50021}
AUTH_EXPIRED_CODES = {99, 40100001, 990001, 990002, 401}
RISK_CONTROL_KEYWORDS = ("风控", "频繁", "too many", "rate limit", "risk")


def get_sdk_status(transport_available: Optional[bool] = None) -> dict[str, Any]:
    """返回 p115client 与传输层降级状态（可读、供诊断接口暴露）。"""
    if transport_available is None:
        transport_available = HTTPX_AVAILABLE
    if P115_SDK_AVAILABLE:
        mode = "sdk"
        degraded = False
        message = "p115client 可用"
    elif transport_available:
        mode = "http_fallback"
        degraded = True
        message = f"未安装 p115client（{SDK_IMPORT_ERROR}），已降级为内置 HTTP 传输层"
    else:
        mode = "unavailable"
        degraded = True
        message = f"未安装 p115client（{SDK_IMPORT_ERROR}）且无可用 HTTP 传输层"
    return {
        "sdk_available": P115_SDK_AVAILABLE,
        "http_transport_available": bool(transport_available),
        "available": P115_SDK_AVAILABLE or bool(transport_available),
        "degraded": degraded,
        "mode": mode,
        "error": SDK_IMPORT_ERROR,
        "message": message,
    }


# ---------------------------------------------------------------------------
# 传输层适配器
# ---------------------------------------------------------------------------
@runtime_checkable
class TransportProtocol(Protocol):
    """可注入传输层协议，离线测试可提供 MockTransport。"""

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Any:  # pragma: no cover - 协议声明
        ...


@dataclass
class TransportResponse:
    """统一响应对象。"""

    status_code: int = 200
    data: Any = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    text: str = ""

    def json(self) -> Any:
        if isinstance(self.data, (bytes, bytearray)):
            return json.loads(self.data.decode("utf-8"))
        if isinstance(self.data, str):
            try:
                return json.loads(self.data)
            except Exception:
                return {"state": True, "text": self.data}
        return self.data


def _normalize_response(raw: Any) -> TransportResponse:
    if isinstance(raw, TransportResponse):
        return raw
    if isinstance(raw, dict):
        return TransportResponse(status_code=int(raw.get("status_code", 200)), data=raw, headers=dict(raw.get("headers", {})))
    if isinstance(raw, (bytes, bytearray, str)):
        return TransportResponse(status_code=200, data=raw, text=str(raw))
    status = int(getattr(raw, "status_code", 200) or 200)
    headers = dict(getattr(raw, "headers", {}) or {})
    text = ""
    try:
        if hasattr(raw, "json"):
            payload = raw.json()
        elif hasattr(raw, "text"):
            text = str(raw.text)
            payload = json.loads(text)
        else:
            payload = raw
    except Exception:
        payload = {}
        try:
            text = str(getattr(raw, "text", ""))
        except Exception:
            text = ""
    return TransportResponse(status_code=status, data=payload, headers=headers, text=text)


class HttpxTransport:
    """基于 httpx 的轻量 HTTP 传输层（无 p115client 时的默认降级实现）。

    115 凭据请求只允许经过证书校验的 HTTPS，禁止明文 HTTP 及重定向降级。
    """

    def __init__(self, *, timeout: float = 20.0, verify: bool = True) -> None:
        if not HTTPX_AVAILABLE:
            raise ProviderError("httpx 未安装，无法启用 HTTP 传输层；请注入 MockTransport 或安装 httpx")
        if verify is False:
            raise ProviderError("115 客户端禁止关闭 TLS 证书校验")
        self.timeout = timeout
        self.verify = True
        hooks = {"request": [self._enforce_https_request]}
        try:
            timeout_cfg = _httpx.Timeout(
                connect=min(10.0, float(timeout)),
                read=float(timeout),
                write=min(15.0, float(timeout)),
                pool=min(10.0, float(timeout)),
            )
            limits = _httpx.Limits(max_keepalive_connections=10, max_connections=20)
            self._client = _httpx.Client(
                timeout=timeout_cfg,
                verify=True,
                follow_redirects=True,
                limits=limits,
                event_hooks=hooks,
            )
        except Exception:
            self._client = _httpx.Client(
                timeout=timeout,
                verify=True,
                follow_redirects=True,
                event_hooks=hooks,
            )

    @staticmethod
    def _enforce_https_request(request: Any) -> None:
        scheme = getattr(getattr(request, "url", None), "scheme", "")
        if str(scheme).lower() != "https":
            raise ProviderError("115 客户端请求禁止使用明文 HTTP 或重定向降级，必须使用 HTTPS")

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> TransportResponse:
        if not str(url or "").lower().startswith("https://"):
            raise ProviderError("115 客户端传输层只允许 HTTPS 请求")
        kwargs: dict[str, Any] = {"params": params, "headers": headers}
        if timeout is not None:
            kwargs["timeout"] = timeout
        if data is not None:
            if method.upper() == "GET":
                kwargs["params"] = {**(params or {}), **data}
            else:
                kwargs["data"] = data
        response = self._client.request(method.upper(), url, **kwargs)
        try:
            payload = response.json()
        except Exception:
            payload = {"text": response.text}
        headers_out: dict[str, str] = {}
        try:
            for key, value in response.headers.items():
                headers_out[str(key).lower()] = value
            get_list = getattr(response.headers, "get_list", None)
            if callable(get_list):
                set_cookies = get_list("set-cookie")
                if len(set_cookies) > 1:
                    headers_out["set-cookie"] = ", ".join(set_cookies)
                elif set_cookies:
                    headers_out["set-cookie"] = set_cookies[0]
        except Exception:
            pass
        return TransportResponse(
            status_code=response.status_code,
            data=payload,
            headers=headers_out,
            text=response.text,
        )

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass


class MockTransport:
    """可注入的 Mock 传输层：接受回调或按 URL/endpoint 映射的静态响应。"""

    def __init__(
        self,
        handler: Optional[Callable[..., Any]] = None,
        *,
        responses: Optional[dict[str, Any]] = None,
        default: Any = None,
    ) -> None:
        self.handler = handler
        self.responses = dict(responses or {})
        self.default = default
        self.calls: list[dict[str, Any]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        self.calls.append(
            {"method": method, "url": url, "params": params, "data": data, "headers": headers, "timeout": timeout}
        )
        if self.handler is not None:
            return self.handler(method, url, params=params, data=data, headers=headers, timeout=timeout)
        for key, response in self.responses.items():
            if key in url:
                return response() if callable(response) else response
        if self.default is not None:
            return self.default() if callable(self.default) else self.default
        return {"state": True, "errno": 0, "data": {}}


# ---------------------------------------------------------------------------
# 限流与重试客户端
# ---------------------------------------------------------------------------
def is_risk_control_response(payload: Any) -> bool:
    """识别 115 风控/限流响应。"""
    if not isinstance(payload, dict):
        return False
    for key in ("errno", "errNo", "errcode", "code", "error_code"):
        value = payload.get(key)
        try:
            if value is not None and int(value) in RISK_CONTROL_CODES:
                return True
        except (TypeError, ValueError):
            pass
    if payload.get("state") is False:
        message = str(payload.get("message") or payload.get("msg") or payload.get("error") or "").lower()
        if any(word in message for word in RISK_CONTROL_KEYWORDS):
            return True
    return False


class P115RateLimitedClient:
    """115 请求客户端：令牌桶 + 最小间隔 + 风控退避重试 + 线程锁。"""

    def __init__(
        self,
        account_id: str = "default",
        cookie: Optional[str] = None,
        *,
        transport: Optional[Any] = None,
        user_agent: str = DEFAULT_USER_AGENT,
        min_interval: float = 0.25,
        bucket_capacity: int = 5,
        refill_rate: float = 2.0,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        backoff_max: float = 30.0,
        jitter: float = 0.25,
        timeout: float = 20.0,
        sleep: Optional[Callable[[float], None]] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.account_id = account_id
        self.cookie = cookie or ""
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.min_interval = max(0.0, float(min_interval))
        self.bucket_capacity = max(1, int(bucket_capacity))
        self.refill_rate = max(0.01, float(refill_rate))
        self.max_retries = max(0, int(max_retries))
        self.backoff_base = max(0.0, float(backoff_base))
        self.backoff_max = max(self.backoff_base, float(backoff_max))
        self.jitter = max(0.0, float(jitter))
        self.timeout = float(timeout)
        self._sleep = sleep or time.sleep
        self._rng = rng or random.Random()
        self._lock = threading.RLock()
        self._tokens = float(self.bucket_capacity)
        self._last_refill = time.monotonic()
        self._last_request_at = 0.0
        self._transport = transport
        self._owns_transport = False
        if self._transport is None:
            if HTTPX_AVAILABLE:
                try:
                    self._transport = HttpxTransport(timeout=self.timeout)
                    self._owns_transport = True
                except Exception:
                    self._transport = None
        self.stats = {"requests": 0, "retries": 0, "risk_controls": 0}

    # ---- 配置与状态 ----
    def set_cookie(self, cookie: str) -> None:
        with self._lock:
            self.cookie = cookie or ""

    @property
    def degraded(self) -> bool:
        return not P115_SDK_AVAILABLE

    @property
    def transport_available(self) -> bool:
        return self._transport is not None

    def status(self) -> dict[str, Any]:
        info = get_sdk_status(self.transport_available)
        info.update(
            {
                "account_id": self.account_id,
                "has_cookie": bool(self.cookie),
                "min_interval": self.min_interval,
                "max_retries": self.max_retries,
                "stats": dict(self.stats),
                "transport": type(self._transport).__name__ if self._transport is not None else None,
            }
        )
        return info

    # ---- 限流 ----
    def _acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_refill
            self._tokens = min(self.bucket_capacity, self._tokens + elapsed * self.refill_rate)
            self._last_refill = now
            wait = 0.0
            if self.min_interval > 0 and self._last_request_at > 0:
                since = now - self._last_request_at
                if since < self.min_interval:
                    wait = max(wait, self.min_interval - since)
            if self._tokens < 1.0:
                need = (1.0 - self._tokens) / self.refill_rate
                wait = max(wait, need)
            if wait > 0:
                self._sleep(wait)
                now = time.monotonic()
                self._tokens = min(self.bucket_capacity, self._tokens + wait * self.refill_rate)
            self._tokens = max(0.0, self._tokens - 1.0)
            self._last_request_at = now

    # ---- 请求与重试 ----
    def _headers(self, headers: Optional[dict[str, str]] = None) -> dict[str, str]:
        merged = {
            "User-Agent": self.user_agent,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": "https://115.com/",
        }
        if self.cookie:
            merged["Cookie"] = self.cookie
        if headers:
            merged.update(headers)
        return merged

    def _call_transport(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> TransportResponse:
        transport = self._transport
        if transport is None:
            status = get_sdk_status(False)
            raise ProviderError(
                f"115 客户端不可用（{status['message']}）；请安装 p115client/httpx 或注入 transport"
            )
        attempt_timeout = self.timeout if timeout is None else max(0.1, float(timeout))
        kwargs = {
            "params": params,
            "data": data,
            "headers": self._headers(headers),
            "timeout": attempt_timeout,
        }
        if hasattr(transport, "request"):
            raw = transport.request(method, url, **kwargs)
        elif callable(transport):
            try:
                raw = transport(method, url, **kwargs)
            except TypeError:
                raw = transport(
                    method, url, params=params, data=data, headers=kwargs["headers"], timeout=attempt_timeout
                )
        else:
            raise ProviderError("transport 必须实现 request() 或为可调用对象")
        return _normalize_response(raw)

    def call(
        self,
        endpoint: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        method: str = "GET",
        headers: Optional[dict[str, str]] = None,
        base_url: str = WEBAPI_BASE,
        raise_on_error: bool = False,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        backoff_max: Optional[float] = None,
    ) -> dict[str, Any]:
        """调用 115 API 并返回 JSON dict；风控/429/网络异常自动退避重试。

        ``timeout`` / ``max_retries`` / ``backoff_max`` 可按调用覆盖，用于把
        特定请求（如签到）的最坏耗时严格约束在外层超时之内。
        """
        payload, _headers = self.call_with_headers(
            endpoint,
            params=params,
            data=data,
            method=method,
            headers=headers,
            base_url=base_url,
            raise_on_error=raise_on_error,
            timeout=timeout,
            max_retries=max_retries,
            backoff_max=backoff_max,
        )
        return payload

    def call_with_headers(
        self,
        endpoint: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        method: str = "GET",
        headers: Optional[dict[str, str]] = None,
        base_url: str = WEBAPI_BASE,
        raise_on_error: bool = False,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        backoff_max: Optional[float] = None,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """与 ``call`` 相同，但同时返回上游响应头（用于提取 Set-Cookie）。"""
        if endpoint.startswith("http://") or endpoint.startswith("https://"):
            url = endpoint
        else:
            url = f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        if self.cookie and url.lower().startswith("http://"):
            raise ProviderError("115 携带登录 Cookie 的请求必须使用 HTTPS，拒绝明文 HTTP 降级")
        retry_limit = self.max_retries if max_retries is None else max(0, int(max_retries))
        attempts = retry_limit + 1
        last_error: Optional[Exception] = None
        for attempt in range(attempts):
            self._acquire()
            with self._lock:
                self.stats["requests"] += 1
            try:
                response = self._call_transport(
                    method, url, params=params, data=data, headers=headers, timeout=timeout
                )
                payload: Any
                try:
                    payload = response.json()
                except Exception as exc:
                    raise ProviderError(f"115 响应解析失败: {exc}") from exc
                if response.status_code == 429:
                    self.stats["risk_controls"] += 1
                    retry_after = _parse_retry_after(response.headers)
                    if attempt < attempts - 1:
                        self._backoff(attempt, retry_after=retry_after, risk=True, max_delay=backoff_max)
                        continue
                    raise ProviderRiskControlError("115 接口触发 429 限流", code=429, retry_after=retry_after)
                if response.status_code in (401, 403):
                    message = _payload_message(payload) or response.text[:200]
                    raise ProviderError(f"115 认证失败 HTTP {response.status_code}: {message}")
                if response.status_code >= 500:
                    raise ProviderError(f"115 服务端异常 HTTP {response.status_code}")
                if response.status_code >= 400:
                    message = _payload_message(payload) or response.text[:200]
                    raise ProviderError(f"115 接口异常 HTTP {response.status_code}: {message}")
                if is_risk_control_response(payload):
                    self.stats["risk_controls"] += 1
                    code = payload.get("errno") or payload.get("code") if isinstance(payload, dict) else None
                    if attempt < attempts - 1:
                        self._backoff(attempt, risk=True, max_delay=backoff_max)
                        continue
                    raise ProviderRiskControlError(
                        f"115 风控拦截: {payload.get('message') or payload.get('msg') or code}",
                        code=int(code) if isinstance(code, int) else None,
                    )
                if not isinstance(payload, dict):
                    payload = {"state": True, "data": payload}
                if raise_on_error and payload.get("state") is False:
                    raise ProviderError(str(payload.get("message") or payload.get("msg") or payload))
                return payload, dict(response.headers or {})
            except ProviderRiskControlError:
                raise
            except ProviderError as exc:
                last_error = exc
                if attempt < attempts - 1:
                    self._backoff(attempt, max_delay=backoff_max)
                    continue
                raise
            except Exception as exc:  # 网络异常（超时/连接错误等）
                last_error = exc
                if attempt < attempts - 1:
                    self._backoff(attempt, network=True, max_delay=backoff_max)
                    continue
                if _is_timeout_exception(exc):
                    raise ProviderError(f"115 网络请求失败（请求超时）: {type(exc).__name__}: {exc}") from exc
                raise ProviderError(f"115 网络请求失败: {type(exc).__name__}: {exc}") from exc
        raise ProviderError(f"115 请求失败: {last_error}")

    def _backoff(
        self,
        attempt: int,
        *,
        retry_after: Optional[float] = None,
        risk: bool = False,
        network: bool = False,
        max_delay: Optional[float] = None,
    ) -> None:
        with self._lock:
            self.stats["retries"] += 1
        limit = self.backoff_max if max_delay is None else max(0.0, float(max_delay))
        if retry_after is not None and retry_after >= 0:
            delay = min(retry_after, limit)
        else:
            base = self.backoff_base * (2 ** attempt)
            delay = min(limit, base)
        if self.jitter > 0:
            delay += self._rng.uniform(0, delay * self.jitter)
        if max_delay is not None and delay > limit:
            delay = limit
        if delay > 0:
            self._sleep(delay)

    def get(self, endpoint: str, *, params: Optional[dict[str, Any]] = None, **kwargs: Any) -> dict[str, Any]:
        return self.call(endpoint, params=params, method="GET", **kwargs)

    def post(self, endpoint: str, *, data: Optional[dict[str, Any]] = None, **kwargs: Any) -> dict[str, Any]:
        return self.call(endpoint, data=data, method="POST", **kwargs)

    def close(self) -> None:
        with self._lock:
            transport = self._transport
            if self._owns_transport and transport is not None and hasattr(transport, "close"):
                try:
                    transport.close()
                except Exception:
                    pass
            if self._owns_transport:
                self._transport = None


def _payload_message(payload: Any) -> str:
    if not isinstance(payload, dict):
        return str(payload or "").strip()
    for key in ("message", "msg", "error", "error_msg", "desc"):
        value = payload.get(key)
        if value:
            return str(value)
    return ""


def _is_timeout_exception(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return True
    text = str(exc).lower()
    return "timed out" in text or "timeout" in text


def is_auth_expired_payload(payload: Any) -> bool:
    """识别 115 Cookie 失效 / 未登录响应。"""
    if not isinstance(payload, dict):
        return False
    for key in ("errno", "errNo", "errcode", "code", "error_code"):
        try:
            value = payload.get(key)
            if value is not None and int(value) in AUTH_EXPIRED_CODES:
                return True
        except (TypeError, ValueError):
            pass
    if payload.get("state") is False:
        message = _payload_message(payload).lower()
        if any(word in message for word in ("重新登录", "登录超时", "请先登录", "未登录", "cookie", "登录失效")):
            return True
    return False


def map_p115_error(payload: Any, operation: str = "请求") -> tuple[Optional[str], bool]:
    """将 115 错误响应映射为中文提示，返回 ``(message, is_auth_error)``。"""
    if not isinstance(payload, dict):
        return (str(payload or "").strip() or f"115 {operation}失败", False)
    code = None
    for key in ("errno", "errNo", "errcode", "code", "error_code"):
        value = payload.get(key)
        if value not in (None, "", 0, "0"):
            try:
                code = int(value)
            except (TypeError, ValueError):
                code = None
            if code is not None:
                break
    raw_message = _payload_message(payload) or (f"错误码 {code}" if code is not None else "未知错误")
    if is_risk_control_response(payload):
        suffix = f"（errno={code}）" if code is not None else ""
        return (f"115 {operation}触发风控拦截: {raw_message}{suffix}", False)
    if is_auth_expired_payload(payload):
        suffix = f"（errno={code}）" if code is not None else ""
        return (f"115 Cookie 已失效，请重新登录: {raw_message}{suffix}", True)
    suffix = f"（errno={code}）" if code is not None else ""
    return (f"115 {operation}失败: {raw_message}{suffix}", False)


def _parse_retry_after(headers: dict[str, str]) -> Optional[float]:
    if not headers:
        return None
    value = headers.get("retry-after") or headers.get("Retry-After")
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 每账号单例管理
# ---------------------------------------------------------------------------
class P115ClientManager:
    """按账号缓存并复用 P115RateLimitedClient 实例（线程安全）。"""

    def __init__(
        self,
        *,
        client_factory: Optional[Callable[..., P115RateLimitedClient]] = None,
        default_kwargs: Optional[dict[str, Any]] = None,
    ) -> None:
        self._clients: dict[str, P115RateLimitedClient] = {}
        self._lock = threading.RLock()
        self._client_factory = client_factory
        self._default_kwargs = dict(default_kwargs or {})

    def get_client(
        self,
        account_id: str,
        cookie: Optional[str] = None,
        *,
        transport: Optional[Any] = None,
        **kwargs: Any,
    ) -> P115RateLimitedClient:
        with self._lock:
            client = self._clients.get(account_id)
            if client is None:
                opts = dict(self._default_kwargs)
                opts.update(kwargs)
                if transport is not None:
                    opts["transport"] = transport
                if self._client_factory is not None:
                    client = self._client_factory(account_id=account_id, cookie=cookie, **opts)
                else:
                    client = P115RateLimitedClient(account_id=account_id, cookie=cookie, **opts)
                self._clients[account_id] = client
            else:
                if transport is not None and getattr(client, "_transport", None) is None:
                    client._transport = transport  # 支持后注入传输层
                    client._owns_transport = False
                if cookie and client.cookie != cookie:
                    client.set_cookie(cookie)
            return client

    def remove_client(self, account_id: str) -> bool:
        with self._lock:
            client = self._clients.pop(account_id, None)
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
            return True
        return False

    def close_client(self, account_id: str) -> bool:
        return self.remove_client(account_id)

    def close_all(self) -> None:
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for client in clients:
            try:
                client.close()
            except Exception:
                pass

    def list_accounts(self) -> list[str]:
        with self._lock:
            return sorted(self._clients)

    def __len__(self) -> int:
        with self._lock:
            return len(self._clients)


default_client_manager = P115ClientManager()
