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
    from pydantic import field_validator, model_validator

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

    def model_validator(*args: Any, **kwargs: Any):  # type: ignore[no-redef]
        mode = kwargs.get("mode", "after")

        def _tag(func: Any) -> Any:
            target = func.__func__ if isinstance(func, (classmethod, staticmethod)) else func
            target._panhub_validator_mode = mode
            return func

        if args and callable(args[0]) and not kwargs:
            return _tag(args[0])

        return _tag

    class BaseModel:  # type: ignore[no-redef]
        """极简 Pydantic 兼容垫片，仅覆盖本模块使用的特性。"""

        model_config: dict[str, Any] = {}

        def __init_subclass__(cls, **kwargs: Any) -> None:
            super().__init_subclass__(**kwargs)

        @classmethod
        def _run_before_validators(cls, data: Any) -> Any:
            for base in reversed(cls.__mro__):
                for attr in base.__dict__.values():
                    target = attr.__func__ if isinstance(attr, (classmethod, staticmethod)) else attr
                    if getattr(target, "_panhub_validator_mode", None) == "before":
                        result = target(cls, data)
                        if result is not None:
                            data = result
            return data

        def __init__(self, **data: Any) -> None:
            data = self._run_before_validators(data)
            if not isinstance(data, dict):
                raise PydanticValidationError(f"cannot validate {type(data).__name__} as {type(self).__name__}")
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
    path_segments: Optional[list[str]] = None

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
    cookies: dict[str, str] = field(default_factory=dict)
    requires_proxy: bool = False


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
    receive_code: str = ""
    title: str = ""
    create_subdir: bool = False
    subdir_name: str = ""
    conflict_policy: str = "skip"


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
    remote_cid: str = ""
    media_type: Literal["movie", "tv", "mixed"] = "mixed"
    recursive: bool = True
    extensions: list[str] = Field(default_factory=lambda: [".mkv", ".mp4", ".ts", ".iso"])
    exclude_patterns: list[str] = Field(default_factory=list)
    url_mode: Literal["gateway_302", "direct_302"] = "gateway_302"
    conflict: Literal["overwrite", "skip", "newer"] = "overwrite"
    cleanup_orphan: bool = False
    enabled: bool = True

    @model_validator(mode="before")
    @classmethod
    def _compat_cloud_cid(cls, data: Any) -> Any:
        """兼容前端目录选择器写入的 cloud_cid 别名。"""
        if not isinstance(data, dict):
            return data
        result = dict(data)
        if not result.get("remote_cid") and result.get("cloud_cid"):
            result["remote_cid"] = str(result.get("cloud_cid") or "")
        return result


class RetryConfig(_PanHubModel):
    max_attempts: int = Field(default=3, ge=1)
    backoff_seconds: int = Field(default=5, ge=0)


class SyncConfig(_PanHubModel):
    full_enabled: bool = True
    incremental_enabled: bool = True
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


_MEDIAWARP_PUBLIC_SECRET_TOKENS = (
    "authorization",
    "cookie",
    "token",
    "secret",
    "api-key",
    "apikey",
    "password",
    "api_key",
    "key",
    "auth",
    "credential",
)


def _mask_public_mapping(value: Any) -> Any:
    """递归脱敏配置嵌套映射中的敏感字段（供 MediaWarp overrides 使用）。"""
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if (
                isinstance(item, (str, int, float))
                and not isinstance(item, bool)
                and item not in ("", None, 0)
                and any(token in lowered for token in _MEDIAWARP_PUBLIC_SECRET_TOKENS)
            ):
                result[key] = "***"
            else:
                result[key] = _mask_public_mapping(item)
        return result
    if isinstance(value, list):
        return [_mask_public_mapping(item) for item in value]
    return value


class MediaWarpConfig(_PanHubModel):
    enabled: bool = False
    # 统一为内置托管模式：兼容旧配置中的 managed/base_url 字段，默认视为托管。
    managed: bool = True
    base_url: str = ""
    config_dir: str = ""
    binary_path: str = ""
    template: Literal["config.yaml"] = "config.yaml"
    emby_server_name: str = ""
    use_custom_emby: bool = False
    emby_host: str = ""
    emby_api_key: str = ""
    listen_port: int = Field(default=9099, ge=1, le=65535)
    overrides: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _compat_legacy_mediawarp(cls, data: Any) -> Any:
        """兼容历史 base_url / managed 与空值端口，避免旧配置加载失败。"""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        raw_port = data.get("listen_port")
        if raw_port in (None, ""):
            data["listen_port"] = 9099
        else:
            try:
                data["listen_port"] = int(raw_port)
            except (TypeError, ValueError):
                data["listen_port"] = 9099
        raw_managed = data.get("managed")
        if raw_managed in (None, ""):
            data["managed"] = True
        elif isinstance(raw_managed, str):
            data["managed"] = raw_managed.strip().lower() not in (
                "", "0", "false", "no", "off", "disabled",
            )
        else:
            data["managed"] = bool(raw_managed)
        return data

    def public_dict(self) -> dict[str, Any]:
        """返回脱敏配置：只暴露是否已配置密钥，绝不回传明文 Emby API Key。"""
        data = self.model_dump()
        _apply_secret_mask(data, "emby_api_key")
        overrides = data.get("overrides")
        if isinstance(overrides, dict):
            data["overrides"] = _mask_public_mapping(overrides)
        return data


class CascadeDeleteConfig(_PanHubModel):
    """Phase 3 多网盘安全级联删除配置（默认关闭、默认 Dry-Run、默认回收站）。"""

    enabled: bool = False
    dry_run: bool = True
    to_recycle: bool = True
    emby_enabled: bool = True
    watchdog_enabled: bool = True
    hardlink_roots: list[str] = Field(default_factory=list)
    protected_roots: list[str] = Field(default_factory=list)
    emby_path_prefix_map: str = ""
    webhook_secret: str = ""
    cooldown_seconds: int = Field(default=60, ge=0, le=3600)
    circuit_window_seconds: int = Field(default=300, ge=10, le=86400)
    max_batch_delete: int = Field(default=10, ge=1, le=1000)
    delete_sidecars: bool = True
    sidecar_extensions: list[str] = Field(
        default_factory=lambda: [
            ".nfo", ".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup",
            ".jpg", ".jpeg", ".png", ".webp",
        ]
    )
    delete_empty_dirs: bool = True
    clean_orphan_metadata: bool = False
    poll_interval_seconds: int = Field(default=15, ge=3, le=600)
    notify: bool = True

    def public_dict(self) -> dict[str, Any]:
        data = self.model_dump()
        _apply_secret_mask(data, "webhook_secret")
        return data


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


# ---------------------------------------------------------------------------
# Phase 2 配置模型
# ---------------------------------------------------------------------------

_SENSITIVE_HEADER_TOKENS = (
    "authorization",
    "cookie",
    "token",
    "secret",
    "api-key",
    "apikey",
    "password",
    "key",
)


def _apply_secret_mask(data: dict[str, Any], field_name: str) -> None:
    """将非空敏感字段统一置为 ``***`` 并附 ``*_masked`` 标记。"""
    value = str(data.get(field_name) or "")
    data[f"{field_name}_masked"] = bool(value)
    data[field_name] = "***" if value else ""


def normalize_tg_channels(value: Any) -> list[dict[str, str]]:
    """统一处理单字符串、历史频道列表与带显示名的频道条目。"""
    if isinstance(value, (str, dict)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    channels: list[dict[str, str]] = []
    for entry in value:
        if isinstance(entry, str):
            channel, name = entry.strip(), ""
        elif isinstance(entry, dict):
            channel = str(entry.get("channel") or "").strip() or str(entry.get("username") or "").strip()
            name = str(entry.get("name") or "").strip() or str(entry.get("label") or "").strip()
        else:
            continue
        if channel:
            channels.append({"channel": channel, "name": name})
    return channels


class SearchConfig(_PanHubModel):
    pansou_enabled: bool = False
    pansou_url: str = ""
    pansou_auth_enabled: bool = False
    pansou_username: str = ""
    pansou_password: str = ""
    pansou_token: str = ""
    pansou_headers: dict[str, str] = Field(default_factory=dict)
    pansou_extra_params: dict[str, Any] = Field(default_factory=dict)
    pansou_channels: list[str] = Field(default_factory=list)
    pansou_plugins: list[str] = Field(default_factory=list)
    pansou_cloud_types: list[str] = Field(default_factory=lambda: ["115"])
    pansou_filter_include: list[str] = Field(default_factory=list)
    pansou_filter_exclude: list[str] = Field(default_factory=list)
    pansou_refresh: bool = True
    pansou_result_limit: int = Field(default=50, ge=1, le=200)
    pansou_timeout_seconds: int = Field(default=30, ge=5, le=120)
    tg_enabled: bool = True
    tg_channels: list[dict[str, str]] = Field(default_factory=list)
    tg_max_messages: int = Field(default=40, ge=1, le=200)
    tg_request_interval: float = Field(default=1.0, ge=0, le=10)
    tg_timeout_seconds: int = Field(default=15, ge=5, le=60)
    cache_ttl_seconds: int = Field(default=900, ge=0)
    max_results: int = Field(default=100, ge=1, le=500)
    http_proxy: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize_tg_channels(cls, data: Any) -> Any:
        if not isinstance(data, dict) or "tg_channels" not in data:
            return data
        return {**data, "tg_channels": normalize_tg_channels(data["tg_channels"])}

    def public_dict(self) -> dict[str, Any]:
        data = self.model_dump()
        _apply_secret_mask(data, "pansou_password")
        _apply_secret_mask(data, "pansou_token")
        raw_headers = data.get("pansou_headers") or {}
        masked_headers: dict[str, Any] = {}
        if isinstance(raw_headers, dict):
            for key, value in raw_headers.items():
                lowered = str(key).lower()
                if isinstance(value, str) and value and any(t in lowered for t in _SENSITIVE_HEADER_TOKENS):
                    masked_headers[key] = "***"
                else:
                    masked_headers[key] = "" if value is None else value
        data["pansou_headers"] = masked_headers
        return data


class TransferConfig(_PanHubModel):
    enabled: bool = True
    default_account_id: str = ""
    default_target_path: str = "/"
    movie_target_path: str = ""
    tv_target_path: str = ""
    default_target_cid: str = ""
    movie_target_cid: str = ""
    tv_target_cid: str = ""
    create_subdir: bool = False
    conflict_policy: Literal["skip", "overwrite", "allow"] = "skip"
    skip_existing: bool = True
    auto_strm_sync: bool = False
    max_concurrent: int = Field(default=2, ge=1, le=4)
    timeout_seconds: int = Field(default=120, ge=1)
    notify: bool = True

    def public_dict(self) -> dict[str, Any]:
        return self.model_dump()


class SubscriptionsConfig(_PanHubModel):
    enabled: bool = True
    cron: str = "0 * * * *"
    max_per_run: int = Field(default=20, ge=1)
    auto_transfer: bool = True
    cloud_types: list[str] = Field(default_factory=lambda: ["115"])
    sources: list[str] = Field(default_factory=lambda: ["pansou", "tg_channel"])
    min_size_mb: int = Field(default=0, ge=0)
    max_size_mb: int = Field(default=0, ge=0)
    keep_days: int = Field(default=90, ge=0)
    notify: bool = True

    def public_dict(self) -> dict[str, Any]:
        return self.model_dump()


class ChartsConfig(_PanHubModel):
    enabled: bool = False
    cron: str = "0 8 * * *"
    tmdb_api_key: str = ""
    tmdb_bearer_token: str = ""
    tmdb_token: str = ""
    tmdb_api_base: str = "https://api.themoviedb.org/3"
    tmdb_language: str = "zh-CN"
    tmdb_region: str = "CN"
    douban_mode: Literal["search_subjects", "frodo"] = "search_subjects"
    douban_frodo_api_key: str = ""
    douban_rsshub_base: str = ""
    http_proxy: str = ""
    auto_subscribe: bool = True
    auto_transfer: bool = True
    run_after_sync: bool = False
    min_rating: float = 0.0
    year_min: Optional[int] = None
    year_max: Optional[int] = None
    limit: int = Field(default=20, ge=1, le=50)
    media_type: Literal["all", "movie", "tv"] = "all"
    notify: bool = True

    @model_validator(mode="before")
    @classmethod
    def _compat_min_vote(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        if data.get("min_rating") in (None, "") and data.get("min_vote") is not None:
            data["min_rating"] = data["min_vote"]
        if data.get("year_min") is None and data.get("min_year") not in (None, ""):
            try:
                min_year_value = int(data["min_year"])
            except (TypeError, ValueError):
                min_year_value = 0
            if min_year_value > 0:
                data["year_min"] = min_year_value
        if data.get("year_max") is None and data.get("max_year") not in (None, ""):
            try:
                max_year_value = int(data["max_year"])
            except (TypeError, ValueError):
                max_year_value = 0
            if max_year_value > 0:
                data["year_max"] = max_year_value
        for year_key in ("year_min", "year_max"):
            raw_year = data.get(year_key)
            if raw_year not in (None, ""):
                try:
                    year_value = int(raw_year)
                except (TypeError, ValueError):
                    year_value = None
                if year_value is not None and year_value <= 0:
                    data[year_key] = None
        data.pop("min_vote", None)
        data.pop("min_year", None)
        data.pop("max_year", None)
        return data

    @property
    def min_vote(self) -> float:
        """兼容 Phase 2 早期字段名 ``min_vote``。"""
        return float(self.min_rating or 0.0)

    def public_dict(self) -> dict[str, Any]:
        data = self.model_dump()
        # TMDB API Key 已统一复用 MoviePilot 宿主配置：历史字段仅保留向后兼容加载，
        # 不再作为插件配置暴露给用户（脱敏配置中直接移除，避免引导单独填写）。
        for legacy_key in (
            "tmdb_api_key", "tmdb_bearer_token", "tmdb_token",
            "tmdb_api_key_masked", "tmdb_bearer_token_masked",
        ):
            data.pop(legacy_key, None)
        _apply_secret_mask(data, "douban_frodo_api_key")
        return data


class NotifyConfig(_PanHubModel):
    enabled: bool = True
    mtype: str = "Plugin"
    webhook_url: str = ""
    webhook_token: str = ""

    def public_dict(self) -> dict[str, Any]:
        data = self.model_dump()
        _apply_secret_mask(data, "webhook_token")
        return data


_AUTO_SYNC_HOST_SUBSCRIBE_SECTIONS = ("subscriptions", "subscription", "discover")


def coerce_bool_flag(value: Any, default: bool = True) -> bool:
    """把配置中的布尔开关值规范化为 bool，缺失或无法识别时回退默认值。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"1", "true", "yes", "on", "enabled"}:
            return True
        if text in {"0", "false", "no", "off", "disabled", ""}:
            return False
        return default
    return bool(value)


def _config_mapping(value: Any) -> dict[str, Any]:
    """把配置对象/字典安全转为普通字典，供兼容读取使用。"""
    if isinstance(value, dict):
        return dict(value)
    if value is None:
        return {}
    for method in ("model_dump", "dict"):
        fn = getattr(value, method, None)
        if callable(fn):
            try:
                dumped = fn()
            except Exception:
                continue
            if isinstance(dumped, dict):
                return dict(dumped)
    if hasattr(value, "__dict__"):
        return {k: v for k, v in vars(value).items() if not k.startswith("_")}
    return {}


def resolve_auto_sync_host_subscribe(config: Any, default: bool = True) -> bool:
    """读取宿主订阅自动联动开关：顶层优先，兼容 subscriptions/subscription/discover 回退。"""
    if config is None:
        return default
    if isinstance(config, dict):
        if config.get("auto_sync_host_subscribe") is not None:
            return coerce_bool_flag(config.get("auto_sync_host_subscribe"), default)
        for section in _AUTO_SYNC_HOST_SUBSCRIBE_SECTIONS:
            section_value = config.get(section)
            if section_value is None:
                continue
            section_map = _config_mapping(section_value)
            if section_map.get("auto_sync_host_subscribe") is not None:
                return coerce_bool_flag(section_map.get("auto_sync_host_subscribe"), default)
        return default
    if hasattr(config, "auto_sync_host_subscribe"):
        value = getattr(config, "auto_sync_host_subscribe", None)
        if value is not None:
            return coerce_bool_flag(value, default)
    for section in _AUTO_SYNC_HOST_SUBSCRIBE_SECTIONS:
        section_value = getattr(config, section, None)
        if section_value is None:
            continue
        section_map = _config_mapping(section_value)
        if section_map.get("auto_sync_host_subscribe") is not None:
            return coerce_bool_flag(section_map.get("auto_sync_host_subscribe"), default)
    return default


class PanHubConfig(_PanHubModel):
    enabled: bool = True
    # 宿主（MoviePilot）新增电影/电视剧订阅时自动联动创建网盘订阅。
    # 顶层字段为主，旧配置兼容从 subscriptions/subscription/discover 回退读取。
    auto_sync_host_subscribe: bool = True
    accounts: list[AccountConfig] = Field(default_factory=list)
    strm_mappings: list[StrmMappingConfig] = Field(default_factory=list)
    sync: SyncConfig = Field(default_factory=SyncConfig)
    life_events: LifeEventConfig = Field(default_factory=LifeEventConfig)
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    mediawarp: MediaWarpConfig = Field(default_factory=MediaWarpConfig)
    media_refresh: MediaRefreshConfig = Field(default_factory=MediaRefreshConfig)
    cascade_delete: CascadeDeleteConfig = Field(default_factory=CascadeDeleteConfig)
    search: SearchConfig = Field(default_factory=SearchConfig)
    transfer: TransferConfig = Field(default_factory=TransferConfig)
    subscriptions: SubscriptionsConfig = Field(default_factory=SubscriptionsConfig)
    charts: ChartsConfig = Field(default_factory=ChartsConfig)
    notify: NotifyConfig = Field(default_factory=NotifyConfig)

    @model_validator(mode="before")
    @classmethod
    def _compat_auto_sync_host_subscribe(cls, data: Any) -> Any:
        """兼容旧配置：顶层缺失时从嵌套分区迁移同名字段，并规范化布尔值。"""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        if data.get("auto_sync_host_subscribe") is None:
            for section in _AUTO_SYNC_HOST_SUBSCRIBE_SECTIONS:
                section_map = _config_mapping(data.get(section))
                if section_map.get("auto_sync_host_subscribe") is not None:
                    data["auto_sync_host_subscribe"] = section_map.get("auto_sync_host_subscribe")
                    break
        if data.get("auto_sync_host_subscribe") is not None:
            data["auto_sync_host_subscribe"] = coerce_bool_flag(
                data.get("auto_sync_host_subscribe"), True,
            )
        return data

    @staticmethod
    def _public_section(value: Any, model_cls: Any) -> dict[str, Any]:
        if hasattr(value, "public_dict"):
            return value.public_dict()
        if isinstance(value, dict):
            return model_cls(**value).public_dict()
        return model_cls().public_dict()

    def public_dict(self) -> dict[str, Any]:
        """整体脱敏输出，供 GET API 使用。"""
        return {
            "enabled": self.enabled,
            "auto_sync_host_subscribe": bool(self.auto_sync_host_subscribe),
            "accounts": [a.public_dict() for a in self.accounts],
            "strm_mappings": [m.model_dump() for m in self.strm_mappings],
            "sync": self.sync.model_dump(),
            "life_events": self.life_events.model_dump(),
            "gateway": self.gateway.public_dict(),
            "mediawarp": self._public_section(self.mediawarp, MediaWarpConfig),
            "media_refresh": self.media_refresh.public_dict(),
            "cascade_delete": self._public_section(self.cascade_delete, CascadeDeleteConfig),
            "search": self._public_section(self.search, SearchConfig),
            "transfer": self._public_section(self.transfer, TransferConfig),
            "subscriptions": self._public_section(self.subscriptions, SubscriptionsConfig),
            "charts": self._public_section(self.charts, ChartsConfig),
            "notify": self._public_section(self.notify, NotifyConfig),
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
