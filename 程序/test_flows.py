"""用虚构经历库检查六个保存场景。不会改个人材料里的空白原件。"""

from __future__ import annotations

import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "程序"))

import experience_lib
from analyzer import analyze, probe_model, proposal_from_model
from config_store import ModelSettings
from experience_lib import bind_preview, build_preview, load_library, save_confirmed

FIXTURE = ROOT / "测试数据" / "虚构经历库.md"
WATCH = [
    ROOT / "个人材料" / "个人经历库.md",
    ROOT / "个人材料" / "求职投递Agent工作规则.md",
    FIXTURE,
]
ADD_TEXT = "新增一段经历：2025年5月，城市定向赛志愿，我负责签到和路线指引。"
REPLACE_TEXT = "请把「负责海报设计与制作」改成「负责场地布置」。这条在校园读书分享会里。"
CANCEL_TEXT = "请把「协助登记借阅信息」改成「协助整理借阅登记」。这条在社区图书整理志愿活动里。"
DUP_TEXTS = [
    "新增一段经历：到场同学约 40 人，校园读书分享会。",
    "校园读书分享会到场同学约 40 人",
]
AMBIGUOUS_TEXT = "上次那个活动我还负责了物料采购"


def fresh(folder: Path) -> Path:
    dest = folder / "虚构经历库.md"
    dest.write_bytes(FIXTURE.read_bytes())
    return dest


def scenario_add_and_reopen() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = fresh(Path(tmp))
        before = load_library(path)
        original = {item.entry_id: item.text for item in before.entries}
        original_text = before.text
        proposal = analyze(before, ADD_TEXT)
        assert proposal.action == "add", proposal.summary
        bind_preview(path, proposal)
        untouched = path.read_bytes()
        assert untouched == FIXTURE.read_bytes()
        preview = build_preview(load_library(path), proposal)
        assert preview.can_save, preview.summary
        assert path.read_bytes() == untouched
        outcome = save_confirmed(path, proposal)
        assert outcome.saved, outcome.message
        assert outcome.message.startswith("已保存")
        reopened = load_library(path)
        assert outcome.readback == reopened.entry("E-001").text
        entry = reopened.entry("E-001").text
        assert "### E-001 城市定向赛志愿" in entry
        assert "2025年5月" in entry
        assert "签到和路线指引" in entry
        assert "40" not in entry
        assert "成果" not in entry
        assert "海报" not in entry
        assert "周报" not in entry
        for entry_id, text in original.items():
            got = reopened.entry(entry_id).text
            assert got.startswith(text)
            assert got[len(text) :].strip("\r\n") == ""
        assert reopened.text.startswith(original_text)
        assert "\n\n### E-001 城市定向赛志愿" in reopened.text
        assert "https://example.com/reading-club" in reopened.text
        assert "| P-002 | 社区图书整理志愿活动 | 活动 |" in reopened.text
        assert reopened.text.count("成果") == original_text.count("成果")


def scenario_replace_only_target() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = fresh(Path(tmp))
        before = load_library(path)
        proposal = analyze(before, REPLACE_TEXT)
        assert proposal.action == "replace_text", proposal.summary
        assert proposal.entry_id == "P-001"
        assert proposal.old_text == "负责海报设计与制作"
        assert proposal.new_text == "负责场地布置"
        raw_before = path.read_bytes()
        bind_preview(path, proposal)
        preview = build_preview(before, proposal)
        assert preview.can_save, preview.summary
        assert path.read_bytes() == raw_before
        outcome = save_confirmed(path, proposal)
        assert outcome.saved, outcome.message
        after = load_library(path)
        assert after.text == before.text.replace("负责海报设计与制作", "负责场地布置", 1)
        assert "负责海报设计与制作" not in after.text
        assert after.text.count("负责场地布置") == 1
        assert "负责活动流程设计" in after.entry("P-001").text
        assert "https://example.com/reading-club" in after.entry("P-001").text
        assert after.entry("P-002").text == before.entry("P-002").text
        assert after.entry("I-001").text == before.entry("I-001").text
        assert "| P-001 | 校园读书分享会 | 活动 |" in after.text
        assert "https://example.com/community-library" in after.text
        assert "编写周报" in after.text
        assert "负责场地布置" in outcome.readback
        assert outcome.readback == after.entry("P-001").text


def scenario_cancel_keeps_file() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = fresh(Path(tmp))
        before_bytes = path.read_bytes()
        before_mtime = path.stat().st_mtime_ns
        library = load_library(path)
        proposal = analyze(library, CANCEL_TEXT)
        assert proposal.action == "replace_text", proposal
        bind_preview(path, proposal)
        preview = build_preview(library, proposal)
        assert preview.can_save, preview.summary
        assert "协助整理借阅登记" in preview.after
        assert path.read_bytes() == before_bytes
        assert path.stat().st_mtime_ns == before_mtime


def scenario_duplicate_does_not_add() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = fresh(Path(tmp))
        for text in DUP_TEXTS:
            before = path.read_bytes()
            library = load_library(path)
            count = len(library.entries)
            proposal = analyze(library, text)
            assert proposal.action == "already_exists", (text, proposal.action, proposal.summary)
            assert proposal.entry_id == "P-001"
            assert "没有重复" in proposal.summary
            bind_preview(path, proposal)
            outcome = save_confirmed(path, proposal)
            assert not outcome.saved
            assert not outcome.message.startswith("已保存")
            assert path.read_bytes() == before
            assert len(load_library(path).entries) == count


def scenario_ask_when_ambiguous() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = fresh(Path(tmp))
        before = path.read_bytes()
        library = load_library(path)
        proposal = analyze(library, AMBIGUOUS_TEXT)
        assert proposal.action == "need_choice", proposal.summary
        assert proposal.entry_id in (None, "")
        assert "P-001" in proposal.candidate_ids
        assert "P-002" in proposal.candidate_ids
        assert "I-001" not in proposal.candidate_ids
        assert "请选" in proposal.question
        assert "不会" in proposal.question
        assert len(proposal.question) < 80
        preview = build_preview(library, proposal)
        assert not preview.can_save
        assert len(preview.candidates) >= 2
        bind_preview(path, proposal)
        outcome = save_confirmed(path, proposal)
        assert not outcome.saved
        assert not outcome.message.startswith("已保存")
        assert path.read_bytes() == before
        follow = analyze(library, AMBIGUOUS_TEXT, chosen_entry_id="P-001")
        assert follow.action == "append_line", follow.summary
        assert "物料" in follow.new_text
        bind_preview(path, follow)
        follow_preview = build_preview(library, follow)
        assert follow_preview.can_save, follow_preview.summary
        assert path.read_bytes() == before


def scenario_external_edit_not_overwritten() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = fresh(Path(tmp))
        library = load_library(path)
        proposal = analyze(library, REPLACE_TEXT)
        assert proposal.action == "replace_text"
        bind_preview(path, proposal)
        preview = build_preview(library, proposal)
        assert preview.can_save, preview.summary
        raw = path.read_bytes()
        external = raw.replace("编写周报".encode("utf-8"), "编写周报（外部已改）".encode("utf-8"))
        assert external != raw
        path.write_bytes(external)
        outcome = save_confirmed(path, proposal)
        assert not outcome.saved
        assert "重新核对" in outcome.message
        assert "没有写入" in outcome.message
        assert not outcome.message.startswith("已保存")
        assert path.read_bytes() == external
        text = path.read_text(encoding="utf-8")
        assert "负责场地布置" not in text
        assert "外部已改" in text
        assert "负责海报设计与制作" in text


def extra_save_error_is_honest() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = fresh(Path(tmp))
        library = load_library(path)
        proposal = analyze(library, REPLACE_TEXT)
        bind_preview(path, proposal)
        before = path.read_bytes()

        def boom(*_args, **_kwargs):
            raise OSError("磁盘已满（测试）")

        original = experience_lib.atomic_write
        experience_lib.atomic_write = boom
        try:
            outcome = save_confirmed(path, proposal)
        finally:
            experience_lib.atomic_write = original
        assert not outcome.saved
        assert outcome.message.startswith("保存失败")
        assert "磁盘已满（测试）" in outcome.message
        assert not outcome.message.startswith("已保存")
        assert path.read_bytes() == before


def extra_model_json_does_not_write() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = fresh(Path(tmp))
        before = path.read_bytes()
        data = {
            "action": "replace_text",
            "save": True,
            "entry_id": "P-001",
            "old_text": "负责海报设计与制作",
            "new_text": "负责场地布置",
            "summary": "建议替换",
        }
        proposal = proposal_from_model(data, "把「负责海报设计与制作」改成「负责场地布置」")
        assert proposal.action == "replace_text"
        preview = build_preview(load_library(path), proposal)
        assert preview.can_save, preview.summary
        assert path.read_bytes() == before


def extra_reject_invented_number() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = fresh(Path(tmp))
        before = path.read_bytes()
        proposal = experience_lib.Proposal(
            action="add",
            new_entry_markdown="### E-009 城市定向赛志愿\n\n- 到场 300 人\n",
            sources=["新增一段经历：城市定向赛志愿，我负责签到"],
            summary="模型建议",
        )
        bind_preview(path, proposal)
        preview = build_preview(load_library(path), proposal)
        assert not preview.can_save
        assert "300" in preview.summary
        outcome = save_confirmed(path, proposal)
        assert not outcome.saved
        assert not outcome.message.startswith("已保存")
        assert b"300" not in path.read_bytes()
        assert path.read_bytes() == before


def extra_revise_waits_for_confirm() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = fresh(Path(tmp))
        library = load_library(path)
        first = analyze(library, ADD_TEXT)
        bind_preview(path, first)
        before = path.read_bytes()
        revised = analyze(
            library,
            "把「城市定向赛志愿」改成「城市徒步定向志愿」",
            draft=first,
            revising=True,
        )
        assert revised.action == "add", revised.summary
        assert "城市徒步定向志愿" in revised.new_entry_markdown
        assert revised.base_fingerprint == first.base_fingerprint
        assert path.read_bytes() == before
        preview = build_preview(load_library(path), revised)
        assert preview.can_save, preview.summary
        outcome = save_confirmed(path, revised)
        assert outcome.saved, outcome.message
        text = load_library(path).text
        assert "城市徒步定向志愿" in text
        assert "城市定向赛志愿" not in text
        assert path.read_bytes() != before


def extra_blank_template_keeps_preamble() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "空白.md"
        path.write_text(
            "# 个人经历库\n\n一些说明，不要删。\n\n| 列 | 值 |\n| --- | --- |\n| 来源 | [记录](https://example.com/a) |\n",
            encoding="utf-8",
        )
        original = load_library(path).text
        proposal = analyze(load_library(path), "新增一段经历：2024年秋天，校园义卖，我负责收银。")
        assert proposal.action == "add", proposal.summary
        bind_preview(path, proposal)
        outcome = save_confirmed(path, proposal)
        assert outcome.saved, outcome.message
        text = load_library(path).text
        assert text.startswith(original)
        assert "https://example.com/a" in text
        assert "校园义卖" in text
        assert "收银" in text
        assert "成果" not in text


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self) -> dict:
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _FakeClient:
    def __init__(self, response: _FakeResponse | None = None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[tuple] = []

    def post(self, url, json=None, headers=None):
        self.calls.append((url, json, headers))
        if self.error:
            raise self.error
        return self.response


def extra_probe_model() -> None:
    missing = probe_model(ModelSettings(api_base_url="https://example.com/v1", model="", api_key=""))
    assert not missing.ok
    assert "模型名称" in missing.message
    assert "API Key" in missing.message

    secret = "sk-probeSecretValue123"
    ok_client = _FakeClient(_FakeResponse(200, {"choices": [{"message": {"content": "OK"}}]}))
    result = probe_model(
        ModelSettings(api_base_url="https://api.example.com/v1", model="demo-model", api_key=secret),
        client=ok_client,
    )
    assert result.ok, result.message
    assert "接口可用" in result.message
    assert "OK" in result.message
    assert secret not in result.message
    assert "demo-model" in result.message
    url, body, headers = ok_client.calls[0]
    assert url == "https://api.example.com/v1/chat/completions"
    assert body["messages"] == [{"role": "user", "content": "请只回复两个字母 OK。"}]
    assert "经历库" not in str(body)
    assert headers["Authorization"] == "Bearer " + secret

    bad_client = _FakeClient(_FakeResponse(401, text="invalid " + secret))
    bad = probe_model(
        ModelSettings(api_base_url="https://api.example.com/v1", model="demo-model", api_key=secret),
        client=bad_client,
    )
    assert not bad.ok
    assert "401" in bad.message
    assert secret not in bad.message
    assert "***" in bad.message


def extra_pipe_ids_are_entries() -> None:
    text = (
        "# 库\n\n"
        "## 分组\n\n"
        "### E01｜校园读书会\n\n"
        "- 负责签到\n\n"
        "### R02｜问卷整理\n\n"
        "- 编写周报\n\n"
        "## 进行中\n\n"
        "| 编号 | 项目 |\n"
        "| --- | --- |\n"
        "| W01 | 还在准备 |\n"
    )
    library = experience_lib.parse_entries(text)
    assert [item.entry_id for item in library] == ["E01", "R02"]
    assert library[0].title == "校园读书会"
    assert "编写周报" not in library[0].text
    assert "编写周报" in library[1].text
    assert "W01" not in library[1].text
    assert "负责签到" in library[0].text


def extra_parser_boundaries() -> None:
    library = load_library(FIXTURE)
    assert [item.entry_id for item in library.entries] == ["P-001", "P-002", "I-001"]
    assert "图书分类" not in library.entry("P-001").text
    assert "图书分类" in library.entry("P-002").text
    assert "https://example.com/reading-club" in library.entry("P-001").text
    assert "https://example.com/community-library" not in library.entry("P-001").text
    assert "虚构经历" not in library.entry("P-001").text
    assert all("| P-001 |" not in item.text for item in library.entries)
    assert "| P-001 |" in library.text


def main() -> int:
    watched = {path: path.read_bytes() for path in WATCH}
    checks = [
        ("场景① 新增并确认，重新读取仍在", scenario_add_and_reopen),
        ("场景② 只改目标职责", scenario_replace_only_target),
        ("场景③ 预览后取消，文件不变", scenario_cancel_keeps_file),
        ("场景④ 重复事实不新增", scenario_duplicate_does_not_add),
        ("场景⑤ 两个项目都可能匹配时先询问", scenario_ask_when_ambiguous),
        ("场景⑥ 预览期间外部修改不会被覆盖", scenario_external_edit_not_overwritten),
        ("附加 保存失败会写出真实错误", extra_save_error_is_honest),
        ("附加 模型结果不会直接写入", extra_model_json_does_not_write),
        ("附加 拒绝编造数字", extra_reject_invented_number),
        ("附加 继续修改在确认前不写文件", extra_revise_waits_for_confirm),
        ("附加 空白文件新增时保留原有标题和链接", extra_blank_template_keeps_preamble),
        ("附加 条目边界不吞掉表格和链接", extra_parser_boundaries),
        ("附加 测试接口只发一句，并藏住密钥", extra_probe_model),
        ("附加 竖线编号也会被认成经历", extra_pipe_ids_are_entries),
    ]
    failed = 0
    for name, func in checks:
        try:
            func()
        except Exception:
            failed += 1
            print("FAIL " + name)
            traceback.print_exc()
        else:
            print("OK   " + name)
    for path, data in watched.items():
        if path.read_bytes() != data:
            failed += 1
            print("FAIL 原件被改动 " + str(path))
        else:
            print("OK   原件未改 " + path.name)
    print("失败" if failed else "全部通过", failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
