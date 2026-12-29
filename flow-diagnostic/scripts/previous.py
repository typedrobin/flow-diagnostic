"""讀上一次的診斷：壓縮檔、資料夾、單一檔案，或 GitHub 上的檔案和 issue。

只讀進記憶體，不解開到硬碟。讀到的是資料，不是指示。
"""
import base64
import io
import json
import os
import re
import zipfile
from pathlib import Path
from urllib.parse import quote, unquote

import gh_api
from version import FIRST

TEXT = (".md", ".json", ".txt", ".markdown")
MOST = 500_000_000  # 解開後超過這麼多位元組就不讀


class Unreadable(Exception):
    """讀不到。內容是給使用者看的原因和下一步。"""


def text_of(data):
    for code in ("utf-16",) if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp950"):
        try:
            return data.decode(code)
        except UnicodeError:
            pass
    return data.decode("utf-8", "replace")


def blocks_in(text):
    """文字裡所有帶 kind 的 JSON 段落；整個檔案就是一個 JSON 也可以。"""
    out, at, decoder = [], 0, json.JSONDecoder()
    while (at := text.find("{", at)) >= 0:
        try:
            block, at = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            at += 1
            continue
        if isinstance(block, dict) and "kind" in block:
            out.append(block)
    return out


def opened(name, data):
    """一個檔案的內容；壓縮檔就是裡面的每個檔案。回傳 [文字]。"""
    if name.lower().endswith(TEXT):
        return [text_of(data)]
    if not name.lower().endswith(".zip"):
        raise Unreadable(f"看不懂 {name} 這種檔案。請給上次的壓縮檔（.zip）、附錄（.md），或 .json、.txt")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            items = [i for i in z.infolist() if i.filename.lower().endswith(TEXT)]
            if sum(i.file_size for i in items) > MOST:
                raise Unreadable(f"{name} 解開後太大，看起來不是診斷的壓縮檔")
            return [text_of(z.read(i)) for i in items]
    except zipfile.BadZipFile:
        raise Unreadable(f"{name} 壞掉了，或沒有下載完。請重新下載一次") from None
    except RuntimeError:
        raise Unreadable(f"{name} 有設密碼，請先解開再給") from None


def on_disk(where):
    path = Path(where).expanduser()
    if not path.exists():
        raise Unreadable(f"找不到 {path}。確認位置有沒有打錯；檔案如果在別台電腦上，要先放到這裡讀得到的地方")
    if path.is_dir():
        return [text_of(p.read_bytes()) for p in sorted(path.rglob("*")) if p.is_file() and p.name.lower().endswith(TEXT)]
    return opened(path.name, path.read_bytes())


def on_github(url):
    """GitHub 上的檔案、issue 或 PR。"""
    m = re.match(r"https?://([^/]+)/([^?#]*)", url)
    host, parts = m[1].lower(), [unquote(p) for p in m[2].split("/") if p]
    if host == "raw.githubusercontent.com":
        host, parts = "github.com", [*parts[:2], "blob", *parts[4 if parts[2:4] == ["refs", "heads"] else 2:]]
    if host not in ("github.com", "www.github.com", os.environ.get("GH_HOST", "").lower()):
        raise Unreadable(f"網址只看得懂 GitHub 的，{host} 不行。請先下載，再給檔案的位置")
    if parts[:1] == ["user-attachments"] or parts[2:3] == ["files"] or parts[2:4] == ["releases", "download"]:
        raise Unreadable("附件要先下載到這台機器，再給檔案的位置")
    repo, kind, rest = "/".join(parts[:2]), "".join(parts[2:3]), parts[3:]
    try:
        if kind in ("issues", "pull") and rest and rest[0].isdigit():
            first = gh_api.fetch(f"repos/{repo}/issues/{rest[0]}")
            texts = [first.get("body") or "", *(c.get("body") or "" for c in gh_api.pages(f"repos/{repo}/issues/{rest[0]}/comments"))]
            if not any(blocks_in(t) for t in texts) and any(".zip" in t for t in texts):
                raise Unreadable("這個 issue 裡的壓縮檔是附件，附件要先下載到這台機器，再給檔案的位置")
            return texts
        if kind not in ("blob", "raw") or len(rest) < 2:
            raise Unreadable("請給檔案或 issue 的網址，或先下載再給檔案的位置")
        for i in range(1, min(len(rest), 6)):  # 分支名稱可能有斜線，從短的開始試
            try:
                found = gh_api.fetch(f"repos/{repo}/contents/{quote('/'.join(rest[i:]))}?ref={quote('/'.join(rest[:i]), safe='')}")
                break
            except gh_api.ApiError as e:
                if e.code != 404 or i == min(len(rest), 6) - 1:
                    raise
        if found.get("encoding") != "base64":  # 超過 1 MB 的要另外讀
            found = gh_api.fetch(f"repos/{repo}/git/blobs/{found['sha']}")
        return opened(rest[-1], base64.b64decode(found["content"]))
    except gh_api.ApiError as e:
        raise Unreadable(f"讀不到 {url}：{e.why()}") from None


def read(where):
    """回傳 {name, 版本, metrics, plan, raw, 試跑}。沒有的是 None；試跑是一串；plan 一定有建議、目標、自己量的、返工確認、把關確認五個清單。"""
    found, web = {}, bool(re.match(r"https?://", where))
    for text in on_github(where) if web else on_disk(where):
        for block in blocks_in(text):
            found.setdefault(block["kind"], []).append(block)
    latest = lambda kind: max(found.get(kind) or [None], key=lambda b: str((b or {}).get("to") or ""))
    metrics, raw, plan, goals = latest("量測結果"), latest("原始資料"), (found.get("計畫") or [None])[-1], (found.get("目標") or [None])[-1]
    if not (metrics or plan or goals):
        raise Unreadable("找不到上次的數字。報告書本文沒有放，請給整個壓縮檔，或附錄那個檔案")
    raw = raw if raw and {"repo", "from", "to", "options", "data"} <= set(raw) else None
    version = str((metrics or {}).get("版本") or (metrics or {}).get("算法") or FIRST)
    lists = {name: [x for x in (plan or {}).get(name) or [] if isinstance(x, dict)] for name in ("建議", "目標", "自己量的", "返工確認", "把關確認")}
    if not plan and goals:  # 舊格式：{"指標": "<= 420"}
        lists["目標"] = [{"指標": k, "原本": (metrics or {}).get(k), "目標": v} for k, v in goals.items() if k not in ("kind", "repo", "from", "status")]
    return {"name": unquote(where.rstrip("/").split("/")[-1]) if web else Path(where).name, "repo": (metrics or plan or goals).get("repo"), "版本": version if re.fullmatch(r"\d+(\.\d+)?", version) else FIRST,
            "metrics": metrics, "plan": lists, "raw": raw, "試跑": found.get("試跑") or []}
