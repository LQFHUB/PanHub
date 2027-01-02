# SPDX-License-Identifier: GPL-3.0-or-later
"""115 网盘 CloudProvider 实现，串联 client / auth / checkin。"""
from __future__ import annotations

import json
import re
import time
from urllib.parse import parse_qsl, urlsplit
from typing import Any, ClassVar, Optional, Sequence

try:
    from ...core.models import (
        AccountInfo, AuthCredential, AuthSession, ChangeEvent, ChangePage, CheckinResult,
        CloudFile, DeleteResult, DirectLink, PageResult, ProviderCapabilities,
        QRCodeSession, TransferRequest, TransferResult,
    )
    from ...core.provider import (
        CloudProvider, ProviderAuthError, ProviderError, ProviderNotSupportedError,
        ProviderRiskControlError,
    )
except ImportError:  # pragma: no cover
    from core.models import (
        AccountInfo, AuthCredential, AuthSession, ChangeEvent, ChangePage, CheckinResult,
        CloudFile, DeleteResult, DirectLink, PageResult, ProviderCapabilities,
        QRCodeSession, TransferRequest, TransferResult,
    )
    from core.provider import (
        CloudProvider, ProviderAuthError, ProviderError, ProviderNotSupportedError,
        ProviderRiskControlError,
    )
from .auth import P115QRLoginManager, normalize_cookie_fields, validate_cookie_credential
from .checkin import P115CheckinService
from .cipher import rsa_decrypt, rsa_encrypt
from .client import (
    DEFAULT_USER_AGENT,
    P115RateLimitedClient,
    get_sdk_status,
    is_risk_control_response,
    map_p115_error,
)
from .transfer import P115ShareService, P115TransferError, ShareSnapshot

try:  # 相对导入（作为插件包加载）
    from ...core.logging import logger
except ImportError:  # pragma: no cover - 兼容插件目录直接加入 sys.path
    from core.logging import logger

try:
    from ...search.matching import is_iso_filename, is_iso_resource, is_video_filename
except ImportError:  # pragma: no cover
    from search.matching import is_iso_filename, is_iso_resource, is_video_filename

PROVIDER_ID = "p115"
ENDPOINT_FILES = "files"
ENDPOINT_FILE_INFO = "files/get_info"
ENDPOINT_FILES_GETID = "files/getid"
ENDPOINT_FIND_BY_PATH = ENDPOINT_FILES_GETID
ENDPOINT_DOWNLOAD = "files/download"
ENDPOINT_ANDROID_DOWNLOAD = "android/2.0/ufile/download"
ANDROID_DOWNLOAD_BASE = "https://proapi.115.com"
ENDPOINT_ACCOUNT_INFO = "user/info"
ENDPOINT_ACCOUNT_NAV = "?ct=ajax&ac=nav"
ENDPOINT_ACCOUNT_HOME = "api/1.0/web/1.0/user/user_info"
ENDPOINT_SPACE_INFO = "files/index_info"
ENDPOINT_BEHAVIOR_DETAIL = "behavior/detail"
ENDPOINT_RB_DELETE = "rb/delete"
APS_FILES_URL = "https://aps.115.com/natsort/files.php"
FILES_SORT_INCOMPAT_CODES = {20130827}
ACCOUNT_NAV_BASE = "https://my.115.com"
ACCOUNT_HOME_BASE = "https://home.115.com"
DOWNLOAD_SMALL_LIMIT_BYTES = 200 * 1024 * 1024
_SET_COOKIE_RE = re.compile(r"([0-9a-fA-F]{32}=[0-9a-fA-F]{32})")

_BEHAVIOR_TYPE_MAP = {
    1: "create",
    2: "create",
    5: "move",
    6: "move",
    7: "browse",
    8: "browse",
    9: "browse",
    10: "browse",
    14: "create",
    17: "create",
    18: "create",
    19: "update",
    20: "rename",
    22: "delete",
    23: "create",
    24: "rename",
    3: "update",
    4: "update",
}


def _to_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _parse_cloud_file(item: dict[str, Any], provider: str = PROVIDER_ID, parent_id: Optional[str] = None, path: Optional[str] = None) -> Optional[CloudFile]:
    if not isinstance(item, dict):
        return None
    file_id = item.get("file_id", item.get("fid", item.get("id", item.get("cid"))))
    if file_id is None:
        return None
    name = item.get("name", item.get("n", item.get("fn", item.get("file_name", "")))) or ""
    is_dir_raw = item.get("is_dir")
    if is_dir_raw is None:
        if "fid" in item and item.get("fid"):
            is_dir = False
        elif item.get("file_type") is not None:
            is_dir = str(item.get("file_type")) in {"1", "folder", "dir"}
        elif item.get("type") is not None:
            is_dir = str(item.get("type")).lower() in {"1", "folder", "dir"}
        else:
            is_dir = "cid" in item and not item.get("fid") and not item.get("size") and not item.get("s")
    else:
        is_dir = _to_bool(is_dir_raw)
    sha1 = item.get("sha1") or item.get("sha") or item.get("sha1_hash")
    size = _to_int(item.get("size", item.get("s", item.get("file_size"))))
    if is_dir and size is None:
        size = None
    return CloudFile(
        provider=str(item.get("provider") or provider),
        file_id=str(file_id),
        parent_id=str(item.get("parent_id", item.get("pid", parent_id))) if (item.get("parent_id") or item.get("pid") or parent_id) is not None else None,
        name=str(name),
        is_dir=is_dir,
        size=size,
        sha1=str(sha1) if sha1 else None,
        pickcode=item.get("pickcode") or item.get("pc"),
        path=item.get("path") or item.get("remote_path") or path,
        mtime=_to_int(item.get("mtime", item.get("te", item.get("t")))),
    )


def _error_code(payload: Any) -> Optional[int]:
    if not isinstance(payload, dict):
        return None
    for key in ("errNo", "errno", "errcode", "code", "error_code"):
        value = payload.get(key)
        try:
            if value is not None and int(value) != 0:
                return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _payload_has_error(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    if payload.get("state") is False:
        return True
    return _error_code(payload) is not None


class P115Provider(CloudProvider):
    """115 网盘驱动（支持扫码登录、Cookie 认证、目录浏览、直链、签到与生活事件）。"""

    provider_id: ClassVar[str] = PROVIDER_ID

    def __init__(
        self,
        account_id: str = "default",
        *,
        client: Optional[Any] = None,
        transport: Optional[Any] = None,
        store: Optional[Any] = None,
        cookie: Optional[str] = None,
        user_agent: Optional[str] = None,
        auth_manager: Optional[P115QRLoginManager] = None,
        checkin_service: Optional[P115CheckinService] = None,
        min_interval: float = 0.25,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        **client_kwargs: Any,
    ) -> None:
        self.account_id = account_id
        self.store = store
        self.cookie = cookie or ""
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self._client = client
        self._owns_client = client is None
        self._client_injected = client is not None or transport is not None
        self._transport = transport
        self._client_options = {
            "min_interval": min_interval,
            "max_retries": max_retries,
            "backoff_base": backoff_base,
            **client_kwargs,
        }
        self._auth_manager = auth_manager
        self._checkin_service = checkin_service
        self._closed = False

    # ------------------------------------------------------------------
    # 生命周期与内部客户端
    # ------------------------------------------------------------------
    def _get_client(self) -> Any:
        if self._client is None:
            kwargs = dict(self._client_options)
            if self._transport is not None:
                kwargs["transport"] = self._transport
            self._client = P115RateLimitedClient(
                account_id=self.account_id,
                cookie=self.cookie or None,
                user_agent=self.user_agent,
                **kwargs,
            )
        elif self.cookie and hasattr(self._client, "set_cookie"):
            try:
                if getattr(self._client, "cookie", None) != self.cookie:
                    self._client.set_cookie(self.cookie)
            except Exception:
                pass
        return self._client

    def _get_auth_manager(self) -> P115QRLoginManager:
        if self._auth_manager is None:
            client = self._get_client() if (self._client_injected) else None
            self._auth_manager = P115QRLoginManager(client=client)
        elif self._auth_manager._client is None and self._client is not None:
            self._auth_manager._client = self._client
        return self._auth_manager

    def _get_checkin_service(self) -> P115CheckinService:
        if self._checkin_service is None:
            self._checkin_service = P115CheckinService(store=self.store)
        elif self._checkin_service.store is None and self.store is not None:
            self._checkin_service.store = self.store
        return self._checkin_service

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owns_client and self._client is not None and hasattr(self._client, "close"):
            try:
                self._client.close()
            except Exception:
                pass
        if self._auth_manager is not None:
            self._auth_manager.clear()

    def sdk_status(self) -> dict[str, Any]:
        if self._client is not None and hasattr(self._client, "status"):
            return self._client.status()
        status = get_sdk_status()
        status["transport_injected"] = self._transport is not None
        return status

    # ------------------------------------------------------------------
    # 能力声明
    # ------------------------------------------------------------------
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            qr_login=True,
            cookie_auth=True,
            checkin=True,
            direct_link=True,
            list_dir=True,
            incremental_changes=True,
            transfer=True,
            delete_to_recycle=True,
            max_batch_size=200,
            link_ua_required=True,
        )

    # ------------------------------------------------------------------
    # 认证
    # ------------------------------------------------------------------
    def validate_auth(self, auth: AuthCredential) -> AuthSession:
        session = validate_cookie_credential(auth)
        if session.authenticated and auth.cookie:
            self.cookie = auth.cookie
            if self._client is not None and hasattr(self._client, "set_cookie"):
                self._client.set_cookie(auth.cookie)
        return session

    @staticmethod
    def _server_side_cookie_fields(session: AuthSession) -> dict[str, str]:
        if session.credential is None or not session.credential.cookie:
            raise ProviderAuthError("会话缺少 115 Cookie 凭据")
        fields = normalize_cookie_fields(session.credential.cookie)
        return fields

    def _require_authenticated(self, session: AuthSession) -> None:
        if not session.authenticated:
            raise ProviderAuthError("115 会话未认证")
        if session.credential is not None and session.credential.cookie:
            self.cookie = session.credential.cookie
            if self._client is not None and hasattr(self._client, "set_cookie"):
                self._client.set_cookie(session.credential.cookie)

    def _call(self, endpoint: str, *, session: Optional[AuthSession] = None, **kwargs: Any) -> dict[str, Any]:
        if session is not None:
            self._require_authenticated(session)
        client = self._get_client()
        try:
            result = client.call(endpoint, **kwargs)
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(f"115 接口调用失败({endpoint}): {type(exc).__name__}: {exc}") from exc
        if isinstance(result, dict) and result.get("state") is False:
            raise ProviderError(str(result.get("message") or result.get("msg") or f"115 接口返回失败: {endpoint}"))
        return result if isinstance(result, dict) else {"state": True, "data": result}

    @staticmethod
    def _account_profile(payload: Any) -> dict[str, Any]:
        """从 115 账号接口响应中提取昵称、UID、VIP 与空间字段。"""
        result: dict[str, Any] = {
            "nickname": "",
            "uid": "",
            "vip": False,
            "vip_known": False,
            "space_used": None,
            "space_total": None,
        }
        if not isinstance(payload, dict):
            return result
        roots: list[dict[str, Any]] = []
        data = payload.get("data")
        if isinstance(data, dict):
            roots.append(data)
            for key in ("user", "userinfo", "user_info", "profile", "info"):
                nested = data.get(key)
                if isinstance(nested, dict):
                    roots.append(nested)
        elif isinstance(data, list) and data and isinstance(data[0], dict):
            roots.append(data[0])
        roots.append(payload)
        for root in roots:
            if not result["nickname"]:
                for key in ("user_name", "nickname", "uname", "name"):
                    value = root.get(key)
                    if value not in (None, ""):
                        result["nickname"] = str(value)
                        break
            if not result["uid"]:
                for key in ("user_id", "uid", "id"):
                    value = root.get(key)
                    if value not in (None, ""):
                        result["uid"] = str(value)
                        break
            if not result["vip_known"]:
                vip_value = None
                for key in ("is_vip", "svip", "is_svip", "vip_level", "vip"):
                    if key in root and root.get(key) not in (None, ""):
                        vip_value = root.get(key)
                        break
                for nested_key in ("vip_info", "vipInfo"):
                    nested_vip = root.get(nested_key)
                    if isinstance(nested_vip, dict):
                        for key in ("is_vip", "is_forever", "vip_level", "level"):
                            if key in nested_vip and nested_vip.get(key) not in (None, ""):
                                vip_value = nested_vip.get(key)
                                break
                    if vip_value is not None:
                        break
                if vip_value is not None:
                    if isinstance(vip_value, dict):
                        for key in ("is_vip", "is_forever", "vip_level", "level"):
                            raw = vip_value.get(key)
                            if raw not in (None, ""):
                                result["vip"] = _to_bool(raw)
                                result["vip_known"] = True
                                break
                    else:
                        result["vip"] = _to_bool(vip_value)
                        result["vip_known"] = True
            for key in ("space_used", "space_use", "used"):
                raw = root.get(key)
                if raw not in (None, ""):
                    result["space_used"] = _to_int(raw) or result["space_used"]
                    break
            for key in ("space_total", "space_all", "total"):
                raw = root.get(key)
                if raw not in (None, ""):
                    result["space_total"] = _to_int(raw) or result["space_total"]
                    break
        return result

    @staticmethod
    def _numeric_uid(value: Any) -> str:
        text = str(value or "").strip()
        head = text.split("_", 1)[0].strip()
        return head if head.isdigit() else text

    def get_account_info(self, session: AuthSession) -> AccountInfo:
        self._require_authenticated(session)
        client = self._get_client()

        def fetch(endpoint: str, *, base_url: Optional[str] = None, params: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
            try:
                if base_url:
                    result = client.call(endpoint, base_url=base_url, params=params)
                else:
                    result = client.call(endpoint, params=params)
            except (ProviderAuthError, ProviderRiskControlError):
                raise
            except ProviderError as exc:
                text = str(exc)
                error_payload: dict[str, Any] = {"state": False, "error": text}
                if any(marker in text for marker in ("HTTP 401", "HTTP 403", "认证失败")):
                    error_payload["errno"] = 401
                mapped, is_auth = map_p115_error(error_payload, "账号信息获取")
                if is_auth:
                    raise ProviderAuthError(f"115 Cookie 已失效或登录超时: {mapped}") from exc
                return None
            except Exception:
                return None
            if not isinstance(result, dict):
                return {"state": True, "data": result}
            if result.get("state") is False:
                mapped, is_auth = map_p115_error(result, "账号信息获取")
                if is_auth:
                    raise ProviderAuthError(f"115 Cookie 已失效或登录超时: {mapped}")
                if is_risk_control_response(result):
                    raise ProviderRiskControlError(mapped, code=_error_code(result))
                return None
            return result

        profile: dict[str, Any] = {
            "nickname": "",
            "uid": "",
            "vip": False,
            "vip_known": False,
            "space_used": None,
            "space_total": None,
        }

        def merge(payload: Optional[dict[str, Any]]) -> None:
            if not payload:
                return
            parsed = self._account_profile(payload)
            if parsed["nickname"] and not profile["nickname"]:
                profile["nickname"] = parsed["nickname"]
            if parsed["uid"] and not profile["uid"]:
                profile["uid"] = parsed["uid"]
            if parsed["vip_known"] and not profile["vip_known"]:
                profile["vip"] = parsed["vip"]
                profile["vip_known"] = True
            if parsed["space_used"] is not None and profile["space_used"] is None:
                profile["space_used"] = parsed["space_used"]
            if parsed["space_total"] is not None and profile["space_total"] is None:
                profile["space_total"] = parsed["space_total"]

        # 1) 优先真实昵称 / VIP 来源：my.115.com nav
        merge(fetch(ENDPOINT_ACCOUNT_NAV, base_url=ACCOUNT_NAV_BASE))
        # 2) 通过数字 UID 兜底 home.115.com user_info
        uid_raw = profile.get("uid") or session.user_id or ""
        if not self._numeric_uid(uid_raw).isdigit() and session.credential is not None:
            try:
                cookie_fields = normalize_cookie_fields(session.credential.cookie or "")
                uid_raw = cookie_fields.get("UID") or uid_raw
            except Exception:
                pass
        uid_hint = self._numeric_uid(uid_raw)
        if uid_hint.isdigit():
            merge(fetch(ENDPOINT_ACCOUNT_HOME, base_url=ACCOUNT_HOME_BASE, params={"uid": uid_hint}))
        # 3) 旧 user/info 仅作为兼容兜底（新版可能只返回脱敏手机号）
        if not profile["nickname"] or not profile["vip_known"]:
            merge(fetch(ENDPOINT_ACCOUNT_INFO))

        uid = self._numeric_uid(profile.get("uid") or uid_raw or session.account_id)
        nickname = str(profile.get("nickname") or "")
        name = nickname or session.account_id
        vip = bool(profile["vip"])

        def apply_space(space_payload: Any) -> None:
            if not isinstance(space_payload, dict):
                return
            space_root = space_payload.get("data") if isinstance(space_payload.get("data"), dict) else space_payload
            space_info = space_root.get("space_info")
            if not isinstance(space_info, dict):
                space_info = space_root if ("all_total" in space_root or "all_use" in space_root) else {}
            if not space_info:
                space_info = space_root.get("space") if isinstance(space_root.get("space"), dict) else {}
            all_total = space_info.get("all_total") or space_info.get("total")
            all_use = space_info.get("all_use") or space_info.get("used")
            if isinstance(all_total, dict):
                profile["space_total"] = _to_int(all_total.get("size", all_total.get("total"))) or profile["space_total"]
            elif all_total is not None:
                profile["space_total"] = _to_int(all_total) or profile["space_total"]
            if isinstance(all_use, dict):
                profile["space_used"] = _to_int(all_use.get("size", all_use.get("used"))) or profile["space_used"]
            elif all_use is not None:
                profile["space_used"] = _to_int(all_use) or profile["space_used"]
            profile["space_used"] = _to_int(space_root.get("space_used")) or profile["space_used"]
            profile["space_total"] = _to_int(space_root.get("space_total")) or profile["space_total"]

        # 空间配额继续使用真实端点 files/index_info，失败时保留用户信息内的空间字段
        try:
            space_payload = self._call(
                ENDPOINT_SPACE_INFO,
                session=session,
                params={"count_space_nums": 0},
            )
            apply_space(space_payload)
        except Exception:
            pass
        return AccountInfo(
            account_id=session.account_id,
            provider=PROVIDER_ID,
            name=name,
            nickname=nickname or None,
            vip=vip,
            space_used=profile["space_used"],
            space_total=profile["space_total"],
            uid=uid,
        )

    # ------------------------------------------------------------------
    # 文件浏览
    # ------------------------------------------------------------------
    def list_dir(
        self,
        session: AuthSession,
        dir_id: str,
        *,
        cursor: Optional[str] = None,
        limit: int = 200,
    ) -> PageResult:
        offset = 0
        if cursor:
            try:
                offset = int(cursor)
            except (TypeError, ValueError):
                offset = 0
        payload = self._call(
            ENDPOINT_FILES,
            session=session,
            params={
                "cid": str(dir_id or "0"),
                "offset": offset,
                "limit": int(limit),
                "show_dir": 1,
            },
        )
        data = payload.get("data")
        container = data if isinstance(data, dict) else payload
        raw_items = data if isinstance(data, list) else container.get("data") or container.get("items") or container.get("files") or []
        items: list[CloudFile] = []
        for raw in raw_items:
            parsed = _parse_cloud_file(raw, parent_id=str(dir_id or "0"))
            if parsed is not None:
                items.append(parsed)
        total = _to_int(container.get("count") or payload.get("count"))
        next_offset = offset + len(items)
        next_cursor: Optional[str] = None
        if total is not None:
            if next_offset < total and items:
                next_cursor = str(next_offset)
        elif len(items) >= int(limit) and items:
            next_cursor = str(next_offset)
        return PageResult(items=items, next_cursor=next_cursor)

    @staticmethod
    def _is_dir_item(raw: Any) -> bool:
        if not isinstance(raw, dict):
            return False
        if raw.get("is_dir") is not None:
            return _to_bool(raw.get("is_dir"))
        if raw.get("file_type") is not None:
            return str(raw.get("file_type")) in {"1", "folder", "dir"}
        if raw.get("type") is not None:
            return str(raw.get("type")).lower() in {"1", "folder", "dir"}
        return (
            ("cid" in raw or "dir_id" in raw)
            and not raw.get("fid")
            and not raw.get("file_id")
            and raw.get("size") in (None, "")
            and raw.get("s") in (None, "")
        )

    @staticmethod
    def _normalize_dir_path(path: Any) -> str:
        segments = [seg for seg in str(path or "/").split("/") if seg]
        return "/" + "/".join(segments)

    @staticmethod
    def _extract_upstream_path_entries(payload: Any, container: Any) -> list[dict[str, str]]:
        """提取 115 /files 与 /natsort/files.php 响应体中的 path 祖先数组。"""
        candidates: list[Any] = []
        for source in (payload, container):
            if not isinstance(source, dict):
                continue
            candidates.append(source.get("path"))
            nested = source.get("data")
            if isinstance(nested, dict):
                candidates.append(nested.get("path"))
        raw_entries: Any = None
        for candidate in candidates:
            if isinstance(candidate, list):
                raw_entries = candidate
                break
        if not raw_entries:
            return []
        entries: list[dict[str, str]] = []
        for raw in raw_entries:
            if isinstance(raw, str):
                name = raw.strip().strip("/")
                if name:
                    entries.append({"id": "", "name": name})
                continue
            if not isinstance(raw, dict):
                continue
            raw_id = raw.get("cid")
            if raw_id in (None, ""):
                raw_id = raw.get("id")
            if raw_id in (None, ""):
                raw_id = raw.get("dir_id")
            id_str = str(raw_id).strip() if raw_id not in (None, "") else ""
            raw_name = raw.get("name") or raw.get("n") or raw.get("fn") or raw.get("file_name") or ""
            name_str = str(raw_name).strip().strip("/")
            # 根节点固定由调用方补齐，跳过上游重复的根条目
            if raw.get("is_root") is True or id_str == "0":
                continue
            if not id_str and not name_str:
                continue
            entries.append({"id": id_str, "name": name_str})
        return entries

    @classmethod
    def _build_breadcrumbs(
        cls,
        current_path: str,
        current_id: str,
        upstream_path: Optional[list[dict[str, str]]] = None,
    ) -> list[dict[str, str]]:
        current_id = str(current_id if current_id not in (None, "") else "0")
        normalized_path = cls._normalize_dir_path(current_path)
        segments = [seg for seg in normalized_path.split("/") if seg]
        crumbs: list[dict[str, str]] = [{"id": "0", "name": "根目录", "path": "/"}]
        if current_id == "0":
            return crumbs
        acc = ""
        used_current = False
        for entry in upstream_path or []:
            if not isinstance(entry, dict):
                continue
            entry_id = str(entry.get("id") or "").strip()
            if not entry_id or entry_id == "0":
                continue
            entry_name = str(entry.get("name") or "").strip().strip("/")
            if not entry_name:
                idx = len(crumbs) - 1
                entry_name = segments[idx] if idx < len(segments) else entry_id
            if entry_id == current_id and crumbs and crumbs[-1]["id"] == current_id:
                used_current = True
                continue
            acc = f"{acc}/{entry_name}"
            crumbs.append({"id": entry_id, "name": entry_name, "path": acc})
            if entry_id == current_id:
                used_current = True
        if not used_current:
            current_name = segments[-1] if segments else current_id
            if normalized_path != "/":
                crumb_path = normalized_path
            elif acc:
                crumb_path = f"{acc}/{current_name}"
            else:
                crumb_path = "/"
            crumbs.append({"id": current_id, "name": current_name, "path": crumb_path})
        return crumbs

    @staticmethod
    def _extract_file_items(payload: Any) -> tuple[list[Any], dict[str, Any]]:
        if not isinstance(payload, dict):
            return (payload if isinstance(payload, list) else []), {}
        data = payload.get("data")
        if isinstance(data, list):
            return data, payload
        if isinstance(data, dict):
            for key in ("data", "list", "items", "files"):
                value = data.get(key)
                if isinstance(value, list):
                    return value, data
            return [], data
        for key in ("list", "items", "files"):
            value = payload.get(key)
            if isinstance(value, list):
                return value, payload
        return [], payload

    @staticmethod
    def _is_sort_incompat(payload: Any) -> bool:
        if not isinstance(payload, dict):
            return False
        for key in ("errNo", "errno", "errcode", "code", "error_code"):
            value = payload.get(key)
            try:
                if value is not None and int(value) in FILES_SORT_INCOMPAT_CODES:
                    return True
            except (TypeError, ValueError):
                continue
        message = str(payload.get("message") or payload.get("msg") or payload.get("error") or "")
        return "排序" in message and ("不兼容" in message or "不支持" in message or "失败" in message)

    def list_dirs(
        self,
        account: Any,
        parent_id: str = "0",
        path: str = "/",
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        """纯 httpx 列举 115 目录（仅返回文件夹），兼容排序不兼容自动回退 aps。"""
        session = account
        if isinstance(account, AuthCredential):
            session = self.validate_auth(account)
        if not isinstance(session, AuthSession):
            session = AuthSession(provider=PROVIDER_ID, account_id=str(self.account_id), authenticated=bool(self.cookie))
        self._require_authenticated(session)
        try:
            offset_i = max(0, int(offset))
        except (TypeError, ValueError):
            offset_i = 0
        try:
            limit_i = max(1, min(500, int(limit)))
        except (TypeError, ValueError):
            limit_i = 200
        current_id = str(parent_id if parent_id not in (None, "") else "0")
        current_path = self._normalize_dir_path(path)
        params = {
            "aid": 1,
            "cid": current_id,
            "offset": offset_i,
            "limit": limit_i,
            "show_dir": 1,
            "nf": 1,
        }
        client = self._get_client()

        def _raw_call(endpoint: str, req_params: dict[str, Any]) -> dict[str, Any]:
            try:
                result = client.call(endpoint, params=req_params, method="GET")
            except (ProviderAuthError, ProviderRiskControlError, ProviderError):
                raise
            except Exception as exc:
                message = f"115 目录列举失败: {type(exc).__name__}: {exc}"
                if "timeout" in type(exc).__name__.lower() or "超时" in str(exc):
                    message = f"115 目录列举网络超时: {type(exc).__name__}: {exc}"
                raise ProviderError(message) from exc
            return result if isinstance(result, dict) else {"state": True, "data": result}

        try:
            payload = _raw_call(ENDPOINT_FILES, params)
        except ProviderAuthError:
            raise
        except ProviderRiskControlError as exc:
            raise ProviderRiskControlError(f"115 目录列举触发风控: {exc}", code=getattr(exc, "code", None)) from exc
        except ProviderError as exc:
            if "HTTP 405" in str(exc) or "排序" in str(exc):
                payload = {"state": False, "errNo": 20130827, "error": str(exc)}
            else:
                raise ProviderError(str(exc)) from exc

        if self._is_sort_incompat(payload):
            try:
                payload = _raw_call(APS_FILES_URL, {**params, "record_open_time": 1})
            except ProviderRiskControlError as exc:
                raise ProviderRiskControlError(f"115 目录列举触发风控: {exc}", code=getattr(exc, "code", None)) from exc
            except ProviderAuthError:
                raise
            except ProviderError as exc:
                raise ProviderError(f"115 排序回退接口失败: {exc}") from exc

        if isinstance(payload, dict) and (payload.get("state") is False or _payload_has_error(payload)):
            mapped, is_auth = map_p115_error(payload, "目录列举")
            if is_risk_control_response(payload):
                raise ProviderRiskControlError(mapped, code=_error_code(payload))
            if is_auth:
                raise ProviderAuthError(mapped)
            raise ProviderError(mapped)

        raw_items, container = self._extract_file_items(payload)
        upstream_path_entries = self._extract_upstream_path_entries(payload, container)
        breadcrumbs = self._build_breadcrumbs(current_path, current_id, upstream_path_entries)
        if current_id != "0" and breadcrumbs and breadcrumbs[-1].get("id") == current_id:
            if upstream_path_entries or current_path == "/":
                current_path = self._normalize_dir_path(breadcrumbs[-1].get("path") or current_path)
        if current_id == "0":
            parent_id = "0"
        elif len(breadcrumbs) >= 2 and breadcrumbs[-2].get("id"):
            parent_id = str(breadcrumbs[-2]["id"])
            if parent_id == current_id:
                parent_id = "0"
        else:
            parent_id = "0"
        dirs: list[dict[str, Any]] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            if not self._is_dir_item(raw):
                continue
            parsed = _parse_cloud_file(raw, provider=PROVIDER_ID, parent_id=current_id, path=current_path)
            if parsed is None:
                continue
            dir_id = str(parsed.file_id)
            dir_name = str(parsed.name or "")
            dir_path = f"/{dir_name}" if current_path == "/" else f"{current_path.rstrip('/')}/{dir_name}"
            dirs.append({
                "id": dir_id,
                "cid": dir_id,
                "name": dir_name,
                "path": dir_path,
                "parent_id": current_id,
            })
        total = _to_int(payload.get("count")) if isinstance(payload, dict) else None
        if total is None:
            total = _to_int(container.get("count"))
        if total is None:
            total = len(raw_items)
        raw_len = len(raw_items)
        has_more = (offset_i + raw_len) < total if total is not None else (raw_len >= limit_i)
        return {
            "current_id": current_id,
            "current_path": current_path,
            "parent_id": parent_id,
            "breadcrumbs": breadcrumbs,
            "dirs": dirs,
            "total": total,
            "has_more": bool(has_more),
            "offset": offset_i,
            "limit": limit_i,
        }

    def stat(self, session: AuthSession, file_id: str) -> Optional[CloudFile]:
        try:
            payload = self._call(
                ENDPOINT_FILE_INFO,
                session=session,
                params={"file_id": str(file_id), "cid": str(file_id)},
            )
        except ProviderError:
            return None
        data = payload.get("data")
        if isinstance(data, list):
            data = data[0] if data else None
        if isinstance(data, dict):
            if data.get("file_id") or data.get("fid") or data.get("cid") or data.get("id") is not None:
                return _parse_cloud_file(data)
            nested = data.get("file") or data.get("info")
            if isinstance(nested, dict):
                return _parse_cloud_file(nested)
        elif isinstance(payload.get("file"), dict):
            return _parse_cloud_file(payload["file"])
        return None

    @staticmethod
    def _extract_getid(payload: Any) -> str:
        """从 files/getid 响应中提取目录 cid（兼容顶层与 data 包装）。"""
        if not isinstance(payload, dict):
            return ""
        containers: list[Any] = [payload]
        data = payload.get("data")
        if isinstance(data, dict):
            containers.insert(0, data)
        elif isinstance(data, list) and data and isinstance(data[0], dict):
            containers.insert(0, data[0])
        for container in containers:
            if not isinstance(container, dict):
                continue
            for key in ("id", "cid", "file_id", "fid"):
                value = container.get(key)
                if value not in (None, ""):
                    return str(value)
        return ""

    def find_by_path(self, session: AuthSession, remote_path: str) -> Optional[CloudFile]:
        """按远端路径解析文件/目录：优先 files/getid，失败时从根逐级查找兜底。"""
        path = self._normalize_dir_path(remote_path)
        if path == "/":
            return CloudFile(
                provider=PROVIDER_ID,
                file_id="0",
                parent_id=None,
                name="/",
                is_dir=True,
                path="/",
            )
        cid = ""
        try:
            payload = self._call(
                ENDPOINT_FILES_GETID,
                session=session,
                params={"path": path},
            )
            cid = self._extract_getid(payload)
        except (ProviderAuthError, ProviderRiskControlError):
            raise
        except ProviderError:
            cid = ""
        if cid:
            info = self.stat(session, cid)
            if info is not None:
                info.path = info.path or path
                return info
            name = path.rsplit("/", 1)[-1]
            return CloudFile(
                provider=PROVIDER_ID,
                file_id=cid,
                parent_id=None,
                name=name,
                is_dir=True,
                path=path,
            )
        # getid 未命中（如文件或接口异常）：从根目录逐级 files?cid=... 查找
        segments = [seg for seg in path.split("/") if seg]
        current_id = "0"
        parent_id = "0"
        for idx, segment in enumerate(segments):
            matched: Optional[CloudFile] = None
            cursor: Optional[str] = None
            while True:
                try:
                    page = self.list_dir(session, current_id, cursor=cursor, limit=200)
                except (ProviderAuthError, ProviderRiskControlError):
                    raise
                except Exception:
                    return None
                for item in list(getattr(page, "items", None) or []):
                    if str(getattr(item, "name", "") or "") == segment:
                        matched = item
                        break
                if matched is not None:
                    break
                next_cursor = getattr(page, "next_cursor", None)
                if not next_cursor or next_cursor == cursor:
                    break
                cursor = str(next_cursor)
            if matched is None:
                return None
            if idx == len(segments) - 1:
                matched.parent_id = str(current_id)
                matched.path = matched.path or path
                return matched
            if not bool(matched.is_dir):
                return None
            parent_id = current_id
            current_id = str(matched.file_id)
        return None

    @staticmethod
    def _extract_download_url(payload: Any) -> str:
        """从下载接口响应（顶层 / data / 解密后 JSON）提取 file_url。"""
        if isinstance(payload, str):
            text = payload.strip()
            if text.startswith(("http://", "https://")):
                return text
            return ""
        if isinstance(payload, dict):
            for key in ("file_url", "download_url", "url"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip().startswith(("http://", "https://")):
                    return value.strip()
            data = payload.get("data")
            if data is not None:
                found = P115Provider._extract_download_url(data)
                if found:
                    return found
            for key, value in payload.items():
                if key in {"headers", "file_name", "name", "pickcode", "pick_code", "sha1"}:
                    continue
                if isinstance(value, (dict, list)):
                    found = P115Provider._extract_download_url(value)
                    if found:
                        return found
            return ""
        if isinstance(payload, list):
            for item in payload:
                found = P115Provider._extract_download_url(item)
                if found:
                    return found
        return ""

    @staticmethod
    def _extract_cookies_from_headers(headers: Optional[dict[str, Any]]) -> tuple[dict[str, str], str]:
        cookies: dict[str, str] = {}
        if not isinstance(headers, dict):
            return cookies, ""
        for key, value in headers.items():
            if str(key).lower() != "set-cookie":
                continue
            text = str(value or "")
            # 优先匹配 115 标准的 32hex=32hex 下载校验 Cookie
            for match in _SET_COOKIE_RE.finditer(text):
                pair = match.group(1)
                name, _, cookie_value = pair.partition("=")
                if name and cookie_value:
                    cookies[name] = cookie_value
            # 兼容普通 Set-Cookie（含多个逗号拼接的 Set-Cookie 头）
            for chunk in re.split(r",(?=\s*[A-Za-z0-9_-]+=)", text):
                first = chunk.split(";", 1)[0].strip()
                if "=" not in first:
                    continue
                name, _, cookie_value = first.partition("=")
                name = name.strip()
                cookie_value = cookie_value.strip()
                if name and cookie_value and name not in cookies:
                    cookies[name] = cookie_value
        cookie_header = "; ".join(f"{name}={value}" for name, value in cookies.items())
        return cookies, cookie_header

    def get_direct_link(
        self,
        session: AuthSession,
        file: CloudFile,
        *,
        user_agent: Optional[str] = None,
    ) -> DirectLink:
        """通过 115 客户端官方加密下载接口获取支持纯 302 的 CDN 播放地址。

        使用与 P115StrmHelper 等成熟实现一致的 ``android/2.0/ufile/download``
        接口：请求体以 115 RSA 协议加密 ``{"pick_code": ...}``，并按调用方实际
        播放器 User-Agent 取链。返回的 CDN 地址绑定该 UA 但不依赖 115 登录
        Cookie，客户端可仅凭 302 Location + 相同 UA + Range 直连 115 CDN。
        无法取得直连地址时明确抛出错误，绝不静默回退到 NAS 服务端代理。
        """
        self._require_authenticated(session)
        ua = str(user_agent or self.user_agent or DEFAULT_USER_AGENT).strip() or DEFAULT_USER_AGENT
        pickcode = str(getattr(file, "pickcode", "") or "").strip()
        if not pickcode and getattr(file, "file_id", None):
            # 旧资产缺少 pickcode 时尝试通过既有 stat 接口补齐，不发起任何绕过请求
            try:
                stat_result = self.stat(session, str(file.file_id))
            except Exception:
                stat_result = None
            if stat_result is not None and getattr(stat_result, "pickcode", None):
                pickcode = str(stat_result.pickcode or "").strip()
        if not pickcode:
            raise ProviderError("115 直链缺少 pickcode，无法通过官方客户端接口签发 302 播放地址")

        client = self._get_client()
        plain = json.dumps(
            {"pick_code": pickcode},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        try:
            encrypted = rsa_encrypt(plain)
        except Exception as exc:
            raise ProviderError(f"115 直链请求加密失败: {type(exc).__name__}: {exc}") from exc
        if isinstance(encrypted, (bytes, bytearray)):
            encrypted_text = bytes(encrypted).decode("ascii")
        else:
            encrypted_text = str(encrypted)
        request_kwargs: dict[str, Any] = {
            "method": "POST",
            "data": {"data": encrypted_text},
            "headers": {"User-Agent": ua},
            "base_url": ANDROID_DOWNLOAD_BASE,
        }
        payload: dict[str, Any]
        if hasattr(client, "call_with_headers"):
            try:
                payload, _resp_headers = client.call_with_headers(ENDPOINT_ANDROID_DOWNLOAD, **request_kwargs)
            except TypeError:
                payload = client.call(ENDPOINT_ANDROID_DOWNLOAD, **request_kwargs)
        else:
            payload = client.call(ENDPOINT_ANDROID_DOWNLOAD, **request_kwargs)
        if not isinstance(payload, dict):
            payload = {"state": True, "data": payload}

        failure_code = None
        for key in ("errno", "errNo", "errcode", "msg_code", "code", "error_code"):
            raw_code = payload.get(key)
            if raw_code in (None, ""):
                continue
            try:
                number = int(str(raw_code).strip())
            except (TypeError, ValueError):
                continue
            if number != 0:
                failure_code = number
                break
        if payload.get("state") is False or failure_code is not None:
            message = str(
                payload.get("message")
                or payload.get("msg")
                or payload.get("error")
                or "Android 客户端下载接口返回失败"
            )
            auth_message, is_auth_error = map_p115_error(payload, "直链接口")
            if failure_code is not None and str(failure_code) not in message:
                message = f"{message}（errno={failure_code}）"
            if is_auth_error:
                raise ProviderAuthError(auth_message)
            raise ProviderError(f"115 直链接口失败: {message}")

        raw_data = payload.get("data")
        parsed_data: Any = raw_data
        decrypt_error: Optional[Exception] = None
        if isinstance(raw_data, str):
            text = raw_data.strip()
            if not text:
                parsed_data = {}
            elif text.startswith(("http://", "https://")):
                parsed_data = {"url": text}
            elif text.startswith(("{", "[")):
                try:
                    parsed_data = json.loads(text)
                except Exception as exc:
                    decrypt_error = exc
                    parsed_data = {}
            else:
                try:
                    decrypted = rsa_decrypt(text)
                    decoded_text = decrypted.decode("utf-8", errors="replace").strip()
                    parsed_data = json.loads(decoded_text)
                except Exception as exc:
                    decrypt_error = exc
                    parsed_data = {}
        if not isinstance(parsed_data, (dict, list)):
            parsed_data = {}

        url = self._extract_download_url({"data": parsed_data})
        if not url:
            url = self._extract_download_url(payload)
        if not url:
            if decrypt_error is not None:
                raise ProviderError(
                    f"115 直链响应解密校验失败: {type(decrypt_error).__name__}: {decrypt_error}"
                )
            raise ProviderError("115 直链接口未返回下载地址")
        parsed_url = urlsplit(url)
        if parsed_url.scheme != "https" or not parsed_url.netloc:
            raise ProviderError("115 直链接口返回了非 HTTPS 播放地址，拒绝明文降级")

        data_container: dict[str, Any] = parsed_data if isinstance(parsed_data, dict) else {}
        expires_at: Optional[int] = None
        for key in ("expires_at", "expire", "expire_time", "file_expire_time"):
            candidate = data_container.get(key)
            if candidate not in (None, ""):
                expires_at = _to_int(candidate)
                if expires_at is not None:
                    break
        if expires_at is None:
            query = dict(parse_qsl(parsed_url.query))
            if query.get("t"):
                expires_at = _to_int(query.get("t"))
        # 返回的地址按播放器 UA 绑定，但不需要也不携带 115 登录 Cookie，
        # 因此客户端可直接 302 跟随并由 115 CDN 返回 206，PanHub 侧不做流量中转。
        return DirectLink(
            url=url,
            expires_at=expires_at,
            user_agent=ua,
            headers={"User-Agent": ua},
            cookies={},
            requires_proxy=False,
        )

    # ------------------------------------------------------------------
    # 扫码 / 签到 / 增量事件
    # ------------------------------------------------------------------
    def generate_qr(self) -> QRCodeSession:
        return self._get_auth_manager().generate_qr(account_id=self.account_id)

    def poll_qr(self, session_id: str) -> QRCodeSession:
        session = self._get_auth_manager().poll_qr(session_id, account_id=self.account_id)
        if session.status == "confirmed" and session.credential is not None:
            self.cookie = session.credential.cookie or ""
            if self._client is not None and hasattr(self._client, "set_cookie") and self.cookie:
                self._client.set_cookie(self.cookie)
        return session

    def checkin(self, session: AuthSession) -> CheckinResult:
        if not session.authenticated:
            return CheckinResult(
                account_id=session.account_id,
                success=False,
                message="会话未认证，无法签到",
                checked_at=int(time.time()),
            )
        cookie = session.credential.cookie if session.credential else self.cookie
        return self._get_checkin_service().perform_checkin(
            session.account_id,
            client=self._get_client(),
            session=session,
            cookie=cookie,
            notify=False,
        )

    @staticmethod
    def _map_behavior_event_type(raw_type: Any) -> str:
        """将 115 behavior/detail 数字或字符串 type 映射为标准事件类型。"""
        if isinstance(raw_type, bool):
            return "unknown"
        if isinstance(raw_type, (int, float)) or str(raw_type or "").strip().isdigit():
            try:
                number = int(raw_type)
                return _BEHAVIOR_TYPE_MAP.get(number, "unknown")
            except (TypeError, ValueError):
                pass
        text = str(raw_type or "").strip().lower()
        mapping = {
            "upload_file": "create",
            "upload_image_file": "create",
            "receive_files": "create",
            "new_folder": "create",
            "copy_folder": "create",
            "copy_file": "create",
            "delete_file": "delete",
            "move_file": "move",
            "move_image_file": "move",
            "folder_rename": "rename",
            "file_rename": "rename",
            "folder_label": "update",
        }
        if text in mapping:
            return mapping[text]
        if text in {"create", "delete", "move", "rename", "update", "browse"}:
            return text
        return text or "unknown"

    @staticmethod
    def _parse_cursor_offset(
        cursor: Optional[str],
        since: Optional[int],
    ) -> tuple[int, bool, Optional[int], Optional[int]]:
        """解析游标；返回 (offset, is_continuation, original_watermark, running_latest)。

        游标格式 ``off:<offset>:<original_since>:<latest>`` 同时携带原始时间水位与当前
        推进水位，确保跨页/中断恢复时仍按原始水位过滤且最终水位不倒退。
        """
        text = str(cursor or "").strip()
        if not text:
            return 0, False, None, None
        if text.startswith(("off:", "offset:")):
            parts = text.split(":")
            try:
                offset = max(0, int(parts[1]))
            except (TypeError, ValueError, IndexError):
                return 0, False, None, None
            original = None
            latest = None
            if len(parts) > 2 and str(parts[2]).strip().isdigit():
                original = int(str(parts[2]).strip())
            if len(parts) > 3 and str(parts[3]).strip().isdigit():
                latest = int(str(parts[3]).strip())
            return offset, True, original, latest
        if text.lower().startswith("watermark:"):
            _, _, value = text.partition(":")
            try:
                return 0, False, int(value), int(value)
            except (TypeError, ValueError):
                return 0, False, None, None
        if text.isdigit():
            # 纯数字游标代表时间水位（兼容历史同步游标）
            number = int(text)
            if since is not None and number == int(since):
                return 0, False, None, number
            return 0, False, number, number
        return 0, False, None, None

    def list_changes(
        self,
        session: AuthSession,
        *,
        since: Optional[int] = None,
        cursor: Optional[str] = None,
        limit: int = 100,
    ) -> ChangePage:
        """拉取 115 操作明细（behavior/detail），按时间水位 + offset 实现增量分页。"""
        offset, is_continuation, cursor_watermark, cursor_latest = self._parse_cursor_offset(cursor, since)
        original_since = cursor_watermark if cursor_watermark is not None else since
        cursor_text = str(cursor or "").strip()
        # 纯数字/watermark 游标代表上一轮已完成水位：本轮按“已处理到该秒（含）”做排他边界，
        # 避免 occurred == cursor 的同秒事件永久重放；off: 分页续传仍保持包含原始水位语义。
        plain_cursor_exclusive = bool(cursor_text) and (
            cursor_text.isdigit() or cursor_text.lower().startswith("watermark:")
        )
        boundary_skipped = False
        latest_candidates = [value for value in (cursor_latest, since, original_since) if value is not None]
        running_latest = max(latest_candidates) if latest_candidates else None
        try:
            page_limit = max(1, min(1000, int(limit or 100)))
        except (TypeError, ValueError):
            page_limit = 100
        max_offset = 10000
        if offset >= max_offset:
            return ChangePage(items=[], next_cursor=None, has_more=False, latest_time=original_since)
        params: dict[str, Any] = {"limit": page_limit, "offset": offset}
        payload = self._call(
            ENDPOINT_BEHAVIOR_DETAIL,
            session=session,
            params=params,
        )
        data = payload.get("data")
        container = data if isinstance(data, dict) else payload
        raw_events: Any = None
        if isinstance(data, list):
            raw_events = data
        else:
            for key in ("list", "items", "events", "data"):
                value = container.get(key) if isinstance(container, dict) else None
                if isinstance(value, list):
                    raw_events = value
                    break
        if not isinstance(raw_events, list):
            raw_events = []

        events: list[ChangeEvent] = []
        latest = running_latest
        reached_watermark = False
        for raw in raw_events:
            if not isinstance(raw, dict):
                continue
            occurred = _to_int(
                raw.get("update_time")
                or raw.get("create_time")
                or raw.get("time")
                or raw.get("t")
            )
            if original_since is not None and occurred is not None:
                threshold = int(original_since)
                if plain_cursor_exclusive:
                    if occurred <= threshold:
                        if occurred == threshold:
                            boundary_skipped = True
                        reached_watermark = True
                        continue
                elif occurred < threshold:
                    reached_watermark = True
                    continue
            if occurred is not None and (latest is None or occurred > latest):
                latest = occurred
            event_type = self._map_behavior_event_type(raw.get("type"))
            file_id = raw.get("file_id", raw.get("fid", raw.get("cid", raw.get("id"))))
            if file_id in (None, ""):
                file_id = raw.get("file_id")
            is_dir_raw = raw.get("is_dir")
            if is_dir_raw is None:
                file_type = raw.get("file_type")
                if file_type is not None:
                    # 115 behavior/detail 中 file_type=0 表示目录、1 表示文件；
                    # 同时兼容上游直接返回 folder/dir/file 字符串的场景。
                    if isinstance(file_type, bool):
                        is_dir = file_type
                    elif isinstance(file_type, (int, float)):
                        is_dir = int(file_type) == 0
                    else:
                        type_text = str(file_type).strip().lower()
                        if type_text in {"0", "folder", "dir", "directory"}:
                            is_dir = True
                        elif type_text in {"1", "file"}:
                            is_dir = False
                        else:
                            is_dir = False
                else:
                    is_dir = None
            else:
                is_dir = _to_bool(is_dir_raw)
            raw_remote_path = raw.get("remote_path") or raw.get("path") or raw.get("file_path")
            if not raw_remote_path:
                parent_path = raw.get("parent_path") or raw.get("dir_path") or raw.get("folder_path")
                raw_name = raw.get("file_name") or raw.get("name")
                if parent_path and raw_name:
                    raw_remote_path = f"{str(parent_path).rstrip('/')}/{raw_name}"
            event_id = raw.get("id")
            if event_id in (None, ""):
                event_id = raw.get("event_id")
            events.append(
                ChangeEvent(
                    provider=PROVIDER_ID,
                    account_id=session.account_id,
                    event_type=event_type,
                    file_id=str(file_id) if file_id not in (None, "") else None,
                    parent_id=str(raw["parent_id"]) if raw.get("parent_id") not in (None, "") else None,
                    name=raw.get("file_name") or raw.get("name"),
                    remote_path=raw_remote_path,
                    is_dir=is_dir,
                    size=_to_int(raw.get("file_size", raw.get("size", raw.get("s")))),
                    occurred_at=occurred,
                    event_id=str(event_id) if event_id not in (None, "") else None,
                    payload=raw,
                )
            )

        count_raw = container.get("count") if isinstance(container, dict) else None
        count = _to_int(count_raw)
        next_offset = offset + len(raw_events)
        next_page_flag = bool(container.get("next_page")) if isinstance(container, dict) else False
        has_more = bool(next_page_flag and raw_events) and not reached_watermark
        if has_more and count is not None and next_offset >= count:
            has_more = False
        if has_more and next_offset >= max_offset:
            has_more = False
        next_cursor: Optional[str]
        if has_more:
            original_text = str(original_since) if original_since is not None else ""
            latest_text = str(latest) if latest is not None else ""
            next_cursor = f"off:{next_offset}:{original_text}:{latest_text}"
        elif latest is not None:
            next_cursor = str(latest)
            if (
                boundary_skipped
                and original_since is not None
                and int(latest) <= int(original_since)
            ):
                next_cursor = str(int(original_since) + 1)
        elif cursor:
            next_cursor = str(cursor)
        else:
            next_cursor = None
        return ChangePage(
            items=events,
            next_cursor=next_cursor,
            has_more=has_more,
            latest_time=latest,
        )

    # ------------------------------------------------------------------
    # Phase 2：分享预览与转存
    # ------------------------------------------------------------------
    def _bind_session_cookie(self, session: AuthSession) -> None:
        self._require_authenticated(session)
        credential = getattr(session, "credential", None)
        cookie = getattr(credential, "cookie", None)
        if cookie:
            self.cookie = cookie
            if self._client is not None and hasattr(self._client, "set_cookie"):
                self._client.set_cookie(cookie)

    def _share_service(self) -> P115ShareService:
        return P115ShareService(self._get_client(), user_agent=self.user_agent)

    def preview_share(
        self,
        session: AuthSession,
        source_url: str,
        receive_code: str = "",
        cid: str = "",
    ) -> ShareSnapshot:
        """解析分享链接并返回 115 share/snap 快照，供上层转存预览调用。

        传入 ``cid`` 时展开分享内对应子目录（用于订阅增量追更检查分享文件列表）。
        """
        self._bind_session_cookie(session)
        share_code, password = P115ShareService.parse_link(source_url, receive_code)
        return self._share_service().snapshot(share_code, password, cid=cid)

    def _resolve_target_dir_id(self, session: AuthSession, source: TransferRequest) -> str:
        target_dir_id = getattr(source, "target_dir_id", None)
        if target_dir_id not in (None, ""):
            return str(target_dir_id)
        raw_path = getattr(source, "target_path", None)
        path = str(raw_path or "").strip()
        if not path or path == "/":
            return "0"
        found = self.find_by_path(session, path)
        if found is None:
            raise ProviderError(f"目标目录不存在: {path}")
        if not found.is_dir:
            raise ProviderError(f"目标路径不是目录: {path}")
        return str(found.file_id)

    def transfer(self, session: AuthSession, source: TransferRequest) -> TransferResult:
        """解析分享链接并逐个 file_id 转存到目标目录。

        - ``target_dir_id`` 优先，否则通过 ``find_by_path(target_path)`` 解析；
          根路径 ``/`` 对应 ``"0"``，目录不存在抛 ``ProviderError``；
        - ``create_subdir`` 且提供 ``subdir_name``（或 ``title``）时安全创建/定位子目录；
        - ``file_ids`` 为空时使用 share/snap 根条目全部 file_id；
        - 部分失败返回 ``success=False`` 并保留已成功文件；风控/认证错误直接透传。
        """
        self._bind_session_cookie(session)
        source_url = getattr(source, "source_url", "") or ""
        receive_code = getattr(source, "receive_code", "") or ""
        share_code, password = P115ShareService.parse_link(source_url, receive_code)
        service = self._share_service()
        snapshot = service.snapshot(share_code, password)

        # v0.9.1：分享快照 ISO 过滤（绝不转存 .iso；混有时只保留正常视频）
        iso_ids: set[str] = set()
        video_ids: list[str] = []
        for item in snapshot.files:
            if bool(item.get("is_dir")):
                continue
            fid = str(item.get("file_id") or "")
            name = str(item.get("name") or "")
            if not fid or not name:
                continue
            if is_iso_filename(name) or is_iso_resource(name):
                iso_ids.add(fid)
            elif is_video_filename(name):
                if fid not in video_ids:
                    video_ids.append(fid)
        if iso_ids and not video_ids:
            logger.info(
                "[PanHub] 跳过 ISO 格式资源: share_code=%s iso_files=%d",
                share_code, len(iso_ids),
            )
            return TransferResult(
                success=False,
                transferred=[],
                message="跳过 ISO 格式资源：分享内仅包含 .iso 文件",
            )
        raw_file_ids = [
            str(fid) for fid in (getattr(source, "file_ids", None) or [])
            if fid not in (None, "")
        ]
        file_ids = list(raw_file_ids)
        if iso_ids:
            if file_ids:
                filtered_ids = [fid for fid in file_ids if fid not in iso_ids]
                if not filtered_ids:
                    logger.info(
                        "[PanHub] 跳过 ISO 格式资源: share_code=%s selected_only_iso=true",
                        share_code,
                    )
                    return TransferResult(
                        success=False,
                        transferred=[],
                        message="跳过 ISO 格式资源：所选文件均为 .iso",
                    )
                file_ids = filtered_ids
            else:
                file_ids = list(video_ids)
            logger.info(
                "[PanHub] 跳过 ISO 格式资源并过滤混合分享: share_code=%s "
                "iso_files=%d retained_files=%d",
                share_code, len(iso_ids), len(file_ids),
            )
        target_dir_id = self._resolve_target_dir_id(session, source)

        create_subdir = bool(getattr(source, "create_subdir", False))
        subdir_name = str(getattr(source, "subdir_name", "") or getattr(source, "title", "") or "").strip()
        if create_subdir and subdir_name:
            target_dir_id = service.ensure_subdir(target_dir_id, subdir_name)

        if not file_ids:
            file_ids = [
                str(item.get("file_id"))
                for item in snapshot.files
                if item.get("file_id") not in (None, "")
                and str(item.get("file_id")) not in iso_ids
            ]
        if not file_ids:
            return TransferResult(
                success=False,
                transferred=[],
                message="分享中未找到可转存的文件",
            )

        try:
            transferred = service.receive(
                share_code,
                password,
                file_ids,
                target_dir_id,
                session=session,
            )
        except P115TransferError as exc:
            return TransferResult(
                success=False,
                transferred=list(getattr(service, "last_transferred", []) or []),
                message=str(exc),
            )

        # 用快照补全上游未返回的文件名/大小
        snapshot_map = {
            str(item.get("file_id")): item
            for item in snapshot.files
            if item.get("file_id") not in (None, "")
        }
        for cloud_file in transferred:
            entry = snapshot_map.get(str(cloud_file.file_id))
            if not entry:
                continue
            if not cloud_file.name:
                cloud_file.name = str(entry.get("name") or "")
            if cloud_file.size is None:
                cloud_file.size = int(entry.get("size_bytes") or 0)

        errors = list(getattr(service, "last_errors", []) or [])
        if errors:
            detail = "; ".join(
                f"{item.get('file_id')}: {item.get('message')}" for item in errors
            )
            return TransferResult(
                success=False,
                transferred=transferred,
                message=f"部分文件转存失败（{len(errors)}/{len(file_ids)}）: {detail}",
            )
        return TransferResult(
            success=True,
            transferred=transferred,
            message=f"成功转存 {len(transferred)} 个文件",
        )

    # ------------------------------------------------------------------
    # Phase 3：安全删除（回收站）与级联删除支撑
    # ------------------------------------------------------------------
    def delete_files(
        self,
        account: Any,
        file_ids: Sequence[str],
        *,
        to_recycle: bool = True,
    ) -> dict[str, Any]:
        """分批调用 115 ``rb/delete`` 删除文件（默认移入回收站，绝不清空回收站）。"""
        if isinstance(account, AuthCredential):
            session = self.validate_auth(account)
        elif isinstance(account, AuthSession):
            session = account
        else:
            session = AuthSession(
                provider=PROVIDER_ID,
                account_id=str(self.account_id),
                authenticated=bool(self.cookie),
            )
        self._require_authenticated(session)
        cleaned_ids: list[str] = []
        seen: set[str] = set()
        for raw_id in file_ids or []:
            text = str(raw_id).strip() if raw_id is not None else ""
            if not text or text in seen:
                continue
            seen.add(text)
            cleaned_ids.append(text)
        if not cleaned_ids:
            return {
                "success": True,
                "provider": PROVIDER_ID,
                "to_recycle": True,
                "requested_to_recycle": bool(to_recycle),
                "deleted_ids": [],
                "failed": {},
                "message": "无待删除文件",
            }
        deleted_ids: list[str] = []
        failed: dict[str, str] = {}
        last_error = ""
        client = self._get_client()
        batch_size = 50
        for offset in range(0, len(cleaned_ids), batch_size):
            batch = cleaned_ids[offset : offset + batch_size]
            data: dict[str, Any] = {f"fid[{idx}]": fid for idx, fid in enumerate(batch)}
            data["ignore_warn"] = 1
            try:
                payload = client.call(ENDPOINT_RB_DELETE, method="POST", data=data)
            except (ProviderAuthError, ProviderRiskControlError):
                raise
            except Exception as exc:
                text = f"{type(exc).__name__}: {exc}"
                if any(marker in text for marker in ("HTTP 401", "HTTP 403", "认证失败")):
                    mapped, _ = map_p115_error({"state": False, "errno": 401, "error": text}, "删除文件")
                    raise ProviderAuthError(f"115 Cookie 已失效或登录超时: {mapped}") from exc
                mapped, is_auth = map_p115_error({"state": False, "error": text}, "删除文件")
                if is_auth:
                    raise ProviderAuthError(mapped) from exc
                last_error = mapped
                for fid in batch:
                    failed[fid] = mapped
                continue
            if not isinstance(payload, dict):
                payload = {"state": True, "data": payload}
            if payload.get("state") is False or _payload_has_error(payload):
                mapped, is_auth = map_p115_error(payload, "删除文件")
                if is_risk_control_response(payload):
                    raise ProviderRiskControlError(mapped, code=_error_code(payload))
                if is_auth:
                    raise ProviderAuthError(mapped)
                last_error = mapped
                for fid in batch:
                    failed[fid] = mapped
                continue
            deleted_ids.extend(batch)
        success = bool(deleted_ids) and not failed
        if success:
            message = f"已删除 {len(deleted_ids)} 个文件"
            if not to_recycle:
                message += "（115 网盘仅支持安全移入回收站，已移入回收站）"
        elif deleted_ids:
            message = f"部分删除成功：成功 {len(deleted_ids)} 个，失败 {len(failed)} 个: {last_error}"
        else:
            message = last_error or "删除文件失败"
        return {
            "success": success,
            "provider": PROVIDER_ID,
            "to_recycle": True,
            "requested_to_recycle": bool(to_recycle),
            "deleted_ids": deleted_ids,
            "failed": failed,
            "message": message,
        }

    def delete_to_recycle(
        self,
        session: AuthSession,
        file_ids: Sequence[str],
        *,
        dry_run: bool = False,
    ) -> DeleteResult:
        """删除到回收站：dry_run 仅校验认证不发起网络请求。"""
        self._require_authenticated(session)
        if dry_run:
            return DeleteResult(
                success=True,
                deleted_ids=[str(x) for x in file_ids if str(x or "").strip()],
                failed={},
            )
        result = self.delete_files(session, file_ids, to_recycle=True)
        return DeleteResult(
            success=bool(result.get("success")),
            deleted_ids=[str(x) for x in (result.get("deleted_ids") or [])],
            failed=dict(result.get("failed") or {}),
        )
