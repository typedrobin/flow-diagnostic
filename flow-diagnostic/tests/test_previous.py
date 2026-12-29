"""讀上一次的診斷：壓縮檔、資料夾、單一檔案、GitHub 上的檔案或 issue。讀不到要說原因，不能當掉。"""
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from fake_github import FakeRepo
from helper import gh_api, previous
from version import VERSION

NUMBERS = {"kind": "量測結果", "版本": VERSION, "repo": "acme/x", "from": "2026-01-01T00:00+00:00", "to": "2026-03-01T00:00+00:00", "等待時間中位數（秒）": 600, "起伏": {"等待時間中位數（秒）": [580, 640]}}
PLAN = {"kind": "計畫", "repo": "acme/x", "建議": [{"編號": "1", "做什麼": "分成兩份"}], "目標": [{"指標": "等待時間中位數（秒）", "原本": 600, "預期": 390, "目標": "<= 420", "靠哪幾項": ["1"], "需要": 20}], "自己量的": []}
RAW = {"kind": "原始資料", "版本": VERSION, "repo": "acme/x", "from": "2026-01-01T00:00:00+00:00", "to": "2026-03-01T00:00:00+00:00", "options": {}, "data": {"since": {}}}
dump = lambda x: json.dumps(x, ensure_ascii=False, indent=2)
APPENDIX = f"# 附錄\n\n用 {{這種}} 括號也沒關係。\n\n```json\n{dump(NUMBERS)}\n```\n\n文字\n\n```json\n{dump(PLAN)}\n```\n"


def zipped(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return data.getvalue()


WHOLE = {"診斷報告書.md": "# 診斷報告書", "附錄.md": APPENDIX, "原始資料/metrics.json": dump(NUMBERS), "原始資料/plan.json": dump(PLAN), "原始資料/github.json": dump(RAW)}


class Previous(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, name, data):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return str(path)

    def why(self, where, repo=None):
        with self.assertRaises(previous.Unreadable) as stop, mock.patch.object(gh_api, "fetch", (repo or FakeRepo("x")).fetch):
            previous.read(where)
        return str(stop.exception)

    def test_zip(self):
        last = previous.read(self.file("報告.zip", zipped(WHOLE)))
        self.assertEqual((last["name"], last["版本"], last["metrics"], last["raw"]), ("報告.zip", VERSION, NUMBERS, RAW))
        self.assertEqual((last["plan"]["目標"], last["plan"]["建議"]), (PLAN["目標"], PLAN["建議"]))

    def test_unzipped_folder(self):
        for name, text in WHOLE.items():
            self.file(f"解開/{name}", text)
        last = previous.read(str(self.folder / "解開"))
        self.assertEqual((last["metrics"], last["raw"]), (NUMBERS, RAW))

    def test_single_file(self):
        """只給附錄，或把內容貼成一個文字檔：有數字，沒有原始資料。Windows 記事本會在開頭多加記號。"""
        for name, text in {"附錄.md": APPENDIX, "貼上.txt": "\ufeff" + APPENDIX.replace("```json", "").replace("```", ""), "metrics.json": dump(NUMBERS)}.items():
            last = previous.read(self.file(name, text))
            self.assertEqual((last["metrics"], last["raw"]), (NUMBERS, None), name)

    def test_older_format(self):
        """第一版沒有版本、沒有建議清單，目標寫成「指標: 門檻」。第二版寫「算法: 2」。"""
        old = {k: v for k, v in NUMBERS.items() if k not in ("版本", "起伏")}
        goals = {"kind": "目標", "repo": "acme/x", "from": "2026-03-01", "status": "已定案", "等待時間中位數（秒）": "<= 420", "規則做到的比例（%）": ">= 90"}
        last = previous.read(self.file("a.md", f"```json\n{dump(old)}\n```\n```json\n{dump(goals)}\n```"))
        self.assertEqual(last["版本"], "1")
        self.assertEqual(last["plan"]["目標"], [{"指標": "等待時間中位數（秒）", "原本": 600, "目標": "<= 420"}, {"指標": "規則做到的比例（%）", "原本": None, "目標": ">= 90"}])
        self.assertEqual(previous.read(self.file("b.json", dump({**old, "算法": 2})))["版本"], "2")

    def test_github_file(self):
        """網址裡的分支名稱可能有斜線；超過 1 MB 的檔案 GitHub 要用另一種方式給。"""
        r = FakeRepo("x")
        big = zipped({**WHOLE, "原始資料/其他.txt": os.urandom(1_200_000)})
        r.contents = {("main", "docs/附錄.md"): APPENDIX.encode(), ("team/flow", "報告.zip"): big}
        with mock.patch.object(gh_api, "fetch", r.fetch):
            self.assertEqual(previous.read("https://github.com/acme/x/blob/main/docs/%E9%99%84%E9%8C%84.md?plain=1#L10")["metrics"], NUMBERS)
            self.assertEqual(previous.read("https://raw.githubusercontent.com/acme/x/main/docs/附錄.md")["metrics"], NUMBERS)
            self.assertEqual(previous.read("https://github.com/acme/x/blob/team/flow/報告.zip")["raw"], RAW)
        self.assertIn("讀不到", self.why("https://github.com/acme/x/blob/main/沒有.md", r))

    def test_github_issue(self):
        """貼在 issue 或留言裡的也可以；有好幾份時看最新的。"""
        r, newer = FakeRepo("x"), {**NUMBERS, "to": "2026-03-20T00:00+00:00"}
        r.issues = {7: ("報告在留言", [APPENDIX, f"```json\n{dump(newer)}\n```"]), 8: ("https://github.com/user-attachments/files/1/x.zip", [])}
        with mock.patch.object(gh_api, "fetch", r.fetch):
            last = previous.read("https://github.com/acme/x/issues/7#issuecomment-1")
        self.assertEqual((last["metrics"], len(last["plan"]["目標"])), (newer, 1))
        self.assertIn("附件要先下載", self.why("https://github.com/acme/x/issues/8", r))

    def test_unreadable(self):
        """每一種讀不到，都說得出原因和下一步。"""
        for expected, where in {
            "找不到": str(self.folder / "沒有這個檔案.zip"),
            "壞掉": self.file("壞的.zip", zipped(WHOLE)[:200]),
            "這種檔案": self.file("報告.docx", zipped({"word/document.xml": "<w/>"})),
            "找不到上次的數字": self.file("診斷報告書.md", "# 診斷報告書\n\n只有文字。"),
            "只看得懂 GitHub": "https://example.com/report.zip",
            "附件要先下載": "https://github.com/user-attachments/files/1/x.zip",
            "檔案或 issue 的網址": "https://github.com/acme/x/tree/main/docs",
        }.items():
            self.assertIn(expected, self.why(where), where)
        self.assertIn("找不到上次的數字", self.why(self.file("空的.zip", zipped({"a.txt": "沒有數字"}))))

    def test_password(self):
        data = bytearray(zipped({"附錄.md": APPENDIX}))
        for mark, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):  # 把檔頭的「有加密」打開
            data[data.index(mark) + at] |= 1
        self.assertIn("密碼", self.why(self.file("鎖住.zip", bytes(data))))

    def test_nothing_is_written(self):
        """壓縮檔裡的路徑不可信，只讀進記憶體。"""
        where = self.file("怪.zip", zipped({"../../逃出去.md": APPENDIX}))
        self.assertEqual(previous.read(where)["metrics"], NUMBERS)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["怪.zip"])

    def test_damaged_parts_are_skipped(self):
        """版本寫壞、原始資料缺東西：能用的照用。"""
        last = previous.read(self.file("a.zip", zipped({"metrics.json": dump({**NUMBERS, "版本": "很新"}), "github.json": dump({"kind": "原始資料"})})))
        self.assertEqual((last["版本"], last["raw"]), ("1", None))


if __name__ == "__main__":
    unittest.main()
