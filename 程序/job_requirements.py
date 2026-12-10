"""读取和局部更新《求职要求.md》。这里只记录求职者自己的条件。"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path


UNSET = "未说明"
LEVELS = ("必须满足", "优先考虑", "不限", "未说明")

SECTIONS: list[tuple[str, list[str]]] = [
    ("公司大小", ["公司规模", "团队规模", "人数下限", "人数上限"]),
    ("公司业务", ["公司业务", "岗位业务"]),
    ("到岗时间", ["最早到岗", "到岗核对", "每周天数", "连续时长"]),
    ("岗位要求", ["方向", "用工类型", "希望做的工作", "想避开的职责", "城市", "其他"]),
]
LEVEL_FIELDS = {
    "公司规模",
    "团队规模",
    "人数下限",
    "人数上限",
    "公司业务",
    "岗位业务",
    "最早到岗",
    "每周天数",
    "连续时长",
    "方向",
    "用工类型",
    "希望做的工作",
    "想避开的职责",
    "城市",
    "其他",
}
SECTION_OF = {key: section for section, keys in SECTIONS for key in keys}


class RequirementsError(Exception):
    pass


@dataclass
class Requirements:
    values: dict[str, str] = field(default_factory=dict)
    levels: dict[str, str] = field(default_factory=dict)
    quotes: dict[str, str] = field(default_factory=dict)
    extras: dict[str, list[str]] = field(default_factory=dict)
    preamble: str = ""
    other_sections: list[tuple[str, str]] = field(default_factory=list)
    path: Path | None = None
    fingerprint: str = ""

    def get(self, key: str) -> tuple[str, str]:
        raw = self.values.get(key)
        if key == "到岗核对":
            return ("" if raw is None else raw.strip()), ""
        value = (UNSET if raw is None else raw).strip() or UNSET
        if key not in LEVEL_FIELDS:
            return value, ""
        level = (self.levels.get(key) or UNSET).strip() or UNSET
        return value, level

    def stated(self, key: str) -> bool:
        value, level = self.get(key)
        return value != UNSET or level not in ("", UNSET)


def blank_requirements() -> Requirements:
    doc = Requirements()
    doc.preamble = (
        "# 求职要求\n\n"
        "这份文件只记你自己的求职条件。招聘启事里雇主提出的要求不写在这里。\n"
    )
    for _section, keys in SECTIONS:
        for key in keys:
            doc.values[key] = "" if key == "到岗核对" else UNSET
            if key in LEVEL_FIELDS:
                doc.levels[key] = UNSET
    return doc


def _fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_requirements(text: str) -> Requirements:
    doc = blank_requirements()
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    preamble: list[str] = []
    current = ""
    current_lines: list[str] = []
    blocks: list[tuple[str, list[str]]] = []

    def flush() -> None:
        if current or current_lines:
            blocks.append((current, list(current_lines)))

    for line in lines:
        if line.startswith("## "):
            flush()
            current = line[3:].strip()
            current_lines = []
        else:
            if not blocks and not current:
                preamble.append(line)
            else:
                current_lines.append(line)
    flush()
    if preamble:
        doc.preamble = "\n".join(preamble).strip() + "\n"
    known = {section for section, _keys in SECTIONS}
    doc.extras = {section: [] for section, _keys in SECTIONS}
    doc.quotes = {section: "" for section, _keys in SECTIONS}
    for title, body in blocks:
        if title not in known:
            doc.other_sections.append((title, "\n".join(body).strip("\n")))
            continue
        for raw in body:
            line = raw.strip()
            if not line.startswith("- "):
                if line:
                    doc.extras[title].append(raw.rstrip())
                continue
            payload = line[2:].strip()
            if payload.startswith("原话："):
                doc.quotes[title] = payload[3:].strip()
                continue
            if "：" not in payload:
                doc.extras[title].append(raw.rstrip())
                continue
            key, value = payload.split("：", 1)
            key = key.strip()
            if key.endswith("强度"):
                field_name = key[: -2]
                if field_name in LEVEL_FIELDS:
                    doc.levels[field_name] = value.strip() or UNSET
                else:
                    doc.extras[title].append(raw.rstrip())
                continue
            if key in SECTION_OF and SECTION_OF[key] == title:
                doc.values[key] = value.strip()
            else:
                doc.extras[title].append(raw.rstrip())
    return doc


def load_requirements(path: Path) -> Requirements:
    path = Path(path)
    if not path.is_file():
        raise RequirementsError(f"找不到文件：{path}")
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        text = raw.decode("utf-8-sig")
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = raw.decode("gb18030")
            except UnicodeDecodeError as exc:
                raise RequirementsError("求职要求文件不是 UTF-8 或 GB18030。") from exc
    doc = parse_requirements(text)
    doc.path = path.resolve()
    doc.fingerprint = hashlib.sha256(raw).hexdigest()
    return doc


def render_requirements(doc: Requirements) -> str:
    parts: list[str] = []
    preamble = doc.preamble.strip()
    if not preamble:
        preamble = blank_requirements().preamble.strip()
    parts.append(preamble)
    parts.append("")
    for section, keys in SECTIONS:
        parts.append(f"## {section}")
        for key in keys:
            value, level = doc.get(key)
            shown = value if value else ("" if key == "到岗核对" else UNSET)
            if key == "到岗核对" and shown == UNSET:
                shown = ""
            parts.append(f"- {key}：{shown}")
            if key in LEVEL_FIELDS:
                parts.append(f"- {key}强度：{level or UNSET}")
        quote = (doc.quotes.get(section) or "").strip()
        parts.append(f"- 原话：{quote}")
        for extra in doc.extras.get(section) or []:
            parts.append(extra)
        parts.append("")
    for title, body in doc.other_sections:
        parts.append(f"## {title}")
        if body:
            parts.append(body.rstrip())
        parts.append("")
    text = "\n".join(parts).rstrip() + "\n"
    return text


def apply_updates(
    doc: Requirements,
    updates: dict[str, tuple[str, str]],
    notes: dict[str, str] | None = None,
    section_quotes: dict[str, str] | None = None,
) -> Requirements:
    """只改 updates 里点名的字段。"""
    cloned = parse_requirements(render_requirements(doc))
    cloned.path = doc.path
    cloned.fingerprint = doc.fingerprint
    cloned.extras = {key: list(value) for key, value in doc.extras.items()}
    cloned.other_sections = list(doc.other_sections)
    cloned.preamble = doc.preamble
    for key, (value, level) in updates.items():
        if key not in SECTION_OF:
            continue
        cloned.values[key] = value.strip()
        if key in LEVEL_FIELDS and level:
            cloned.levels[key] = level.strip()
    for key, note in (notes or {}).items():
        cloned.values[key] = note.strip()
    for section, sentence in (section_quotes or {}).items():
        sentence = sentence.strip()
        if not sentence:
            continue
        old = (cloned.quotes.get(section) or "").strip()
        if not old:
            cloned.quotes[section] = sentence
        elif sentence not in old:
            cloned.quotes[section] = old + "；" + sentence
    return cloned


def save_requirements(path: Path, doc: Requirements, expected_fingerprint: str) -> tuple[bool, str]:
    path = Path(path)
    if path.is_file():
        current = _fingerprint(path)
        if expected_fingerprint and current != expected_fingerprint:
            return False, "预览期间，这个文件被其他程序改过。请重新核对。这次没有写入。"
    text = render_requirements(doc)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = text.encode("utf-8")
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(payload)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False, "没有保存：" + str(exc)
    reloaded = load_requirements(path)
    return True, render_requirements(reloaded)


def summary_lines(doc: Requirements) -> list[str]:
    lines: list[str] = []
    for section, keys in SECTIONS:
        for key in keys:
            value, level = doc.get(key)
            if key == "到岗核对":
                if value and value != UNSET:
                    lines.append(f"{key}：{value}")
                continue
            if value == UNSET and level in ("", UNSET):
                continue
            if key in LEVEL_FIELDS:
                lines.append(f"{key}：{value}（{level}）")
            else:
                lines.append(f"{key}：{value}")
        quote = (doc.quotes.get(section) or "").strip()
        if quote:
            lines.append(f"{section}原话：{quote}")
    if not lines:
        lines.append("目前各项都是未说明，可以直接搜索。")
    return lines
