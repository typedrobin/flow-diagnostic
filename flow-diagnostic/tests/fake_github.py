"""假的 GitHub：照 GitHub 的格式回應，資料由測試自己造。不連網路，也不需要 gh。"""
import base64
import hashlib
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlparse

END = datetime(2026, 3, 31, tzinfo=timezone.utc)  # 所有測試的「現在」


def day(d, hour=2.0):
    """期間（90 天）的第 d 天。"""
    return END - timedelta(days=90 - d) + timedelta(hours=hour)


def mins(x):
    return timedelta(minutes=x)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def person(login):
    return {"login": login, "type": "Bot" if login.endswith("[bot]") else "User"}


class FakeRepo:
    """一個假的 repo。deny 是 {路徑的正規表示式: 錯誤訊息}，用來模擬沒有權限。"""

    def __init__(self, name, files=("README.md", "src/a.py"), deny=None, **info):
        self.name, self.files, self.deny = f"acme/{name}", files, deny or {}
        self.info = {"full_name": self.name, "default_branch": "main", "private": True, "fork": False, "archived": False, **info}
        self.runs, self.jobs, self.prs, self.changed, self.events = [], {}, {}, {}, {}
        self.checks, self.marks, self.deployments, self.releases, self.commits, self.caches = {}, {}, [], [], [], []
        self.rules, self.contexts, self.asked = [], [], []
        self.truncated, self.languages = False, {}  # languages 是 {語言: 位元組數}
        self.was = None  # 改名之前叫什麼
        self.patches = {}  # {(版本, 檔案): 改了哪幾行}；沒有給就是改了一行
        self.holds = {}  # {版本標籤: [(commit, 訊息)]}：比前一個版本多了哪些 commit
        self.contents, self.issues, self.reported = {}, {}, {}  # contents 是 {(分支, 路徑): 位元組}，issues 是 {編號: (內文, [留言])}，reported 是 {編號: 什麼時候回報的}

    # ---------- 造資料 ----------

    def pr(self, n, opened, merged=None, user="alice", owner="acme", base="main", changed=("src/a.py",), body="", closed=None, branch=None, head=None, role=None, title="改", draft=False):
        """開一個 PR。版本的名稱預設是 h<編號>，分支是 f<編號>。owner 不是 acme 的，是從別人的副本開的。"""
        done = merged or closed
        self.prs[n] = {"number": n, "title": title, "created_at": iso(opened), "merged_at": iso(merged), "closed_at": iso(done), "updated_at": iso(done or opened),
                       "merge_commit_sha": f"m{n}", "draft": draft, "body": body, "user": person(user), "author_association": role or ("MEMBER" if owner == "acme" else "CONTRIBUTOR"),
                       "head": {"ref": branch or f"f{n}", "sha": head or f"h{n}", "user": person(owner) if owner else None},
                       "base": {"ref": base, "user": person("acme")}}
        self.changed[n] = list(changed)
        self.events.setdefault(n, [])

    def run(self, event, branch, sha, t, jobs, wf="CI", conclusion=None, attempt=1, owner="acme", status="completed", path=None):
        """一次執行。jobs 的每一項是（名稱, 排隊秒數, 執行分鐘[, 結論[, 第幾次[, 停在哪一步]]]）。沒有成功的工作，前後各有一個成功的步驟；停在哪一步是 None 的，沒有失敗步驟的紀錄。"""
        i, made = 1000 + len(self.runs), []
        for name, queue, length, *rest in jobs:
            start = t + timedelta(seconds=queue)
            ended, nth, stuck = [*rest, *("success", 1, "跑")[len(rest):]]
            steps = [("跑", "success")] if ended == "success" else [("準備", "success"), *([(stuck, ended)] if stuck else []), ("收尾", "success")]
            made.append({"name": name, "run_attempt": nth, "conclusion": ended, "runner_name": "r1", "created_at": iso(t), "started_at": iso(start), "completed_at": iso(start + mins(length)),
                         "steps": [{"name": s, "conclusion": c, "started_at": iso(start), "completed_at": iso(start + mins(length))} for s, c in steps]})
        if conclusion is None:
            conclusion = "failure" if any(j["conclusion"] == "failure" for j in made) else "success"
        self.jobs[i] = made
        self.runs.append({"id": i, "name": wf, "path": path or f".github/workflows/{wf.lower()}.yml", "event": event, "status": status, "conclusion": conclusion if status == "completed" else None,
                          "run_attempt": attempt, "check_suite_id": i, "head_branch": branch, "head_sha": sha, "created_at": iso(t), "html_url": f"https://github.test/{i}",
                          "head_repository": {"owner": {"login": owner}} if owner else None})
        return i

    def event(self, n, name, t, user="alice", **more):
        """PR 時間軸上的一件事。審查的時間欄位叫 submitted_at，其他叫 created_at。"""
        key, who = ("submitted_at", "user") if name == "reviewed" else ("created_at", "actor")
        self.events[n].append({"event": name, key: iso(t), who: person(user), **more})

    def commit(self, n, t, message="改"):
        self.events[n].append({"event": "committed", "sha": f"h{n}", "message": message, "author": {"date": iso(t), "email": "a@b.test"}, "committer": {"date": iso(t), "email": "a@b.test"}})

    def push(self, sha, t, user="alice", message="改", changed=(), parent=None):
        """不經過合併按鈕，直接推到主線的一個 commit。parent 是上一版；沒有給就接在主線前一個後面。"""
        self.commits.append({"sha": sha, "author": person(user), "committer": person(user), "commit": {"message": message, "author": {"name": user, "email": "a@b.test"}, "committer": {"date": iso(t), "email": "a@b.test"}},
                             "files": list(changed), **({"parents": [{"sha": parent}]} if parent else {})})

    def status(self, sha, context, *states):
        """別家服務回報的狀態，照時間順序給（狀態, 時間）。"""
        self.marks.setdefault(sha, []).extend({"context": context, "state": s, "created_at": iso(t), "updated_at": iso(t)} for s, t in states)

    def check(self, sha, name, start, end, conclusion="success", app="buildkite", suite=1):
        self.checks.setdefault(sha, []).append({"name": name, "app": {"slug": app}, "check_suite": {"id": suite}, "status": "completed",
                                                "conclusion": conclusion, "started_at": iso(start), "completed_at": iso(end)})

    # ---------- 回應 ----------

    def fetch(self, path):
        from gh_api import ApiError
        self.asked.append(path)
        u = urlparse(path)
        q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        if self.was and path == f"repos/{self.was}":  # GitHub 會自動轉到新的名稱
            return self.info
        prefix = f"repos/{self.name}"
        if not (u.path == prefix or u.path.startswith(prefix + "/")):
            raise ApiError(path, "gh: Not Found (HTTP 404)")
        rest = unquote(u.path[len(prefix):])
        for pattern, message in self.deny.items():
            if re.search(pattern, rest):
                raise ApiError(path, message)
        answer = self.answer(rest, q)
        if answer is None:
            raise ApiError(path, "gh: Not Found (HTTP 404)")
        return answer

    def answer(self, rest, q):
        size, number = int(q.get("per_page", 30)), int(q.get("page", 1))

        def page(items, key=None):
            part = items[(number - 1) * size:number * size]
            return {"total_count": len(items), key: part} if key else part

        def inside(t, window):
            if window.startswith(">="):
                return t >= window[2:]
            a, b = window.split("..")
            return a <= t <= b

        if rest == "":
            return self.info
        if rest == "/languages":
            return self.languages
        if rest == "/actions/runs":
            found = [r for r in self.runs if ("created" not in q or inside(r["created_at"], q["created"])) and ("event" not in q or r["event"] == q["event"]) and ("branch" not in q or r["head_branch"] == q["branch"])]
            found.sort(key=lambda r: r["created_at"], reverse=True)
            return page(found, "workflow_runs") if (number - 1) * size < 1000 else {"total_count": len(found), "workflow_runs": []}  # 一次查詢最多給 1,000 筆
        if m := re.fullmatch(r"/actions/runs/(\d+)/jobs", rest):
            return page(self.jobs[int(m[1])], "jobs")
        if rest == "/pulls":
            return page(sorted(self.prs.values(), key=lambda p: p["updated_at"], reverse=True))
        if m := re.fullmatch(r"/pulls/(\d+)/files", rest):
            return page([{"filename": f, **({"patch": self.patches[int(m[1]), f]} if (int(m[1]), f) in self.patches else {})} for f in self.changed[int(m[1])]])
        if m := re.fullmatch(r"/issues/(\d+)/timeline", rest):
            return page(self.events[int(m[1])])
        if m := re.fullmatch(r"/commits/(\w+)/check-runs", rest):  # Actions 的工作也會出現在這裡
            own = [{"name": j["name"], "app": {"slug": "github-actions"}, "check_suite": {"id": r["id"]}, "status": "completed", "conclusion": j["conclusion"],
                    "started_at": j["started_at"], "completed_at": j["completed_at"]} for r in self.runs if r["head_sha"] == m[1] for j in self.jobs[r["id"]]]
            return page(own + self.checks.get(m[1], []), "check_runs")
        if m := re.fullmatch(r"/commits/(\w+)/statuses", rest):
            return page(self.marks.get(m[1], [])[::-1])  # 新的在前
        if rest == "/commits" or re.fullmatch(r"/commits/\w+", rest):
            found = [{"sha": p["merge_commit_sha"], "author": p["user"], "committer": {"login": "web-flow", "type": "User"}, "commit": {"message": p["title"], "committer": {"date": p["merged_at"]}}, "files": self.changed[p["number"]]}
                     for p in self.prs.values() if p["merged_at"] and p["base"]["ref"] == q.get("sha", "main") and p["merge_commit_sha"] not in {c["sha"] for c in self.commits}]
            found = sorted(found + self.commits, key=lambda c: c["commit"]["committer"]["date"])
            found = [{"parents": [{"sha": before["sha"]}] if before else [], **c} for before, c in zip([None, *found], found)][::-1]  # 新的在前
            if rest != "/commits":  # 單一個 commit，有改了哪些檔案
                return next(({**c, "files": [{"filename": f, "patch": self.patches.get((c["sha"], f), "@@ -1 +1 @@\n-舊\n+新")} for f in c["files"]]} for c in found if c["sha"] == rest.split("/")[-1]), None)
            found = [c for c in found if q.get("since", "") <= c["commit"]["committer"]["date"] <= q.get("until", "9") and ("path" not in q or any(f == q["path"] or f.startswith(q["path"].rstrip("/") + "/") for f in c["files"]))]
            return page([{k: v for k, v in c.items() if k != "files"} for c in found])
        if m := re.fullmatch(r"/pulls/(\d+)", rest):
            return self.prs.get(int(m[1]))
        if m := re.fullmatch(r"/contents/(.+)", rest):
            data = self.contents.get((q.get("ref", "main"), m[1]))
            if data is None:
                return None
            big = len(data) > 1_000_000  # 超過 1 MB 時，GitHub 不給內容，要另外用 blob 讀
            return {"type": "file", "size": len(data), "sha": hashlib.sha1(data).hexdigest(), "encoding": "none" if big else "base64", "content": "" if big else base64.encodebytes(data).decode()}
        if m := re.fullmatch(r"/git/blobs/(\w+)", rest):
            return next(({"encoding": "base64", "content": base64.encodebytes(d).decode()} for d in self.contents.values() if hashlib.sha1(d).hexdigest() == m[1]), None)
        if m := re.fullmatch(r"/compare/(.+)\.\.\.(.+)", rest):
            return None if m[2] not in self.holds else page([{"sha": sha, "commit": {"message": said}} for sha, said in self.holds[m[2]]], "commits")
        if (m := re.fullmatch(r"/issues/(\d+)", rest)) and int(m[1]) in self.reported:
            return {"number": int(m[1]), "created_at": iso(self.reported[int(m[1])])}
        if m := re.fullmatch(r"/issues/(\d+)(/comments)?", rest):
            body, comments = self.issues.get(int(m[1]), (None, None))
            return None if body is None else page([{"body": c} for c in comments]) if m[2] else {"number": int(m[1]), "body": body}
        if re.fullmatch(r"/rules/branches/(main|develop)", rest):
            return page(self.rules)
        if rest in ("/branches/main", "/branches/develop"):
            return {"name": rest.split("/")[-1], "protected": bool(self.contexts), "protection": {"enabled": bool(self.contexts), "required_status_checks": {"contexts": self.contexts, "checks": [{"context": c} for c in self.contexts]}}}
        if rest == "/git/trees/main":
            return {"truncated": self.truncated, "tree": [{"path": f, "type": "blob"} for f in self.files]}
        simple = {"/deployments": self.deployments, "/releases": self.releases}
        if rest in simple:
            return page(simple[rest])
        if rest == "/actions/caches":
            return page(self.caches, "actions_caches")
        return None


def required(*names):
    """合併規則：這幾個檢查一定要過。"""
    return {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": False, "required_status_checks": [{"context": n} for n in names]}}
