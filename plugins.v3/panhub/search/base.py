# SPDX-License-Identifier: GPL-3.0-or-later
"""搜索源抽象基类与统一错误类型。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar

from .types import SearchRequest, SearchResult


class SearchSourceError(RuntimeError):
    """搜索源调用失败（网络、上游错误或响应非法）。"""

    def __init__(self, message: str, *, code: int = 4103, source: str = "") -> None:
        super().__init__(message)
        self.message = str(message)
        self.code = int(code)
        self.source = source


class SearchSource(ABC):
    source_id: ClassVar[str] = ""
    label: ClassVar[str] = ""

    def is_configured(self) -> bool:  # pragma: no cover - 由子类覆盖
        return False

    @abstractmethod
    def search(self, request: SearchRequest) -> list[SearchResult]:
        """按请求检索，返回统一的 SearchResult 列表（不得拼接 year 到关键词）。"""

    def diagnostics(self) -> dict[str, Any]:
        """可选：源级别诊断信息（例如 TG 单频道错误摘要）。"""
        return {}


class SearchServiceError(RuntimeError):
    """SearchService 业务异常，携带契约错误码。"""

    def __init__(self, message: str, *, code: int = 4103, data: Any = None) -> None:
        super().__init__(message)
        self.message = str(message)
        self.code = int(code)
        self.data = data
