"""報告以前看不到的事：檢查的設定改過、同一個故障影響很多 PR、多久看到第一個失敗、改快之後換誰最慢、核准之後又改、PR 有沒有全部合併。預期值都是用紙筆算的。"""
import unittest

from fake_github import FakeRepo, day, mins
from helper import measured
from test_projects import section

SETTINGS, FAILED, SPENT, PEOPLE = "檢查的設定改過", "失敗與偶發失敗", "一個 PR 的時間花在哪裡", "審查負擔、返工與外部貢獻者"
BEHIND = "核准後又改的 PR（%）"


def daily(name, jobs, days=range(1, 91), changed=None):
    """每天一個 PR，1 小時後合併。jobs(第幾天) 是那天跑的檢查；changed 是 {第幾天: 改了哪些檔案}。"""
    r = FakeRepo(name)
    for n in days:
        failed = any(rest[:1] == ["failure"] for _, _, _, *rest in jobs(n))
        r.pr(n, day(n - 1), None if failed else day(n - 1) + mins(60), closed=day(n - 1) + mins(90) if failed else None, changed=(changed or {}).get(n, [f"src/{n}.py"]))
        r.run("pull_request", f"f{n}", f"h{n}", day(n - 1), jobs(n))
    return r


class Settings(unittest.TestCase):
    """期間裡改過檢查的設定，數字就混合了兩種情況，要先說清楚。"""

    def test_new_check(self):
        """第 61 天才加上「前端」；設定檔也在那天改。第 60 天的「舊測試」是最後一次。"""
        jobs = lambda n: [("後端", 0, 4), ("前端", 0, 2) if n > 60 else ("舊測試", 0, 3)]
        m, text = measured(daily("front", jobs, changed={61: [".github/workflows/ci.yml", "src/a.py"]}))
        self.assertEqual(m["檢查的設定改過"], {"改過設定的 PR": [[61, "2026-03-01"]], "中途才有的檢查": {"前端": "2026-03-01"}, "後來沒有的檢查": {"舊測試": "2026-02-28"}})
        said = section(text, SETTINGS)
        for words in ("#61（03/01）", "「前端」從 03/01 才開始執行", "「舊測試」在 02/28 之後就沒有再執行", "混合了改之前和改之後的情況"):
            self.assertIn(words, said)
        self.assertLess(text.index("## " + SETTINGS), text.index("## " + SPENT))  # 放在所有數字之前

    def test_waiting_time_after_the_change(self):
        """等待時間只看最近 30 次。第 61 天改的，30 次都在改之後；第 81 天改的，有 20 次在改之前。"""
        for when, words in ((61, "最近 30 次通過的檢查都在最後一次變動之後，所以等待時間不受影響"), (81, "最近 30 次通過的檢查裡，有 20 次在檢查項目增加或減少之前，所以等待時間也混合了兩種情況")):
            text = measured(daily("when", lambda n: [("後端", 0, 4), *([("前端", 0, 2)] if n >= when else [])]))[1]
            self.assertIn(words, section(text, SETTINGS), when)

    def test_waiting_time_without_the_old_check(self):
        """第 80 天是「e2e」最後一次執行，所以最近 30 次裡，第 61 到 80 天這 20 次都還有「e2e」。"""
        text = measured(daily("gone", lambda n: [("後端", 0, 4), *([("e2e", 0, 9)] if n <= 80 else [])]))[1]
        self.assertIn("最近 30 次通過的檢查裡，有 20 次在檢查項目增加或減少之前", section(text, SETTINGS))

    def test_two_changes(self):
        """第 70、81 天都改了設定。第 61 到 80 天的 20 次用的是 #81 之前的設定，#70 自己那一次也是；#81 自己那一次不是。"""
        text = measured(daily("twice", lambda n: [("後端", 0, 4)], changed={70: [".github/workflows/ci.yml"], 81: [".github/workflows/ci.yml"]}))[1]
        self.assertIn("最近 30 次通過的檢查裡，有 20 次在 #81 改設定之前", section(text, SETTINGS))

    def test_failures_before_and_after(self):
        """第 60 天以前每 5 天失敗一次，60 次裡有 12 次；第 61 天加上「前端」之後，30 次都沒有失敗。"""
        jobs = lambda n: [("後端", 0, 4, *(["failure"] if n <= 60 and n % 5 == 0 else [])), *([("前端", 0, 2)] if n > 60 else [])]
        said = section(measured(daily("fewer", jobs, changed={61: [".github/workflows/ci.yml"]}))[1], SETTINGS)
        self.assertIn("- PR 的自動檢查失敗的比例，在最後一次變動之前是 20%（60 次），之後是 0%（30 次）。", said)

    def test_rare_check_is_not_new(self):
        """每 10 個 PR 才跑一次的檢查，前 9 個沒有跑很正常，不能說是中途才加的。"""
        m, text = measured(daily("rare", lambda n: [("後端", 0, 4), *([("文件", 0, 1)] if n % 10 == 0 else [])]))
        self.assertIsNone(m["檢查的設定改過"])
        self.assertNotIn("## " + SETTINGS, text)

    def test_tried_once(self):
        """只試跑過一兩次的，不算中途才有，也不算後來沒有。"""
        self.assertIsNone(measured(daily("once", lambda n: [("後端", 0, 4), *([("實驗", 0, 1)] if n in (30, 31) else [])]))[0]["檢查的設定改過"])

    def test_bots_only_bump_versions(self):
        """機器人只是升級版本，不列成改過設定。"""
        r = daily("bump", lambda n: [("後端", 0, 4)])
        r.pr(200, day(30, 5), day(30, 6), user="dependabot[bot]", changed=[".github/workflows/ci.yml"])
        self.assertIsNone(measured(r)[0]["檢查的設定改過"])

    def test_only_a_comment(self):
        """第 80 天的 PR 只改了設定檔的註解，檢查沒有變。實際的專案遇過。"""
        r = daily("note", lambda n: [("後端", 0, 4)], changed={40: [".github/workflows/ci.yml"], 80: [".github/workflows/ci.yml", "README.md"]})
        r.patches["m80", ".github/workflows/ci.yml"] = "@@ -70,3 +70,3 @@ jobs:\n       run: x\n-      # 舊的說明\n+      # 新的說明\n+\n       if: y"
        self.assertEqual(measured(r)[0]["檢查的設定改過"]["改過設定的 PR"], [[40, "2026-02-08"]])

    def test_who_changed_it(self):
        """直接推上主線的也算；只有定時執行的設定檔不算；跟著 PR 一起進主線的 commit，算那個 PR 的，不是直接推的。"""
        r = daily("who", lambda n: [("後端", 0, 4)], changed={50: [".github/workflows/ci.yml"]})
        r.push("abc1234def", day(30, 9), changed=[".github/workflows/ci.yml"])
        r.push("0011223344", day(35, 9), changed=[".github/workflows/nightly.yml"])
        r.run("schedule", "main", "m36", day(36), [("掃描", 0, 9)], wf="nightly")
        m, text = measured(r)
        self.assertEqual(m["檢查的設定改過"]["改過設定的 PR"], [["abc1234", "2026-01-30"], [50, "2026-02-18"]])
        self.assertIn("直接推上主線的 abc1234（01/30）、#50（02/18）", section(text, SETTINGS))

    def test_not_sure_it_matters(self):
        """改了設定，但是看不出檢查有沒有變：請人打開看，不能直接說等待時間混合了兩種情況。"""
        said = section(measured(daily("unsure", lambda n: [("後端", 0, 4)], changed={80: [".github/workflows/ci.yml"]}))[1], SETTINGS)
        self.assertIn("最近 30 次通過的檢查裡，有 19 次在 #80 改設定之前。要打開 #80 看改了什麼，才知道等待時間有沒有混合兩種情況", said)
        self.assertIn("可能混合了改之前和改之後的情況", said)

    def test_no_pull_requests(self):
        """不走 PR 的專案，看主線的檢查。"""
        r = FakeRepo("trunk")
        for n in range(1, 61):
            r.push(f"c{n}", day(n))
            r.run("push", "main", f"c{n}", day(n), [("後端", 0, 4), *([("前端", 0, 2)] if n > 30 else [])])
        self.assertEqual(measured(r)[0]["檢查的設定改過"]["中途才有的檢查"], {"前端": "2026-01-31"})

    def test_before_and_after(self):
        """分期比較也列失敗的比例：前 60 天有 18 次失敗（30%），後 30 天沒有。"""
        r = daily("rates", lambda n: [("後端", 0, 4, "failure") if n <= 60 and n % 10 < 3 else ("後端", 0, 4)])
        said = section(measured(r, "--split", "2026-03-01T00:00=改設定之後")[1], "分期比較")
        self.assertIn("| PR 的自動檢查失敗的比例 | 30% | 0% |", said)


class SameCause(unittest.TestCase):
    """同一個故障影響很多 PR，要看得出來是一件事。"""

    def test_one_outage(self):
        """第 10 天外部服務停擺，12 個 PR 都停在「安裝套件」；另外 #100 自己在兩天裡失敗 3 次。"""
        r = daily("outage", lambda n: [("測試", 0, 5)])
        for n in range(201, 213):
            t = day(10, 5) + mins(n - 200)
            r.pr(n, t, None)
            r.run("pull_request", f"f{n}", f"h{n}", t, [("測試", 0, 1, "failure", 1, "安裝套件")])
        r.pr(100, day(20), None)
        for i, t in enumerate((day(20), day(20, 8), day(21))):
            r.run("pull_request", "f100", f"x{i}", t, [("測試", 0, 3, "failure", 1, "單元測試")])
        said = section(measured(r)[1], FAILED)
        self.assertIn("| 測試 | 安裝套件 | 12 | 12 | 01/10（12 次） |", said)
        self.assertIn("| 測試 | 單元測試 | 3 | 1 | 01/20（2 次）、01/21 |", said)
        self.assertIn("「安裝套件」在 01/10 這一天讓 12 個 PR 一起失敗", said)

    def test_many_days(self):
        """分散在很多天的，寫頭尾和共幾天。主線的失敗沒有 PR。"""
        r = daily("spread", lambda n: [("測試", 0, 5, "failure", 1, "整合測試") if n % 10 == 1 else ("測試", 0, 5)])
        r.run("push", "main", "m90", day(89, 9), [("測試", 0, 5, "failure", 1, "部署")])
        said = section(measured(r)[1], FAILED)
        self.assertIn("| 測試 | 整合測試 | 9 | 9 | 9 天，12/31 到 03/21 |", said)
        self.assertIn("| 測試 | 部署 | 1 | 只有主線 | 03/30 |", said)
        self.assertNotIn("一起失敗", said)


class FirstFailure(unittest.TestCase):
    """檢查沒有通過時，作者多久才看到第一個失敗。"""

    def repo(self, slow=("e2e", 0, 50)):
        """90 天，每 9 天有一次：lint 在第 22 分鐘失敗，全部跑完要 50 分鐘。"""
        return daily("first", lambda n: [("lint", 0, 22, "failure") if n % 9 == 0 else ("lint", 0, 22), slow])

    def test_times(self):
        m, text = measured(self.repo())
        self.assertEqual((m["沒有通過的推送（次）"], m["看到第一個失敗中位數（秒）"], m["沒有通過時全部跑完中位數（秒）"]), (10, 1320, 3000))
        self.assertIn("看到第一個失敗的時間：中位數 **22 分 0 秒**，全部檢查跑完要 50 分 0 秒", text)

    def test_stopped_after_the_first_one(self):
        """設定成一有失敗就取消其他檢查：被取消的在第 23 分鐘結束，所以全部結束是 23 分鐘。"""
        r = daily("fast", lambda n: [("lint", 0, 22, "failure"), ("e2e", 0, 23, "cancelled")] if n % 9 == 0 else [("lint", 0, 22), ("e2e", 0, 50)])
        self.assertEqual(measured(r)[0]["沒有通過時全部跑完中位數（秒）"], 1380)

    def test_too_few(self):
        """只有 3 次沒有通過，不列中位數。"""
        m, text = measured(daily("few", lambda n: [("lint", 0, 22, "failure") if n % 30 == 0 else ("lint", 0, 22)]))
        self.assertEqual((m["沒有通過的推送（次）"], m["看到第一個失敗中位數（秒）"]), (3, None))
        self.assertNotIn("看到第一個失敗", section(text, "現在的等待時間：最近 30 次通過的 PR 檢查"))


class NextSlowest(unittest.TestCase):
    """最慢的那一項變快之後，換誰最慢、最多能省到哪裡。"""

    def told(self, *jobs):
        return measured(daily("next", lambda n: list(jobs)))[1]

    def test_side_by_side(self):
        """「測試」15 分、「建置」5 分同時跑：測試不花時間，也還要等建置 5 分鐘。"""
        self.assertIn("就算「測試」完全不花時間，作者還是要等 5 分 0 秒，因為接下來最後才跑完的是「建置」", self.told(("測試", 0, 15), ("建置", 0, 5), ("lint", 0, 1)))

    def test_one_after_another(self):
        """「測試」（5 分）接在「建置」（8 分）後面跑。建置不花時間時，測試也會提早開始，所以剩 5 分鐘。"""
        self.assertIn("就算「建置」完全不花時間，作者還是要等 5 分 0 秒，因為接下來最後才跑完的是「測試」", self.told(("建置", 0, 8), ("測試", 480, 5), ("lint", 0, 3)))

    def test_only_one(self):
        """只有一項檢查，沒有下一個。"""
        self.assertNotIn("完全不花時間", self.told(("測試", 0, 15)))


class Behind(unittest.TestCase):
    """核准之後又改了內容，沒有人再看過就合併。"""

    def repo(self):
        """25 個 PR 都有人核准第一版。#1–#5 之後又改；#6 又改但 rita 再看過；#7 只是把主線併進來；#8 重寫了提交，看不出改了什麼；其他沒有再改。
        看得出來的 24 個裡有 5 個，20.8%。"""
        r = FakeRepo("behind")
        for n in range(1, 26):
            r.pr(n, day(n * 3), day(n * 3, 9), changed=[f"src/{n}.py"], head=f"h{n}")
            first = f"h{n}" if n > 8 else f"v{n}"
            r.event(n, "committed", day(n * 3), sha=first if n != 8 else "h8", message="改", parents=[{}], committer={"date": f"{day(n * 3):%Y-%m-%dT%H:%M:%SZ}"})
            r.event(n, "reviewed", day(n * 3, 4), "rita", state="approved", commit_id=first)
            if n <= 7:
                r.event(n, "committed", day(n * 3, 5), sha=f"h{n}", message="再改", parents=[{}, {}] if n == 7 else [{}], committer={"date": f"{day(n * 3, 5):%Y-%m-%dT%H:%M:%SZ}"})
        r.event(6, "reviewed", day(18, 6), "rita", state="commented", commit_id="h6")
        r.event(8, "head_ref_force_pushed", day(24, 5))
        return r

    def test_share(self):
        m, text = measured(self.repo())
        self.assertEqual((m["有人核准過的 PR（個）"], m[BEHIND]), (24, 20.8))
        said = section(text, PEOPLE)
        self.assertIn("有人核准過的 PR 有 24 個，其中 5 個（21%）在核准之後又改了內容，沒有人再看過就合併：#1、#2、#3、#4、#5", said)
        self.assertIn("另有 1 個在核准之後重寫過提交", said)

    def test_nobody_approves(self):
        m, text = measured(daily("none", lambda n: [("測試", 0, 5)]))
        self.assertIsNone(m[BEHIND])
        self.assertNotIn("核准過的 PR", text)

    def test_text_is_not_kept(self):
        """提交訊息不存，只記是不是把別的分支併進來。"""
        import json
        from helper import kept
        saved = json.dumps(kept(self.repo()), ensure_ascii=False)
        self.assertNotIn("再改", saved)


class NotMerged(unittest.TestCase):
    """沒有合併的 PR 也要看得到。"""

    def test_sentence(self):
        """打開 80 個：合併 40、還開著 20（最久的開了 88 天）、關掉 20。"""
        r = FakeRepo("open")
        for n in range(1, 81):
            r.pr(n, day(n, 0), day(n, 1) if n % 2 else None, closed=day(n, 5) if n % 4 == 0 else None)
        m, text = measured(r)
        self.assertEqual([m[k] for k in ("打開的一般 PR（個）", "新開並已合併的 PR（個）", "還沒合併的 PR（個）", "關掉、沒有合併的 PR（個）")], [80, 40, 20, 20])
        self.assertIn("這段期間打開的一般 PR 有 80 個：合併了 40 個，還開著 20 個（最久的是 #2，已經開了 88.0 天），關掉、沒有合併 20 個。", section(text, SPENT))

    def test_opened_earlier(self):
        """更早打開、這段期間才關掉的，另外說，不混在一起。"""
        r = daily("early", lambda n: [("測試", 0, 5)])
        r.pr(200, day(-5), None, closed=day(20))
        r.pr(201, day(-5), day(20))
        m, text = measured(r)
        self.assertEqual((m["打開的一般 PR（個）"], m["關掉、沒有合併的 PR（個）"]), (90, 0))
        self.assertIn("更早就打開的 PR，有 1 個在這段期間合併，1 個關掉、沒有合併", section(text, SPENT))


if __name__ == "__main__":
    unittest.main()
