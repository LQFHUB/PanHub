# SPDX-License-Identifier: GPL-3.0-or-later
"""标题/年份/季匹配、体积解析、媒体类型推断、去重与画质/集数评估。"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Sequence

from .link_parser import normalize_dedupe_key
from .types import SearchResult

_PUNCT_RE = re.compile(r"[\s\-_.,:;!?/\\|·，。：；！？、（）()\[\]【】<>《》\"'`~@#$%^&*+=]+")
_YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")
_SIZE_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(TB|GB|MB|KB|B|T|G|M|K)(?![A-Za-z])",
    re.IGNORECASE,
)

_QUALITY_TAG_RE = re.compile(
    r"(?:2160p|1080p|720p|480p|4k|uhd|remux|bluray|blu-ray|web-dl|webrip|hdtv|"
    r"h265|h264|hevc|av1|x265|x264|hdr10\+|hdr10|hdr|dolby\s*vision|dovi|\bdv\b)",
    re.IGNORECASE,
)


def normalize_title(text: str) -> str:
    """标题归一化：NFKC + 小写 + 去除空白与标点，保留中英文数字。"""
    if not text:
        return ""
    value = unicodedata.normalize("NFKC", str(text)).lower()
    value = _PUNCT_RE.sub("", value)
    return value


def _normalize_title_core(text: str) -> str:
    """在 normalize_title 基础上剔除常见画质/编码标签，提升匹配命中率。"""
    if not text:
        return ""
    value = unicodedata.normalize("NFKC", str(text))
    value = _QUALITY_TAG_RE.sub(" ", value)
    return normalize_title(value)


def _parse_year(text: str) -> int | None:
    if not text:
        return None
    m = _YEAR_RE.search(str(text))
    return int(m.group(1)) if m else None


def _parse_season(text: str) -> int | None:
    if not text:
        return None
    s = str(text)
    for pattern in (
        r"[Ss](\d{1,2})(?:[Ee]\d{1,3})?",
        r"第\s*(\d{1,2})\s*季",
        r"[Ss]eason\s*(\d{1,2})",
    ):
        m = re.search(pattern, s)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                continue
    return None


def title_matches(
    titles: Sequence[str],
    candidate: str,
    *,
    year: int | None = None,
    candidate_year: int | None = None,
    season: int | None = None,
    strict_year: bool = False,
) -> bool:
    """标题 + 年份 + 季后置匹配。

    - 年份：非严格模式允许 ±1 年误差（如跨年上映/资源标注），严格模式必须相等；
    - 季：候选未标注季时默认放行，标注了季则必须一致。
    """
    cand_raw = str(candidate or "")
    cand_norm = _normalize_title_core(cand_raw)
    if not cand_norm:
        return False
    title_hit = False
    for raw_title in titles or ():
        title_norm = _normalize_title_core(str(raw_title or ""))
        if not title_norm:
            continue
        if title_norm in cand_norm:
            title_hit = True
            break
        # 候选标题比目标标题更长（如目标只写简称）较少见，只在长度接近时反向包含
        if len(cand_norm) >= 2 and len(title_norm) >= 2 and len(title_norm) <= len(cand_norm) + 4:
            if cand_norm in title_norm:
                title_hit = True
                break
    if not title_hit:
        return False

    if year is not None:
        cand_year = candidate_year if candidate_year is not None else _parse_year(cand_raw)
        if cand_year is None:
            if strict_year:
                return False
        else:
            try:
                year_int = int(year)
                cand_year_int = int(cand_year)
            except (TypeError, ValueError):
                return False
            if strict_year:
                if cand_year_int != year_int:
                    return False
            elif abs(cand_year_int - year_int) > 1:
                return False

    if season is not None:
        try:
            season_int = int(season)
        except (TypeError, ValueError):
            season_int = None
        if season_int is not None:
            cand_season = _parse_season(cand_raw)
            if cand_season is not None and cand_season != season_int:
                return False
    return True


def extract_size_text(text: str) -> str:
    """从文本中提取体积字符串，如 ``1.5GB`` / ``800MB``。"""
    if not text:
        return ""
    m = _SIZE_RE.search(str(text))
    if not m:
        return ""
    return f"{m.group(1).replace(',', '')}{m.group(2).upper()}"


_UNIT_FACTORS = {
    "B": 1,
    "K": 1024,
    "KB": 1024,
    "M": 1024 ** 2,
    "MB": 1024 ** 2,
    "G": 1024 ** 3,
    "GB": 1024 ** 3,
    "T": 1024 ** 4,
    "TB": 1024 ** 4,
}


def parse_size_bytes(text: Any) -> int:
    """解析体积文本为字节数，无法解析返回 0。"""
    if text is None:
        return 0
    if isinstance(text, (int, float)):
        return max(0, int(text))
    s = str(text).strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    m = _SIZE_RE.search(s)
    if not m:
        return 0
    try:
        number = float(m.group(1).replace(",", ""))
    except ValueError:
        return 0
    factor = _UNIT_FACTORS.get(m.group(2).upper(), 0)
    return max(0, int(number * factor))


_TV_RE = re.compile(
    r"(?:[Ss]\d{1,2}[Ee]\d{1,3}|[Ss]\d{1,2}(?!\d)|\bEP?\d{1,3}\b|"
    r"第\s*\d{1,3}\s*[集话期]|全\s*\d{1,3}\s*集|共\s*\d{1,3}\s*集|"
    r"更新至?\s*\d{1,3}|更至\s*\d{1,3}|完结|全集|连续剧|剧集|season|\btv\b)",
    re.IGNORECASE,
)
_MOVIE_RE = re.compile(r"(?:电影|剧场版|\bmovie\b|院线|蓝光原盘|\bremux\b)", re.IGNORECASE)


def infer_media_type(text: str, tags: Sequence[str] = ()) -> str:
    """根据标题/标签推断媒体类型，返回 ``tv`` / ``movie`` / ``""``。"""
    combined = " ".join([str(text or "")] + [str(t or "") for t in (tags or ())])
    if not combined.strip():
        return ""
    if _TV_RE.search(combined):
        return "tv"
    if _MOVIE_RE.search(combined):
        return "movie"
    return ""


def dedupe_results(items: Sequence[SearchResult]) -> list[SearchResult]:
    """按规范化链接/分享码去重，保留首次出现项并补全缺失元信息。"""
    seen: dict[str, SearchResult] = {}
    order: list[str] = []
    for item in items or ():
        if item is None:
            continue
        key = normalize_dedupe_key(
            item.resource_type, item.share_url or item.url, item.share_code, item.password,
        )
        if not key:
            continue
        if key not in seen:
            seen[key] = item
            order.append(key)
            continue
        exist = seen[key]
        # 补全缺失字段（不覆盖已有非空值）
        if not exist.password and item.password:
            exist.password = item.password
            if item.password and item.share_url and "password=" not in exist.share_url:
                exist.share_url = item.share_url
        if not exist.size_bytes and item.size_bytes:
            exist.size_bytes = item.size_bytes
            exist.size_text = item.size_text or exist.size_text
        if not exist.media_type and item.media_type:
            exist.media_type = item.media_type
        if not exist.published_at and item.published_at:
            exist.published_at = item.published_at
        if not exist.tags and item.tags:
            exist.tags = list(item.tags)
    return [seen[k] for k in order]


# ---------------------------------------------------------------------------
# 画质与集数评估（供独立订阅洗版使用）
# ---------------------------------------------------------------------------
_RESOLUTION_PATTERNS: list[tuple[str, int]] = [
    ("2160p", 1000),
    ("1080p", 600),
    ("720p", 300),
    ("480p", 100),
]
_MEDIUM_PATTERNS: list[tuple[str, int, int]] = [
    # (名称, 分数, 优先级)
    ("remux", 200, 7),
    ("bluray", 150, 6),
    ("web-dl", 110, 5),
    ("webrip", 80, 4),
    ("hdtv", 50, 3),
    ("dvd", 20, 2),
    ("cam", 5, 1),
]
_DYNAMIC_PATTERNS: list[tuple[str, int, str]] = [
    ("DV", 80, r"dolby\s*vision|\bdovi\b|\bdv\b"),
    ("HDR10+", 70, r"hdr10\+|hdr10p"),
    ("HDR10", 50, r"hdr10(?!\+)"),
    ("HDR", 40, r"\bhdr\b"),
]
_CODEC_PATTERNS: list[tuple[str, int, int]] = [
    ("AV1", 25, 3),
    ("HEVC", 20, 2),
    ("H.264", 10, 1),
]


def _detect_resolution(text: str) -> str:
    if re.search(r"(?:2160p|\b4k\b|uhd)", text, re.IGNORECASE):
        return "2160p"
    for name in ("1080p", "720p", "480p"):
        if re.search(name, text, re.IGNORECASE):
            return name
    if re.search(r"\bfhd\b", text, re.IGNORECASE):
        return "1080p"
    return ""


def _detect_medium(text: str) -> str:
    rules: list[tuple[str, str, int]] = [
        ("remux", r"remux", 7),
        ("bluray", r"blu-?ray|蓝光原盘|原盘|bdrip|bd25|bd50", 6),
        ("web-dl", r"web[-\s]?dl", 5),
        ("webrip", r"web[-\s]?rip", 4),
        ("hdtv", r"hdtv|高清电视", 3),
        ("dvd", r"\bdvd\b|dvdrip", 2),
        ("cam", r"\bcam\b|hdcam|枪版|tc版", 1),
    ]
    best = ("", -1)
    for name, pattern, priority in rules:
        if re.search(pattern, text, re.IGNORECASE) and priority > best[1]:
            best = (name, priority)
    return best[0]


def _detect_dynamic_range(text: str) -> str:
    for name, _score, pattern in _DYNAMIC_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return name
    return ""


def _detect_codec(text: str) -> str:
    rules: list[tuple[str, int, str]] = [
        ("AV1", 3, r"\bav1\b"),
        ("HEVC", 2, r"hevc|h\.?265|x265"),
        ("H.264", 1, r"h\.?264|x264|\bavc\b"),
    ]
    best = ("", -1)
    for name, priority, pattern in rules:
        if re.search(pattern, text, re.IGNORECASE) and priority > best[1]:
            best = (name, priority)
    return best[0]


_VIDEO_EXTENSIONS = {
    ".mkv", ".mp4", ".ts", ".m2ts", ".avi", ".mov", ".wmv", ".flv",
    ".rmvb", ".rm", ".webm", ".m4v", ".mpg", ".mpeg", ".vob", ".mts",
}

# v0.9.1：默认视频白名单绝不含 .iso，ISO 原盘资源由独立 ISO 特征识别并跳过。
_ISO_SIDECAR_EXTENSIONS = {
    ".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup", ".nfo",
    ".jpg", ".jpeg", ".png", ".webp", ".txt", ".md", ".url",
}
_ISO_TEXT_PATTERNS = (
    re.compile(r"\.iso(?=$|[\s\]\)】»»,;，；]|\.\d{1,3}$)", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9])iso(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(
        r"(?<![A-Za-z0-9])(?:bd|dvd|uhd|bd25|bd50|4k|bluray|blu[-_.\s]*ray)"
        r"[-_.\s]*iso(?![A-Za-z0-9])",
        re.IGNORECASE,
    ),
    re.compile(r"(?<![A-Za-z0-9])bdmv(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(r"(?:蓝光原盘|蓝光|原盘)[-_.\s]*iso", re.IGNORECASE),
)


def is_iso_resource(text: str, tags: Sequence[str] = ()) -> bool:
    """判断标题/标签/文件名是否明确指向 ISO 原盘格式资源。

    仅匹配 ``.iso`` 扩展名、独立词 ``ISO``、``BDISO`` / ``DVDISO`` / ``UHD-ISO`` /
    ``蓝光ISO`` / ``原盘ISO`` / ``BDMV`` 等明确原盘特征；使用 ASCII 字母数字边界，
    不会误杀 ``Prison`` / ``Episode`` / ``Poison``，也不会影响
    ``BluRay Remux`` / ``UHD BluRay MKV`` 等正常资源。
    """
    parts = [text]
    if isinstance(tags, str):
        parts.append(tags)
    elif tags:
        parts.extend(list(tags))
    for raw in parts:
        if raw is None:
            continue
        value = unicodedata.normalize("NFKC", str(raw))
        if not value.strip():
            continue
        for pattern in _ISO_TEXT_PATTERNS:
            if pattern.search(value):
                return True
    return False


def is_iso_filename(name: str) -> bool:
    """判断文件名是否为 ISO 格式（含明确 ISO 标记，忽略字幕/图片等旁路文件）。"""
    text = unicodedata.normalize("NFKC", str(name or "")).strip().lower()
    if not text:
        return False
    base = text.rsplit("/", 1)[-1]
    if not base:
        return False
    if base.endswith(".iso") or re.search(r"\.iso\.\d{1,3}$", base):
        return True
    ext = ("." + base.rsplit(".", 1)[-1]) if "." in base else ""
    if ext in _ISO_SIDECAR_EXTENSIONS:
        return False
    return is_iso_resource(base)


def is_video_filename(name: str) -> bool:
    """按扩展名判断是否为视频文件名（忽略目录与字幕/图片等旁路文件，绝不含 .iso）。"""
    text = str(name or "").strip().lower()
    if not text:
        return False
    base = text.rsplit("/", 1)[-1]
    if "." not in base:
        return False
    return ("." + base.rsplit(".", 1)[-1]) in _VIDEO_EXTENSIONS


def _extract_explicit_season(text: str) -> int | None:
    for pattern in (
        r"[Ss](\d{1,2})[\s._-]*[Ee]\d{1,3}",
        r"[Ss]eason[\s._-]*(\d{1,2})",
        r"第\s*(\d{1,2})\s*季",
    ):
        m = re.search(pattern, text)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                continue
    return None


def parse_episode_numbers(filename: str, *, season: int | None = None) -> list[int]:
    """从单个视频文件名解析集号列表。

    支持 ``S01E05``、``E05``、``EP05``、``第05集`` 及区间 ``S01E01-E08`` /
    ``第1-8集``。若文件名显式标注了季号且与目标 ``season`` 不一致，返回空列表；
    单季文件名未标注季号时默认放行。
    """
    raw = unicodedata.normalize("NFKC", str(filename or "")).upper()
    if not raw:
        return []
    if not is_video_filename(raw):
        return []
    explicit_season = _extract_explicit_season(raw)
    if season is not None and explicit_season is not None and explicit_season != int(season):
        return []
    episodes: set[int] = set()

    # 1) S01E01-E08 / S01E01-08 / S01E01~E08 / S01E01E02
    for m in re.finditer(
        r"S\d{1,2}[\s._-]*E(\d{1,3})\s*(?:-|~|至|到|_)\s*(?:E)?(\d{1,3})",
        raw,
    ):
        start, end = int(m.group(1)), int(m.group(2))
        if 0 < start <= end <= 999:
            episodes.update(range(start, end + 1))

    # 2) 单集/多集 S01E05、S01E05E06
    for m in re.finditer(r"S\d{1,2}[\s._-]*E(\d{1,3})", raw):
        ep = int(m.group(1))
        if 0 < ep <= 999:
            episodes.add(ep)
    for m in re.finditer(r"[\s._-]E(\d{1,3})(?![0-9])", raw):
        ep = int(m.group(1))
        if 0 < ep <= 999:
            episodes.add(ep)

    # 3) 第1-8集 / 第05集 / 第5话 / 第3期
    for m in re.finditer(r"第\s*(\d{1,3})\s*(?:-|~|至|到)\s*(\d{1,3})\s*[集话期]", raw):
        start, end = int(m.group(1)), int(m.group(2))
        if 0 < start <= end <= 999:
            episodes.update(range(start, end + 1))
    for m in re.finditer(r"第\s*(\d{1,3})\s*[集话期]", raw):
        ep = int(m.group(1))
        if 0 < ep <= 999:
            episodes.add(ep)

    # 4) EP05 / E05 独立标记（避免误伤 x265/HEVC 等编码文本）
    for m in re.finditer(r"(?<![A-Z0-9])EP[\s._-]?(\d{1,3})(?![0-9])", raw):
        ep = int(m.group(1))
        if 0 < ep <= 999:
            episodes.add(ep)
    for m in re.finditer(r"(?<![A-Z0-9])E[\s._-]?(\d{1,3})(?![0-9])", raw):
        ep = int(m.group(1))
        if 0 < ep <= 999:
            episodes.add(ep)
    return sorted(episodes)


def parse_episode_count(text: str) -> int:
    """解析集数：S01E01-E24 / 全24集 / EP01-12 / 更新至16集 / 第1-24集。"""
    if not text:
        return 0
    s = str(text)
    # S01E01-E24 / S01E01-24 / S01E01~E24
    m = re.search(r"[Ss]\d{1,2}[Ee](\d{1,3})\s*[-~至到]\s*[Ee]?(\d{1,3})", s)
    if m:
        start, end = int(m.group(1)), int(m.group(2))
        if end >= start > 0:
            return end - start + 1
    # EP01-12 / E01-E12
    m = re.search(r"(?:^|[^A-Za-z])[Ee][Pp]?(\d{1,3})\s*[-~至到]\s*[Ee]?[Pp]?(\d{1,3})\b", s)
    if m:
        start, end = int(m.group(1)), int(m.group(2))
        if end >= start > 0:
            return end - start + 1
    # 第01-24集 / 第1~24集
    m = re.search(r"第\s*(\d{1,3})\s*[-~至到]\s*(\d{1,3})\s*[集话期]", s)
    if m:
        start, end = int(m.group(1)), int(m.group(2))
        if end >= start > 0:
            return end - start + 1
    # 全24集 / 共24集 / 24集全
    for pattern in (r"全\s*(\d{1,3})\s*[集话期]", r"共\s*(\d{1,3})\s*[集话期]", r"(\d{1,3})\s*[集话期]\s*全"):
        m = re.search(pattern, s)
        if m:
            count = int(m.group(1))
            if count > 0:
                return count
    # 更新至16集 / 更至16集 / 更新到16
    m = re.search(r"更新(?:至|到)?\s*(\d{1,3})\s*[集话期]?", s)
    if m:
        count = int(m.group(1))
        if count > 0:
            return count
    m = re.search(r"更至\s*(\d{1,3})\s*[集话期]?", s)
    if m:
        count = int(m.group(1))
        if count > 0:
            return count
    # 单集 S01E05 / EP05
    m = re.search(r"[Ss]\d{1,2}[Ee](\d{1,3})\b", s)
    if m:
        return 1
    m = re.search(r"\b[Ee][Pp](\d{1,3})\b", s)
    if m:
        return 1
    # 纯 "24集"
    m = re.search(r"(?<!\d)(\d{1,3})\s*[集话期]", s)
    if m:
        count = int(m.group(1))
        if 0 < count <= 999:
            return count
    return 0


def parse_quality_info(title: str, tags: Sequence[str] = ()) -> dict[str, Any]:
    """提取分辨率/介质/动态范围/编码，输出综合评分与集数。"""
    text = " ".join([str(title or "")] + [str(t or "") for t in (tags or ())])
    resolution = _detect_resolution(text)
    medium = _detect_medium(text)
    dynamic_range = _detect_dynamic_range(text)
    codec = _detect_codec(text)
    episode_count = parse_episode_count(text)

    score = 0
    for name, points in _RESOLUTION_PATTERNS:
        if resolution == name:
            score += points
            break
    for name, points, _priority in _MEDIUM_PATTERNS:
        if medium == name:
            score += points
            break
    for name, points, _pattern in _DYNAMIC_PATTERNS:
        if dynamic_range == name:
            score += points
            break
    for name, points, _priority in _CODEC_PATTERNS:
        if codec == name:
            score += points
            break
    # 影视/剧集候选优先级：4K Remux 稳居最高，其次 4K / Remux，
    # 明显高于普通 1080p WEB-DL / WEBRip，避免同分或倒挂。
    if resolution == "2160p" and medium == "remux":
        score += 140
    elif resolution == "2160p":
        score += 70
    elif medium == "remux":
        score += 50
    elif medium in {"web-dl", "webrip"} and resolution == "1080p":
        score += 0
    return {
        "resolution": resolution,
        "medium": medium,
        "source": medium,
        "dynamic_range": dynamic_range,
        "hdr": dynamic_range,
        "codec": codec,
        "video_codec": codec,
        "quality_score": int(score),
        "episode_count": int(episode_count),
    }
