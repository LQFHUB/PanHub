# SPDX-License-Identifier: GPL-3.0-or-later
"""CloudProvider 抽象基类与通用异常定义。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar, Optional, Sequence

from .models import (
    AccountInfo,
    AuthCredential,
    AuthSession,
    ChangePage,
    CheckinResult,
    CloudFile,
    DeleteResult,
    DirectLink,
    PageResult,
    ProviderCapabilities,
    QRCodeSession,
    TransferRequest,
    TransferResult,
)


class ProviderError(RuntimeError):
    """驱动层通用异常基类。"""


class ProviderAuthError(ProviderError):
    """认证失败或凭据缺失。"""


class ProviderNotSupportedError(ProviderError, NotImplementedError):
    """当前驱动不支持该能力。"""


class ProviderRiskControlError(ProviderError):
    """上游风控 / 限流触发。"""

    def __init__(self, message: str, *, code: Optional[int] = None, retry_after: Optional[float] = None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class CloudProvider(ABC):
    """多网盘驱动的统一抽象接口（契约见 docs/PHASE1_DESIGN.md §4.1）。"""

    provider_id: ClassVar[str] = "base"

    @abstractmethod
    def capabilities(self) -> ProviderCapabilities:
        """返回驱动能力声明。"""

    @abstractmethod
    def validate_auth(self, auth: AuthCredential) -> AuthSession:
        """校验凭据并返回会话。"""

    @abstractmethod
    def get_account_info(self, session: AuthSession) -> AccountInfo:
        """读取账号基础信息。"""

    @abstractmethod
    def list_dir(
        self,
        session: AuthSession,
        dir_id: str,
        *,
        cursor: Optional[str] = None,
        limit: int = 200,
    ) -> PageResult:
        """分页列举目录内容。"""

    @abstractmethod
    def stat(self, session: AuthSession, file_id: str) -> Optional[CloudFile]:
        """按文件 ID 查询元数据。"""

    @abstractmethod
    def find_by_path(self, session: AuthSession, remote_path: str) -> Optional[CloudFile]:
        """按远端路径查找文件/目录。"""

    @abstractmethod
    def get_direct_link(
        self,
        session: AuthSession,
        file: CloudFile,
        *,
        user_agent: Optional[str] = None,
    ) -> DirectLink:
        """获取下载直链。"""

    @abstractmethod
    def close(self) -> None:
        """释放驱动持有的客户端资源。"""

    # ---- 必选扩展：能力声明支持时必须实现 ----
    @abstractmethod
    def generate_qr(self) -> QRCodeSession:
        """生成扫码登录会话。"""

    @abstractmethod
    def poll_qr(self, session_id: str) -> QRCodeSession:
        """轮询扫码会话状态。"""

    @abstractmethod
    def checkin(self, session: AuthSession) -> CheckinResult:
        """执行每日签到。"""

    @abstractmethod
    def list_changes(
        self,
        session: AuthSession,
        *,
        since: Optional[int] = None,
        cursor: Optional[str] = None,
    ) -> ChangePage:
        """拉取增量变更 / 生活事件。"""

    # ---- Phase 2 / 3 预留 ----
    def transfer(self, session: AuthSession, source: TransferRequest) -> TransferResult:
        raise NotImplementedError("transfer is reserved for Phase 2")

    def delete_to_recycle(
        self,
        session: AuthSession,
        file_ids: Sequence[str],
        *,
        dry_run: bool = False,
    ) -> DeleteResult:
        raise NotImplementedError("delete_to_recycle is reserved for Phase 3")
