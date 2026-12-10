"""实习僧和 BOSS 只读公开页面。遇到登录或验证码就停，给出搜索入口。"""

from __future__ import annotations

import html
import re
from typing import Callable
from urllib.parse import quote

from iguopin_source import SourceReport
from job_match import JobPosting


BLOCKERS = ("验证码", "captcha", "请登录", "安全验证", "访问受限", "滑动验证")


def fetch_shixiseng(keywords: list[str], *, get: Callable | None = None) -> tuple[list[JobPosting], SourceReport]:
    term = keywords[0] if keywords else "实习"
    url = f"https://www.shixiseng.com/interns?keyword={quote(term)}&type=intern"
    return _read_platform("实习僧", url, _shixiseng_jobs, get=get)


def fetch_zhipin(keywords: list[str], *, get: Callable | None = None) -> tuple[list[JobPosting], SourceReport]:
    term = keywords[0] if keywords else "实习"
    url = f"https://www.zhipin.com/web/geek/job?query={quote(term)}"
    return _read_platform("BOSS直聘", url, _zhipin_jobs, get=get)


def _read_platform(
    name: str,
    url: str,
    parse,
    *,
    get: Callable | None,
) -> tuple[list[JobPosting], SourceReport]:
    reader = get or _http_get
    try:
        status, body = reader(url)
    except Exception as exc:
        return [], SourceReport(name, False, f"{name} 查询失败：{exc}", 0, "failed")
    sample = body[:6000]
    if status >= 400 or any(marker.lower() in sample.lower() for marker in BLOCKERS):
        return [], SourceReport(
            name,
            True,
            f"{name} 需手动。这次遇到登录、验证码或访问限制，没有绕过。搜索入口：{url}",
            0,
            "manual",
        )
    jobs = parse(body)
    if not jobs:
        return [], SourceReport(
            name,
            True,
            f"{name} 需手动。页面没有给出可直接读取的职位，没有把它当成零岗位。搜索入口：{url}",
            0,
            "manual",
        )
    return jobs, SourceReport(name, True, f"{name} 已打开，读到 {len(jobs)} 条公开职位，标为仅平台来源。", len(jobs), "checked")


def _shixiseng_jobs(page: str) -> list[JobPosting]:
    jobs = []
    for part in page.split('class="intern-wrap intern')[1:]:
        url_match = re.search(r'href="(https://www\.shixiseng\.com/intern/[^"]+)"', part)
        title_match = re.search(r'class="title ellipsis font"[^>]*>(.*?)</a>', part)
        company_match = re.search(r'intern-detail__company.*?<a[^>]*>(.*?)</a>', part, re.S)
        city_match = re.search(r'class="city ellipsis"[^>]*>(.*?)</span>', part)
        if not url_match or not title_match:
            continue
        title = _readable(title_match.group(1))
        company = _readable(company_match.group(1) if company_match else "")
        if len(title) < 2 or not company:
            continue
        job = _platform_job("实习僧", url_match.group(1), title, company)
        job.location = _readable(city_match.group(1) if city_match else "")
        jobs.append(job)
        if len(jobs) >= 20:
            break
    return jobs


def _zhipin_jobs(html: str) -> list[JobPosting]:
    jobs = []
    for match in re.finditer(r'href="(https://www\.zhipin\.com/job_detail/[^"]+)"[^>]*>([^<]{2,80})</a>', html):
        url, title = match.group(1), _clean(match.group(2))
        if not title:
            continue
        jobs.append(_platform_job("BOSS直聘", url, title, ""))
        if len(jobs) >= 20:
            break
    return jobs


def _platform_job(source: str, url: str, title: str, company: str) -> JobPosting:
    job_id = url.rstrip("/").rsplit("/", 1)[-1][:80]
    return JobPosting(
        source=source,
        source_job_id=job_id,
        title=title or "未命名岗位",
        company=company,
        location="",
        url=url,
        published_at=None,
        updated_at=None,
        description="",
        description_complete=False,
        verification="仅平台来源",
    )


def _readable(text: str) -> str:
    value = html.unescape(text or "")
    value = re.sub(r"[\ue000-\uf8ff]", "", value)
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"【\s*】|\[\s*\]", "", value)
    value = re.sub(r"\s+", " ", value).strip(" -|")
    if "&#" in value or not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", value):
        return ""
    return value


def _clean(text: str) -> str:
    return _readable(text)


def _http_get(url: str) -> tuple[int, str]:
    import httpx

    headers = {"User-Agent": "Mozilla/5.0", "Accept": "text/html"}
    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        response = client.get(url, headers=headers)
    return response.status_code, response.text
