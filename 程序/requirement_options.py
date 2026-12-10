"""求职要求只接受这些固定选项。说不清的时候先问，不发明新标准。"""

from __future__ import annotations

from job_requirements import Requirements, apply_updates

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
    if any(word in utterance for word in ("大厂", "大公司", "名企", "大型公司")):
        return "大厂我还不确定。请选：只看公司表，或公司表优先并且1000人以上也看，或不限。", {}
    updates: dict[str, tuple[str, str]] = {}
    for key, choices in CHOICE_OF.items():
        for label, level in choices.items():
            if label != "不限" and label in utterance:
                updates[key] = (label, level)
    if not updates:
        return "这句话对不上现成选项。请用上面的选项选公司范围、岗位、城市、到岗和每周天数。", {}
    parts = [f"{key}选成「{value}」" for key, (value, _level) in updates.items()]
    return "可以。我先按固定选项记下：" + "，".join(parts) + "。看完预览再保存。", updates


def preview_with(doc: Requirements, updates: dict[str, tuple[str, str]]) -> Requirements:
    return apply_updates(doc, updates, section_quotes={"岗位要求": "固定选项"})
