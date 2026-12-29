# -*- coding: utf-8 -*-
"""Item metadata index for bag skills (M3): name/alias -> page, sort order.

Reads the ``page`` / ``sort_order`` / ``aliases`` columns of the imported
``item.csv`` (BetterGI ``ItemMetadataCache`` port).  The BetterGI 0.67.2 CSV
has no ``aliases`` column, so a small built-in shorthand table fills the most
common spoken aliases; unknown names return ``found: false``.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
import threading

from sash import grid_scan as gs
from sash import ui_models as um

# BetterGI 0.67.2 item.csv has no "aliases" column; common spoken shorthands.
# Values must be canonical item_name values present in item.csv.
BUILTIN_ALIASES = {
    "白铁": "白铁块",
    "水晶": "水晶块",
    "魔晶": "魔晶块",
    "星银": "星银矿石",
    "紫晶": "紫晶块",
    "萃凝": "萃凝晶",
    "虹滴": "虹滴晶",
    "原胚": None,  # ambiguous on its own: deliberately unresolved
}


@dataclass(frozen=True)
class ItemMeta:
    name: str
    page: str | None
    page_label: str | None
    sort_order: int | None
    aliases: tuple[str, ...]
    class_id: str | None = None
    quality_level: int = -1
    is_relic: bool = False

    def as_dict(self, query: str | None = None) -> dict:
        return {
            "name": query if query is not None else self.name,
            "found": True,
            "matched_name": self.name,
            "page": self.page,
            "page_label": self.page_label,
            "sort_order": self.sort_order,
            "aliases": list(self.aliases),
            "is_ambiguous": len(self.aliases) > 1,
            "quality_level": self.quality_level,
            "is_relic": self.is_relic,
        }


def _split_aliases(raw: str | None, name: str) -> tuple[str, ...]:
    result: list[str] = []
    for part in str(raw or "").split("|"):
        alias = part.strip()
        if alias and alias not in result:
            result.append(alias)
    if name and name not in result:
        result.append(name)
    return tuple(result)


class BagMetaIndex:
    """Lookup table built from ``item.csv``."""

    def __init__(self, entries: dict[str, ItemMeta]):
        self.entries = entries
        self._by_name = {name.casefold(): entry for name, entry in entries.items()}
        self._by_alias: dict[str, ItemMeta] = {}
        for entry in entries.values():
            for alias in entry.aliases:
                if alias == entry.name:
                    continue
                self._by_alias.setdefault(alias.casefold(), entry)
        for alias, canonical in BUILTIN_ALIASES.items():
            if not canonical:
                continue
            entry = self._by_name.get(canonical.casefold())
            if entry is not None:
                self._by_alias.setdefault(alias.casefold(), entry)

    @property
    def size(self) -> int:
        return len(self.entries)

    def lookup(self, query) -> dict:
        text = str(query or "").strip()
        result = {
            "name": text,
            "found": False,
            "matched_name": None,
            "page": None,
            "page_label": None,
            "sort_order": None,
            "aliases": [text] if text else [],
            "is_ambiguous": False,
            "quality_level": -1,
            "is_relic": False,
        }
        if not text:
            return result
        key = text.casefold()
        entry = self._by_name.get(key) or self._by_alias.get(key)
        if entry is None and len(key) >= 2:
            matches = []
            for candidate in self.entries.values():
                cname = candidate.name.casefold()
                if key in cname or cname in key:
                    matches.append(candidate)
            if len(matches) == 1:
                entry = matches[0]
        if entry is None:
            return result
        return entry.as_dict(text)

    def lookup_many(self, names) -> list[dict]:
        return [self.lookup(name) for name in (names or [])]


_INDEX_CACHE: dict[str, tuple[float, BagMetaIndex]] = {}
_INDEX_LOCK = threading.Lock()


def build_index(csv_path) -> BagMetaIndex:
    """Parse ``item.csv`` into a :class:`BagMetaIndex` (pure CSV, no ONNX)."""
    path = Path(csv_path)
    entries: dict[str, ItemMeta] = {}
    aliases_by_name: dict[str, list[str]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        columns = {str(c).strip().lower(): c for c in (reader.fieldnames or [])}
        if "item_name" not in columns:
            raise ValueError("item.csv missing column: item_name")
        name_col = columns["item_name"]
        class_col = columns.get("item_class_id")
        quality_col = columns.get("quality_level")
        page_col = columns.get("page")
        sort_col = columns.get("sort_order")
        alias_col = columns.get("aliases")
        for row in reader:
            name = str(row.get(name_col) or "").strip()
            if not name:
                continue
            page_label_raw = str(row.get(page_col) or "").strip() if page_col else ""
            page = gs.normalize_page(page_label_raw) if page_label_raw else None
            page_label = gs.page_label(page) if page else (page_label_raw or None)
            sort_order = None
            if sort_col:
                raw_sort = str(row.get(sort_col) or "").strip()
                if raw_sort:
                    try:
                        sort_order = int(raw_sort)
                    except ValueError:
                        sort_order = None
            class_id = str(row.get(class_col) or "").strip() if class_col else ""
            is_relic = class_id.lower().startswith("relic:")
            quality = -1
            if is_relic and quality_col:
                try:
                    quality = int(str(row.get(quality_col) or "").strip())
                except ValueError:
                    quality = -1
            aliases = list(_split_aliases(str(row.get(alias_col) or "") if alias_col else "", name))
            if name in entries:
                existing = entries[name]
                merged = list(existing.aliases)
                for alias in aliases:
                    if alias not in merged:
                        merged.append(alias)
                entries[name] = ItemMeta(
                    name=name,
                    page=existing.page or page,
                    page_label=existing.page_label or page_label,
                    sort_order=existing.sort_order if existing.sort_order is not None else sort_order,
                    aliases=tuple(merged),
                    class_id=existing.class_id or class_id or None,
                    quality_level=existing.quality_level if existing.quality_level >= 0 else quality,
                    is_relic=existing.is_relic or is_relic,
                )
            else:
                entries[name] = ItemMeta(
                    name=name,
                    page=page,
                    page_label=page_label,
                    sort_order=sort_order,
                    aliases=tuple(aliases),
                    class_id=class_id or None,
                    quality_level=quality,
                    is_relic=is_relic,
                )
    return BagMetaIndex(entries)


def get_meta_index(models_dir=None) -> BagMetaIndex:
    directory = um.models_dir(models_dir)
    csv_path = directory / "item.csv"
    if not csv_path.is_file():
        raise RuntimeError(
            "models_unavailable: run tools/import_bettergi_models.py --src <bettergi release>")
    mtime = csv_path.stat().st_mtime
    key = str(csv_path.resolve())
    with _INDEX_LOCK:
        cached = _INDEX_CACHE.get(key)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        index = build_index(csv_path)
        _INDEX_CACHE[key] = (mtime, index)
        return index


def lookup_names(names, models_dir=None) -> list[dict]:
    return get_meta_index(models_dir).lookup_many(names)


def reset_meta_cache() -> None:
    with _INDEX_LOCK:
        _INDEX_CACHE.clear()


__all__ = [
    "BUILTIN_ALIASES", "BagMetaIndex", "ItemMeta", "build_index", "get_meta_index",
    "lookup_names", "reset_meta_cache",
]
