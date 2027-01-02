# SPDX-License-Identifier: GPL-3.0-or-later
"""PanHub Phase 2 搜索聚合引擎与榜单客户端公共导出。"""
from __future__ import annotations

from .aggregator import CLOUD_TYPE_OPTIONS, CLOUD_TYPE_VALUES, SearchService
from .base import SearchServiceError, SearchSource, SearchSourceError
from .charts import (
    DOUBAN_CHARTS,
    TMDB_CHARTS,
    ChartError,
    ChartItem,
    DoubanChartClient,
    TmdbChartClient,
    filter_chart_items,
    normalize_chart_filters,
)
from .http import SearchHttpClient, SearchHttpError, is_safe_http_url, validate_http_url
from .link_parser import (
    SUPPORTED_RESOURCE_TYPES,
    ParsedShareLink,
    append_share_password,
    extract_115_share_code,
    extract_password_from_text,
    extract_password_from_url,
    normalize_dedupe_key,
    parse_share_link,
    provider_from_resource_type,
    resource_type_from_url,
)
from .matching import (
    dedupe_results,
    extract_size_text,
    infer_media_type,
    is_iso_filename,
    is_iso_resource,
    is_video_filename,
    normalize_title,
    parse_episode_count,
    parse_quality_info,
    parse_size_bytes,
    title_matches,
)
from .pansou import PanSouClient, PanSouSearchSource
from .telegram import (
    BS4_AVAILABLE,
    TelegramChannelClient,
    TelegramSearchSource,
)
from .types import SearchRequest, SearchResult, config_section, config_value

__all__ = [
    "SearchService",
    "SearchServiceError",
    "SearchSource",
    "SearchSourceError",
    "SearchRequest",
    "SearchResult",
    "SearchHttpClient",
    "SearchHttpError",
    "is_safe_http_url",
    "validate_http_url",
    "CLOUD_TYPE_OPTIONS",
    "CLOUD_TYPE_VALUES",
    "ParsedShareLink",
    "SUPPORTED_RESOURCE_TYPES",
    "parse_share_link",
    "resource_type_from_url",
    "append_share_password",
    "extract_115_share_code",
    "extract_password_from_url",
    "extract_password_from_text",
    "provider_from_resource_type",
    "normalize_dedupe_key",
    "normalize_title",
    "title_matches",
    "is_iso_resource",
    "is_iso_filename",
    "is_video_filename",
    "extract_size_text",
    "parse_size_bytes",
    "infer_media_type",
    "dedupe_results",
    "parse_quality_info",
    "parse_episode_count",
    "PanSouClient",
    "PanSouSearchSource",
    "TelegramChannelClient",
    "TelegramSearchSource",
    "BS4_AVAILABLE",
    "ChartError",
    "ChartItem",
    "DoubanChartClient",
    "TmdbChartClient",
    "DOUBAN_CHARTS",
    "TMDB_CHARTS",
    "filter_chart_items",
    "normalize_chart_filters",
    "config_section",
    "config_value",
]
