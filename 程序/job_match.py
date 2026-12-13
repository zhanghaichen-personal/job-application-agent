"""对照求职要求筛选岗位，并按匹配度或发布时间排列。不访问网络。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from company_library import normalize_name
from job_requirements import UNSET, Requirements


WINDOWS = ("24小时", "7天", "30天", "不限")


@dataclass
class JobPosting:
    source: str
    source_job_id: str
    title: str
    company: str
    location: str
    url: str
    published_at: datetime | None
    updated_at: datetime | None
    description: str
    description_complete: bool
    company_scale: str = ""
    headcount: tuple[int | None, int | None] | None = None
    employment: str = ""
    employer_days: str = ""
    employer_start: str = ""
    industry: str = ""
    demo: bool = False
    verification: str = ""
    also_sources: str = ""

    def blob(self) -> str:
        return "\n".join(
            part
            for part in (self.title, self.company, self.location, self.industry, self.description)
            if part
        )


@dataclass
class ExperienceSnippet:
    entry_id: str
    title: str
    line: str


@dataclass
class JobView:
    job: JobPosting
    excluded: bool
    conflicts: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    points: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    experience: list[str] = field(default_factory=list)
    quotes: list[str] = field(default_factory=list)
    reason: str = ""

    @property
    def score(self) -> int:
        return len(self.points)


@dataclass
class Arranged:
    primary: list[JobView]
    unknown_time: list[JobView]
    hidden: list[JobView]


def parse_scale(text: str) -> tuple[int | None, int | None] | None:
    raw = text.replace(",", "").replace("，", "")
    pair = re.search(r"(\d+)\s*[-~到至]\s*(\d+)\s*人", raw)
    if pair:
        return int(pair.group(1)), int(pair.group(2))
    low = re.search(r"(\d+)\s*人以上", raw)
    if low:
        return int(low.group(1)), None
    high = re.search(r"(\d+)\s*人(?:以下|以内)", raw)
    if high:
        return None, int(high.group(1))
    return None


def evaluate(job: JobPosting, requirements: Requirements, experiences: list[ExperienceSnippet]) -> JobView:
    view = JobView(job=job, excluded=False)
    _hard_business(job, requirements, view)
    _hard_headcount(job, requirements, view)
    _hard_city(job, requirements, view)
    _hard_employment(job, requirements, view)
    _hard_days(job, requirements, view)
    _hard_avoid(job, requirements, view)
    _hard_stated_limits(job, requirements, view)
    _hard_start(job, requirements, view)
    _preference_points(job, requirements, view)
    view.experience = _experience_hits(job, experiences)
    view.excluded = bool(view.conflicts)
    if view.points:
        view.reason = view.points[0]
    elif view.pending:
        view.reason = "硬性条件里有还没法核对的项目：" + "、".join(view.pending)
    elif view.conflicts:
        view.reason = view.conflicts[0]
    else:
        view.reason = "没有和硬性条件冲突。偏好还没有对上具体原句。"
    if not job.description_complete:
        view.pending.append("JD 未完整读取")
    return view


_SIZE_WORDS = ("大厂", "大公司", "大型公司", "名企", "小公司", "小厂", "创业公司", "大厂优先", "小公司也可以")


def _role_piece(piece: str) -> str:
    text = piece.strip()
    for word in ("优先", "也可以", "希望", "想找"):
        text = text.replace(word, "")
    text = text.strip(" ，,。")
    if not text or text in _SIZE_WORDS or text in ("大厂", "大公司", "小公司"):
        return ""
    return piece.strip()


def requirements_terms(requirements: Requirements) -> list[str]:
    terms: list[str] = []
    for key in ("方向", "岗位业务", "公司业务", "希望做的工作"):
        value, _level = requirements.get(key)
        if value and value != UNSET:
            compact = _role_piece(value.replace(" ", ""))
            if compact:
                terms.append(compact)
            for piece in re.split(r"[\s、，,/]+", value):
                kept = _role_piece(piece)
                if len(kept) >= 2:
                    terms.append(kept)
    extra: list[str] = []
    blob = "".join(terms)
    if "AI" in blob.upper() or "人工智能" in blob:
        extra.append("人工智能")
    if "产品" in blob and "产品" not in terms:
        extra.append("产品")
    seen: list[str] = []
    for term in terms + extra:
        if term and term not in seen:
            seen.append(term)
    if not seen:
        employment, _level = requirements.get("用工类型")
        if employment and employment != UNSET:
            seen.append("实习" if employment == "实习" else employment)
    return seen


def arrange_with(
    views: list[JobView],
    requirements: Requirements,
    mode: str,
    window: str,
    now: datetime,
    catalog_names: set[str] | None = None,
) -> Arranged:
    names = catalog_names or set()
    _apply_company_gate(views, requirements, names)
    hidden = [item for item in views if item.excluded]
    kept = [item for item in views if not item.excluded]
    if mode == "time":
        primary = [item for item in kept if _in_window(item.job, window, now)]
        unknown = [
            item
            for item in kept
            if item not in primary and (item.job.published_at is None or _in_window_at(item.job.updated_at, window, now))
        ]
        primary.sort(key=lambda item: _time_key(item, names), reverse=True)
        unknown.sort(key=lambda item: (_listed(item, names), _recent_update(item)), reverse=True)
        return Arranged(primary=primary, unknown_time=unknown, hidden=hidden)
    role_terms = _direction_terms(requirements)
    if role_terms:
        ranked = [item for item in kept if _contains_any(item.job.blob(), role_terms)]
    else:
        terms = requirements_terms(requirements)
        if terms:
            ranked = [item for item in kept if _contains_any(item.job.blob(), terms)]
        else:
            ranked = list(kept)
    ranked.sort(
        key=lambda item: (_listed(item, names), item.score, -len(item.pending), item.job.published_at or datetime.min),
        reverse=True,
    )
    return Arranged(primary=ranked, unknown_time=[], hidden=hidden)


def _listed(item: JobView, names: set[str]) -> bool:
    return normalize_name(item.job.company) in names


def _time_key(item: JobView, names: set[str]) -> tuple:
    return (_listed(item, names), item.job.published_at or datetime.min, item.score)


def _apply_company_gate(views: list[JobView], requirements: Requirements, names: set[str]) -> None:
    size, level = requirements.get("公司规模")
    vague = size in ("大厂", "大厂优先") or ("大厂" in (size or "") and "1000" not in (size or "") and "公司表" not in (size or ""))
    only_table = size == "只看公司表"
    also_large = "1000" in (size or "")
    for item in views:
        listed = _listed(item, names)
        if listed and not any("公司表" in point for point in item.points):
            item.points.insert(0, "这家公司在公司表里，优先展示。")
        if item.excluded:
            continue
        if vague:
            item.pending.append("公司范围还没从固定选项里选定，这次不按大厂排除。")
            continue
        if only_table and not listed:
            item.conflicts.append("这家不在公司表里，不符合你选的「只看公司表」。")
            item.excluded = True
            continue
        if not also_large:
            continue
        head = item.job.headcount
        known_big = bool(head and (head[0] or 0) >= 1000)
        known_small = bool(head and head[1] and head[1] < 1000 and (head[0] or 0) < 1000)
        if listed or known_big:
            if known_big:
                item.points.append("启事写的人数达到 1000 人以上。")
            continue
        if level == "必须满足" and known_small:
            item.conflicts.append("公司人数低于 1000，不符合你选的公司范围。")
            item.excluded = True
            continue
        item.pending.append("算不算1000人以上还不能确定：公司表里没有，启事也没写人数。")


def _in_window(job: JobPosting, window: str, now: datetime) -> bool:
    return _in_window_at(job.published_at, window, now)


def _in_window_at(moment: datetime | None, window: str, now: datetime) -> bool:
    if moment is None:
        return False
    if window == "不限":
        return True
    hours = {"24小时": 24, "7天": 24 * 7, "30天": 24 * 30}[window]
    return moment >= now - timedelta(hours=hours)


def _recent_update(view: JobView) -> datetime:
    return view.job.updated_at or view.job.published_at or datetime.min


def _direction_terms(requirements: Requirements) -> list[str]:
    value, level = requirements.get("方向")
    if not value or value == UNSET or level == "不限":
        return []
    pieces = [value.replace(" ", "")]
    pieces.extend(part.strip() for part in re.split(r"[\s、，,/或]+", value))
    compact = pieces[0]
    if len(compact) > 4:
        pieces.append(compact[-2:])
    for word in ("策划", "产品", "运营", "设计"):
        if word in value:
            pieces.append(word)
    seen: list[str] = []
    for piece in pieces:
        if len(piece) >= 2 and piece not in seen:
            seen.append(piece)
    return seen


def _contains_any(text: str, terms: list[str]) -> bool:
    hay = text.replace(" ", "")
    return any(term.replace(" ", "") in hay for term in terms if term)


def _quote(text: str, needle: str) -> str:
    compact_needle = needle.replace(" ", "")
    parts = re.split(r"[。\n；;]", text)
    for part in parts:
        if needle in part or compact_needle in part.replace(" ", ""):
            snippet = part.strip()
            return snippet[:80] if snippet else needle
    return needle


def _must(requirements: Requirements, key: str) -> str | None:
    value, level = requirements.get(key)
    if level == "必须满足" and value not in ("", UNSET):
        return value
    return None


def _prefer(requirements: Requirements, key: str) -> str | None:
    value, level = requirements.get(key)
    if level == "优先考虑" and value not in ("", UNSET):
        return value
    return None


def _hard_business(job: JobPosting, requirements: Requirements, view: JobView) -> None:
    business = _must(requirements, "公司业务")
    if not business:
        return
    hay = "\n".join((job.company, job.industry, job.title, job.description))
    if business in hay:
        view.points.append(f"公司或启事里写了「{business}」。")
        return
    if not job.description_complete:
        view.pending.append(f"公司业务是不是{business}")
        return
    view.conflicts.append(f"启事里没有看到公司业务「{business}」。")


def _hard_headcount(job: JobPosting, requirements: Requirements, view: JobView) -> None:
    low = _must(requirements, "人数下限")
    high = _must(requirements, "人数上限")
    if low is None and high is None:
        return
    wanted = (int(low) if low else None, int(high) if high else None)
    if not job.headcount:
        view.pending.append("公司人数")
        return
    if _overlap(wanted, job.headcount):
        view.points.append(f"公司人数 {job.company_scale or _fmt_range(job.headcount)} 落在你要求的范围内。")
    else:
        view.conflicts.append(
            f"公司人数 {job.company_scale or _fmt_range(job.headcount)} 和你要求的 {_fmt_range(wanted)} 没有交集。"
        )


def _hard_city(job: JobPosting, requirements: Requirements, view: JobView) -> None:
    city = _must(requirements, "城市")
    if not city:
        return
    if not job.location or job.location == "未知":
        view.pending.append("工作地点")
        return
    names = [part for part in re.split(r"[、，,\s]+", city) if part and part != "不限"]
    if names and any(name in job.location for name in names):
        view.points.append(f"工作地点写的是「{job.location}」，对得上你要求的 {city}。")
        return
    view.conflicts.append(f"工作地点是「{job.location}」，不是你必须去的 {city}。")


def _hard_employment(job: JobPosting, requirements: Requirements, view: JobView) -> None:
    kind = _must(requirements, "用工类型")
    if not kind:
        return
    text = job.title + "\n" + job.description + "\n" + job.employment
    if kind == "实习":
        if "实习" in text:
            view.points.append("招聘启事里写了实习。")
            return
        if _looks_social(job, text):
            view.conflicts.append("这是社会招聘或写明了工作年限，启事里没有写实习。")
            return
        view.pending.append("是不是实习")
        return
    if kind == "全职" and "实习" in job.title:
        view.conflicts.append("岗位名写的是实习，不是你要求的全职。")
        return
    if kind and kind in text:
        view.points.append(f"招聘启事里写了{kind}。")
        return
    view.pending.append("用工类型")


def _looks_social(job: JobPosting, text: str) -> bool:
    if job.employment in ("社招", "全职"):
        return True
    if "社招" in text or "社会招聘" in text:
        return True
    return bool(re.search(r"\d+\s*年以上", text))


_DAY_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7}


def _day_number(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    return _DAY_NUM.get(token)


def _day_limit(text: str) -> tuple[str, int | None, int | None]:
    pair = re.search(r"([0-9一二两三四五六七])\s*[-~到至]\s*([0-9一二两三四五六七])", text)
    if pair:
        return "range", _day_number(pair.group(1)), _day_number(pair.group(2))
    found = re.search(r"([0-9一二两三四五六七])", text)
    number = _day_number(found.group(1)) if found else None
    if number is None:
        return "unknown", None, None
    if any(word in text for word in ("最多", "至多", "上限")):
        return "max", None, number
    if any(word in text for word in ("至少", "最少", "下限")):
        return "min", number, None
    return "exact", number, number


def _hard_days(job: JobPosting, requirements: Requirements, view: JobView) -> None:
    days = _must(requirements, "每周天数")
    if not days:
        return
    found = re.search(r"每周\s*([0-9一二两三四五六七])\s*天", job.description)
    if not found:
        view.pending.append("每周到岗天数")
        return
    got = _day_number(found.group(1))
    if got is None:
        view.pending.append("每周到岗天数")
        return
    kind, low, high = _day_limit(days)
    if kind == "max" and high is not None:
        if got <= high:
            view.points.append(f"启事写每周{got}天，没有超过你说的最多{high}天。")
        else:
            view.conflicts.append(f"启事写每周{got}天，超过了你最多{high}天。")
        return
    if kind == "min" and low is not None:
        if got >= low:
            view.points.append(f"启事写每周{got}天，不少于你说的至少{low}天。")
        else:
            view.conflicts.append(f"启事写每周{got}天，少于你至少{low}天。")
        return
    if kind == "range" and low is not None and high is not None:
        if low <= got <= high:
            view.points.append(f"启事写每周{got}天，落在你说的{low}到{high}天里。")
        else:
            view.conflicts.append(f"启事写每周{got}天，不在你说的{low}到{high}天里。")
        return
    if str(got) == days or (kind == "exact" and got == low):
        view.points.append(f"启事写了每周{got}天，和你要求的一样。")
    else:
        view.conflicts.append(f"启事写每周{got}天，你要求每周{days}天。")


def _hard_stated_limits(job: JobPosting, requirements: Requirements, view: JobView) -> None:
    other = _must(requirements, "其他")
    if not other:
        return
    for phrase in re.findall(r"(?:不想做|不想|不要|别做|排除)([^，。；\s]{2,12})", other):
        if phrase in job.title or phrase in job.description:
            view.conflicts.append(f"启事里有你不想要的「{phrase}」。")
    daily = re.search(r"日薪至少\s*(\d+)", other)
    if not daily:
        return
    minimum = int(daily.group(1))
    blob = job.title + "\n" + job.description
    if "无薪" in blob:
        view.conflicts.append(f"这是无薪，低于你要求的日薪 {minimum}。")
        return
    found = re.search(r"日薪\s*(\d+)", blob)
    if found and int(found.group(1)) < minimum:
        view.conflicts.append(f"启事日薪 {found.group(1)}，低于你至少 {minimum}。")
    elif not found:
        view.pending.append("日薪")


def _hard_avoid(job: JobPosting, requirements: Requirements, view: JobView) -> None:
    avoid = _must(requirements, "想避开的职责")
    if not avoid:
        return
    if avoid in job.description or avoid in job.title:
        view.conflicts.append(f"职位要求里写了你想避开的「{avoid}」。")
        view.quotes.append(_quote(job.description, avoid))
        return
    view.pending.append("想避开的职责有没有出现")


def _hard_start(job: JobPosting, requirements: Requirements, view: JobView) -> None:
    earliest = _must(requirements, "最早到岗")
    if not earliest or earliest == "尽快":
        return
    if not job.employer_start:
        view.pending.append("雇主要求的到岗时间")
        return
    if any(word in job.employer_start for word in ("立即", "马上", "随时")):
        view.conflicts.append(f"雇主写的是「{job.employer_start}」，早于你最早可到岗的 {earliest}。")
        return
    view.pending.append("雇主到岗时间和你的最早到岗还没法直接比较")


def _preference_points(job: JobPosting, requirements: Requirements, view: JobView) -> None:
    direction = _prefer(requirements, "方向") or _value(requirements, "方向")
    if direction and direction != UNSET:
        if _contains_any(job.title, [direction]):
            view.points.append(f"岗位名里有你想找的「{direction}」。")
        elif _contains_any(job.description, [direction]):
            view.points.append(f"职位要求里写了「{direction}」。")
            view.quotes.append(_quote(job.description, direction))
        else:
            view.gaps.append(f"岗位名和职位要求里没有你想找的「{direction}」。")
    role = _prefer(requirements, "岗位业务") or _value(requirements, "岗位业务")
    if role and role != UNSET and role != direction:
        if _contains_any(job.blob(), [role]):
            view.points.append(f"启事里写了岗位业务「{role}」。")
            view.quotes.append(_quote(job.description or job.title, role))
        else:
            view.gaps.append(f"没有看到岗位业务「{role}」。")
    company = _prefer(requirements, "公司业务")
    if company:
        hay = job.industry + "\n" + job.description
        if _contains_any(hay, [company]):
            view.points.append(f"公司业务对得上「{company}」。")
        else:
            view.gaps.append(f"没有看到公司业务「{company}」。")
    other = _prefer(requirements, "其他")
    if other and "一线" in other:
        if any(name in (job.location or "") for name in ("北京", "上海", "广州", "深圳")):
            view.points.append(f"地点「{job.location}」在一线城市，符合优先项。")
        elif job.location and job.location != "未知":
            view.gaps.append(f"地点是「{job.location}」，不是优先的一线，这条仍保留。")
        else:
            view.pending.append("地点未知，还不能确认是不是一线。")
    city = _prefer(requirements, "城市")
    if city:
        if job.location and city.split("、")[0] in job.location:
            view.points.append(f"地点「{job.location}」在你优先的城市里。")
        elif not job.location or job.location == "未知":
            view.gaps.append("地点未知，还不能确认是不是你优先的城市。")
        else:
            view.gaps.append(f"地点是「{job.location}」，不是你优先的 {city}。")
    size, size_level = requirements.get("公司规模")
    if size_level == "优先考虑" and size not in ("", UNSET):
        if "大厂" in size and job.headcount and (job.headcount[0] or 0) >= 1000:
            view.points.append(f"公司规模写的是「{job.company_scale}」，属于你优先的大厂范围。")
        elif "小公司" in size and job.headcount and (job.headcount[1] or 999999) <= 300:
            view.points.append(f"公司规模写的是「{job.company_scale}」，接近你说的小公司。")
        elif not job.company_scale:
            view.gaps.append("公司规模未知。")
    team, team_level = requirements.get("团队规模")
    if team_level == "优先考虑" and team not in ("", UNSET) and "团队" not in job.description:
        view.gaps.append("招聘启事没有写团队规模，不能用公司总人数代替。")


def _value(requirements: Requirements, key: str) -> str:
    value, level = requirements.get(key)
    if level == "不限":
        return ""
    return value


def _experience_hits(job: JobPosting, experiences: list[ExperienceSnippet]) -> list[str]:
    hits: list[str] = []
    hay = job.description or ""
    if not hay:
        return hits
    for item in experiences:
        line = item.line.strip()
        title = item.title.strip()
        if line and 6 <= len(line) <= 40 and line in hay:
            hits.append(f"{item.entry_id} {title}：{line}")
        elif title and len(title) >= 4 and title in hay:
            hits.append(f"{item.entry_id} {title}：标题出现在职位要求里")
        if len(hits) >= 3:
            break
    return hits


def _overlap(left: tuple[int | None, int | None], right: tuple[int | None, int | None]) -> bool:
    left_low = left[0] if left[0] is not None else 0
    left_high = left[1] if left[1] is not None else 10**9
    right_low = right[0] if right[0] is not None else 0
    right_high = right[1] if right[1] is not None else 10**9
    return left_low <= right_high and right_low <= left_high


def _fmt_range(pair: tuple[int | None, int | None]) -> str:
    low, high = pair
    if low and high:
        return f"{low}-{high}人"
    if low:
        return f"{low}人以上"
    if high:
        return f"{high}人以下"
    return "未知"


