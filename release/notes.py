"""發行說明：從 CHANGELOG.md 拿出每一版的說明，檢查看不看得懂，並放到 GitHub 的發布頁。

  python3 release/notes.py check        檢查說明有沒有寫齊（開 PR 時自動執行）
  python3 release/notes.py next         印出還沒發布的修改（changes/ 裡的小檔案）
  python3 release/notes.py pr 分支       檢查這個 PR 有沒有附說明，分支是要合併進去的那一個（開 PR 時自動執行）
  python3 release/notes.py show 8       印出發布頁會看到的樣子
  python3 release/notes.py publish 檔案  發布新版，並讓發布頁和 CHANGELOG.md 一致（合併之後自動執行）

程式只擋得住缺漏和已知的行話。好不好懂，還是要照 AGENTS.md 的步驟請人讀過。
"""
import json
import os
import re
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = "flow-diagnostic/scripts/version.py"
HEAD = re.compile(r"^## (\d+(?:\.\d+)?)(?:：(.+?)（(\d{4}-\d{2}-\d{2})）)?[ \t]*$", re.M)
OLD = {"5.0"}  # 第一個版本，沒有照這個格式寫
WHAT, DO = "### 這一版有什麼不同", "### 我需要做什麼？"
NEWS, NUMBERS, TECH = "## 公告", "## 會變的數字", "## 技術紀錄"  # changes/ 小檔案的段落
SILENT, SAME = "不放公告", "沒有"
MOVED = re.compile(r"^\*\*診斷的數字會不會變\*\*：(?:不會。|會。\S)", re.M)  # 版本號是整數，看不出來，所以要寫明
SHORT = 40  # 一項改變不到這麼多字，多半只說了改什麼，沒說為什麼、有什麼差別
# 這些詞只有做這個專案的人才懂。說明裡要換成白話。看到新的行話就加進來。
JARGON = ("互撞", "一次就過", "獨立驗證", "原始資料", "重算", "算法", "指標", "基準", "占比", "主線", "落地", "閘門", "偶發失敗", "把握", "試跑", "plan.json", "metrics", "raw", "CI", "SKILL.md", "version.py")
PR = "「PR」"  # 用到 PR 時，那一版裡要有一句解釋，寫成「PR」


def split(text):
    """[(版本, 標題, 日期, 內容)]，新的在前面。"""
    found = list(HEAD.finditer(text))
    return [(m[1], m[2], m[3], text[m.end():n.start() if n else len(text)].strip()) for m, n in zip(found, found[1:] + [None])]


def bare(text):
    """拿掉網址和 `程式碼`，剩下要看得懂的字。"""
    return re.sub(r"https?://\S+|`[^`]*`", "", text)


def jargon(plain):
    return [f"「{word}」是行話，要換成白話" for word in JARGON if (re.search(rf"\b{re.escape(word)}\b", plain, re.A) if word.isascii() else word in plain)]


def lacking(title, body):
    """這一版的說明還缺什麼；不缺就是空的。"""
    out = [] if title else ["標題要寫成「## 7.0：一句話說最重要的改變（2026-12-26）」"]
    if WHAT not in body or DO not in body or body.index(WHAT) > body.index(DO):
        return out + [f"要依序有「{WHAT}」和「{DO}」"]
    start, rest = body.split(WHAT, 1)
    what, todo = rest.split(DO, 1)
    if len(start.strip()) < SHORT:
        out.append("開頭要先用幾句話說這是什麼、這一版主要改了什麼")
    items = re.split(r"^\*\*(\d+\. .+?)\*\*[ \t]*$", what, flags=re.M)[1:]
    if not items:
        out.append("每一項改變要有自己的小標題，寫成「**1. 改變是什麼**」")
    out += [f"「{name}」太短，要說以前怎樣、現在怎樣、對使用的人有什麼差別" for name, said in zip(items[::2], items[1::2]) if len(said.strip()) < SHORT]
    out += [f"「我需要做什麼？」要說{who}的人該怎麼做" for who in ("第一次用", "已經在用", "以前診斷過") if f"**{who}" not in todo]
    plain = bare(f"{title or ''}\n{body}")
    out += jargon(plain)
    if re.search(r"(?<![A-Za-z])PR(?![A-Za-z])", plain) and PR not in plain:
        out.append("用到 PR 時，要有一句話解釋「PR」是什麼")
    return out


def check(text, version):
    """整份 CHANGELOG 的問題。最上面那一版要是現在的版本。"""
    parts = split(text)
    if not parts or parts[0][0] != version:
        return [f"CHANGELOG.md 最上面要是 {version}，現在是 {parts[0][0] if parts else '空的'}"]
    out = [f"{name}：{problem}" for name, title, _, body in parts if name not in OLD for problem in lacking(title, body)]
    return out + [f"{name}：要有一行「**診斷的數字會不會變**：不會。」，或寫「會。」加上哪幾項、為什麼" for name, _, _, body in parts if "." not in name and not MOVED.search(body)]


def moved():
    """version.py 寫的 {版本: 哪些數字會變}。"""
    return runpy.run_path(str(ROOT / VERSION_FILE))["CHANGED"]


def unmatched(text, changed):
    """公告說數字會不會變，和 version.py 的紀錄對不上的版本。標錯版本時，程式比較兩次診斷不會提醒，所以在這裡擋下。"""
    noted, out = {str(k) for k, names in changed.items() if names}, []
    for name, _, _, body in split(text):
        said = MOVED.search(body)
        if "." in name or not said:
            continue
        if said[0].endswith("不會。") and name in noted:
            out.append(f"{name}：公告說診斷的數字不會變，version.py 的 CHANGED 卻有 {name} 的紀錄")
        elif not said[0].endswith("不會。") and name not in noted:
            out.append(f"{name}：公告說診斷的數字會變，version.py 的 CHANGED 卻沒有 {name} 的紀錄，看看是不是標錯版本")
    return out


def pending():
    """{檔名: 內容}：changes/ 裡還沒發布的說明。"""
    return {p.name: p.read_text(encoding="utf-8") for p in sorted((ROOT / "changes").glob("*.md")) if p.name != "README.md"}


def sections(text):
    """小檔案的（公告, 會變的數字, 技術紀錄）；段落不齊就是 None。"""
    m = re.fullmatch(rf"\s*{NEWS}[ \t]*\n(.*?)^{NUMBERS}[ \t]*\n(.*?)^{TECH}[ \t]*\n(.*)", text, re.M | re.S)
    return tuple(part.strip() for part in m.groups()) if m else None


def lacking_entry(text):
    """changes/ 的一個小檔案還缺什麼；不缺就是空的。"""
    parts = sections(text)
    if not parts:
        return [f"要依序有「{NEWS}」、「{NUMBERS}」和「{TECH}」，寫法見 changes/README.md"]
    news, numbers, tech = parts
    out = [] if len(tech) >= SHORT else ["技術紀錄太短，要說改了什麼、怎麼驗證、已知限制"]
    if numbers != SAME and not (numbers and all(re.match(r"- .+：.+", line) for line in numbers.splitlines() if line.strip())):
        out.append(f"「會變的數字」要一行一個，寫成「- 名稱：哪裡不同」；都不會變就寫「{SAME}」")
    if news != SILENT:
        if len(news) < SHORT or "以前" not in news or "現在" not in news:
            out.append(f"公告要說以前怎樣、現在怎樣、對使用的人有什麼差別；使用者感覺不到的修改，只寫「{SILENT}」")
        out += jargon(bare(news))
    return out


def check_pr(changed, before, now, left):
    """這個 PR 的問題。changed 是改到的檔案，before 和 now 是改之前和現在的版本，left 是還留著的小檔案。"""
    if before != now:
        following = str(int(before.split(".")[0]) + 1)
        if now != following:
            return [f"版本號每次發布加 1：{before} 的下一版是 {following}，不是 {now}"]
        return [f"這是發布 PR（{before} → {now}），changes/ 的小檔案整理進公告後要刪掉：{'、'.join(left)}"] if left else []
    said = any(f.startswith("changes/") and f.endswith(".md") and f != "changes/README.md" for f in changed)
    if any(f.startswith("flow-diagnostic/") for f in changed) and not said:
        return ["改了 flow-diagnostic/，要在 changes/ 加一個小檔案說明，寫法見 changes/README.md"]
    return []


def page(body, repo, version, before, commits):
    """發布頁的內容：說明，加上這一版的 PR 和完整差異。commits 是 commit 的標題，新的在前面。"""
    prs = [(m[1], m[2]) for m in (re.match(r"(.+) \(#(\d+)\)$", line) for line in commits) if m]
    out = [body.replace("\n### ", "\n## ")]
    if before:
        out += ["", "---", "", "<details>", "<summary>給想看技術細節的人</summary>", "", *(f"- {name}（[#{n}](https://github.com/{repo}/pull/{n})）" for name, n in reversed(prs)), *([""] if prs else []),
                f"[和 {before} 之間的完整差異](https://github.com/{repo}/compare/v{before}...v{version})", "", "</details>"]
    return "\n".join(out) + "\n"


def run(*command):
    return subprocess.run(command, cwd=ROOT, check=True, stdout=subprocess.PIPE, encoding="utf-8").stdout


def pages(text, repo):
    """{版本: (標題, 內容)}。還沒有標籤的，就看到現在為止。"""
    tags, parts, out = set(run("git", "tag").split()), split(text), {}
    for (version, title, _, body), older in zip(parts, parts[1:] + [None]):
        before = older[0] if older and f"v{older[0]}" in tags else None
        end = f"v{version}" if f"v{version}" in tags else "HEAD"
        commits = run("git", "log", "--format=%s", f"v{before}..{end}").splitlines() if before else []
        out[version] = (f"{version}：{title}" if title else version, page(body, repo, version, before, commits))
    return out


def publish(text, version, repo, file, gh=run):
    """新的版本就發布；已經發布過的，只有標題或內容不同時才更新。下載檔不會動。"""
    there = {r["tag_name"]: r for r in json.loads(gh("gh", "api", f"repos/{repo}/releases?per_page=100"))}
    for name, (title, body) in pages(text, repo).items():
        tag, old = f"v{name}", there.get(f"v{name}")
        if name in OLD or not old and name != version or old and (old["name"], (old["body"] or "").replace("\r\n", "\n").strip()) == (title, body.strip()):
            continue
        with tempfile.TemporaryDirectory() as folder:
            notes = Path(folder) / "notes.md"
            notes.write_text(body, encoding="utf-8")
            if old:
                gh("gh", "release", "edit", tag, "--title", title, "--notes-file", str(notes))
            else:
                gh("gh", "release", "create", tag, file, "--target", run("git", "rev-parse", "HEAD").strip(), "--title", title, "--notes-file", str(notes))
        print(f"{'更新說明' if old else '發布'}：{title}")


def stated(code):
    """version.py 寫的版本。"""
    return re.search(r'^VERSION = "(.+)"$', code, re.M)[1]


def main(argv):
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    version, waiting = stated((ROOT / VERSION_FILE).read_text(encoding="utf-8")), pending()
    repo = os.environ.get("GITHUB_REPOSITORY", "typedrobin/flow-diagnostic")
    if argv == ["check"]:
        problems = check(text, version) + unmatched(text, moved()) + [f"changes/{name}：{p}" for name, entry in waiting.items() for p in lacking_entry(entry)]
        sys.exit("發行說明還不能用：\n" + "\n".join(f"- {p}" for p in problems) if problems else print("發行說明寫齊了"))
    if argv == ["next"]:
        print(f"目前版本 {version}，還沒發布的修改有 {len(waiting)} 個")
        for name, entry in waiting.items():
            news, numbers, _ = sections(entry) or ("格式不對，請執行 check", "", "")
            print(f"\n【{name[:-3]}】\n{news}\n會變的數字：{numbers}")
    elif len(argv) == 2 and argv[0] == "pr":
        base = run("git", "merge-base", argv[1], "HEAD").strip()
        changed = run("git", "diff", "-z", "--no-renames", "--name-only", base, "HEAD").split("\0")
        problems = check_pr(changed, stated(run("git", "show", f"{base}:{VERSION_FILE}")), version, list(waiting))
        sys.exit("\n".join(problems) if problems else print("這個 PR 的說明齊了"))
    elif len(argv) == 2 and argv[0] == "show" and argv[1] in (made := pages(text, repo)):
        print("# {}\n\n{}".format(*made[argv[1]]))
    elif len(argv) == 2 and argv[0] == "publish":
        publish(text, version, repo, argv[1])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
