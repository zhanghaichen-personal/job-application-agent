"""从国聘公开列表读取岗位。匹配模式按关键词取候选，时间模式按页读取近期列表。"""

from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Callable

from job_match import JobPosting, parse_scale

LIST_URL = "https://gp-api.iguopin.com/api/jobs/v1/list"
DETAIL_URL = "https://www.iguopin.com/job/detail?id={job_id}"
SOURCE_NAME = "国聘"


class SourceReport:
    def __init__(self, name: str, ok: bool, message: str, fetched: int, status: str = "") -> None:
        self.name = name
        self.ok = ok
        self.message = message
        self.fetched = fetched
        self.status = status


def fetch_iguopin(
    mode: str,
    keywords: list[str],
    *,
    post: Callable | None = None,
    pause: float = 0.3,
) -> tuple[list[JobPosting], SourceReport]:
    sender = post or _http_post
    requests = _plan(mode, keywords)
    collected: list[dict] = []
    errors: list[str] = []
    for index, payload in enumerate(requests):
        if index and pause:
            time.sleep(pause)
        try:
            body = sender(LIST_URL, payload)
        except Exception as exc:
            errors.append(str(exc))
            break
        if not isinstance(body, dict):
            errors.append("国聘返回的不是岗位列表")
            break
        code = body.get("code")
        if code not in (200, "200", 0, None) and not (body.get("data") or {}).get("list"):
            errors.append(f"国聘返回 code={code} {body.get('msg') or ''}".strip())
            break
        page_rows = ((body.get("data") or {}).get("list")) or []
        if not isinstance(page_rows, list):
            errors.append("国聘没有给出岗位数组")
            break
        collected.extend(item for item in page_rows if isinstance(item, dict))
    jobs = _dedupe(_to_job(item) for item in collected)
    fetched = len(jobs)
    if mode == "match" and keywords:
        jobs = [job for job in jobs if _hit(job, keywords)]
    if errors and not jobs:
        return [], SourceReport(SOURCE_NAME, False, "国聘这次没有打开：" + errors[0], 0, "failed")
    if errors:
        note = f"国聘读到 {len(jobs)} 条后中断：{errors[0]}"
        return jobs, SourceReport(SOURCE_NAME, True, note, fetched, "checked")
    if mode == "match":
        shown = "、".join(keywords) if keywords else "没有关键词，按列表原样读取"
        message = f"国聘已打开。匹配模式用关键词「{shown}」取候选，再按岗位名和职位要求筛过，读到 {fetched} 条，留下 {len(jobs)} 条。"
    else:
        message = f"国聘已打开。时间模式没有用关键词缩小范围，按列表翻页读到 {fetched} 条，之后再按来源给出的开始时间筛选。"
    status = "empty" if fetched == 0 else "checked"
    return jobs, SourceReport(SOURCE_NAME, True, message, fetched, status)


def _plan(mode: str, keywords: list[str]) -> list[dict]:
    if mode == "time":
        return [{"page": page, "page_size": 20} for page in (1, 2, 3)]
    terms = [term for term in keywords if term][:3] or [""]
    payloads = []
    for term in terms:
        payload = {"page": 1, "page_size": 20}
        if term:
            payload["keyword"] = term
        payloads.append(payload)
    return payloads


def _http_post(url: str, payload: dict) -> dict:
    import httpx

    headers = {
        "Content-Type": "application/json;charset=UTF-8",
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0",
    }
    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        response = client.post(url, json=payload, headers=headers)
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}")
    return response.json()


def _dedupe(jobs: list[JobPosting]) -> list[JobPosting]:
    seen: set[str] = set()
    ordered: list[JobPosting] = []
    for job in jobs:
        if job.source_job_id in seen:
            continue
        seen.add(job.source_job_id)
        ordered.append(job)
    return ordered


def _hit(job: JobPosting, keywords: list[str]) -> bool:
    hay = (job.title + "\n" + job.description).replace(" ", "")
    return any(term.replace(" ", "") in hay for term in keywords if len(term) >= 2)


def _to_job(item: dict) -> JobPosting:
    job_id = str(item.get("job_id") or "")
    contents = str(item.get("contents") or "").strip()
    days = re.search(r"每周\s*[0-9一二两三四五六七]\s*天", contents)
    arrival = re.search(r".{0,8}到岗.{0,8}", contents)
    company_info = item.get("company_info") if isinstance(item.get("company_info"), dict) else {}
    scale = str(company_info.get("scale_cn") or "")
    districts = item.get("district_list") if isinstance(item.get("district_list"), list) else []
    location = ""
    if districts and isinstance(districts[0], dict):
        location = str(districts[0].get("area_cn") or "")
    employment = str(item.get("recruitment_type_cn") or item.get("nature_cn") or "")
    return JobPosting(
        source=SOURCE_NAME,
        source_job_id=job_id,
        title=str(item.get("job_name") or "未命名岗位"),
        company=str(item.get("company_name") or "未知公司"),
        location=location or "未知",
        url=DETAIL_URL.format(job_id=job_id),
        published_at=_parse_time(item.get("start_time")),
        updated_at=_parse_time(item.get("update_time")),
        description=contents,
        description_complete=len(contents) >= 40,
        company_scale=scale,
        headcount=parse_scale(scale),
        employment=employment,
        employer_days=days.group(0) if days else "",
        employer_start=arrival.group(0).strip() if arrival else "",
        industry=str(company_info.get("industry_cn") or ""),
        demo=False,
    )


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            continue
    return None
