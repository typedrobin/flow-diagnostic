"""試跑：變快、變慢、一樣、少做、會失敗、次數太少、剛好沒遇到，每一種已經知道答案的情況都要判對。

預期值的來源：規則寫在 references/evidence.md；真實的數字是 2026-12 在副本裡量到的；排名的門檻是公開的 Mann–Whitney 表。
"""
import contextlib
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from math import comb
from pathlib import Path
from unittest import mock

from helper import trial

BEFORE, AFTER = [16.03, 16.27, 16.17, 16.14, 16.25], [2.04, 1.95, 2.15, 1.99, 2.07]  # 一個測試本來空等 16 秒，改完 2 秒
SPEC = {"kind": "試跑", "名稱": "等一小時的測試", "比什麼": "時間", "主張": "測試不再空等之後，時間至少少一半。少不到兩成就不做", "至少要少（%）": 20, "最多能少（%）": 95, "指令": "dotnet test", "數量": r"total: (\d+)", "改前": "a", "改後": "b", "沒有量到什麼": "在 GitHub 的電腦上要多久"}
FLAKY = {"kind": "試跑", "名稱": "通知測試", "比什麼": "失敗", "主張": "先確認連線再發通知，改前會失敗，改後不會", "失敗的樣子": "ReceivesNotification", "指令": "dotnet test", "數量": r"total: (\d+)", "改前": "a", "改後": "b"}


def timed(before, after, did=(50, 50), cores=(.18, .95), have=2, bad=None, around=.02, **spec):
    """已經跑完的時間紀錄。bad 是改後第幾次沒有成功；around 是別的程式同時用掉幾個核心。"""
    t = {**SPEC, "輪數": len(before), **spec}
    rows = [{"哪一邊": side, "秒": secs, "運算秒": secs * used, "整台電腦的運算秒": secs * (used + around), "結束碼": code, "成功": not code, "做了幾個": n}
            for a, b, i in zip(before, after, range(99)) for side, secs, used, code, n in (("改前", a, cores[0], 0, did[0]), ("改後", b, cores[1], int(i == bad), did[1]))]
    return {**t, "條件": {"開始": "2026-12-26T10:00+08:00", "機器": f"Linux x86_64，{have} 個核心", "核心": have, "怎麼跑": {k: v for k, v in t.items() if k != "kind"}}, "每一次": rows}


def counted(bad_before, bad_after, n, did=(1, 1), same=True, **spec):
    """已經跑完的失敗紀錄：兩邊各 n 次，各失敗幾次。"""
    t = {**FLAKY, "輪數": n, **spec}
    rows = [{"哪一邊": side, "秒": 1.0, "運算秒": .5, "整台電腦的運算秒": .5, "結束碼": int(i < bad), "成功": i >= bad, "做了幾個": many, **({"同一種失敗": same} if i < bad else {})}
            for i in range(n) for side, bad, many in (("改前", bad_before, did[0]), ("改後", bad_after, did[1]))]
    return {**t, "條件": {"開始": "2026-12-26T10:00+08:00", "機器": "Linux x86_64，2 個核心", "核心": 2, "怎麼跑": {k: v for k, v in t.items() if k != "kind"}}, "每一次": rows}


class Times(unittest.TestCase):
    def verdict(self, *args, **more):
        r = trial.judge(timed(*args, **more))
        return r["結論"], r["把握最高"]

    def cannot(self, why, t):
        r = trial.judge(t)
        self.assertEqual((r["結論"], r["把握最高"]), ("不能下結論", "低"))
        self.assertIn(why, "".join(r["理由"]))
        self.assertIn(why, trial.card(t))

    def test_real_change(self):
        """真的改過的測試：中位數 16.17 → 2.04 秒，1 − 2.04 ÷ 16.17 = 87.4%。25 對兩兩相除，去掉最高、最低各兩對，是 86.7% 到 87.9%。"""
        r = trial.judge(timed(BEFORE, AFTER))
        self.assertEqual((r["結論"], r["把握最高"], r["改前"], r["改後"]), ("變快", "高", 16.17, 2.04))
        self.assertAlmostEqual(r["少多少（%）"], 87.4, places=1)
        self.assertEqual([round(x, 1) for x in r["範圍（%）"]], [86.7, 87.9])
        text = trial.card(timed(BEFORE, AFTER))
        for said in ("**結論：變快。**", "16.2 秒", "2.0 秒", "少 87%", "16.03、16.27、16.17、16.14、16.25 秒", "大部分時間在等", "少不到兩成就不做", "值得做", "把握最高可以寫**：高"):
            self.assertIn(said, text)

    def test_the_other_way(self):
        """同樣的數字倒過來，就是變慢，不能當成改善的證據。"""
        self.assertEqual(self.verdict(AFTER, BEFORE), ("變慢", "低"))

    def test_same(self):
        """兩份一模一樣的程式，真的量到的：中位數還是差了 4.9%（2.03 → 1.93 秒），排名看起來也不像剛好。所以要差 5% 以上才算。"""
        self.assertEqual(self.verdict([2.01, 2.16, 1.94, 2.06, 2.03], [1.99, 1.81, 1.94, 1.93, 1.93]), ("看不出差別", "低"))

    def test_too_small(self):
        """每一次都比較快，但是只差 3%：太小，不算。"""
        t = timed([100, 101, 102, 103, 104], [96.9, 97.9, 98.9, 99.5, 99.8])
        self.assertEqual(trial.judge(t)["結論"], "看不出差別")
        self.assertIn("5%", "".join(trial.judge(t)["理由"]))

    def test_how_much_overlap_is_allowed(self):
        """公開的 Mann–Whitney 表（雙邊 5%）：各 4 到 10 次時，最多可以有 0、2、5、8、13、17、23 對是反過來的。3 次不管怎樣都不夠。"""
        self.assertEqual([trial.slack(n, n) for n in range(3, 11)], [-1, 0, 2, 5, 8, 13, 17, 23])
        before = [10, 20, 30, 40, 50]  # 改後最慢的 10.5 比改前最快的 10 慢：1 對；再加 20.5 比 10、20 慢：共 3 對
        self.assertEqual(self.verdict(before, [1, 2, 3, 4, 10.5])[0], "變快")
        self.assertEqual(self.verdict(before, [1, 2, 3, 10.5, 20.5])[0], "看不出差別")

    def test_three_rounds(self):
        """只跑 3 次時，兩邊要完全沒有重疊才算，而且把握最高只能寫中。"""
        self.assertEqual(self.verdict([94.7, 100.7, 102.5], [28.8, 32.6, 30.1]), ("變快", "中"))
        self.assertEqual(self.verdict([94.7, 100.7, 102.5], [28.8, 32.6, 95]), ("看不出差別", "低"))
        # 3 次和 3 次混在一起排有 20 種，剛好完全分開是 1/20 = 5%，比平常的 2.5% 寬鬆，要說出來
        self.assertIn("只跑 3 次，剛好碰上的可能性有 5%", trial.card(timed([94.7, 100.7, 102.5], [28.8, 32.6, 30.1])))
        self.assertNotIn("剛好碰上", trial.card(timed(BEFORE, AFTER)))

    def test_not_a_fair_comparison(self):
        """條件不公平，再快都不算。"""
        self.cannot("改後有 1 次沒有成功", timed(BEFORE, AFTER, bad=2))
        self.cannot("改後只做了 40 個，改前做了 50 個", timed(BEFORE, AFTER, did=(50, 40)))
        self.assertNotIn("87%", trial.card(timed(BEFORE, AFTER, did=(50, 40))))  # 不能下結論，就不寫少幾 %，免得被抄進報告
        self.cannot("看不出每次做了幾個", timed(BEFORE, AFTER, did=(50, None)))
        self.cannot("一個都沒有做", timed(BEFORE, AFTER, did=(50, 0)))
        half = timed(BEFORE, AFTER)
        self.cannot("還沒跑完", {**half, "每一次": half["每一次"][:7]})
        self.cannot("還沒跑完", {**half, "每一次": half["每一次"][:2]})
        uneven = timed(BEFORE, AFTER)
        uneven["每一次"][3]["做了幾個"] = 49
        self.cannot("每次做的數量不一樣", uneven)

    def test_faster_than_possible(self):
        """空等只占全部的六成，結果少了 87%：一定有哪裡量錯，或少做了事。"""
        self.cannot("最多只能少 60%", timed(BEFORE, AFTER, **{"最多能少（%）": 60}))
        wide = dict(before=[100, 101, 102, 103, 104], after=[59, 60, 61, 78, 79])  # 中位數少 40%，範圍的下限不到 30%
        self.cannot("最多只能少 30%", timed(**wide, **{"最多能少（%）": 30}))
        near = trial.card(timed(**wide, **{"最多能少（%）": 38}))  # 只多 2%，在量測的誤差裡，但是不能說「沒有超過」
        self.assertIn("**結論：變快。**", near)
        self.assertNotIn("結果沒有超過", near)
        self.assertIn("比極限多一點", near)

    def test_claim_is_fixed_before_running(self):
        """看到結果之後才改主張或門檻，不算數。"""
        self.cannot("主張", {**timed(BEFORE, AFTER), "主張": "會少八成"})
        self.cannot("至少要少（%）", {**timed(BEFORE, AFTER), "至少要少（%）": 80})

    def test_worth_it(self):
        """真的變快，但沒有達到當初說的門檻：照當初說的，不做。"""
        t = timed([100, 101, 102, 103, 104], [88, 89, 90, 91, 92], **{"至少要少（%）": 20})
        self.assertEqual(trial.judge(t)["結論"], "變快")
        self.assertIn("照當初說的，不值得做", trial.card(t))

    def test_did_more(self):
        """改後多做了事還是比較快，算變快。多做了事而且比較慢，分不出是變慢還是做得比較多。"""
        self.assertEqual(self.verdict(BEFORE, AFTER, did=(50, 53))[0], "變快")
        self.cannot("改後多做了 3 個", timed(AFTER, BEFORE, did=(50, 53)))

    def test_where_it_is_stuck(self):
        """平均用幾個核心，看得出加核心有沒有用。"""
        said = lambda *cores, **more: trial.judge(timed(BEFORE, AFTER, cores=cores, **more))
        for used, have, words in ((.18, 2, "大部分時間在等"), (1.0, 4, "一次只做一件事"), (3.4, 4, "核心快用滿了"), (1.0, 1, "只有 1 個核心"), (2.0, 4, "有一部分")):
            r = said(used, .95, have=have)
            self.assertIn(words, r["卡在哪"], used)
            before = r["卡在哪"].split("改後")[0]
            self.assertEqual("加核心沒有用" in before, used < .5, used)
            self.assertEqual("加核心幫助不大" in before, .5 <= used <= 1.2 < have, used)
            self.assertTrue(r["說得準"], used)

    def test_cannot_tell_where_it_is_stuck(self):
        """別的程式同時在算（例如常駐在背景的編譯程式），或這台電腦量不到：不能說加核心沒有用。"""
        busy = trial.judge(timed(BEFORE, AFTER, around=.8))
        self.assertEqual((busy["結論"], busy["說得準"]), ("變快", False))
        self.assertNotIn("加核心沒有用", busy["卡在哪"])
        windows = timed(BEFORE, AFTER)
        for r in windows["每一次"]:
            r["運算秒"] = r["整台電腦的運算秒"] = None
        self.assertEqual((trial.judge(windows)["結論"], trial.judge(windows)["說得準"]), ("變快", False))
        self.assertIn("量不到", trial.card(windows))


class Failures(unittest.TestCase):
    def verdict(self, *args, **more):
        r = trial.judge(counted(*args, **more))
        return r["結論"], r["把握最高"]

    def test_made_to_fail(self):
        """故意讓伺服器晚 50 毫秒登記連線：改前 10 次都失敗，改後 10 次都成功。"""
        t = counted(10, 0, 10, 怎麼讓它失敗="故意讓伺服器晚 50 毫秒登記連線")
        self.assertEqual((trial.judge(t)["結論"], trial.judge(t)["把握最高"]), ("失敗變少", "高"))
        text = trial.card(t)
        for said in ("改前 10 次裡失敗 10 次", "改後 10 次裡失敗 0 次", "故意讓伺服器晚 50 毫秒登記連線", "最多可能還有 26%"):  # 1 − 0.05^(1/10) = 25.9%
            self.assertIn(said, text)

    def test_lucky(self):
        """剛好沒遇到：改前 70 次失敗 2 次，改後 70 次都沒有。兩邊其實一樣的話，也有 24.8% 的機會變成這樣（70 × 69 ÷ 140 ÷ 139）。"""
        t = counted(2, 0, 70)
        self.assertEqual((trial.judge(t)["結論"], trial.judge(t)["把握最高"]), ("看不出差別", "中"))
        text = trial.card(t)
        self.assertIn("最多可能還有 4.2%", text)  # 1 − 0.05^(1/70)
        self.assertIn("各要跑大約 245 次", text)  # 7 ÷ (2/70)

    def test_edge(self):
        """剛好在門檻上：3 比 0（各 3 次）是 1/20；4 比 0（各 10 次）是 210/4845 = 4.3%；3 比 0（各 10 次）是 120/1140 = 10.5%。"""
        self.assertEqual([self.verdict(3, 0, 3)[0], self.verdict(4, 0, 10)[0], self.verdict(3, 0, 10)[0]], ["失敗變少", "失敗變少", "看不出差別"])

    def test_not_fixed_yet(self):
        """10 次失敗變成 3 次：真的變少，但還沒修好。"""
        t = counted(10, 3, 10)
        self.assertEqual((trial.judge(t)["結論"], trial.judge(t)["把握最高"]), ("失敗變少", "中"))
        self.assertIn("還沒有修好", trial.card(t))

    def test_never_failed(self):
        """改前也沒有失敗過，表示根本沒有重現。"""
        t = counted(0, 0, 20)
        self.assertEqual((trial.judge(t)["結論"], trial.judge(t)["把握最高"]), ("看不出差別", "低"))
        self.assertIn("沒有重現", trial.card(t))

    def test_got_worse(self):
        """4 次失敗剛好都落在同一邊的 10 次：210 ÷ 4,845 = 4.3%。"""
        self.assertEqual(self.verdict(0, 4, 10), ("失敗變多", "低"))
        self.assertIn("剛好變成這樣的可能性是 4.3%", trial.card(counted(0, 4, 10)))

    def test_no_better(self):
        """改後一樣會失敗：原因可能找錯了，不是「次數不夠」。"""
        t = counted(5, 5, 10)
        self.assertEqual((trial.judge(t)["結論"], trial.judge(t)["把握最高"]), ("看不出差別", "低"))
        self.assertIn("原因可能找錯了", trial.card(t))
        self.assertEqual(self.verdict(0, 1, 10), ("看不出差別", "低"))

    def test_not_a_fair_comparison(self):
        for why, t in {"是另一個問題": counted(10, 0, 10, same=False), "改後只做了 1 個，改前做了 2 個": counted(4, 0, 10, did=(2, 1)), "一個都沒有做": counted(10, 0, 10, did=(1, 0)), "看不出每次做了幾個": counted(10, 0, 10, did=(1, None))}.items():
            r = trial.judge(t)
            self.assertEqual((r["結論"], r["把握最高"]), ("不能下結論", "低"), why)
            self.assertIn(why, "".join(r["理由"]))

    def test_enough_rounds(self):
        """照建議的次數跑，修好的話，八成以上看得出來。看得出來是指：改前失敗 k 次、改後 0 次，剛好碰上的可能性不到 5%。"""
        for rate in (.5, .3, .2, .1, .05, 2 / 68, .01):
            n = trial.rounds_for(rate)
            enough = lambda k: comb(n, k) / comb(2 * n, k) <= .05
            seen = sum(comb(n, k) * rate ** k * (1 - rate) ** (n - k) for k in range(n + 1) if enough(k))
            self.assertGreater(seen, .8, rate)
            self.assertLessEqual(n, max(10, math.ceil(7 / rate)), rate)
        self.assertEqual([trial.rounds_for(r) for r in (1, .1, .05)], [10, 70, 140])


JOB = """import subprocess, sys, time
from pathlib import Path
secs, burn, did, code = float(sys.argv[1]), float(sys.argv[2]), sys.argv[3], int(sys.argv[4])
log = Path(__file__).resolve().parent.parent / "log.txt"
with open(log, "a", encoding="utf-8") as f:
    f.write(Path(__file__).resolve().parent.name + "\\n")
t = time.process_time()
while time.process_time() - t < burn:
    pass
time.sleep(secs)
print("total:", did)
print("Oops")
sys.exit(code)
"""


class Private(unittest.TestCase):
    def test_folders_only(self):
        """只換掉資料夾的位置，不能把指令裡剛好一樣的字也換掉。"""
        here = str(Path("old").resolve())
        t = trial.tidy({"改前": "old", "改後": "new", "指令": f"dotnet test --threshold 5 --renew {here}/x '{here}' {here}er", "主張": "改 new 的設定"})
        self.assertEqual((t["改前"], t["改後"], t["主張"]), ("改前", "改後", "改 new 的設定"))
        self.assertTrue(t["指令"].startswith("dotnet test --threshold 5 --renew 改前/x '改前' "), t["指令"])
        t = trial.tidy({"改前": "/tmp/q/a", "改後": "/tmp/q/ab", "指令": "cd /tmp/q/ab && ls /tmp/q/a", "主張": "看/tmp/q/a。"})
        self.assertEqual((t["指令"], t["主張"]), ("cd 改後 && ls 改前", "看改前。"))


class Running(unittest.TestCase):
    """真的執行：用很短的假工作。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        for name in ("old", "new"):
            (self.home / name).mkdir()
            (self.home / name / "job.py").write_text(JOB, encoding="utf-8")

    def job(self, secs=0, burn=0, did=3, code=0):
        return [sys.executable, "job.py", str(secs), str(burn), str(did), str(code)]

    def spec(self, before=None, after=None, **more):
        """寫好一份試跑的檔案，回傳它的位置。"""
        before, after = before or self.job(), after or before or self.job()
        path = self.home / "試跑-x.json"
        path.write_text(json.dumps({**SPEC, "改前": str(self.home / "old"), "改後": str(self.home / "new"), "指令": before if before == after else {"改前": before, "改後": after}, "輪數": 3, **more}, ensure_ascii=False), encoding="utf-8")
        return path

    def run_it(self, path, *options):
        """執行一次。回傳（印出來的文字, 檔案的內容）；停下來的話，文字是停下來的原因。"""
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            try:
                trial.main([str(path), *options])
                text = said.getvalue()
            except SystemExit as stop:
                text = str(stop)
        return text, json.loads(path.read_text(encoding="utf-8"))

    def order(self):
        return "".join(line[0] for line in (self.home / "log.txt").read_text(encoding="utf-8").split())

    def test_known_answers(self):
        """真的跑一遍：快一倍的要說變快，一樣的要說看不出差別，會失敗的和少做的不能下結論。"""
        for before, after, rounds, wanted in ((self.job(.16), self.job(.04), 3, "變快"), (self.job(.04), self.job(.16), 3, "變慢"), (self.job(.2), self.job(.2), 5, "看不出差別"), (self.job(.16), self.job(.04, did=2), 3, "不能下結論")):
            path = self.spec(before, after, 輪數=rounds)
            text, t = self.run_it(path)
            self.assertEqual(t["結論"]["結論"], wanted, text)
            self.assertIn(f"**結論：{wanted}。**", text)
            path.unlink()

    def test_takes_turns(self):
        """兩邊各暖身一次不算，之後輪流，每一輪交換先後。每一次都存下來。"""
        _, t = self.run_it(self.spec())
        self.assertEqual(self.order(), "on" + "on" + "no" + "on")
        self.assertEqual([r["哪一邊"] for r in t["每一次"]], ["改前", "改後", "改後", "改前", "改前", "改後"])
        self.assertTrue(all(r["秒"] > 0 and r["成功"] and r["做了幾個"] == 3 for r in t["每一次"]))

    def test_goes_on_after_a_break(self):
        """跑到一半斷掉，已經跑好的不會不見；再執行一次，只補還沒跑的。"""
        path, real, times = self.spec(), trial.go, []

        def breaks(*args):
            times.append(1)
            if len(times) == 6:  # 暖身 2 次、跑完 3 次之後
                raise KeyboardInterrupt
            return real(*args)
        with mock.patch.object(trial, "go", breaks), self.assertRaises(KeyboardInterrupt):
            self.run_it(path)
        kept = json.loads(path.read_text(encoding="utf-8"))["每一次"]
        self.assertEqual(len(kept), 3)
        _, t = self.run_it(path)
        self.assertEqual((len(t["每一次"]), t["每一次"][:3]), (6, kept))
        self.assertEqual([r["哪一邊"] for r in t["每一次"]], ["改前", "改後", "改後", "改前", "改前", "改後"])
        before = self.order()
        text, _ = self.run_it(path)  # 都跑完了，只印結果
        self.assertEqual(self.order(), before)
        self.assertIn("結論：", text)

    def test_changed_half_way(self):
        """跑到一半改了副本或主張：前後不能放在一起。重新跑的時候，之前的紀錄要留著。執行測試產生的報告不算改了副本。"""
        for words in (["init", "-q"], ["add", "-A"]):
            subprocess.run(["git", "-C", str(self.home / "new"), *words], check=True, capture_output=True)
        path = self.spec()
        _, t = self.run_it(path)
        half = json.dumps({**t, "每一次": t["每一次"][:4]}, ensure_ascii=False)
        (self.home / "new" / "report.xml").write_text("x", encoding="utf-8")
        path.write_text(half, encoding="utf-8")
        self.assertEqual(len(self.run_it(path)[1]["每一次"]), 6)
        path.write_text(half, encoding="utf-8")
        (self.home / "new" / "job.py").write_text(JOB + "# 又改了\n", encoding="utf-8")
        text, _ = self.run_it(path)
        self.assertIn("--again", text)
        self.assertIn("改後的內容", text)
        text, t = self.run_it(path, "--again")
        self.assertEqual((len(t["每一次"]), len(t["之前的"]), len(t["之前的"][0]["每一次"])), (6, 1, 4))
        self.assertIn("第 2 次", text)

    def test_stops_early(self):
        """暖身就失敗，或看不出做了幾個：馬上停下來說原因，不要等全部跑完才發現。"""
        for command, more, why in ((self.job(code=1), {}, "沒有成功"), (self.job(), {"數量": r"passed (\d+)"}, "數量")):
            path = self.spec(command, **more)
            text, t = self.run_it(path)
            self.assertIn(why, text)
            self.assertIn("Oops", text)  # 看得到它印了什麼
            self.assertEqual(t.get("每一次") or [], [])
            path.unlink()

    def test_failure_while_timing(self):
        """量到一半有一次失敗：時間不能比了，不必再跑下去。它印了什麼要留著，才查得出原因。"""
        real, times = trial.go, []

        def fails(*args):
            times.append(1)
            got = real(*args)
            return {**got, "結束碼": 1} if len(times) == 5 else got
        with mock.patch.object(trial, "go", fails):
            text, t = self.run_it(self.spec())
        self.assertEqual((len(t["每一次"]), t["結論"]["結論"]), (3, "不能下結論"))
        self.assertIn("沒有成功", text)
        self.assertIn("Oops", next(self.home.glob("試跑-x-*.txt")).read_text(encoding="utf-8"))

    def test_counting_failures(self):
        """比失敗的時候，失敗是要數的，不是停下來的原因。失敗的樣子不對，才停下來。"""
        more = {"比什麼": "失敗", "失敗的樣子": "Oops"}
        text, t = self.run_it(self.spec(self.job(code=1), self.job(), **more))
        self.assertEqual((t["結論"]["結論"], self.order()), ("失敗變少", "onnoon"))  # 不必暖身
        text, t = self.run_it(self.spec(self.job(code=1), self.job(), **{**more, "失敗的樣子": "Timeout"}))
        self.assertEqual((t["結論"]["結論"], len(t["每一次"])), ("不能下結論", 1))
        self.assertIn("是另一個問題", text)

    def test_too_long(self):
        """卡住不動的，時間到就停掉，連同它開的程式一起。"""
        code = "import subprocess,sys;print('total: 3',flush=True);subprocess.run([sys.executable,'-c','import time;time.sleep(30)'])"
        began = time.time()
        text, _ = self.run_it(self.spec([sys.executable, "-c", code], **{"最久（分）": .005}))
        self.assertLess(time.time() - began, 15)
        self.assertIn("超過", text)
        if sys.platform == "linux":
            alive = [p for p in Path("/proc").glob("[0-9]*/cmdline") if b"time.sleep(30)" in self.peek(p)]
            self.assertEqual(alive, [])

    @staticmethod
    def peek(path):
        try:
            return path.read_bytes()
        except OSError:
            return b""

    @unittest.skipIf(os.name == "nt", "只看 Linux 和 macOS")
    def test_leaves_something_running(self):
        """有的工具會留一個常駐程式在背景，還占著輸出。不能一直等它。"""
        began = time.time()
        _, t = self.run_it(self.spec("sleep 20 & echo 'total: 3'"))
        self.assertLess(time.time() - began, 15)
        self.assertEqual(len(t["每一次"]), 6)

    def test_prepare(self):
        """每次開跑之前先做的事（例如清掉快取），不算在時間裡。"""
        slow = [sys.executable, "-c", "import time;time.sleep(.2);open('ready.txt','a').write('x')"]
        _, t = self.run_it(self.spec(每次先做=slow))
        self.assertLess(max(r["秒"] for r in t["每一次"]), .19)
        self.assertEqual((self.home / "old" / "ready.txt").read_text(), "xxxx")  # 暖身也要先做
        text, _ = self.run_it(self.spec(每次先做=[sys.executable, "-c", "raise SystemExit(3)"]))
        self.assertIn("每次先做", text)

    def test_what_was_changed(self):
        """改了什麼：兩份副本的差別，包含還沒 commit 的和新加的檔案。副本自己的狀態不能動到。"""
        git = lambda name, *words: subprocess.run(["git", "-C", str(self.home / name), "-c", "user.name=x", "-c", "user.email=x@x", *words], check=True, capture_output=True, text=True).stdout
        for name in ("old", "new"):
            git(name, "init", "-q")
            (self.home / name / ".gitignore").write_text("out/\n", encoding="utf-8")
            (self.home / name / "測試.txt").write_text("一\n二\n三\n", encoding="utf-8")
            git(name, "add", "-A")
            git(name, "commit", "-qm", "first")
        (self.home / "new" / "測試.txt").write_text("一\n貳\n三\n四\n", encoding="utf-8")
        (self.home / "new" / "新的.txt").write_text("新\n", encoding="utf-8")
        (self.home / "new" / "out").mkdir()
        (self.home / "new" / "out" / "big.bin").write_text("不要\n", encoding="utf-8")
        before = git("new", "status", "--porcelain")
        text, t = self.run_it(self.spec())
        patch = (self.home / "試跑-x.patch").read_text(encoding="utf-8")
        self.assertEqual(t["改了什麼"], {"檔案": 2, "加": 3, "刪": 1})
        for said in ("+貳", "-二", "+新", "b/新的.txt"):
            self.assertIn(said, patch)
        self.assertNotIn("不要", patch)
        self.assertEqual(git("new", "status", "--porcelain"), before)
        self.assertIn("2 個檔案，加 3 行、刪 1 行", text)
        git("old", "apply", "--check", str(self.home / "試跑-x.patch"))

    def test_other_encodings(self):
        """不是 UTF-8 的檔案（例如 Big5），差異檔也要能直接套用。"""
        for name, text in (("old", "一\n"), ("new", "二\n")):
            (self.home / name / "big5.txt").write_bytes(text.encode("big5"))
            for words in (("init", "-q"), ("add", "-A"), ("-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "x")):
                subprocess.run(["git", "-C", str(self.home / name), *words], check=True, capture_output=True)
        self.run_it(self.spec())
        subprocess.run(["git", "-C", str(self.home / "old"), "apply", str(self.home / "試跑-x.patch")], check=True, capture_output=True)
        self.assertEqual((self.home / "old" / "big5.txt").read_bytes(), "二\n".encode("big5"))

    def test_home_folder(self):
        """副本的位置可以寫 ~。"""
        with mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}):
            text, t = self.run_it(self.spec(改前="~/old", 改後="~/new"))
        self.assertEqual(len(t["每一次"]), 6, text)

    def test_again_drops_the_old_verdict(self):
        """重新跑到一半停掉：上一輪的結論不能當成這一次的。"""
        path = self.spec()
        self.assertIn("結論", self.run_it(path)[1])
        with mock.patch.object(trial, "warm", side_effect=SystemExit("停掉")):
            t = self.run_it(path, "--again")[1]
        self.assertNotIn("結論", t)
        self.assertEqual(len(t["之前的"]), 1)

    def test_only_in_a_copy(self):
        """不能在使用者的工作資料夾裡試。"""
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        path = self.spec()
        os.chdir(self.home / "old")
        self.assertIn("副本", self.run_it(path)[0])
        self.assertFalse((self.home / "log.txt").exists())

    def test_what_to_write(self):
        """少寫了什麼，一次說完，並說要寫什麼。"""
        path = self.spec()
        t = json.loads(path.read_text(encoding="utf-8"))
        for lost in ("名稱", "主張", "改前", "改後", "指令", "數量", "至少要少（%）", "最多能少（%）"):
            path.write_text(json.dumps({k: v for k, v in t.items() if k != lost}, ensure_ascii=False), encoding="utf-8")
            self.assertIn(f"「{lost}」", self.run_it(path)[0])
        for wrong, why in (({"比什麼": "速度"}, "比什麼"), ({"比什麼": "失敗"}, "失敗的樣子"), ({"輪數": 2}, "輪數"), ({"數量": "total"}, "數量"), ({"數量": "("}, "數量"), ({"改前": "/no/such"}, "/no/such"),
                           ({"至少要少（%）": 50, "最多能少（%）": 30}, "不必試"), ({"核心": 999}, "核心")):
            path.write_text(json.dumps({**t, **wrong}, ensure_ascii=False), encoding="utf-8")
            self.assertIn(why, self.run_it(path)[0])
        self.assertFalse((self.home / "log.txt").exists())
        path.write_text("{", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stop:
            trial.main([str(path)])
        self.assertIn("格式", str(stop.exception))

    @unittest.skipUnless(hasattr(os, "sched_getaffinity"), "只有 Linux 能限制核心數")
    def test_same_cores_as_the_real_thing(self):
        """限制只用 1 個核心時，執行的程式真的只看得到 1 個。"""
        code = "import os;print('total:',len(os.sched_getaffinity(0)))"
        _, t = self.run_it(self.spec([sys.executable, "-c", code], 核心=1))
        self.assertEqual({r["做了幾個"] for r in t["每一次"]}, {1})
        self.assertGreaterEqual(len(os.sched_getaffinity(0)), 1)
        self.assertIn("1 個核心", t["條件"]["機器"])


if __name__ == "__main__":
    unittest.main()
