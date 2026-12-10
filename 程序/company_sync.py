"""把公司库同步到 GitHub。没有令牌或同步失败时，搜岗照常进行。"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from company_library import Company, dump_companies, load_companies, merge_company, same_catalog


REPO = "zhanghaichen-personal/job-application-agent"
CATALOG_PATH = "data/companies.csv"


@dataclass
class SyncResult:
    ok: bool
    message: str
    wrote: bool = False
    review: bool = False


@dataclass
class MemoryGithub:
    """测试用的仓库。主文件和待审 PR 分开存放。"""

    files: dict[str, tuple[str, str]] = field(default_factory=dict)
    prs: list[str] = field(default_factory=list)
    fail_write: bool = False

    def read(self, path: str) -> tuple[str, str] | None:
        return self.files.get(path)

    def write(self, path: str, text: str, sha: str, message: str) -> str:
        if self.fail_write:
            raise RuntimeError("同步服务暂时写不了 GitHub")
        current = self.files.get(path)
        if current and current[0] != sha:
            raise Conflict()
        new_sha = str(abs(hash(text)) % 10**10)
        self.files[path] = (new_sha, text)
        return new_sha

    def open_review(self, text: str, title: str) -> str:
        self.prs.append(title + "\n" + text)
        return "review-" + str(len(self.prs))


class Conflict(RuntimeError):
    pass


def sync_catalog(
    local: list[Company],
    github: MemoryGithub | None,
    *,
    path: str = CATALOG_PATH,
    now: datetime | None = None,
) -> tuple[list[Company], SyncResult]:
    if github is None:
        return local, SyncResult(True, "公司库没有配置同步令牌，这次只使用本地副本。")
    try:
        remote = github.read(path)
    except Exception as exc:
        return local, SyncResult(False, f"读取 GitHub 公司库失败，搜岗继续：{exc}")
    merged = list(local)
    if remote:
        remote_rows = _parse(remote[1])
        for row in remote_rows:
            merged, _state = merge_company(merged, row)
    stable = [row for row in merged if row.access != "待核"]
    pending = [row for row in merged if row.access == "待核"]
    remote_rows = _parse(remote[1]) if remote else []
    remote_stable = [row for row in remote_rows if row.access != "待核"]
    wrote = False
    review = False
    notes: list[str] = []
    if not same_catalog(stable, remote_stable):
        sha = remote[0] if remote else ""
        text = dump_companies(stable)
        try:
            github.write(path, text, sha, "更新共享公司库")
            wrote = True
            notes.append("已写回 GitHub 上的公司库")
        except Conflict:
            try:
                again = github.read(path)
                retry_rows = _parse(again[1]) if again else []
                for row in stable:
                    retry_rows, _state = merge_company(retry_rows, row)
                retry_stable = [row for row in retry_rows if row.access != "待核"]
                github.write(path, dump_companies(retry_stable), again[0] if again else "", "更新共享公司库")
                merged = retry_rows
                wrote = True
                notes.append("和另一次更新撞上了，合并后 GitHub 仍是每个公司一条")
            except Exception as exc:
                notes.append(f"写回 GitHub 失败，本地结果还在：{exc}")
        except Exception as exc:
            notes.append(f"写回 GitHub 失败，本地结果还在：{exc}")
    else:
        notes.append("公司库没有新的公开资料，没有提交")
    if pending:
        stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
        try:
            github.open_review(dump_companies(pending), f"待核公司 {stamp}")
            review = True
            notes.append(f"{len(pending)} 家主体还没核实，已交给待审，没有直接写进主文件")
        except Exception as exc:
            notes.append(f"待审没有送出，搜岗继续：{exc}")
    return merged, SyncResult(True, "。".join(notes) + "。", wrote=wrote, review=review)


def github_from_config(path: Path) -> tuple[str, object] | None:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    token = raw.get("github_token") if isinstance(raw.get("github_token"), str) else ""
    token = token.strip()
    if not token:
        return None
    repo = raw.get("github_repo") if isinstance(raw.get("github_repo"), str) else ""
    branch = raw.get("github_branch") if isinstance(raw.get("github_branch"), str) else ""
    return token, GithubContentApi(token, (repo or REPO).strip() or REPO, branch.strip())


class GithubContentApi:
    def __init__(self, token: str, repo: str, branch: str = "") -> None:
        self.token = token
        self.repo = repo
        self.branch = branch

    def read(self, path: str) -> tuple[str, str] | None:
        ref = f"?ref={self.branch}" if self.branch else ""
        status, payload = self._request("GET", f"/repos/{self.repo}/contents/{path}{ref}")
        if status == 404:
            return None
        if status >= 300 or not isinstance(payload, dict):
            raise RuntimeError(f"GitHub {status}")
        content = base64.b64decode(payload.get("content") or "").decode("utf-8")
        return str(payload.get("sha") or ""), content

    def write(self, path: str, text: str, sha: str, message: str) -> str:
        body = {
            "message": message,
            "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        }
        if sha:
            body["sha"] = sha
        if self.branch:
            body["branch"] = self.branch
        status, payload = self._request("PUT", f"/repos/{self.repo}/contents/{path}", body)
        if status == 409:
            raise Conflict()
        if status >= 300 or not isinstance(payload, dict):
            raise RuntimeError(f"GitHub {status}")
        commit = payload.get("content") if isinstance(payload.get("content"), dict) else {}
        return str(commit.get("sha") or "")

    def open_review(self, text: str, title: str) -> str:
        status, ref = self._request("GET", f"/repos/{self.repo}/git/ref/heads/main")
        if status >= 300 or not isinstance(ref, dict):
            raise RuntimeError(f"读不到 main：{status}")
        base = ((ref.get("object") or {}).get("sha")) or ""
        branch = "company-review-" + datetime.now().strftime("%Y%m%d%H%M%S")
        created, _payload = self._request(
            "POST",
            f"/repos/{self.repo}/git/refs",
            {"ref": "refs/heads/" + branch, "sha": base},
        )
        if created >= 300:
            raise RuntimeError(f"建不了待审分支：{created}")
        put, file_payload = self._request(
            "PUT",
            f"/repos/{self.repo}/contents/data/companies-pending.csv",
            {
                "message": title,
                "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
                "branch": branch,
            },
        )
        if put >= 300:
            raise RuntimeError(f"待审文件没写上：{put} {file_payload}")
        opened, pr = self._request(
            "POST",
            f"/repos/{self.repo}/pulls",
            {"title": title, "head": branch, "base": "main", "body": "主体或链接还没核实，先不要写进主公司库。"},
        )
        if opened >= 300 or not isinstance(pr, dict):
            raise RuntimeError(f"待审 PR 没打开：{opened}")
        return str(pr.get("html_url") or pr.get("number") or "")

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = Request(
            "https://api.github.com" + path,
            data=data,
            method=method,
            headers={
                "Authorization": "Bearer " + self.token,
                "Accept": "application/vnd.github+json",
                "User-Agent": "job-application-agent",
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=25) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw) if raw else {}
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"message": raw[:200]}
            return exc.code, payload


def _parse(text: str) -> list[Company]:
    from tempfile import NamedTemporaryFile

    with NamedTemporaryFile("w", encoding="utf-8", suffix=".csv", delete=False) as handle:
        handle.write(text)
        name = handle.name
    try:
        return load_companies(Path(name))
    finally:
        Path(name).unlink(missing_ok=True)
