#!/usr/bin/env python3
"""有上一次的診斷時，第一步先看：上次的建議做了沒有，做完之後累積的資料夠不夠看出改善，不夠的話哪一天會夠。

只讀 GitHub，不寫入。

  python3 ready.py owner/name --out 資料夾 --previous 上次的壓縮檔 --tz Asia/Taipei
  python3 ready.py owner/name --out 資料夾 --previous 上次的壓縮檔 --tz Asia/Taipei --live 1=#103 --live 2=2026-12-20 --live 3=no

第一次跑會列出上次之後改過相關檔案的 PR，用來判斷每一項建議有沒有做；判斷好了加上 --live 再跑一次，就會說夠不夠。
結果存在資料夾裡的 previous.json，measure.py 和 compare.py 會接著用。
"""
import argparse
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import gh_api
import previous
from collect import IS_PR, IS_PR_TITLE, keep_pr, list_prs, mentioned, read_main, tidy_pr
from enough import BY_KIND, HURRY, KEEP, MADE, OUTSIDE, PARTLY, PRS, PUSHES, RUNS, SETTLED, UNIT, by_hand, counted_by, days_for, lead, needed
from figures import label, quoted, table
from flow import PR_EVENTS, SOON, main_line, seconds
from gh_api import ApiError, Gaps, Raw, pages, stamp, together, when
from measure import MOST_COMMITS, MOST_PRS, local, zone
from version import VERSION, changed, order

LOOK = [".github", "docs", "CLAUDE.md", "AGENTS.md", "CONTRIBUTING.md"]  # 上次沒有說看哪裡時，流程和規則多半放在這些地方
EVENTS = {BY_KIND["PR"]: PR_EVENTS, BY_KIND["主線"]: ("push",), BY_KIND["排程"]: ("schedule",), RUNS: (None,)}


class Counted:
    """某一天之後累積了多少。GitHub 清掉的檢查，用上次存下來的補。"""

    def __init__(self, repo, prs, branch, end, raw, metrics):
        self.part = {key: metrics[key] / metrics[whole] for key, whole in PARTLY.items() if metrics.get(key) and metrics.get(whole)}
        self.repo, self.prs, self.branch, self.end, self.known = repo, [p for p in prs if p["by"] != "機器人"], branch, end, {}
        self.old, self.until = ((raw or {}).get("data") or {}).get("runs") or [], when((raw or {}).get("to"))

    def __call__(self, key, since):
        if (key, since) not in self.known:
            self.known[key, since] = self.count(key, since)
        return self.known[key, since]

    def count(self, key, since):
        if key in PARTLY:
            return int(self(PARTLY[key], since) * self.part.get(key, 0))
        if key == OUTSIDE:
            return sum(p["outside"] and since < p["created"] <= self.end for p in self.prs)
        if key == MADE:
            return sum(bool(p["merged"]) and since < p["created"] and p["merged"] <= self.end for p in self.prs)
        if key in (PRS, SETTLED):
            return sum(bool(p["merged"]) and since < p["merged"] <= self.end - (SOON if key == SETTLED else timedelta(0)) for p in self.prs)
        events, begun = EVENTS.get(key, ("push",)), max(since, self.until or since)
        mine = lambda r: since < when(r["created_at"]) <= begun and events[0] in (None, r["event"]) and (events[0] != "push" or r["head_branch"] == self.branch)
        kept = [r for r in self.old if mine(r)]
        path = lambda e: f"repos/{self.repo}/actions/runs?created={stamp(begun + timedelta(seconds=1))}..{stamp(self.end)}" + (f"&event={e}" if e else "") + (f"&branch={quote(self.branch, safe='')}" if e == "push" else "")
        try:
            if key == PUSHES:
                return len({r["head_sha"] for r in [*kept, *pages(path("push"), "workflow_runs", 1000)]})
            return len(kept) + sum(gh_api.fetch(path(e) + "&per_page=1")["total_count"] for e in events)
        except ApiError as e:
            if e.code in (403, 404):  # 沒有權限看檢查，或檢查在別家服務跑
                return len(kept)
            raise


def same_repo(old, repo):
    """改過名字的專案，GitHub 會自動轉到新的名稱。"""
    if old.lower() == repo.lower():
        return True
    try:
        return gh_api.fetch(f"repos/{old}")["full_name"].lower() == repo.lower()
    except ApiError:
        return False


def merged_at(repo, n, branch, now):
    """這個 PR 什麼時候合併的。沒有按合併按鈕、另外推上主線的也算。還沒合併就是 None。"""
    p = tidy_pr(keep_pr(gh_api.fetch(f"repos/{repo}/pulls/{n}"), repo), ())
    if not p["merged"]:
        read_main(repo, [p], branch, p["created"], now, MOST_COMMITS, Raw(), Gaps())
    return p["merged"]


def done_at(text, repo, tz, branch, now):
    """--live 的值：PR 編號、日期、時間，或 no。回傳（什麼時候做完, PR 編號）。"""
    if text.lower() in ("no", "沒做", "没做"):
        return None, []
    numbers = [int(n) for n in re.findall(r"(?:#|/pull/)(\d+)", text)]
    if numbers:
        times = []
        for n in numbers:
            try:
                times.append(merged_at(repo, n, branch, now))
            except ApiError as e:
                sys.exit(f"找不到 #{n}" if e.code == 404 else f"讀不到 #{n}：{e.why()}")
            if not times[-1]:
                sys.exit(f"#{n} 還沒合併，還不算做完")
        return max(times), numbers
    try:
        day_only = re.fullmatch(r"\d{4}-\d\d-\d\d", text)  # 不知道是當天的幾點，就從隔天算起
        return local(text + "T00:00", tz) + timedelta(days=1) if day_only else local(text, tz), []
    except ValueError:
        sys.exit(f"看不懂「{text}」。寫成 #PR編號、2026-01-31、2026-01-31T15:00，或 no")


def changes(repo, branch, since, prs, paths):
    """上次之後，哪些改動碰到這些檔案：[[日期, PR 或版本, 標題, 改到哪裡]]"""
    by_sha, rows = {p["sha"]: p for p in prs if p["merged"]}, {}
    load = lambda path: pages(f"repos/{repo}/commits?sha={quote(branch, safe='')}&path={quote(path)}&since={stamp(since)}", most=100)
    for path, commits in zip(paths, together(load, paths)):
        for c in commits:
            said, at = c["commit"]["message"], when(c["commit"]["committer"]["date"])
            title = said.split("\n")[0]
            number = by_sha[c["sha"]]["n"] if c["sha"] in by_sha else next(iter(mentioned(IS_PR, said, repo) or [int(m[1] or m[2]) for m in IS_PR_TITLE.finditer(title)]), None)
            rows.setdefault(f"#{number}" if number else c["sha"][:7], [at, by_sha[c["sha"]]["title"] if c["sha"] in by_sha else title, []])[2].append(path)
    return [[f"{at:%Y-%m-%d}", name, title, "、".join(dict.fromkeys(where))] for name, (at, title, where) in sorted(rows.items(), key=lambda kv: kv[1][0])]


def judge(goals, done, metrics, samples, count, pace, now, day):
    """每個目標夠不夠，和整體的結論。samples 是上次自己量的；count(靠什麼累積, 從什麼時候)、pace(靠什麼累積) 是累積了多少、最近每天多少。回傳（表格的列, 結論, 補充）。"""
    rows, dates, late, never, first = [], [], [], [], []
    for g in goals:
        metric, wanted = g["指標"], [str(i) for i in g.get("靠哪幾項") or done]
        ready = [i for i in wanted if done.get(i)]
        waiting = "、".join(i for i in wanted if i not in ready)
        if not ready:
            rows.append([label(metric), f"{waiting} 還沒做", "—", "—", "—", "—"])
            continue
        begun, key, own = max(done[i] for i in ready), counted_by(metric, metrics), by_hand(metric, samples)
        need, unit, about = g["需要"] if isinstance(g.get("需要"), int) else needed(metric, metrics), "筆" if own else UNIT[key], "大約 " if own or key in PARTLY else ""
        row = [label(metric), "、".join(ready) + (f"（{waiting} 還沒做）" if waiting else ""), day(begun)]
        first.append(begun)
        if own == math.inf:
            rows.append([*row, "隨時可以量", "—", "夠了"])
            continue
        have = int(own * seconds(begun, now) / 86400) if own else count(key, begun)
        coming = count(PRS, begun) if key == SETTLED else have  # 已經合併、還沒滿 7 天的，等幾天就算數
        last, enough = begun + KEEP - HURRY, have >= need
        wait = lead(key, metrics) if key == SETTLED or own is None else 0
        days = None if enough else days_for(max(0, need - coming), own or pace(key), wait if key == SETTLED else max(0, wait - seconds(begun, now) / 86400))
        when_ok = now + timedelta(days=days) if days is not None else None
        if not enough:
            late.append(last)
            (dates if when_ok and when_ok <= last else never).append(when_ok if when_ok and when_ok <= last else metric)
        rows.append([*row, f"{need} {unit}", f"{about}{have} {unit[0]}", "夠了" if enough else day(when_ok) if when_ok else "沒有在累積"])
    if not first:
        return rows, "上次的建議都還沒做，沒有改善可以比較", "問使用者要不要重新量一次現況，當成新的基準。"
    if not late:
        return rows, "夠了，可以開始診斷", ""
    more = f"{quoted(never)}照現在的速度，90 天內累積不到，下次大概還是看不出來。" if never and dates else ""
    if now >= min(late):
        return rows, "還不夠，但快滿 90 天了。建議現在就診斷", "GitHub 的檢查紀錄預設只留 90 天，再等會開始清掉。這次讀到的原始資料會留在壓縮檔裡，下次可以接著用。資料不夠的，報告會寫「還看不出來」。" + more
    if dates:
        return rows, f"還不夠。建議繼續累積，{day(max(dates))} 以後再來", f"最晚 {day(min(first) + KEEP)}，再晚 GitHub 會開始清掉檢查紀錄。想現在就診斷也可以，資料不夠的會寫「還看不出來」。" + more
    return rows, f"還不夠，而且照現在的速度，90 天內累積不到。建議 {day(min(late))} 再來", "那時候還是不夠，但可以先把資料存下來，再下一次接著用。想現在就診斷也可以，資料不夠的會寫「還看不出來」。"


def main(argv=None):
    a = argparse.ArgumentParser(description="上次的建議做了沒有，之後累積的資料夠不夠診斷（只讀）")
    a.add_argument("repo", help="owner/name，一次一個")
    a.add_argument("--out", required=True, help="輸出資料夾，不要放在 repo 裡；之後的程式用同一個")
    a.add_argument("--previous", required=True, metavar="位置", help="上次的診斷：壓縮檔、資料夾、附錄，或 GitHub 上檔案、issue 的網址")
    a.add_argument("--live", action="append", default=[], metavar="編號=什麼時候", help="上次的某一項建議什麼時候做完：#PR編號、日期、時間，或 no（沒做）；可以重複")
    a.add_argument("--tz", help="使用者的時區，例如 Asia/Taipei 或 +08:00；預設是這台電腦的時區")
    a.add_argument("--until", help="現在時間，測試用")
    args = a.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        sys.exit("repo 要寫成 owner/name，一次一個")
    tz = zone(args.tz)
    now = (local(args.until, tz) if args.until else datetime.now(timezone.utc)).astimezone(tz)
    day, out = lambda t: f"{t.astimezone(tz):%Y-%m-%d}", Path(args.out)
    gh_api.own_folder(out, args.repo)
    try:
        last = previous.read(args.previous)
    except previous.Unreadable as e:
        sys.exit(f"讀不到上一次的診斷：{e}")
    if last["repo"] and not same_repo(last["repo"], args.repo):
        sys.exit(f"上一次看的是 {last['repo']}，不是 {args.repo}，不能比較。")
    metrics, plan, options = last["metrics"] or {}, last["plan"], (last["raw"] or {}).get("options") or {}
    ideas = {str(x["編號"]): x for x in plan["建議"] if x.get("編號") is not None}
    done = {i: (local(x["做完"], tz), x.get("PR") or []) for i, x in ideas.items() if x.get("做完")}
    since = when(metrics["to"]) if metrics.get("to") else now - KEEP
    since = since if since.tzinfo else since.replace(tzinfo=tz)

    say = ["# 上一次的診斷", "", f"- 讀到 {last['name']}：版本 {last['版本']}" + (f"，期間 {metrics['from'][:10]} 到 {metrics['to'][:10]}" if metrics else "") + (f"，{metrics['資料等級']}" if metrics.get("資料等級") else "") + "。"]
    if last["版本"] != VERSION:
        moved = changed(last["版本"])
        say += [f"- 版本不同（上次 {last['版本']}，這次 {VERSION}）：" + ("上次用的比較新，請先更新到最新版。" if order(last["版本"]) > order(VERSION) else f"算法改過的有{quoted(moved)}。" if moved else "算法沒有改，數字可以照比。")
                + ("有上次的原始資料，會用這次的算法重算。" if last["raw"] else "" if not moved else "沒有上次的原始資料，不能重算，這幾項不能直接比。")]
    try:
        default = gh_api.fetch(f"repos/{args.repo}")["default_branch"]
        for text in args.live:
            name, _, value = text.partition("=")
            if ideas and name not in ideas:
                sys.exit(f"上次的建議裡沒有「{name}」。有的是：{'、'.join(ideas)}")
            done[name] = done_at(value.strip(), args.repo, tz, options.get("branch") or default, now)
        begun = min([t for t, _ in done.values() if t] + [since, now - timedelta(days=30)]).astimezone(timezone.utc)
        prs, _ = list_prs(args.repo, begun, now.astimezone(timezone.utc), MOST_PRS, Raw(), options.get("bot") or ())
        branch = options.get("branch") or main_line(prs, default)
        read_main(args.repo, prs, branch, begun, now, MOST_COMMITS, Raw(), Gaps())
        unknown = [i for i in ideas if i not in done]
        if unknown or not done:
            say += ["", "## 上次的建議", "", *(table(["編號", "做什麼", "做完了嗎"], [[i, x.get("做什麼", ""), "還不知道" if i in unknown else day(done[i][0]) if done[i][0] else "沒做"] for i, x in ideas.items()]) if ideas else ["上次的報告沒有建議清單，請從報告裡找出每一項，自己取個短的名稱。", ""])]
            paths = list(dict.fromkeys(p for i in unknown for p in ideas[i].get("看哪裡") or [])) or LOOK
            say += ["## 上次之後，改到相關檔案的", "", *table(["日期", "PR 或版本", "標題", "改到哪裡"], changes(args.repo, branch, since, prs, paths)[-60:])]
            say += ["看這些改動，判斷每一項有沒有做、什麼時候做完，再加上 `--live` 跑一次，例如 `--live 1=#103`、`--live 2=2026-01-31`、`--live 3=no`。從這裡看不出來的（例如改習慣、改 GitHub 設定），整理成一次問使用者。", ""]
            facts = None
        else:
            count = Counted(args.repo, prs, branch, now, last["raw"], metrics)
            month = max(now - timedelta(days=30), local(metrics["from"], tz) if metrics.get("from") else now - KEEP)  # 專案才剛開始時，不能除以 30 天
            pace = lambda key: count(PRS if key == MADE else key, month) / max(1, seconds(month, now) / 86400)
            if not plan["目標"]:  # 沒有目標也要看得出夠不夠
                plan["目標"] = [{"指標": "等待時間中位數（秒）", "原本": metrics.get("等待時間中位數（秒）")}]
            rows, answer, more = judge(plan["目標"], {i: t for i, (t, _) in done.items()}, metrics, {x.get("指標"): x for x in plan["自己量的"]}, count, pace, now, day)
            say += ["", "## 夠不夠", "", *table(["目標", "靠哪幾項建議", "從哪天算", "要累積", "已經有", "大約哪天夠"], rows), f"**結論：{answer}**" + (f"。{more}" if more else ""), ""]
            facts = [{"編號": i, "做什麼": ideas.get(i, {}).get("做什麼", i), "時間": t.isoformat() if t else None, "PR": numbers} for i, (t, numbers) in done.items()]
            last["最近每天"] = {key: round(n, 2) for key in UNIT if (n := pace(key))}
    except ApiError as e:
        sys.exit(f"讀不到 GitHub 的資料：{e.why()}（{e}）\n確認 repo 名稱、gh 是否登入，以及這個帳號有沒有讀取權限。")
    (out / "previous.json").write_text(json.dumps({**last, "做完": facts}, ensure_ascii=False), encoding="utf-8")
    print("\n".join(say))


if __name__ == "__main__":
    main()
