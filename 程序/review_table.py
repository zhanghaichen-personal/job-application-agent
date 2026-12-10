"""待审核表。同一岗位只保留一行，已有状态不会被后来的搜索盖掉。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from job_match import JobPosting, JobView


def normalize_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def job_key(job: JobPosting) -> str:
    if job.source and job.source_job_id:
        return f"{job.source}:{job.source_job_id}"
    return "url:" + normalize_url(job.url)


@dataclass
class ReviewRow:
    key: str
    source: str
    source_job_id: str
    url: str
    company: str
    title: str
    location: str
    status: str
    first_seen_at: str
    last_checked_at: str
    published_at: str
    updated_at: str
    match_reason: str
    demo: bool

    def to_json(self) -> dict:
        return {
            "key": self.key,
            "source": self.source,
            "source_job_id": self.source_job_id,
            "url": self.url,
            "company": self.company,
            "title": self.title,
            "location": self.location,
            "status": self.status,
            "first_seen_at": self.first_seen_at,
            "last_checked_at": self.last_checked_at,
            "published_at": self.published_at,
            "updated_at": self.updated_at,
            "match_reason": self.match_reason,
            "demo": self.demo,
        }

    @staticmethod
    def from_json(raw: dict) -> ReviewRow:
        return ReviewRow(
            key=str(raw.get("key") or ""),
            source=str(raw.get("source") or ""),
            source_job_id=str(raw.get("source_job_id") or ""),
            url=str(raw.get("url") or ""),
            company=str(raw.get("company") or ""),
            title=str(raw.get("title") or ""),
            location=str(raw.get("location") or ""),
            status=str(raw.get("status") or "未加入"),
            first_seen_at=str(raw.get("first_seen_at") or ""),
            last_checked_at=str(raw.get("last_checked_at") or ""),
            published_at=str(raw.get("published_at") or ""),
            updated_at=str(raw.get("updated_at") or ""),
            match_reason=str(raw.get("match_reason") or ""),
            demo=bool(raw.get("demo")),
        )


class ReviewTable:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.rows: list[ReviewRow] = []
        self.load()

    def load(self) -> None:
        if not self.path.is_file():
            self.rows = []
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.rows = []
            return
        items = raw.get("rows") if isinstance(raw, dict) else None
        self.rows = [ReviewRow.from_json(item) for item in items or [] if isinstance(item, dict)]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"rows": [row.to_json() for row in self.rows]},
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, self.path)

    def find(self, job: JobPosting) -> ReviewRow | None:
        key = job_key(job)
        url = normalize_url(job.url)
        for row in self.rows:
            if row.key == key:
                return row
            if url and normalize_url(row.url) == url:
                return row
        return None

    def observe(self, view: JobView, now: datetime) -> ReviewRow:
        job = view.job
        stamp = now.strftime("%Y-%m-%d %H:%M:%S")
        existing = self.find(job)
        if existing:
            existing.last_checked_at = stamp
            if view.reason:
                existing.match_reason = view.reason
            return existing
        row = ReviewRow(
            key=job_key(job),
            source=job.source,
            source_job_id=job.source_job_id,
            url=job.url,
            company=job.company,
            title=job.title,
            location=job.location or "未知",
            status="未加入",
            first_seen_at=stamp,
            last_checked_at=stamp,
            published_at=job.published_at.strftime("%Y-%m-%d %H:%M:%S") if job.published_at else "",
            updated_at=job.updated_at.strftime("%Y-%m-%d %H:%M:%S") if job.updated_at else "",
            match_reason=view.reason,
            demo=job.demo,
        )
        self.rows.append(row)
        return row

    def add_to_review(self, view: JobView, now: datetime) -> str:
        row = self.observe(view, now)
        if row.status == "已投递":
            return "这个岗位已经是「已投递」。状态没有改。"
        if row.status == "待审核":
            return "这个岗位已经在待审核表里，没有重复添加。"
        row.status = "待审核"
        return "已加入待审核。"
