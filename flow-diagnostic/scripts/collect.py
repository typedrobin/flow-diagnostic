"""從 GitHub 收資料，整理成同一種樣子。project.py 和 measure.py 共用。"""
import hashlib
import re
import sys
from collections import Counter, defaultdict
from datetime import timedelta
from urllib.parse import quote

import gh_api
from flow import GOOD, PR_EVENTS, UNKNOWN_AI, land, seconds
from gh_api import keep, pages, stamp, together, when

# ---------- 帳號 ----------

AI_BOT = re.compile(r"claude|copilot|codex|chatgpt|openai|devin|cursor|jules|gemini|coderabbit|qodo|codium|greptile|sourcery|sweep|windsurf|openhands|amazon-q|ellipsis", re.I)
AI_USERS = {"claude", "copilot", "cursoragent", "devin-ai-integration"}  # 帳號型別是一般使用者的 AI
AI_NAME = r"copilot|codex|chatgpt|gemini|aider|openhands|windsurf|antigravity|grok|anthropic claude|claude (code|opus|sonnet|haiku|fable|\d)|devin[ -]ai|(claude|jules)\[bot\]"  # Claude、Devin、Jules 也是人名，要有別的線索
TRAILER = r"(co-authored|co-developed|assisted|generated)-by:"
AI_TEXT = re.compile("|".join([  # 寧可漏掉，不要把人當成 AI
    r"generated (with|by) \[?(claude|codex|cursor|copilot|gemini)", r"claude\.ai/code",
    rf"{TRAILER}[^<\n]*({AI_NAME}|cursor)",
    TRAILER + r".*<(noreply@(anthropic|openai)\.com|[^>\n]*\+claude@users\.noreply\.github\.com)",  # AI 公司的其他信箱可能是員工
    r"^[ \t]*assisted-by:[ \t]*[^\s@][^@\n]*$",  # 這種標記是寫工具用的，沒有信箱
    r"generated-by:[^@\n]*\b(claude|devin|jules|gpt|llm|ai)\b[^@\n]*$",
    rf"\bwith (the )?(help|assistance|aid) of (an? )?((ai|llms?)\b|{AI_NAME})", r"\bwith (ai|llm) (help|assistance)\b",
]), re.I | re.M)
AI_WORD = re.compile(rf"{AI_BOT.pattern}|anthropic|\bgpt|antigravity|aider|grok|opencode", re.I)
SAME_AI = {"anthropic": "claude", "chatgpt": "openai", "codex": "openai", "gpt": "openai", "jules": "google", "gemini": "google", "antigravity": "google", "codium": "qodo"}  # 同一家的，算同一個 AI
AI_BRANCH = re.compile(r"(claude|codex|copilot|cursor|devin|jules|gemini)/", re.I)
BOT_USERS = {"codecov-commenter", "codecov-io", "coveralls", "claassistant", "googlebot", "bors", "rustbot", "pytorchmergebot", "mergify", "netlify", "vercel"}  # 帳號型別是一般使用者的機器人
BOT_NAME = re.compile(r"[-_](ro)?bot$|auto-?roll(er)?$|(merge|update|test|actions?|release|deploy|build|publish|sync|lint|format|label|stale|backport|triage)bot$")  # 只是名字剛好有 bot 的（例如 zaniebot）不算


def who(user, bots=()):
    """這個帳號是人、AI，還是自動化的機器人（例如自動升級套件的 dependabot）。"""
    login = (user or {}).get("login") or ""
    name = re.sub(r"\[bot\]$", "", login).lower()
    app = (user or {}).get("type") == "Bot" or login.endswith("[bot]")
    if {login, name} & set(bots):
        return "機器人"
    if name in AI_USERS or (app and AI_BOT.search(name)):
        return "AI"
    return "機器人" if app or name in BOT_USERS or BOT_NAME.search(name) else "人"


def which_ai(text):
    """文字裡的是哪一家的 AI。看得出用了 AI、看不出是哪一家的，叫「AI」。"""
    return sorted({SAME_AI.get(w.lower(), w.lower()) for w in AI_WORD.findall(text)}) or [UNKNOWN_AI]


def signed_by_ai(text):
    """文字裡有沒有寫用了 AI。回傳是哪幾家的；沒有寫就是空的。"""
    return sorted({name for m in AI_TEXT.finditer(text) for name in which_ai(m[0])})


def ai_branch(ref, login):
    """AI 工具開的分支，例如 codex/xxx。名稱和帳號相同的是那個人自己的，例如 devin-smith 開的 devin/xxx。"""
    m = AI_BRANCH.match(ref)
    return which_ai(m[1]) if m and m[1].lower() not in (login or "").lower() else []


def older(ai):
    """第四版以前只記有沒有用 AI，沒有記是哪一家的。"""
    return ai if isinstance(ai, list) else [UNKNOWN_AI] if ai else []


# ---------- 執行 ----------

RUN = {**dict.fromkeys(("id", "name", "path", "event", "status", "conclusion", "run_attempt", "check_suite_id", "head_branch", "head_sha", "created_at", "html_url"), 1), "head_repository": {"owner": {"login": 1}}}
STEP = {"name": 1, "conclusion": 1, "started_at": 1, "completed_at": 1}


def list_runs(repo, start, end, most, raw):
    """這段時間的執行，回傳（執行, 實際的開頭）。超過 most 次就只看後面那一段。"""
    path = lambda a, b: f"repos/{repo}/actions/runs?created={stamp(a)}..{stamp(b)}"
    count = lambda a, b: gh_api.fetch(path(a, b) + "&per_page=1")["total_count"]

    def windows(a, b, n):  # 一次查詢最多給 1,000 筆，超過就把時間切半
        if n <= 1000 or b - a <= timedelta(hours=1):
            return [(a, b)]
        middle = a + (b - a) / 2
        return windows(a, middle, count(a, middle)) + windows(middle, b, count(middle, b))

    def load(start):
        total = count(start, end)
        if total > most:
            start = end - (end - start) * (most / total)
            total = count(start, end)
        return [keep(r, RUN) for part in together(lambda w: pages(path(*w), "workflow_runs"), windows(start, end, total)) for r in part], start

    rows, start = raw.rows("runs", load, "id", start, lambda r, since: since <= when(r["created_at"]) <= end)
    return tidy_runs(rows), start


def tidy_runs(items):
    """整理執行的紀錄。工作流程用設定檔的路徑分辨，因為名稱可能撞名，也可能每次執行都不同。"""
    out = {}
    for r in items:
        path = (r.get("path") or r["name"] or "（未命名）").split("@")[0]
        out[r["id"]] = {"id": r["id"], "path": path, "name": r["name"] or path, "event": r["event"], "done": r["status"] == "completed", "conclusion": r["conclusion"], "attempt": r.get("run_attempt") or 1,
                        "branch": r["head_branch"], "owner": ((r.get("head_repository") or {}).get("owner") or {}).get("login"), "sha": r["head_sha"], "created": when(r["created_at"]),
                        "url": r["html_url"], "suite": r.get("check_suite_id"), "jobs": None, "pr": None, "fair": True}  # fair：不是特別挑來的，可以拿來算工作的失敗率
    names = defaultdict(set)
    for r in out.values():
        names[r["path"]].add(r["name"])
    file = lambda path: path.split("/")[-1]
    show = {path: next(iter(ns)) if len(ns) == 1 else file(path) for path, ns in names.items()}
    same = Counter(show.values())
    for r in out.values():
        r["workflow"] = show[r["path"]] + (f"（{file(r['path'])}）" if same[show[r["path"]]] > 1 else "")
    return sorted(out.values(), key=lambda r: r["created"])


def read_jobs(repo, r, raw, gaps):
    """一次執行裡真的跑過的工作。沒有分配到機器的（略過、排隊中就取消）不算。讀不到時是 None。"""
    shape = {**dict.fromkeys(("name", "run_attempt", "conclusion", "created_at", "started_at", "completed_at"), 1), "steps": [STEP]}
    load = lambda: [{**keep(j, shape), "runner_name": bool(j.get("runner_name"))} for j in pages(f"repos/{repo}/actions/runs/{r['id']}/jobs?filter=all", "jobs")]  # 機器的名稱可能是公司內部的，只記有沒有分配到
    jobs = gaps.read("執行裡的工作", "少了這幾次執行的工作時間", "晚點再跑一次", lambda: raw.fixed(f"run-{r['id']}-{r['attempt']}", load))
    if jobs is None:
        return None
    out = []
    for j in jobs:
        if not (j["started_at"] and j["completed_at"] and j["runner_name"]):
            continue
        created, start, end, attempt = when(j["created_at"]), when(j["started_at"]), when(j["completed_at"]), j["run_attempt"] or 1
        steps = [(s["name"], max(0, seconds(when(s["started_at"]), when(s["completed_at"])))) for s in j["steps"] or []
                 if s.get("started_at") and s.get("completed_at") and s["conclusion"] == "success"]
        skipped = [s["name"] for s in j["steps"] or [] if s["conclusion"] == "skipped"]  # 檢查照樣是綠燈，但這一步沒有執行
        stuck = None if j["conclusion"] in GOOD else next((s["name"] for s in j["steps"] or [] if s["conclusion"] not in (*GOOD, None)), None)  # 後面的步驟常常是跟著失敗的
        # 設定成「失敗也沒關係」的工作失敗時，整次執行仍然是成功
        ok = j["conclusion"] in GOOD or (r["conclusion"] == "success" and attempt == r["attempt"])
        out.append({"flow": r["path"], "name": j["name"], "attempt": attempt, "conclusion": j["conclusion"], "ok": ok, "start": start, "end": end,
                    "queue": max(0, seconds(created, start)), "secs": max(0, seconds(start, end)), "steps": steps, "skipped": skipped, "stuck": stuck, "actions": True})
    return out


# ---------- 撤回和修正的是哪一個 ----------

MENTION = r"(?:(?:https?://[\w.-]+/)?[\w.-]+/(?P<repo>[\w.-]+)(?:/(?:pull|issues)/|#)|#|GH-)(?P<n>\d+)"
REVERTS = re.compile(r"\W*(?:revert(?:s|ed|ing)?\b|還原|撤回|撤銷|回退|还原|撤销)", re.I)  # 標題這樣開頭的，是撤回別的改動
UNDONE = re.compile(r"\brevert(?:s|ed)?\b(?:[^\n]*?|:?\s*\[(?:(?!\n\s*\n)[\s\S])*?\]\()" + MENTION, re.I)  # 連結的文字太長時會折成好幾行
UNDO = re.compile(r"^\W*(?:This )?reverts? (?:commits? )?([0-9a-f]{7,40})\b", re.I | re.M)
BLAME = re.compile(r"\b(?:(?:regress\w*|introduced|caused|broken?|broke|bugs?|fallout)[ \t]+(?:[\w-]+[ \t]+){0,3}?(?:in|by|from|with|after)|since)[ \t]+(?:PR[ \t]*)?" + MENTION, re.I)
BLAMED = re.compile(MENTION + r"[ \t]*(?:造成|引起|引入|導致|弄壞|改壞|导致|弄坏|改坏)")


def mentioned(pattern, text, repo):
    """提到的 PR 或 issue 編號。寫明是別的 repo 的不算。"""
    own = repo.split("/")[1].lower()
    return [int(m["n"]) for m in pattern.finditer(text) if (m["repo"] or own).lower() == own]


def undone(title, own=None):
    """撤回的標題寫的是哪個 PR，沒有寫就是 None。own 是它自己的編號。

    「Revert "甲 (#12)" (#34)」是 #34 撤回 #12。引號裡有好幾個編號時看最後一個，前面的是原本標題裡的。
    """
    if not REVERTS.match(title):
        return None
    quoted = re.search(r"[\"“「'](.*)[\"”」']", title)
    inside, whole = ([int(n) for n in re.findall(r"(?:(?<![\w/-])#|\bGH-|/pull/)(\d+)", text) if int(n) != own] for text in (quoted[1] if quoted else "", title))
    return inside[-1] if inside else whole[0] if whole else None


def blamed(text, repo):
    """說明寫了是哪些 PR 造成的，例如「introduced in #12」「#12 造成的」。"""
    return [n for pattern in (BLAME, BLAMED) for n in mentioned(pattern, text, repo)]


# ---------- PR ----------

PR = {**dict.fromkeys(("number", "title", "created_at", "closed_at", "merged_at", "updated_at", "merge_commit_sha", "author_association", "draft"), 1), "user": {"login": 1, "type": 1},
      "head": {"ref": 1, "sha": 1, "user": {"login": 1}}, "base": {"ref": 1, "user": {"login": 1}}}
def list_prs(repo, start, end, most, raw, bots=()):
    """這段時間內開著或關閉的 PR，回傳（PR, 實際的開頭）。超過 most 個就只看後面那一段。"""
    def load(start):
        out, page = [], 1
        while True:
            items = gh_api.fetch(f"repos/{repo}/pulls?state=all&sort=updated&direction=desc&per_page=100&page={page}")
            out += (keep_pr(p, repo) for p in items)
            if len(items) < 100 or when(out[-1]["updated_at"]) < start:
                return out, start
            if len(out) >= most:
                return out, max(start, when(out[-1]["updated_at"]))
            page += 1

    rows, start = raw.rows("prs", load, "number", start, lambda p, since: when(p["created_at"]) <= end and (not p["closed_at"] or when(p["closed_at"]) >= since))
    return [tidy_pr(p, bots) for p in sorted(rows, key=lambda p: p["number"])], start


def keep_pr(p, repo):
    """內文不存，只記從內文看得出來的事：用了哪一家的 AI、撤回哪一個 PR 或版本、是哪個 PR 造成的。"""
    said = re.sub(r"<!--.*?-->|^[ \t]*[-*] \[ \][^\n]*", "", p.get("body") or "", flags=re.S | re.M)  # 註解和沒有勾的選項是範本的，不是作者寫的
    number = mentioned(UNDONE, said, repo) if REVERTS.match(p.get("title") or "") else []
    return {**keep(p, PR), "ai": signed_by_ai(said), "reverts": number[0] if number else None, "undo": UNDO.findall(said), "blames": blamed(said, repo), "closes": mentioned(CLOSES, said, repo)}


def tidy_pr(p, bots):
    owner, home = ((p[side].get("user") or {}).get("login") for side in ("head", "base"))
    by, insider, login = who(p.get("user"), bots), p.get("author_association") in ("OWNER", "MEMBER", "COLLABORATOR"), (p.get("user") or {}).get("login")
    return {"n": p["number"], "title": p["title"] or "", "created": when(p["created_at"]), "closed": when(p["closed_at"]), "merged": when(p["merged_at"]), "updated": when(p["updated_at"]),
            "branch": p["head"]["ref"], "owner": owner, "head": p["head"]["sha"], "sha": p["merge_commit_sha"], "base": p["base"]["ref"],
            "login": login, "by": by, "outside": bool(owner) and owner != home and not insider,
            "ai": sorted({*(which_ai(login) if by == "AI" else []), *older(p["ai"]), *ai_branch(p["head"]["ref"], login)}), "revert": bool(REVERTS.match(p["title"] or "")), "reverts": undone(p["title"] or "", p["number"]) or p["reverts"], "undo": p.get("undo") or [], "blames": p.get("blames") or [], "closes": p.get("closes") or [], "landed": False, "draft": bool(p.get("draft")),
            "docs": False, "files": None, "runs": [], "events": None, "checks": None, "others": []}


def read_timeline(repo, p, raw, gaps, bots=()):
    """PR 上發生過的事：審查、留言、轉草稿、進合併佇列、關閉、改成對著別的分支。只記時間、誰做的、看的是哪個版本、提交是不是把別的分支併進來，不存內容。讀不到時是 None。nth 是原本的順序。"""
    wanted = ("reviewed", "commented", "ready_for_review", "convert_to_draft", "added_to_merge_queue", "committed", "head_ref_force_pushed", "closed", "base_ref_changed", "automatic_base_change_succeeded")

    def load():
        out = []
        for e in pages(f"repos/{repo}/issues/{p['n']}/timeline"):
            if e.get("event") in wanted:
                user = e.get("user") or e.get("actor") or {}
                at = e.get("submitted_at") or e.get("created_at") or (e.get("committer") or {}).get("date")
                out.append({"event": e["event"], "at": at, "user": {k: user.get(k) for k in ("login", "type")}, "state": (e.get("state") or "").lower(), "ai": signed_by_ai(e.get("message") or ""), "merge": len(e.get("parents") or []) > 1,
                            "sha": e.get("commit_id") if e["event"] == "reviewed" else e.get("sha")})
        return [e for e in out if e["at"]]

    stamp = f"{p['updated']:%Y%m%d%H%M%S}"
    events = gaps.read("PR 的時間軸", "量不到草稿、等審查和來回修改的時間", "權杖加上 Issues 和 Pull requests 的讀取權限", lambda: raw.fixed(f"pr-{p['n']}-{stamp}", load))
    return None if events is None else sorted(({**e, "at": when(e["at"]), "by": who(e["user"], bots), "login": e["user"]["login"], "ai": older(e["ai"]) or (which_ai(e["user"]["login"]) if who(e["user"], bots) == "AI" else []), "sha": e.get("sha"), "merge": e.get("merge", False), "nth": i} for i, e in enumerate(events)), key=lambda e: e["at"])


def read_files(repo, p, raw, gaps):
    """PR 改了哪些檔案。讀不到時是 None。"""
    load = lambda: [f["filename"] for f in pages(f"repos/{repo}/pulls/{p['n']}/files")]
    return gaps.read("PR 改動的檔案", "分不出只改文件的 PR", "權杖加上 Pull requests 的讀取權限", lambda: raw.fixed(f"files-{p['n']}-{p['head'][:12]}", load), None)


def read_lines(repo, p, raw, gaps):
    """PR 每個檔案改到哪幾行：{檔案: {"寫": 新寫的, "碰": 刪掉的和旁邊三行}}。只記每一行的代號，不存程式內容。太短的行到處都有，不記；GitHub 沒有給內容的檔案是 None。"""
    def lines(patch):
        out = {"寫": set(), "碰": set()}
        for line in patch.split("\n"):
            if line[:1] in ("+", "-", " ") and len(line[1:].strip()) >= 8:
                out["寫" if line[0] == "+" else "碰"].add(hashlib.sha1(" ".join(line[1:].split()).encode()).hexdigest()[:12])
        return {k: sorted(v) for k, v in out.items()}
    load = lambda: {f["filename"]: lines(f["patch"]) if f.get("patch") else None for f in pages(f"repos/{repo}/pulls/{p['n']}/files")}
    return gaps.read("PR 改了哪幾行", "分不出返工的候選哪些比較可能", "權杖加上 Pull requests 的讀取權限", lambda: raw.fixed(f"lines-{p['n']}-{p['head'][:12]}", load), None)


def read_reported(repo, n, raw, gaps):
    """這張票是什麼時候開的。讀不到時是 None。"""
    return when(gaps.read("票開的時間", "看不出問題是不是早就有人回報", "權杖加上 Issues 的讀取權限", lambda: raw.fixed(f"issue-{n}", lambda: gh_api.fetch(f"repos/{repo}/issues/{n}")["created_at"]), None))


# ---------- 主線的 commit ----------

COMMITS = "主線的 commit"
IS_PR = re.compile(r"(?:^(?:PR-URL|Pull[ -]Request resolved|GitHub-Pull-Request|COPYBARA_INTEGRATE_REVIEW)[ \t]*[:=][ \t]*|\bPR Close[ \t]+)" + MENTION, re.I | re.M)  # 推上主線的程式會寫是哪個 PR
IS_PR_TITLE = re.compile(r"^(?:Merge pull request|(?:Auto|Rollup) merge of) #(\d+)|\(#(\d+)\)\s*$")
CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?[ \t]+" + MENTION, re.I)
COPIED = re.compile(r"^(GitOrigin-RevId|PiperOrigin-RevId|fbshipit-source-id|COPYBARA_\w+)[ \t]*[:=]", re.M)  # 從別的地方匯出來的


def keep_commit(c, repo):
    """提交訊息不存，只記看得出來的事：是哪個 PR、關掉哪些編號、撤回哪個版本、是不是從別處匯出的、用了哪一家的 AI。"""
    said, parents, user = c["commit"].get("message") or "", c.get("parents") or [], c.get("author") or {}
    title = said.split("\n", 1)[0]
    own = mentioned(IS_PR, said, repo) or [int(next(filter(None, m.groups()))) for m in IS_PR_TITLE.finditer(title)]
    looks = bool(REVERTS.match(title))
    number = [n for n in mentioned(UNDONE, said.partition("\n")[2], repo) if n not in own] if looks else []
    return {"sha": c["sha"], "at": c["commit"]["committer"]["date"], "parent": parents[0]["sha"] if parents else None, "user": user.get("login") or (c["commit"].get("author") or {}).get("name"),
            "button": (c.get("committer") or {}).get("login") == "web-flow", "pr": own[-1] if own else None, "closes": mentioned(CLOSES, said, repo),
            "revert": looks, "reverts": undone(title, own[-1] if own else None) or next(iter(number), None), "undo": UNDO.findall(said), "copied": bool(COPIED.search(said)), "ai": signed_by_ai(said)}


def list_commits(repo, branch, start, end, most, raw):
    """這段時間主線的 commit，舊的在前，回傳（commit, 實際的開頭）。超過 most 個就只看後面那一段。line 是主線真的停過的版本，不是跟著合併一起進來的。"""
    def load(start):
        rows = [keep_commit(c, repo) for c in pages(f"repos/{repo}/commits?sha={quote(branch, safe='')}&since={stamp(start)}", most=most)]
        by_sha, line, at = {c["sha"]: c for c in rows}, set(), rows[0]["sha"] if rows else None
        while at in by_sha:
            line.add(at)
            at = by_sha[at]["parent"]
        return [{**c, "line": c["sha"] in line} for c in rows], max(start, when(rows[-1]["at"])) if len(rows) >= most else start

    rows, start = raw.rows(f"commits {branch}", load, "sha", start, lambda c, since: since <= when(c["at"]) <= end)
    return sorted(({**c, "at": when(c["at"])} for c in reversed(rows)), key=lambda c: c["at"]), start


def read_main(repo, prs, branch, start, end, most, raw, gaps):
    """讀主線的 commit，並認出已經推上主線的 PR。回傳（commit, 認出幾個, 實際的開頭）；讀不到時，前兩個是 None。"""
    commits, covered = gaps.read(COMMITS, "認不出已經推上主線、GitHub 卻顯示「關閉」的 PR，也看不到沒有經過 PR 的改動", "權杖加上 Contents 的讀取權限", lambda: list_commits(repo, branch, start, end, most, raw), (None, start))
    landed = None if commits is None else land(prs, commits, branch)
    return commits, landed, max(start, covered) if landed else start  # 沒有這種 PR 的專案，commit 少讀一些沒有關係


# ---------- 檢查與規則 ----------

OTHER_CI = [
    ("CircleCI", r"^\.circleci/"), ("Travis CI", r"^\.travis\.yml$"), ("Jenkins", r"(^|/)Jenkinsfile"), ("Azure Pipelines", r"(^|/)azure-pipelines([\w.-]*|/.+)\.ya?ml$|^\.azure(-pipelines|/pipelines)/.+\.ya?ml$|^eng/pipelines/.+\.ya?ml$"),
    ("Buildkite", r"^\.buildkite/"), ("GitLab CI", r"^\.gitlab-ci\.yml$"), ("Bitbucket Pipelines", r"^bitbucket-pipelines\.yml$"), ("AppVeyor", r"^\.?appveyor\.yml$"), ("Drone", r"^\.drone\.yml$"),
    ("Cirrus CI", r"^\.cirrus\.yml$"), ("Google Cloud Build", r"^cloudbuild\.ya?ml$"), ("AWS CodeBuild", r"(^|/)buildspec\.ya?ml$"), ("Bitrise", r"^bitrise\.yml$"), ("Codemagic", r"^codemagic\.ya?ml$"),
    ("Semaphore", r"^\.semaphore/"), ("LUCI", r"^\.ci\.yaml$"),
]
CI_FILES = re.compile("|".join([r"^\.github/(workflows|actions)/", *(pattern for _, pattern in OTHER_CI)]))  # 改到這些，檢查就可能不一樣


def real_edit(f):
    """有沒有改到註解和空行以外的東西。GitHub 沒有給內容的（例如檔案太大），當成有改。"""
    lines = [x[1:].strip() for x in (f.get("patch") or "+?").split("\n") if x.startswith(("+", "-"))]
    return any(x and not x.startswith("#") for x in lines)


def list_edits(repo, branch, start, end, raw, bots=()):
    """這段時間主線上改過 GitHub Actions 設定檔的 commit，最近 60 個，附上改了哪些設定檔（只改註解的不算）。直接推上主線的，只有這裡看得到。"""
    load = lambda start: ([keep_commit(c, repo) for c in pages(f"repos/{repo}/commits?sha={quote(branch, safe='')}&path=.github/workflows&since={stamp(start)}&until={stamp(end)}", most=60)], start)
    rows, _ = raw.rows(f"edits {branch}", load, "sha", start, lambda c, since: since <= when(c["at"]) <= end)
    files = lambda c: raw.fixed(f"commit-{c['sha'][:12]}", lambda: [f["filename"] for f in gh_api.fetch(f"repos/{repo}/commits/{c['sha']}").get("files") or [] if CI_FILES.search(f["filename"]) and real_edit(f)])
    return [{**c, "at": when(c["at"]), "by": who({"login": c["user"]}, bots), "files": changed} for c, changed in zip(rows, together(files, rows))]


RULE = {"type": 1, "parameters": {"required_status_checks": [{"context": 1}], "required_approving_review_count": 1}}
BRANCH = {"protection": {"required_status_checks": {"contexts": 1, "checks": [{"context": 1}]}}}


def read_checks(repo, sha, raw, gaps):
    """一個版本上的所有檢查，包含別家服務回報到 GitHub 的。每一次回報各一筆。讀不到時是 None。"""
    def load():
        rows, marks = [], defaultdict(list)
        for c in pages(f"repos/{repo}/commits/{sha}/check-runs?filter=all", "check_runs"):
            app = (c.get("app") or {}).get("slug") or ""
            suite = f"/{(c.get('check_suite') or {}).get('id')}" if app == "github-actions" else ""  # 兩個設定檔可能有同名的工作
            rows.append([app + suite, c["name"], c["started_at"], c["completed_at"], c["conclusion"]])
        for s in pages(f"repos/{repo}/commits/{sha}/statuses"):
            marks[s["context"]].append((s["created_at"], s["state"]))
        for context, states in marks.items():  # 狀態只有時間點：從 pending 到下一個結果算一次
            begun = None
            for at, state in sorted(states):
                if state == "pending":
                    begun = begun or at
                else:
                    rows.append(["status", context, begun, at, "success" if state == "success" else "failure"])
                    begun = None
        return rows

    rows = gaps.read("別家服務的檢查結果", "看不到在 GitHub Actions 以外跑的檢查，等待時間可能少算", "權杖加上 Checks 和 Commit statuses 的讀取權限",
                     lambda: raw.fixed(f"checks-{sha}", load, done=lambda rows: all(end for *_, end, _ in rows)))
    if rows is None:
        return None
    out = []
    for flow, name, start, end, conclusion in rows:
        if end:
            start, end = when(start or end), when(end)
            out.append({"flow": flow, "name": name, "attempt": 1, "conclusion": conclusion, "ok": conclusion in GOOD, "start": start, "end": end, "queue": None, "secs": max(0, seconds(start, end)),
                        "steps": [], "skipped": None, "stuck": None, "actions": flow.startswith("github-actions")})
    return out


def merge_rules(repo, branch, gaps, raw):
    """合併規則：哪些檢查一定要過、要幾個人核准、有沒有合併佇列。新舊兩種設定都看。"""
    ref, fix = quote(branch, safe=""), "請有管理權限的人確認設定"
    rules = gaps.read("合併規則", "不確定哪些檢查會擋合併，改用合併的時間推測", fix, lambda: raw.latest("rules", lambda: [keep(r, RULE) for r in pages(f"repos/{repo}/rules/branches/{ref}")]), [])
    old = gaps.read("主線保護設定", "不確定哪些檢查會擋合併，改用合併的時間推測", fix, lambda: raw.latest("branch", lambda: keep(gh_api.fetch(f"repos/{repo}/branches/{ref}"), BRANCH)), {})
    need = ((old.get("protection") or {}).get("required_status_checks")) or {}
    names, approvals, queue = list(need.get("contexts") or []) + [c["context"] for c in need.get("checks") or []], 0, False
    for r in rules:
        more = r.get("parameters") or {}
        if r["type"] == "required_status_checks":
            names += [c["context"] for c in more.get("required_status_checks") or []]
        elif r["type"] == "pull_request":
            approvals = max(approvals, more.get("required_approving_review_count") or 0)
        elif r["type"] == "merge_queue":
            queue = True
    return {"checks": list(dict.fromkeys(names)), "approvals": approvals, "queue": queue}


# ---------- 上線 ----------

DEPLOY = re.compile(r"deploy|release|publish|rollout|上線|部署|發布|發佈", re.I)
NOT_REAL = re.compile(r"preview|staging|\bstage\b|sandbox|\bdev\b|\bqa\b|test|draft|dry.?run|notes|please|prepare|pre-?release|\bbump\b|\bdocs?\b|預覽|測試|準備|文件", re.I)
DEPLOYED, RELEASED = dict.fromkeys(("environment", "created_at", "production_environment"), 1), dict.fromkeys(("tag_name", "published_at", "draft", "prerelease"), 1)
REAL_PLACE = re.compile(r"prod|live|github-pages|正式", re.I)


MOST_VERSIONS, MOST_INSIDE = 60, 400  # 核對版本的內容時，最多看幾個版本、每個版本最多幾個 commit


def read_versions(repo, prs, start, end, raw, gaps):
    """每個 PR 第一次出現在哪個發布版本：{PR: 發布的時間}，還沒發布的不在裡面。看每個版本比前一個多了哪些 commit。核對不了就是 None。"""
    rows = gaps.read("發布版本", "量不到用發布版本（Releases）上線的時間", "權杖加上 Contents 的讀取權限", lambda: raw.latest("releases", lambda: [keep(x, RELEASED) for x in pages(f"repos/{repo}/releases", most=300)]), [])
    rows = sorted((v for v in rows if v.get("published_at") and not v.get("draft") and not v.get("prerelease")), key=lambda v: v["published_at"])
    pairs = [(a, b) for a, b in zip(rows, rows[1:]) if start <= when(b["published_at"]) <= end]
    if not pairs or len(pairs) > MOST_VERSIONS or any(not v.get("tag_name") for pair in pairs for v in pair):
        return None

    def inside(pair):
        a, b = (quote(v["tag_name"], safe="") for v in pair)
        load = lambda: [[c["sha"], next((int(next(filter(None, m.groups()))) for m in IS_PR_TITLE.finditer(((c.get("commit") or {}).get("message") or "").split("\n", 1)[0])), None)]
                        for c in pages(f"repos/{repo}/compare/{a}...{b}", "commits", most=MOST_INSIDE + 1)]
        return gaps.read("版本的內容", "上線時間只能照時間先後推算，可能偏短", "確認版本的標籤還在", lambda: raw.fixed("version-" + hashlib.sha1(f"{a}...{b}".encode()).hexdigest()[:16], load), None)

    found = together(inside, pairs)
    if any(x is None or len(x) > MOST_INSIDE for x in found):
        return None
    by_sha, by_number, out = {p["sha"]: p for p in prs if p["merged"]}, {p["n"]: p for p in prs if p["merged"]}, {}
    for (_, version), commits in zip(pairs, found):
        at = when(version["published_at"])
        for sha, n in commits:
            p = by_sha.get(sha) or by_number.get(n)
            if p and p["merged"] <= at:
                out.setdefault(p["n"], at)
    first = when(pairs[0][0]["published_at"])
    for p in by_number.values():  # 比最早能核對的版本更早合併的，照時間算
        if p["merged"] <= first and first >= start:
            out.setdefault(p["n"], first)
    return out


def find_deploys(repo, runs, start, end, gaps, raw, choice=None, sure_of_it=True):
    """什麼時候上線。依序看：正式環境的部署紀錄、名稱像部署的工作流程、發布版本。choice 是使用者指定的來源；沿用上次的指定時，這段時間可能剛好沒有上線，不算打錯。"""
    if choice == "none":
        return {"source": None, "times": [], "others": {}}
    places, flows, sure = defaultdict(list), defaultdict(list), set()
    for d in gaps.read("部署紀錄", "量不到用 GitHub 部署紀錄（Deployments）上線的時間", "權杖加上 Deployments 的讀取權限", lambda: raw.latest("deployments", lambda: [keep(x, DEPLOYED) for x in pages(f"repos/{repo}/deployments", most=1000)]), []):
        places["env:" + d["environment"]].append(when(d["created_at"]))
        if d.get("production_environment") or REAL_PLACE.search(d["environment"]):
            sure.add("env:" + d["environment"])
    for r in runs:
        if r["event"] not in (*PR_EVENTS, "merge_group") and r["conclusion"] == "success":
            flows["workflow:" + r["workflow"]].append(r["created"])
    versions = {"releases": [when(v["published_at"]) for v in gaps.read("發布版本", "量不到用發布版本（Releases）上線的時間", "權杖加上 Contents 的讀取權限", lambda: raw.latest("releases", lambda: [keep(x, RELEASED) for x in pages(f"repos/{repo}/releases", most=300)]), [])
                             if v.get("published_at") and not v.get("draft") and not v.get("prerelease")]}
    likely = [*sorted(sure), *(k for k in places if k not in sure and not NOT_REAL.search(k)),
              *sorted((k for k in flows if DEPLOY.search(k) and not NOT_REAL.search(k)), key=lambda k: -len(flows[k])), "releases"]
    every = {k: ts for k, ts in ((k, sorted(t for t in ts if start <= t <= end)) for k, ts in {**places, **flows, **versions}.items()) if ts}
    if choice and choice not in every and sure_of_it:
        sys.exit(f"這段時間沒有「{choice}」。看得到的有：{'、'.join(every) or '（沒有）'}")
    found = [k for k in likely if k in every]
    source = choice or (found[0] if found else None)
    return {"source": source, "times": every.get(source, []), "others": {k: len(every[k]) for k in found if k != source}}
