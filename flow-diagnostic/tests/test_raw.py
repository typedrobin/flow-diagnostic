"""原始資料：只留要用的欄位、離線能重算出一樣的數字、GitHub 清掉的舊紀錄從上一次的資料補回來。"""
import json
import re
import unittest
from datetime import timedelta

from fake_github import END, FakeRepo, day, iso
from helper import gh_api, kept, measured
from test_measure import by_hand


def no_network(path):
    raise AssertionError(f"不應該連網路：{path}")


class RawData(unittest.TestCase):
    def test_only_needed_fields(self):
        """人名可以留；電子郵件、PR 內文、留言和提交訊息都不能存下來。"""
        r = FakeRepo("private")
        r.pr(1, day(80), day(80, 5), body="客戶電話 0912，寫信給 boss@corp.test")
        r.commit(1, day(80, 3), "機密的提交訊息\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
        r.event(1, "reviewed", day(80, 4), "bob", state="approved", body="留言的內容")
        r.run("pull_request", "f1", "h1", day(80, 3), [("test", 5, 5)])
        saved = json.dumps(kept(r), ensure_ascii=False)
        self.assertIn("bob", saved)
        self.assertEqual(re.findall(r"[\w.]+@[\w.]+", saved), [])
        for secret in ("0912", "機密的提交訊息", "留言的內容", "Co-Authored-By"):
            self.assertNotIn(secret, saved)

    def test_same_numbers_without_github(self):
        """拿存下來的資料重算，不連網路，數字和整份輸出都一樣。"""
        r = by_hand()
        first, saved = measured(r), kept(r)
        self.assertEqual(json.loads(json.dumps(saved)), saved)
        self.assertEqual(measured(r, replay=saved, fetch=no_network), first)

    def test_cleared_records_come_from_last_time(self):
        """GitHub 清掉第 60 天以前的檢查，加上次存下來的，結果和沒清掉時一樣。"""
        r = by_hand()
        whole, saved = measured(r)[0], kept(r)
        cleared = [x for x in r.runs if x["created_at"] < iso(END - timedelta(days=30))]
        self.assertGreater(len(cleared), 20)
        r.runs = [x for x in r.runs if x not in cleared]
        self.assertLess(measured(r)[0]["檢查執行（次）"], whole["檢查執行（次）"])
        self.assertEqual(measured(r, old=saved)[0], whole)

    def test_missing_piece_is_reported(self):
        """上次沒有存到的，離線重算時說明缺什麼，不會中斷。"""
        saved = kept(by_hand())
        saved["data"] = {k: v for k, v in saved["data"].items() if k != "rules" and not k.startswith("pr-")}
        text = measured(by_hand(), replay=saved, fetch=no_network)[1]
        self.assertIn("| PR 的時間軸（28 筆） | 上一次沒有存下來 |", text)

    def test_keep(self):
        self.assertEqual(gh_api.keep({"a": 1, "b": {"c": 2, "d": 3}, "e": [{"f": 4, "g": 5}]}, {"b": {"c": 1}, "e": [{"f": 1}]}), {"b": {"c": 2}, "e": [{"f": 4}]})
        self.assertEqual(gh_api.keep({"b": None}, {"b": {"c": 1}, "e": [{"f": 1}], "h": 1}), {"b": None, "e": [], "h": None})


if __name__ == "__main__":
    unittest.main()
