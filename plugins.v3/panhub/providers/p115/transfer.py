# SPDX-License-Identifier: GPL-3.0-or-later
"""115 分享快照预览与转存协议实现（Phase 2）。

本模块只负责 115 分享链接解析、``share/snap`` 快照、``files/add`` 安全建目录
以及 ``share/receive`` 逐文件转存；**严禁实现任何删除或回收站操作**。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence
from urllib.parse import parse_qs, urlparse

try:
    from ...core.models import CloudFile
    from ...core.provider import ProviderAuthError, ProviderError, ProviderRiskControlError
except ImportError:  # pragma: no cover - 兼容 panhub 根目录直接加入 sys.path
    from core.models import CloudFile
    from core.provider import ProviderAuthError, ProviderError, ProviderRiskControlError

from .client import is_risk_control_response

# 115 分享链接允许的域名（含子域名）
SHARE_DOMAINS = ("115.com", "115cdn.com", "anxia.com")

# 115 小程序端分享页请求头，share/receive 需要 xweb_xhr + Referer
SHARE_RECEIVE_HEADERS = {
    "xweb_xhr": "1",
    "Referer": "https://servicewechat.com/wx2c744c010a61b0fa/94/page-frame.html",
}


class P115TransferError(ProviderError):
    """115 分享解析 / 转存失败（上游可读错误或参数校验失败）。"""


@dataclass(slots=True)
class ShareSnapshot:
    """分享快照：标题、根条目文件列表与总大小。"""

    share_code: str
    receive_code: str = ""
    title: str = ""
    total_size: int = 0
    files: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 通用解析辅助
# ---------------------------------------------------------------------------
def _to_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _message_of(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("message", "msg", "error", "error_msg", "error_description", "desc"):
        value = payload.get(key)
        if value:
            return str(value)
    return ""


def _error_code_of(payload: Any) -> Optional[int]:
    if not isinstance(payload, dict):
        return None
    for key in ("errno", "errNo", "errcode", "error_code", "code"):
        value = payload.get(key)
        if value is None or value == "":
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number != 0:
            return number
    return None


def _check_payload(payload: Any, operation: str) -> dict[str, Any]:
    """校验 115 响应：风控抛 ProviderRiskControlError，业务失败抛 P115TransferError。"""
    if not isinstance(payload, dict):
        return {"state": True, "data": payload}
    if is_risk_control_response(payload):
        code = _error_code_of(payload)
        raise ProviderRiskControlError(
            _message_of(payload) or f"115 {operation} 触发风控",
            code=code,
        )
    code = _error_code_of(payload)
    if payload.get("state") is False or code is not None:
        message = _message_of(payload) or (f"错误码 {code}" if code is not None else "未知错误")
        raise P115TransferError(f"115 {operation} 失败: {message}")
    return payload


def _is_dir_item(item: dict[str, Any]) -> bool:
    raw = item.get("is_dir")
    if raw is not None:
        return _to_bool(raw)
    for key in ("file_type", "type"):
        value = item.get(key)
        if value is not None:
            text = str(value).strip().lower()
            if text in {"1", "folder", "dir", "directory"}:
                return True
            if text in {"0", "2", "file"}:
                return False
    # 115 share/snap 真实条目使用 cid/pid/n/s/fc；fc=1 目录、2 文件
    fc_raw = item.get("fc")
    if fc_raw is not None and fc_raw != "":
        if isinstance(fc_raw, bool):
            return fc_raw
        fc_text = str(fc_raw).strip().lower()
        if fc_text in {"1", "folder", "dir", "directory", "true"}:
            return True
        if fc_text in {"2", "file", "false"}:
            return False
        if fc_text == "0":
            size_value = item.get("size", item.get("s", item.get("fs")))
            if size_value in (None, "", 0, "0"):
                return True
            return False
    # 115 列表里目录通常只有 cid 而没有 fid / size
    return (
        ("cid" in item or "dir_id" in item)
        and not item.get("fid")
        and not item.get("file_id")
        and item.get("size") in (None, "", 0, "0")
        and item.get("s") in (None, "", 0, "0")
    )


def _parse_snapshot_item(item: dict[str, Any]) -> Optional[dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    file_id = item.get(
        "file_id",
        item.get("fid", item.get("cid", item.get("id", item.get("dir_id")))),
    )
    if file_id is None or file_id == "":
        return None
    name = item.get("file_name") or item.get("name") or item.get("fn") or item.get("n") or ""
    is_dir = _is_dir_item(item)
    size = _to_int(item.get("size_bytes", item.get("size", item.get("s", item.get("fs")))))
    return {
        "file_id": str(file_id),
        "name": str(name),
        "is_dir": bool(is_dir),
        "size_bytes": int(size or 0) if not is_dir else 0,
    }


def _is_transient_receive_error(exc: BaseException) -> bool:
    """识别 share/receive 上游瞬态/限流错误（如 Redis OOM）。"""
    text = str(exc or "").lower()
    return any(
        marker in text
        for marker in (
            "oom",
            "maxmemory",
            "command not allowed",
            "temporarily",
            "try again",
            "timeout",
            "timed out",
            "too many",
            "busy",
            "稍后再试",
            "服务器开小差",
            "请求过于频繁",
        )
    )


def _cloudfile_from_receive(payload: dict[str, Any], file_id: str, target_dir_id: str) -> CloudFile:
    data = payload.get("data")
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    if not isinstance(data, dict):
        data = payload
    returned_id = data.get("file_id", data.get("fid", data.get("cid", data.get("id"))))
    name = data.get("file_name") or data.get("name") or data.get("fn") or data.get("n") or ""
    is_dir_raw = data.get("is_dir")
    is_dir = _to_bool(is_dir_raw) if is_dir_raw is not None else False
    size = _to_int(data.get("size", data.get("s", data.get("file_size"))))
    return CloudFile(
        provider="p115",
        file_id=str(returned_id) if returned_id not in (None, "") and not is_dir else str(file_id),
        parent_id=str(target_dir_id or "0"),
        name=str(name),
        is_dir=is_dir,
        size=size,
    )


# ---------------------------------------------------------------------------
# 分享服务
# ---------------------------------------------------------------------------
class P115ShareService:
    """115 分享快照与逐文件转存服务（复用外部注入的限流客户端）。"""

    def __init__(
        self,
        client: Any,
        *,
        user_agent: str = "",
        receive_retries: int = 2,
        receive_backoff: float = 0.4,
        sleep: Any = None,
    ) -> None:
        self.client = client
        self.user_agent = user_agent or ""
        self.receive_retries = max(0, int(receive_retries))
        self.receive_backoff = max(0.0, float(receive_backoff))
        self._sleep = sleep or time.sleep
        # 最近一次 receive 的失败明细（供上层汇总部分失败 message）
        self.last_errors: list[dict[str, str]] = []
        self.last_transferred: list[CloudFile] = []

    # ---- 链接解析 ----
    @staticmethod
    def parse_link(source_url: str, receive_code: str = "") -> tuple[str, str]:
        """解析 115 分享链接，返回 ``(share_code, receive_code)``。

        兼容 ``115.com`` / ``115cdn.com`` / ``anxia.com`` 的 ``/s/<code>`` 链接，
        查询参数支持 ``password`` / ``pwd`` / ``receive_code``；显式传入的
        ``receive_code`` 优先。
        """
        raw = str(source_url or "").strip()
        if not raw:
            raise P115TransferError("分享链接为空")
        candidate = raw if "://" in raw else f"https://{raw}"
        try:
            parsed = urlparse(candidate)
        except Exception as exc:  # pragma: no cover - urlparse 极少抛错
            raise P115TransferError(f"无效的 115 分享链接: {exc}") from exc
        host = (parsed.hostname or "").lower().rstrip(".")
        if not any(host == domain or host.endswith(f".{domain}") for domain in SHARE_DOMAINS):
            raise P115TransferError(f"非 115 分享链接域名: {host or raw}")
        path = parsed.path or ""
        marker = "/s/"
        idx = path.find(marker)
        if idx < 0:
            raise P115TransferError(f"115 分享链接缺少 /s/<share_code>: {raw}")
        share_code = path[idx + len(marker):].split("/")[0].strip()
        if not share_code or not share_code.isalnum():
            raise P115TransferError(f"115 分享链接缺少有效 share_code: {raw}")
        query = parse_qs(parsed.query or "", keep_blank_values=True)
        lowered: dict[str, str] = {}
        for key, values in query.items():
            lowered[key.lower()] = values[0] if values else ""
        explicit = str(receive_code or "").strip()
        if explicit:
            return share_code, explicit
        for key in ("password", "pwd", "receive_code"):
            value = str(lowered.get(key) or "").strip()
            if value:
                return share_code, value
        return share_code, ""

    # ---- 快照预览 ----
    def snapshot(
        self,
        share_code: str,
        receive_code: str = "",
        cid: str = "",
        limit: int = 100,
    ) -> ShareSnapshot:
        """调用 115 ``share/snap`` 获取分享标题与根条目列表。"""
        code = str(share_code or "").strip()
        if not code:
            raise P115TransferError("share_code 为空，无法获取分享快照")
        params = {
            "share_code": code,
            "receive_code": str(receive_code or ""),
            "offset": 0,
            "limit": max(1, int(limit)),
            "cid": str(cid or ""),
        }
        payload = self.client.call("share/snap", params=params, method="GET")
        data = _check_payload(payload, "share/snap")
        container = data.get("data")
        if isinstance(container, list):
            raw_items: list[Any] = container
            meta: dict[str, Any] = data
        elif isinstance(container, dict):
            meta = container
            raw_items = (
                container.get("list")
                or container.get("files")
                or container.get("items")
                or container.get("data")
                or []
            )
        else:
            meta = data
            raw_items = (
                data.get("list")
                or data.get("files")
                or data.get("items")
                or []
            )
        if isinstance(raw_items, dict):
            raw_items = raw_items.get("list") or raw_items.get("files") or raw_items.get("items") or []
        if not isinstance(raw_items, list):
            raw_items = []
        files: list[dict[str, Any]] = []
        for raw in raw_items:
            parsed = _parse_snapshot_item(raw)
            if parsed is not None:
                files.append(parsed)
        shareinfo = meta.get("shareinfo") if isinstance(meta, dict) else None
        if not isinstance(shareinfo, dict) and isinstance(data, dict):
            shareinfo = data.get("shareinfo") if isinstance(data.get("shareinfo"), dict) else None
        info_meta = shareinfo if isinstance(shareinfo, dict) else {}
        title = (
            info_meta.get("share_title")
            or info_meta.get("title")
            or info_meta.get("share_name")
            or info_meta.get("name")
            or meta.get("share_title")
            or meta.get("title")
            or meta.get("share_name")
            or meta.get("name")
            or data.get("share_title")
            or data.get("title")
            or ""
        )
        total_size = _to_int(
            meta.get("total_size", meta.get("file_size", meta.get("size", data.get("total_size"))))
        )
        if total_size is None:
            total_size = sum(int(item.get("size_bytes") or 0) for item in files if not item.get("is_dir"))
        return ShareSnapshot(
            share_code=code,
            receive_code=str(receive_code or ""),
            title=str(title or ""),
            total_size=int(total_size or 0),
            files=files,
        )

    # ---- 安全创建/定位子目录 ----
    @staticmethod
    def _validate_subdir_name(subdir_name: str) -> str:
        name = str(subdir_name or "").strip()
        if not name:
            raise P115TransferError("子目录名称为空")
        if name in {".", ".."} or ".." in name or "/" in name or "\\" in name or "\x00" in name:
            raise P115TransferError(f"非法子目录名称（禁止路径分隔符或穿越）: {subdir_name}")
        return name

    def _find_child_dir(self, parent_dir_id: str, subdir_name: str) -> Optional[str]:
        payload = self.client.call(
            "files",
            params={
                "cid": str(parent_dir_id or "0"),
                "offset": 0,
                "limit": 200,
                "show_dir": 1,
            },
            method="GET",
        )
        data = _check_payload(payload, "files")
        container = data.get("data")
        if isinstance(container, list):
            raw_items = container
        elif isinstance(container, dict):
            raw_items = (
                container.get("list")
                or container.get("files")
                or container.get("items")
                or container.get("data")
                or []
            )
        else:
            raw_items = data.get("list") or data.get("files") or data.get("items") or []
        if not isinstance(raw_items, list):
            raw_items = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            parsed = _parse_snapshot_item(raw)
            if parsed is None:
                continue
            if parsed["is_dir"] and parsed["name"] == subdir_name:
                return parsed["file_id"]
        return None

    def ensure_subdir(self, parent_dir_id: str, subdir_name: str) -> str:
        """检查同名目录，不存在则通过 ``files/add`` 创建并返回子目录 cid。"""
        name = self._validate_subdir_name(subdir_name)
        parent = str(parent_dir_id or "0")
        existing = self._find_child_dir(parent, name)
        if existing:
            return existing
        payload = self.client.call(
            "files/add",
            data={"pid": parent, "cname": name},
            method="POST",
        )
        data = _check_payload(payload, "files/add")
        container = data.get("data")
        candidates: list[dict[str, Any]] = []
        if isinstance(container, dict):
            candidates.append(container)
        elif isinstance(container, list) and container and isinstance(container[0], dict):
            candidates.append(container[0])
        candidates.append(data)
        cid: Any = None
        for candidate in candidates:
            cid = candidate.get("cid") or candidate.get("file_id") or candidate.get("fid") or candidate.get("id")
            if cid not in (None, ""):
                break
        if cid in (None, ""):
            raise P115TransferError("115 files/add 未返回新目录 cid")
        return str(cid)

    # ---- 逐文件转存 ----
    def receive(
        self,
        share_code: str,
        receive_code: str,
        file_ids: Sequence[str],
        target_dir_id: str,
        *,
        session: Any = None,
    ) -> list[CloudFile]:
        """按 ``file_id`` 逐个调用 ``share/receive`` 转存，支持部分失败。

        - 风控 / 认证错误直接向上抛出；
        - 单个文件上游业务失败记录到 ``last_errors`` 并继续其余文件；
        - 全部失败时抛出 ``P115TransferError``（保留上游可读 message）；
        - 部分成功时返回已成功的 ``CloudFile`` 列表，失败明细在 ``last_errors``。
        """
        self.last_errors = []
        self.last_transferred = []
        if session is not None:
            credential = getattr(session, "credential", None)
            cookie = getattr(credential, "cookie", None)
            if cookie and hasattr(self.client, "set_cookie"):
                try:
                    self.client.set_cookie(cookie)
                except Exception:
                    pass
        code = str(share_code or "").strip()
        pwd = str(receive_code or "")
        target = str(target_dir_id or "0") or "0"
        ids = [str(fid) for fid in (file_ids or []) if fid not in (None, "")]
        if not code:
            raise P115TransferError("share_code 为空，无法转存")
        successes: list[CloudFile] = []
        for file_id in ids:
            attempts = self.receive_retries + 1
            last_exc: Optional[BaseException] = None
            for attempt in range(attempts):
                try:
                    payload = self.client.call(
                        "share/receive",
                        data={
                            "cid": target,
                            "share_code": code,
                            "receive_code": pwd,
                            "file_id": file_id,
                        },
                        method="POST",
                        headers=dict(SHARE_RECEIVE_HEADERS),
                    )
                    checked = _check_payload(payload, "share/receive")
                    successes.append(_cloudfile_from_receive(checked, file_id, target))
                    last_exc = None
                    break
                except (ProviderRiskControlError, ProviderAuthError):
                    self.last_transferred = successes
                    raise
                except ProviderError as exc:
                    last_exc = exc
                    transient = _is_transient_receive_error(exc)
                    if attempt < attempts - 1 and transient:
                        delay = self.receive_backoff * (2 ** attempt)
                        if delay > 0:
                            self._sleep(delay)
                        continue
                    if transient:
                        message = (
                            f"{exc}（上游瞬态错误，已重试 {attempts} 次仍失败，请稍后重试）"
                        )
                        self.last_errors.append({"file_id": file_id, "message": message})
                    else:
                        self.last_errors.append({"file_id": file_id, "message": str(exc)})
                    break
            if last_exc is not None:
                continue
        self.last_transferred = successes
        if ids and not successes and self.last_errors:
            detail = "; ".join(
                f"{item['file_id']}: {item['message']}" for item in self.last_errors
            )
            raise P115TransferError(detail)
        return successes

    # ------------------------------------------------------------------
    # 红线：本服务不提供任何删除 / 回收站 / 移动方法
    # ------------------------------------------------------------------
