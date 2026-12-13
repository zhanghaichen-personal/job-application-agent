"""公司库、跨来源去重、手动公司和同步。不访问网络。"""

from __future__ import annotations

import sys
import tempfile
import traceback
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "程序"))

from company_library import Company, dump_companies, find_company, load_companies, merge_company
from company_sync import CATALOG_PATH, Conflict, MemoryGithub, sync_catalog
from config_store import ModelSettings, save_model_settings
from iguopin_source import SourceReport
from job_match import JobPosting, arrange_with, evaluate, requirements_terms
from job_requirements import blank_requirements
from search_flow import merge_duplicates, run_search

NOW = datetime(2026, 12, 10, 12, 0, 0)


def _job(**kwargs) -> JobPosting:
    base = dict(
        source="快手",
        source_job_id="ks-1",
        title="AI产品实习生",
        company="快手",
        location="北京",
        url="https://campus.kuaishou.cn/#/campus/job-info/1",
        published_at=NOW - timedelta(days=2),
        updated_at=NOW - timedelta(days=1),
        description="负责 AI 产品方案，工作地点北京。每周到岗 4 天。" * 2,
        description_complete=True,
        employment="实习",
        verification="官网",
    )
    base.update(kwargs)
    return JobPosting(**base)


def _requirements():
    doc = blank_requirements()
    doc.values["方向"] = "AI产品"
    doc.levels["方向"] = "必须满足"
    doc.values["城市"] = "北京"
    doc.levels["城市"] = "必须满足"
    doc.values["用工类型"] = "实习"
    doc.levels["用工类型"] = "必须满足"
    return doc


def _empty_iguopin(_mode, _keywords, post=None, pause=0):
    return [], SourceReport("国聘", True, "国聘已打开。没有返回岗位。", 0, "empty")


def scenario_manual_company_needs_no_code() -> None:
    extra = Company(name="新小公司", careers_url="https://example.com/jobs", access="手动")
    report, _arranged = run_search(
        _requirements(),
        mode="match",
        window="不限",
        now=NOW,
        experiences=[],
        catalog=[extra],
        official={},
        platforms=(),
        post=lambda *_args, **_kwargs: {"code": 200, "data": {"list": []}},
    )
    assert any("新小公司 需手动" in item.message for item in report.sources)
    assert all(item.name != "快手" for item in report.sources)


def scenario_cross_source_keeps_official() -> None:
    def kuaishou(_mode, _keywords, employment=""):
        return [_job()], SourceReport("快手", True, "快手已打开。读到 1 条，留下 1 条。", 1, "checked")

    def boss(_keywords):
        found = _job(
            source="BOSS直聘",
            source_job_id="boss-9",
            url="https://www.zhipin.com/job_detail/boss-9",
            verification="仅平台来源",
            published_at=None,
        )
        return [found], SourceReport("BOSS直聘", True, "BOSS直聘已打开，读到 1 条。", 1, "checked")

    report, arranged = run_search(
        _requirements(),
        mode="match",
        window="不限",
        now=NOW,
        experiences=[],
        catalog=[Company(name="快手", access="已接入", adapter="kuaishou")],
        official={"kuaishou": kuaishou},
        platforms=(boss,),
        post=lambda *_args, **_kwargs: {"code": 200, "data": {"list": []}},
    )
    shown = arranged.primary + arranged.unknown_time
    assert len(shown) == 1
    assert shown[0].job.verification == "官网"
    assert "campus.kuaishou.cn" in shown[0].job.url
    assert "BOSS直聘" in shown[0].job.also_sources
    assert any(item.status == "checked" and item.name == "快手" for item in report.sources)


def scenario_unknown_date_and_failed_source() -> None:
    def meituan(_mode, _keywords, employment=""):
        return [
            _job(
                source="美团",
                source_job_id="mt-1",
                company="美团",
                url="https://zhaopin.meituan.com/web/position/detail?jobUnionId=mt-1",
                published_at=None,
                updated_at=NOW - timedelta(hours=2),
            )
        ], SourceReport("美团", True, "美团已打开。读到 1 条，留下 1 条。", 1, "checked")

    def broken(_mode, _keywords, employment=""):
        return [], SourceReport("腾讯", False, "腾讯查询失败：超时", 0, "failed")

    _report, arranged = run_search(
        _requirements(),
        mode="time",
        window="24小时",
        now=NOW,
        experiences=[],
        catalog=[
            Company(name="美团", access="已接入", adapter="meituan"),
            Company(name="腾讯", access="已接入", adapter="tencent"),
        ],
        official={"meituan": meituan, "tencent": broken},
        platforms=(),
        post=lambda *_args, **_kwargs: {"code": 200, "data": {"list": []}},
    )
    assert any("查询失败" in item.message for item in _report.sources)
    assert any(item.status == "failed" for item in _report.sources)
    assert "mt-1" not in [item.job.source_job_id for item in arranged.primary]
    assert "mt-1" in [item.job.source_job_id for item in arranged.unknown_time]


def scenario_sorts_still_differ() -> None:
    requirements = _requirements()
    jobs = [
        _job(source_job_id="old", published_at=NOW - timedelta(days=40), description="负责 AI 产品方案，地点北京。" * 3),
        _job(
            source_job_id="new",
            title="产品实习生",
            published_at=NOW - timedelta(days=1),
            description="协助产品需求整理，地点北京。" * 3,
        ),
    ]
    views = [evaluate(job, requirements, []) for job in jobs]
    matched = arrange_with(views, requirements, "match", "不限", NOW)
    timed = arrange_with(views, requirements, "time", "不限", NOW)
    assert [item.job.source_job_id for item in matched.primary] != [item.job.source_job_id for item in timed.primary]


def scenario_boss_company_saved_once() -> None:
    def boss(_keywords):
        found = _job(
            source="BOSS直聘",
            source_job_id="boss-small",
            company="小山公司",
            title="活动实习生",
            location="北京",
            url="https://www.zhipin.com/job_detail/boss-small",
            verification="仅平台来源",
            description="协助活动执行，地点北京。",
            description_complete=True,
            published_at=NOW - timedelta(days=1),
        )
        return [found, found], SourceReport("BOSS直聘", True, "BOSS直聘已打开，读到 2 条。", 2, "checked")

    store = MemoryGithub()
    report, arranged = run_search(
        _requirements(),
        mode="time",
        window="不限",
        now=NOW,
        experiences=[],
        catalog=[],
        official={},
        platforms=(boss,),
        post=lambda *_args, **_kwargs: {"code": 200, "data": {"list": []}},
        do_sync=True,
        github=store,
    )
    shown = [item.job for item in arranged.primary + arranged.unknown_time]
    assert any(job.company == "小山公司" for job in shown)
    pending = store.prs[-1]
    assert pending.count("小山公司") == 1
    main = store.files.get(CATALOG_PATH)
    assert main is None or "小山公司" not in main[1]
    assert any("待审" in item.message or "待核" in report.message for item in report.sources) or "待审" in report.message


def scenario_two_people_one_row() -> None:
    company = Company(name="共享公司", careers_url="https://example.com/jobs", access="已接入", adapter="", verified_note="2026-12-10")
    store = MemoryGithub()
    first, first_result = sync_catalog([company], store, now=NOW)
    assert first_result.wrote
    assert find_company(first, "共享公司")
    second, _second_result = sync_catalog([company], store, now=NOW)
    text = store.files[CATALOG_PATH][1]
    assert text.count("共享公司") == 1
    assert len([row for row in second if row.name == "共享公司"]) == 1
    again, again_result = sync_catalog([], store, now=NOW)
    assert find_company(again, "共享公司")
    assert not again_result.wrote


def scenario_conflict_merges_to_one() -> None:
    company = Company(name="同时发现", website="https://example.com", access="手动", verified_note="甲")

    class Race(MemoryGithub):
        def __init__(self) -> None:
            super().__init__()
            self.files[CATALOG_PATH] = ("1", dump_companies([]))
            self.reads = 0

        def read(self, path: str):
            self.reads += 1
            if self.reads == 1:
                return "1", dump_companies([])
            return super().read(path)

        def write(self, path: str, text: str, sha: str, message: str) -> str:
            if sha == "1":
                other = Company(name="同时发现", careers_url="https://jobs.example.com", access="手动", verified_note="乙")
                self.files[path] = ("2", dump_companies([other]))
                raise Conflict()
            return super().write(path, text, sha, message)

    store = Race()
    rows, result = sync_catalog([company], store, now=NOW)
    assert result.wrote
    saved = load_companies_text(store.files[CATALOG_PATH][1])
    found = [row for row in saved if row.name == "同时发现"]
    assert len(found) == 1
    assert found[0].website == "https://example.com" or found[0].careers_url == "https://jobs.example.com"
    assert find_company(rows, "同时发现")


def scenario_settings_keep_token_slot() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "本地配置.json"
        path.write_text('{"github_token":"secret-token","model":"old"}\n', encoding="utf-8")
        save_model_settings(path, ModelSettings(model="new-model", api_key=""))
        text = path.read_text(encoding="utf-8")
        assert "secret-token" in text
        assert "new-model" in text


def scenario_duplicate_helper() -> None:
    merged = merge_duplicates(
        [
            _job(),
            _job(source="国聘", source_job_id="gp", url="https://www.iguopin.com/job/detail?id=gp", verification=""),
        ]
    )
    assert len(merged) == 1
    assert merged[0].verification == "官网"
    assert "国聘" in merged[0].also_sources


def load_companies_text(text: str):
    path = ROOT / "本地数据" / "测试公司库.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    try:
        return load_companies(path)
    finally:
        path.unlink(missing_ok=True)


def scenario_table_company_sorts_first() -> None:
    requirements = _requirements()
    outside = _job(company="表外公司", source_job_id="out", published_at=NOW, title="产品实习生")
    inside = _job(
        company="快手",
        source_job_id="in",
        published_at=NOW - timedelta(days=30),
        title="产品实习生",
    )
    views = [evaluate(job, requirements, []) for job in (outside, inside)]
    arranged = arrange_with(views, requirements, "time", "不限", NOW, {"快手"})
    assert [item.job.source_job_id for item in arranged.primary][0] == "in"


def scenario_broad_sentence_becomes_preview() -> None:
    from requirement_options import chat_reply

    sentence = "我想找1000人以上的游戏公司，位置不限，最好是一线城市"
    reply, updates = chat_reply(sentence, blank_requirements())
    assert updates["人数下限"] == ("1000", "必须满足")
    assert updates["公司业务"] == ("游戏", "必须满足")
    assert updates["城市"] == ("不限", "不限")
    assert updates["其他"] == ("一线城市优先", "优先考虑")
    assert "方向" not in updates
    assert "岗位方向没指定" in reply
    shanghai = _job(company="表外游戏", location="上海", title="销售实习", description="游戏公司销售实习，地点上海。", description_complete=True)
    chengdu = _job(
        company="表外游戏",
        source_job_id="chengdu",
        location="成都",
        title="销售实习",
        description="游戏公司销售实习，地点成都。",
        description_complete=True,
        headcount=None,
    )
    doc = blank_requirements()
    for key, pair in updates.items():
        doc.values[key] = pair[0]
        doc.levels[key] = pair[1]
    views = [evaluate(job, doc, []) for job in (shanghai, chengdu)]
    arranged = arrange_with(views, doc, "match", "不限", NOW)
    shown = [item.job.source_job_id for item in arranged.primary]
    assert "chengdu" in shown
    assert any("一线" in point for point in arranged.primary[0].points if arranged.primary[0].job.location == "上海" or True)


def scenario_shixiseng_detail_reads_duties() -> None:
    from platform_sources import _fill_shixiseng_details

    job = _job(
        source="实习僧",
        source_job_id="inn_d20rxg3ukixu",
        company="庄重读书会",
        title="销售实习",
        url="https://www.shixiseng.com/intern/inn_d20rxg3ukixu",
        description="",
        description_complete=False,
        location="",
    )
    page = (
        '<div class="job_detail"># 上海闵行｜销售实习 '
        "工作内容：电话邀请学员。岗位要求：在校大学生。"
        "薪资：月薪4000元（周二至周日，周一固定休息）</div>"
    )

    def get(url):
        assert "inn_d20rxg3ukixu" in url
        return 200, page

    _fill_shixiseng_details([job], get)
    assert job.description_complete
    assert "电话邀请" in job.description
    assert "在校大学生" in job.description
    assert job.location == "上海"
    assert job.employer_days == "每周6天"


def scenario_same_sentence_on_both_inputs() -> None:
    from requirement_dialog import interpret
    from requirement_options import chat_reply

    sentence = "我想找1000人以上的游戏公司，位置不限，最好是一线城市"
    _reply, updates = chat_reply(sentence, blank_requirements())
    applied = interpret(sentence, blank_requirements()).apply(blank_requirements(), sentence)
    for key in ("人数下限", "公司业务", "城市", "其他"):
        assert applied.get(key)[0] == updates[key][0]
        assert applied.get(key)[1] == updates[key][1]
    assert applied.get("方向")[0] == "未说明"
    reply, more = chat_reply("我想每周只能去3天，成都也可以", blank_requirements())
    assert more["每周天数"][0] == "3"
    assert more["城市"][0] == "成都"
    assert "还没看出" not in reply
    internet = interpret("我想找互联网公司，城市不限", blank_requirements())
    assert internet.updates["公司业务"] == ("互联网", "必须满足")
    assert internet.updates["城市"] == ("不限", "不限")
    assert "方向" not in internet.updates


def scenario_catalog_business_lists_unread_companies() -> None:
    rows = load_companies(ROOT / "data" / "companies.csv")
    doc = blank_requirements()
    doc.values["公司业务"] = "游戏"
    doc.levels["公司业务"] = "必须满足"
    doc.values["人数下限"] = "1000"
    doc.levels["人数下限"] = "必须满足"

    def source(_keywords):
        studio = _job(
            company="点点互动",
            source_job_id="studio",
            title="发行实习",
            description="协助发行排期。地点北京。",
            description_complete=True,
            industry="",
        )
        video = _job(
            company="快手",
            source_job_id="video",
            title="产品实习生",
            description="负责短视频产品。地点北京。",
            description_complete=True,
            industry="",
        )
        return [studio, video], SourceReport("测试平台", True, "读到 2 条。", 2, "checked")

    report, arranged = run_search(
        doc,
        mode="match",
        window="不限",
        now=NOW,
        experiences=[],
        catalog=rows,
        official={},
        platforms=(source,),
        post=lambda *_args, **_kwargs: {"code": 200, "data": {"list": []}},
        do_sync=False,
    )
    shown = [item.job.company for item in arranged.primary]
    hidden = [item.job.company for item in arranged.hidden]
    assert "点点互动" in shown
    assert "快手" in hidden
    assert "海乐美" in report.catalog_gap
    assert "柠檬微趣" in report.catalog_gap
    assert "快手" not in report.catalog_gap
    assert "点点互动" not in report.catalog_gap
    studio = next(item for item in arranged.primary if item.job.company == "点点互动")
    assert any("公司人数" in item for item in studio.pending)


def scenario_platform_id_and_later_detail() -> None:
    from platform_sources import _fill_shixiseng_details, _platform_job

    job = _platform_job(
        "实习僧",
        "https://www.shixiseng.com/intern/inn_d20rxg3ukixu?pcm=pc_SearchList",
        "销售实习",
        "庄重读书会",
    )
    assert job.source_job_id == "inn_d20rxg3ukixu"
    assert "?" not in job.url
    jobs = [
        _job(
            source="实习僧",
            source_job_id=f"inn_{index}",
            url=f"https://www.shixiseng.com/intern/inn_{index}",
            description="",
            description_complete=False,
        )
        for index in range(9)
    ]

    def get(_url):
        return 200, (
            '<div class="job_detail">工作内容：电话邀请学员报名试听课，并完成登记。'
            "岗位要求：在校大学生优先，沟通清楚，可以接受一周到岗六天。</div>"
        )

    _fill_shixiseng_details(jobs, get)
    assert jobs[8].description_complete
    assert "电话邀请" in jobs[8].description
    assert "在校大学生" in jobs[8].description


def scenario_planner_role_is_direction() -> None:
    from requirement_options import chat_reply

    sentence = "我要去游戏公司做策划"
    reply, updates = chat_reply(sentence, blank_requirements())
    assert updates["公司业务"] == ("游戏", "必须满足")
    assert updates["方向"][0] == "策划"
    assert "岗位方向没指定" not in reply


def scenario_model_preview_keeps_model_fields() -> None:
    from config_store import ModelSettings
    from requirement_model import resolve_utterance

    settings = ModelSettings(api_base_url="https://api.example.com/v1", model="demo", api_key="sk-secret-token-value")

    class _Response:
        def __init__(self, content: str, status: int = 200) -> None:
            self.status_code = status
            self.text = content
            self._content = content

        def json(self) -> dict:
            return {"choices": [{"message": {"content": self._content}}]}

    class _Client:
        def __init__(self, content: str) -> None:
            self.content = content
            self.calls = []

        def post(self, url, json=None, headers=None):
            self.calls.append({"url": url, "json": json, "headers": headers})
            return _Response(self.content)

    sentence = "一周最多四天"
    cap = _Client('{"updates":[{"key":"每周天数","value":"最多四天","level":"必须满足"}],"question":""}')
    reply, updates, _question = resolve_utterance(sentence, blank_requirements(), settings, client=cap)
    assert updates == {"每周天数": ("最多四天", "必须满足")}
    assert "模型按这句整理" in reply
    assert "本机规则" not in reply

    sentence = "我要去游戏公司做策划"
    only_business = _Client('{"updates":[{"key":"公司业务","value":"游戏","level":"必须满足"}],"question":""}')
    reply, updates, _question = resolve_utterance(sentence, blank_requirements(), settings, client=only_business)
    assert updates == {"公司业务": ("游戏", "必须满足")}
    assert "方向" not in updates
    assert "岗位方向没指定" not in reply
    sent = only_business.calls[0]
    assert sent["json"]["messages"][1]["content"] == sentence
    assert "做策划" in sent["json"]["messages"][0]["content"]
    assert "sk-secret-token-value" not in reply

    class _Broken:
        def post(self, url, json=None, headers=None):
            raise RuntimeError("连接失败 sk-secret-token-value")

    failed, fallback, _question = resolve_utterance(sentence, blank_requirements(), settings, client=_Broken())
    assert fallback == {}
    assert "没有解析成" in failed
    assert "预览不改" in failed
    assert "本机规则" not in failed
    assert "岗位方向没指定" not in failed
    assert "sk-secret-token-value" not in failed


def scenario_search_respects_role_city_and_day_cap() -> None:
    requirements = blank_requirements()
    requirements.values["方向"] = "策划"
    requirements.levels["方向"] = "优先考虑"
    requirements.values["公司业务"] = "游戏"
    requirements.levels["公司业务"] = "必须满足"
    requirements.values["城市"] = "北京"
    requirements.levels["城市"] = "必须满足"
    requirements.values["每周天数"] = "最多四天"
    requirements.levels["每周天数"] = "必须满足"
    requirements.values["其他"] = "日薪至少300"
    requirements.levels["其他"] = "必须满足"
    plan = _job(
        source_job_id="plan",
        title="游戏策划实习生",
        location="北京",
        industry="游戏",
        description="游戏公司游戏策划。每周3天。日薪300。",
    )
    ops = _job(
        source_job_id="ops",
        title="游戏运营",
        location="北京",
        industry="游戏",
        description="游戏公司游戏运营。每周3天。日薪300。",
    )
    remote = _job(
        source_job_id="remote",
        title="游戏策划实习生",
        location="远程",
        industry="游戏",
        description="远程游戏策划。每周3天。日薪300。",
    )
    five = _job(
        source_job_id="five",
        title="游戏策划实习生",
        location="北京",
        industry="游戏",
        description="游戏策划。每周5天。日薪300。",
    )
    unpaid = _job(
        source_job_id="unpaid",
        title="游戏策划实习生",
        location="北京",
        industry="游戏",
        description="游戏策划。每周3天。无薪实习。",
    )
    views = [evaluate(job, requirements, []) for job in (plan, ops, remote, five, unpaid)]
    arranged = arrange_with(views, requirements, "match", "不限", NOW)
    shown = [item.job.source_job_id for item in arranged.primary]
    hidden = [item.job.source_job_id for item in arranged.hidden]
    assert shown == ["plan"]
    assert "ops" not in shown
    assert "remote" in hidden
    assert "five" in hidden
    assert "unpaid" in hidden


def scenario_chat_asks_instead_of_inventing_dachang() -> None:
    from requirement_options import chat_reply

    reply, updates = chat_reply("我想去大厂", blank_requirements())
    assert not updates
    assert "只看公司表" in reply
    reply, updates = chat_reply("北京的产品实习", blank_requirements())
    assert updates["城市"][0] == "北京"
    assert updates["方向"][0] == "产品"
    assert updates["用工类型"][0] == "实习"


def scenario_dachang_is_not_a_search_term() -> None:
    from requirement_dialog import interpret

    doc = interpret("我想找大厂的产品实习", blank_requirements()).apply(blank_requirements(), "我想找大厂的产品实习")
    assert doc.get("公司规模")[0] == "未说明"
    assert "大厂" not in (doc.get("方向")[0] or "")
    terms = requirements_terms(doc)
    assert "大厂" not in terms
    assert any("产品" in term for term in terms)
    only_size = blank_requirements()
    only_size.values["方向"] = "大厂"
    only_size.values["用工类型"] = "实习"
    assert requirements_terms(only_size) == ["实习"]


def scenario_verified_company_appended_once() -> None:
    def source(_keywords):
        job = _job(
            source="官网核验",
            source_job_id="netease-1",
            company="网易",
            title="产品实习生",
            location="北京",
            url="https://hr.163.com/",
            verification="官网",
            description="负责产品实习，地点北京。",
        )
        return [job], SourceReport("官网核验", True, "已核验 1 条。", 1, "checked")

    store = MemoryGithub()
    common = dict(
        mode="match",
        window="不限",
        now=NOW,
        experiences=[],
        official={},
        platforms=(source,),
        post=lambda *_args, **_kwargs: {"code": 200, "data": {"list": []}},
        do_sync=True,
        github=store,
        url_check=lambda url: url == "https://hr.163.com/",
    )
    _report, arranged = run_search(_requirements(), catalog=[], **common)
    assert any(item.job.company == "网易" for item in arranged.primary + arranged.unknown_time)
    text = store.files[CATALOG_PATH][1]
    assert text.count("\n网易,") == 1
    result, _again = run_search(_requirements(), catalog=load_companies_text(text), **common)
    assert store.files[CATALOG_PATH][1].count("\n网易,") == 1
    assert result.sync is not None and not result.sync.wrote


def scenario_beijing_intern_hides_social_post() -> None:
    from job_match import evaluate

    requirements = _requirements()
    social = _job(
        source="腾讯",
        source_job_id="tx-social",
        company="腾讯",
        title="微信小店-产品策划-c端产品方向",
        location="广州",
        url="https://careers.tencent.com/jobdesc.html?postId=2064576214982639616",
        description="负责产品规划。\n1年以上",
        employment="社招",
        verification="官网",
        published_at=None,
    )
    intern = _job(
        source="快手",
        source_job_id="11301",
        title="【留用实习】策略产品经理-商业化方向",
        location="北京",
        published_at=None,
        updated_at=datetime(2026, 10, 27, 14, 30, 34),
    )
    views = [evaluate(job, requirements, []) for job in (social, intern)]
    timed = arrange_with(views, requirements, "time", "不限", NOW)
    hidden = [item.job.source_job_id for item in timed.hidden]
    unknown = [item.job.source_job_id for item in timed.unknown_time]
    primary = [item.job.source_job_id for item in timed.primary]
    assert "tx-social" in hidden
    assert "tx-social" not in primary
    assert "tx-social" not in unknown
    assert "11301" in unknown
    assert "11301" not in primary


def scenario_catalog_file_roundtrip() -> None:
    rows = load_companies(ROOT / "data" / "companies.csv")
    assert find_company(rows, "快手")
    assert find_company(rows, "字节")
    assert any(row.access == "发现用" for row in rows)
    merged, state = merge_company(rows, Company(name="快手", aliases="Kwai"))
    assert state == "changed"
    assert "Kwai" in find_company(merged, "快手").aliases
    again, second = merge_company(merged, Company(name="快手", aliases="Kwai"))
    assert second == "unchanged"


def main() -> int:
    checks = [
        ("手动公司不改代码", scenario_manual_company_needs_no_code),
        ("跨站重复保留官网", scenario_cross_source_keeps_official),
        ("未知发布日期和来源失败", scenario_unknown_date_and_failed_source),
        ("两种排序不同", scenario_sorts_still_differ),
        ("BOSS 新公司只入库一次", scenario_boss_company_saved_once),
        ("两人同步后只有一条", scenario_two_people_one_row),
        ("同时写入会合并", scenario_conflict_merges_to_one),
        ("保存模型配置不冲掉令牌", scenario_settings_keep_token_slot),
        ("去重助手", scenario_duplicate_helper),
        ("公司表里的公司排在前面", scenario_table_company_sorts_first),
        ("宽泛的一句能生成预览", scenario_broad_sentence_becomes_preview),
        ("两处输入认同一句", scenario_same_sentence_on_both_inputs),
        ("做策划记成岗位方向", scenario_planner_role_is_direction),
        ("预览采用模型给出的字段", scenario_model_preview_keeps_model_fields),
        ("搜索认岗位、城市和天数上限", scenario_search_respects_role_city_and_day_cap),
        ("公司表对得上但没读到要列出来", scenario_catalog_business_lists_unread_companies),
        ("平台职位号去掉参数并读后面的详情", scenario_platform_id_and_later_detail),
        ("实习僧详情读到职责和每周天数", scenario_shixiseng_detail_reads_duties),
        ("大厂先问再选", scenario_chat_asks_instead_of_inventing_dachang),
        ("大厂不是搜索词", scenario_dachang_is_not_a_search_term),
        ("已核验公司自动补一行且不重复", scenario_verified_company_appended_once),
        ("北京加实习排除社招", scenario_beijing_intern_hides_social_post),
        ("公司表能读能合并", scenario_catalog_file_roundtrip),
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
    print("失败" if failed else "全部通过", failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
