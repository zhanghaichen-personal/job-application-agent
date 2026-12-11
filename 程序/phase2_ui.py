"""求职要求、搜索和待审核页面。"""

from __future__ import annotations

import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import streamlit as st

from config_store import ModelSettings, save_ui_state
from experience_lib import load_library
from job_match import ExperienceSnippet, JobPosting, JobView
from job_requirements import (
    Requirements,
    RequirementsError,
    blank_requirements,
    load_requirements,
    render_requirements,
    save_requirements,
    summary_lines,
)
from requirement_dialog import interpret
from requirement_model import resolve_utterance
from requirement_options import QUESTIONS, preview_with
from review_table import ReviewTable
from search_flow import run_search

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_REQUIREMENTS = ROOT / "个人材料" / "求职要求.md"
UI_STATE_PATH = ROOT / "本地数据" / "界面状态.json"


def render_requirements_page(settings: ModelSettings) -> None:
    st.title("求职要求")
    st.write("用平时的话描述想找的工作。看清楚整理结果后，点「确认保存」才会写入《求职要求.md》。")
    _show_banner()
    _requirements_picker()
    path = _requirements_path()
    if path is None:
        st.info("先选择或新建一份求职要求文件。各项都可以先空着，空着表示未说明，可以直接去搜索。")
        return
    try:
        current = load_requirements(path)
    except RequirementsError as exc:
        st.error(str(exc))
        return
    st.write("当前文件：")
    st.code(str(path), language="text")
    st.subheader("已经记下的条件")
    for line in summary_lines(current):
        st.write(line)
    _preset_questions(path, current)
    _short_dialog(path, current, settings)
    _requirement_preview(path, current)
    readback = st.session_state.get("readback_requirements") or ""
    if readback:
        st.success("这是刚刚从文件里读到的全文。")
        st.code(readback, language="markdown")
    st.subheader("接着说")
    st.caption("没提到的项目保持原样。只有你明确说出人数范围时，才会按人数筛选。")
    utterance = st.text_area(
        "例如想找什么样的工作和到岗时间",
        height=120,
        placeholder="我想找北京的 AI 产品实习，大厂优先，希望岗位负责 AI 产品，下月初可以到岗。",
        key="requirement_utterance",
    )
    if st.button("整理成预览"):
        if not utterance.strip():
            _set_banner("请先写一句求职要求。", "warning")
            st.rerun()
        base = _draft_doc(current)
        reply, updates, question = _resolve_for_page(utterance, base, settings)
        if updates:
            drafted = preview_with(base, updates)
            rendered = render_requirements(drafted)
        else:
            reading = interpret(utterance, base, date.today())
            rendered = render_requirements(reading.apply(base, utterance.strip()))
            question = question or reading.question
            reply = reply or "\n".join(reading.lines)
        st.session_state.requirement_draft = rendered
        st.session_state.requirement_base_rendered = rendered
        st.session_state.requirement_fingerprint = current.fingerprint
        st.session_state.requirement_question = question
        st.session_state.requirement_lines = [reply] if reply else []
        st.rerun()
    if settings.enabled():
        st.caption("模型已接上。短对话和「整理成预览」会把这一句发给模型。只保留你原句里出现过的字段，不能另编人数或日期。")
    else:
        st.caption("现在没有可用的模型密钥。求职要求由本机规则整理，不会上传。")


def render_search_page() -> None:
    st.title("搜索岗位")
    st.write("两种模式共用同一份求职要求。写了「必须」的条件会先检查；对不上的不放进默认结果。证据不够的会标成待核实。")
    _show_banner()
    path = _requirements_path()
    if path is None:
        st.info("先到「求职要求」里选定文件。全是未说明也可以搜索。")
        return
    try:
        requirements = load_requirements(path)
    except RequirementsError as exc:
        st.error(str(exc))
        return
    st.caption("正在使用：" + str(path))
    mode = st.radio("搜索模式", ["按匹配度", "按发布时间"], horizontal=True)
    window = "不限"
    if mode == "按发布时间":
        window = st.radio("时间范围", ["24小时", "7天", "30天", "不限"], horizontal=True)
        st.caption("只把来源写明的发布时间算进这个范围。只写了更新时间、或没写发布日期的，会单独放在下面，不算新发布。")
    include_demo = st.checkbox("同时加入内置演示岗位（假数据，用来看排序，不是真实招聘）")
    if st.button("开始搜索", type="primary"):
        experiences = _experiences()
        now = datetime.now()
        try:
            report, arranged = run_search(
                requirements,
                mode="match" if mode == "按匹配度" else "time",
                window=window,
                now=now,
                experiences=experiences,
                include_demo=include_demo,
                do_sync=True,
            )
        except Exception as exc:
            st.session_state.search_report = f"搜索没有完成：{exc}"
            st.session_state.search_ok = False
            st.session_state.search_primary = []
            st.session_state.search_unknown = []
            st.session_state.search_hidden = []
            st.session_state.search_catalog_gap = []
            st.rerun()
        table = ReviewTable(_review_path(path))
        shown = list(arranged.primary) + list(arranged.unknown_time)
        for view in shown:
            table.observe(view, now)
        table.save()
        st.session_state.search_report = report.message
        st.session_state.search_ok = report.ok
        st.session_state.search_fetched = report.fetched
        st.session_state.search_primary = [_pack(item) for item in arranged.primary]
        st.session_state.search_unknown = [_pack(item) for item in arranged.unknown_time]
        st.session_state.search_hidden = [_pack(item) for item in arranged.hidden]
        st.session_state.search_catalog_gap = list(report.catalog_gap)
        st.session_state.search_mode_label = mode
        st.rerun()
    if "search_report" in st.session_state:
        _render_search_result(path)


def render_review_page() -> None:
    st.title("待审核")
    path = _requirements_path()
    table_path = _review_path(path) if path else ROOT / "本地数据" / "待审核表.json"
    st.write("一行一个岗位。重复搜到同一条时，不会再添一行，已经记下的状态也不会被盖掉。")
    st.caption("表格文件：" + str(table_path))
    table = ReviewTable(table_path)
    interesting = [row for row in table.rows if row.status in ("待审核", "已投递")]
    if not interesting:
        st.info("还没有加入待审核的岗位。搜索结果里点「加入待审核」之后会出现在这里。")
    else:
        for row in interesting:
            label = f"{row.status}  {row.company}  {row.title}"
            with st.expander(label, expanded=True):
                if row.demo:
                    st.warning("演示数据，不是真实招聘。")
                st.write(f"来源：{row.source}")
                st.write(f"地点：{row.location or '未知'}")
                st.write("发布时间：" + (row.published_at or "发布时间未知"))
                st.write("更新时间：" + (row.updated_at or "未知"))
                st.write(f"首次发现：{row.first_seen_at}")
                st.write(f"最近检查：{row.last_checked_at}")
                st.write(row.match_reason or "")
                if row.url:
                    st.link_button("打开原始招聘页", row.url)
    seen = [row for row in table.rows if row.status == "未加入"]
    if seen:
        st.caption(f"另外有 {len(seen)} 条只是搜到过、还没加入待审核。再次搜索时会更新它们的最近检查时间。")


def _render_search_result(path: Path) -> None:
    ok = bool(st.session_state.get("search_ok"))
    report = st.session_state.get("search_report") or ""
    fetched = int(st.session_state.get("search_fetched") or 0)
    primary = st.session_state.get("search_primary") or []
    unknown = st.session_state.get("search_unknown") or []
    hidden = st.session_state.get("search_hidden") or []
    if ok:
        st.success(report)
    else:
        st.error(report)
    if not ok:
        st.caption("这是来源没有打开，不是「搜到了但没有符合条件的岗位」。")
        return
    if not primary and not unknown:
        if fetched == 0:
            st.warning("来源打开了，但没有返回岗位。")
        else:
            st.warning("来源打开了，读到的岗位里没有留下符合条件的。和来源打不开不是同一件事。")
    elif not primary:
        st.info("默认结果是空的。下面如果有「发布时间未知」或「只有更新时间」的岗位，不能算作新发布。")
    gap = st.session_state.get("search_catalog_gap") or []
    if gap:
        shown = "、".join(gap[:12])
        extra = f"，还有 {len(gap) - 12} 家" if len(gap) > 12 else ""
        st.info("公司表里这些公司和这次的公司业务对得上，但这轮没有自动读到职位：" + shown + extra + "。没有把它们当成零岗位。")
    mode_label = st.session_state.get("search_mode_label") or ""
    st.caption("先排公司表里的公司，再排其他公司。大厂只认公司表，或启事写明 1000 人以上。成立时长和薪资这版没有数据，不筛。")
    if mode_label == "按匹配度":
        st.caption("同一层里按岗位关键词的匹配点排序，不是百分比。")
    else:
        st.caption("同一层里按来源给出的发布时间从新到旧。没有首发日期的不算新发布。")
    table = ReviewTable(_review_path(path))
    for item in primary:
        _job_card(item, table, path)
    if unknown:
        st.subheader("发布时间未知，或只有更新时间")
        st.caption("这些岗位可以打开查看，但不能当作所选时间范围内的新发布。")
        for item in unknown:
            _job_card(item, table, path)
    if hidden:
        with st.expander(f"有 {len(hidden)} 条和必须满足的条件冲突，默认不显示"):
            for item in hidden:
                st.write(f"{item['company']} · {item['title']}")
                for line in item["conflicts"]:
                    st.write(line)


def _job_card(item: dict, table: ReviewTable, path: Path) -> None:
    title = f"{item['company']} · {item['title']}"
    with st.expander(title, expanded=False):
        if item.get("demo"):
            st.warning("演示数据，不是真实招聘。")
        if not item.get("description_complete"):
            st.info("JD 未完整读取。下面判断只基于目前拿到的文字。")
        row = table.find(_unpack(item).job)
        if row and row.status in ("待审核", "已投递"):
            st.write(f"状态：{row.status}")
        st.write(f"地点：{item.get('location') or '未知'}")
        st.write(f"来源：{item.get('source') or '未知'}")
        if item.get("verification"):
            st.write(f"核验：{item['verification']}")
        if item.get("also_sources"):
            st.write(f"其他来源：{item['also_sources']}")
        st.write("发布时间：" + (item.get("published") or "发布时间未知"))
        st.write("更新时间：" + (item.get("updated") or "未知"))
        if row:
            st.write(f"本工具首次发现：{row.first_seen_at}")
            st.write(f"最近检查：{row.last_checked_at}")
        st.write("公司规模：" + (item.get("company_scale") or "未知"))
        st.write("雇主要求的到岗：" + (item.get("employer_start") or "未知"))
        st.write("雇主写的每周天数：" + (item.get("employer_days") or "未知"))
        st.write("一句话：" + (item.get("reason") or ""))
        if item.get("pending"):
            st.write("待核实：" + "、".join(item["pending"]))
        if item.get("points"):
            st.write("匹配点：")
            for line in item["points"]:
                st.write("- " + line)
        if item.get("gaps"):
            st.write("还没对上的偏好：")
            for line in item["gaps"]:
                st.write("- " + line)
        if item.get("description"):
            st.write("工作内容和岗位要求：")
            st.code(item["description"][:2000], language="text")
        if item.get("quotes"):
            st.write("对上的原句：")
            for line in item["quotes"]:
                st.code(line, language="text")
        if item.get("experience"):
            st.write("经历库里对得上的条目：")
            for line in item["experience"]:
                st.write("- " + line)
        else:
            st.caption("这次没有在经历库里找到能直接对上职位要求的原句。")
        if item.get("url"):
            st.link_button("打开原始招聘页", item["url"])
        if st.button("加入待审核", key="add-" + item["source"] + "-" + item["source_job_id"]):
            review = ReviewTable(_review_path(path))
            message = review.add_to_review(_unpack(item), datetime.now())
            review.save()
            _set_banner(message, "info")
            st.rerun()


def _preset_questions(path: Path, current: Requirements) -> None:
    st.subheader("直接选")
    st.caption("筛选只用这些选项。选完放进预览，确认保存后才会写入。")
    picks: dict[str, str] = {}
    for key, title, choices in QUESTIONS:
        labels = [label for label, _level in choices]
        current_value, _level = current.get(key)
        index = labels.index(current_value) if current_value in labels else len(labels) - 1
        picks[key] = st.radio(title, labels, index=index, horizontal=True, key="preset-" + key)
    if st.button("把选项放入预览"):
        updates = {}
        for key, _title, choices in QUESTIONS:
            chosen = picks[key]
            updates[key] = (chosen, dict(choices)[chosen])
        drafted = preview_with(_draft_doc(current), updates)
        _store_draft(path, current, render_requirements(drafted), [], "")
        st.rerun()


def _short_dialog(path: Path, current: Requirements, settings: ModelSettings) -> None:
    st.subheader("短对话")
    if settings.enabled():
        st.caption("这句话发给已配置的模型。你说出的岗位，比如策划，会记成方向。")
    else:
        st.caption("说得清的先放进预览。接上模型后，这一句改由模型解析。")
    history = st.session_state.setdefault("requirement_chat", [])
    for role, text in history[-8:]:
        with st.chat_message(role):
            st.write(text)
    utterance = st.chat_input("例如：我要去游戏公司做策划")
    if not utterance:
        return
    reply, updates, question = _resolve_for_page(utterance, _draft_doc(current), settings)
    history.append(("user", utterance.strip()))
    history.append(("assistant", reply))
    if updates:
        drafted = preview_with(_draft_doc(current), updates)
        _store_draft(path, current, render_requirements(drafted), [reply], question)
    st.rerun()


def _resolve_for_page(utterance: str, doc: Requirements, settings: ModelSettings):
    if settings.enabled():
        with st.spinner("正在让模型整理这句。"):
            return resolve_utterance(utterance, doc, settings)
    return resolve_utterance(utterance, doc, None)


def _store_draft(path: Path, current: Requirements, rendered: str, lines: list[str], question: str) -> None:
    st.session_state.requirement_draft = rendered
    st.session_state.requirement_base_rendered = rendered
    st.session_state.requirement_fingerprint = current.fingerprint
    st.session_state.requirement_question = question
    st.session_state.requirement_lines = lines


def _requirement_preview(path: Path, current: Requirements) -> None:
    draft_text = st.session_state.get("requirement_draft") or ""
    if not draft_text:
        return
    st.subheader("整理预览")
    question = st.session_state.get("requirement_question") or ""
    if question:
        st.warning(question + " 这一项我先不猜。其他已经看清的条件可以先保存。")
    for line in st.session_state.get("requirement_lines") or []:
        st.write(line)
    draft = _parse_draft(draft_text)
    st.write("保存后文件里会是：")
    for line in summary_lines(draft):
        st.write(line)
    first, second, third = st.columns(3)
    with first:
        confirm = st.button("确认保存", type="primary")
    with second:
        revise = st.button("继续修改")
    with third:
        cancel = st.button("取消这次整理")
    if confirm:
        ok, message = save_requirements(path, draft, st.session_state.get("requirement_fingerprint") or "")
        if ok:
            _clear_requirement_draft()
            st.session_state.readback_requirements = message
            _set_banner("已保存。下面是从文件里重新读出来的内容。", "success")
        else:
            _set_banner(message, "error")
        st.rerun()
    if revise:
        st.session_state.requirement_base_rendered = draft_text
        _set_banner("还没有保存。可以在下面接着改。", "info")
        st.rerun()
    if cancel:
        _clear_requirement_draft()
        _set_banner("已取消。求职要求文件没有改动。", "info")
        st.rerun()


def _draft_doc(current: Requirements) -> Requirements:
    rendered = st.session_state.get("requirement_base_rendered") or ""
    if rendered:
        draft = _parse_draft(rendered)
        draft.fingerprint = current.fingerprint
        draft.path = current.path
        return draft
    return current


def _parse_draft(text: str) -> Requirements:
    from job_requirements import parse_requirements

    return parse_requirements(text)


def _clear_requirement_draft() -> None:
    for key in (
        "requirement_draft",
        "requirement_question",
        "requirement_lines",
        "requirement_base_rendered",
        "requirement_fingerprint",
    ):
        st.session_state.pop(key, None)


def _requirements_picker() -> None:
    path = _requirements_path()
    if path:
        st.write("当前求职要求文件：")
        st.code(str(path), language="text")
    left, right = st.columns(2)
    with left:
        if st.button("选择求职要求文件"):
            chosen = _pick_file("选择求职要求 Markdown")
            if chosen:
                _use_requirements(Path(chosen))
            else:
                _set_banner("没有选到文件。", "warning")
                st.rerun()
    with right:
        if st.button("使用工具里的求职要求"):
            if not TEMPLATE_REQUIREMENTS.is_file():
                TEMPLATE_REQUIREMENTS.parent.mkdir(parents=True, exist_ok=True)
                TEMPLATE_REQUIREMENTS.write_text(render_requirements(blank_requirements()), encoding="utf-8")
            _use_requirements(TEMPLATE_REQUIREMENTS)
    typed = st.text_input("或粘贴求职要求文件的完整路径", key="typed_requirements_path")
    if st.button("打开这个求职要求"):
        candidate = Path(typed.strip().strip('"'))
        if candidate.is_file():
            _use_requirements(candidate)
        else:
            _set_banner("找不到文件：" + str(candidate), "error")
            st.rerun()


def _use_requirements(path: Path) -> None:
    st.session_state.requirements_path = str(path.resolve())
    _clear_requirement_draft()
    save_ui_state(
        UI_STATE_PATH,
        st.session_state.get("experience_path") or "",
        st.session_state.get("rules_path") or "",
        st.session_state.get("requirements_path") or "",
    )
    _set_banner("当前求职要求文件：\n" + st.session_state.requirements_path, "info")
    st.rerun()


def _requirements_path() -> Path | None:
    raw = st.session_state.get("requirements_path") or ""
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_file() else None


def _review_path(requirements: Path | None) -> Path:
    if requirements:
        return requirements.resolve().parent / "待审核表.json"
    return ROOT / "本地数据" / "待审核表.json"


def _experiences() -> list[ExperienceSnippet]:
    raw = st.session_state.get("experience_path") or ""
    if not raw or not Path(raw).is_file():
        return []
    library = load_library(Path(raw))
    snippets: list[ExperienceSnippet] = []
    for entry in library.entries:
        for line in entry.text.splitlines():
            stripped = line.strip()
            if stripped.startswith("-"):
                stripped = stripped[1:].strip()
            if not stripped or stripped.startswith("#"):
                continue
            snippets.append(ExperienceSnippet(entry.entry_id, entry.title, stripped))
    return snippets


def _pack(view: JobView) -> dict:
    job = view.job
    return {
        "source": job.source,
        "source_job_id": job.source_job_id,
        "title": job.title,
        "company": job.company,
        "location": job.location or "未知",
        "url": job.url,
        "published": job.published_at.strftime("%Y-%m-%d %H:%M") if job.published_at else "",
        "updated": job.updated_at.strftime("%Y-%m-%d %H:%M") if job.updated_at else "",
        "description": job.description,
        "description_complete": job.description_complete,
        "company_scale": job.company_scale or "未知",
        "employment": job.employment,
        "employer_days": job.employer_days or "未知",
        "employer_start": job.employer_start or "未知",
        "industry": job.industry,
        "verification": job.verification,
        "also_sources": job.also_sources,
        "headcount": list(job.headcount) if job.headcount else None,
        "demo": job.demo,
        "conflicts": view.conflicts,
        "pending": view.pending,
        "points": view.points,
        "gaps": view.gaps,
        "experience": view.experience,
        "quotes": view.quotes,
        "reason": view.reason,
    }


def _unpack(item: dict) -> JobView:
    head = item.get("headcount")
    pair = (head[0], head[1]) if isinstance(head, list) and len(head) == 2 else None
    published = _parse_stamp(item.get("published") or "")
    updated = _parse_stamp(item.get("updated") or "")
    job = JobPosting(
        source=item.get("source") or "",
        source_job_id=item.get("source_job_id") or "",
        title=item.get("title") or "",
        company=item.get("company") or "",
        location=item.get("location") or "",
        url=item.get("url") or "",
        published_at=published,
        updated_at=updated,
        description=item.get("description") or "",
        description_complete=bool(item.get("description_complete")),
        company_scale="" if item.get("company_scale") == "未知" else (item.get("company_scale") or ""),
        headcount=pair,
        employment=item.get("employment") or "",
        employer_days="" if item.get("employer_days") == "未知" else (item.get("employer_days") or ""),
        employer_start="" if item.get("employer_start") == "未知" else (item.get("employer_start") or ""),
        industry=item.get("industry") or "",
        demo=bool(item.get("demo")),
        verification=item.get("verification") or "",
        also_sources=item.get("also_sources") or "",
    )
    return JobView(
        job=job,
        excluded=bool(item.get("conflicts")),
        conflicts=list(item.get("conflicts") or []),
        pending=list(item.get("pending") or []),
        points=list(item.get("points") or []),
        gaps=list(item.get("gaps") or []),
        experience=list(item.get("experience") or []),
        quotes=list(item.get("quotes") or []),
        reason=item.get("reason") or "",
    )


def _parse_stamp(text: str) -> datetime | None:
    if not text:
        return None
    for pattern in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            continue
    return None


def _pick_file(title: str) -> str:
    script = Path(__file__).resolve().parent / "file_dialog.py"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            [sys.executable, str(script), title],
            capture_output=True,
            check=False,
            creationflags=flags,
        )
    except OSError:
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.decode("utf-8", errors="replace").strip().strip('"')


def _set_banner(text: str, level: str) -> None:
    st.session_state.banner = text
    st.session_state.banner_level = level


def _show_banner() -> None:
    text = st.session_state.get("banner") or ""
    if text:
        if st.session_state.get("banner_level") == "error":
            st.error(text)
        elif st.session_state.get("banner_level") == "success":
            st.success(text)
        elif st.session_state.get("banner_level") == "warning":
            st.warning(text)
        else:
            st.info(text)
