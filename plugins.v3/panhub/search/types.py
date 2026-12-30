# SPDX-License-Identifier: GPL-3.0-or-later
"""搜索域共享数据类型与配置读取辅助。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(slots=True)
class SearchRequest:
    keyword: str
    cloud_types: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)   # pansou | tg_channel
    media_type: Optional[str] = None                    # movie | tv | mixed
    year: Optional[int] = None                          # 仅匹配过滤，绝不拼进 kw
    season: Optional[int] = None
    refresh: bool = False
    limit: int = 50
    page: int = 1
    page_size: int = 50
    # Phase 2 聚合扩展字段（均带默认值，保持既有契约兼容）
    provider: str = ""
    quality: str = ""
    sort_by: str = "relevance"                          # relevance | quality | time | size
    min_quality_score: int = 0


@dataclass(slots=True)
class SearchResult:
    id: str
    title: str
    resource_type: str
    cloud_type: str
    url: str
    share_url: str
    password: str = ""
    share_code: str = ""
    source: str = ""
    source_label: str = ""
    channel: str = ""
    channel_name: str = ""
    message_url: str = ""
    published_at: str = ""
    size_bytes: int = 0
    size_text: str = ""
    media_type: str = ""
    year: Optional[int] = None
    season: Optional[int] = None
    tags: list[str] = field(default_factory=list)
    description: str = ""
    group_key: str = ""
    group_title: str = ""
    provider: str = ""
    account_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "resource_type": self.resource_type,
            "cloud_type": self.cloud_type,
            "url": self.url,
            "share_url": self.share_url,
            "password": self.password,
            "share_code": self.share_code,
            "source": self.source,
            "source_label": self.source_label,
            "channel": self.channel,
            "channel_name": self.channel_name,
            "message_url": self.message_url,
            "published_at": self.published_at,
            "size_bytes": self.size_bytes,
            "size_text": self.size_text,
            "media_type": self.media_type,
            "year": self.year,
            "season": self.season,
            "tags": list(self.tags),
            "description": self.description,
            "group_key": self.group_key,
            "group_title": self.group_title,
            "provider": self.provider,
            "account_id": self.account_id,
        }


def config_section(config: Any, name: str) -> Any:
    """兼容 Pydantic 模型、普通对象与 dict 的配置段读取。"""
    if config is None:
        return None
    if isinstance(config, dict):
        return config.get(name)
    return getattr(config, name, None)


def config_value(config: Any, section: str, key: str, default: Any = None) -> Any:
    """从 config.<section>.<key> 读取值，缺失时返回默认值。"""
    sec = config_section(config, section)
    if sec is None:
        return default
    if isinstance(sec, dict):
        value = sec.get(key, default)
    else:
        value = getattr(sec, key, default)
    return default if value is None else value


def config_section_dict(config: Any, name: str) -> dict[str, Any]:
    """返回某配置段的 dict 视图，缺失时返回空 dict。"""
    sec = config_section(config, name)
    if sec is None:
        return {}
    if isinstance(sec, dict):
        return dict(sec)
    dump = getattr(sec, "model_dump", None)
    if callable(dump):
        try:
            return dict(dump())
        except Exception:
            pass
    if hasattr(sec, "__dict__"):
        return {k: v for k, v in vars(sec).items() if not k.startswith("_")}
    return {}
