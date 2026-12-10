"""第二阶段：求职要求、两种排序、待审核。不改个人材料里的经历原件。"""

from __future__ import annotations

import sys
import tempfile
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "程序"))

from iguopin_source import fetch_iguopin
from job_match import arrange_with, evaluate
from job_requirements import blank_requirements, load_requirements, save_requirements
from requirement_dialog import interpret
from review_table import ReviewTable
from search_flow import demo_jobs

WATCH = [
    ROOT / "个人材料" / "个人经历库.md",
    ROOT / "个人材料" / "求职投递Agent工作规则.md",
    ROOT / "测试数据" / "虚构经历库.md",
]
TODAY = date(2026, 12, 10)
NOW = datetime(2026, 12, 10, 12, 0, 0)
SENTENCE = "我想找北京的 AI 产品实习，大厂优先，希望岗位负责 AI 产品，下月初可以到岗。"
UPDATE = "小公司也可以，每周只能去三天"


def scenario_create_and_reopen() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "求职要求.md"
        path.write_text("# 求职要求\n", encoding="utf-8")
        current = load_requirements(path)
        reading = interpret(SENTENCE, current, TODAY)
        drafted = reading.apply(current, SENTENCE)
        ok, readback = save_requirements(path, drafted, current.fingerprint)
        assert ok, readback
        again = load_requirements(path)
        assert again.get("方向") == ("AI 产品", "优先考虑")
        assert again.get("用工类型") == ("实习", "优先考虑")
        assert again.get("城市") == ("北京", "优先考虑")
        assert again.get("公司规模")[0] == "未说明"
        assert reading.question and "大厂" in reading.question
        assert again.get("团队规模")[0] == "未说明"
        assert again.get("人数下限")[0] == "未说明"
        assert again.get("岗位业务") == ("AI 产品", "优先考虑")
        assert again.get("公司业务")[0] == "未说明"
        assert again.get("最早到岗")[0] == "2027-01-01"
        assert "2027年1月" in again.get("到岗核对")[0]
        assert "AI 产品" in readback
        assert again.fingerprint


def scenario_partial_update_keeps_preferences() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "求职要求.md"
        save_requirements(path, blank_requirements(), "")
        current = load_requirements(path)
        drafted = interpret(SENTENCE, current, TODAY).apply(current, SENTENCE)
        ok, _message = save_requirements(path, drafted, current.fingerprint)
        assert ok
        current = load_requirements(path)
        before_direction = current.get("方向")
        before_role = current.get("岗位业务")
        before_business = current.get("公司业务")
        drafted = interpret(UPDATE, current, TODAY).apply(current, UPDATE)
        ok, _message = save_requirements(path, drafted, current.fingerprint)
        assert ok
        again = load_requirements(path)
        assert again.get("方向") == before_direction
        assert again.get("岗位业务") == before_role
        assert again.get("公司业务") == before_business
        assert "大厂" not in again.get("公司规模")[0]
        assert "小公司也可以" in again.get("公司规模")[0]
        assert again.get("公司规模")[1] == "优先考虑"
        assert again.get("每周天数") == ("3", "必须满足")
        assert again.get("最早到岗")[0] == "2027-01-01"
        assert again.get("团队规模")[0] == "未说明"


def _strict(base):
    current = base
    for sentence in (SENTENCE, "必须在北京，必须是实习"):
        current = interpret(sentence, current, TODAY).apply(current, sentence)
    return current


def scenario_two_modes_rank_differently() -> None:
    requirements = _strict(blank_requirements())
    jobs = demo_jobs(NOW)
    views = [evaluate(job, requirements, []) for job in jobs]
    matched = arrange_with(views, requirements, "match", "不限", NOW)
    timed = arrange_with(views, requirements, "time", "不限", NOW)
    match_ids = [item.job.source_job_id for item in matched.primary]
    time_ids = [item.job.source_job_id for item in timed.primary]
    assert match_ids.index("demo-old-match") < match_ids.index("demo-new-ok")
    assert time_ids.index("demo-new-ok") < time_ids.index("demo-old-match")
    assert matched.primary[0].score >= matched.primary[1].score
    assert "百分比" not in matched.primary[0].reason


def scenario_unknown_time_and_missing_evidence() -> None:
    requirements = _strict(blank_requirements())
    views = [evaluate(job, requirements, []) for job in demo_jobs(NOW)]
    timed = arrange_with(views, requirements, "time", "24小时", NOW)
    primary_ids = [item.job.source_job_id for item in timed.primary]
    unknown_ids = [item.job.source_job_id for item in timed.unknown_time]
    hidden_ids = [item.job.source_job_id for item in timed.hidden]
    assert "demo-update-only" not in primary_ids
    assert "demo-update-only" in unknown_ids
    missing = next(item for item in timed.primary if item.job.source_job_id == "demo-missing-city")
    assert any("工作地点" in item for item in missing.pending)
    assert not missing.excluded
    assert "demo-conflict" in hidden_ids
    assert "demo-conflict" not in primary_ids


def scenario_review_dedup_keeps_applied_status() -> None:
    requirements = _strict(blank_requirements())
    job = demo_jobs(NOW)[0]
    view = evaluate(job, requirements, [])
    with tempfile.TemporaryDirectory() as tmp:
        table = ReviewTable(Path(tmp) / "待审核表.json")
        table.observe(view, NOW)
        table.observe(view, NOW + timedelta(hours=1))
        assert len(table.rows) == 1
        table.rows[0].status = "已投递"
        message = table.add_to_review(view, NOW + timedelta(hours=2))
        table.observe(view, NOW + timedelta(hours=3))
        table.save()
        loaded = ReviewTable(Path(tmp) / "待审核表.json")
        assert len(loaded.rows) == 1
        assert loaded.rows[0].status == "已投递"
        assert loaded.rows[0].first_seen_at.startswith("2026-12-10 12:00:00")
        assert loaded.rows[0].last_checked_at.startswith("2026-12-10 15:00:00")
        assert "已投递" in message


def scenario_source_failure_differs_from_empty() -> None:
    def explode(_url, _payload):
        raise RuntimeError("超时")

    failed_jobs, failed = fetch_iguopin("time", [], post=explode, pause=0)
    assert failed_jobs == []
    assert not failed.ok
    assert "没有打开" in failed.message

    def empty(_url, _payload):
        return {"code": 200, "data": {"list": []}}

    jobs, report = fetch_iguopin("time", [], post=empty, pause=0)
    assert jobs == []
    assert report.ok
    assert report.fetched == 0
    assert "没有打开" not in report.message

    calls: list[dict] = []

    def record(_url, payload):
        calls.append(payload)
        return {
            "code": 200,
            "data": {
                "list": [
                    {
                        "job_id": "9",
                        "job_name": "AI产品实习生",
                        "company_name": "甲公司",
                        "contents": "负责 AI 产品方案，工作地点北京。" * 3,
                        "start_time": "2026-12-09 08:00:00",
                        "update_time": "2026-12-09 09:00:00",
                        "company_info": {"scale_cn": "10000人以上", "industry_cn": "互联网"},
                        "district_list": [{"area_cn": "北京-海淀区"}],
                        "recruitment_type_cn": "实习",
                    }
                ]
            },
        }

    calls.clear()
    matched, match_report = fetch_iguopin("match", ["AI产品"], post=record, pause=0)
    assert match_report.ok
    assert calls[0].get("keyword") == "AI产品"
    assert matched and matched[0].url.endswith("id=9")
    assert matched[0].published_at == datetime(2026, 12, 9, 8, 0, 0)
    calls.clear()
    _jobs, time_report = fetch_iguopin("time", ["AI产品"], post=record, pause=0)
    assert time_report.ok
    assert [item.get("page") for item in calls] == [1, 2, 3]
    assert all("keyword" not in item for item in calls)


def main() -> int:
    watched = {path: path.read_bytes() for path in WATCH if path.is_file()}
    checks = [
        ("场景① 一句话形成求职要求，重开仍在", scenario_create_and_reopen),
        ("场景② 只改到岗相关条件，业务和方向还在", scenario_partial_update_keeps_preferences),
        ("场景③ 匹配模式和时间模式排序不同", scenario_two_modes_rank_differently),
        ("场景④ 只有更新时间、缺少硬性证据", scenario_unknown_time_and_missing_evidence),
        ("场景⑤ 重复发现不覆盖已投递", scenario_review_dedup_keeps_applied_status),
        ("场景⑥附 来源打不开和没有岗位不是同一句", scenario_source_failure_differs_from_empty),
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
            print("FAIL 原件被改动 " + path.name)
        else:
            print("OK   原件未改 " + path.name)
    print("失败" if failed else "全部通过", failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
