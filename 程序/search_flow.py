"""把国聘结果和求职要求合在一起。演示岗位只在明确要求时加入。"""

from __future__ import annotations

from datetime import datetime, timedelta

from iguopin_source import SourceReport, fetch_iguopin
from job_match import (
    Arranged,
    ExperienceSnippet,
    JobPosting,
    arrange_with,
    evaluate,
    requirements_terms,
)
from job_requirements import Requirements


def demo_jobs(now: datetime) -> list[JobPosting]:
    old = now - timedelta(days=40)
    fresh = now - timedelta(days=1)
    return [
        JobPosting(
            source="演示",
            source_job_id="demo-old-match",
            title="AI产品实习生",
            company="示例大厂",
            location="北京-海淀区",
            url="https://example.com/jobs/demo-old-match",
            published_at=old,
            updated_at=old,
            description="负责 AI 产品方案设计，地点北京。每周到岗 5 天。这是演示数据，不是真实招聘。",
            description_complete=True,
            company_scale="10000人以上",
            headcount=(10000, None),
            employment="实习",
            industry="互联网",
            demo=True,
        ),
        JobPosting(
            source="演示",
            source_job_id="demo-new-ok",
            title="产品实习生",
            company="示例公司",
            location="北京-朝阳区",
            url="https://example.com/jobs/demo-new-ok",
            published_at=fresh,
            updated_at=fresh,
            description="协助产品需求整理，地点北京。这是演示数据，不是真实招聘。",
            description_complete=True,
            company_scale="150-500人",
            headcount=(150, 500),
            employment="实习",
            demo=True,
        ),
        JobPosting(
            source="演示",
            source_job_id="demo-update-only",
            title="AI产品助理",
            company="示例更新公司",
            location="北京",
            url="https://example.com/jobs/demo-update-only",
            published_at=None,
            updated_at=now - timedelta(hours=3),
            description="参与 AI 产品文档。来源只给了更新时间。这是演示数据，不是真实招聘。",
            description_complete=True,
            company_scale="1000-5000人",
            headcount=(1000, 5000),
            employment="实习",
            demo=True,
        ),
        JobPosting(
            source="演示",
            source_job_id="demo-missing-city",
            title="AI产品实习生",
            company="示例待核实公司",
            location="",
            url="https://example.com/jobs/demo-missing-city",
            published_at=fresh,
            updated_at=fresh,
            description="负责 AI 产品调研。启事没有写工作地点。这是演示数据，不是真实招聘。",
            description_complete=True,
            company_scale="",
            headcount=None,
            employment="实习",
            demo=True,
        ),
        JobPosting(
            source="演示",
            source_job_id="demo-conflict",
            title="行政专员",
            company="示例社招公司",
            location="上海",
            url="https://example.com/jobs/demo-conflict",
            published_at=fresh,
            updated_at=fresh,
            description="社会招聘，全职行政。这是演示数据，不是真实招聘。",
            description_complete=True,
            company_scale="500-1000人",
            headcount=(500, 1000),
            employment="社招",
            demo=True,
        ),
    ]


def run_search(
    requirements: Requirements,
    *,
    mode: str,
    window: str,
    now: datetime,
    experiences: list[ExperienceSnippet],
    include_demo: bool = False,
    post=None,
) -> tuple[SourceReport, Arranged]:
    keywords = requirements_terms(requirements)
    jobs, report = fetch_iguopin(mode, keywords, post=post, pause=0 if post else 0.3)
    if include_demo:
        jobs = demo_jobs(now) + jobs
        report.message += " 另外加入了内置演示岗位，那些不是真实招聘。"
    views = [evaluate(job, requirements, experiences) for job in jobs]
    arranged = arrange_with(views, requirements, mode, window, now)
    return report, arranged
