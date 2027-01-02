# SPDX-License-Identifier: GPL-3.0-or-later
"""Telegram 公开频道抓取客户端（t.me/s/<channel>）与搜索源适配器。

- 频道名严格归一化并校验 ``^[A-Za-z0-9_]{3,64}$``；
- HTML 解析优先 ``beautifulsoup4``，缺失时降级纯正则；
- 单频道超时/失败绝不影响其他频道，并记录单频道错误摘要；
- 搜索关键词保持纯净，绝不拼接 year/season。
"""
from __future__ import annotations

import hashlib
import html as html_lib
import re
import threading
import time
from typing import Any, Optional
from urllib.parse import urlparse

from ..core.logging import logger
from ..core.models import normalize_tg_channels
from .base import SearchSource, SearchSourceError
from .http import SearchHttpClient
from .link_parser import (
    normalize_dedupe_key,
    parse_share_link,
    provider_from_resource_type,
    resource_type_from_url,
)
from .matching import (
    extract_size_text,
    infer_media_type,
    normalize_title,
    parse_size_bytes,
)
from .types import SearchRequest, SearchResult, config_value

try:  # pragma: no cover - 取决于运行环境
    from bs4 import BeautifulSoup  # type: ignore

    BS4_AVAILABLE = True
except Exception:  # pragma: no cover
    BeautifulSoup = None  # type: ignore
    BS4_AVAILABLE = False

CHANNEL_NAME_RE = re.compile(r"^[A-Za-z0-9_]{3,64}$")
_HTTP_URL_RE = re.compile(r"https?://[^\s<>\"'，。；、）)】\]]+", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_CHANNEL_URL_PREFIX_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/",
    re.IGNORECASE,
)
_PASSWORD_LINE_RE = re.compile(
    r"(?:提取码|访问码|密码|pwd|password)\s*[:：=]?\s*[A-Za-z0-9]{4,16}",
    re.IGNORECASE,
)


def _strip_html(fragment: str) -> str:
    if not fragment:
        return ""
    text = re.sub(r"(?i)<br\s*/?>", "\n", str(fragment))
    text = re.sub(r"(?i)</p\s*>", "\n", text)
    text = _TAG_RE.sub("", text)
    text = html_lib.unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _clean_title(text: str) -> str:
    if not text:
        return ""
    cleaned = _HTTP_URL_RE.sub(" ", str(text))
    cleaned = _PASSWORD_LINE_RE.sub(" ", cleaned)
    for raw_line in cleaned.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip(" -|·:：")
        line = re.sub(r"^(?:名称|标题|资源|片名)\s*[:：]\s*", "", line)
        if line:
            return line[:200]
    return ""


def _dedupe_urls(urls: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for url in urls:
        u = str(url or "").strip().rstrip(".,;")
        if not u or u in seen:
            continue
        if urlparse(u).scheme.lower() not in {"http", "https"}:
            continue
        seen.add(u)
        out.append(u)
    return out


class TelegramChannelClient:
    def __init__(
        self,
        http: SearchHttpClient,
        *,
        max_messages: int = 40,
        request_interval: float = 1.0,
    ) -> None:
        self.http = http
        self.max_messages = max(1, int(max_messages or 40))
        self.request_interval = max(0.0, float(request_interval or 0.0))
        self._last_request_ts = 0.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    @staticmethod
    def normalize_channel(value: Any) -> str:
        raw = str(value or "").strip()
        if not raw:
            return ""
        raw = _CHANNEL_URL_PREFIX_RE.sub("", raw)
        raw = raw.lstrip("@")
        raw = re.split(r"[?#\s]", raw)[0].strip("/")
        for prefix in ("s/", "joinchat/", "c/"):
            if raw.lower().startswith(prefix):
                raw = raw[len(prefix):]
                break
        raw = raw.strip("/@")
        if not CHANNEL_NAME_RE.match(raw):
            return ""
        return raw

    @classmethod
    def _parse_channel_meta_bs4(cls, soup: Any) -> tuple[str, str]:
        title_node = (
            soup.select_one(".tgme_channel_info_header_title")
            or soup.select_one(".tgme_page_title")
        )
        title = title_node.get_text(" ", strip=True) if title_node else ""
        avatar = ""
        avatar_node = soup.select_one("img.tgme_page_photo_image") or soup.select_one(".tgme_page_photo_image img")
        if avatar_node is not None:
            avatar = str(avatar_node.get("src") or "")
        return title, avatar

    @classmethod
    def _parse_messages_bs4(cls, page_html: str, channel: str, message_limit: int = 0) -> list[dict[str, Any]]:
        soup = BeautifulSoup(page_html, "html.parser")
        channel_title, avatar = cls._parse_channel_meta_bs4(soup)
        nodes = soup.select("div.tgme_widget_message")
        messages: list[dict[str, Any]] = []
        for node in nodes:
            post = str(node.get("data-post") or "").strip()
            text_node = node.select_one(".tgme_widget_message_text")
            text = text_node.get_text("\n", strip=True) if text_node is not None else ""
            date_node = node.select_one("a.tgme_widget_message_date time")
            published_at = ""
            if date_node is not None:
                published_at = str(date_node.get("datetime") or date_node.get_text(strip=True) or "").strip()
            link_items: list[dict[str, str]] = []
            for a in node.select(".tgme_widget_message_text a[href]"):
                href = str(a.get("href") or "").strip()
                if href.lower().startswith(("http://", "https://")):
                    link_items.append({"url": href, "text": a.get_text(" ", strip=True), "kind": "text"})
            for a in node.select(".tgme_widget_message_inline_keyboard a[href]"):
                href = str(a.get("href") or "").strip()
                if href.lower().startswith(("http://", "https://")):
                    link_items.append({"url": href, "text": a.get_text(" ", strip=True), "kind": "button"})
            # 正文中未包在 a 标签里的裸链接兜底
            for m in _HTTP_URL_RE.finditer(text or ""):
                link_items.append({"url": m.group(0).rstrip(".,;"), "text": "", "kind": "text"})
            links = _dedupe_urls([li["url"] for li in link_items])
            message_url = f"https://t.me/{post}" if post else ""
            message_id = ""
            if post:
                message_id = post.rsplit("/", 1)[-1]
            messages.append({
                "channel": channel,
                "channel_title": channel_title or channel,
                "channel_avatar": avatar,
                "post": post,
                "message_id": message_id,
                "message_url": message_url,
                "datetime": published_at,
                "text": text,
                "links": links,
                "link_items": link_items,
            })
            if message_limit and len(messages) >= message_limit:
                break
        return messages

    @classmethod
    def _parse_messages_regex(cls, page_html: str, channel: str, message_limit: int = 0) -> list[dict[str, Any]]:
        raw_html = str(page_html or "")
        title_m = re.search(
            r'class="[^"]*(?:tgme_channel_info_header_title|tgme_page_title)[^"]*"[^>]*>(.*?)</',
            raw_html, re.IGNORECASE | re.DOTALL,
        )
        channel_title = _strip_html(title_m.group(1)) if title_m else channel
        avatar_m = re.search(
            r'<img[^>]+class="[^"]*tgme_page_photo_image[^"]*"[^>]*src="([^"]+)"',
            raw_html, re.IGNORECASE,
        )
        avatar = html_lib.unescape(avatar_m.group(1)) if avatar_m else ""

        # 按消息容器切分
        parts = re.split(
            r'(?=<div[^>]*class="[^"]*tgme_widget_message[^"]*"[^>]*data-post=)',
            raw_html,
        )
        messages: list[dict[str, Any]] = []
        for part in parts:
            post_m = re.search(r'data-post="([^"]+)"', part)
            if not post_m:
                continue
            post = html_lib.unescape(post_m.group(1)).strip()
            text_m = re.search(
                r'<div[^>]+class="[^"]*tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
                part, re.IGNORECASE | re.DOTALL,
            )
            if not text_m:
                # 可能有嵌套 div，截取到消息尾部
                start = re.search(r'class="[^"]*tgme_widget_message_text', part, re.IGNORECASE)
                if start:
                    fragment = part[start.start():]
                    text_fragment = fragment.split("tgme_widget_message_footer")[0]
                    text = _strip_html(text_fragment)
                else:
                    text = ""
            else:
                text = _strip_html(text_m.group(1))
            date_m = re.search(r'<time[^>]+datetime="([^"]+)"', part, re.IGNORECASE)
            published_at = html_lib.unescape(date_m.group(1)) if date_m else ""
            link_items: list[dict[str, str]] = []
            for href_m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', part, re.IGNORECASE | re.DOTALL):
                href = html_lib.unescape(href_m.group(1)).strip()
                if href.lower().startswith(("http://", "https://")):
                    kind = "button" if "inline_keyboard" in part[:href_m.start()].lower()[-500:] else "text"
                    link_items.append({"url": href, "text": _strip_html(href_m.group(2)), "kind": kind})
            for m in _HTTP_URL_RE.finditer(text or ""):
                link_items.append({"url": m.group(0).rstrip(".,;"), "text": "", "kind": "text"})
            links = _dedupe_urls([li["url"] for li in link_items])
            message_url = f"https://t.me/{post}" if post else ""
            message_id = post.rsplit("/", 1)[-1] if post else ""
            messages.append({
                "channel": channel,
                "channel_title": channel_title or channel,
                "channel_avatar": avatar,
                "post": post,
                "message_id": message_id,
                "message_url": message_url,
                "datetime": published_at,
                "text": text,
                "links": links,
                "link_items": link_items,
            })
            if message_limit and len(messages) >= message_limit:
                break
        return messages

    @classmethod
    def parse_messages(cls, page_html: str, channel: str, message_limit: int = 0) -> list[dict[str, Any]]:
        """解析 t.me/s 页面（优先 bs4，缺失时正则降级）。"""
        limit = max(0, int(message_limit or 0))
        if BS4_AVAILABLE and BeautifulSoup is not None:
            try:
                return cls._parse_messages_bs4(page_html, channel, limit)
            except Exception:
                pass
        return cls._parse_messages_regex(page_html, channel, limit)

    def _throttle(self) -> None:
        if self.request_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            wait = self.request_interval - (now - self._last_request_ts)
            if self._last_request_ts > 0 and wait > 0:
                time.sleep(wait)
            self._last_request_ts = time.monotonic()

    def search_channel(self, channel: str, keyword: str, message_limit: int = 0) -> list[dict[str, Any]]:
        norm = self.normalize_channel(channel)
        if not norm:
            raise SearchSourceError(f"非法 Telegram 频道名: {channel}", source="tg_channel")
        kw = str(keyword or "").strip()
        if not kw:
            return []
        limit = int(message_limit or 0) or self.max_messages
        self._throttle()
        url = f"https://t.me/s/{norm}"
        try:
            page_html = self.http.get_text(
                url,
                params={"q": kw},
                headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                },
            )
        except Exception as exc:
            raise SearchSourceError(f"Telegram 频道 {norm} 抓取失败: {exc}", source="tg_channel") from exc
        return self.parse_messages(page_html, norm, message_limit=limit)


class TelegramSearchSource(SearchSource):
    source_id = "tg_channel"
    label = "Telegram"

    def __init__(
        self,
        config: Any,
        http: Optional[SearchHttpClient] = None,
        *,
        client: Optional[TelegramChannelClient] = None,
    ) -> None:
        self.config = config
        self.enabled = bool(config_value(config, "search", "tg_enabled", True))
        self.channels = normalize_tg_channels(config_value(config, "search", "tg_channels", []))
        self.max_messages = int(config_value(config, "search", "tg_max_messages", 40) or 40)
        self.request_interval = float(config_value(config, "search", "tg_request_interval", 1.0) or 0.0)
        self.timeout = float(config_value(config, "search", "tg_timeout_seconds", 15) or 15)
        proxy = str(config_value(config, "search", "http_proxy", "") or "").strip()
        if client is not None:
            self.client = client
        else:
            self.http = http or SearchHttpClient(timeout=self.timeout, proxy=proxy)
            self.client = TelegramChannelClient(
                self.http,
                max_messages=self.max_messages,
                request_interval=self.request_interval,
            )
        self.last_errors: list[dict[str, Any]] = []
        self.last_channel_stats: list[dict[str, Any]] = []

    def is_configured(self) -> bool:
        if not self.enabled:
            return False
        return any(TelegramChannelClient.normalize_channel(c["channel"]) for c in self.channels)

    def options(self) -> dict[str, Any]:
        return {
            "id": self.source_id,
            "label": self.label,
            "enabled": self.enabled,
            "configured": self.is_configured(),
        }

    def diagnostics(self) -> dict[str, Any]:
        return {
            "errors": list(self.last_errors),
            "channels": list(self.last_channel_stats),
        }

    def _build_title(self, message: dict[str, Any], fallback: str) -> str:
        title = _clean_title(message.get("text") or "")
        if title:
            return title
        return fallback

    def search(self, request: SearchRequest) -> list[SearchResult]:
        self.last_errors = []
        self.last_channel_stats = []
        keyword = str(request.keyword or "").strip()
        if not keyword:
            return []
        results: list[SearchResult] = []
        for entry in self.channels:
            raw_channel = entry["channel"]
            channel = TelegramChannelClient.normalize_channel(raw_channel)
            channel_title = " ".join(entry["name"].split()) or channel or raw_channel
            if not channel:
                error = {
                    "source": self.source_id,
                    "channel": raw_channel,
                    "channel_name": channel_title,
                    "message": "非法 Telegram 频道标识",
                }
                logger.warning("Telegram 频道配置无效: channel=%s", " ".join(channel_title.split()))
                self.last_errors.append(error)
                self.last_channel_stats.append({
                    "channel": raw_channel,
                    "channel_name": channel_title,
                    "ok": False,
                    "hit_count": 0,
                    "error": error["message"],
                })
                continue
            started = time.perf_counter()
            try:
                messages = self.client.search_channel(
                    channel, keyword, message_limit=self.max_messages,
                )
            except Exception as exc:
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                error = {
                    "source": self.source_id,
                    "channel": channel,
                    "channel_name": channel_title,
                    "message": str(exc),
                }
                logger.warning("Telegram 频道搜索失败: channel=%s error=%s took_ms=%d",
                               channel_title, type(exc.__cause__ or exc).__name__, elapsed_ms)
                self.last_errors.append(error)
                self.last_channel_stats.append({
                    "channel": channel,
                    "channel_name": channel_title,
                    "ok": False,
                    "hit_count": 0,
                    "took_ms": elapsed_ms,
                    "error": str(exc),
                })
                continue
            channel_hits = 0
            for message in messages:
                text = str(message.get("text") or "")
                message_url = str(message.get("message_url") or "")
                published_at = str(message.get("datetime") or "")
                size_text = extract_size_text(text)
                size_bytes = parse_size_bytes(size_text)
                base_title = self._build_title(message, f"{channel_title} 分享")
                for link_url in message.get("links") or []:
                    parsed = parse_share_link(link_url, text)
                    if not parsed.resource_type or not parsed.valid:
                        continue
                    if parsed.resource_type not in {
                        "115", "quark", "aliyun", "123", "tianyi", "thunder", "baidu",
                        "uc", "mobile", "magnet", "ed2k",
                    }:
                        continue
                    title = base_title
                    if not title:
                        title = parsed.share_code or normalized_link(parsed.share_url)
                    key = normalize_dedupe_key(
                        parsed.resource_type, parsed.url or parsed.share_url,
                        parsed.share_code, parsed.password,
                    )
                    digest = hashlib.md5(
                        f"{channel}|{message.get('post')}|{key}".encode("utf-8", errors="replace")
                    ).hexdigest()[:10]
                    media_type = infer_media_type(f"{title} {text}")
                    results.append(SearchResult(
                        id=f"tg:{parsed.resource_type}:{digest}",
                        title=title,
                        resource_type=parsed.resource_type,
                        cloud_type=parsed.resource_type,
                        url=parsed.url,
                        share_url=parsed.share_url,
                        password=parsed.password,
                        share_code=parsed.share_code,
                        source="tg_channel",
                        source_label="Telegram",
                        channel=channel,
                        channel_name=channel_title,
                        message_url=message_url,
                        published_at=published_at,
                        size_bytes=size_bytes,
                        size_text=size_text,
                        media_type=media_type,
                        tags=["telegram", channel],
                        description=text[:500],
                        group_key=f"tg:{channel}",
                        group_title=channel_title,
                        provider=provider_from_resource_type(parsed.resource_type),
                    ))
                    channel_hits += 1
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.info("Telegram 频道搜索完成: channel=%s messages=%d hits=%d took_ms=%d",
                        channel_title, len(messages), channel_hits, elapsed_ms)
            self.last_channel_stats.append({
                "channel": channel,
                "channel_name": channel_title,
                "ok": True,
                "hit_count": channel_hits,
                "messages": len(messages),
                "took_ms": elapsed_ms,
                "error": "",
            })
        if request.media_type and request.media_type != "mixed":
            filtered = [
                r for r in results
                if not r.media_type or r.media_type == request.media_type
            ]
            if filtered:
                results = filtered
        return results


def normalized_link(url: str) -> str:
    return str(url or "").strip()


__all__ = [
    "TelegramChannelClient",
    "TelegramSearchSource",
    "BS4_AVAILABLE",
]
