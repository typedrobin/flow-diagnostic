"""測試共用：拿假的 GitHub 跑一次程式，交回輸出。"""
import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import checkpoints  # noqa: E402,F401
import collect  # noqa: E402,F401
import compare  # noqa: E402
import facts  # noqa: E402,F401
import figures  # noqa: E402,F401
import flow  # noqa: E402,F401
import gates  # noqa: E402,F401

import gh_api  # noqa: E402
import measure  # noqa: E402
import pack  # noqa: E402,F401
import plain  # noqa: E402,F401
import previous  # noqa: E402,F401
import project  # noqa: E402
import proof  # noqa: E402,F401
import ready  # noqa: E402
import rework  # noqa: E402,F401
import rounds  # noqa: E402,F401
import trial  # noqa: E402,F401
from fake_github import END, iso  # noqa: E402

read = lambda folder, name: Path(folder, name).read_text(encoding="utf-8")


def run(program, repo, *options, until=END, fetch=None):
    """用假的 GitHub 執行一支程式，回傳它印出來的文字。"""
    said = io.StringIO()
    with mock.patch.object(gh_api, "fetch", fetch or repo.fetch), contextlib.redirect_stdout(said):
        program.main([repo.name, "--until", iso(until), *options])
    return said.getvalue()


def named(short):
    """指標的短名稱（不帶單位），換成程式印給人看的白話名稱。"""
    return next((figures.label(key) for key in figures.PLAIN if short in (key, key.rsplit("（", 1)[0])), short)


def measured(repo, *options, days="90", old=None, replay=None, fetch=None):
    """跑量測，回傳（metrics.json 的內容, metrics.md 的文字）。old 是上一次留下來的原始資料；replay 是只靠它重算。"""
    with tempfile.TemporaryDirectory() as out:
        if replay:
            with mock.patch.object(gh_api, "fetch", fetch or repo.fetch):
                numbers, text = measure.again(replay)
            return json.loads(json.dumps(numbers)), text
        if old:
            Path(out, "previous.json").write_text(json.dumps({"raw": old}, ensure_ascii=False), encoding="utf-8")
        run(measure, repo, "--out", out, "--days", days, "--tz", "+00:00", *options, fetch=fetch)
        return json.loads(read(out, "metrics.json")), read(out, "metrics.md")


def kept(repo, *options):
    """跑量測，回傳存下來的原始資料。"""
    with tempfile.TemporaryDirectory() as out:
        run(measure, repo, "--out", out, "--tz", "+00:00", *options)
        return json.loads(read(out, "github.json"))


def surveyed(repo, *options):
    """跑「認識專案」，回傳印出來的文字。"""
    with tempfile.TemporaryDirectory() as out:
        return run(project, repo, "--out", out, *options)


def asked(repo, last, *options, until=END, then=()):
    """跑「資料夠不夠」，回傳（印出來的文字, 資料夾裡的 previous.json）。last 是上一次診斷的 {檔名: 內容}。then 是接著要在同一個資料夾做的事。"""
    with tempfile.TemporaryDirectory() as out:
        for name, content in last.items():
            path = Path(out, "上次", name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False), encoding="utf-8")
        text = run(ready, repo, "--out", out, "--previous", str(Path(out, "上次")), "--tz", "+00:00", *options, until=until)
        kept_file = Path(out, "previous.json")
        return text, json.loads(kept_file.read_text(encoding="utf-8")) if kept_file.exists() else None, *(work(out) for work in then)


def all_real(*numbers):
    """假設診斷的人打開設定檔看過，每一項檢查都真的有檢查內容。"""
    return [{"檢查": name, "是什麼": "真的檢查", "怎麼看出來的": "看過設定檔"} for name in sorted({name for m in numbers for name in ((m or {}).get(gates.GATES) or {}).get("檢查", {})})]


def compared(repo, last, *live, hand=None, why=None, plan=None, until=END, days=None):
    """有上一次的診斷時的整個流程：看夠不夠 → 量測 → （自己量的數字、檢查為什麼變少、其他要寫進計畫的）→ 比較。回傳（compare.md, metrics.md, metrics.json）。
    沒有另外給「把關確認」時，當成打開設定檔看過、每一項檢查都是真的。"""
    def work(out):
        run(measure, repo, "--out", out, "--tz", "+00:00", *(["--days", days] if days else []), until=until)
        after = json.loads(read(out, "after.json"))
        seen = all_real(json.loads(read(out, "metrics.json")), after["上次重算"], last["metrics.json"], *after["做完之後"].values())
        Path(out, "plan.json").write_text(json.dumps({"kind": "計畫", "自己量的": hand or [], "變少的檢查": why or {}, "把關確認": seen, **(plan or {})}, ensure_ascii=False), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            compare.main([out])
        return read(out, "compare.md"), read(out, "metrics.md"), json.loads(read(out, "metrics.json"))

    return asked(repo, last, *(f"--live={x}" for x in live), until=until, then=[work])[2]
