# SPDX-License-Identifier: GPL-3.0-or-later
"""115 网盘 CloudProvider 实现，串联 client / auth / checkin。"""
from __future__ import annotations

import time
from typing import Any, ClassVar, Optional, Sequence

try:
    from ...core.models import (
        AccountInfo, AuthCredential, AuthSession, ChangeEvent, ChangePage, CheckinResult,
        CloudFile, DeleteResult, DirectLink, PageResult, ProviderCapabilities,
        QRCodeSession, TransferRequest, TransferResult,
    )
    from ...core.provider import CloudProvider, ProviderAuthError, ProviderError
except ImportError:  # pragma: no cover
    from core.models import (
        AccountInfo, AuthCredential, AuthSession, ChangeEvent, ChangePage, CheckinResult,
        CloudFile, DeleteResult, DirectLink, PageResult, ProviderCapabilities,
        QRCodeSession, TransferRequest, TransferResult,
    )
    from core.provider import CloudProvider, ProviderAuthError, ProviderError
from .auth import P115QRLoginManager, normalize_cookie_fields, validate_cookie_credential
from .checkin import P115CheckinService
from .client import DEFAULT_USER_AGENT, P115RateLimitedClient, get_sdk_status
from .transfer import P115ShareService, P115TransferError, ShareSnapshot

PROVIDER_ID = "p115"
ENDPOINT_FILES = "files"
ENDPOINT_FILE_INFO = "files/get_info"
ENDPOINT_FIND_BY_PATH = "files/find_by_path"
ENDPOINT_DOWNLOAD = "files/download"
ENDPOINT_ACCOUNT_INFO = "users/info"
ENDPOINT_LIFE_EVENTS = "life/list"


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
            delete_to_recycle=False,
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

    def get_account_info(self, session: AuthSession) -> AccountInfo:
        payload = self._call(ENDPOINT_ACCOUNT_INFO, session=session)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        uid = str(data.get("user_id") or data.get("uid") or session.user_id or session.account_id)
        nickname = data.get("nickname") or data.get("user_name") or data.get("name")
        name = str(data.get("name") or nickname or session.account_id)
        vip = _to_bool(data.get("vip") or data.get("is_vip") or data.get("svip") or data.get("is_svip") or data.get("vip_info"))
        space_info = data.get("space_info") if isinstance(data.get("space_info"), dict) else {}
        space_used = _to_int(data.get("space_used", data.get("space_use")))
        space_total = _to_int(data.get("space_total", data.get("space_all")))
        if isinstance(space_info, dict):
            all_total = space_info.get("all_total")
            all_use = space_info.get("all_use") or space_info.get("all_remain")
            if isinstance(all_total, dict):
                space_total = _to_int(all_total.get("size", all_total.get("total"))) or space_total
            if isinstance(all_use, dict):
                space_used = _to_int(all_use.get("size", all_use.get("used"))) or space_used
        return AccountInfo(
            account_id=session.account_id,
            provider=PROVIDER_ID,
            name=name,
            nickname=str(nickname) if nickname else None,
            vip=vip,
            space_used=space_used,
            space_total=space_total,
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

    def find_by_path(self, session: AuthSession, remote_path: str) -> Optional[CloudFile]:
        path = "/" + "/".join(p for p in str(remote_path or "").split("/") if p)
        try:
            payload = self._call(
                ENDPOINT_FIND_BY_PATH,
                session=session,
                params={"path": path},
            )
        except ProviderError:
            return None
        data = payload.get("data")
        if isinstance(data, list):
            data = data[0] if data else None
        if isinstance(data, dict):
            parsed = _parse_cloud_file(data, path=path)
            if parsed is not None:
                parsed.path = parsed.path or path
                return parsed
            nested = data.get("file") or data.get("info")
            if isinstance(nested, dict):
                parsed = _parse_cloud_file(nested, path=path)
                if parsed is not None:
                    parsed.path = parsed.path or path
                return parsed
        elif payload.get("file_id") or payload.get("fid"):
            parsed = _parse_cloud_file(payload, path=path)
            if parsed is not None:
                parsed.path = parsed.path or path
            return parsed
        return None

    def get_direct_link(
        self,
        session: AuthSession,
        file: CloudFile,
        *,
        user_agent: Optional[str] = None,
    ) -> DirectLink:
        ua = user_agent or self.user_agent or DEFAULT_USER_AGENT
        params: dict[str, Any] = {"file_id": file.file_id, "user_agent": ua}
        if file.pickcode:
            params["pickcode"] = file.pickcode
        payload = self._call(ENDPOINT_DOWNLOAD, session=session, params=params)
        data = payload.get("data")
        url: Optional[str] = None
        expires_at: Optional[int] = None
        link_ua: Optional[str] = None
        headers: dict[str, str] = {}
        if isinstance(data, str):
            url = data
        elif isinstance(data, dict):
            url = data.get("url") or data.get("download_url") or data.get("file_url")
            expires_at = _to_int(data.get("expires_at") or data.get("expire") or data.get("expire_time"))
            link_ua = data.get("user_agent") or data.get("ua")
            if isinstance(data.get("headers"), dict):
                headers.update({str(k): str(v) for k, v in data["headers"].items()})
        if not url:
            url = payload.get("url") or payload.get("download_url")
            if isinstance(url, dict):
                url = url.get("url")
        if not url:
            raise ProviderError("115 直链接口未返回下载地址")
        final_ua = link_ua or (ua if ua else None)
        if final_ua:
            headers.setdefault("User-Agent", final_ua)
        return DirectLink(url=str(url), expires_at=expires_at, user_agent=final_ua, headers=headers)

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

    def list_changes(
        self,
        session: AuthSession,
        *,
        since: Optional[int] = None,
        cursor: Optional[str] = None,
    ) -> ChangePage:
        params: dict[str, Any] = {"since": int(since) if since is not None else 0}
        if cursor:
            params["cursor"] = cursor
        payload = self._call(ENDPOINT_LIFE_EVENTS, session=session, params=params)
        data = payload.get("data")
        container = data if isinstance(data, dict) else payload
        raw_events = data if isinstance(data, list) else container.get("items") or container.get("events") or container.get("list") or []
        events: list[ChangeEvent] = []
        latest = since
        for raw in raw_events:
            if not isinstance(raw, dict):
                continue
            event_type = str(raw.get("event_type") or raw.get("type") or raw.get("event") or "unknown")
            occurred = _to_int(raw.get("occurred_at") or raw.get("event_time") or raw.get("time") or raw.get("t"))
            if occurred is not None and (latest is None or occurred > latest):
                latest = occurred
            file_id = raw.get("file_id", raw.get("fid", raw.get("cid", raw.get("id"))))
            is_dir_raw = raw.get("is_dir")
            events.append(
                ChangeEvent(
                    provider=PROVIDER_ID,
                    account_id=session.account_id,
                    event_type=event_type,
                    file_id=str(file_id) if file_id is not None else None,
                    parent_id=str(raw["parent_id"]) if raw.get("parent_id") is not None else None,
                    name=raw.get("name") or raw.get("file_name"),
                    remote_path=raw.get("remote_path") or raw.get("path"),
                    is_dir=_to_bool(is_dir_raw) if is_dir_raw is not None else None,
                    size=_to_int(raw.get("size", raw.get("s"))),
                    occurred_at=occurred,
                    event_id=str(raw.get("event_id") or raw.get("id")) if raw.get("event_id") or raw.get("id") is not None else None,
                    payload=raw,
                )
            )
        next_cursor = container.get("next_cursor") or container.get("cursor") or payload.get("next_cursor")
        has_more = bool(container.get("has_more")) if "has_more" in container else False
        return ChangePage(
            items=events,
            next_cursor=str(next_cursor) if next_cursor else None,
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
    ) -> ShareSnapshot:
        """解析分享链接并返回 115 share/snap 快照，供上层转存预览调用。"""
        self._bind_session_cookie(session)
        share_code, password = P115ShareService.parse_link(source_url, receive_code)
        return self._share_service().snapshot(share_code, password)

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
        target_dir_id = self._resolve_target_dir_id(session, source)

        create_subdir = bool(getattr(source, "create_subdir", False))
        subdir_name = str(getattr(source, "subdir_name", "") or getattr(source, "title", "") or "").strip()
        if create_subdir and subdir_name:
            target_dir_id = service.ensure_subdir(target_dir_id, subdir_name)

        raw_file_ids = getattr(source, "file_ids", None) or []
        file_ids = [str(fid) for fid in raw_file_ids if fid not in (None, "")]
        if not file_ids:
            file_ids = [
                str(item.get("file_id"))
                for item in snapshot.files
                if item.get("file_id") not in (None, "")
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
    # Phase 3 预留
    # ------------------------------------------------------------------

    def delete_to_recycle(
        self,
        session: AuthSession,
        file_ids: Sequence[str],
        *,
        dry_run: bool = False,
    ) -> DeleteResult:
        raise NotImplementedError("delete_to_recycle is reserved for Phase 3")
