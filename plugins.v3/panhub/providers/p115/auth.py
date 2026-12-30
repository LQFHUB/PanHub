# SPDX-License-Identifier: GPL-3.0-or-later
"""115 网盘 Cookie 导入校验与扫码登录会话管理。"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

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


@dataclass
class _QRRecord:
    session: QRCodeSession
    uid: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)


class P115QRLoginManager:
    """115 扫码登录会话管理器。

    状态机：``pending -> scanned -> confirmed``，任意非终态可转为
    ``expired / canceled / failed``；终态不可回退。会话超过 TTL 后自动过期清理。
    """

    def __init__(
        self,
        client: Optional[Any] = None,
        *,
        provider: str = PROVIDER_ID,
        ttl_seconds: int = 180,
        cleanup_grace_seconds: int = 300,
        clock: Callable[[], float] = time.time,
        session_id_factory: Optional[Callable[[], str]] = None,
    ) -> None:
        self._client = client
        self.provider = provider
        self.ttl_seconds = int(ttl_seconds)
        self.cleanup_grace_seconds = int(cleanup_grace_seconds)
        self._clock = clock
        self._session_id_factory = session_id_factory or (lambda: uuid.uuid4().hex)
        self._sessions: dict[str, _QRRecord] = {}
        self._lock = threading.RLock()

    def _now(self) -> float:
        return float(self._clock())

    def _call_qr(self, endpoint: str, **kwargs: Any) -> dict[str, Any]:
        client = self._client
        if client is None:
            return {}
        try:
            result = client.call(endpoint, base_url="https://qrcodeapi.115.com", **kwargs)
        except TypeError:
            result = client.call(endpoint, **kwargs)
        return result if isinstance(result, dict) else {"state": True, "data": result}

    # ---- 生成 ----
    def generate_qr(self, *, account_id: str = "", ttl_seconds: Optional[int] = None, qr_content: Optional[str] = None) -> QRCodeSession:
        ttl = int(ttl_seconds if ttl_seconds is not None else self.ttl_seconds)
        now = self._now()
        session_id = self._session_id_factory()
        uid = ""
        qr = qr_content
        image_b64: Optional[str] = None
        message: Optional[str] = None
        if qr is None and self._client is not None:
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
                    qr = data.get("qrcode") or data.get("url") or data.get("qr_content")
                    image_b64 = data.get("qr_image_base64") or data.get("image")
                if not uid:
                    uid = session_id
                if not qr:
                    qr = f"https://115.com/scan?uid={uid}"
                if payload.get("state") is False:
                    message = str(payload.get("message") or "生成二维码失败")
            except Exception as exc:
                message = f"生成二维码请求失败，已使用本地会话: {exc}"
        if not uid:
            uid = session_id
        if not qr:
            qr = f"https://115.com/scan?uid={uid}&session={session_id}"
        session = QRCodeSession(
            session_id=session_id,
            provider=self.provider,
            status="pending",
            qr_content=qr,
            qr_image_base64=image_b64,
            expires_at=int(now) + max(1, ttl),
            credential=None,
            message=message,
        )
        with self._lock:
            self._sessions[session_id] = _QRRecord(
                session=session,
                uid=uid,
                created_at=now,
                updated_at=now,
                extra={"account_id": account_id},
            )
        return session

    # ---- 状态推进（本地状态机）----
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
            return record.session

    def mark_scanned(self, session_id: str) -> QRCodeSession:
        return self._transition(session_id, "scanned", message="已扫码，请在手机端确认")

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

    # ---- 轮询 ----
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
                return record.session
            if record.session.status in TERMINAL_STATUSES:
                return record.session
            if self._client is None:
                return record.session
            uid = record.uid
        # 调上游状态接口（不持锁进行网络 IO）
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
        if status_code in (0, 1, 2):
            if status_code == 0:
                return self.poll_local_refresh(session_id)
            if status_code == 1:
                if record.session.status == "pending":
                    return self._transition(session_id, "scanned", message=message or "已扫码，请确认")
                return record.session
            # status_code == 2 确认登录
            cookie = data.get("cookie") or payload.get("cookie") or ""
            if not cookie:
                # 可能上游已返回登录态字段，尝试拼装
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
