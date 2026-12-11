"""把各来源的岗位和求职要求合在一起。演示岗位只在明确要求时加入。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

from company_library import Company, find_company, load_companies, merge_company
from company_sync import SyncResult, github_from_config, sync_catalog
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
from official_sources import ADAPTERS
from platform_sources import fetch_shixiseng, fetch_zhipin

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "data" / "companies.csv"
CONFIG = ROOT / "配置" / "本地配置.json"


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


class SearchReport:
    def __init__(
        self,
        sources: list[SourceReport],
        sync: SyncResult | None = None,
        catalog_gap: list[str] | None = None,
    ) -> None:
        self.sources = sources
        self.sync = sync
        self.catalog_gap = list(catalog_gap or [])
        self.fetched = sum(item.fetched for item in sources)
        self.ok = any(item.ok for item in sources) or not sources
        lines = [item.message for item in sources]
        if sync and sync.message:
            lines.append(sync.message)
        if self.catalog_gap:
            lines.append(
                "公司表里这些公司和这次的公司业务对得上，但这轮没有自动读到职位："
                + "、".join(self.catalog_gap)
                + "。没有把它们当成零岗位。"
            )
        self.message = "\n".join(lines)


def run_search(
    requirements: Requirements,
    *,
    mode: str,
    window: str,
    now: datetime,
    experiences: list[ExperienceSnippet],
    include_demo: bool = False,
    post=None,
    catalog: list[Company] | None = None,
    official=None,
    platforms=None,
    do_sync: bool = False,
    github=None,
    url_check=None,
) -> tuple[SearchReport, Arranged]:
    keywords = requirements_terms(requirements)
    employment = _employment(requirements)
    companies = list(catalog) if catalog is not None else load_companies(CATALOG)
    sync_result = None
    client = None
    if do_sync:
        client = github
        if client is None:
            loaded = github_from_config(CONFIG)
            client = loaded[1] if loaded else None
        companies, sync_result = sync_catalog(companies, client, now=now)
    base_catalog = list(companies)
    sources: list[SourceReport] = []
    jobs: list[JobPosting] = []

    iguopin_jobs, iguopin_report = fetch_iguopin(mode, keywords, post=post, pause=0 if post else 0.3)
    jobs.extend(iguopin_jobs)
    sources.append(iguopin_report)

    fetchers = official if official is not None else ADAPTERS
    seen_adapters: set[str] = set()
    for company in companies:
        if not company.active():
            continue
        adapter = company.adapter
        if company.access == "已接入" and adapter in fetchers and adapter not in seen_adapters:
            seen_adapters.add(adapter)
            found, report = fetchers[adapter](mode, keywords, employment=employment)
            jobs.extend(found)
            sources.append(report)
            continue
        if company.access == "已接入" and adapter and adapter not in fetchers and adapter not in seen_adapters:
            seen_adapters.add(adapter)
        if company.access in ("手动", "发现用") or (company.access == "已接入" and adapter not in fetchers):
            sources.append(_manual_source(company))

    platform_fetchers = platforms if platforms is not None else (fetch_shixiseng, fetch_zhipin)
    for fetcher in platform_fetchers:
        found, report = fetcher(keywords)
        jobs.extend(found)
        sources.append(report)
        companies = _remember_platforms(companies, found, url_check=url_check)

    if include_demo:
        jobs = demo_jobs(now) + jobs
        sources.append(SourceReport("演示", True, "另外加入了内置演示岗位，那些不是真实招聘。", len(demo_jobs(now)), "checked"))

    jobs = merge_duplicates(jobs)
    if do_sync:
        companies, sync_result = sync_catalog(companies, client, now=now)
    _stamp_catalog(jobs, base_catalog)
    views = [evaluate(job, requirements, experiences) for job in jobs]
    catalog_names: set[str] = set()
    for company in companies:
        catalog_names.update(company.names())
    arranged = arrange_with(views, requirements, mode, window, now, catalog_names)
    gap = _catalog_gap(base_catalog, jobs, requirements)
    return SearchReport(sources, sync_result, gap), arranged


def merge_duplicates(jobs: list[JobPosting]) -> list[JobPosting]:
    kept: list[JobPosting] = []
    for job in jobs:
        match = next((item for item in kept if _same_posting(item, job)), None)
        if match is None:
            kept.append(job)
            continue
        winner, other = (match, job) if _official(match) or not _official(job) else (job, match)
        if winner is job:
            kept[kept.index(match)] = job
            match = job
        parts = [part for part in re.split(r"[、,，]", match.also_sources) if part and part != match.source]
        if other.source and other.source != match.source and other.source not in parts:
            parts.append(other.source)
        match.also_sources = "、".join(parts)
    return kept


def _same_posting(left: JobPosting, right: JobPosting) -> bool:
    if left.source == right.source and left.source_job_id and left.source_job_id == right.source_job_id:
        return True
    if not left.company or not right.company or not left.title or not right.title:
        return False
    if not left.location or not right.location:
        return False
    if _norm(left.company) != _norm(right.company):
        return False
    if _norm(left.title) != _norm(right.title):
        return False
    if _city(left.location) != _city(right.location):
        return False
    if left.employment and right.employment and left.employment != right.employment:
        return False
    return True


def _official(job: JobPosting) -> bool:
    return job.verification == "官网"


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


def _city(text: str) -> str:
    token = re.split(r"[-、,，/\s]", text.strip())[0]
    return token[:-1] if token.endswith("市") else token


def _manual_source(company: Company) -> SourceReport:
    entry = company.careers_url or company.website or "没有招聘入口"
    kind = "发现用" if company.access == "发现用" else "需手动"
    return SourceReport(
        company.name,
        True,
        f"{company.name} {kind}。没有自动读取职位。入口：{entry}",
        0,
        "manual",
    )


def _employment(requirements: Requirements) -> str:
    value, _level = requirements.get("用工类型")
    return "" if not value or value == "未说明" else value


def _remember_platforms(rows: list[Company], jobs: list[JobPosting], url_check=None) -> list[Company]:
    updated = list(rows)
    check = url_check or _url_opens
    for job in jobs:
        if not job.company:
            continue
        verified = job.verification == "官网" and bool(job.url) and check(job.url)
        if not verified and job.verification != "仅平台来源":
            continue
        updated, _state = merge_company(
            updated,
            Company(
                name=job.company,
                cities=_city(job.location) if job.location else "",
                careers_url=job.url if verified else "",
                verified_note=(
                    f"{job.source} 已核验 {datetime.now():%Y-%m-%d} {job.url}"
                    if verified
                    else f"{job.source} 仅平台来源 {job.url}"
                ),
                access="手动" if verified else "待核",
            ),
        )
    return updated


def _stamp_catalog(jobs: list[JobPosting], companies: list[Company]) -> None:
    for job in jobs:
        row = find_company(companies, job.company)
        if row is None:
            continue
        if not job.industry and row.business:
            job.industry = row.business


def _catalog_gap(companies: list[Company], jobs: list[JobPosting], requirements: Requirements) -> list[str]:
    business, _level = requirements.get("公司业务")
    if not business or business in ("未说明", "不限"):
        return []
    covered: set[str] = set()
    for job in jobs:
        row = find_company(companies, job.company)
        if row is not None:
            covered.add(row.name)
    missing = []
    for company in companies:
        if not company.active() or company.name in covered:
            continue
        if business not in (company.business or ""):
            continue
        missing.append(company.name)
    return missing


def _url_opens(url: str) -> bool:
    if not url.startswith("https://"):
        return False
    host = url.split("/")[2].lower()
    if any(name in host for name in ("shixiseng.com", "zhipin.com", "iguopin.com", "example.com")):
        return False
    try:
        from urllib.request import Request, urlopen

        request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(request, timeout=15) as response:
            return response.status < 400
    except Exception:
        return False
