"""经历库更新的本地页面。只有「确认保存」会写文件。"""

from __future__ import annotations

import html
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import streamlit as st

from analyzer import analyze, probe_model
from config_store import (
    load_model_settings,
    load_ui_state,
    redact,
    save_model_settings,
    save_ui_state,
    ModelSettings,
)
from experience_lib import (
    Library,
    LibraryError,
    Proposal,
    bind_preview,
    build_preview,
    load_library,
    next_entry_id,
    save_confirmed,
    stale_reason,
)


ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_EXPERIENCE = ROOT / "个人材料" / "个人经历库.md"
TEMPLATE_RULES = ROOT / "个人材料" / "求职投递Agent工作规则.md"
PRACTICE_SOURCE = ROOT / "测试数据" / "虚构经历库.md"
PRACTICE_COPY = ROOT / "本地数据" / "练习用虚构经历库.md"
CONFIG_PATH = ROOT / "配置" / "本地配置.json"
UI_STATE_PATH = ROOT / "本地数据" / "界面状态.json"


def boot() -> None:
    if st.session_state.get("booted"):
        return
    st.session_state.booted = True
    ui = load_ui_state(UI_STATE_PATH)
    experience = ui.get("experience_path") or ""
    rules = ui.get("rules_path") or ""
    requirements = ui.get("requirements_path") or ""
    st.session_state.missing_path = ""
    if experience and not Path(experience).is_file():
        st.session_state.missing_path = experience
        experience = ""
    if rules and not Path(rules).is_file():
        rules = ""
    if requirements and not Path(requirements).is_file():
        requirements = ""
    st.session_state.experience_path = experience
    st.session_state.rules_path = rules
    st.session_state.requirements_path = requirements
    st.session_state.proposal = None
    st.session_state.banner = ""
    st.session_state.banner_level = "info"
    st.session_state.readback = ""


def remember() -> None:
    save_ui_state(
        UI_STATE_PATH,
        st.session_state.get("experience_path") or "",
        st.session_state.get("rules_path") or "",
        st.session_state.get("requirements_path") or "",
    )


def set_banner(text: str, level: str) -> None:
    st.session_state.banner = text
    st.session_state.banner_level = level


def show_banner() -> None:
    text = st.session_state.get("banner") or ""
    if not text:
        return
    colors = {
        "success": ("#e7f6ee", "#0b6e4f"),
        "error": ("#fdecec", "#8a1f1f"),
        "warning": ("#fff6e8", "#8a5a00"),
        "info": ("#eef5ff", "#1f3b5b"),
    }
    background, foreground = colors.get(st.session_state.get("banner_level"), colors["info"])
    st.markdown(
        (
            f"<div style='padding:0.8rem 1rem;border-radius:10px;"
            f"background:{background};color:{foreground};white-space:pre-wrap'>"
            f"{html.escape(text)}</div>"
        ),
        unsafe_allow_html=True,
    )


def pick_file(title: str) -> str:
    """在单独进程里打开选择窗口。页面自己的线程直接开窗口会把整个页面弄崩。"""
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


def use_experience(path: Path, banner: str | None = None) -> None:
    st.session_state.experience_path = str(path.resolve())
    st.session_state.proposal = None
    st.session_state.readback = ""
    st.session_state.missing_path = ""
    set_banner(banner or ("当前正在编辑：\n" + st.session_state.experience_path), "info")
    remember()
    st.rerun()


def open_practice_copy() -> None:
    if not PRACTICE_SOURCE.is_file():
        set_banner("找不到练习用的虚构经历库。", "error")
        st.rerun()
    PRACTICE_COPY.parent.mkdir(parents=True, exist_ok=True)
    created = not PRACTICE_COPY.is_file()
    if created:
        PRACTICE_COPY.write_bytes(PRACTICE_SOURCE.read_bytes())
    note = "已复制一份练习经历并打开。" if created else "打开的是之前那份练习副本。"
    use_experience(
        PRACTICE_COPY,
        note + "测试数据里的原件保持原样。\n" + str(PRACTICE_COPY.resolve()),
    )


def settings_from_form(
    saved: ModelSettings,
    base: str,
    model: str,
    key: str,
    clear_key: bool,
) -> ModelSettings:
    if clear_key:
        new_key = ""
    elif key.strip():
        new_key = key.strip()
    else:
        new_key = saved.api_key
    return ModelSettings(api_base_url=base.strip(), model=model.strip(), api_key=new_key)


def use_rules(path: Path | None) -> None:
    st.session_state.rules_path = "" if path is None else str(path.resolve())
    remember()
    st.rerun()


def rules_text() -> str:
    raw = st.session_state.get("rules_path") or ""
    if not raw:
        return ""
    path = Path(raw)
    if not path.is_file():
        return ""
    try:
        return load_library(path).text
    except LibraryError:
        return ""


def adopt_new(proposal: Proposal, path: Path) -> None:
    bind_preview(path, proposal)
    st.session_state.proposal = proposal
    st.session_state.readback = ""


def adopt_followup(proposal: Proposal, previous: Proposal) -> None:
    if not proposal.base_fingerprint:
        proposal.base_fingerprint = previous.base_fingerprint
        proposal.target_path = previous.target_path
    st.session_state.proposal = proposal
    st.session_state.readback = ""


def settings_from_disk() -> ModelSettings:
    try:
        return load_model_settings(CONFIG_PATH)
    except Exception:
        return ModelSettings()


def render_sidebar(settings: ModelSettings) -> None:
    st.sidebar.header("在线模型（可选）")
    st.sidebar.write(
        "没有密钥也可以用下面的手动修改。配置之后，自然语言才会发给模型。"
        "密钥写在本机配置文件里，不会出现在程序代码中。"
    )
    base = st.sidebar.text_input("接口地址", value=settings.api_base_url)
    model = st.sidebar.text_input("模型名称", value=settings.model, placeholder="例如 deepseek-chat")
    key = st.sidebar.text_input(
        "API Key",
        value="",
        type="password",
        placeholder="已保存，留空表示不更换" if settings.api_key else "还没有填写",
    )
    st.sidebar.caption("密钥状态：" + ("已保存在本机" if settings.api_key else "还没有"))
    clear_key = st.sidebar.checkbox("清除已保存的密钥")
    draft = settings_from_form(settings, base, model, key, clear_key)
    save_clicked, test_clicked = st.sidebar.columns(2)
    with save_clicked:
        do_save = st.button("保存模型配置")
    with test_clicked:
        do_test = st.button("测试接口")
    if do_save:
        try:
            save_model_settings(CONFIG_PATH, draft)
            st.sidebar.success("配置已写在本机，页面不会回显密钥。")
        except Exception as exc:
            st.sidebar.error("配置没能保存：" + redact(str(exc), draft.api_key or key))
    if do_test:
        result = probe_model(draft)
        st.session_state.api_probe_ok = result.ok
        st.session_state.api_probe_message = result.message
        if result.ok and key.strip() and key.strip() != settings.api_key:
            st.session_state.api_probe_message += "\n密钥框里是新密钥。要点「保存模型配置」，关掉页面后才会留下来。"
    probe_message = st.session_state.get("api_probe_message") or ""
    if probe_message:
        if st.session_state.get("api_probe_ok"):
            st.sidebar.success(probe_message)
        else:
            st.sidebar.error(probe_message)
    with st.sidebar.expander("在线模型会收到什么", expanded=False):
        st.write("点「测试接口」时，只发送一句「请只回复两个字母 OK。」经历库留在本机。")
        st.write("点「生成预览」并且已经保存了密钥和模型名时，才会发送这些文字：")
        st.write("你这次输入的话。")
        st.write("当前经历库的全部文字。")
        st.write("你选中的规则文件全文。没选或是空文件，就没有规则内容。")
        st.write("还没保存的修改草稿，如果当时有的话。")
        st.write("页面不显示 API Key，也不发送电脑里的其他文件。")
        st.write("手动修改全程留在本机。")
    st.sidebar.divider()
    st.sidebar.write("可选：工作规则")
    if st.session_state.get("rules_path"):
        st.sidebar.text(st.session_state.rules_path)
    else:
        st.sidebar.caption("还没有选择规则文件。不选也可以更新经历库。")
    if st.sidebar.button("选择规则文件"):
        chosen = pick_file("选择工作规则 Markdown")
        if chosen:
            use_rules(Path(chosen))
    if TEMPLATE_RULES.is_file() and st.sidebar.button("使用工具自带的空白规则"):
        use_rules(TEMPLATE_RULES)
    if st.session_state.get("rules_path") and st.sidebar.button("不使用规则文件"):
        use_rules(None)
    st.sidebar.caption("配置文件位置：")
    st.sidebar.code(str(CONFIG_PATH), language="text")


def render_file_picker() -> None:
    st.subheader("1. 选择经历库")
    if st.session_state.get("missing_path"):
        st.warning("上次打开的文件现在找不到了：" + st.session_state.missing_path)
    current = st.session_state.get("experience_path") or ""
    if current:
        st.write("当前正在编辑：")
        st.code(current, language="text")
        try:
            modified = datetime.fromtimestamp(Path(current).stat().st_mtime)
            st.caption("这个文件上次写入时间：" + modified.strftime("%Y-%m-%d %H:%M:%S"))
        except OSError:
            pass
    else:
        st.write("还没有选择文件。请先点下面的按钮。经历只会保存在你选中的那个文件里。")
    left, right = st.columns(2)
    with left:
        if st.button("选择经历库", type="primary"):
            chosen = pick_file("选择个人经历库 Markdown")
            if not chosen:
                set_banner("没有选到文件。如果窗口被挡住了，可以把完整路径粘贴到下面。", "warning")
                st.rerun()
            else:
                use_experience(Path(chosen))
    with right:
        if st.button("先用工具自带的空白经历库"):
            if TEMPLATE_EXPERIENCE.is_file():
                use_experience(TEMPLATE_EXPERIENCE)
            else:
                set_banner("找不到工具自带的空白经历库。请用「选择经历库」自己选一个 Markdown 文件。", "error")
                st.rerun()
    if st.button("预览练习用的已有经历"):
        open_practice_copy()
    st.caption("练习经历会复制到「本地数据」再打开。测试数据里的原件保持原样。")
    typed = st.text_input("或者把经历库的完整路径粘贴到这里", key="typed_experience_path")
    if st.button("打开这个路径"):
        candidate = Path(typed.strip().strip('"'))
        if candidate.is_file():
            use_experience(candidate)
        else:
            set_banner("找不到文件：" + str(candidate), "error")
            st.rerun()


def render_preview(library: Library, path: Path) -> None:
    proposal = st.session_state.get("proposal")
    if not isinstance(proposal, Proposal):
        return
    preview = build_preview(library, proposal)
    st.subheader("修改预览")
    st.text(preview.summary or proposal.summary or "")
    if proposal.evidence:
        st.caption("下面这些依据来自你的原话，或来自准备被替换的那句原文。")
        st.text("\n".join(proposal.evidence))

    if preview.action == "need_choice":
        st.write(preview.question or proposal.question)
        for entry_id, title, excerpt in preview.candidates:
            st.text(f"{entry_id}  {title}")
            if excerpt:
                st.text(excerpt)
        labels = ["请选择"] + [f"{entry_id}｜{title}" for entry_id, title, _excerpt in preview.candidates]
        picked = st.selectbox("选一条之后才会继续生成预览", labels, index=0)
        st.caption("选中后仍然不会保存。")
        if st.button("就按这条继续"):
            if picked == "请选择":
                set_banner("请先选一条。我不会替你选。", "warning")
                st.rerun()
            problem = stale_reason(path, proposal)
            if problem:
                set_banner(problem, "error")
                st.rerun()
            entry_id = picked.split("｜", 1)[0]
            utterance = proposal.pending_text or (proposal.sources[0] if proposal.sources else "")
            follow = analyze(
                library,
                utterance,
                rules=rules_text(),
                chosen_entry_id=entry_id,
                settings=settings_from_disk(),
            )
            adopt_followup(follow, proposal)
            st.rerun()
        if st.button("取消这次选择"):
            st.session_state.proposal = None
            set_banner("已取消。文件没有改动。", "info")
            st.rerun()
        return

    if preview.action == "already_exists":
        st.write("不用改文件。相关原文是：")
        st.code(preview.before or "（没有摘到原句）", language="markdown")
        if st.button("知道了"):
            st.session_state.proposal = None
            set_banner("没有写入。这条信息本来就在经历库里。", "info")
            st.rerun()
        return

    if proposal.entry_id:
        title = ""
        try:
            entry = library.entry(proposal.entry_id)
            title = entry.title
        except LibraryError:
            title = ""
        if title:
            st.write("条目：" + proposal.entry_id + "  " + title)
    if preview.action == "replace_text":
        st.write("原文：")
        st.code(preview.before or proposal.old_text, language="markdown")
        st.write("准备改成：")
        st.code(preview.after or proposal.new_text, language="markdown")
    elif preview.action == "append_line":
        st.write("准备补上的这句：")
        st.code(preview.after or proposal.new_text, language="markdown")
    elif preview.action == "add":
        st.write("准备新增的完整条目：")
        st.code(preview.exact or proposal.new_entry_markdown, language="markdown")
    if preview.exact and preview.action != "add":
        st.write("这条改完后的全文（其他条目不动）：")
        st.code(preview.exact, language="markdown")
    if not preview.can_save:
        st.error(preview.summary or "这份预览不能保存。文件没有改动。")
    else:
        st.caption("标题、表格、链接和其他条目会保持原样。这次只动上面这一处。还没有写入。")

    revise_text = st.text_area(
        "如果还要改这份预览，用「把「原句」改成「新句」」写在这里",
        key="revise_text",
        height=80,
    )
    first, second, third = st.columns(3)
    with first:
        confirm = st.button("确认保存", type="primary", disabled=not preview.can_save)
    with second:
        revise = st.button("继续修改")
    with third:
        cancel = st.button("取消")
    if confirm:
        outcome = save_confirmed(path, proposal)
        if outcome.saved:
            st.session_state.proposal = None
            st.session_state.readback = outcome.readback
            set_banner(outcome.message, "success")
        else:
            set_banner(outcome.message, "error")
        st.rerun()
    if revise:
        problem = stale_reason(path, proposal)
        if problem:
            set_banner(problem, "error")
            st.rerun()
        if not revise_text.strip():
            set_banner("请先写要怎么改这份预览。文件没有改动。", "warning")
            st.rerun()
        revised = analyze(
            library,
            revise_text,
            rules=rules_text(),
            draft=proposal,
            revising=True,
            settings=settings_from_disk(),
        )
        if revised.action == "invalid":
            set_banner(revised.summary, "error")
        else:
            adopt_followup(revised, proposal)
            set_banner("预览已按你的补充更新。还没有保存。", "info")
        st.rerun()
    if cancel:
        st.session_state.proposal = None
        set_banner("已取消。文件没有改动。", "info")
        st.rerun()


def render_natural_language(library: Library, path: Path, settings: ModelSettings) -> None:
    st.subheader("3. 用一句话说明要改什么")
    if settings.enabled():
        st.caption("已配置模型。点击下面的按钮后，会把侧栏里列出的内容发给模型。文件仍要等你确认才保存。")
    else:
        st.caption("现在没有密钥，这句话只在你的电脑上做简单匹配，不会上传。复杂说法可能识别不了，请改用手动修改。")
    utterance = st.text_area(
        "例如：新增一段经历，或写明要把哪一句改成什么",
        height=120,
        placeholder="新增一段经历：2024年秋天，校园义卖，我负责收银。",
        key="utterance",
    )
    if st.button("生成预览"):
        if not utterance.strip():
            set_banner("请先写一句要新增或要纠正的话。", "warning")
            st.rerun()
        proposal = analyze(
            library,
            utterance,
            rules=rules_text(),
            settings=settings,
        )
        adopt_new(proposal, path)
        set_banner("预览已经生成。看清楚之后，只有点「确认保存」才会写入。", "info")
        st.rerun()


def render_manual(library: Library, path: Path) -> None:
    st.subheader("4. 手动修改")
    st.caption("手动修改只在你的电脑上完成，不会发给模型。适合还没有密钥时，先检查保存是否正确。")
    mode = st.radio("想做什么", ["新增一条", "替换某一条里的一段原文", "在某一条末尾补一句"], horizontal=True)
    labels = {f"{item.entry_id}  {item.title}": item.entry_id for item in library.entries}
    if mode == "新增一条":
        title = st.text_input("标题", key="manual_title")
        body = st.text_area("正文。你写什么就预览什么，程序不会另外补成果或日期。", height=140, key="manual_body")
        if st.button("生成这条的预览"):
            if not title.strip():
                set_banner("请先写标题。文件没有改动。", "warning")
                st.rerun()
            entry_id = next_entry_id(library)
            lines = [f"### {entry_id} {title.strip()}", ""]
            for line in body.splitlines():
                if not line.strip():
                    lines.append("")
                elif line.lstrip().startswith(("-", "*", "#")):
                    lines.append(line.rstrip())
                else:
                    lines.append("- " + line.strip())
            markdown = "\n".join(lines).strip() + "\n"
            proposal = Proposal(
                action="add",
                entry_id=entry_id,
                new_entry_markdown=markdown,
                summary=f"准备新增 {entry_id} {title.strip()}。还没有保存。",
                sources=[title, body],
                evidence=[title.strip()],
                pending_text=title + "\n" + body,
            )
            adopt_new(proposal, path)
            st.rerun()
        return
    if not labels:
        st.write("文件里还没有带编号的条目。可以先新增一条。")
        return
    picked = st.selectbox("哪一条", list(labels))
    entry_id = labels[picked]
    if mode == "替换某一条里的一段原文":
        old = st.text_area("原文（要和文件里连续的一段完全一致）", height=80, key="manual_old")
        new = st.text_area("准备改成", height=80, key="manual_new")
        if st.button("生成替换预览"):
            proposal = Proposal(
                action="replace_text",
                entry_id=entry_id,
                old_text=old,
                new_text=new,
                summary=f"准备修改 {entry_id}。还没有保存。",
                sources=[old, new],
                evidence=[new],
                pending_text=new,
            )
            adopt_new(proposal, path)
            st.rerun()
        return
    extra = st.text_area("要补上的这句话", height=80, key="manual_extra")
    if st.button("生成补充预览"):
        line = extra.strip()
        if line and not line.startswith(("-", "*")):
            line = "- " + line
        proposal = Proposal(
            action="append_line",
            entry_id=entry_id,
            new_text=line,
            summary=f"准备在 {entry_id} 末尾补一句。还没有保存。",
            sources=[extra],
            evidence=[extra.strip()],
            pending_text=extra,
        )
        adopt_new(proposal, path)
        st.rerun()


def table_only_rows(library: Library) -> list[tuple[str, str]]:
    known = {item.entry_id for item in library.entries}
    rows: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in library.text.splitlines():
        match = re.match(r"^\|\s*([A-Za-z]{1,12}-?\d{1,6})\s*\|\s*([^|]+?)\s*\|", line.strip())
        if not match:
            continue
        entry_id, title = match.group(1), match.group(2).strip()
        if entry_id in known or entry_id in seen or title in {"---", "项目", "名称"}:
            continue
        seen.add(entry_id)
        rows.append((entry_id, title))
    return rows


def render_existing(library: Library) -> None:
    st.subheader("2. 已有经历")
    st.caption("下面是从这个文件里读出来的内容，只供查看。")
    rows = table_only_rows(library)
    if not library.entries and not rows:
        st.write("没有找到带编号的经历。可以写成「### P-001 标题」或「### E01｜标题」。")
        if library.text.strip():
            st.write("文件里现在的全文：")
            st.code(library.text, language="markdown")
        else:
            st.write("这个文件是空的。可以点上面的「预览练习用的已有经历」，先看三条虚构经历长什么样。")
        return
    if library.entries:
        st.write(f"带标题的经历共 {len(library.entries)} 条。")
        for entry in library.entries:
            with st.expander(f"{entry.entry_id}  {entry.title}", expanded=True):
                st.markdown(entry.text)
    if rows:
        st.write(f"表格里还有 {len(rows)} 条，这里只展示。")
        for entry_id, title in rows:
            st.markdown(f"**{entry_id}**　{title}")
    with st.expander("查看文件全文（只读）"):
        st.code(library.text, language="markdown")


def render_experience_page(settings: ModelSettings) -> None:
    st.title("经历库更新")
    st.write("这里维护你自己的经历库。求职要求、搜索岗位和待审核在页面最上方切换。")
    st.write("看清楚预览之后，只有点「确认保存」，程序才会把这一处写入当前文件。")
    show_banner()
    render_file_picker()
    if st.session_state.get("readback"):
        st.success("下面是刚刚从文件里重新读到的内容。")
        st.code(st.session_state.readback, language="markdown")
    path_text = st.session_state.get("experience_path") or ""
    if not path_text:
        st.stop()
    path = Path(path_text)
    try:
        library = load_library(path)
    except Exception as exc:
        st.error("读不了这个文件：" + str(exc))
        st.stop()
    if library.entries:
        duplicated = sorted({item.entry_id for item in library.entries if sum(1 for other in library.entries if other.entry_id == item.entry_id) > 1})
        if duplicated:
            st.error("这些编号重复了，确认保存前需要先改成不重复：" + "、".join(duplicated))
    render_existing(library)
    render_preview(library, path)
    render_natural_language(library, path, settings)
    render_manual(library, path)


def main() -> None:
    st.set_page_config(page_title="求职投递助手", page_icon="📝", layout="centered")
    boot()
    settings = settings_from_disk()
    render_sidebar(settings)
    choice = st.radio(
        "功能",
        ["经历库", "求职要求", "搜索岗位", "待审核"],
        horizontal=True,
    )
    if choice == "经历库":
        render_experience_page(settings)
    elif choice == "求职要求":
        from phase2_ui import render_requirements_page

        render_requirements_page(settings)
    elif choice == "搜索岗位":
        from phase2_ui import render_search_page

        render_search_page()
    else:
        from phase2_ui import render_review_page

        render_review_page()


main()
