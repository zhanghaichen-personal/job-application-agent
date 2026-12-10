"""读取、校验并局部写入经历库。

模型或界面只能交出一份修改建议。真正写文件的只有 save_confirmed。
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


class LibraryError(Exception):
    pass


class ValidationError(Exception):
    pass


CONFLICT_MESSAGE = (
    "预览期间，这个文件被其他程序改过。请重新核对当前文件。"
    "为避免旧草稿覆盖新内容，这次没有写入。"
)

ENTRY_LINE = re.compile(
    r"^(#{2,6})[ \t]+([A-Za-z]{1,12}-?\d{1,6})(?:[ \t]*[|｜][ \t]*|[ \t]+)(\S.*?)\s*$"
)
ANY_HEADING = re.compile(r"^(#{1,6})[ \t]+\S")
ID_RE = re.compile(r"^[A-Za-z]{1,12}-?\d{1,6}$")


@dataclass
class Entry:
    entry_id: str
    title: str
    level: int
    start: int
    end: int
    text: str


@dataclass
class Library:
    path: Path
    encoding: str
    newline: str
    text: str
    entries: list[Entry]
    fingerprint: str

    def entry(self, entry_id: str) -> Entry:
        found = [item for item in self.entries if item.entry_id == entry_id]
        if not found:
            raise LibraryError(f"找不到条目 {entry_id}")
        if len(found) > 1:
            raise LibraryError(
                f"编号 {entry_id} 在文件里出现了多次，请先改成互不相同的编号。"
            )
        return found[0]


@dataclass
class Proposal:
    action: str
    entry_id: str | None = None
    candidate_ids: list[str] = field(default_factory=list)
    question: str = ""
    old_text: str = ""
    new_text: str = ""
    new_entry_markdown: str = ""
    summary: str = ""
    evidence: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    base_fingerprint: str = ""
    target_path: str = ""
    pending_text: str = ""
    match_excerpt: str = ""


@dataclass
class Preview:
    can_save: bool
    action: str
    summary: str
    before: str = ""
    after: str = ""
    exact: str = ""
    question: str = ""
    candidates: list[tuple[str, str, str]] = field(default_factory=list)


@dataclass
class SaveOutcome:
    saved: bool
    message: str
    readback: str = ""


def fingerprint_of(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_library(path: Path) -> Library:
    path = Path(path)
    if not path.is_file():
        raise LibraryError(f"找不到文件：{path}")
    raw = path.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    if raw.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise LibraryError("文件开头有 BOM，但后面不是合法的 UTF-8。") from exc
    else:
        try:
            text = raw.decode("utf-8")
            encoding = "utf-8"
        except UnicodeDecodeError:
            try:
                text = raw.decode("gb18030")
                encoding = "gb18030"
            except UnicodeDecodeError as exc:
                raise LibraryError(
                    "文件不是 UTF-8 或 GB18030，无法安全读取。请用记事本另存为 UTF-8。"
                ) from exc
    return Library(
        path=path.resolve(),
        encoding=encoding,
        newline=newline,
        text=text,
        entries=parse_entries(text),
        fingerprint=hashlib.sha256(raw).hexdigest(),
    )


def parse_entries(text: str) -> list[Entry]:
    lines = text.splitlines(keepends=True)
    offsets: list[int] = []
    metas: list[tuple[int | None, re.Match[str] | None]] = []
    pos = 0
    for line in lines:
        offsets.append(pos)
        pos += len(line)
        raw = line.rstrip("\r\n")
        any_heading = ANY_HEADING.match(raw)
        entry_heading = ENTRY_LINE.match(raw)
        level = len(any_heading.group(1)) if any_heading else None
        metas.append((level, entry_heading))
    entries: list[Entry] = []
    for index, (level, match) in enumerate(metas):
        if not match:
            continue
        start = offsets[index]
        end = len(text)
        my_level = len(match.group(1))
        for later in range(index + 1, len(metas)):
            other_level = metas[later][0]
            if other_level is not None and other_level <= my_level:
                end = offsets[later]
                break
        entries.append(
            Entry(
                entry_id=match.group(2),
                title=match.group(3).strip(),
                level=my_level,
                start=start,
                end=end,
                text=text[start:end],
            )
        )
    return entries


def next_entry_id(library: Library) -> str:
    used = {item.entry_id for item in library.entries}
    number = 1
    while number <= 9999:
        entry_id = f"E-{number:03d}"
        if entry_id not in used:
            return entry_id
        number += 1
    raise LibraryError("自动编号已经用完。请在标题里自己写一个不重复的编号。")


def excerpt_of(entry: Entry) -> str:
    bits: list[str] = []
    for line in entry.text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        bits.append(stripped)
        if len(bits) >= 2:
            break
    text = "  ".join(bits)
    if len(text) > 60:
        return text[:60] + "…"
    return text


def strip_bullet(line: str) -> str:
    return re.sub(r"^\s*[-*+]\s*", "", line).strip()


def loosen(text: str) -> str:
    collapsed = re.sub(r"\s+", "", text)
    collapsed = collapsed.replace("我还", "").replace("我也", "").replace("我", "")
    collapsed = collapsed.replace("负责了", "负责")
    collapsed = re.sub(r"[，。；、：:（）()「」『』“”\"'\-]", "", collapsed)
    return collapsed


def is_supported_fragment(fragment: str, sources: list[str]) -> bool:
    plain = strip_bullet(fragment)
    plain = re.sub(
        r"^#{2,6}\s+[A-Za-z]{1,12}-?\d{1,6}(?:\s*[|｜]\s*|\s+)",
        "",
        plain,
    ).strip()
    if not plain:
        return True
    blob = "\n".join(sources)
    if plain in blob:
        return True
    loose_plain = loosen(plain)
    loose_blob = loosen(blob)
    if len(loose_plain) >= 4 and loose_plain in loose_blob:
        return True
    return False


def check_supported_text(text: str, sources: list[str]) -> None:
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            continue
        if is_supported_fragment(line, sources):
            continue
        shown = line.strip()
        if len(shown) > 80:
            shown = shown[:80] + "…"
        raise ValidationError(
            "这句找不到依据（只能使用你说过的话，或被替换的那句原文）：" + shown
        )


def digit_tokens(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def check_numbers(text: str, sources: list[str]) -> None:
    allowed: set[str] = set()
    for source in sources:
        allowed |= digit_tokens(source)
    extra = sorted(digit_tokens(text) - allowed, key=lambda item: (len(item), item))
    if extra:
        raise ValidationError("出现了你没有提供过的数字：" + "、".join(extra) + "。")


def fix_new_entry_id(markdown: str, library: Library) -> str:
    text = markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > 20000:
        raise ValidationError("新条目太长，拒绝写入。")
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines or not ENTRY_LINE.match(lines[0].strip()):
        raise ValidationError(
            "新条目必须以「### 编号 标题」开头，例如 ### E-001 标题。不能提交整篇经历库。"
        )
    headings = [line for line in lines if ENTRY_LINE.match(line.strip())]
    if len(headings) != 1:
        raise ValidationError("一次只能新增一条经历，不能重写整份文件。")
    match = ENTRY_LINE.match(lines[0].strip())
    assert match is not None
    entry_id = match.group(2)
    title = match.group(3).strip()
    if not title:
        raise ValidationError("新条目缺少标题。")
    used = {item.entry_id for item in library.entries}
    if (not ID_RE.match(entry_id)) or entry_id in used:
        entry_id = next_entry_id(library)
    level = match.group(1)
    if not 2 <= len(level) <= 4:
        level = "###"
    lines[0] = f"{level} {entry_id} {title}"
    return "\n".join(lines).strip() + "\n"


def validate_proposal(library: Library, proposal: Proposal) -> None:
    ids = [item.entry_id for item in library.entries]
    if len(ids) != len(set(ids)):
        raise ValidationError("文件里有重复编号，程序无法安全修改。请先把编号改成互不相同。")
    sources = [item for item in proposal.sources if isinstance(item, str)]
    if proposal.action == "replace_text":
        if not proposal.entry_id:
            raise ValidationError("没有指定要修改的条目。")
        entry = library.entry(proposal.entry_id)
        if not proposal.old_text or not proposal.new_text:
            raise ValidationError("原文或新文字是空的。")
        if proposal.old_text == proposal.new_text:
            raise ValidationError("修改前后没有差别。")
        if proposal.old_text.strip() == entry.text.strip():
            raise ValidationError("不能一次换掉整条经历。请只写要改的那一小段。")
        if entry.text.count(proposal.old_text) != 1:
            raise ValidationError("要替换的原文在这条经历里不是恰好出现一次。")
        allowed = sources + [proposal.old_text]
        check_supported_text(proposal.new_text, allowed)
        check_numbers(proposal.new_text, allowed)
        return
    if proposal.action == "append_line":
        if not proposal.entry_id:
            raise ValidationError("没有指定要补充的条目。")
        entry = library.entry(proposal.entry_id)
        line = proposal.new_text.strip()
        if not line:
            raise ValidationError("要补充的内容是空的。")
        if line.startswith("#"):
            raise ValidationError("补充的内容不能新起一条标题。")
        plain = strip_bullet(line)
        if plain and plain in entry.text:
            raise ValidationError(
                f"这句话已经在 {entry.entry_id} {entry.title} 里，没有重复写入。"
            )
        check_supported_text(line, sources)
        check_numbers(line, sources)
        return
    if proposal.action == "add":
        if not sources:
            raise ValidationError("没有你提供的原文依据，拒绝新增。")
        fixed = fix_new_entry_id(proposal.new_entry_markdown, library)
        proposal.new_entry_markdown = fixed
        first = fixed.strip().splitlines()[0]
        match = ENTRY_LINE.match(first.strip())
        assert match is not None
        proposal.entry_id = match.group(2)
        title = match.group(3).strip()
        if not is_supported_fragment(title, sources):
            raise ValidationError(f"新标题「{title}」在你的话里找不到依据。")
        body = "\n".join(fixed.splitlines()[1:])
        check_supported_text(body, sources)
        check_numbers(body, sources)
        return
    raise ValidationError("这个操作不能写入文件。")


def apply_replace(text: str, entry: Entry, old: str, new: str) -> str:
    block = text[entry.start : entry.end]
    count = block.count(old)
    if count != 1:
        raise ValidationError("要替换的原文在这条经历里不是恰好出现一次。")
    return text[: entry.start] + block.replace(old, new, 1) + text[entry.end :]


def apply_append(text: str, entry: Entry, line: str, newline: str) -> str:
    cleaned = line.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if newline != "\n":
        cleaned = cleaned.replace("\n", newline)
    block = text[entry.start : entry.end]
    core = block.rstrip("\r\n")
    trailing = block[len(core) :]
    if trailing == "":
        trailing = newline
    new_block = core + newline + cleaned + trailing
    return text[: entry.start] + new_block + text[entry.end :]


def apply_add(text: str, library: Library, markdown: str) -> str:
    chunk = markdown.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    newline = library.newline
    if newline != "\n":
        chunk = chunk.replace("\n", newline)
    if not chunk.endswith(newline):
        chunk += newline
    insert_at = library.entries[-1].end if library.entries else len(text)
    prefix = ""
    if insert_at > 0:
        tail = text[:insert_at]
        already_blank = tail.endswith("\n\n") or tail.endswith("\r\n\r\n")
        if not already_blank:
            # 只补一个换行，让新标题单独成段。不改上一条里的任何文字。
            prefix = newline
    return text[:insert_at] + prefix + chunk + text[insert_at:]


def added_only_newlines(old: str, new: str) -> bool:
    return new.startswith(old) and new[len(old) :].strip("\r\n") == ""


def outside_text(text: str, entries: list[Entry]) -> str:
    parts: list[str] = []
    pos = 0
    for entry in entries:
        parts.append(text[pos : entry.start])
        pos = entry.end
    parts.append(text[pos:])
    return "".join(parts)


def assert_structure(library: Library, new_text: str, proposal: Proposal) -> None:
    new_entries = parse_entries(new_text)
    new_ids = [item.entry_id for item in new_entries]
    if len(new_ids) != len(set(new_ids)):
        raise ValidationError("改完后出现了重复编号。没有保存。")
    old_map = {item.entry_id: item.text for item in library.entries}
    new_map = {item.entry_id: item.text for item in new_entries}
    old_outside = outside_text(library.text, library.entries)
    new_outside = outside_text(new_text, new_entries)
    outside_same = old_outside == new_outside
    if proposal.action == "add":
        outside_same = outside_same or added_only_newlines(old_outside, new_outside)
    if not outside_same:
        raise ValidationError("文件里条目以外的内容发生了变化。没有保存。")
    if proposal.action in {"replace_text", "append_line"}:
        if set(old_map) != set(new_map):
            raise ValidationError("这次修改影响到了其他条目的编号。没有保存。")
        for entry_id, old in old_map.items():
            if entry_id != proposal.entry_id and old != new_map[entry_id]:
                raise ValidationError("这次修改碰到了其他条目。没有保存。")
        return
    if proposal.action == "add":
        for entry_id, old in old_map.items():
            updated = new_map.get(entry_id)
            if updated is None or not added_only_newlines(old, updated):
                raise ValidationError("新增时动到了已有条目。没有保存。")
        if not proposal.entry_id or proposal.entry_id not in new_map:
            raise ValidationError("新增的条目没有写进去。没有保存。")
        return
    raise ValidationError("这个操作不能写入文件。")


def apply_to_text(library: Library, proposal: Proposal) -> str:
    validate_proposal(library, proposal)
    if proposal.action == "replace_text":
        new_text = apply_replace(
            library.text,
            library.entry(proposal.entry_id or ""),
            proposal.old_text,
            proposal.new_text,
        )
    elif proposal.action == "append_line":
        new_text = apply_append(
            library.text,
            library.entry(proposal.entry_id or ""),
            proposal.new_text,
            library.newline,
        )
    elif proposal.action == "add":
        new_text = apply_add(library.text, library, proposal.new_entry_markdown)
    else:
        raise ValidationError("这个操作不能写入文件。")
    assert_structure(library, new_text, proposal)
    return new_text


def _entry_text(text: str, entry_id: str) -> str:
    for entry in parse_entries(text):
        if entry.entry_id == entry_id:
            return entry.text
    raise ValidationError("改完之后没有找到这条经历。")


def build_preview(library: Library, proposal: Proposal) -> Preview:
    action = proposal.action
    if action == "need_choice":
        views: list[tuple[str, str, str]] = []
        for entry_id in proposal.candidate_ids:
            matches = [item for item in library.entries if item.entry_id == entry_id]
            if len(matches) != 1:
                continue
            entry = matches[0]
            views.append((entry.entry_id, entry.title, excerpt_of(entry)))
        if len(views) < 2:
            return Preview(
                False,
                action,
                "候选条目对不上当前文件，或不足两条。文件没有改动。请换种说法。",
                question=proposal.question,
            )
        return Preview(
            False,
            action,
            proposal.summary or proposal.question,
            question=proposal.question,
            candidates=views,
        )
    if action == "already_exists":
        try:
            entry = library.entry(proposal.entry_id or "")
        except LibraryError as exc:
            return Preview(False, action, str(exc))
        excerpt = proposal.match_excerpt or excerpt_of(entry)
        return Preview(False, action, proposal.summary, before=excerpt)
    if action not in {"add", "replace_text", "append_line"}:
        return Preview(False, "invalid", proposal.summary or "无法生成预览。文件没有改动。")
    try:
        new_text = apply_to_text(library, proposal)
        exact = _entry_text(new_text, proposal.entry_id or "")
    except (ValidationError, LibraryError) as exc:
        return Preview(
            False,
            action,
            str(exc),
            before=proposal.old_text,
            after=proposal.new_text or proposal.new_entry_markdown,
        )
    if action == "add":
        return Preview(
            True,
            action,
            proposal.summary,
            after=proposal.new_entry_markdown,
            exact=exact,
        )
    if action == "append_line":
        return Preview(
            True,
            action,
            proposal.summary,
            after=proposal.new_text,
            exact=exact,
        )
    return Preview(
        True,
        action,
        proposal.summary,
        before=proposal.old_text,
        after=proposal.new_text,
        exact=exact,
    )


def bind_preview(path: Path, proposal: Proposal) -> Proposal:
    library = load_library(path)
    proposal.base_fingerprint = library.fingerprint
    proposal.target_path = str(library.path.resolve())
    return proposal


def stale_reason(path: Path, proposal: Proposal) -> str | None:
    if not proposal.target_path:
        return "还没有绑定要保存的文件，没有写入。"
    if not proposal.base_fingerprint:
        return "还没有可保存的预览，没有写入。"
    if not Path(path).is_file():
        return "保存失败：找不到文件，可能已被移动或删除。没有写入。"
    if Path(path).resolve() != Path(proposal.target_path).resolve():
        return "预览对应的文件和当前文件不是同一个，没有写入。"
    current = fingerprint_of(path)
    if current != proposal.base_fingerprint:
        return CONFLICT_MESSAGE
    return None


def encode_text(text: str, encoding: str) -> bytes:
    if encoding == "utf-8-sig":
        return text.encode("utf-8-sig")
    return text.encode(encoding)


def atomic_write(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".esave-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def readback_snippet(library: Library, proposal: Proposal) -> str:
    entry_id = proposal.entry_id or ""
    if proposal.action == "add" and proposal.new_entry_markdown.strip():
        first = proposal.new_entry_markdown.strip().splitlines()[0]
        match = ENTRY_LINE.match(first.strip())
        if match:
            entry_id = match.group(2)
    try:
        return library.entry(entry_id).text
    except LibraryError:
        return ""


def save_confirmed(path: Path, proposal: Proposal) -> SaveOutcome:
    from config_store import redact

    path = Path(path)
    try:
        if proposal.action in {"need_choice", "already_exists", "invalid"}:
            return SaveOutcome(False, "这次不能保存。" + (proposal.summary or "没有要写入的修改。"))
        problem = stale_reason(path, proposal)
        if problem:
            return SaveOutcome(False, problem)
        library = load_library(path)
        new_text = apply_to_text(library, proposal)
        if new_text == library.text:
            return SaveOutcome(False, "修改前后没有差别，没有保存。")
        data = encode_text(new_text, library.encoding)
        atomic_write(path, data)
        raw = path.read_bytes()
        if raw != data:
            return SaveOutcome(False, "保存失败：写入后读回的字节和预期不一致。请打开文件核对。")
        library_after = load_library(path)
        snippet = readback_snippet(library_after, proposal)
        if not snippet:
            return SaveOutcome(
                False,
                "保存失败：重新读取后没有找到刚写入的条目。请打开文件核对。",
            )
        return SaveOutcome(
            True,
            "已保存。下面这段是从文件里重新读出来的，不是草稿。",
            snippet,
        )
    except ValidationError as exc:
        return SaveOutcome(False, "没有保存：" + str(exc))
    except Exception as exc:
        return SaveOutcome(False, "保存失败：" + redact(str(exc)))
