#!/usr/bin/env python3
"""判斷這次該看哪個 repo。看目前的資料夾和 skill 檔案的位置決定，不靠猜。

- 目前的資料夾是 GitHub 專案 → 就看它，不必問。skill 裝在哪裡都一樣。
- 目前不在任何 git 專案裡，但 skill 裝在某個 repo 裡（repo/.工具名稱/skills/，例如 .claude、.agents）→ 看那個 repo。
- 其他情況要問：不在專案裡、一個資料夾放了好幾個專案、來源不在 GitHub、看不出是哪個 repo，
  或目前的 git 專案就是家目錄（通常是備份設定檔，不是要診斷的專案）。

輸出 JSON。ask 為 true 時要問使用者，why 是原因，candidates 是可以當選項的 repo。level 是 skill 裝在 repo 裡（project）還是其他地方（global）。
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# 不解析符號連結：要看的是「從哪裡被呼叫」，不是檔案實際存放的位置
SKILL = Path(os.path.abspath(__file__)).parent.parent


def git(cwd, *args):
    try:
        r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return None
    return r.stdout.strip() or None if r.returncode == 0 else None


def ssh_host(name):
    """ssh 設定裡的別名（例如 github-work）真正連到哪裡；查不到就回傳原來的名稱。"""
    if not re.fullmatch(r"\w[\w.-]*", name):
        return name
    try:
        r = subprocess.run(["ssh", "-G", name], capture_output=True, text=True, encoding="utf-8", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return name
    m = re.search(r"^hostname (\S+)$", r.stdout, re.M)
    return m[1] if m else name


def on_github(url):
    """遠端網址在 GitHub 上是哪個 repo。回傳（owner/name, ""），或（None, 看不出來的原因）。"""
    m = re.match(r"(?P<how>\w+)://(?:[^@/]*@)?(?P<host>[^/:]+)(?::\d+)?/(?P<path>.+)", url) or re.match(r"(?:[^@/:]+@)?(?P<host>[^/:]{2,}):(?P<path>[^/].*)", url)
    if not m:
        return None, "遠端不是網路上的位置" if url else "沒有設定遠端"
    host, path = m["host"].lower(), re.sub(r"(\.git)?/*$", "", m["path"])
    if host in ("127.0.0.1", "localhost") and path.startswith("git/"):  # 雲端環境的代理
        host, path = "github.com", path[4:]
    if m.groupdict().get("how", "ssh").lower() == "ssh" and not host.endswith("github.com"):
        host = ssh_host(m["host"]).lower()
    if host in ("www.github.com", "ssh.github.com"):
        host = "github.com"
    if host not in ("github.com", os.environ.get("GH_HOST", "").lower()):
        return None, f"來源是 {host}，不是 GitHub。如果是公司自己的 GitHub，先把環境變數 GH_HOST 設成 {host}"
    return (path, "") if re.fullmatch(r"[\w.-]+/[\w.-]+", path) else (None, "遠端的網址看不出是哪個 repo")


def repo_at(path):
    """path 所在的 git 專案，以及它在 GitHub 上的 owner/name；不是 git 專案就回傳 None。"""
    root = git(path, "rev-parse", "--show-toplevel")
    if not root:
        return None
    remotes = (git(root, "remote") or "").split()
    main = "origin" if "origin" in remotes else remotes[0] if len(remotes) == 1 else ""
    repo, why = on_github(git(root, "remote", "get-url", main) or "" if main else "")
    others = [on_github(git(root, "remote", "get-url", r) or "")[0] for r in remotes if r != main] if not repo else []
    return {"root": root, "repo": repo, "why": why, "others": [r for r in others if r]}


def norm(path):
    return os.path.normcase(os.path.abspath(str(path)))


def installed_in():
    """skill 裝在哪個 repo 裡；不是裝在 repo 裡就回傳 None。"""
    skills, tool = SKILL.parent, SKILL.parent.parent
    if skills.name != "skills" or not tool.name.startswith("."):
        return None
    # 家目錄本身也可能是 git 專案（例如備份設定檔），但放在那裡的是全域 skill
    personal = [os.environ[k] for k in ("CLAUDE_CONFIG_DIR", "CODEX_HOME") if os.environ.get(k)]
    if norm(tool.parent) == norm(Path.home()) or norm(tool) in map(norm, personal):
        return None
    return repo_at(tool.parent)


def below(cwd):
    """cwd 下一層的 repo。雲端會把多個 repo 放在同一層，這時 cwd 本身不是 repo。"""
    children = sorted(p for p in Path(cwd).iterdir() if (p / ".git").exists())
    return [r for r in map(repo_at, children[:10]) if r]


def decide(cwd):
    home, here = installed_in(), repo_at(cwd)
    names = [name for r in ([here] if here else below(cwd)) for name in ([r["repo"]] if r["repo"] else r["others"])]
    result = {"level": "project" if home else "global", "ask": True, "repo": None, "root": None, "candidates": names}
    at_home = here and norm(os.path.realpath(here["root"])) == norm(os.path.realpath(Path.home()))
    pick, why = (here, "目前的資料夾就是這個 repo") if here else (home, "目前不在任何 repo 裡，skill 裝在這個 repo")
    if pick and pick["repo"] and not at_home:
        return {**result, "ask": False, "repo": pick["repo"], "root": pick["root"], "candidates": [], "why": why}
    if home and home["repo"]:
        names.append(home["repo"])
    if at_home and here["repo"]:
        result["why"] = "目前的 repo 是家目錄，通常是備份設定檔用的"
    elif pick:
        result["why"] = f"{'目前的 repo' if here else 'skill 所在的 repo'}{pick['why']}"
    else:
        result["why"] = "目前的資料夾裡有好幾個 repo" if len(names) > 1 else "目前的資料夾不是 GitHub 專案"
    return result


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(decide(os.getcwd()), ensure_ascii=False, indent=2))
