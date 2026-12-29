"""讀 GitHub 的共用函式。只讀，不寫入。

用已登入的 gh，或環境變數 GITHUB_TOKEN。只用 Python 標準函式庫（3.9 以上）。
公司自己架的 GitHub：gh 看環境變數 GH_HOST，沒有 gh 時看 GITHUB_API_URL。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

GH = shutil.which("gh")


class ApiError(Exception):
    def __init__(self, path, text):
        self.path, self.text = path.split("?")[0], text
        code = re.search(r"HTTP (\d{3})", text)
        self.code = int(code[1]) if code else None
        super().__init__(f"{self.path}：{text[:300]}")

    @property
    def limited(self):
        return self.code == 429 or "rate limit" in self.text.lower()

    @property
    def used_up(self):
        """這個小時的次數用完了，等幾秒沒有用；「secondary rate limit」是太快，等一下就好。"""
        return self.limited and "secondary" not in self.text.lower() and self.code != 429

    @property
    def not_in_plan(self):
        return "upgrade to" in self.text.lower()

    def why(self):
        if self.limited:
            return "GitHub 這個小時的查詢次數用完了"
        if self.not_in_plan:
            return "這個方案沒有這個功能"
        if "上一次沒有存下來" in self.text:
            return "上一次沒有存下來"
        return {401: "沒有登入，或登入已經失效", 403: "沒有權限", 404: "不存在，或沒有權限看", 409: "repo 還是空的", 410: "這個功能關掉了"}.get(self.code, self.text[:120] or "連不上")


def fetch(path):
    """讀一個 GitHub API 路徑。暫時性的錯誤重試；沒有權限、不存在、次數用完就直接報錯。"""
    for wait in (0, 2, 5, 15, 60):
        time.sleep(wait)
        if GH:
            r = subprocess.run([GH, "api", path], capture_output=True, text=True, encoding="utf-8")
            if r.returncode == 0:
                return json.loads(r.stdout)
            error = ApiError(path, (r.stderr or r.stdout).strip())
        else:
            request = urllib.request.Request(os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/") + "/" + path, headers={"User-Agent": "measure.py"})
            token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
            if token:
                request.add_header("Authorization", "Bearer " + token)
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    return json.load(response)
            except urllib.error.HTTPError as e:
                error = ApiError(path, f"HTTP {e.code} {e.read()[:300].decode('utf-8', 'replace')}")
            except urllib.error.URLError as e:
                error = ApiError(path, str(e.reason))
        if error.used_up or (error.code in (401, 403, 404, 409, 410, 422) and not error.limited) or (wait == 15 and not error.limited):
            break
    raise error


def pages(path, key=None, most=None):
    """逐頁讀到底，或讀到 most 筆。自己翻頁，因為自動翻頁中途停掉時不會報錯。"""
    out, page = [], 1
    while True:
        data = fetch(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        items = data[key] if key else data
        out += items
        if len(items) < 100 or (most and len(out) >= most):
            return out[:most]
        page += 1


def keep(item, shape):
    """只留 shape 列出來的欄位。沒列的（電子郵件、內文、網址……）不會存下來。"""
    return {k: keep(item[k], more) if isinstance(more, dict) and isinstance(item.get(k), dict) else [keep(x, more[0]) for x in item.get(k) or []] if isinstance(more, list) else item.get(k) for k, more in shape.items()}


class Raw:
    """讀到的原始資料，會跟著報告書一起交出去。GitHub 的檢查紀錄預設只留 90 天，下次要重算就靠它。

    folder：存檔的資料夾，中斷後可以接著讀。old：上一次留下來的，GitHub 已經清掉的只剩這裡有。online=False：不連 GitHub，只靠 old 重算。
    """

    def __init__(self, folder=None, old=None, online=True):
        self.folder, self.old, self.online, self.used = folder, old or {}, online, {}

    def ask(self, name, load):
        if self.online:
            return load()
        if name in self.old:
            return self.old[name]
        raise ApiError(name, "上一次沒有存下來（HTTP 404）")

    def fixed(self, name, load, done=lambda data: True):
        """不會再變的（例如一次執行裡的工作），讀過就重用。done 說還沒結束的就不存。"""
        file = self.folder / f"{name}.json" if self.folder else None
        if name in self.used:
            return self.used[name]
        if file and file.exists():
            data = json.loads(file.read_text(encoding="utf-8"))
        elif name in self.old:
            data = self.old[name]
        else:
            data = self.ask(name, load)
            if not done(data):
                return data
            if file:  # 先寫暫存檔再改名，中斷時不會留下寫到一半的檔案
                half = file.with_suffix(".tmp")
                half.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                os.replace(half, file)
        self.used[name] = data
        return data

    def latest(self, name, load):
        """會變的（例如合併規則），每次診斷重讀一次。"""
        if name not in self.used:
            self.used[name] = self.ask(name, load)
        return self.used[name]

    def rows(self, name, load, key, start, inside):
        """清單，回傳（清單, 實際的開頭）。這次讀到的，加上 GitHub 已經清掉、只剩上一次才有的；同一筆以這次的為準。

        load(start) 回傳（讀到的, 實際的開頭）。inside(一筆, 開頭) 說這一筆在不在範圍內。已經讀過更早的，就不再讀。
        """
        since = self.used.setdefault("since", {})
        if name not in since or start < when(since[name]):
            found, begun = load(start) if self.online else (self.ask(name, None), max(start, when(self.old["since"][name])))
            merged = {r[key]: r for r in [*self.old.get(name, []), *found]}
            self.used[name], since[name] = [r for r in merged.values() if inside(r, begun)], begun.isoformat()
        begun = max(start, when(since[name]))
        return [r for r in self.used[name] if inside(r, begun)], begun


def own_folder(out, repo):
    """準備放資料的資料夾，回傳存原始資料的地方。一個資料夾只給一個專案用，不然會混到別人的資料。"""
    folder = Path(out) / "raw"
    folder.mkdir(parents=True, exist_ok=True)
    mark = folder / "repo.txt"
    owner = mark.read_text(encoding="utf-8").strip() if mark.exists() else repo
    if owner.lower() != repo.lower():
        sys.exit(f"{out} 放的是 {owner} 的資料。請換一個新的資料夾，不然會混在一起")
    mark.write_text(repo, encoding="utf-8")
    return folder


def together(work, items):
    """同時讀好幾個，結果照原本的順序。"""
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(work, items))


class Gaps:
    """讀不到的資料：記下來繼續做，最後說明缺什麼、有什麼影響、怎麼補。"""

    def __init__(self):
        self.rows, self.count = {}, Counter()

    def read(self, what, effect, fix, load, default=None):
        try:
            return load()
        except ApiError as e:
            if e.limited or e.code in (401, None):  # 後面的也都會失敗，不如停下來講清楚
                raise
            if not e.not_in_plan:
                self.rows.setdefault(what, (e.why(), effect, fix))
                self.count[what] += 1
            return default


def when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def stamp(t):
    """時間寫進查詢網址的格式。GitHub 看的是標準時間，要先換算，不然會差好幾個小時。"""
    return f"{t.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
