"""把自然语言变成修改建议。这里不写文件。"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass

from config_store import ModelSettings, redact
from experience_lib import (
    ENTRY_LINE,
    Entry,
    Library,
    Proposal,
    excerpt_of,
    next_entry_id,
)

GENERICS = ("活动", "项目", "实习", "比赛", "志愿", "工作", "实践", "经历")
VAGUE_WORDS = ("那个", "这个", "上次", "那次", "之前那个")
MAX_MODEL_CHARS = 80000

SYSTEM_PROMPT = """你是个人经历库的修改助手。你只输出一个 JSON 对象，不要写别的文字，不要使用 Markdown 代码块。
你不能保存文件。程序会把你的建议展示给用户，只有用户亲自确认后，程序才会改文件里的一小段。

硬性要求：
1. 不要编造用户没说过、也不是从被替换的那句原文里留下来的数字、日期、成果、职责、人名、链接。
2. 一句话可能对应多条经历时，action 必须是 need_choice，列出 candidate_ids，用一句短 question 让用户选。不要猜。
3. 信息已经在某条里时，action 为 already_exists，不要新增条目。
4. 纠正时 old_text 必须是该条目中连续出现、且只出现一次的原文。new_text 只写要换成的内容。
5. 新增时 new_entry_markdown 只能有一条，以 ### 编号 标题 开头。编号用给出的 next_entry_id，除非用户自己指定了一个还没被占用的编号。正文每句话都要能在用户原话里找到依据。
6. 不要重写其他条目，不要输出整份经历库。
7. 如果下面的求职者规则和这些硬性要求冲突，以这些硬性要求为准。
"""


def invalid_proposal(summary: str, user_text: str, sources: list[str] | None = None) -> Proposal:
    used = list(sources) if sources else [user_text]
    return Proposal(
        action="invalid",
        summary=summary,
        sources=used,
        pending_text=user_text,
        evidence=[user_text] if user_text else [],
    )


def analyze(
    library: Library,
    user_text: str,
    *,
    rules: str = "",
    chosen_entry_id: str | None = None,
    draft: Proposal | None = None,
    revising: bool = False,
    settings: ModelSettings | None = None,
) -> Proposal:
    use_model = bool(settings and settings.enabled())
    if use_model:
        try:
            return analyze_with_model(
                library,
                user_text,
                rules=rules,
                chosen_entry_id=chosen_entry_id,
                draft=draft,
                revising=revising,
                settings=settings,
            )
        except Exception as exc:
            secret = settings.api_key if settings else ""
            return invalid_proposal(
                "模型调用失败，文件没有改动。" + redact(str(exc), secret),
                user_text,
            )
    return analyze_locally(
        library,
        user_text,
        chosen_entry_id=chosen_entry_id,
        draft=draft,
        revising=revising,
    )


def analyze_locally(
    library: Library,
    user_text: str,
    *,
    chosen_entry_id: str | None = None,
    draft: Proposal | None = None,
    revising: bool = False,
) -> Proposal:
    text = user_text.strip()
    if not text:
        return invalid_proposal("请先写一点内容。文件没有改动。", user_text)
    if revising:
        if not draft or draft.action not in {"add", "replace_text", "append_line"}:
            return invalid_proposal("当前没有可以继续改的预览。文件没有改动。", text)
        return local_revise(draft, text)

    locked: Entry | None = None
    if chosen_entry_id:
        try:
            locked = library.entry(chosen_entry_id)
        except Exception as exc:
            return invalid_proposal(str(exc) + " 文件没有改动。", text)

    if locked is None:
        explicit = explicit_entries(library, text)
        if len(explicit) >= 2:
            return choice_proposal(explicit, text, "")
        if len(explicit) == 1:
            locked = explicit[0]
        else:
            parsed = extract_replace(text)
            if parsed:
                old, _new = parsed
                owners = [item for item in library.entries if old and old in item.text]
                if len(owners) >= 2:
                    return choice_proposal(owners, text, "")
                if len(owners) == 1:
                    locked = owners[0]
            if locked is None and is_vague(text) and library.entries:
                candidates, noun = vague_candidates(library, text)
                if len(candidates) >= 2:
                    return choice_proposal(candidates, text, noun)
                if len(candidates) == 1:
                    locked = candidates[0]
                elif len(library.entries) >= 2:
                    return choice_proposal(library.entries, text, "")
                elif len(library.entries) == 1:
                    locked = library.entries[0]

    if is_correction(text):
        if locked is None:
            if len(library.entries) >= 2:
                return choice_proposal(library.entries, text, "")
            if len(library.entries) == 1:
                locked = library.entries[0]
            else:
                return invalid_proposal("库里还没有带编号的条目，没法定位原文。文件没有改动。", text)
        return make_correction(library, locked, text)

    if is_supplement(text):
        if locked is None:
            if len(library.entries) >= 2:
                return choice_proposal(library.entries, text, "")
            if len(library.entries) == 1:
                locked = library.entries[0]
            else:
                return invalid_proposal("库里还没有带编号的条目，没法补充。文件没有改动。", text)
        return make_append(locked, text)

    hits = find_existing(library, text)
    if len(hits) >= 2:
        return choice_proposal(hits, text, "")
    if len(hits) == 1:
        return already_proposal(hits[0], text)

    if is_add_intent(text) and locked is not None:
        return invalid_proposal(
            f"你提到了已有条目「{locked.entry_id} {locked.title}」，又像在新增。"
            "如果是补充，请说明要补上的那句话；如果是新经历，请换一个文件里没有的标题。"
            "文件没有改动。",
            text,
        )
    if is_add_intent(text) or locked is None:
        if not is_add_intent(text) and locked is None:
            return invalid_proposal(
                "没能判断这是新增、补充还是纠正。可以换成「新增一段经历：……」，"
                "或写明要把「原文」改成「新文字」。也可以用手动修改。文件没有改动。",
                text,
            )
        return make_add(library, text)

    return invalid_proposal(
        f"已经定位到「{locked.entry_id} {locked.title}」，但没看清要改哪一句或要补哪一句。文件没有改动。",
        text,
    )


def local_revise(draft: Proposal, text: str) -> Proposal:
    updated = copy.deepcopy(draft)
    updated.sources = list(draft.sources) + [text]
    updated.evidence = list(draft.evidence) + [text]
    updated.pending_text = text
    parsed = extract_replace(text)
    title_match = re.search(r"标题(?:改成|改为|换成)(.+)", text)
    if parsed:
        old, new = parsed
        if draft.action == "add":
            if old not in draft.new_entry_markdown:
                return invalid_proposal("当前草稿里没有这句话，所以没有改草稿，也没有改文件。", text)
            if draft.new_entry_markdown.count(old) != 1:
                return invalid_proposal("这句话在草稿里出现了多次。请写得更具体。文件没有改动。", text)
            updated.new_entry_markdown = draft.new_entry_markdown.replace(old, new, 1)
            updated.summary = f"已按你的话改了草稿：把「{old}」改成「{new}」。还没有保存。"
            return updated
        if draft.action == "replace_text":
            if old in draft.new_text:
                if draft.new_text.count(old) != 1:
                    return invalid_proposal("草稿的新文字里这段出现了多次。文件没有改动。", text)
                updated.new_text = draft.new_text.replace(old, new, 1)
            else:
                updated.new_text = new
            updated.summary = f"已按你的话改了草稿，准备把原文改成「{updated.new_text}」。还没有保存。"
            return updated
        if draft.action == "append_line":
            updated.new_text = new if new.startswith("-") else "- " + new
            updated.summary = "已按你的话改了准备补充的那一句。还没有保存。"
            return updated
    if title_match and draft.action == "add":
        new_title = clean_fragment(title_match.group(1))
        if not new_title:
            return invalid_proposal("没有看清新标题。文件没有改动。", text)
        lines = draft.new_entry_markdown.replace("\r\n", "\n").split("\n")
        match = ENTRY_LINE.match(lines[0].strip()) if lines else None
        if not match:
            return invalid_proposal("草稿标题改不了。文件没有改动。", text)
        lines[0] = f"{match.group(1)} {match.group(2)} {new_title}"
        updated.new_entry_markdown = "\n".join(lines).strip() + "\n"
        updated.entry_id = match.group(2)
        updated.summary = f"已把草稿标题改为「{new_title}」。还没有保存。"
        return updated
    return invalid_proposal(
        "没能按这句话改当前预览。请写成：把「草稿里的原文」改成「新文字」。文件没有改动。",
        text,
    )


def explicit_entries(library: Library, text: str) -> list[Entry]:
    found: list[Entry] = []
    seen: set[int] = set()
    for entry in library.entries:
        hit = False
        if entry.entry_id and re.search(
            rf"(?<![A-Za-z0-9]){re.escape(entry.entry_id)}(?!\d)",
            text,
        ):
            hit = True
        if entry.title and entry.title in text:
            hit = True
        if hit and entry.start not in seen:
            found.append(entry)
            seen.add(entry.start)
    return found


def is_vague(text: str) -> bool:
    return any(word in text for word in VAGUE_WORDS)


def vague_candidates(library: Library, text: str) -> tuple[list[Entry], str]:
    nouns = [word for word in GENERICS if word in text]
    noun = ""
    if nouns:
        noun = nouns[0]
        for word in nouns:
            if re.search(rf"(那个|这个|上次|那次).{{0,6}}{word}", text):
                noun = word
                break
        candidates = [
            entry for entry in library.entries if noun in (entry.title + "\n" + entry.text)
        ]
        return candidates, noun
    return list(library.entries), ""


def choice_proposal(candidates: list[Entry], user_text: str, noun: str) -> Proposal:
    if noun:
        question = f"你说的「{noun}」可能是下面几条里的一条。请选一条。我不会替你选。"
    else:
        question = "我还不能确定你说的是哪一条。请选一条。我不会替你选。"
    unique: list[Entry] = []
    seen: set[int] = set()
    for entry in candidates:
        if entry.start in seen:
            continue
        seen.add(entry.start)
        unique.append(entry)
    return Proposal(
        action="need_choice",
        candidate_ids=[entry.entry_id for entry in unique],
        question=question,
        summary=question,
        sources=[user_text],
        evidence=[user_text],
        pending_text=user_text,
    )


def is_correction(text: str) -> bool:
    return any(word in text for word in ("改成", "改为", "换成", "写错", "不是我做", "不是我负责"))


def is_supplement(text: str) -> bool:
    return any(
        word in text
        for word in ("还负责", "也负责", "另外负责", "我还做", "再补一句", "补充一句", "补充职责")
    )


def is_add_intent(text: str) -> bool:
    return re.search(r"新增|添加一段|添加一条|新的一段|新的一条|记一条|记录一段", text) is not None


def strip_command(text: str) -> str:
    return re.sub(
        r"^(?:请)?(?:帮我)?(?:新增|添加|记录|记)(?:一段|一条)?(?:新的)?(?:经历|项目|实习|活动)?[：:\s]*",
        "",
        text.strip(),
    ).strip()


def clean_fragment(text: str) -> str:
    cleaned = text.strip().strip("「」『』“”\"'")
    cleaned = re.split(r"[。；\n]|这条|这句", cleaned)[0]
    return cleaned.strip("「」『』“”\"' ")


def extract_replace(text: str) -> tuple[str, str] | None:
    patterns = [
        r"把「(.+?)」(?:改成|改为|换成)「(.+?)」",
        r"把『(.+?)』(?:改成|改为|换成)『(.+?)』",
        r"把“(.+?)”(?:改成|改为|换成)“(.+?)”",
        r'把"(.+?)"(?:改成|改为|换成)"(.+?)"',
        r"把(.+?)(?:改成|改为|换成)(.+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        old = clean_fragment(match.group(1))
        new = clean_fragment(match.group(2))
        if old and new:
            return old, new
    return None


def split_clauses(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[，。；、！？\n]+", text) if part.strip()]


def choose_title(clauses: list[str]) -> str:
    def acceptable(clause: str) -> bool:
        if re.match(r"^\d{4}年", clause):
            return False
        if clause.startswith("我"):
            return False
        return 2 <= len(clause) <= 30

    for clause in clauses:
        if acceptable(clause):
            return clause
    for clause in clauses:
        if 2 <= len(clause) <= 30:
            return clause
    return clauses[0][:30]


def removable_pieces(entry: Entry) -> list[str]:
    pieces: list[str] = []
    if entry.title:
        pieces.append(entry.title)
    if entry.entry_id:
        pieces.append(entry.entry_id)
    for line in entry.text.splitlines():
        plain = strip_bullet_local(line)
        if not plain or plain.startswith("#"):
            continue
        if len(plain) >= 4:
            pieces.append(plain)
        for separator in ("：", ":"):
            if separator in plain:
                tail = plain.split(separator, 1)[1].strip()
                if len(tail) >= 4:
                    pieces.append(tail)
    return pieces


def strip_bullet_local(line: str) -> str:
    return re.sub(r"^\s*[-*+]\s*", "", line).strip()


def leftover(user_text: str, entry: Entry) -> str:
    remaining = strip_command(user_text)
    pieces = sorted(set(removable_pieces(entry)), key=len, reverse=True)
    for piece in pieces:
        if len(piece) < 4:
            continue
        remaining = remaining.replace(piece, "")
    remaining = re.sub(r"[\s，。；、！？：:（）()「」『』“”的了是在里和与也有把将]", "", remaining)
    for word in ("已经", "这条", "这句", "成果", "请", "帮我", "新增", "一段", "经历"):
        remaining = remaining.replace(word, "")
    return remaining.strip()


def find_existing(library: Library, user_text: str) -> list[Entry]:
    stripped = strip_command(user_text)
    hits: list[Entry] = []
    for entry in library.entries:
        pieces = [piece for piece in removable_pieces(entry) if len(piece) >= 8 and piece in stripped]
        if not pieces:
            continue
        if len(leftover(stripped, entry)) <= 1:
            hits.append(entry)
    return hits


def best_excerpt(entry: Entry, user_text: str) -> str:
    best = ""
    for line in entry.text.splitlines():
        plain = strip_bullet_local(line)
        if len(plain) < 4:
            continue
        tails = [plain]
        if "：" in plain:
            tails.append(plain.split("：", 1)[1].strip())
        if any(tail and tail in user_text for tail in tails) and len(plain) > len(best):
            best = line.strip()
    if best:
        return best
    return excerpt_of(entry)


def already_proposal(entry: Entry, user_text: str) -> Proposal:
    excerpt = best_excerpt(entry, user_text)
    return Proposal(
        action="already_exists",
        entry_id=entry.entry_id,
        summary=f"这条信息已经在 {entry.entry_id} {entry.title} 里，没有重复写入。",
        match_excerpt=excerpt,
        sources=[user_text],
        evidence=[excerpt] if excerpt else [user_text],
        pending_text=user_text,
    )


def make_correction(library: Library, entry: Entry, text: str) -> Proposal:
    parsed = extract_replace(text)
    if not parsed:
        return invalid_proposal(
            "知道你想改正文，但没看清要把哪一句改成什么。请写成：把「原文」改成「新文字」。文件没有改动。",
            text,
        )
    old, new = parsed
    if old not in entry.text:
        owners = [item for item in library.entries if old in item.text]
        if owners:
            where = "、".join(f"{item.entry_id} {item.title}" for item in owners)
            return invalid_proposal(
                f"这句原文不在「{entry.entry_id} {entry.title}」里，而在「{where}」。文件没有改动。",
                text,
            )
        return invalid_proposal("在这条经历里找不到要替换的原文。文件没有改动。", text)
    if entry.text.count(old) != 1:
        return invalid_proposal(
            f"这段原文在这条里出现了 {entry.text.count(old)} 次。请多写几个字，让它只对应一处。文件没有改动。",
            text,
        )
    return Proposal(
        action="replace_text",
        entry_id=entry.entry_id,
        old_text=old,
        new_text=new,
        summary=f"准备修改 {entry.entry_id} {entry.title}：把「{old}」改成「{new}」。还没有保存。",
        evidence=[old, new],
        sources=[text],
        pending_text=text,
    )


def make_append(entry: Entry, text: str) -> Proposal:
    duty = ""
    for pattern in (
        r"还负责了([^，。；\n]+)",
        r"也负责了([^，。；\n]+)",
        r"还负责([^，。；\n]+)",
        r"也负责([^，。；\n]+)",
        r"负责了([^，。；\n]+)",
    ):
        match = re.search(pattern, text)
        if match:
            duty = clean_fragment(match.group(1))
            break
    if duty:
        if duty in entry.text:
            return already_proposal(entry, text)
        line = duty if duty.startswith("负责") else f"负责{duty}"
        bullet = f"- {line}"
    else:
        bullet = "- " + clean_fragment(text)
    plain = bullet[2:].strip()
    if plain and plain in entry.text:
        return already_proposal(entry, text)
    return Proposal(
        action="append_line",
        entry_id=entry.entry_id,
        new_text=bullet,
        summary=f"准备在 {entry.entry_id} {entry.title} 末尾补一句。还没有保存。",
        evidence=[text],
        sources=[text],
        pending_text=text,
    )


def make_add(library: Library, user_text: str) -> Proposal:
    body = strip_command(user_text)
    clauses = split_clauses(body)
    if not clauses:
        return invalid_proposal("没有听清要新增的内容。请用「新增一段经历：……」再说一次。文件没有改动。", user_text)
    title = choose_title(clauses)
    entry_id = next_entry_id(library)
    bullets = [clause for clause in clauses if clause != title] or list(clauses)
    lines = [f"### {entry_id} {title}", ""]
    lines.extend(f"- {clause}" for clause in bullets)
    markdown = "\n".join(lines).strip() + "\n"
    return Proposal(
        action="add",
        entry_id=entry_id,
        new_entry_markdown=markdown,
        summary=f"准备新增条目 {entry_id} {title}。还没有保存。",
        evidence=clauses,
        sources=[user_text],
        pending_text=user_text,
    )


def proposal_from_model(
    data: dict,
    user_text: str,
    prior_sources: list[str] | None = None,
) -> Proposal:
    sources = list(prior_sources or [])
    sources.append(user_text)
    if not isinstance(data, dict):
        return invalid_proposal("模型没有返回可识别的修改建议。文件没有改动。", user_text, sources)
    action = data.get("action")
    allowed = {"add", "replace_text", "append_line", "already_exists", "need_choice"}
    if action not in allowed:
        return invalid_proposal("模型给出了无法识别的操作，文件没有改动。", user_text, sources)

    def as_text(key: str, limit: int = 20000) -> str:
        value = data.get(key, "")
        if not isinstance(value, str):
            return ""
        return value.strip()[:limit]

    raw_ids = data.get("candidate_ids") or []
    if not isinstance(raw_ids, list):
        raw_ids = []
    candidate_ids = [str(item).strip() for item in raw_ids if str(item).strip()]
    summary = as_text("summary", 500) or "模型给出了一份修改建议。还没有保存。"
    question = as_text("question", 200)
    proposal = Proposal(
        action=action,
        entry_id=as_text("entry_id", 40) or None,
        candidate_ids=candidate_ids,
        question=question,
        old_text=as_text("old_text"),
        new_text=as_text("new_text"),
        new_entry_markdown=data.get("new_entry_markdown")
        if isinstance(data.get("new_entry_markdown"), str)
        else "",
        summary=summary,
        evidence=[user_text],
        sources=sources,
        pending_text=user_text,
        match_excerpt=as_text("excerpt", 500),
    )
    if action == "need_choice" and not proposal.question:
        proposal.question = "这句话可能对应多条经历。请选一条。我不会替你选。"
        proposal.summary = proposal.question
    return proposal


def parse_model_json(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON。")
    data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("模型返回的 JSON 不是对象。")
    return data


def chat_completions_url(base: str) -> str:
    normalized = base.strip().rstrip("/")
    if not (normalized.startswith("https://") or normalized.startswith("http://")):
        raise RuntimeError("接口地址需要以 http:// 或 https:// 开头。")
    if normalized.endswith("/chat/completions"):
        return normalized
    if normalized.endswith("/v1"):
        return normalized + "/chat/completions"
    return normalized + "/v1/chat/completions"


@dataclass
class ProbeResult:
    ok: bool
    message: str


PROBE_PROMPT = "请只回复两个字母 OK。"


def probe_model(settings: ModelSettings, *, client=None) -> ProbeResult:
    """发一句测试话，确认地址、模型名和密钥能用。不发送经历库。"""
    missing = []
    if not settings.api_base_url.strip():
        missing.append("接口地址")
    if not settings.model.strip():
        missing.append("模型名称")
    if not settings.api_key.strip():
        missing.append("API Key")
    if missing:
        return ProbeResult(
            False,
            "还不能测试，请先填写："
            + "、".join(missing)
            + "。密钥框留空时，会用已经保存在本机的密钥。",
        )
    try:
        url = chat_completions_url(settings.api_base_url)
    except RuntimeError as exc:
        return ProbeResult(False, str(exc))
    payload = {
        "model": settings.model.strip(),
        "temperature": 0,
        "messages": [{"role": "user", "content": PROBE_PROMPT}],
    }
    headers = {
        "Authorization": f"Bearer {settings.api_key.strip()}",
        "Content-Type": "application/json",
    }
    own_client = client is None
    if own_client:
        import httpx

        client = httpx.Client(timeout=30.0)
    try:
        try:
            response = client.post(url, json=payload, headers=headers)
        except Exception as exc:
            return ProbeResult(False, "连接模型失败：" + redact(str(exc), settings.api_key))
    finally:
        if own_client:
            client.close()
    if response.status_code >= 400:
        body = redact(response.text[:500], settings.api_key)
        return ProbeResult(False, f"模型接口返回 {response.status_code}：{body}")
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except Exception:
        return ProbeResult(False, "接口有响应，但读不到模型回复。请核对模型名称。")
    if not isinstance(content, str) or not content.strip():
        return ProbeResult(False, "接口有响应，但模型没有返回文字。请核对模型名称。")
    reply = content.strip().replace("\r", "")
    if len(reply) > 120:
        reply = reply[:120] + "…"
    return ProbeResult(
        True,
        "接口可用。\n"
        f"模型：{settings.model.strip()}\n"
        f"请求地址：{url}\n"
        f"模型回复：{reply}\n"
        "这次只发送了一句测试话。经历库留在本机。",
    )


def analyze_with_model(
    library: Library,
    user_text: str,
    *,
    rules: str,
    chosen_entry_id: str | None,
    draft: Proposal | None,
    revising: bool,
    settings: ModelSettings | None,
) -> Proposal:
    if settings is None or not settings.enabled():
        return invalid_proposal("还没有配置模型和密钥。文件没有改动。", user_text)
    prior = list(draft.sources) if draft and revising else []
    draft_note = ""
    if revising and draft:
        draft_note = json.dumps(
            {
                "action": draft.action,
                "entry_id": draft.entry_id,
                "old_text": draft.old_text,
                "new_text": draft.new_text,
                "new_entry_markdown": draft.new_entry_markdown,
            },
            ensure_ascii=False,
        )
    size = len(library.text) + len(rules) + len(user_text) + len(draft_note)
    if size > MAX_MODEL_CHARS:
        return invalid_proposal(
            f"要发送的文字大约 {size} 字，超过 {MAX_MODEL_CHARS} 字，这次没有发送，也没有改文件。请改用手动修改。",
            user_text,
        )
    catalog = "\n".join(f"{item.entry_id} {item.title}" for item in library.entries) or "（还没有带编号的条目）"
    chosen = chosen_entry_id or "（用户还没选定）"
    prompt = (
        f"next_entry_id: {next_entry_id(library)}\n"
        f"用户选定的条目: {chosen}\n"
        f"是否在修改尚未保存的草稿: {'是' if revising else '否'}\n\n"
        f"已有条目:\n{catalog}\n\n"
        f"求职者规则（可能为空）:\n{rules or '（空）'}\n\n"
        f"当前经历库全文:\n{library.text}\n\n"
        f"尚未保存的草稿:\n{draft_note or '（无）'}\n\n"
        f"用户这次说:\n{user_text}\n\n"
        "请只返回 JSON，字段为 action, entry_id, candidate_ids, question, old_text, new_text, "
        "new_entry_markdown, summary, excerpt。不要包含 save 字段。action 只能是 "
        "add、replace_text、append_line、already_exists、need_choice 之一。"
    )
    import httpx

    url = chat_completions_url(settings.api_base_url)
    payload = {
        "model": settings.model.strip(),
        "temperature": 0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    }
    headers = {
        "Authorization": f"Bearer {settings.api_key.strip()}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(timeout=90.0) as client:
            response = client.post(url, json=payload, headers=headers)
    except Exception as exc:
        raise RuntimeError("连接模型失败：" + redact(str(exc), settings.api_key)) from None
    if response.status_code >= 400:
        body = redact(response.text[:2000], settings.api_key)
        raise RuntimeError(f"模型接口返回 {response.status_code}：{body}")
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except Exception as exc:
        raise RuntimeError("模型返回的格式无法读取。文件没有改动。") from exc
    if not isinstance(content, str):
        raise RuntimeError("模型没有返回文字。文件没有改动。")
    try:
        data = parse_model_json(content)
    except Exception as exc:
        raise RuntimeError("没能理解模型的回复。文件没有改动。" + redact(str(exc), settings.api_key)) from None
    return proposal_from_model(data, user_text, prior)
