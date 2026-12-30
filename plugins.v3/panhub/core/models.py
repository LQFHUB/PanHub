# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub 核心领域模型与插件配置模型。

领域对象使用 dataclass(slots=True)，配置模型优先使用 Pydantic v2。
在未安装 pydantic 的精简环境中提供轻量兼容实现，保证模块可导入。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

try:  # pragma: no cover - 取决于运行环境
    from pydantic import BaseModel, ConfigDict, Field
    from pydantic import ValidationError as PydanticValidationError
    from pydantic import field_validator

    PYDANTIC_AVAILABLE = True
except Exception:  # pragma: no cover - 无 pydantic 的降级路径
    PYDANTIC_AVAILABLE = False

    class PydanticValidationError(ValueError):
        """降级校验异常。"""

    class _FieldInfo:
        def __init__(self, default: Any = None, default_factory: Any = None, **kwargs: Any):
            self.default = default
            self.default_factory = default_factory
            self.kwargs = kwargs

    def Field(default: Any = None, **kwargs: Any):  # type: ignore[no-redef]
        return _FieldInfo(default=default, default_factory=kwargs.pop("default_factory", None), **kwargs)

    def ConfigDict(**kwargs: Any) -> dict[str, Any]:  # type: ignore[no-redef]
        return dict(kwargs)

    def field_validator(*_args: Any, **_kwargs: Any):  # type: ignore[no-redef]
        def decorator(func: Any) -> Any:
            return func

        return decorator

    class BaseModel:  # type: ignore[no-redef]
        """极简 Pydantic 兼容垫片，仅覆盖本模块使用的特性。"""

        model_config: dict[str, Any] = {}

        def __init_subclass__(cls, **kwargs: Any) -> None:
            super().__init_subclass__(**kwargs)

        def __init__(self, **data: Any) -> None:
            annotations: dict[str, Any] = {}
            for base in reversed(type(self).__mro__):
                annotations.update(getattr(base, "__annotations__", {}))
            for name in annotations:
                if name.startswith("_") or name == "model_config":
                    continue
                if name in data:
                    value = data[name]
                else:
                    raw = getattr(type(self), name, None)
                    if isinstance(raw, _FieldInfo):
                        if raw.default_factory is not None:
                            value = raw.default_factory()
                        elif raw.default is not None:
                            value = raw.default
                        elif raw.default is None and raw.kwargs.get("default_factory") is not None:
                            value = raw.kwargs["default_factory"]()
                        else:
                            value = None
                    elif raw is not None:
                        value = raw
                    else:
                        value = None
                setattr(self, name, value)
            for key, value in data.items():
                if not hasattr(self, key):
                    if self.model_config.get("extra") == "allow":
                        setattr(self, key, value)

        @classmethod
        def model_validate(cls, data: Any) -> "BaseModel":
            if isinstance(data, cls):
                return data
            if isinstance(data, dict):
                return cls(**data)
            raise PydanticValidationError(f"cannot validate {type(data).__name__} as {cls.__name__}")

        def model_dump(self, **_kwargs: Any) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for name in self.__dict__:
                value = getattr(self, name)
                if hasattr(value, "model_dump"):
                    value = value.model_dump()
                elif isinstance(value, list):
                    value = [v.model_dump() if hasattr(v, "model_dump") else v for v in value]
                result[name] = value
            return result

        def dict(self, **kwargs: Any) -> dict[str, Any]:
            return self.model_dump(**kwargs)

        def model_copy(self, *, update: Optional[dict[str, Any]] = None, **_kwargs: Any) -> "BaseModel":
            data = self.model_dump()
            if update:
                data.update(update)
            return type(self)(**data)

        def __repr__(self) -> str:
            fields = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items())
            return f"{type(self).__name__}({fields})"

        def __eq__(self, other: Any) -> bool:
            return type(self) is type(other) and self.__dict__ == other.__dict__


def now_ts() -> int:
    """返回当前 Unix 秒时间戳。"""
    return int(time.time())


def mask_credential(value: Optional[str]) -> str:
    """对 Cookie / Token / API Key 等凭据脱敏。

    绝不返回完整原文；空值返回空字符串，短值统一显示 ``***``。
    """
    if not value:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "***"
    return f"{text[:4]}***{text[-4:]}"


def mask_secret_dict(data: dict[str, Any], secret_keys: tuple[str, ...] = ("cookie", "token", "sign_secret", "api_key", "password", "secret")) -> dict[str, Any]:
    """递归脱敏字典中的敏感字段，用于配置 GET API 输出。"""
    result: dict[str, Any] = {}
    for key, value in data.items():
        lowered = str(key).lower()
        if any(s in lowered for s in secret_keys):
            result[key] = mask_credential(value if isinstance(value, str) else None) if value else ""
            if value:
                result[f"{key}_masked"] = True
        elif isinstance(value, dict):
            result[key] = mask_secret_dict(value, secret_keys)
        elif isinstance(value, list):
            result[key] = [mask_secret_dict(v, secret_keys) if isinstance(v, dict) else v for v in value]
        else:
            result[key] = value
    return result


# ---------------------------------------------------------------------------
# 4.2 领域 dataclass
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class AuthCredential:
    provider: str
    account_id: str
    cookie: Optional[str] = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class AuthSession:
    provider: str
    account_id: str
    authenticated: bool
    expires_at: Optional[int] = None
    user_id: Optional[str] = None
    credential: Optional[AuthCredential] = None


@dataclass(slots=True)
class AccountInfo:
    account_id: str
    provider: str
    name: str
    nickname: Optional[str] = None
    vip: bool = False
    space_used: Optional[int] = None
    space_total: Optional[int] = None
    uid: Optional[str] = None


@dataclass(slots=True)
class QRCodeSession:
    session_id: str
    provider: str
    status: Literal["pending", "scanned", "confirmed", "expired", "canceled", "failed"]
    qr_content: str
    qr_image_base64: Optional[str] = None
    expires_at: int = 0
    credential: Optional[AuthCredential] = None
    message: Optional[str] = None


@dataclass(slots=True)
class CloudFile:
    provider: str
    file_id: str
    parent_id: Optional[str]
    name: str
    is_dir: bool
    size: Optional[int] = None
    sha1: Optional[str] = None
    pickcode: Optional[str] = None
    path: Optional[str] = None
    mtime: Optional[int] = None

    @property
    def file_name(self) -> str:
        return self.name

    @property
    def file_size(self) -> Optional[int]:
        return self.size


@dataclass(slots=True)
class PageResult:
    items: list[CloudFile]
    next_cursor: Optional[str] = None


@dataclass(slots=True)
class DirectLink:
    url: str
    expires_at: Optional[int] = None
    user_agent: Optional[str] = None
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class CheckinResult:
    account_id: str
    success: bool
    reward: Optional[str] = None
    points_delta: Optional[int] = None
    message: str = ""
    checked_at: int = 0


@dataclass(slots=True)
class ChangeEvent:
    """生活事件 / 增量变更事件。"""

    provider: str
    account_id: str
    event_type: str
    file_id: Optional[str] = None
    parent_id: Optional[str] = None
    name: Optional[str] = None
    remote_path: Optional[str] = None
    is_dir: Optional[bool] = None
    size: Optional[int] = None
    occurred_at: Optional[int] = None
    event_id: Optional[str] = None
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ChangePage:
    items: list[ChangeEvent]
    next_cursor: Optional[str] = None
    has_more: bool = False
    latest_time: Optional[int] = None


@dataclass(slots=True)
class TransferRequest:
    source_url: str
    target_dir_id: Optional[str] = None
    target_path: Optional[str] = None
    file_ids: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TransferResult:
    success: bool
    task_id: Optional[str] = None
    transferred: list[CloudFile] = field(default_factory=list)
    message: str = ""


@dataclass(slots=True)
class DeleteResult:
    success: bool
    deleted_ids: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class ProviderCapabilities:
    qr_login: bool = False
    cookie_auth: bool = True
    checkin: bool = False
    direct_link: bool = False
    list_dir: bool = True
    incremental_changes: bool = False
    transfer: bool = False
    delete_to_recycle: bool = False
    max_batch_size: int = 200
    link_ua_required: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "qr_login": self.qr_login,
            "cookie_auth": self.cookie_auth,
            "checkin": self.checkin,
            "direct_link": self.direct_link,
            "list_dir": self.list_dir,
            "incremental_changes": self.incremental_changes,
            "transfer": self.transfer,
            "delete_to_recycle": self.delete_to_recycle,
            "max_batch_size": self.max_batch_size,
            "link_ua_required": self.link_ua_required,
        }


@dataclass(slots=True)
class AssetRecord:
    """多网盘资产记录（与 asset_store.assets 表对应）。"""

    provider: str
    account_id: str
    file_id: str
    file_name: str
    is_dir: bool = False
    parent_id: Optional[str] = None
    cloud_path: Optional[str] = None
    file_size: Optional[int] = None
    sha1: Optional[str] = None
    pickcode: Optional[str] = None
    strm_path: Optional[str] = None
    hardlink_paths: list[str] = field(default_factory=list)
    media_type: Optional[str] = None
    mapping_id: Optional[str] = None
    status: str = "active"
    sync_version: Optional[int] = None
    mtime: Optional[int] = None
    etag: Optional[str] = None
    extra: dict[str, Any] = field(default_factory=dict)
    id: Optional[int] = None
    created_at: Optional[int] = None
    updated_at: Optional[int] = None
    deleted_at: Optional[int] = None
    delete_source: Optional[str] = None
    delete_cooldown_until: Optional[int] = None
    cascade_state: str = "none"

    def to_row(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "account_id": self.account_id,
            "file_id": self.file_id,
            "parent_id": self.parent_id,
            "sha1": self.sha1,
            "cloud_path": self.cloud_path,
            "file_name": self.file_name,
            "file_size": self.file_size,
            "is_dir": int(bool(self.is_dir)),
            "strm_path": self.strm_path,
            "hardlink_paths": list(self.hardlink_paths or []),
            "media_type": self.media_type,
            "mapping_id": self.mapping_id,
            "pickcode": self.pickcode,
            "etag": self.etag,
            "mtime": self.mtime,
            "extra": dict(self.extra or {}),
            "status": self.status,
            "sync_version": self.sync_version or 0,
            "deleted_at": self.deleted_at,
            "delete_source": self.delete_source,
            "delete_cooldown_until": self.delete_cooldown_until,
            "cascade_state": self.cascade_state or "none",
        }


# ---------------------------------------------------------------------------
# 4.4 配置 / API 校验模型
# ---------------------------------------------------------------------------

class _PanHubModel(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class AuthConfig(_PanHubModel):
    type: Literal["cookie"] = "cookie"
    cookie: str = ""
    user_agent: str = ""


class CheckinScheduleConfig(_PanHubModel):
    enabled: bool = True
    cron: str = "10 8 * * *"


class AccountConfig(_PanHubModel):
    id: str
    provider: str = "p115"
    name: str = Field(default="", min_length=1, max_length=64)
    enabled: bool = True
    auth: AuthConfig = Field(default_factory=AuthConfig)
    checkin: CheckinScheduleConfig = Field(default_factory=CheckinScheduleConfig)

    def public_dict(self) -> dict[str, Any]:
        """返回脱敏后的配置字典。

        非空敏感字段统一输出固定占位符 ``"***"``，与前端保存回传约定保持一致，
        避免部分脱敏串在 GET -> POST 往返时被当作新凭据覆盖真实值。
        """
        data = self.model_dump()
        cookie = str(data.get("auth", {}).get("cookie") or "")
        data["auth"]["cookie_masked"] = bool(cookie)
        data["auth"]["cookie"] = "***" if cookie else ""
        return data


class StrmMappingConfig(_PanHubModel):
    id: str
    account_id: str
    provider: str = "p115"
    remote_path: str = Field(default="/", pattern=r"^/")
    local_path: str = Field(default="/", pattern=r"^/")
    media_type: Literal["movie", "tv", "mixed"] = "mixed"
    recursive: bool = True
    extensions: list[str] = Field(default_factory=lambda: [".mkv", ".mp4", ".ts", ".iso"])
    exclude_patterns: list[str] = Field(default_factory=list)
    url_mode: Literal["gateway_302", "direct_302"] = "gateway_302"
    conflict: Literal["overwrite", "skip", "newer"] = "overwrite"
    cleanup_orphan: bool = False
    enabled: bool = True


class RetryConfig(_PanHubModel):
    max_attempts: int = Field(default=3, ge=1)
    backoff_seconds: int = Field(default=5, ge=0)


class SyncConfig(_PanHubModel):
    cron: str = "0 4 * * *"
    incremental_cron: str = ""
    concurrency: int = Field(default=4, ge=1, le=16)
    timeout_seconds: int = Field(default=600, ge=30)
    full_scan_interval_hours: int = Field(default=24, ge=1)
    include_hidden: bool = False
    retry: RetryConfig = Field(default_factory=RetryConfig)


class LifeEventConfig(_PanHubModel):
    enabled: bool = True
    watch_events: list[str] = Field(
        default_factory=lambda: ["TransferComplete", "DownloadFileComplete", "MediaDeleted"]
    )
    debounce_seconds: int = Field(default=10, ge=0)


class GatewayConfig(_PanHubModel):
    enabled: bool = True
    public_base_url: str = ""
    sign_secret: str = ""
    sign_enabled: bool = True
    token_ttl_seconds: int = Field(default=300, ge=30)
    link_cache_ttl_seconds: int = Field(default=180, ge=0)
    cache_max_entries: int = Field(default=4096, ge=100)
    user_agent: str = ""
    allowed_client_cidrs: list[str] = Field(default_factory=list)

    def public_dict(self) -> dict[str, Any]:
        data = self.model_dump()
        secret = str(data.get("sign_secret") or "")
        data["sign_secret_masked"] = bool(secret)
        data["sign_secret"] = "***" if secret else ""
        return data


class MediaWarpConfig(_PanHubModel):
    enabled: bool = False
    managed: bool = False
    base_url: str = ""
    config_dir: str = ""
    binary_path: str = ""
    template: Literal["config.yaml"] = "config.yaml"
    overrides: dict[str, Any] = Field(default_factory=dict)


class MediaRefreshConfig(_PanHubModel):
    enabled: bool = False
    mode: Literal["partial", "full"] = "partial"
    server_type: Literal["emby", "jellyfin", "plex", "fnos", "webhook"] = "webhook"
    webhook_url: str = ""
    api_key: str = ""
    libraries: list[str] = Field(default_factory=list)
    roots: list[str] = Field(default_factory=list)
    path_prefix_map: str = ""
    debounce_seconds: int = Field(default=20, ge=0)
    batch_size: int = Field(default=50, ge=1)

    def public_dict(self) -> dict[str, Any]:
        data = self.model_dump()
        key = str(data.get("api_key") or "")
        data["api_key_masked"] = bool(key)
        data["api_key"] = "***" if key else ""
        return data


class PanHubConfig(_PanHubModel):
    enabled: bool = True
    accounts: list[AccountConfig] = Field(default_factory=list)
    strm_mappings: list[StrmMappingConfig] = Field(default_factory=list)
    sync: SyncConfig = Field(default_factory=SyncConfig)
    life_events: LifeEventConfig = Field(default_factory=LifeEventConfig)
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    mediawarp: MediaWarpConfig = Field(default_factory=MediaWarpConfig)
    media_refresh: MediaRefreshConfig = Field(default_factory=MediaRefreshConfig)

    def public_dict(self) -> dict[str, Any]:
        """整体脱敏输出，供 GET API 使用。"""
        return {
            "enabled": self.enabled,
            "accounts": [a.public_dict() for a in self.accounts],
            "strm_mappings": [m.model_dump() for m in self.strm_mappings],
            "sync": self.sync.model_dump(),
            "life_events": self.life_events.model_dump(),
            "gateway": self.gateway.public_dict(),
            "mediawarp": self.mediawarp.model_dump(),
            "media_refresh": self.media_refresh.public_dict(),
        }

    def get_account(self, account_id: str) -> Optional[AccountConfig]:
        for account in self.accounts:
            if account.id == account_id:
                return account
        return None

    def get_mapping(self, mapping_id: str) -> Optional[StrmMappingConfig]:
        for mapping in self.strm_mappings:
            if mapping.id == mapping_id:
                return mapping
        return None
