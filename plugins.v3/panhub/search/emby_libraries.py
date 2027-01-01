# SPDX-License-Identifier: GPL-3.0-or-later
"""Best-effort library labels for Discover, using the configured Emby server."""
from __future__ import annotations

import time
import unicodedata
from collections import defaultdict
from collections.abc import Iterator
from threading import Lock
from typing import Any


def _title(value: Any) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def _titles(*values: Any) -> set[str]:
    return {_title(value) for value in values} - {""}


def _ids(values: dict[str, Any]) -> dict[str, str]:
    return {key.lower(): str(val).strip().lower() for key, val in values.items()
            if isinstance(key, str) and isinstance(val, (str, int)) and str(val).strip()}


class _Catalog:
    def __init__(self) -> None:
        self.by_id: dict[tuple[str, str, str], set[str]] = defaultdict(set)
        self.by_title: dict[tuple[str, str], list[tuple[str, str, dict[str, str]]]] = defaultdict(list)

    def add(self, name: str, item: dict[str, Any]) -> None:
        kind = {"Movie": "movie", "Series": "tv"}.get(str(item.get("Type")))
        if not kind:
            return
        raw_ids = item.get("ProviderIds")
        ids = _ids(raw_ids) if isinstance(raw_ids, dict) else {}
        for provider, identifier in ids.items():
            self.by_id[kind, provider, identifier].add(name)
        year = str(item.get("ProductionYear") or "")
        for title in _titles(item.get("Name"), item.get("OriginalTitle")):
            self.by_title[kind, title].append((name, year, ids))

    def names_for(self, item: dict[str, Any]) -> list[str]:
        kind = str(item.get("media_type") or "")
        ids = _ids({key: item.get(f"{key}_id") for key in ("tmdb", "imdb", "douban")})
        matches: set[str] = set()
        for provider, identifier in ids.items():
            matches.update(self.by_id.get((kind, provider, identifier), ()))
        # Douban 热门条目可能只有标题和豆瓣 ID（Emby 通常未刮削该 ID）。
        # 有年份时按精确标题+年份匹配；缺年份时只接受不指向多个作品的精确标题。
        year = str(item.get("year") or "")
        candidates = [
            (name, candidate_year, candidate_ids)
            for title in _titles(item.get("title"), item.get("original_title"))
            for name, candidate_year, candidate_ids in self.by_title.get((kind, title), ())
            if (not year or year == candidate_year)
            and all(candidate_ids.get(key, val) == val for key, val in ids.items())
        ]
        if not year and candidates:
            years = {candidate_year for _, candidate_year, _ in candidates if candidate_year}
            ids_by_provider: dict[str, set[str]] = defaultdict(set)
            for _, _, candidate_ids in candidates:
                for provider, identifier in candidate_ids.items():
                    ids_by_provider[provider].add(identifier)
            if len(years) > 1 or any(len(values) > 1 for values in ids_by_provider.values()):
                candidates = []
        matches.update(name for name, _, _ in candidates)
        return sorted(matches, key=lambda name: (name.casefold(), name))


class EmbyLibraryLabels:
    """Cache a paginated media index per plugin instance (no paths or secrets in API output)."""

    page_size = 500
    ttl = 300
    retry_ttl = 20
    budget = 5

    def __init__(self) -> None:
        self._lock = Lock()
        self._snapshot = ((), 0.0, _Catalog())

    def annotate(self, items: list[dict[str, Any]], conn: dict[str, Any]) -> None:
        if not items:
            return
        host = str(conn.get("host") or "").strip().rstrip("/")
        key = str(conn.get("apikey") or "").strip()
        catalog = self._get_catalog(host, key) if host and key else _Catalog()
        for item in items:
            item["emby_library_names"] = catalog.names_for(item)

    def _get_catalog(self, host: str, key: str) -> _Catalog:
        identity = (host, key)
        previous, expires, catalog = self._snapshot
        if previous == identity and time.monotonic() < expires:
            return catalog
        if not self._lock.acquire(blocking=False):
            return catalog if previous == identity else _Catalog()
        try:
            previous, expires, catalog = self._snapshot
            if previous == identity and time.monotonic() < expires:
                return catalog
            try:
                catalog, complete = self._load(host, key)
            except Exception:
                # A missing permission, old Emby server or connection failure
                # must not prevent the upstream charts from rendering.
                catalog, complete = _Catalog(), False
            self._snapshot = (identity, time.monotonic() + (self.ttl if complete else self.retry_ttl), catalog)
            return catalog
        finally:
            self._lock.release()

    def _load(self, host: str, key: str) -> tuple[_Catalog, bool]:
        import httpx

        catalog = _Catalog()
        complete = True
        deadline = time.monotonic() + self.budget
        with httpx.Client(headers={"X-Emby-Token": key}, trust_env=False, follow_redirects=False) as client:
            def get(path: str, **params: Any) -> Any:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Emby catalog budget expired")
                response = client.get(host + path, params=params, timeout=min(2.0, remaining))
                response.raise_for_status()
                return response.json()

            def scan(path: str, **params: Any) -> Iterator[dict[str, Any]]:
                start = 0
                while True:
                    page = get(path, StartIndex=start, Limit=self.page_size, **params)
                    batch = page.get("Items") if isinstance(page, dict) else None
                    if not isinstance(batch, list):
                        raise ValueError("Malformed Emby response")
                    yield from (row for row in batch if isinstance(row, dict))
                    start += len(batch)
                    total = page.get("TotalRecordCount")
                    if not batch or (isinstance(total, int) and start >= total) or (
                        not isinstance(total, int) and len(batch) < self.page_size
                    ):
                        break

            try:
                folders = list(scan("/Library/VirtualFolders/Query"))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (404, 405):
                    raise
                # 兼容仍使用旧虚拟库列表路由的 Emby 版本。
                folders = get("/Library/VirtualFolders")
                if not isinstance(folders, list):
                    return catalog, False
            seen_ids = set()
            for folder in folders:
                if not isinstance(folder, dict):
                    continue
                folder_id = str(folder.get("Id") or folder.get("ItemId") or "").strip()
                name = str(folder.get("Name") or "").strip()
                if not folder_id or not name or folder_id in seen_ids:
                    continue
                seen_ids.add(folder_id)
                try:
                    for item in scan("/Items", ParentId=folder_id, Recursive="true", IncludeItemTypes="Movie,Series",
                                     Fields="ProviderIds,OriginalTitle,ProductionYear", EnableImages="false", SortBy="SortName"):
                        catalog.add(name, item)
                except (httpx.HTTPError, TimeoutError, ValueError):
                    complete = False
                    if time.monotonic() >= deadline:
                        break
        return catalog, complete
