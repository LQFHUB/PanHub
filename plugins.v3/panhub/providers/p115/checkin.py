# SPDX-License-Identifier: GPL-3.0-or-later
"""115 网盘每日自动签到：按账号 + 本地日期防重、结果持久化与通知文案。"""
from __future__ import annotations

import hashlib
import threading
import time
from datetime import datetime
from typing import Any, Callable, Optional

try:
    from ...core.logging import logger
    from ...core.models import AuthSession, CheckinResult
    from ...core.provider import ProviderAuthError, ProviderError, ProviderRiskControlError
    from .auth import normalize_cookie_fields
    from .client import map_p115_error
except ImportError:  # pragma: no cover
    from core.logging import logger
    from core.models import AuthSession, CheckinResult
    from core.provider import ProviderAuthError, ProviderError, ProviderRiskControlError
    from providers.p115.auth import normalize_cookie_fields
    from providers.p115.client import map_p115_error

PROVIDER_ID = "p115"
# 真实 115 签到接口（p115client 协议）：GET 查询签到状态，POST 携带签名领取。
# 旧的 webapi users/checkin 接口无效，会导致请求挂起/超时。
CHECKIN_BASE_URL = "https://proapi.115.com"
CHECKIN_STATUS_ENDPOINT = "android/2.0/user/points_sign"
CHECKIN_ENDPOINT = CHECKIN_STATUS_ENDPOINT
CHECKIN_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Mobile Safari/537.36 115Browser/27.0"
)
CHECKIN_HEADERS = {
    "User-Agent": CHECKIN_USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://115.com/",
}
ALREADY_CHECKED_KEYWORDS = ("今日已签到", "今日已签", "已经签到", "已签到")
# 外层签到超时为 90s；签到最多两次接口调用（GET 状态 + POST 领取），
# 单次 HTTP 超时 15s、最多重试 1 次（即单接口最多 2 次尝试）、退避上限 2s：
# 最坏耗时 <= 2 * (2 * 15 + 2) = 64s < 90s，不会被外层提前截断。
CHECKIN_HTTP_TIMEOUT = 15.0
CHECKIN_MAX_RETRIES = 1
CHECKIN_BACKOFF_MAX = 2.0


def _numeric_uid(value: Any) -> str:
    """提取 115 数字 UID：Cookie UID 常形如 ``<numeric>_R2_<ts>``。"""
    text = str(value or "").strip()
    if not text:
        return ""
    head = text.split("_", 1)[0].strip()
    if head.isdigit():
        return head
    return text


def _cookie_uid(cookie: Optional[str]) -> str:
    if not cookie:
        return ""
    try:
        fields = normalize_cookie_fields(cookie)
    except Exception:
        fields = {}
    uid = fields.get("UID")
    if uid:
        return _numeric_uid(uid)
    for part in str(cookie).split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            if key.strip().upper() == "UID":
                return _numeric_uid(value)
    return ""


def _payload_error_code(payload: Any) -> Optional[int]:
    if not isinstance(payload, dict):
        return None
    for key in ("errno", "errNo", "errcode", "code", "error_code"):
        value = payload.get(key)
        if value in (None, "", 0, "0"):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _payload_failed(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return True
    if payload.get("state") is False:
        return True
    return _payload_error_code(payload) is not None


def _payload_data(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    if isinstance(data, dict):
        return data
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0]
    return {}


def _is_already_checked_message(message: str) -> bool:
    text = str(message or "")
    return any(word in text for word in ALREADY_CHECKED_KEYWORDS)


def _first_int(*values: Any) -> Optional[int]:
    for value in values:
        if value in (None, ""):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            try:
                return int(float(value))
            except (TypeError, ValueError):
                continue
    return None


def _extract_days(data: dict[str, Any]) -> Optional[int]:
    for key in ("continuous_day", "continuous_days", "signin_days", "sign_days", "days", "continuous"):
        value = _first_int(data.get(key))
        if value is not None:
            return value
    return None


def _extract_total_points(data: dict[str, Any], payload: dict[str, Any] = None) -> Optional[int]:
    sources = [data, payload if isinstance(payload, dict) else {}]
    for source in sources:
        for key in ("total_points", "balance", "points_total", "all_points", "user_points", "points"):
            value = _first_int(source.get(key))
            if value is not None:
                return value
    return None


def _call_checkin_api(client: Any, endpoint: str, *, method: str = "GET", data: Optional[dict[str, Any]] = None) -> Any:
    headers = dict(CHECKIN_HEADERS)
    kwargs: dict[str, Any] = {"method": method, "headers": headers}
    if data is not None:
        kwargs["data"] = data
    limits: dict[str, Any] = {
        "timeout": CHECKIN_HTTP_TIMEOUT,
        "max_retries": CHECKIN_MAX_RETRIES,
        "backoff_max": CHECKIN_BACKOFF_MAX,
    }
    try:
        return client.call(endpoint, base_url=CHECKIN_BASE_URL, **limits, **kwargs)
    except TypeError:
        pass
    try:
        return client.call(endpoint, base_url=CHECKIN_BASE_URL, **kwargs)
    except TypeError:
        return client.call(endpoint, **kwargs)


def local_date_str(ts: Optional[float] = None) -> str:
    """返回本地日期字符串 YYYY-MM-DD。"""
    return datetime.fromtimestamp(float(ts if ts is not None else time.time())).strftime("%Y-%m-%d")


def format_checkin_message(result: CheckinResult, account_name: Optional[str] = None) -> str:
    """格式化签到通知文案（可直接投递 MoviePilot 消息通道）。"""
    account = account_name or result.account_id
    status = "成功" if result.success else "失败"
    parts = [f"【PanHub 115 签到】账号 {account} 签到{status}"]
    if result.reward:
        parts.append(f"奖励：{result.reward}")
    if result.points_delta is not None:
        delta = result.points_delta
        parts.append(f"积分：{'+' if delta >= 0 else ''}{delta}")
    if result.message:
        parts.append(f"详情：{result.message}")
    if result.checked_at:
        try:
            when = datetime.fromtimestamp(result.checked_at).strftime("%Y-%m-%d %H:%M:%S")
            parts.append(f"时间：{when}")
        except Exception:
            pass
    return " | ".join(parts)


class P115CheckinService:
    """115 签到服务。

    - 以 ``account_id + 本地日期`` 作为幂等键，成功签到后当日不再重复请求上游；
    - 有 ``AssetStore`` 时持久化到 ``checkin_state`` 表，否则回退到内存记录；
    - 通过注入的 ``notify`` 回调（如 MoviePilot 消息通道）发送格式化文案。
    """

    def __init__(
        self,
        store: Optional[Any] = None,
        *,
        client_manager: Optional[Any] = None,
        clock: Callable[[], float] = time.time,
        notify: Optional[Callable[[str], Any]] = None,
        checkin_fn: Optional[Callable[..., dict[str, Any]]] = None,
    ) -> None:
        self.store = store
        self.client_manager = client_manager
        self._clock = clock
        self.notify = notify
        self._checkin_fn = checkin_fn
        self._memory_state: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = threading.RLock()

    def _today(self, today: Optional[str] = None) -> str:
        return today or local_date_str(self._clock())

    def _get_existing(self, account_id: str, day: str) -> Optional[dict[str, Any]]:
        if self.store is not None and hasattr(self.store, "get_checkin_state"):
            return self.store.get_checkin_state(account_id, day)
        with self._lock:
            return self._memory_state.get((account_id, day))

    def _save_result(self, account_id: str, day: str, result: CheckinResult) -> None:
        payload = {
            "success": result.success,
            "reward": result.reward,
            "points_delta": result.points_delta,
            "message": result.message,
            "checked_at": result.checked_at,
        }
        if self.store is not None and hasattr(self.store, "set_checkin_state"):
            self.store.set_checkin_state(
                account_id,
                day,
                success=result.success,
                checked_at=result.checked_at,
                result=payload,
            )
        with self._lock:
            self._memory_state[(account_id, day)] = {
                "account_id": account_id,
                "checkin_date": day,
                "checked_at": result.checked_at,
                "success": result.success,
                "result": payload,
            }

    def already_checked(self, account_id: str, *, today: Optional[str] = None) -> bool:
        day = self._today(today)
        existing = self._get_existing(account_id, day)
        return bool(existing and existing.get("success"))

    def perform_checkin(
        self,
        account_id: str,
        *,
        client: Optional[Any] = None,
        session: Optional[AuthSession] = None,
        cookie: Optional[str] = None,
        today: Optional[str] = None,
        account_name: Optional[str] = None,
        notify: Optional[bool] = None,
    ) -> CheckinResult:
        """执行签到；若当日已成功则直接返回缓存结果，不重复请求。"""
        day = self._today(today)
        now = int(self._clock())
        logger.info(
            "PanHub 115 签到开始: account=%s account_id=%s",
            account_name or account_id,
            account_id,
        )
        existing = self._get_existing(account_id, day)
        if existing and existing.get("success"):
            cached = existing.get("result") or {}
            result = CheckinResult(
                account_id=account_id,
                success=True,
                reward=cached.get("reward"),
                points_delta=cached.get("points_delta"),
                message="今日已签到，跳过重复执行",
                checked_at=int(existing.get("checked_at") or now),
            )
            _log_checkin_result(result, account_id, account_name)
            return result

        if session is not None and not session.authenticated and client is None:
            result = CheckinResult(
                account_id=account_id,
                success=False,
                message="会话未认证，无法签到",
                checked_at=now,
            )
            self._save_result(account_id, day, result)
            self._maybe_notify(result, account_name, notify)
            _log_checkin_result(result, account_id, account_name)
            return result

        resolved_client = client
        if resolved_client is None and self.client_manager is not None:
            resolved_client = self.client_manager.get_client(account_id, cookie=cookie)

        if resolved_client is None and self._checkin_fn is None:
            result = CheckinResult(
                account_id=account_id,
                success=False,
                message="未提供可用的 115 客户端，签到未执行",
                checked_at=now,
            )
            self._save_result(account_id, day, result)
            self._maybe_notify(result, account_name, notify)
            _log_checkin_result(result, account_id, account_name)
            return result

        result: CheckinResult
        try:
            if self._checkin_fn is not None:
                payload = self._checkin_fn(
                    account_id=account_id, client=resolved_client, session=session, cookie=cookie
                )
                result = _result_from_payload(payload, account_id, now)
            else:
                result = _remote_checkin(
                    resolved_client,
                    account_id=account_id,
                    session=session,
                    cookie=cookie or getattr(resolved_client, "cookie", None),
                    now=now,
                )
        except Exception as exc:
            if _is_timeout_error(exc):
                error_message = f"签到失败: 网络请求超时: {type(exc).__name__}: {exc}"
            else:
                error_message = f"签到失败: {type(exc).__name__}: {exc}"
            result = CheckinResult(
                account_id=account_id,
                success=False,
                message=error_message,
                checked_at=now,
            )
        self._save_result(account_id, day, result)
        self._maybe_notify(result, account_name, notify)
        _log_checkin_result(result, account_id, account_name)
        return result

    def _maybe_notify(self, result: CheckinResult, account_name: Optional[str], notify: Optional[bool]) -> None:
        should = self.notify is not None if notify is None else bool(notify)
        if not should or self.notify is None:
            return
        try:
            self.notify(format_checkin_message(result, account_name))
        except Exception:
            # 通知失败不影响签到结果持久化
            pass

    def reset_memory(self) -> None:
        with self._lock:
            self._memory_state.clear()


def _log_checkin_result(result: CheckinResult, account_id: str, account_name: Optional[str]) -> None:
    """输出单账号签到结果摘要，仅包含账号标识、状态与奖励，绝不包含凭据。"""
    if result.success:
        skipped = "跳过" in str(result.message or "") or "已签到" in str(result.message or "")
        status = "skipped" if skipped else "success"
    else:
        status = "failed"
    reward = result.reward if result.reward not in (None, "") else "-"
    if reward == "-" and result.points_delta not in (None, ""):
        reward = f"points+{result.points_delta}"
    try:
        logger.info(
            "PanHub 115 签到结果: account=%s account_id=%s status=%s reward=%s",
            account_name or account_id,
            account_id,
            status,
            reward,
        )
    except Exception:
        pass


def _is_timeout_error(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return True
    text = str(exc).lower()
    return "timeout" in text or "timed out" in text or "超时" in text


def _result_from_payload(payload: Any, account_id: str, now: int) -> CheckinResult:
    """兼容注入 checkin_fn 的通用 payload 结果解析。"""
    if not isinstance(payload, dict):
        payload = {"state": True, "data": payload}
    data = _payload_data(payload)
    if _payload_failed(payload):
        message_text = _extract_message(data, payload)
        if _is_already_checked_message(message_text):
            days = _extract_days(data)
            total = _extract_total_points(data, payload)
            return CheckinResult(
                account_id=account_id,
                success=True,
                reward=f"连续签到 {days} 天" if days else None,
                points_delta=0,
                message=_already_checked_message(days, total),
                checked_at=now,
            )
        mapped, _is_auth = map_p115_error(payload, "签到")
        return CheckinResult(
            account_id=account_id,
            success=False,
            message=f"签到失败: {mapped}" if not mapped.startswith("签到失败") else mapped,
            checked_at=now,
        )
    reward = _extract_reward(data, payload)
    points_delta = _extract_points(data, payload)
    message = _extract_message(data, payload)
    if not message:
        message = "签到成功"
    return CheckinResult(
        account_id=account_id,
        success=True,
        reward=reward,
        points_delta=points_delta,
        message=message,
        checked_at=now,
    )


def _already_checked_message(days: Optional[int], total: Optional[int]) -> str:
    parts = ["今日已签到"]
    if days is not None:
        parts.append(f"连续签到 {days} 天")
    if total is not None:
        parts.append(f"当前积分 {total}")
    return "，".join(parts)


def _failure_from_exception(exc: Exception, account_id: str, now: int) -> CheckinResult:
    prefix = "签到失败"
    if isinstance(exc, ProviderRiskControlError):
        detail = f"115 风控拦截: {exc}"
    elif isinstance(exc, ProviderAuthError):
        detail = f"115 Cookie 已失效，请重新登录: {exc}"
    elif _is_timeout_error(exc):
        detail = f"网络请求超时: {type(exc).__name__}: {exc}"
    elif isinstance(exc, ProviderError):
        detail = f"{type(exc).__name__}: {exc}"
        if "Cookie" not in detail and ("登录超时" in detail or "重新登录" in detail):
            detail = f"115 Cookie 已失效，请重新登录: {detail}"
    else:
        detail = f"{type(exc).__name__}: {exc}"
    return CheckinResult(account_id=account_id, success=False, message=f"{prefix}: {detail}", checked_at=now)


def _remote_checkin(
    client: Any,
    *,
    account_id: str,
    session: Optional[AuthSession],
    cookie: Optional[str],
    now: int,
) -> CheckinResult:
    """按 115 真实协议执行签到：先查询今日状态，未签到再带签名 POST。"""
    # 1. 查询签到状态
    try:
        status_payload = _call_checkin_api(client, CHECKIN_STATUS_ENDPOINT, method="GET")
    except Exception as exc:
        return _failure_from_exception(exc, account_id, now)
    if _payload_failed(status_payload):
        mapped, is_auth = map_p115_error(status_payload, "签到状态查询")
        if not is_auth:
            raw_msg = str(
                status_payload.get("message") or status_payload.get("error") or status_payload.get("msg") or ""
            ) if isinstance(status_payload, dict) else ""
            if _is_already_checked_message(raw_msg):
                return CheckinResult(
                    account_id=account_id,
                    success=True,
                    reward=None,
                    points_delta=0,
                    message=_already_checked_message(None, None),
                    checked_at=now,
                )
        return CheckinResult(
            account_id=account_id,
            success=False,
            message=f"签到失败: {mapped}",
            checked_at=now,
        )

    data = _payload_data(status_payload)
    days = _extract_days(data)
    total_points = _extract_total_points(data, status_payload if isinstance(status_payload, dict) else None)
    sign_today = data.get("is_sign_today")
    already = sign_today in (1, True, "1", "true", "True")
    if not already:
        # 某些返回体直接给出状态文本
        already = _is_already_checked_message(_extract_message(data, status_payload if isinstance(status_payload, dict) else {}))
    if already:
        return CheckinResult(
            account_id=account_id,
            success=True,
            reward=f"连续签到 {days} 天" if days is not None else None,
            points_delta=0,
            message=_already_checked_message(days, total_points),
            checked_at=now,
        )

    # 2. 未签到：生成 token 签名并 POST 签到
    uid = ""
    if session is not None:
        uid = str(getattr(session, "user_id", None) or "")
    if not uid:
        uid = _cookie_uid(cookie)
    if not uid:
        uid = _cookie_uid(getattr(client, "cookie", None))
    uid = _numeric_uid(uid)
    if not uid:
        return CheckinResult(
            account_id=account_id,
            success=False,
            message="签到失败: Cookie 缺少 UID，无法生成签到签名",
            checked_at=now,
        )
    timestamp = int(time.time())
    token_source = f"{uid}-Points_Sign@#115-{timestamp}".encode("utf-8")
    token = hashlib.sha1(token_source).hexdigest()
    try:
        sign_payload = _call_checkin_api(
            client,
            CHECKIN_ENDPOINT,
            method="POST",
            data={"token": token, "token_time": timestamp},
        )
    except Exception as exc:
        return _failure_from_exception(exc, account_id, now)

    if _payload_failed(sign_payload):
        raw_msg = str(
            sign_payload.get("message") or sign_payload.get("error") or sign_payload.get("msg") or ""
        ) if isinstance(sign_payload, dict) else ""
        if _is_already_checked_message(raw_msg):
            return CheckinResult(
                account_id=account_id,
                success=True,
                reward=f"连续签到 {days} 天" if days is not None else None,
                points_delta=0,
                message=_already_checked_message(days, total_points),
                checked_at=now,
            )
        mapped, _is_auth = map_p115_error(sign_payload, "签到")
        return CheckinResult(
            account_id=account_id,
            success=False,
            message=f"签到失败: {mapped}",
            checked_at=now,
        )

    result_data = _payload_data(sign_payload)
    points = _extract_points(result_data, sign_payload if isinstance(sign_payload, dict) else {})
    days_after = _extract_days(result_data) or days
    total_after = _extract_total_points(result_data, sign_payload if isinstance(sign_payload, dict) else None)
    if total_after is None and total_points is not None and points is not None:
        total_after = total_points + points
    reward = _extract_reward(result_data, sign_payload if isinstance(sign_payload, dict) else {})
    if not reward and points is not None:
        reward = f"{points} 枫叶"
    if not reward and days_after is not None:
        reward = f"连续签到 {days_after} 天"
    message_parts = ["签到成功"]
    if points is not None:
        message_parts.append(f"获得 {points} 枫叶")
    if days_after is not None:
        message_parts.append(f"连续签到 {days_after} 天")
    if total_after is not None:
        message_parts.append(f"当前积分 {total_after}")
    return CheckinResult(
        account_id=account_id,
        success=True,
        reward=reward,
        points_delta=points if points is not None else 0,
        message="，".join(message_parts),
        checked_at=now,
    )


def _extract_reward(data: dict[str, Any], payload: dict[str, Any]) -> Optional[str]:
    for source in (data, payload):
        for key in ("reward", "reward_name", "prize", "award", "sign_reward"):
            value = source.get(key)
            if value:
                return str(value)
        day_reward = source.get("day_reward")
        if isinstance(day_reward, dict) and day_reward.get("reward_name"):
            return str(day_reward["reward_name"])
    return None


def _extract_points(data: dict[str, Any], payload: dict[str, Any]) -> Optional[int]:
    for source in (data, payload):
        for key in ("points_delta", "points_num", "points", "point", "integral", "score", "signin_points"):
            value = source.get(key)
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    pass
        for key in ("checkin_point", "point_delta"):
            value = source.get(key)
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    pass
    return None


def _extract_message(data: dict[str, Any], payload: dict[str, Any]) -> str:
    for source in (data, payload):
        for key in ("message", "msg", "reward_name", "error"):
            value = source.get(key)
            if value:
                return str(value)
    return ""
