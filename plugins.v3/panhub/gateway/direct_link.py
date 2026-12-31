# SPDX-License-Identifier: GPL-3.0-or-later
"""通用 302 直链网关：签名 token 签发、校验、直链解析与线程安全缓存。

URL 形式兼容 MoviePilot / Emby / MediaWarp / 绿联影视中心 / 飞牛 NAS：
``{public_base_url}/api/v1/plugin/PanHub/direct-link/{token}``。
token 为 ``base64url(payload).base64url(hmac_sha256(payload, sign_secret))``。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Optional, Union

try:  # pragma: no cover - 取决于导入方式
    from ..core.models import AuthCredential, AuthSession, CloudFile, DirectLink, GatewayConfig
    from ..core.provider import ProviderError
except ImportError:  # pragma: no cover
    from core.models import AuthCredential, AuthSession, CloudFile, DirectLink, GatewayConfig
    from core.provider import ProviderError

DEFAULT_ROUTE_PREFIX = "/api/v1/plugin/PanHub/direct-link"
_TOKEN_VERSION = 1
_STABLE_TOKEN_VERSION = 2


def _b64url_encode(raw: bytes) -> str:
    """将字节串编码为无填充 base64url 字符串。"""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    """解码无填充 base64url 字符串，非法输入抛出 ValueError。"""
    if not isinstance(text, str) or not text:
        raise ValueError("empty base64url text")
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sha256_digest(text: Optional[str], length: int = 16) -> str:
    """返回文本 SHA-256 摘要前缀，用于 UA 指纹与缓存键。"""
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:length]


@dataclass(slots=True)
class _CacheEntry:
    """直链缓存条目。"""

    link: DirectLink
    expires_at: float
    created_at: float


def is_client_ip_allowed(client_ip: Optional[str], allowed_cidrs: Optional[Iterable[Any]] = None) -> bool:
    """校验客户端 IP 是否命中允许的 CIDR 列表。

    - 列表为空或未传入 ``client_ip`` 时放行（无法判定来源时交由上层鉴权）；
    - 传入非法 IP 一律拒绝；列表中非法 CIDR 条目忽略。
    """
    cidrs = [str(item).strip() for item in (allowed_cidrs or []) if str(item).strip()]
    if not cidrs or not client_ip:
        return True
    text = str(client_ip).strip()
    if not text:
        return True
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    for raw in cidrs:
        try:
            network = ipaddress.ip_network(raw, strict=False)
        except ValueError:
            continue
        try:
            if address in network:
                return True
        except TypeError:
            continue
    return False


def _cfg_value(config: Any, name: str, default: Any = None) -> Any:
    """兼容 Pydantic 对象 / 字典 / None 读取配置字段。"""
    if config is None:
        return default
    if isinstance(config, dict):
        value = config.get(name, default)
    else:
        value = getattr(config, name, default)
    return default if value is None else value


_PROXY_REQUEST_HEADER_ALLOWLIST = (
    "accept",
    "accept-language",
    "if-range",
    "if-none-match",
    "if-modified-since",
)


def link_requires_stream_proxy(link: Any) -> bool:
    """判断直链是否必须由服务端代理（携带上游 Cookie / 固定 UA 绑定）。"""
    if link is None:
        return False
    if bool(getattr(link, "requires_proxy", False)):
        return True
    cookies = getattr(link, "cookies", None)
    if isinstance(cookies, dict) and any(str(v) for v in cookies.values()):
        return True
    headers = getattr(link, "headers", None)
    if isinstance(headers, dict):
        for key, value in headers.items():
            if str(key).lower() == "cookie" and str(value or "").strip():
                return True
    return False


def build_upstream_headers(
    link: Any,
    *,
    range_header: Optional[str] = None,
    request_headers: Optional[dict[str, str]] = None,
) -> dict[str, str]:
    """构造代理拉流请求头：透传 Range，携带直链签发时的精确 UA 与下载 Cookie。"""
    headers: dict[str, str] = {}
    source_headers = getattr(link, "headers", None)
    if isinstance(source_headers, dict):
        for key, value in source_headers.items():
            if value is None or str(value).strip() == "":
                continue
            lowered = str(key).lower()
            if lowered in {"host", "content-length", "connection", "transfer-encoding"}:
                continue
            headers[str(key)] = str(value)
    if isinstance(request_headers, dict):
        lower_lookup = {str(k).lower(): str(v) for k, v in request_headers.items()}
        for name in _PROXY_REQUEST_HEADER_ALLOWLIST:
            value = lower_lookup.get(name)
            if value:
                headers[name.title()] = value
        if range_header is None:
            range_header = lower_lookup.get("range")
    ua = getattr(link, "user_agent", None)
    if not ua and isinstance(source_headers, dict):
        for key, value in source_headers.items():
            if str(key).lower() == "user-agent" and value:
                ua = str(value)
                break
    if ua:
        headers["User-Agent"] = str(ua)
    cookies = getattr(link, "cookies", None)
    cookie_text = ""
    if isinstance(cookies, dict):
        cookie_text = "; ".join(
            f"{str(k)}={str(v)}" for k, v in cookies.items() if str(v)
        )
    if not cookie_text and isinstance(source_headers, dict):
        for key, value in source_headers.items():
            if str(key).lower() == "cookie" and value:
                cookie_text = str(value)
                break
    if cookie_text:
        headers["Cookie"] = cookie_text
    if range_header:
        headers["Range"] = str(range_header)
    headers.setdefault("Accept-Encoding", "identity")
    return headers


class UpstreamStream:
    """服务端流式代理句柄：上游响应与关闭回调。"""

    def __init__(
        self,
        *,
        status_code: int,
        headers: dict[str, str],
        iterator: Iterator[bytes],
        close_callback: Callable[[], None],
    ) -> None:
        self.status_code = int(status_code)
        self.headers = dict(headers)
        self._iterator = iterator
        self._close_callback = close_callback
        self._closed = False

    def iter_chunks(self, chunk_size: int = 64 * 1024) -> Iterator[bytes]:
        try:
            for chunk in self._iterator:
                if chunk:
                    yield bytes(chunk)
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._close_callback()
        except Exception:
            pass


_UPSTREAM_RESPONSE_HEADERS = (
    "content-type",
    "content-length",
    "content-range",
    "accept-ranges",
    "content-disposition",
    "content-encoding",
    "etag",
    "last-modified",
)


def open_upstream_stream(
    link: Any,
    *,
    method: str = "GET",
    range_header: Optional[str] = None,
    request_headers: Optional[dict[str, str]] = None,
    timeout: float = 60.0,
    client: Any = None,
) -> UpstreamStream:
    """以服务端代理方式向上游 CDN 发起流式请求并返回句柄（不缓冲大文件）。"""
    url = str(getattr(link, "url", "") or "")
    if not url:
        raise ProviderError("直链为空，无法代理播放")
    try:
        import httpx  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise ProviderError(f"流式代理需要 httpx 依赖: {exc}") from exc
    headers = build_upstream_headers(
        link, range_header=range_header, request_headers=request_headers
    )
    owned_client = client is None
    if client is None:
        client = httpx.Client(
            timeout=httpx.Timeout(connect=10.0, read=timeout, write=30.0, pool=10.0),
            follow_redirects=True,
        )
    stream_cm = None
    try:
        request = client.build_request(method.upper(), url, headers=headers)
        response = client.send(request, stream=True)
        status = int(getattr(response, "status_code", 0) or 0)
        response_headers: dict[str, str] = {}
        raw_headers = getattr(response, "headers", None) or {}
        try:
            for key, value in raw_headers.items():
                lowered = str(key).lower()
                if lowered in _UPSTREAM_RESPONSE_HEADERS:
                    response_headers[lowered] = str(value)
        except Exception:
            pass
        response_headers.setdefault("cache-control", "no-store")

        def _close() -> None:
            try:
                response.close()
            except Exception:
                pass
            if owned_client:
                try:
                    client.close()
                except Exception:
                    pass

        def _iterate() -> Iterator[bytes]:
            try:
                iter_bytes = getattr(response, "iter_bytes", None)
                if callable(iter_bytes):
                    for chunk in iter_bytes(chunk_size=64 * 1024):
                        if chunk:
                            yield bytes(chunk)
                else:
                    content = getattr(response, "content", b"") or b""
                    if isinstance(content, str):
                        content = content.encode("utf-8")
                    if content:
                        yield bytes(content)
            finally:
                _close()

        return UpstreamStream(
            status_code=status,
            headers=response_headers,
            iterator=_iterate(),
            close_callback=_close,
        )
    except Exception:
        if owned_client:
            try:
                client.close()
            except Exception:
                pass
        raise


class DirectLinkGateway:
    """302 直链签发、验签、解析与短期内存缓存网关。"""

    def __init__(
        self,
        config: Optional[Union[GatewayConfig, dict[str, Any]]] = None,
        *,
        registry: Any = None,
        provider_registry: Any = None,
        providers: Optional[dict[Any, Any]] = None,
        session_resolver: Optional[Callable[..., Optional[AuthSession]]] = None,
        account_validator: Optional[Callable[[str, str], bool]] = None,
        sign_secret: Optional[str] = None,
        public_base_url: Optional[str] = None,
        token_ttl_seconds: Optional[int] = None,
        link_cache_ttl_seconds: Optional[int] = None,
        cache_max_entries: Optional[int] = None,
        user_agent: Optional[str] = None,
        clock: Optional[Callable[[], float]] = None,
        monotonic_clock: Optional[Callable[[], float]] = None,
        route_prefix: str = DEFAULT_ROUTE_PREFIX,
    ) -> None:
        """初始化网关配置、签名密钥与缓存容器。"""
        self.config = config
        self.enabled = bool(_cfg_value(config, "enabled", True))
        self.sign_enabled = bool(_cfg_value(config, "sign_enabled", True))
        self.allowed_client_cidrs = [
            str(item).strip()
            for item in list(_cfg_value(config, "allowed_client_cidrs", []) or [])
            if str(item).strip()
        ]
        self.public_base_url = str(
            public_base_url if public_base_url is not None else _cfg_value(config, "public_base_url", "")
        ).strip()
        secret = sign_secret if sign_secret is not None else _cfg_value(config, "sign_secret", "")
        self._secret = str(secret) if secret else secrets.token_urlsafe(48)
        self.token_ttl_seconds = int(
            token_ttl_seconds if token_ttl_seconds is not None else _cfg_value(config, "token_ttl_seconds", 300)
        )
        self.link_cache_ttl_seconds = int(
            link_cache_ttl_seconds
            if link_cache_ttl_seconds is not None
            else _cfg_value(config, "link_cache_ttl_seconds", 180)
        )
        self.cache_max_entries = max(
            1,
            int(
                cache_max_entries
                if cache_max_entries is not None
                else _cfg_value(config, "cache_max_entries", 4096)
            ),
        )
        self.user_agent = str(
            user_agent if user_agent is not None else _cfg_value(config, "user_agent", "")
        ).strip()
        self.route_prefix = "/" + str(route_prefix or DEFAULT_ROUTE_PREFIX).strip("/")
        self.registry = registry if registry is not None else provider_registry
        self.providers = providers if providers is not None else {}
        self.session_resolver = session_resolver
        self.account_validator = account_validator
        self._clock = clock or time.time
        self._monotonic = monotonic_clock or time.monotonic

        self._cache: "OrderedDict[tuple[Any, ...], _CacheEntry]" = OrderedDict()
        self._sessions: dict[tuple[str, str], AuthSession] = {}
        self._lock = threading.RLock()
        self._hits = 0
        self._misses = 0
        self._issued_count = 0

    # ------------------------------------------------------------------
    # 配置与密钥
    # ------------------------------------------------------------------
    @property
    def sign_secret(self) -> str:
        """返回签名密钥（仅供内部签名使用，接口输出必须脱敏）。"""
        return self._secret

    def set_sign_secret(self, secret: str) -> None:
        """更新签名密钥并清空已缓存直链。"""
        if not secret:
            raise ValueError("sign_secret must not be empty")
        with self._lock:
            self._secret = str(secret)
            self._cache.clear()

    def register_session(self, provider: str, account_id: str, session: AuthSession) -> None:
        """登记账号会话，供解析直链时复用。"""
        with self._lock:
            self._sessions[(str(provider), str(account_id))] = session

    def is_client_allowed(self, client_ip: Optional[str] = None) -> bool:
        """校验客户端 IP 是否在网关允许的 CIDR 范围内。"""
        return is_client_ip_allowed(client_ip, self.allowed_client_cidrs)

    def _now(self) -> float:
        """返回当前 Unix 秒时间戳。"""
        return float(self._clock())

    def _mono(self) -> float:
        """返回单调时钟时间戳，用于缓存过期判定。"""
        return float(self._monotonic())

    # ------------------------------------------------------------------
    # token 签发与验签
    # ------------------------------------------------------------------
    def _sign(self, encoded_payload: str, secret: Optional[str] = None) -> str:
        """使用 HMAC-SHA256 计算载荷签名并返回 base64url 文本。"""
        key = (secret if secret is not None else self._secret).encode("utf-8")
        digest = hmac.new(key, encoded_payload.encode("ascii"), hashlib.sha256).digest()
        return _b64url_encode(digest)

    def issue_token(
        self,
        provider: str,
        account_id: str,
        file_id: str,
        *,
        pickcode: Optional[str] = None,
        user_agent: Optional[str] = None,
        ttl_seconds: Optional[int] = None,
        expires_at: Optional[int] = None,
        nonce: Optional[str] = None,
        extra: Optional[dict[str, Any]] = None,
        stable: bool = False,
    ) -> str:
        """为指定资产签发 HMAC-SHA256 token。

        默认签发带 ``exp`` 的短时 token（兼容旧调用与调试接口）；
        ``stable=True`` 且未显式指定 TTL/过期时间时签发 v2 长期签名标识，
        不含短时 exp，但保留 HMAC 验签与通过轮换密钥/禁用账号撤销的能力。
        """
        now = self._now()
        use_stable = bool(stable) and ttl_seconds is None and expires_at is None
        payload: dict[str, Any] = {
            "v": _STABLE_TOKEN_VERSION if use_stable else _TOKEN_VERSION,
            "p": str(provider),
            "a": str(account_id),
            "f": str(file_id),
            "n": nonce or secrets.token_hex(8),
        }
        if not use_stable:
            ttl = self.token_ttl_seconds if ttl_seconds is None else ttl_seconds
            exp = int(expires_at) if expires_at is not None else int(now + int(ttl))
            payload["exp"] = exp
        if pickcode:
            payload["pc"] = str(pickcode)
        if not use_stable:
            ua_fp = _sha256_digest(user_agent)
            if ua_fp:
                payload["ua"] = ua_fp
        if extra:
            for key, value in extra.items():
                if key not in payload:
                    payload[key] = value
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
        encoded_payload = _b64url_encode(raw)
        signature = self._sign(encoded_payload)
        with self._lock:
            self._issued_count += 1
        return f"{encoded_payload}.{signature}"

    def build_strm_url(
        self,
        provider: str,
        account_id: str,
        file_id: str,
        pickcode: Optional[str] = None,
        user_agent: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        ttl_seconds: Optional[int] = None,
        expires_at: Optional[int] = None,
        extra: Optional[dict[str, Any]] = None,
        stable: bool = True,
    ) -> str:
        """生成可写入 ``.strm`` 文件的签名网关 URL。

        ``.strm`` 默认写入稳定的 v2 签名标识，跨重启/超过旧 300 秒 TTL 仍可播放；
        播放时再按实际播放器 UA 换取短时 CDN 地址。显式传入 TTL 时仍生成短时 token。
        """
        token = self.issue_token(
            provider,
            account_id,
            file_id,
            pickcode=pickcode,
            user_agent=user_agent,
            ttl_seconds=ttl_seconds,
            expires_at=expires_at,
            extra=extra,
            stable=stable,
        )
        prefix = self.route_prefix
        base = str(base_url if base_url is not None else self.public_base_url or "").strip()
        if base:
            return f"{base.rstrip('/')}{prefix}/{token}"
        return f"{prefix}/{token}"

    def _extract_token(self, token: str) -> str:
        """从裸 token 或完整 URL 中提取 token 文本。"""
        text = str(token or "").strip()
        if not text:
            return ""
        if "://" in text or text.startswith("/"):
            text = text.split("?", 1)[0].split("#", 1)[0].rstrip("/")
            text = text.rsplit("/", 1)[-1]
        return text

    def verify_signature(
        self,
        token: str,
        *,
        secret: Optional[str] = None,
        now: Optional[float] = None,
        check_expiry: bool = True,
    ) -> bool:
        """校验 token 的 HMAC 签名与有效期，使用常量时间比较防时序攻击。"""
        text = self._extract_token(token)
        if not text or "." not in text:
            return False
        parts = text.split(".")
        if len(parts) != 2:
            return False
        encoded_payload, signature = parts
        if not encoded_payload or not signature:
            return False
        expected = self._sign(encoded_payload, secret=secret)
        if not hmac.compare_digest(signature.encode("ascii", errors="ignore"), expected.encode("ascii")):
            return False
        payload = self._decode_payload(encoded_payload)
        if payload is None:
            return False
        exp = payload.get("exp")
        if exp is None:
            # v2 稳定签名标识无短时过期时间，仅在签名合法时长期有效
            return payload.get("v") == _STABLE_TOKEN_VERSION
        if not isinstance(exp, (int, float)) or isinstance(exp, bool):
            return False
        if check_expiry:
            current = self._now() if now is None else float(now)
            if exp <= current:
                return False
        return True

    def _decode_payload(self, encoded_payload: str) -> Optional[dict[str, Any]]:
        """解码 base64url 载荷，格式非法时返回 None。"""
        try:
            raw = _b64url_decode(encoded_payload)
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        return data

    def parse_token(
        self,
        token: str,
        *,
        verify: bool = True,
        secret: Optional[str] = None,
        now: Optional[float] = None,
        require_signature: Optional[bool] = None,
    ) -> Optional[dict[str, Any]]:
        """解析 token 载荷；``verify=True`` 时按签名的启用状态校验有效期与签名。"""
        text = self._extract_token(token)
        if not text:
            return None
        parts = text.split(".")
        if len(parts) not in (1, 2):
            return None
        if verify:
            enforced = self.sign_enabled if require_signature is None else bool(require_signature)
            if enforced:
                if len(parts) != 2 or not self.verify_signature(text, secret=secret, now=now):
                    return None
            else:
                probe = self._decode_payload(parts[0])
                if probe is None:
                    return None
                exp = probe.get("exp")
                if exp is None:
                    if probe.get("v") != _STABLE_TOKEN_VERSION:
                        return None
                else:
                    if not isinstance(exp, (int, float)) or isinstance(exp, bool):
                        return None
                    current = self._now() if now is None else float(now)
                    if exp <= current:
                        return None
        payload = self._decode_payload(parts[0])
        if payload is None:
            return None
        for key in ("p", "a", "f"):
            if not payload.get(key):
                return None
        return payload

    def token_payload(self, token: str, *, require_signature: Optional[bool] = None) -> Optional[dict[str, Any]]:
        """返回已验签的 token 载荷（无效返回 None）。"""
        return self.parse_token(token, verify=True, require_signature=require_signature)

    def is_managed_url(self, url: str) -> bool:
        """判断 URL 是否为 PanHub direct-link 网关地址。"""
        text = str(url or "").strip()
        if not text:
            return False
        return self.route_prefix in text or "/direct-link/" in text

    def token_is_stable(self, token: str) -> bool:
        """判断 token 是否为长期有效的 v2 稳定签名标识（不校验签名）。"""
        payload = self.parse_token(token, verify=False)
        if not isinstance(payload, dict):
            return False
        return payload.get("v") == _STABLE_TOKEN_VERSION and "exp" not in payload

    def token_is_expired(self, token: str, *, now: Optional[float] = None) -> bool:
        """判断 legacy token 是否已过期；稳定 token 恒为未过期。"""
        payload = self.parse_token(token, verify=False)
        if not isinstance(payload, dict):
            return False
        exp = payload.get("exp")
        if exp is None:
            return False
        current = self._now() if now is None else float(now)
        try:
            return float(exp) <= current
        except (TypeError, ValueError):
            return True

    def strm_url_needs_upgrade(self, url: str, *, now: Optional[float] = None) -> bool:
        """判断既有 STRM 内网关 URL 是否需要重写为当前稳定签名标识。

        旧 v1 短时 token（包括已过期）、无法解析或验签失败的托管 URL 均需重写；
        外部非 PanHub URL 返回 False，避免误改用户已有链接。
        """
        text = str(url or "").strip()
        if not text or not self.is_managed_url(text):
            return False
        token = self._extract_token(text)
        payload = self.parse_token(token, verify=False)
        if not isinstance(payload, dict):
            return True
        if payload.get("v") != _STABLE_TOKEN_VERSION or "exp" in payload:
            return True
        # 验签不通过（例如密钥轮换或内容被篡改）时应重写为当前密钥签名
        return not self.verify_signature(token, now=now)

    # ------------------------------------------------------------------
    # 解析直链
    # ------------------------------------------------------------------
    def _provider_id(self, provider: Any) -> str:
        """从驱动对象、类或字符串中提取 provider_id。"""
        if isinstance(provider, str):
            return provider
        if isinstance(provider, type):
            return str(getattr(provider, "provider_id", provider.__name__.lower()))
        return str(getattr(provider, "provider_id", provider.__class__.__name__.lower()))

    def _resolve_provider(self, provider: Any, provider_id: str, account_id: str) -> Any:
        """根据对象/注册表/注入映射解析驱动运行时实例。"""
        if provider is not None and not isinstance(provider, (str, type)):
            return provider
        if isinstance(provider, type):
            try:
                return provider(account_id=account_id)
            except TypeError:
                return provider()
        keys = (
            (provider_id, str(account_id)),
            f"{provider_id}:{account_id}",
            str(account_id),
            provider_id,
        )
        for key in keys:
            if key in self.providers:
                candidate = self.providers[key]
                if isinstance(candidate, type):
                    try:
                        return candidate(account_id=account_id)
                    except TypeError:
                        return candidate()
                return candidate
        registry = self.registry
        if registry is not None:
            for method in ("get_instance", "get_runtime"):
                fn = getattr(registry, method, None)
                if callable(fn):
                    try:
                        instance = fn(provider_id, str(account_id))
                    except Exception:
                        instance = None
                    if instance is not None:
                        return instance
            fn = getattr(registry, "get_cached_instance", None)
            if callable(fn):
                instance = fn(provider_id, str(account_id))
                if instance is not None:
                    return instance
        return None

    def _resolve_session(self, provider_obj: Any, provider_id: str, account_id: str) -> Optional[AuthSession]:
        """解析账号会话，优先使用外部 resolver，其次内存登记。

        账号必须存在于配置且处于启用状态（由 ``account_validator`` 或外部
        ``session_resolver`` 判定）；未知/已删除/已禁用账号绝不回退空会话。
        """
        if callable(self.account_validator):
            try:
                allowed = bool(self.account_validator(provider_id, str(account_id)))
            except Exception:
                allowed = False
            if not allowed:
                return None
        if callable(self.session_resolver):
            try:
                session = self.session_resolver(provider_id, str(account_id))
            except TypeError:
                try:
                    session = self.session_resolver(provider_obj, str(account_id))
                except Exception:
                    session = None
            except Exception:
                session = None
            if session is None:
                return None
            if not bool(getattr(session, "authenticated", True)):
                return None
            return session
        with self._lock:
            session = self._sessions.get((provider_id, str(account_id)))
        if session is not None:
            if not bool(getattr(session, "authenticated", True)):
                return None
            return session
        for attr in ("session", "auth_session", "_session"):
            candidate = getattr(provider_obj, attr, None)
            if isinstance(candidate, AuthSession):
                return candidate
        if callable(self.account_validator):
            # 已通过账号有效性校验且无外部会话注入：兼容无状态/假驱动
            return AuthSession(provider=provider_id, account_id=str(account_id), authenticated=True)
        # 未提供账号配置校验器（纯内存假驱动场景）：维持兼容回退
        return AuthSession(provider=provider_id, account_id=str(account_id), authenticated=True)

    def _cache_key(
        self,
        provider_id: str,
        account_id: str,
        file_id: str,
        pickcode: Optional[str],
        user_agent: Optional[str],
    ) -> tuple[Any, ...]:
        """构造区分账号、文件、提取码与 UA 摘要的缓存键。"""
        return (
            provider_id,
            str(account_id),
            str(file_id),
            str(pickcode or ""),
            _sha256_digest(user_agent),
        )

    def _get_cached(self, key: tuple[Any, ...]) -> Optional[DirectLink]:
        """读取未过期缓存条目并维护 LRU 顺序。"""
        if self.link_cache_ttl_seconds <= 0:
            return None
        now = self._mono()
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                self._misses += 1
                return None
            if entry.expires_at <= now:
                self._cache.pop(key, None)
                self._misses += 1
                return None
            self._cache.move_to_end(key)
            self._hits += 1
            return entry.link

    def _put_cached(self, key: tuple[Any, ...], link: DirectLink) -> None:
        """写入直链缓存并在超限时淘汰最旧条目。"""
        if self.link_cache_ttl_seconds <= 0:
            return
        now = self._mono()
        with self._lock:
            self._cache[key] = _CacheEntry(
                link=link,
                expires_at=now + self.link_cache_ttl_seconds,
                created_at=now,
            )
            self._cache.move_to_end(key)
            while len(self._cache) > self.cache_max_entries:
                self._cache.popitem(last=False)

    @staticmethod
    def _coerce_direct_link(result: Any, user_agent: Optional[str]) -> DirectLink:
        """将驱动返回值统一转换为 DirectLink 对象。"""
        if isinstance(result, DirectLink):
            if user_agent and not result.user_agent:
                result.user_agent = user_agent
            return result
        if isinstance(result, str):
            return DirectLink(url=result, user_agent=user_agent)
        if isinstance(result, dict):
            return DirectLink(
                url=str(result.get("url") or result.get("direct_url") or ""),
                expires_at=result.get("expires_at"),
                user_agent=result.get("user_agent") or user_agent,
                headers=dict(result.get("headers") or {}),
                cookies=dict(result.get("cookies") or {}),
                requires_proxy=bool(result.get("requires_proxy", False)),
            )
        raise ProviderError("驱动返回了无效的直链结果")

    def resolve_direct_link(
        self,
        provider: Any,
        account_id: str,
        file_id: str,
        pickcode: Optional[str] = None,
        user_agent: Optional[str] = None,
        *,
        client_ip: Optional[str] = None,
    ) -> DirectLink:
        """解析并返回 302 直链，命中短期缓存时直接复用。"""
        if not self.enabled:
            raise ProviderError("302 直链网关已关闭")
        if not self.is_client_allowed(client_ip):
            raise ProviderError("客户端 IP 不在网关允许的 CIDR 范围内")
        provider_id = self._provider_id(provider)
        effective_ua = user_agent if user_agent else (self.user_agent or None)
        key = self._cache_key(provider_id, account_id, file_id, pickcode, effective_ua)
        cached = self._get_cached(key)
        if cached is not None:
            return cached
        provider_obj = self._resolve_provider(provider, provider_id, account_id)
        if provider_obj is None:
            raise ProviderError(f"provider runtime not available: {provider_id}/{account_id}")
        session = self._resolve_session(provider_obj, provider_id, account_id)
        if session is None:
            raise ProviderError(f"账号不存在、已禁用或会话不可用: {provider_id}/{account_id}")
        cloud_file = CloudFile(
            provider=provider_id,
            file_id=str(file_id),
            parent_id=None,
            name=str(file_id),
            is_dir=False,
            pickcode=pickcode,
        )
        try:
            raw = provider_obj.get_direct_link(session, cloud_file, user_agent=effective_ua)
        except TypeError:
            try:
                raw = provider_obj.get_direct_link(cloud_file, user_agent=effective_ua)
            except TypeError:
                raw = provider_obj.get_direct_link(session, cloud_file)
        link = self._coerce_direct_link(raw, effective_ua)
        if not link.url:
            raise ProviderError("驱动返回的直链为空")
        self._put_cached(key, link)
        return link

    def link_requires_proxy(self, link: Any) -> bool:
        """对外暴露是否必须服务端流式代理的判断。"""
        return link_requires_stream_proxy(link)

    def open_stream(
        self,
        link: Any,
        *,
        method: str = "GET",
        range_header: Optional[str] = None,
        request_headers: Optional[dict[str, str]] = None,
        timeout: float = 60.0,
        client: Any = None,
    ) -> UpstreamStream:
        """以服务端流式代理拉取上游直链内容。"""
        return open_upstream_stream(
            link,
            method=method,
            range_header=range_header,
            request_headers=request_headers,
            timeout=timeout,
            client=client,
        )

    # ------------------------------------------------------------------
    # 缓存管理 / 状态
    # ------------------------------------------------------------------
    def clear_cache(self) -> int:
        """清空全部直链缓存并返回清理条目数。"""
        with self._lock:
            count = len(self._cache)
            self._cache.clear()
            return count

    def cleanup_cache(self, now: Optional[float] = None) -> int:
        """清理过期缓存条目并返回清理数量。"""
        current = self._mono() if now is None else float(now)
        with self._lock:
            expired = [k for k, v in self._cache.items() if v.expires_at <= current]
            for key in expired:
                self._cache.pop(key, None)
            return len(expired)

    clean_expired = cleanup_cache

    def cache_stats(self) -> dict[str, Any]:
        """返回缓存命中统计，不包含签名密钥明文。"""
        with self._lock:
            total = self._hits + self._misses
            return {
                "entries": len(self._cache),
                "max_entries": self.cache_max_entries,
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": round(self._hits / total, 4) if total else 0.0,
                "cache_ttl_seconds": self.link_cache_ttl_seconds,
            }

    def get_cache_stats(self) -> dict[str, Any]:
        """兼容别名：返回缓存统计。"""
        return self.cache_stats()

    def status(self) -> dict[str, Any]:
        """返回网关脱敏状态摘要。"""
        stats = self.cache_stats()
        with self._lock:
            issued = self._issued_count
        return {
            "enabled": self.enabled,
            "sign_enabled": self.sign_enabled,
            "allowed_client_cidrs": list(self.allowed_client_cidrs),
            "public_base_url": self.public_base_url,
            "token_ttl_seconds": self.token_ttl_seconds,
            "issued_count": issued,
            "cache": stats,
            "cache_entries": stats["entries"],
            "cache_hits": stats["hits"],
            "cache_misses": stats["misses"],
            "hit_rate": stats["hit_rate"],
            "sign_secret_configured": bool(self._secret),
        }

    get_status = status


__all__ = [
    "DirectLinkGateway",
    "DEFAULT_ROUTE_PREFIX",
    "UpstreamStream",
    "build_upstream_headers",
    "is_client_ip_allowed",
    "link_requires_stream_proxy",
    "open_upstream_stream",
]
