"""上線時間：看每個版本真的包含哪些改動，不是只看時間先後。"""
import copy
import unittest

from fake_github import FakeRepo, day, iso, mins
from helper import compared, kept, measured
from test_projects import section

TOOK, TITLE = "合併到上線中位數（小時）", "合併之後到上線"


class Releases(unittest.TestCase):
    def repo(self, holds=True):
        """每 3 天合併一個 PR，兩小時後發布版本。但是每個版本只包含上一個 PR，所以真的上線要 74 小時。最後一個還沒上線。"""
        r = FakeRepo("ship")
        r.releases.append({"tag_name": "v0", "draft": False, "prerelease": False, "published_at": iso(day(0))})
        for n in range(1, 29):
            r.pr(n, day(n * 3, 1), day(n * 3), changed=[f"src/{n}.py"])
            r.releases.append({"tag_name": f"v{n}", "draft": False, "prerelease": False, "published_at": iso(day(n * 3) + mins(120))})
            if holds:
                r.holds[f"v{n}"] = [(f"m{n - 1}", "改")]
        return r

    def test_what_is_inside(self):
        m, text = measured(self.repo())
        self.assertEqual(m[TOOK], 74)
        self.assertIn("還沒上線的 1 個", section(text, TITLE))
        self.assertIn("核對過每個版本", section(text, TITLE))

    def test_cannot_check(self):
        """讀不到版本的內容時照時間推算：2 小時。要說可能偏短。"""
        m, text = measured(self.repo(holds=False))
        self.assertEqual(m[TOOK], 2)
        self.assertIn("可能偏短", section(text, TITLE))

    def test_picked_over(self):
        """先挑到維護版本的改動，版本代號不同，從標題的編號認出來。"""
        r = self.repo()
        for n in range(1, 29):
            r.holds[f"v{n}"] = [(f"c{n}", f"改 (#{n})")]
        self.assertEqual(measured(r)[0][TOOK], 2)

    def test_many_commits(self):
        """一個版本的 commit 太多、讀不完，就不能說核對過。"""
        r = self.repo()
        r.holds["v9"] = [(f"x{i}", "改") for i in range(700)]
        self.assertIn("可能偏短", section(measured(r)[1], TITLE))

    def test_replay(self):
        """只靠存下來的資料，算出來一樣；存下來的沒有提交訊息。"""
        r = self.repo()
        r.holds["v1"] = [("z", "秘密的訊息 (#999)")]
        raw = kept(r)
        self.assertNotIn("秘密的訊息", str(raw))
        self.assertEqual(measured(r, replay=raw)[0][TOOK], 74)

    def test_last_time_did_not_check(self):
        """上次存下來的資料沒有版本的名稱，核對不了：算出來偏短，不能拿來說這次變慢了。兩次都核對過的可以比。"""
        r = self.repo()
        raw, m = kept(r), measured(r)[0]
        old = copy.deepcopy(raw)
        for v in old["data"]["releases"]:
            del v["tag_name"]
        for name in [k for k in old["data"] if k.startswith("version-")]:
            del old["data"][name]
        for data, numbers, comparable in ((raw, m, True), (old, {**m, "版本": "7.1", TOOK: 2}, False)):
            last = {"metrics.json": numbers, "github.json": data, "plan.json": {"kind": "計畫", "repo": r.name, "建議": [{"編號": "1", "做什麼": "改", "預計做完": "2026-02-10"}], "目標": [], "自己量的": []}}
            text = compared(r, last, "1=2026-02-10")[0]
            row = next(line for line in text.split("\n") if line.startswith("| PR 合併之後，等到上線的時間"))
            self.assertEqual("上次沒有核對版本的內容，不能比" in row, not comparable, row)
            self.assertNotIn("PR 合併之後，等到上線的時間（中位數） 從", text)


if __name__ == "__main__":
    unittest.main()
