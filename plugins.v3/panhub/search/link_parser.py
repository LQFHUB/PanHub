# SPDX-License-Identifier: GPL-3.0-or-later
"""多网盘分享链接规范化与提取码解析。

覆盖 115 / 夸克 / 阿里云盘 / 123 云盘 / 天翼云盘 / 迅雷云盘 / 百度网盘 / UC / 移动云盘
以及 magnet / ed2k，结构不写死为 115 专属。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

SUPPORTED_RESOURCE_TYPES = (
    "115", "quark", "aliyun", "123", "tianyi", "thunder", "baidu", "uc", "mobile", "magnet", "ed2k",
)

# 域名 -> resource_type（按后缀匹配）
DOMAIN_TYPE_MAP: dict[str, str] = {
    "115.com": "115",
    "115cdn.com": "115",
    "anxia.com": "115",
    "pan.quark.cn": "quark",
    "drive-pc.quark.cn": "quark",
    "quark.cn": "quark",
    "aliyundrive.com": "aliyun",
    "alipan.com": "aliyun",
    "123pan.com": "123",
    "123pan.cn": "123",
    "123684.com": "123",
    "123865.com": "123",
    "123912.com": "123",
    "cloud.189.cn": "tianyi",
    "pan.xunlei.com": "thunder",
    "xunlei.com": "thunder",
    "pan.baidu.com": "baidu",
    "yun.baidu.com": "baidu",
    "drive.uc.cn": "uc",
    "fast.uc.cn": "uc",
    "caiyun.139.com": "mobile",
    "yun.139.com": "mobile",
}

PROVIDER_MAP: dict[str, str] = {
    "115": "p115",
    "quark": "pquark",
    "aliyun": "paliyun",
    "123": "p123",
    "tianyi": "ptianyi",
    "thunder": "pthunder",
    "baidu": "pbaidu",
    "uc": "puc",
    "mobile": "pmobile",
}
PROVIDER_TO_TYPE: dict[str, str] = {v: k for k, v in PROVIDER_MAP.items()}

PASSWORD_QUERY_KEYS = ("password", "pwd", "receive_code", "code", "passcode")
_PASSWORD_LABEL_RE = re.compile(
    r"(?:提取码|访问码|提取密码|分享密码|分享码|密码|口令|pwd|password|passcode|code)"
    r"\s*[:：=]?\s*[\[\(（【]?\s*([A-Za-z0-9]{4,16})",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s<>\"'，。；、）)】\]]+", re.IGNORECASE)
_STANDALONE_PWD_RE = re.compile(r"^[A-Za-z0-9]{4,8}$")
_NOISE_RES = (
    re.compile(r"^\d+(?:\.\d+)?\s*(?:gb|tb|mb|kb|g|m|k)$", re.IGNORECASE),
    re.compile(r"^s\d{1,2}e\d{1,3}$", re.IGNORECASE),
    re.compile(r"^ep?\d{1,3}$", re.IGNORECASE),
    re.compile(r"^#", re.IGNORECASE),
    re.compile(r"^@", re.IGNORECASE),
)


@dataclass(slots=True)
class ParsedShareLink:
    resource_type: str
    url: str
    share_url: str
    share_code: str = ""
    password: str = ""
    valid: bool = False
    message: str = ""


def provider_from_resource_type(resource_type: str) -> str:
    return PROVIDER_MAP.get(str(resource_type or "").lower(), "")


def resource_type_from_provider(provider: str) -> str:
    return PROVIDER_TO_TYPE.get(str(provider or "").lower(), "")


def _extract_first_url(text: str) -> str:
    if not text:
        return ""
    s = str(text).strip()
    if s.lower().startswith(("http://", "https://", "magnet:", "ed2k://")):
        return s
    match = _URL_RE.search(s)
    return match.group(0).rstrip(".,;") if match else ""


def _domain_type(host: str) -> str:
    host = (host or "").lower().strip(".")
    if not host:
        return ""
    # 优先精确匹配，其次后缀匹配
    if host in DOMAIN_TYPE_MAP:
        return DOMAIN_TYPE_MAP[host]
    for domain, rtype in DOMAIN_TYPE_MAP.items():
        if host.endswith("." + domain):
            return rtype
    return ""


def resource_type_from_url(url: str) -> str:
    """根据 URL 推断 resource_type，未知返回空字符串。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    lowered = raw.lower()
    if lowered.startswith("magnet:"):
        return "magnet"
    if lowered.startswith("ed2k://"):
        return "ed2k"
    candidate = raw
    if "://" not in candidate:
        candidate = "https://" + candidate.lstrip("/")
    try:
        parsed = urlparse(candidate)
    except Exception:
        return ""
    if parsed.scheme.lower() not in {"http", "https"}:
        return ""
    return _domain_type(parsed.hostname or "")


def extract_password_from_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        query = parse_qs(parsed.query)
        for key, values in query.items():
            if key.lower() in PASSWORD_QUERY_KEYS and values:
                value = str(values[0]).strip()
                if value:
                    return value
    except Exception:
        pass
    # 兜底正则（部分链接把 ?pwd= 写在 fragment 内）
    m = re.search(r"(?:pwd|password|receive_code)[=/]([A-Za-z0-9]{4,16})", raw, re.IGNORECASE)
    return m.group(1) if m else ""


def extract_password_from_text(text: str) -> str:
    """从正文提取分享提取码：先标签匹配，再独占一行 4~8 位字母数字。"""
    if not text:
        return ""
    content = str(text)
    m = _PASSWORD_LABEL_RE.search(content)
    if m:
        candidate = m.group(1)
        if candidate and not any(rx.search(candidate) for rx in _NOISE_RES):
            return candidate
    for raw_line in content.splitlines():
        line = raw_line.strip().strip("\"'[]()（）【】<>《》")
        if not line or len(line) > 16:
            continue
        for token in re.split(r"[\s,，;；|/]+", line):
            token = token.strip().strip("\"'[]()（）【】<>《》")
            if not token or not _STANDALONE_PWD_RE.match(token):
                continue
            if token.lower() in {"http", "https", "www", "link", "code", "pass"}:
                continue
            if any(rx.search(token) for rx in _NOISE_RES):
                continue
            return token
    return ""


def extract_115_share_code(url: str) -> str:
    """提取 115 分享码（支持 115.com / 115cdn.com / anxia.com 的 /s/<code>）。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw.lstrip("/")
    try:
        parsed = urlparse(raw)
    except Exception:
        return ""
    if _domain_type(parsed.hostname or "") != "115":
        return ""
    m = re.search(r"/s/([A-Za-z0-9]+)", parsed.path or "")
    return m.group(1) if m else ""


def _extract_share_code(resource_type: str, url: str) -> str:
    if resource_type == "115":
        return extract_115_share_code(url)
    raw = str(url or "").strip()
    try:
        parsed = urlparse(raw if "://" in raw else "https://" + raw.lstrip("/"))
    except Exception:
        return ""
    path = parsed.path or ""
    m = re.search(r"/(?:s|t)/([A-Za-z0-9_-]+)", path)
    if m:
        return m.group(1)
    parts = [p for p in path.split("/") if p]
    return parts[-1] if parts else ""


def _strip_password_query(url: str) -> str:
    raw = str(url or "").strip()
    try:
        parsed = urlparse(raw if "://" in raw else "https://" + raw.lstrip("/"))
    except Exception:
        return raw
    query_pairs = parse_qs(parsed.query, keep_blank_values=True)
    kept = {
        k: v for k, v in query_pairs.items()
        if k.lower() not in PASSWORD_QUERY_KEYS
    }
    flat: list[tuple[str, str]] = []
    for k, v in kept.items():
        for item in v:
            flat.append((k, item))
    new_query = urlencode(flat)
    return urlunparse(parsed._replace(query=new_query))


def append_share_password(resource_type: str, url: str, password: str) -> str:
    """把提取码拼入分享链接查询参数；magnet/ed2k 原样返回。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    rtype = str(resource_type or "").lower() or resource_type_from_url(raw)
    if rtype in {"magnet", "ed2k"}:
        return raw
    password = str(password or "").strip()
    if not password:
        return raw
    base = _strip_password_query(raw)
    if "://" not in base:
        base = "https://" + base.lstrip("/")
    try:
        parsed = urlparse(base)
    except Exception:
        return raw
    key = "pwd" if rtype == "baidu" else "password"
    query = parse_qs(parsed.query, keep_blank_values=True)
    flat: list[tuple[str, str]] = []
    for k, values in query.items():
        for item in values:
            flat.append((k, item))
    flat.append((key, password))
    return urlunparse(parsed._replace(query=urlencode(flat)))


def parse_share_link(url: str, text: str = "") -> ParsedShareLink:
    """解析分享链接与可选正文，返回规范化 ParsedShareLink。"""
    raw_url = str(url or "").strip()
    body = str(text or "")
    if not raw_url:
        raw_url = _extract_first_url(body)
    else:
        extracted = _extract_first_url(raw_url)
        if extracted and not raw_url.lower().startswith(("magnet:", "ed2k://")):
            raw_url = extracted

    if not raw_url:
        return ParsedShareLink("", "", "", valid=False, message="缺少分享链接")

    resource_type = resource_type_from_url(raw_url)
    if not resource_type:
        return ParsedShareLink("", raw_url, raw_url, valid=False, message="不支持的网盘链接")

    if resource_type in {"magnet", "ed2k"}:
        return ParsedShareLink(
            resource_type=resource_type,
            url=raw_url,
            share_url=raw_url,
            share_code="",
            password="",
            valid=raw_url.lower().startswith(("magnet:", "ed2k://")),
            message="" if raw_url.lower().startswith(("magnet:", "ed2k://")) else "链接格式无效",
        )

    if "://" not in raw_url:
        raw_url = "https://" + raw_url.lstrip("/")
    try:
        parsed = urlparse(raw_url)
    except Exception as exc:
        return ParsedShareLink(resource_type, raw_url, raw_url, valid=False, message=f"URL 解析失败: {exc}")
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return ParsedShareLink(resource_type, raw_url, raw_url, valid=False, message="链接协议或主机名无效")

    password = extract_password_from_url(raw_url)
    if not password and body:
        password = extract_password_from_text(body)
    share_code = _extract_share_code(resource_type, raw_url)
    share_url = append_share_password(resource_type, raw_url, password)
    # 规范化：去掉 hash fragment
    share_url = urlunparse(urlparse(share_url)._replace(fragment=""))
    valid = bool(resource_type in SUPPORTED_RESOURCE_TYPES)
    message = "" if valid else f"暂不支持的网盘类型: {resource_type}"
    return ParsedShareLink(
        resource_type=resource_type,
        url=raw_url,
        share_url=share_url,
        share_code=share_code,
        password=password,
        valid=valid,
        message=message,
    )


def normalize_dedupe_key(resource_type: str, url: str, share_code: str = "", password: str = "") -> str:
    """生成用于去重的规范化 key（优先分享码，其次去参数 URL + 提取码）。"""
    rtype = str(resource_type or "").lower() or resource_type_from_url(url)
    code = str(share_code or "").strip()
    if not code:
        code = _extract_share_code(rtype, url)
    if code:
        return f"{rtype}:{code}"
    raw = str(url or "").strip()
    if rtype in {"magnet", "ed2k"}:
        return f"{rtype}:{raw}"
    base = _strip_password_query(raw).rstrip("/")
    return f"{rtype}:{base}"
