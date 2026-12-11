"""从已经接入的公司官网读公开职位。调用方可以换成假的 HTTP，测试不访问网络。"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Callable
from urllib.parse import urlencode

from iguopin_source import SourceReport
from job_match import JobPosting, parse_scale


def fetch_kuaishou(mode: str, keywords: list[str], *, employment: str = "", post: Callable | None = None) -> tuple[list[JobPosting], SourceReport]:
    sender = post or _http_post
    want_intern = "实习" in employment
    payload: dict = {"pageNum": 1, "pageSize": 20}
    if want_intern:
        payload["positionNatureCode"] = "intern"
    if mode == "match" and keywords:
        payload["name"] = keywords[0]
    url = "https://campus.kuaishou.cn/recruit/campus/e/api/v1/open/positions/simple"
    try:
        body = sender(url, payload, {"Origin": "https://campus.kuaishou.cn", "Referer": "https://campus.kuaishou.cn/"})
    except Exception as exc:
        return [], SourceReport("快手", False, f"快手查询失败：{exc}", 0, "failed")
    if not isinstance(body, dict):
        return [], SourceReport("快手", False, "快手查询失败：没有职位列表", 0, "failed")
    rows = ((body.get("result") or {}).get("list")) if isinstance(body, dict) else None
    if body.get("code") not in (0, "0", None) or not isinstance(rows, list):
        return [], SourceReport("快手", False, f"快手查询失败：{body.get('message') or '没有职位列表'}", 0, "failed")
    jobs = [_kuaishou_job(item) for item in rows if isinstance(item, dict)]
    kept = _filter_match(jobs, keywords) if mode == "match" else jobs
    return kept, _opened("快手", len(jobs), len(kept), mode)


def fetch_meituan(mode: str, keywords: list[str], *, employment: str = "", post: Callable | None = None) -> tuple[list[JobPosting], SourceReport]:
    sender = post or _http_post
    keyword = ""
    if "实习" in employment:
        keyword = "实习"
    elif mode == "match" and keywords:
        keyword = keywords[0]
    payload = {"page": {"pageNo": 1, "pageSize": 20}, "jobShareType": "1", "keywords": keyword}
    url = "https://zhaopin.meituan.com/api/official/job/getJobList"
    try:
        body = sender(url, payload, {"Origin": "https://zhaopin.meituan.com", "Referer": "https://zhaopin.meituan.com/web/position"})
    except Exception as exc:
        return [], SourceReport("美团", False, f"美团查询失败：{exc}", 0, "failed")
    if not isinstance(body, dict) or body.get("status") not in (1, "1"):
        return [], SourceReport("美团", False, f"美团查询失败：{(body or {}).get('message') or '没有职位列表'}", 0, "failed")
    rows = ((body.get("data") or {}).get("list")) or []
    if not isinstance(rows, list):
        return [], SourceReport("美团", False, "美团查询失败：没有职位数组", 0, "failed")
    jobs = [_meituan_job(item) for item in rows if isinstance(item, dict)]
    kept = _filter_match(jobs, keywords) if mode == "match" else jobs
    return kept, _opened("美团", len(jobs), len(kept), mode)


def fetch_tencent(mode: str, keywords: list[str], *, employment: str = "", get: Callable | None = None) -> tuple[list[JobPosting], SourceReport]:
    reader = get or _http_get
    keyword = ""
    if mode == "match" and keywords:
        keyword = keywords[0]
    elif "实习" in employment:
        keyword = "实习"
    query = urlencode(
        {
            "timestamp": "1",
            "keyword": keyword,
            "pageIndex": 1,
            "pageSize": 20,
            "language": "zh-cn",
            "area": "cn",
        }
    )
    url = "https://careers.tencent.com/tencentcareer/api/post/Query?" + query
    try:
        body = reader(url, {"Referer": "https://careers.tencent.com/search.html"})
    except Exception as exc:
        return [], SourceReport("腾讯", False, f"腾讯查询失败：{exc}", 0, "failed")
    if not isinstance(body, dict) or body.get("Code") not in (200, "200") or not isinstance(body.get("Data"), dict):
        return [], SourceReport("腾讯", False, "腾讯查询失败：没有职位列表", 0, "failed")
    data = body["Data"]
    posts = data.get("Posts") or []
    if not isinstance(posts, list):
        return [], SourceReport("腾讯", False, "腾讯查询失败：没有职位列表", 0, "failed")
    jobs = [_tencent_job(item) for item in posts if isinstance(item, dict)]
    kept = _filter_match(jobs, keywords) if mode == "match" else jobs
    return kept, _opened("腾讯", len(jobs), len(kept), mode)


ADAPTERS = {
    "kuaishou": fetch_kuaishou,
    "meituan": fetch_meituan,
    "tencent": fetch_tencent,
}


def _opened(name: str, fetched: int, kept: int, mode: str) -> SourceReport:
    how = "按关键词取候选" if mode == "match" else "没有用偏好词缩小范围"
    if fetched == 0:
        return SourceReport(name, True, f"{name}已打开。{how}，没有返回岗位。", 0, "empty")
    return SourceReport(name, True, f"{name}已打开。{how}，读到 {fetched} 条，留下 {kept} 条。", fetched, "checked")


def _filter_match(jobs: list[JobPosting], keywords: list[str]) -> list[JobPosting]:
    terms = [term for term in keywords if len(term) >= 2]
    if not terms:
        return jobs
    kept = []
    for job in jobs:
        hay = (job.title + "\n" + job.description).replace(" ", "")
        if any(term.replace(" ", "") in hay for term in terms):
            kept.append(job)
    return kept


def _kuaishou_job(item: dict) -> JobPosting:
    job_id = str(item.get("id") or "")
    places = item.get("workLocationDicts") if isinstance(item.get("workLocationDicts"), list) else []
    location = "、".join(str(place.get("name") or "") for place in places if isinstance(place, dict) and place.get("name"))
    nature = str(item.get("positionNatureCode") or "")
    employment = "实习" if nature == "intern" else ("全职" if nature == "fulltime" else "")
    description = str(item.get("description") or "") + "\n" + str(item.get("positionDemand") or "")
    return _posting(
        source="快手",
        source_job_id=job_id,
        title=str(item.get("name") or "未命名岗位"),
        company="快手",
        location=location,
        url=f"https://campus.kuaishou.cn/#/campus/job-info/{job_id}",
        published_at=None,
        updated_at=_parse_millis(item.get("updateTime")),
        description=description.strip(),
        employment=employment,
        industry="短视频",
        verification="官网",
    )


def _meituan_job(item: dict) -> JobPosting:
    job_id = str(item.get("jobUnionId") or "")
    cities = item.get("cityList") if isinstance(item.get("cityList"), list) else []
    location = "、".join(str(city.get("name") or "") for city in cities if isinstance(city, dict) and city.get("name"))
    job_type = str(item.get("jobType") or "")
    employment = "实习" if job_type == "2" or "实习" in str(item.get("name") or "") else ""
    description = "\n".join(part for part in (str(item.get("jobDuty") or ""), str(item.get("jobRequirement") or "")) if part)
    return _posting(
        source="美团",
        source_job_id=job_id,
        title=str(item.get("name") or "未命名岗位"),
        company="美团",
        location=location,
        url=f"https://zhaopin.meituan.com/web/position/detail?jobUnionId={job_id}&highlightType=social",
        published_at=_parse_millis(item.get("firstPostTime")),
        updated_at=_parse_millis(item.get("refreshTime")),
        description=description.strip(),
        employment=employment,
        industry=str(item.get("jobFamilyGroup") or "本地生活"),
        verification="官网",
    )


def _tencent_job(item: dict) -> JobPosting:
    job_id = str(item.get("PostId") or "")
    url = str(item.get("PostURL") or f"https://careers.tencent.com/jobdesc.html?postId={job_id}")
    if url.startswith("http://"):
        url = "https://" + url[len("http://") :]
    years = str(item.get("RequireWorkYearsName") or "").strip()
    description = "\n".join(part for part in (str(item.get("Responsibility") or ""), years) if part)
    title = str(item.get("RecruitPostName") or "未命名岗位")
    employment = "实习" if "实习" in title or "实习" in description else ""
    if not employment and years and years not in ("不限", "在校生", "应届毕业生"):
        employment = "社招"
    return _posting(
        source="腾讯",
        source_job_id=job_id,
        title=title,
        company="腾讯",
        location=str(item.get("LocationName") or ""),
        url=url,
        published_at=None,
        updated_at=_parse_chinese_day(item.get("LastUpdateTime")),
        description=description,
        employment=employment,
        industry=str(item.get("ProductName") or item.get("CategoryName") or ""),
        verification="官网",
    )


def _posting(**kwargs: object) -> JobPosting:
    description = str(kwargs.get("description") or "")
    days = re.search(r"每周\s*[0-9一二两三四五六七]\s*天", description)
    arrival = re.search(r".{0,8}到岗.{0,8}", description)
    return JobPosting(
        source=str(kwargs["source"]),
        source_job_id=str(kwargs["source_job_id"]),
        title=str(kwargs["title"]),
        company=str(kwargs["company"]),
        location=str(kwargs.get("location") or ""),
        url=str(kwargs.get("url") or ""),
        published_at=kwargs.get("published_at") if isinstance(kwargs.get("published_at"), datetime) else None,
        updated_at=kwargs.get("updated_at") if isinstance(kwargs.get("updated_at"), datetime) else None,
        description=description,
        description_complete=len(description) >= 40,
        company_scale="",
        headcount=parse_scale(""),
        employment=str(kwargs.get("employment") or ""),
        employer_days=days.group(0) if days else "",
        employer_start=arrival.group(0).strip() if arrival else "",
        industry=str(kwargs.get("industry") or ""),
        verification=str(kwargs.get("verification") or ""),
    )


def _parse_clock(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), pattern)
        except ValueError:
            continue
    return None


def _parse_millis(value: object) -> datetime | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    if number > 10**12:
        number = number / 1000
    try:
        return datetime.fromtimestamp(number)
    except (OverflowError, OSError, ValueError):
        return None


def _parse_chinese_day(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    found = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", value)
    if not found:
        return None
    return datetime(int(found.group(1)), int(found.group(2)), int(found.group(3)))


def _http_post(url: str, payload: dict, headers: dict | None = None) -> dict:
    import httpx

    request_headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "Mozilla/5.0"}
    if headers:
        request_headers.update(headers)
    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        response = client.post(url, json=payload, headers=request_headers)
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}")
    return response.json()


def _http_get(url: str, headers: dict | None = None) -> dict:
    import httpx

    request_headers = {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}
    if headers:
        request_headers.update(headers)
    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        response = client.get(url, headers=request_headers)
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}")
    return response.json()
