# SPDX-License-Identifier: GPL-3.0-or-later
"""115 网盘 Cookie 导入校验与扫码登录会话管理。

扫码登录采用纯 HTTP 协议直接对接 115 官方接口（不依赖 ``p115client``）：
- 获取 token：``GET https://qrcodeapi.115.com/api/1.0/web/1.0/token``
- 轮询状态：``GET https://qrcodeapi.115.com/get/status/?uid=&time=&sign=``
- 确认换 Cookie：``POST https://passportapi.115.com/app/1.0/{client_type}/1.0/login/qrcode``

可注入 ``http_client``（提供 ``get``/``post``/``request``）或 ``transport`` 供单测
Mock；也保留旧版 ``client.call`` 注入兼容与显式 ``offline=True`` 本地状态机模式。
"""
from __future__ import annotations

import base64
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional
from urllib.parse import urlencode

try:
    from ...core.models import AuthCredential, AuthSession, QRCodeSession, mask_credential
    from ...core.provider import ProviderAuthError, ProviderError
except ImportError:  # pragma: no cover
    from core.models import AuthCredential, AuthSession, QRCodeSession, mask_credential
    from core.provider import ProviderAuthError, ProviderError

PROVIDER_ID = "p115"
REQUIRED_COOKIE_FIELDS = ("UID", "CID", "SEID")
TERMINAL_STATUSES = {"confirmed", "expired", "canceled", "failed"}
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"pending", "scanned", "confirmed", "expired", "canceled", "failed"},
    "scanned": {"scanned", "confirmed", "expired", "canceled", "failed"},
    "confirmed": {"confirmed"},
    "expired": {"expired"},
    "canceled": {"canceled"},
    "failed": {"failed"},
}

# 契约定义的全部终端类型（默认 alipaymini，不互踢）
QR_CLIENT_TYPES: dict[str, str] = {
    "alipaymini": "支付宝小程序",
    "wechatmini": "微信小程序",
    "115android": "115 安卓端",
    "115ios": "115 iOS 端",
    "115ipad": "115 iPad 端",
    "web": "网页端",
    "tv": "TV 端",
    "os_windows": "Windows 客户端",
    "os_mac": "macOS 客户端",
    "os_linux": "Linux 客户端",
    "harmony": "鸿蒙端",
}
DEFAULT_CLIENT_TYPE = "alipaymini"
QR_TOKEN_URL = "https://qrcodeapi.115.com/api/1.0/web/1.0/token"
QR_STATUS_URL = "https://qrcodeapi.115.com/get/status/"
QR_LOGIN_URL_TEMPLATE = "https://passportapi.115.com/app/1.0/{client_type}/1.0/login/qrcode"
QR_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
QR_BROWSER_HEADERS = {
    "User-Agent": QR_BROWSER_UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://115.com/",
}


class P115QRLoginError(RuntimeError):
    """115 扫码协议错误。"""


def normalize_client_type(value: Any) -> str:
    """规范化终端类型；非法/空值统一回退 ``alipaymini``。"""
    text = str(value or "").strip().lower()
    return text if text in QR_CLIENT_TYPES else DEFAULT_CLIENT_TYPE


def parse_cookie_fields(cookie: Optional[str]) -> dict[str, str]:
    """将 Cookie 字符串解析为字段字典（按 ; 分隔，键保持原样并去除空白）。"""
    fields: dict[str, str] = {}
    if not cookie:
        return fields
    for part in str(cookie).split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key:
            fields[key] = value
    return fields


def _find_field(fields: dict[str, str], name: str) -> Optional[str]:
    if name in fields:
        return fields[name]
    for key, value in fields.items():
        if key.upper() == name.upper():
            return value
    return None


def normalize_cookie_fields(cookie: Optional[str]) -> dict[str, str]:
    """返回大写键名的关键字段字典（UID/CID/SEID 等）。"""
    raw = parse_cookie_fields(cookie)
    normalized: dict[str, str] = {}
    for key in ("UID", "CID", "SEID", "KID", "UUID"):
        value = _find_field(raw, key)
        if value:
            normalized[key] = value
    return normalized


def validate_cookie(cookie: Optional[str]) -> tuple[bool, dict[str, str], str]:
    """校验 Cookie 必要字段，返回 (是否有效, 字段, 可读错误信息)。"""
    fields = normalize_cookie_fields(cookie)
    if not cookie or not str(cookie).strip():
        return False, fields, "Cookie 为空"
    missing = [name for name in REQUIRED_COOKIE_FIELDS if not fields.get(name)]
    if missing:
        return False, fields, f"Cookie 缺少必要字段: {', '.join(missing)}"
    return True, fields, ""


def mask_cookie(cookie: Optional[str]) -> str:
    """脱敏展示 Cookie（绝不返回完整原文）。"""
    if not cookie:
        return ""
    fields = normalize_cookie_fields(cookie)
    parts = []
    for key in ("UID", "CID", "SEID"):
        if fields.get(key):
            parts.append(f"{key}={mask_credential(fields[key])}")
    masked = "; ".join(parts) if parts else mask_credential(cookie)
    return masked


def build_cookie(uid: str, cid: str, seid: str, **extra: str) -> str:
    """根据字段构造 Cookie 字符串。"""
    fields = {"UID": uid, "CID": cid, "SEID": seid}
    for key, value in extra.items():
        if value:
            fields[key.upper()] = str(value)
    return "; ".join(f"{k}={v}" for k, v in fields.items())


def validate_cookie_credential(credential: AuthCredential) -> AuthSession:
    """校验 AuthCredential 并返回 AuthSession（不发起网络请求）。"""
    ok, fields, error = validate_cookie(credential.cookie)
    if not ok:
        return AuthSession(
            provider=credential.provider or PROVIDER_ID,
            account_id=credential.account_id,
            authenticated=False,
            user_id=fields.get("UID"),
            credential=None,
        )
    return AuthSession(
        provider=credential.provider or PROVIDER_ID,
        account_id=credential.account_id,
        authenticated=True,
        user_id=fields.get("UID"),
        credential=credential,
    )


def _generate_qr_png_data_url(content: str) -> str:
    """本机恰好安装 ``qrcode`` 时生成 PNG data-url，否则返回空串。"""
    if not content:
        return ""
    try:  # pragma: no cover - 取决于运行环境是否安装 qrcode
        import io

        import qrcode  # type: ignore

        qr = qrcode.QRCode(border=4, box_size=8)
        qr.add_data(content)
        qr.make(fit=True)
        image = qr.make_image(fill_color="black", back_color="white")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        return f"data:image/png;base64,{encoded}"
    except Exception:
        return ""


def _response_json(resp: Any) -> dict[str, Any]:
    if isinstance(resp, dict):
        return resp
    if isinstance(resp, (bytes, bytearray)):
        try:
            data = json.loads(bytes(resp).decode("utf-8", errors="replace"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    if isinstance(resp, str):
        try:
            data = json.loads(resp)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    status = int(getattr(resp, "status_code", 0) or 0)
    json_fn = getattr(resp, "json", None)
    data: Any = None
    if callable(json_fn):
        try:
            data = json_fn()
        except Exception:
            data = None
    if not isinstance(data, dict):
        text = getattr(resp, "text", None)
        if text:
            try:
                data = json.loads(text)
            except Exception:
                data = {}
    if status and status >= 400:
        message = ""
        if isinstance(data, dict):
            message = str(data.get("message") or data.get("error") or "")
        raise P115QRLoginError(f"115 接口返回 HTTP {status}: {message or '请求失败'}")
    return data if isinstance(data, dict) else {}


def _is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return True
    try:
        import httpx  # type: ignore

        if isinstance(exc, httpx.TimeoutException):
            return True
    except Exception:
        pass
    return False


@dataclass
class _QRRecord:
    session: QRCodeSession
    uid: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)


class P115QRLoginManager:
    """115 扫码登录会话管理器。

    默认通过纯 HTTP 调用 115 官方扫码接口；测试可注入 ``http_client`` 或
    ``transport``；``client`` 保留旧版 ``client.call`` 兼容；``offline=True``
    使用本地状态机（不发起网络请求）。
    """

    def __init__(
        self,
        client: Optional[Any] = None,
        *,
        http_client: Optional[Any] = None,
        transport: Optional[Any] = None,
        offline: bool = False,
        provider: str = PROVIDER_ID,
        ttl_seconds: int = 300,
        cleanup_grace_seconds: int = 300,
        clock: Callable[[], float] = time.time,
        session_id_factory: Optional[Callable[[], str]] = None,
        status_timeout: float = 5.0,
        request_timeout: float = 8.0,
    ) -> None:
        self._client = client
        self._http = http_client if http_client is not None else transport
        self._offline = bool(offline)
        self.provider = provider
        self.ttl_seconds = int(ttl_seconds)
        self.cleanup_grace_seconds = int(cleanup_grace_seconds)
        self._clock = clock
        self._session_id_factory = session_id_factory or (lambda: uuid.uuid4().hex)
        self._sessions: dict[str, _QRRecord] = {}
        self._lock = threading.RLock()
        self.status_timeout = float(status_timeout or 5.0)
        self.request_timeout = float(request_timeout or 8.0)

    def _now(self) -> float:
        return float(self._clock())

    # ------------------------------------------------------------------
    # 传输层
    # ------------------------------------------------------------------
    def _call_qr(self, endpoint: str, **kwargs: Any) -> dict[str, Any]:
        """旧版 ``client.call`` 兼容路径。"""
        client = self._client
        if client is None:
            return {}
        try:
            result = client.call(endpoint, base_url="https://qrcodeapi.115.com", **kwargs)
        except TypeError:
            result = client.call(endpoint, **kwargs)
        return result if isinstance(result, dict) else {"state": True, "data": result}

    def _http_request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> dict[str, Any]:
        """发起纯 HTTP 请求并返回 JSON dict。"""
        method_upper = str(method or "GET").upper()
        timeout_value = float(timeout if timeout is not None else self.request_timeout)
        merged_headers = dict(QR_BROWSER_HEADERS)
        if headers:
            merged_headers.update({str(k): str(v) for k, v in headers.items()})
        client = self._http
        if client is not None:
            resp: Any = None
            if hasattr(client, "request"):
                try:
                    resp = client.request(
                        method_upper, url, params=params, data=data,
                        headers=merged_headers, timeout=timeout_value,
                        follow_redirects=False,
                    )
                except TypeError:
                    resp = client.request(
                        method_upper, url, params=params, data=data,
                        headers=merged_headers, timeout=timeout_value,
                    )
            elif method_upper == "GET" and hasattr(client, "get"):
                try:
                    resp = client.get(url, params=params, headers=merged_headers, timeout=timeout_value)
                except TypeError:
                    resp = client.get(url, params=params, headers=merged_headers)
            elif hasattr(client, "post"):
                try:
                    resp = client.post(url, data=data, params=params, headers=merged_headers, timeout=timeout_value)
                except TypeError:
                    resp = client.post(url, data=data, params=params, headers=merged_headers)
            elif callable(client):
                resp = client(method_upper, url, params=params, data=data, headers=merged_headers, timeout=timeout_value)
            else:
                raise P115QRLoginError("注入的 http_client 不支持请求方法")
            return _response_json(resp)
        try:
            import httpx  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise P115QRLoginError(f"httpx 不可用且未注入 http_client: {exc}") from exc
        with httpx.Client(follow_redirects=False, timeout=timeout_value) as http:
            resp = http.request(
                method_upper, url, params=params, data=data, headers=merged_headers,
            )
            return _response_json(resp)

    # ------------------------------------------------------------------
    # 生成
    # ------------------------------------------------------------------
    def generate_qr(
        self,
        *,
        account_id: str = "",
        ttl_seconds: Optional[int] = None,
        qr_content: Optional[str] = None,
        client_type: Optional[str] = None,
    ) -> QRCodeSession:
        ttl = int(ttl_seconds if ttl_seconds is not None else self.ttl_seconds)
        now = self._now()
        session_id = self._session_id_factory()
        effective_client_type = normalize_client_type(client_type)
        uid = ""
        qr = qr_content
        image_b64: Optional[str] = ""
        message: Optional[str] = None
        token_time = ""
        sign = ""

        if qr is None and self._client is not None:
            # 旧版注入 client.call 兼容路径
            try:
                payload = self._call_qr("api/1.0/web/1.0/qrcode/token")
                data = payload.get("data") if isinstance(payload.get("data"), (dict, list)) else payload
                if isinstance(data, dict):
                    uid = str(data.get("uid") or data.get("qrcode_id") or "")
                    if data.get("time"):
                        try:
                            ttl = int(data["time"])
                        except (TypeError, ValueError):
                            pass
                    token_time = str(data.get("time") or "")
                    sign = str(data.get("sign") or "")
                    qr = data.get("qrcode") or data.get("url") or data.get("qr_content")
                    image_b64 = data.get("qr_image_base64") or data.get("image")
                if not uid:
                    uid = session_id
                if not qr:
                    qr = f"https://115.com/scan/dg-{uid}"
                if payload.get("state") is False:
                    message = str(payload.get("message") or "生成二维码失败")
            except Exception as exc:
                message = f"生成二维码请求失败，已使用本地会话: {exc}"
        elif qr is None and not self._offline:
            # 纯 HTTP 正式路径
            payload = self._http_request("GET", QR_TOKEN_URL, timeout=self.request_timeout)
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            uid = str(data.get("uid") or "").strip()
            token_time = str(data.get("time") or "").strip()
            sign = str(data.get("sign") or "").strip()
            if not uid:
                state_msg = str(payload.get("message") or payload.get("error") or "未返回 uid")
                raise P115QRLoginError(f"获取 115 扫码 token 失败: {state_msg}")
            qr = str(data.get("qrcode") or "").strip() or f"https://115.com/scan/dg-{uid}"
            image_b64 = str(data.get("qr_image_base64") or "")
            if not image_b64:
                image_b64 = _generate_qr_png_data_url(qr)
        if not uid:
            uid = session_id
        if not qr:
            qr = f"https://115.com/scan?uid={uid}&session={session_id}"
        if image_b64 is None:
            image_b64 = ""
        if message is None and qr.startswith("https://115.com/scan"):
            message = "请使用 115 App 扫描二维码"
        expires_at = int(now) + max(1, ttl)
        session = QRCodeSession(
            session_id=session_id,
            provider=self.provider,
            status="pending",
            qr_content=qr,
            qr_image_base64=image_b64,
            expires_at=expires_at,
            credential=None,
            message=message,
        )
        with self._lock:
            self._sessions[session_id] = _QRRecord(
                session=session,
                uid=uid,
                created_at=now,
                updated_at=now,
                extra={
                    "account_id": account_id,
                    "uid": uid,
                    "time": token_time,
                    "token_time": token_time,
                    "sign": sign,
                    "client_type": effective_client_type,
                    "qr_content": qr,
                    "status": "waiting",
                },
            )
        return session

    def session_meta(self, session_id: str) -> dict[str, Any]:
        """返回会话元信息（uid/time/sign/client_type/account_id 等）。"""
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None:
                return {}
            data = dict(record.extra or {})
            data.setdefault("uid", record.uid)
            return data

    # ------------------------------------------------------------------
    # 状态推进（本地状态机）
    # ------------------------------------------------------------------
    def _transition(self, session_id: str, status: str, *, message: Optional[str] = None, credential: Optional[AuthCredential] = None) -> QRCodeSession:
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None:
                return QRCodeSession(
                    session_id=session_id,
                    provider=self.provider,
                    status="failed",
                    qr_content="",
                    expires_at=0,
                    message="扫码会话不存在或已过期",
                )
            current = record.session.status
            if status not in ALLOWED_TRANSITIONS.get(current, set()):
                raise ValueError(f"invalid QR status transition: {current} -> {status}")
            record.session.status = status  # type: ignore[assignment]
            if message is not None:
                record.session.message = message
            if credential is not None:
                record.session.credential = credential
            record.updated_at = self._now()
            record.extra["status"] = status
            return record.session

    def mark_scanned(self, session_id: str) -> QRCodeSession:
        return self._transition(session_id, "scanned", message="已扫码，请在 115 App 上点击确认登录")

    def confirm(self, session_id: str, cookie: str, *, account_id: str = "") -> QRCodeSession:
        ok, fields, error = validate_cookie(cookie)
        if not ok:
            return self._transition(session_id, "failed", message=f"登录确认但 Cookie 无效: {error}")
        account = account_id
        if not account:
            with self._lock:
                existing = self._sessions.get(session_id)
                account = existing.extra.get("account_id", "") if existing else ""
        credential = AuthCredential(
            provider=self.provider,
            account_id=str(account or fields.get("UID", "")),
            cookie=cookie,
            extra={"uid": fields.get("UID"), "cid": fields.get("CID")},
        )
        return self._transition(session_id, "confirmed", message="登录成功", credential=credential)

    def cancel(self, session_id: str, message: str = "用户已取消") -> QRCodeSession:
        return self._transition(session_id, "canceled", message=message)

    def fail(self, session_id: str, message: str = "扫码登录失败") -> QRCodeSession:
        return self._transition(session_id, "failed", message=message)

    def expire(self, session_id: str) -> QRCodeSession:
        return self._transition(session_id, "expired", message="二维码已过期")

    # ------------------------------------------------------------------
    # 确认后换取 Cookie
    # ------------------------------------------------------------------
    def _extract_login_cookie(self, payload: dict[str, Any]) -> str:
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        cookie_raw = data.get("cookie")
        fields: dict[str, str] = {}
        if isinstance(cookie_raw, dict):
            for key, value in cookie_raw.items():
                if key is None or value is None:
                    continue
                fields[str(key).strip().upper()] = str(value).strip()
        elif isinstance(cookie_raw, str):
            fields = normalize_cookie_fields(cookie_raw)
        missing = [name for name in REQUIRED_COOKIE_FIELDS if not fields.get(name)]
        if missing:
            message = str(payload.get("message") or data.get("message") or "")
            raise P115QRLoginError(
                f"115 登录确认未返回完整 Cookie，缺少字段: {', '.join(missing)}"
                + (f"（{message}）" if message else "")
            )
        return build_cookie(
            fields["UID"], fields["CID"], fields["SEID"],
            KID=fields.get("KID", ""),
        )

    def _exchange_login_cookie(self, uid: str, client_type: str) -> str:
        url = QR_LOGIN_URL_TEMPLATE.format(client_type=client_type)
        payload = self._http_request(
            "POST",
            url,
            data={"account": uid, "app": client_type},
            headers={**QR_BROWSER_HEADERS, "Content-Type": "application/x-www-form-urlencoded"},
            timeout=self.request_timeout,
        )
        return self._extract_login_cookie(payload)

    # ------------------------------------------------------------------
    # 轮询
    # ------------------------------------------------------------------
    def poll_qr(self, session_id: str, *, account_id: str = "") -> QRCodeSession:
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None:
                return QRCodeSession(
                    session_id=session_id,
                    provider=self.provider,
                    status="failed",
                    qr_content="",
                    expires_at=0,
                    message="扫码会话不存在",
                )
            now = self._now()
            if record.session.status not in TERMINAL_STATUSES and now >= record.session.expires_at:
                record.session.status = "expired"
                record.session.message = "二维码已过期"
                record.updated_at = now
                record.extra["status"] = "expired"
                return record.session
            if record.session.status in TERMINAL_STATUSES:
                return record.session
            if self._client is None and (self._offline or self._http is None):
                # 未注入传输且离线：保持本地等待态
                if self._offline:
                    return record.session
            uid = record.uid
            meta = dict(record.extra or {})
            current_status = record.session.status

        if self._client is not None:
            return self._poll_legacy(session_id, record, uid, account_id=account_id)

        token_time = str(meta.get("time") or meta.get("token_time") or "")
        sign = str(meta.get("sign") or "")
        client_type = normalize_client_type(meta.get("client_type"))
        if not uid or not sign:
            return self.poll_local_refresh(session_id)
        try:
            payload = self._http_request(
                "GET",
                QR_STATUS_URL,
                params={"uid": uid, "time": token_time, "sign": sign},
                timeout=self.status_timeout,
            )
        except Exception as exc:
            if _is_timeout_error(exc):
                # 115 status 接口为长轮询，短超时视为仍在等待
                return self.poll_local_refresh(session_id)
            return self._transition(session_id, "failed", message=f"轮询扫码状态失败: {exc}")

        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        if not data:
            return self.poll_local_refresh(session_id)
        raw_status = data.get("status", payload.get("status", 0))
        try:
            status_code = int(raw_status if raw_status is not None else 0)
        except (TypeError, ValueError):
            status_code = 0
        message = str(data.get("message") or payload.get("message") or "")

        if status_code == 0:
            return self.poll_local_refresh(session_id)
        if status_code == 1:
            if current_status == "pending":
                return self._transition(
                    session_id, "scanned",
                    message=message or "已扫码，请在 115 App 上点击确认登录",
                )
            return self.poll_local_refresh(session_id)
        if status_code == 2:
            try:
                cookie = self._exchange_login_cookie(uid, client_type)
            except Exception as exc:
                if _is_timeout_error(exc):
                    return self.poll_local_refresh(session_id)
                return self._transition(session_id, "failed", message=f"确认登录失败: {exc}")
            ok, _fields_map, error = validate_cookie(cookie)
            if not ok:
                return self._transition(session_id, "failed", message=f"登录已确认但未返回有效 Cookie: {error}")
            target_account = account_id or str(meta.get("account_id") or "")
            return self.confirm(session_id, cookie, account_id=target_account)
        if status_code == -1:
            return self._transition(session_id, "expired", message=message or "二维码已过期")
        if status_code == -2:
            return self._transition(session_id, "canceled", message=message or "用户已取消")
        return self._transition(session_id, "failed", message=message or f"未知扫码状态: {status_code}")

    def _poll_legacy(self, session_id: str, record: _QRRecord, uid: str, *, account_id: str = "") -> QRCodeSession:
        """旧版 ``client.call`` 注入的轮询协议兼容。"""
        try:
            payload = self._call_qr(
                "api/1.0/web/1.0/qrcode/status",
                params={"uid": uid, "time": int(time.time() * 1000)},
            )
        except Exception as exc:
            return self._transition(session_id, "failed", message=f"轮询扫码状态失败: {exc}")
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        raw_status = data.get("status", payload.get("status", 0))
        try:
            status_code = int(raw_status)
        except (TypeError, ValueError):
            status_code = 0
        message = str(data.get("message") or payload.get("message") or "")
        if status_code == 0:
            return self.poll_local_refresh(session_id)
        if status_code == 1:
            if record.session.status == "pending":
                return self._transition(session_id, "scanned", message=message or "已扫码，请确认")
            return record.session
        if status_code == 2:
            cookie = data.get("cookie") or payload.get("cookie") or ""
            if not cookie:
                uid_val = data.get("uid")
                cid = data.get("cid")
                seid = data.get("seid")
                if uid_val and cid and seid:
                    cookie = build_cookie(str(uid_val), str(cid), str(seid))
            if not cookie:
                return self._transition(session_id, "failed", message="登录已确认但未返回有效 Cookie")
            return self.confirm(session_id, cookie, account_id=account_id or record.extra.get("account_id", ""))
        if status_code == -1:
            return self._transition(session_id, "expired", message=message or "二维码已过期")
        if status_code == -2:
            return self._transition(session_id, "canceled", message=message or "用户已取消")
        return self._transition(session_id, "failed", message=message or f"未知扫码状态: {status_code}")

    def poll_local_refresh(self, session_id: str) -> QRCodeSession:
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None:
                return QRCodeSession(
                    session_id=session_id,
                    provider=self.provider,
                    status="failed",
                    qr_content="",
                    expires_at=0,
                    message="扫码会话不存在",
                )
            return record.session

    # ---- 查询与清理 ----
    def get_session(self, session_id: str) -> Optional[QRCodeSession]:
        with self._lock:
            record = self._sessions.get(session_id)
            return record.session if record else None

    def store_session(self, session: QRCodeSession, *, uid: str = "", account_id: str = "") -> QRCodeSession:
        """直接注入会话（测试或上层状态同步用）。"""
        now = self._now()
        with self._lock:
            self._sessions[session.session_id] = _QRRecord(
                session=session,
                uid=uid or session.session_id,
                created_at=now,
                updated_at=now,
                extra={"account_id": account_id},
            )
        return session

    def cleanup_expired(self, *, now: Optional[float] = None) -> int:
        """清理超过 TTL 且超出宽限期的终态会话，返回清理数量。"""
        ts = float(now) if now is not None else self._now()
        removed = 0
        with self._lock:
            for sid in list(self._sessions):
                record = self._sessions[sid]
                expired = record.session.status == "expired" or (
                    record.session.status in TERMINAL_STATUSES and ts >= record.session.expires_at
                )
                if record.session.status not in TERMINAL_STATUSES and ts >= record.session.expires_at:
                    record.session.status = "expired"
                    record.session.message = "二维码已过期"
                    record.updated_at = ts
                    record.extra["status"] = "expired"
                    expired = True
                if expired and ts >= record.session.expires_at + self.cleanup_grace_seconds:
                    self._sessions.pop(sid, None)
                    removed += 1
        return removed

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for r in self._sessions.values() if r.session.status not in TERMINAL_STATUSES)

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()


# 兼容别名
P115AuthManager = P115QRLoginManager
__all__ = [
    "P115AuthManager",
    "P115QRLoginError",
    "P115QRLoginManager",
    "QR_CLIENT_TYPES",
    "DEFAULT_CLIENT_TYPE",
    "normalize_client_type",
    "validate_cookie",
    "mask_cookie",
    "parse_cookie_fields",
    "normalize_cookie_fields",
    "validate_cookie_credential",
    "build_cookie",
]
