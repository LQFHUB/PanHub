# SPDX-License-Identifier: GPL-3.0-or-later
"""搜索/榜单共用的轻量 HTTP 客户端与 URL 安全校验工具。

- 默认使用 ``httpx`` 发起请求，支持代理、超时、自定义 headers 与容错 UTF-8 解码；
- 离线测试可注入 ``transport``（httpx.MockTransport）或 ``http_get`` / ``http_post``
  回调，绝不发起真实网络请求；
- 提供 URL 协议与域名白名单校验，避免 ``file://`` 与 SSRF。
"""
from __future__ import annotations

import ipaddress
import json
import socket
from typing import Any, Callable, Optional
from urllib.parse import urljoin, urlparse, urlunparse

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)
ALLOWED_SCHEMES = {"http", "https"}
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
_FAKE_IP_NETWORK = ipaddress.ip_network("198.18.0.0/15")
_RESERVED_DOC_DOMAINS = (
    "example.com",
    "example.org",
    "example.net",
    "example",
    ".example.com",
    ".example.org",
    ".example.net",
    ".example",
    ".test",
    ".invalid",
)


class SearchHttpError(RuntimeError):
    """HTTP 请求失败或响应不可解析。"""

    def __init__(self, message: str, *, status_code: int = 0, url: str = "") -> None:
        super().__init__(message)
        self.message = str(message)
        self.status_code = int(status_code or 0)
        self.url = url


def _host_of(url: str) -> str:
    try:
        parsed = urlparse(str(url or "").strip())
    except Exception:
        return ""
    return (parsed.hostname or "").lower()


def _strip_host(host: str) -> str:
    text = str(host or "").strip().strip("[]").lower()
    return text.rstrip(".")


def _parse_host_ip(host: str) -> tuple[Optional[Any], bool]:
    """解析 IP 字面量；返回 ``(ip, noncanonical_ipv4)``。

    非规范 IPv4（十进制整数、十六进制、八进制、短格式等）会被
    ``socket.inet_aton`` 接受，但 ``ipaddress.ip_address`` 不接受，此类形式
    一律标记为 ``noncanonical_ipv4=True`` 以便调用方拒绝。
    """
    text = _strip_host(host)
    if not text:
        return None, False
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        ip = None
    if ip is not None:
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return ip, False
    # 仅当主机名看起来像数字/十六进制形式时才尝试 inet_aton，避免把普通域名误判
    try:
        packed = socket.inet_aton(text)
    except (OSError, UnicodeError):
        return None, False
    try:
        ip = ipaddress.IPv4Address(packed)
    except Exception:
        return None, True
    return ip, True


def _ip_is_forbidden(ip: Any) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NETWORK:
        return True
    return bool(
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _is_reserved_doc_domain(host: str) -> bool:
    normalized = _strip_host(host)
    return any(
        normalized == domain or normalized.endswith(domain)
        for domain in _RESERVED_DOC_DOMAINS
    )


def _resolved_ips(host: str) -> Optional[list[Any]]:
    """解析域名；离线/无法解析时返回 None。"""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, OSError, UnicodeError):
        return None
    except Exception:
        return None
    ips: list[Any] = []
    for info in infos or []:
        try:
            addr = str(info[4][0]).split("%", 1)[0]
            ip = ipaddress.ip_address(addr)
        except Exception:
            continue
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        ips.append(ip)
    return ips


def _looks_like_numeric_host(host: str) -> bool:
    parts = [p for p in str(host or "").strip(".").split(".") if p != ""]
    if not parts:
        return False
    for part in parts:
        if part.lower().startswith("0x"):
            if not all(ch in "0123456789abcdef" for ch in part[2:].lower()) or len(part) <= 2:
                return False
        elif not part.isdigit():
            return False
    return True


def _is_private_host(host: str, *, resolve_dns: bool = True) -> bool:
    normalized = _strip_host(host)
    if not normalized:
        return True
    if normalized in {"localhost", "localhost.localdomain"}:
        return True
    if normalized.endswith((".local", ".localhost", ".internal", ".localdomain")):
        return True
    ip, noncanonical = _parse_host_ip(normalized)
    if ip is not None:
        if noncanonical:
            return True
        return _ip_is_forbidden(ip)
    if _looks_like_numeric_host(normalized):
        # 形如 999.999.999.999 的非法 IPv4 字面量一律拒绝
        return True
    if not resolve_dns:
        return False
    resolved = _resolved_ips(normalized)
    if resolved is None:
        # 离线无 DNS：保留对明显本地区域名的拒绝，其余虚构公网域名放行
        return False
    if not resolved:
        return False
    if all(
        isinstance(item, ipaddress.IPv4Address) and item in _FAKE_IP_NETWORK
        for item in resolved
    ):
        # 代理 fake-IP DNS 会把所有外部域名映射到 198.18.0.0/15；仅对明确的
        # 本地/回环测试域名保持拒绝，其余视为未能获得真实公网解析结果放行。
        if normalized in {"localtest.me", "lvh.me", "loopback.local"} or normalized.endswith(
            (".localtest.me", ".lvh.me", ".loopback.local")
        ):
            return True
        return False
    for item in resolved:
        if _ip_is_forbidden(item):
            return True
    return False


def is_safe_http_url(url: str, *, allow_private: bool = False) -> bool:
    """仅允许 http/https，且默认拒绝 localhost / 私网 IP / 解析到内网的域名。"""
    try:
        validate_http_url(url, allow_private=allow_private)
        return True
    except Exception:
        return False


def _is_cloud_metadata_host(host: str) -> bool:
    """识别云元数据地址（即使 allow_private=True 也必须拒绝）。"""
    normalized = _strip_host(host)
    if not normalized:
        return True
    if normalized in {"metadata.google.internal", "metadata", "metadata.goog"}:
        return True
    ip, noncanonical = _parse_host_ip(normalized)
    if ip is not None:
        if noncanonical:
            return True
        mapped = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None else ip
        if isinstance(mapped, ipaddress.IPv4Address):
            if mapped in ipaddress.ip_network("169.254.0.0/16") or str(mapped) == "169.254.169.254":
                return True
        if isinstance(mapped, ipaddress.IPv6Address):
            if mapped.is_link_local or str(mapped).lower() == "fd00:ec2::254":
                return True
        return bool(getattr(mapped, "is_link_local", False))
    resolved = _resolved_ips(normalized)
    if resolved:
        for item in resolved:
            mapped = item.ipv4_mapped if isinstance(item, ipaddress.IPv6Address) and item.ipv4_mapped is not None else item
            if getattr(mapped, "is_link_local", False):
                return True
            if isinstance(mapped, ipaddress.IPv4Address) and str(mapped) == "169.254.169.254":
                return True
    return False


def validate_http_url(
    url: str,
    *,
    allowed_domains: Optional[list[str] | tuple[str, ...] | set[str]] = None,
    allow_subdomains: bool = True,
    allow_private: bool = False,
) -> str:
    """校验 URL 安全性；给定域名白名单时要求 host 命中白名单。

    返回规范化后的 URL；校验失败抛出 ``ValueError``。
    """
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("URL 不能为空")
    if raw.lower().startswith("file:"):
        raise ValueError("拒绝 file:// 协议")
    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise ValueError(f"不支持的 URL 协议: {scheme or '(空)'}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("URL 缺少主机名")
    if _is_cloud_metadata_host(host):
        raise ValueError(f"拒绝访问云元数据/链路本地地址: {host}")
    if not allow_private:
        if _is_private_host(host):
            raise ValueError(f"拒绝访问内网/本地地址: {host}")
    if allowed_domains:
        domains = [str(d).strip().lower().lstrip(".") for d in allowed_domains if str(d).strip()]
        matched = False
        for domain in domains:
            if host == domain or (allow_subdomains and host.endswith("." + domain)):
                matched = True
                break
        if not matched:
            raise ValueError(f"域名不在白名单内: {host}")
    return urlunparse(parsed._replace(fragment=""))


def _origin(url: str) -> tuple[str, str, int]:
    parsed = urlparse(str(url or "").strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except Exception:
        port = None
    if port is None:
        port = 443 if scheme == "https" else 80 if scheme == "http" else 0
    return scheme, host, int(port)


def _strip_cross_origin_headers(headers: dict[str, str], from_url: str, to_url: str) -> dict[str, str]:
    if _origin(from_url) == _origin(to_url):
        return headers
    cleaned: dict[str, str] = {}
    for key, value in headers.items():
        if str(key).lower() in {"authorization", "cookie"}:
            continue
        cleaned[key] = value
    return cleaned


def _decode_bytes(content: bytes, content_type: str = "") -> str:
    """容错解码：优先 UTF-8，非法字节（surrogate 等）替换而非抛错。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    for encoding in ("utf-8",):
        try:
            return bytes(content).decode(encoding, errors="replace")
        except Exception:
            continue
    return bytes(content).decode("utf-8", errors="replace")


def _extract_payload(resp: Any) -> tuple[str, Any]:
    """将 httpx.Response / 回调返回值统一为 (text, json_obj)。"""
    status = 0
    headers: dict[str, str] = {}
    if hasattr(resp, "status_code"):
        status = int(getattr(resp, "status_code") or 0)
    if hasattr(resp, "headers"):
        try:
            headers = {str(k).lower(): str(v) for k, v in dict(resp.headers).items()}
        except Exception:
            headers = {}
    if isinstance(resp, dict):
        return json.dumps(resp, ensure_ascii=False), resp
    if isinstance(resp, (bytes, bytearray)):
        return _decode_bytes(bytes(resp), headers.get("content-type", "")), None
    if isinstance(resp, str):
        # 可能是 JSON 字符串，也可能是 HTML 文本
        return resp, None
    if isinstance(resp, tuple) and len(resp) == 2 and isinstance(resp[0], int):
        status, body = resp
        if isinstance(body, dict):
            return json.dumps(body, ensure_ascii=False), body
        if isinstance(body, (bytes, bytearray)):
            return _decode_bytes(bytes(body), ""), None
        return str(body or ""), None
    content = getattr(resp, "content", None)
    text = getattr(resp, "text", None)
    if content is not None:
        try:
            text = _decode_bytes(content, headers.get("content-type", ""))
        except Exception:
            pass
    if text is None:
        text = str(resp or "")
    if status and status >= 400 and not isinstance(resp, dict):
        raise SearchHttpError(f"HTTP {status}", status_code=status)
    return text, None


class SearchHttpClient:
    """带超时/代理/回调注入能力的轻量 HTTP 客户端。"""

    def __init__(
        self,
        *,
        timeout: float = 30.0,
        proxy: str = "",
        user_agent: str = "",
        headers: Optional[dict[str, str]] = None,
        transport: Any = None,
        http_get: Optional[Callable[..., Any]] = None,
        http_post: Optional[Callable[..., Any]] = None,
        http_request: Optional[Callable[..., Any]] = None,
        max_retries: int = 0,
        allowed_domains: Optional[list[str] | tuple[str, ...] | set[str]] = None,
        allow_private: bool = False,
        max_redirects: int = 5,
    ) -> None:
        self.timeout = float(timeout or 30.0)
        self.proxy = str(proxy or "").strip()
        self.user_agent = str(user_agent or "").strip() or DEFAULT_USER_AGENT
        self.default_headers: dict[str, str] = {"User-Agent": self.user_agent}
        if headers:
            self.default_headers.update({str(k): str(v) for k, v in headers.items()})
        self.transport = transport
        self.http_get = http_get
        self.http_post = http_post
        self.http_request = http_request
        self.max_retries = max(0, int(max_retries or 0))
        self.allowed_domains = tuple(allowed_domains) if allowed_domains else None
        self.allow_private = bool(allow_private)
        self.max_redirects = max(0, int(max_redirects if max_redirects is not None else 5))

    # ------------------------------------------------------------------
    # 底层请求
    # ------------------------------------------------------------------
    def _merged_headers(self, headers: Optional[dict[str, str]] = None) -> dict[str, str]:
        merged = dict(self.default_headers)
        if headers:
            merged.update({str(k): str(v) for k, v in headers.items() if v is not None})
        return merged

    def _validate(self, url: str, allowed_domains: Any = None, allow_private: Optional[bool] = None) -> str:
        domains = allowed_domains if allowed_domains is not None else self.allowed_domains
        private_ok = self.allow_private if allow_private is None else bool(allow_private)
        return validate_http_url(
            url,
            allowed_domains=domains,
            allow_private=private_ok,
        )

    def _invoke_callback(
        self,
        callback: Callable[..., Any],
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[Any] = None,
        json_body: Any = None,
        headers: Optional[dict[str, str]] = None,
    ) -> Any:
        kwargs: dict[str, Any] = {"params": params, "headers": headers}
        if json_body is not None:
            kwargs["json"] = json_body
        if data is not None:
            kwargs["data"] = data
        kwargs["timeout"] = self.timeout
        body_value = json_body if json_body is not None else data
        attempts = (
            lambda: callback(method, url, **kwargs),
            lambda: callback(url, **kwargs),
            lambda: callback(method, url, params=params, data=body_value, headers=headers),
            lambda: callback(url, params=params, data=body_value, headers=headers),
            lambda: callback(url, params=params, headers=headers),
            lambda: callback(url),
        )
        last_exc: Optional[Exception] = None
        for attempt in attempts:
            try:
                return attempt()
            except TypeError as exc:  # 参数签名不匹配时尝试更简单的形式
                last_exc = exc
                continue
        raise last_exc or SearchHttpError("HTTP 回调调用失败", url=url)

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[Any] = None,
        json_body: Any = None,
        headers: Optional[dict[str, str]] = None,
        allowed_domains: Optional[list[str] | tuple[str, ...] | set[str]] = None,
        allow_private: Optional[bool] = None,
        max_redirects: Optional[int] = None,
    ) -> tuple[str, Any, int]:
        """发起请求并返回 (text, parsed_json_or_None, status_code)。"""
        try:
            self._validate(url, allowed_domains, allow_private)
        except ValueError as exc:
            raise SearchHttpError(str(exc), url=url) from exc
        method_upper = str(method or "GET").upper()
        merged_headers = self._merged_headers(headers)

        # 1) 显式 request 回调优先
        if self.http_request is not None:
            resp = self._invoke_callback(
                self.http_request, method_upper, url,
                params=params, data=data, json_body=json_body, headers=merged_headers,
            )
            text, obj = _extract_payload(resp)
            status = int(getattr(resp, "status_code", 0) or 0)
            return text, obj, status

        # 2) GET / POST 专用回调
        if method_upper == "GET" and self.http_get is not None:
            resp = self._invoke_callback(
                self.http_get, method_upper, url,
                params=params, headers=merged_headers,
            )
            text, obj = _extract_payload(resp)
            return text, obj, int(getattr(resp, "status_code", 0) or 0)
        if method_upper != "GET" and self.http_post is not None:
            resp = self._invoke_callback(
                self.http_post, method_upper, url,
                params=params, data=data, json_body=json_body, headers=merged_headers,
            )
            text, obj = _extract_payload(resp)
            return text, obj, int(getattr(resp, "status_code", 0) or 0)

        # 3) httpx 传输
        try:
            import httpx  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise SearchHttpError(f"httpx 不可用且未注入 HTTP 回调: {exc}", url=url) from exc

        redirect_limit = self.max_redirects if max_redirects is None else max(0, int(max_redirects))
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                current_url = url
                current_method = method_upper
                current_params = params
                current_data = data
                current_json = json_body
                current_headers = dict(merged_headers)
                with httpx.Client(
                    timeout=self.timeout,
                    follow_redirects=False,
                    **(
                        {"transport": self.transport}
                        if self.transport is not None
                        else {}
                    ),
                    **({"proxy": self.proxy} if self.proxy else {}),
                ) as client:
                    for hop in range(redirect_limit + 1):
                        try:
                            self._validate(current_url, allowed_domains, allow_private)
                        except ValueError as exc:
                            raise SearchHttpError(str(exc), url=current_url) from exc
                        resp = client.request(
                            current_method,
                            current_url,
                            params=current_params,
                            data=current_data,
                            json=current_json,
                            headers=current_headers,
                        )
                        status_code = int(resp.status_code)
                        if status_code in {301, 302, 303, 307, 308}:
                            location = str(resp.headers.get("location") or "").strip()
                            try:
                                resp.close()
                            except Exception:
                                pass
                            if not location:
                                raise SearchHttpError(
                                    f"HTTP {status_code} 重定向缺少 Location",
                                    status_code=status_code,
                                    url=current_url,
                                )
                            if hop >= redirect_limit:
                                raise SearchHttpError(
                                    "重定向次数过多",
                                    status_code=status_code,
                                    url=current_url,
                                )
                            next_url = urljoin(current_url, location)
                            try:
                                self._validate(next_url, allowed_domains, allow_private)
                            except ValueError as exc:
                                raise SearchHttpError(str(exc), status_code=status_code, url=next_url) from exc
                            current_headers = _strip_cross_origin_headers(
                                current_headers, current_url, next_url
                            )
                            if status_code == 303 or (
                                status_code in {301, 302} and current_method not in {"GET", "HEAD"}
                            ):
                                current_method = "GET"
                                current_data = None
                                current_json = None
                            current_url = next_url
                            current_params = None
                            continue
                        text, obj = _extract_payload(resp)
                        if status_code >= 400:
                            raise SearchHttpError(
                                f"HTTP {status_code}",
                                status_code=status_code,
                                url=current_url,
                            )
                        return text, obj, status_code
                    raise SearchHttpError("重定向次数过多", url=url)
            except SearchHttpError:
                raise
            except Exception as exc:
                last_exc = exc
                if attempt >= self.max_retries:
                    break
        raise SearchHttpError(f"请求失败: {last_exc}", url=url) from last_exc

    # ------------------------------------------------------------------
    # 便捷接口
    # ------------------------------------------------------------------
    def get_text(
        self,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        allowed_domains: Optional[list[str] | tuple[str, ...] | set[str]] = None,
        allow_private: Optional[bool] = None,
    ) -> str:
        text, _, _ = self.request(
            "GET", url, params=params, headers=headers,
            allowed_domains=allowed_domains, allow_private=allow_private,
        )
        return text

    def request_json(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        json_body: Any = None,
        allowed_domains: Optional[list[str] | tuple[str, ...] | set[str]] = None,
        allow_private: Optional[bool] = None,
    ) -> Any:
        payload = json_body if json_body is not None else data
        text, obj, status = self.request(
            method, url, params=params, json_body=payload, headers=headers,
            allowed_domains=allowed_domains, allow_private=allow_private,
        )
        if obj is not None:
            return obj
        stripped = str(text or "").strip()
        if not stripped:
            return {}
        try:
            return json.loads(stripped)
        except Exception as exc:
            raise SearchHttpError(
                f"响应不是合法 JSON: {exc}",
                status_code=status,
                url=url,
            ) from exc

    def get_json(
        self,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        allowed_domains: Optional[list[str] | tuple[str, ...] | set[str]] = None,
        allow_private: Optional[bool] = None,
    ) -> Any:
        return self.request_json(
            "GET", url, params=params, headers=headers,
            allowed_domains=allowed_domains, allow_private=allow_private,
        )

    def post_json(
        self,
        url: str,
        *,
        data: Optional[dict[str, Any]] = None,
        json_body: Any = None,
        headers: Optional[dict[str, str]] = None,
        allowed_domains: Optional[list[str] | tuple[str, ...] | set[str]] = None,
        allow_private: Optional[bool] = None,
    ) -> Any:
        return self.request_json(
            "POST", url, data=data, json_body=json_body, headers=headers,
            allowed_domains=allowed_domains, allow_private=allow_private,
        )
