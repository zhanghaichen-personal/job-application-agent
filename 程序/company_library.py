"""共享公司库。只保存公开公司资料，不保存简历或投递记录。"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, fields
from pathlib import Path


COLUMNS = (
    "公司",
    "别名",
    "规模档",
    "主营业务",
    "城市方向",
    "公司官网",
    "官方招聘入口",
    "来源及核验日期",
    "启用状态",
    "接入方式",
    "适配器",
)

_SUFFIX = ("股份有限公司", "有限责任公司", "有限公司", "公司")


@dataclass
class Company:
    name: str
    aliases: str = ""
    scale: str = ""
    business: str = ""
    cities: str = ""
    website: str = ""
    careers_url: str = ""
    verified_note: str = ""
    enabled: str = "启用"
    access: str = "手动"
    adapter: str = ""

    def as_row(self) -> dict[str, str]:
        return {
            "公司": self.name,
            "别名": self.aliases,
            "规模档": self.scale,
            "主营业务": self.business,
            "城市方向": self.cities,
            "公司官网": self.website,
            "官方招聘入口": self.careers_url,
            "来源及核验日期": self.verified_note,
            "启用状态": self.enabled or "启用",
            "接入方式": self.access or "手动",
            "适配器": self.adapter,
        }

    def names(self) -> set[str]:
        found = {normalize_name(self.name)}
        for piece in re.split(r"[、,，/|]", self.aliases or ""):
            found.add(normalize_name(piece))
        found.discard("")
        return found

    def active(self) -> bool:
        return (self.enabled or "启用") != "停用"


def normalize_name(text: str) -> str:
    value = re.sub(r"\s+", "", (text or "").strip().casefold())
    value = value.replace("（", "").replace("）", "").replace("(", "").replace(")", "")
    for suffix in _SUFFIX:
        if value.endswith(suffix) and len(value) > len(suffix):
            value = value[: -len(suffix)]
            break
    return value


def load_companies(path: Path) -> list[Company]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = []
        for raw in reader:
            if not raw:
                continue
            name = (raw.get("公司") or "").strip()
            if not name:
                continue
            rows.append(
                Company(
                    name=name,
                    aliases=(raw.get("别名") or "").strip(),
                    scale=(raw.get("规模档") or "").strip(),
                    business=(raw.get("主营业务") or "").strip(),
                    cities=(raw.get("城市方向") or "").strip(),
                    website=(raw.get("公司官网") or "").strip(),
                    careers_url=(raw.get("官方招聘入口") or "").strip(),
                    verified_note=(raw.get("来源及核验日期") or "").strip(),
                    enabled=(raw.get("启用状态") or "启用").strip() or "启用",
                    access=(raw.get("接入方式") or "手动").strip() or "手动",
                    adapter=(raw.get("适配器") or "").strip(),
                )
            )
    return rows


def dump_companies(rows: list[Company]) -> str:
    from io import StringIO

    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(COLUMNS), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(row.as_row())
    return buffer.getvalue()


def save_companies(path: Path, rows: list[Company]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_companies(rows), encoding="utf-8")


def find_company(rows: list[Company], name: str) -> Company | None:
    key = normalize_name(name)
    if not key:
        return None
    for row in rows:
        if key in row.names():
            return row
    return None


def merge_company(rows: list[Company], incoming: Company) -> tuple[list[Company], str]:
    """合并一条公开公司资料。返回新列表和 changed、unchanged、uncertain 之一。"""
    if not incoming.name.strip():
        return rows, "unchanged"
    current = find_company(rows, incoming.name)
    if current is None:
        for alias in incoming.names():
            current = find_company(rows, alias)
            if current:
                break
    if current is None:
        copied = list(rows)
        copied.append(incoming)
        state = "uncertain" if incoming.access == "待核" else "changed"
        return copied, state
    changed = False
    for item in fields(incoming):
        new_value = getattr(incoming, item.name)
        old_value = getattr(current, item.name)
        if item.name == "name":
            continue
        if new_value and not old_value:
            setattr(current, item.name, new_value)
            changed = True
        elif item.name == "verified_note" and new_value and new_value not in old_value:
            current.verified_note = old_value + "；" + new_value if old_value else new_value
            changed = True
        elif item.name == "aliases" and new_value:
            merged = _join_aliases(old_value, new_value, current.name)
            if merged != old_value:
                current.aliases = merged
                changed = True
    if not changed:
        return rows, "unchanged"
    if incoming.access == "待核" or current.access == "待核":
        return rows, "uncertain"
    return rows, "changed"


def _join_aliases(old: str, new: str, name: str) -> str:
    parts: list[str] = []
    seen: set[str] = {normalize_name(name)}
    for piece in re.split(r"[、,，/|]", (old or "") + "、" + (new or "")):
        key = normalize_name(piece)
        if not key or key in seen:
            continue
        seen.add(key)
        parts.append(piece.strip())
    return "、".join(parts)


def same_catalog(left: list[Company], right: list[Company]) -> bool:
    return dump_companies(left) == dump_companies(right)
