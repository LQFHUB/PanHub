# SPDX-License-Identifier: GPL-3.0-or-later
"""115 网盘每日自动签到：按账号 + 本地日期防重、结果持久化与通知文案。"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any, Callable, Optional

try:
    from ...core.models import AuthSession, CheckinResult
    from ...core.provider import ProviderAuthError
except ImportError:  # pragma: no cover
    from core.models import AuthSession, CheckinResult
    from core.provider import ProviderAuthError

PROVIDER_ID = "p115"
CHECKIN_ENDPOINT = "users/checkin"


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
            return result

        payload: Any = {}
        error_message = ""
        try:
            if self._checkin_fn is not None:
                payload = self._checkin_fn(account_id=account_id, client=resolved_client, session=session, cookie=cookie)
            else:
                try:
                    payload = resolved_client.call(CHECKIN_ENDPOINT, method="POST", data={"aid": 1})
                except TypeError:
                    payload = resolved_client.call(CHECKIN_ENDPOINT, params={"aid": 1})
                if not isinstance(payload, dict):
                    payload = {"state": True, "data": payload}
                if payload.get("state") is False:
                    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
                    error_message = str(
                        payload.get("message") or payload.get("msg") or data.get("message") or "签到失败"
                    )
        except Exception as exc:
            error_message = f"{type(exc).__name__}: {exc}"
            payload = {}

        success = not error_message and (not isinstance(payload, dict) or payload.get("state") is not False)
        data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else {}
        reward = _extract_reward(data, payload if isinstance(payload, dict) else {})
        points_delta = _extract_points(data, payload if isinstance(payload, dict) else {})
        message = error_message or _extract_message(data, payload if isinstance(payload, dict) else {})
        if success and not message:
            message = "签到成功"
        result = CheckinResult(
            account_id=account_id,
            success=success,
            reward=reward,
            points_delta=points_delta,
            message=message,
            checked_at=now,
        )
        self._save_result(account_id, day, result)
        self._maybe_notify(result, account_name, notify)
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


def _extract_reward(data: dict[str, Any], payload: dict[str, Any]) -> Optional[str]:
    for source in (data, payload):
        for key in ("reward", "reward_name", "prize", "award"):
            value = source.get(key)
            if value:
                return str(value)
        day_reward = source.get("day_reward")
        if isinstance(day_reward, dict) and day_reward.get("reward_name"):
            return str(day_reward["reward_name"])
    return None


def _extract_points(data: dict[str, Any], payload: dict[str, Any]) -> Optional[int]:
    for source in (data, payload):
        for key in ("points_delta", "points", "point", "integral", "score"):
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
