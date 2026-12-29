#!/usr/bin/env python3
"""認識一個 GitHub repo：技術、人數、檢查在哪裡跑、哪些會擋合併、怎麼合併和上線、有沒有用 AI、資料夠不夠。

只讀 GitHub，不寫入。印出來的內容給使用者確認一次，再開始量測。

  python3 project.py owner/name --out 資料夾
"""
import argparse
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from urllib.parse import quote

import gh_api
from collect import COMMITS, OTHER_CI, find_deploys, list_prs, merge_rules, read_checks, read_main, read_timeline, tidy_runs
from flow import PR_EVENTS, copied, evenly, level, main_line, not_waited, queue_places, reviews, unclear
from gh_api import ApiError, Gaps, Raw, pages, stamp, together, when
from measure import FROM_ELSEWHERE

TECH = [
    ("JavaScript／TypeScript", r"(^|/)package\.json$"), ("Python", r"(^|/)(pyproject\.toml|requirements[\w.-]*\.txt|setup\.py|Pipfile|environment\.ya?ml)$"),
    ("Go", r"(^|/)go\.mod$"), ("Rust", r"(^|/)Cargo\.toml$"), ("Java／Kotlin", r"(^|/)(pom\.xml|build\.gradle(\.kts)?)$"), (".NET", r"\.(csproj|fsproj|vbproj)$"),
    ("Ruby", r"(^|/)Gemfile$"), ("PHP", r"(^|/)composer\.json$"), ("Swift／iOS", r"\.xcodeproj/|(^|/)(Package\.swift|Podfile)$"), ("Android", r"(^|/)AndroidManifest\.xml$"),
    ("Flutter／Dart", r"(^|/)pubspec\.yaml$"), ("C／C++", r"(^|/)(CMakeLists\.txt|meson\.build|vcpkg\.json)$|\.vcxproj$"), ("Elixir", r"(^|/)mix\.exs$"), ("Scala", r"(^|/)build\.sbt$"),
    ("Unity", r"(^|/)ProjectSettings/ProjectVersion\.txt$"), ("Terraform", r"\.tf$"), ("Kubernetes／Helm", r"(^|/)(Chart\.yaml|kustomization\.ya?ml)$"),
    ("Docker", r"(^|/)(Dockerfile[\w.-]*|(docker-)?compose[\w.-]*\.ya?ml)$"),
    ("一個 repo 放多個套件", r"^(nx\.json|turbo\.json|lerna\.json|rush\.json|pnpm-workspace\.yaml|go\.work|MODULE\.bazel|WORKSPACE(\.bazel)?|pants\.toml)$"),
]
AI_FILES = r"(^|/)(CLAUDE\.md|AGENTS\.md|GEMINI\.md|\.cursorrules|\.windsurfrules|\.clinerules|copilot-instructions\.md)$|^\.(claude|agents?|codex|cursor|gemini|junie|kiro)/|^\.github/(agents|skills|instructions|prompts|chatmodes)/|(^|/)SKILL\.md$"
AI_PLACE = re.compile(r"^\.github/(?:agents|skills|instructions|prompts|chatmodes)/|^\.(?!github/)\w+/|^(?:.*/)?skills/(?=.*SKILL\.md$)")  # 一個資料夾裡有很多份時，只寫資料夾
RULE_FILES = r"^(\.github/|docs/)?(CONTRIBUTING(\.\w+)?|CODEOWNERS|TESTOWNERS|MAINTAINERS(\.\w+)?|pull_request_template(\.md|/[^/]+\.md))$"
LIKE_BOT = re.compile(r"bot\d*$|automat|machine$|[-_]ci$", re.I)  # 名稱像機器人的一般帳號，看不出來，要問
MOST = 1000  # 只是先認識專案，主線的 commit 看最近這麼多個就好
NOT_OURS = re.compile(r"(^|/)(node_modules|vendor|third_party|fixtures?|testdata|examples?)/")


def found_in(table, paths):
    """檔案裡看得到哪些，多的排前面。"""
    count = {name: sum(bool(re.search(pattern, p)) for p in paths) for name, pattern in table}
    return sorted((name for name, n in count.items() if n), key=lambda name: -count[name])


def long(secs):
    return f"{secs:.0f} 秒" if secs < 100 else f"{secs / 60:.0f} 分鐘" if secs < 6000 else f"{secs / 3600:.0f} 小時"


def names(items, most=6):
    items = list(items)
    return "、".join(items[:most]) + (f" 等 {len(items)} 個" if len(items) > most else "")


def survey(repo, start, end, raw, gaps, bots=(), branch=None):
    """回傳要給使用者看的幾行字：（標題, 內容）。"""
    info, say = gh_api.fetch(f"repos/{repo}"), []
    default = info["default_branch"]
    if info.get("fork") and info.get("parent"):
        say.append(("先確認", f"這是 {info['parent']['full_name']} 的副本（fork）。PR 和檢查通常在原本的專案，要看的可能是那一個"))
    if info.get("archived"):
        say.append(("先確認", "這個 repo 已經封存，不會再有改動"))

    # 要讀的資料
    tree = gaps.read("檔案清單", "看不出用了哪些技術", "權杖加上 Contents 的讀取權限", lambda: gh_api.fetch(f"repos/{repo}/git/trees/{quote(default, safe='')}?recursive=1"), {})
    if gaps.rows.get("檔案清單", ("",))[0] == "repo 還是空的":
        return say + [("先確認", "這個 repo 還是空的，沒有東西可以診斷")]
    paths = [f["path"] for f in tree.get("tree", []) if not NOT_OURS.search(f["path"])]
    langs = gaps.read("語言比例", "看不出主要用什麼語言", "晚點再跑一次", lambda: gh_api.fetch(f"repos/{repo}/languages"), {})
    prs, since = gaps.read("PR 清單", "看不出規模、怎麼合併、有沒有審查", "權杖加上 Pull requests 的讀取權限", lambda: list_prs(repo, start, end, 300, raw, bots), (None, start))
    known, prs = prs is not None, prs or []
    branch = branch or main_line(prs, default)
    rules = merge_rules(repo, branch, gaps, raw)
    commits, landed, since = read_main(repo, prs, branch, since, end, MOST, raw, gaps)
    merged = [p for p in prs if p["merged"] and since <= p["merged"] <= end]
    normal, robots = [p for p in merged if p["by"] != "機器人"], [p for p in merged if p["by"] == "機器人"]
    sample = evenly(normal or merged, 10)
    heads = list(dict.fromkeys(p["head"] for p in sample))
    found = dict(zip(heads, together(lambda sha: read_checks(repo, sha, raw, gaps), heads)))
    for p, events in zip(sample, together(lambda p: read_timeline(repo, p, raw, gaps, bots), sample)):
        p["events"], p["checks"] = events or [], found[p["head"]] or []
    window = f"{stamp(start)}..{stamp(end)}"
    ask = lambda more, load: gaps.read("GitHub Actions 的執行紀錄", "量不到檢查花多久、失敗幾次", "權杖加上 Actions 的讀取權限", lambda: load(f"repos/{repo}/actions/runs?created={window}{more}"), None)
    runs = tidy_runs(ask("", lambda path: pages(path, "workflow_runs", 300)) or [])
    pr_runs = sum((ask(f"&event={e}&per_page=1", gh_api.fetch) or {}).get("total_count", 0) for e in PR_EVENTS)
    outer = [c for p in sample for c in p["checks"] if not c["actions"]]
    main_runs = [r for r in runs if r["event"] == "push" and r["branch"] == branch]

    commits = commits or []
    quiet = known and not merged and not commits and COMMITS not in gaps.rows  # 這段時間沒有任何改動
    pushers = {c["user"] for c in commits}

    # 會讓後面的數字失真的，先問
    odd = [f"{login}（{n} 個）" for login, n in Counter(p["login"] for p in normal if p["by"] == "人").most_common() if n >= 3 and LIKE_BOT.search(login or "")]
    if odd:
        say.append(("先確認", f"{names(odd)}看起來像機器人，先算成一般 PR"))
    busiest, most = Counter(f"{p['merged']:%Y-%m-%d}" for p in normal).most_common(1)[0] if normal else ("", 0)
    if len(normal) >= 10 and most * 2 >= len(normal):
        say.append(("先確認", f"{len(normal)} 個 PR 裡有 {most} 個在 {busiest} 同一天合併。如果是整批匯入或趕工，這些時間不代表平常的步調"))
    doubt = unclear(prs, commits, branch, since, end)
    if doubt:
        say.append(("先確認", doubt + "。打開幾個關閉的 PR，看留言有沒有說改動已經進主線"))
    if copied(commits):
        say.append(("先確認", FROM_ELSEWHERE))

    # 規模
    days = round((end - since).total_seconds() / 86400)
    if not known:
        text = "讀不到 PR 清單"
    elif quiet:
        text = f"最近 {days} 天沒有合併任何 PR，主線也沒有 commit，看起來這段時間沒有在開發"
    elif merged:
        people, outside = {p["login"] for p in normal if p["by"] == "人"}, sum(p["outside"] for p in normal)
        text = f"最近 {days} 天合併 {len(normal)} 個 PR，" + (f"由 {len(people)} 個人開的" if people else "都是 AI 帳號開的")
        text += f"；其中 {outside} 個來自外部貢獻者" if outside else ""
        text += f"；{landed} 個在 GitHub 上顯示「關閉」，其實改動已經推上主線，所以算成合併" if landed else ""
        text += f"。另有 {len(robots)} 個是機器人自動開的（{names(Counter(p['login'] for p in robots))}），分開算" if robots else ""
    else:
        text = f"最近 {days} 天沒有合併任何 PR；主線有 {len(commits)} 個{'以上的' if len(commits) == MOST else ''} commit" + (f"，由 {len(pushers)} 個人直接推上去" if commits else "")
    say.append(("規模", text))
    share = [(k, v / sum(langs.values())) for k, v in sorted(langs.items(), key=lambda kv: -kv[1])]
    share = [(k, part) for k, part in share if part >= .05][:4]
    also = names([t for t in found_in(TECH, paths) if not set(t.split("／")) & {k for k, _ in share}], 10)
    tech = "；另外看到 ".join(filter(None, ["主要是 " + "、".join(f"{k}（{part:.0%}）" for k, part in share) if share else "", also]))
    say.append(("技術", (tech or "從檔案看不出來") + ("（檔案太多，只看到一部分）" if tree.get("truncated") else "")))

    # 檢查
    workflows = [p for p in paths if re.match(r"\.github/workflows/[^/]+\.ya?ml$", p)]
    where = [f"GitHub Actions（{len(workflows)} 個設定檔）" if workflows else "GitHub Actions"] if workflows or runs else []
    took = defaultdict(list)
    for c in outer:
        took[c["name"]].append(c["secs"])
    where += [f"別家服務回報的 {names(f'{n}（約 {long(median(v))}）' for n, v in took.items())}"] if took else []
    config = found_in(OTHER_CI, paths)
    where += [f"有 {names(config)} 的設定檔" + ("" if took else "，但最近的 PR 沒有看到它回報結果")] if config else []
    unread = {"GitHub Actions 的執行紀錄", "檔案清單"} & set(gaps.rows)
    say.append(("檢查在哪裡跑", "；".join(where) or ("讀不到" if unread else "沒有自動檢查")))
    seen = {c["name"] for p in sample for c in p["checks"]}
    if rules["checks"]:
        text = f"{names(rules['checks'])}（合併規則設定的）"
    elif seen and merged:
        skipped = not_waited(sample)
        text = "沒有設定規則。" + (f"從合併的時間推測，大家會等 {names(sorted(seen - skipped))}" + (f"；不會等 {names(sorted(skipped))}" if skipped else "") if seen - skipped else "大家多半在檢查通過之前就合併")
    elif known and not merged and not quiet and runs:
        text = "沒有設定規則。不走 PR，檢查在推上主線之後才跑"
    else:
        text = "沒有設定規則，也沒有資料可以推測"
    say.append(("會擋合併的檢查", text))

    # 合併與審查
    seen_by = Counter(login for p in sample for login in {e["login"] for e in reviews(p)})
    reviewed, by_ai = sum(bool(reviews(p)) for p in sample), sum(bool(reviews(p, "AI")) for p in sample)
    way = ["走 PR" if merged else "這段時間沒有改動，看不出來" if quiet else "不走 PR" if known else "讀不到 PR 清單"]
    way += [f"合併到 `{branch}`，不是預設的 `{default}`"] if branch != default else []
    way += [f"規則要 {rules['approvals']} 個人核准"] if rules["approvals"] else []
    lines = Counter(name for _, name in queue_places(runs, prs, {branch, default}))
    way += ["用合併佇列"] if rules["queue"] or any(r["event"] == "merge_group" for r in runs) or any(e["event"] == "added_to_merge_queue" for p in sample for e in p["events"]) \
        else [f"用合併佇列（分支 {names((f'`{name}`' for name in lines), 1)}）"] if lines else []
    way += [f"抽 {len(sample)} 個 PR 來看，{reviewed} 個有別人審查或留言" + (f"（{names(login for login, _ in seen_by.most_common())}）" if seen_by else "") + (f"，{by_ai} 個有 AI 審查" if by_ai else "")] if sample else []
    say.append(("怎麼合併", "；".join(way)))

    # 上線
    live = find_deploys(repo, runs, start, end, gaps, raw)
    if live["source"]:
        text = f"看起來是 `{live['source']}`，讀到 {len(live['times'])} 次，最近一次 {max(live['times']):%Y-%m-%d}"
        text += f"。也可能是 {names(f'`{k}`（{n} 次）' for k, n in live['others'].items())}" if live["others"] else ""
    else:
        text = "看不出來"
    say.append(("怎麼上線", text))

    # AI 與規則文件
    files = sorted({m[0] if (m := AI_PLACE.match(p)) else p for p in paths if re.search(AI_FILES, p)}, key=lambda p: (len(p), p))
    marked = sum(bool(p["ai"] or any(e["ai"] for e in p["events"] or [])) for p in normal)
    text = f"有 {names(files, 4)}" if files else "沒有看到給 AI 的說明檔"
    direct = sum(bool(c["ai"]) for c in commits)
    text += f"；合併的 PR 裡至少 {marked} 個看得出用了 AI" if marked else f"；至少 {direct} 個 commit 看得出用了 AI" if direct else "；從 PR 和 commit 看不出有沒有用 AI" if normal or commits else ""
    say.append(("AI", text))
    owners = sum(p.split("/")[-1] == "OWNERS" for p in paths) if "OWNERS" in paths else 0  # 最上層沒有的，多半是別人的程式碼帶進來的
    own_rules = [p for p in paths if re.search(RULE_FILES, p, re.I)] + ([f"OWNERS（{owners} 個資料夾各有自己的審查負責人）" if owners > 1 else "OWNERS"] if owners else [])
    say.append(("協作規則", names(own_rules) or "沒有 CONTRIBUTING、CODEOWNERS 或 PR 範本"))

    # 資料
    pushes = lambda rs: len({r["sha"] for r in rs})  # 一次推送可能跑好幾個設定檔，算一次
    on_pr = [r for r in runs if r["event"] in PR_EVENTS]
    checks = round(pr_runs * pushes(on_pr) / len(on_pr)) if on_pr else pr_runs or (len(merged) if outer else 0) or (pushes(main_runs) if not merged else 0)
    text = f"大概是**{level(len(normal), checks)}**：一般 PR {len(normal)} 個、檢查約 {checks} 次"
    say.append(("資料夠做到哪裡", text))
    say += [("讀不到", f"{what}（{why}）。{effect}。要補的話：{fix}") for what, (why, effect, fix) in gaps.rows.items()]
    return say


def main(argv=None):
    a = argparse.ArgumentParser(description="認識一個 GitHub repo（只讀）")
    a.add_argument("repo", help="owner/name，一次一個")
    a.add_argument("--out", required=True, help="輸出資料夾，不要放在 repo 裡；和 measure.py 用同一個，讀過的資料可以重用")
    a.add_argument("--days", type=float, default=90)
    a.add_argument("--until", help="結束時間，預設是現在")
    a.add_argument("--branch", metavar="分支", help="平常合併到哪個分支；自動判斷錯了才需要")
    a.add_argument("--bot", action="append", default=[], metavar="帳號", help="當成機器人的帳號；可以重複")
    args = a.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        sys.exit("repo 要寫成 owner/name，一次一個")
    end = when(args.until) if args.until else datetime.now(timezone.utc)
    end = (end if end.tzinfo else end.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    raw = Raw(gh_api.own_folder(args.out, args.repo))
    try:
        say = survey(args.repo, end - timedelta(days=args.days), end, raw, Gaps(), args.bot, args.branch)
    except ApiError as e:
        sys.exit(f"讀不到 GitHub 的資料：{e.why()}（{e}）\n確認 repo 名稱、gh 是否登入，以及這個帳號有沒有讀取權限。")
    text = "\n".join([f"# 認識 {args.repo}", "", *(f"- **{k}**：{v}" for k, v in say), ""])
    (Path(args.out) / "project.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
