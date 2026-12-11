"""求职要求落到固定字段。说得清的先预览，只有含糊的那一项才追问。"""

from __future__ import annotations

import re

from job_requirements import Requirements, apply_updates
from requirement_dialog import interpret

QUESTIONS: list[tuple[str, str, list[tuple[str, str]]]] = [
    (
        "公司规模",
        "公司范围",
        [
            ("只看公司表", "必须满足"),
            ("公司表优先，1000人以上也看", "优先考虑"),
            ("不限", "不限"),
        ],
    ),
    (
        "用工类型",
        "想找哪种",
        [("实习", "必须满足"), ("校招", "优先考虑"), ("全职", "必须满足"), ("不限", "不限")],
    ),
    (
        "方向",
        "岗位方向",
        [("产品", "优先考虑"), ("技术", "优先考虑"), ("运营", "优先考虑"), ("设计", "优先考虑"), ("不限", "不限")],
    ),
    (
        "城市",
        "城市",
        [
            ("北京", "优先考虑"),
            ("上海", "优先考虑"),
            ("深圳", "优先考虑"),
            ("杭州", "优先考虑"),
            ("广州", "优先考虑"),
            ("不限", "不限"),
        ],
    ),
    (
        "最早到岗",
        "到岗",
        [("尽快", "优先考虑"), ("下个月", "优先考虑"), ("不限", "不限")],
    ),
    (
        "每周天数",
        "每周几天",
        [("3", "必须满足"), ("4", "优先考虑"), ("5", "优先考虑"), ("不限", "不限")],
    ),
]

CHOICE_OF = {key: {label: level for label, level in choices} for key, _title, choices in QUESTIONS}


def chat_reply(text: str, doc: Requirements) -> tuple[str, dict[str, tuple[str, str]]]:
    utterance = text.strip()
    if not utterance:
        return "先写一句，或直接在上面选。", {}
    found = interpret(utterance, doc)
    updates = dict(found.updates)
    for key, choices in CHOICE_OF.items():
        if key in updates:
            continue
        for label, level in choices.items():
            if label == "不限" or label not in utterance:
                continue
            if label.isdigit() and not re.search(rf"(?<!\d){label}(?!\d)", utterance):
                continue
            updates[key] = (label, level)
    for key, pair in _understood(utterance).items():
        updates[key] = pair
    question = found.question
    if any(word in utterance for word in ("大厂", "大公司", "名企", "大型公司")) and "人数下限" not in updates:
        chosen, _level = updates.get("公司规模", ("", ""))
        if chosen not in ("只看公司表", "公司表优先，1000人以上也看", "不限"):
            question = question or "公司范围还没选定。请选：只看公司表，或公司表优先并且1000人以上也看，或不限。"
    if not updates and question:
        return question, {}
    if not updates:
        return "这句话里还没看出人数、行业、城市或岗位。可以说「1000人以上的游戏公司，城市不限」。", {}
    parts = [f"{key}是「{value}」" for key, (value, _level) in updates.items()]
    reply = "先按这句预览，还没改已保存的要求：" + "，".join(parts) + "。"
    if "方向" not in updates:
        reply += "岗位方向没指定。"
    if question:
        reply += question
    return reply, updates


def _understood(utterance: str) -> dict[str, tuple[str, str]]:
    updates: dict[str, tuple[str, str]] = {}
    number = re.search(r"(\d+)\s*人以上", utterance)
    if number:
        updates["人数下限"] = (number.group(1), "必须满足")
    if "游戏" in utterance:
        updates["公司业务"] = ("游戏", "必须满足")
    if any(phrase in utterance for phrase in ("位置不限", "地点不限", "城市不限")):
        updates["城市"] = ("不限", "不限")
    if "一线" in utterance:
        updates["其他"] = ("一线城市优先", "优先考虑")
    return updates


def preview_with(doc: Requirements, updates: dict[str, tuple[str, str]]) -> Requirements:
    return apply_updates(doc, updates, section_quotes={"岗位要求": "固定选项"})
