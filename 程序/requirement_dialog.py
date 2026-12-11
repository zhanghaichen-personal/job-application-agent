"""把一句求职要求变成对《求职要求.md》的局部修改。不写文件。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from job_requirements import UNSET, SECTION_OF, Requirements, apply_updates


CITIES = (
    "北京",
    "上海",
    "广州",
    "深圳",
    "杭州",
    "成都",
    "武汉",
    "南京",
    "西安",
    "重庆",
    "天津",
    "苏州",
    "长沙",
    "郑州",
    "青岛",
    "厦门",
    "合肥",
    "大连",
    "宁波",
    "远程",
)
CN_NUM = {"一": "1", "二": "2", "两": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7"}
INDUSTRIES = (
    "游戏",
    "互联网",
    "人工智能",
    "教育",
    "金融",
    "电商",
    "硬件",
    "内容",
    "咨询",
    "制造",
    "医疗",
    "汽车",
    "文旅",
    "消费",
)


@dataclass
class Interpretation:
    updates: dict[str, tuple[str, str]] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    touched_sections: set[str] = field(default_factory=set)
    question: str = ""
    lines: list[str] = field(default_factory=list)

    def apply(self, doc: Requirements, utterance: str) -> Requirements:
        quotes = {section: utterance for section in self.touched_sections}
        return apply_updates(doc, self.updates, self.notes, quotes)


def interpret(text: str, current: Requirements, today: date | None = None) -> Interpretation:
    today = today or date.today()
    utterance = text.strip()
    result = Interpretation()
    if not utterance:
        result.lines.append("没有写内容。")
        return result
    clauses = [part.strip() for part in re.split(r"[，,。；;！!\n]", utterance) if part.strip()]
    if not clauses:
        clauses = [utterance]
    for clause in clauses:
        _read_clause(clause, utterance, current, result, today)
    if not result.updates and not result.notes and not result.question:
        result.lines.append("这句话里还没认出要记下来的条件。可以换成「城市、岗位、公司规模、到岗时间」这种说法。")
        return result
    for key, (value, level) in result.updates.items():
        if key in ("人数下限", "人数上限") and value == UNSET:
            continue
        result.lines.append(f"准备记下 {key}：{value}（{level}）")
    for key, note in result.notes.items():
        result.lines.append(f"{key}：{note}")
    if result.question:
        result.lines.append("先问清楚：" + result.question)
    return result


def _level(clause: str) -> str:
    if any(word in clause for word in ("必须", "一定", "只能", "只找", "不接受", "只要")):
        return "必须满足"
    if any(word in clause for word in ("不限", "都行", "都可以", "无所谓")):
        return "不限"
    if "也可以" in clause:
        return "优先考虑"
    if any(word in clause for word in ("优先", "最好", "更想", "希望", "倾向于", "想找", "想做")):
        return "优先考虑"
    return "优先考虑"


def _set(result: Interpretation, current: Requirements, key: str, value: str, level: str) -> None:
    section = SECTION_OF[key]
    result.touched_sections.add(section)
    if key == "公司规模" and "也可以" in value:
        old, old_level = result.updates.get(key, current.get(key))
        merged = value
        if old != UNSET and old not in value:
            merged = old + "，" + value
        level = "优先考虑" if old_level == "必须满足" or level != "不限" else old_level
        if old_level == "不限":
            level = "不限"
        result.updates[key] = (merged, level)
        return
    result.updates[key] = (value, level)


def _read_clause(
    clause: str,
    utterance: str,
    current: Requirements,
    result: Interpretation,
    today: date,
) -> None:
    level = _level(clause)
    if _ambiguous_size(clause):
        result.question = "你说的规模，是整个公司的人数，还是你所在团队的人数？"
        result.touched_sections.add("公司大小")
        return
    if any(word in clause for word in ("小团队", "团队小", "小组", "所在团队")):
        text = "小团队" if "小" in clause else clause
        if "大团队" in clause:
            text = "大团队"
        _set(result, current, "团队规模", text, level)
    if any(word in clause for word in ("大厂", "大公司", "大型公司", "名企")):
        result.question = "大厂还没定。请选一个固定选项：只看公司表，或公司表优先并且1000人以上也看，或不限。"
    if any(word in clause for word in ("小公司", "小厂", "创业公司")):
        phrase = "小公司也可以" if "也可以" in clause else "小公司"
        _set(result, current, "公司规模", phrase, level)
    if any(word in clause for word in ("人数不限", "规模不限", "公司大小不限")):
        _set(result, current, "公司规模", "人数不限", "不限")
    numbers = _headcount(clause)
    if numbers:
        low, high = numbers
        firm = _firm(clause)
        if low is not None:
            _set(result, current, "人数下限", str(low), firm)
        if high is not None:
            _set(result, current, "人数上限", str(high), firm)
    company_business = _after(clause, ("公司从事", "公司做", "公司业务是", "公司是做")) or _company_business(clause)
    if company_business:
        _set(result, current, "公司业务", company_business, _firm(clause))
    role_business = _after(clause, ("岗位负责", "具体岗位负责", "负责的业务是"))
    if role_business:
        _set(result, current, "岗位业务", role_business, level)
    elif "想做" in clause and "公司" not in clause:
        wanted = _after(clause, ("想做",))
        if wanted:
            _set(result, current, "岗位业务", wanted, level)
    days = _days(clause)
    if days:
        _set(result, current, "每周天数", days, level)
    months = re.search(r"(?:连续|实习)\s*(\d+)\s*个?月", clause)
    if months and "每周" not in clause:
        _set(result, current, "连续时长", months.group(1) + "个月", level)
    arrival = _arrival(clause, today)
    if arrival:
        when, note, arrival_level = arrival
        _set(result, current, "最早到岗", when, arrival_level)
        result.notes["到岗核对"] = note
        result.touched_sections.add("到岗时间")
    cities = [city for city in CITIES if city in clause]
    if any(phrase in clause for phrase in ("位置不限", "地点不限", "城市不限", "地方不限", "工作地点不限")):
        _set(result, current, "城市", "不限", "不限")
    elif cities:
        _set(result, current, "城市", "、".join(cities), level)
    if "一线" in clause:
        _set(result, current, "其他", "一线城市优先", "优先考虑")
    if "实习" in clause:
        _set(result, current, "用工类型", "实习", level)
    elif any(word in clause for word in ("全职", "社招")):
        _set(result, current, "用工类型", "全职", level)
    elif "校招" in clause:
        _set(result, current, "用工类型", "校招", level)
    avoid = _after(clause, ("不想做", "不想负责", "避开", "不要做", "不想碰"))
    if avoid:
        _set(result, current, "想避开的职责", avoid, "必须满足" if level == "必须满足" else "优先考虑")
    hope = _after(clause, ("希望做", "想负责"))
    if hope and "岗位负责" not in clause:
        _set(result, current, "希望做的工作", hope, level)
    direction = _direction(clause)
    if direction:
        _set(result, current, "方向", direction, level)


def _ambiguous_size(clause: str) -> bool:
    if not any(word in clause for word in ("规模", "大小", "人数")):
        return False
    if not any(word in clause for word in ("大", "小")):
        return False
    if any(word in clause for word in ("公司", "团队", "厂", "小组")):
        return False
    if re.search(r"\d", clause):
        return False
    return True


def _firm(clause: str) -> str:
    if any(word in clause for word in ("最好", "优先", "希望", "也可以")):
        return "优先考虑"
    if "不限" in clause:
        return "不限"
    return "必须满足"


def _company_business(clause: str) -> str:
    if any(word in clause for word in ("大厂", "大公司", "小公司", "小厂", "创业公司")) and not any(
        name in clause for name in INDUSTRIES
    ):
        return ""
    for name in INDUSTRIES:
        if name in clause and any(word in clause for word in ("公司", "行业", "业务")):
            return name
    if re.search(r"AI", clause, re.I) and "公司" in clause:
        return "人工智能"
    match = re.search(r"([\u4e00-\u9fffA-Za-z0-9]{2,12})(?:行业|公司)", clause)
    if not match:
        return ""
    word = re.sub(r"^.*(?:以上的|以下的|的)", "", match.group(1))
    if not word or word in ("这家", "那家", "我们", "你们") or "人" in word:
        return ""
    return word[:12]


def _headcount(clause: str) -> tuple[int | None, int | None] | None:
    pair = re.search(r"(\d+)\s*[-~到至]\s*(\d+)\s*人", clause)
    if pair:
        return int(pair.group(1)), int(pair.group(2))
    low = re.search(r"(\d+)\s*人以上", clause)
    if low:
        return int(low.group(1)), None
    high = re.search(r"(\d+)\s*人(?:以下|以内)", clause)
    if high:
        return None, int(high.group(1))
    return None


def _after(clause: str, prefixes: tuple[str, ...]) -> str:
    for prefix in prefixes:
        index = clause.find(prefix)
        if index < 0:
            continue
        tail = clause[index + len(prefix) :].strip(" ：:的")
        tail = re.split(r"[，,。；;]", tail)[0].strip()
        tail = re.sub(r"(可以到岗|到岗|实习|全职)$", "", tail).strip()
        if tail:
            return tail[:40]
    return ""


def _days(clause: str) -> str:
    match = re.search(r"(?:每周|一周)(?:只能|至少|要)?(?:去|到岗|上班)?\s*([0-9一二两三四五六七])\s*天", clause)
    if not match:
        match = re.search(r"只能去\s*([0-9一二两三四五六七])\s*天", clause)
    if not match:
        return ""
    raw = match.group(1)
    return CN_NUM.get(raw, raw)


def _arrival(clause: str, today: date) -> tuple[str, str, str] | None:
    level = "必须满足" if any(word in clause for word in ("必须", "一定", "只能")) else "优先考虑"
    if "下月初" in clause or "下个月初" in clause:
        year, month = today.year, today.month + 1
        if month == 13:
            year, month = year + 1, 1
        note = f"「下月初」先按 {year}年{month}月，请核对"
        return f"{year}-{month:02d}-01", note, level
    if "下个月" in clause or "下月" in clause:
        year, month = today.year, today.month + 1
        if month == 13:
            year, month = year + 1, 1
        note = f"「下个月」先按 {year}年{month}月，请核对"
        return f"{year}-{month:02d}", note, level
    exact = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", clause)
    if exact:
        value = f"{int(exact.group(1)):04d}-{int(exact.group(2)):02d}-{int(exact.group(3)):02d}"
        return value, "日期按你写出的年月日记录", level
    if any(word in clause for word in ("尽快", "随时到岗", "随时可以")):
        return "尽快", "你说的是尽快，没有换成具体日期", level
    return None


def _direction(clause: str) -> str:
    for pattern in (r"想找(.+)", r"想做(.+)", r"要做(.+)", r"去做(.+)", r"担任(.+)", r"做(.+)"):
        match = re.search(pattern, clause)
        if not match:
            continue
        tail = _clean_role(match.group(1))
        if tail:
            return tail
    return ""


def _clean_role(tail: str) -> str:
    for city in CITIES:
        tail = tail.replace(city, "")
    tail = tail.replace("的", "")
    for word in ("一份", "实习", "全职", "校招", "工作", "岗位", "大厂优先", "大厂", "大公司", "大型公司", "名企", "小公司", "小厂", "创业公司", "优先"):
        tail = tail.replace(word, "")
    tail = re.sub(r"\s+", " ", tail).strip(" ，,。")
    if len(tail) < 2:
        return ""
    if re.search(r"\d+\s*人", tail) or tail.endswith(("公司", "行业")):
        return ""
    if tail in INDUSTRIES:
        return ""
    return tail[:40]
