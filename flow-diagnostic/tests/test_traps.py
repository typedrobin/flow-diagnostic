"""數字看起來變好、其實不是改善的情況。預期值是用紙筆算的。"""
import unittest

from fake_github import END, FakeRepo, day, iso, mins, required
from helper import asked, compared, figures, kept, measured, named
from test_compare import GOAL, faster, last, row
from test_details import each

HOUR, DAY = 60, 1440
FIRST = "等第一次審查中位數（分）"
WHOLE = "開出到合併中位數（分）"


def goal(metric, first, hope, aim, **more):
    return {**GOAL, "指標": metric, "原本": first, "預期": hope, "目標": aim, **more}


class SomethingElseChanged(unittest.TestCase):
    def test_settings_changed_again(self):
        """第 60 天做完上次的建議（#900），第 70 天另一個 PR（#950）又改了檢查的設定：變快不一定是上次建議的功勞。上次建議的 PR 自己不算。"""
        self.assertNotIn("檢查的設定又改過", compared(faster(), last(), "1=#900")[0])
        r = faster()
        r.pr(950, day(70, 1), day(70, 2), changed=[".github/workflows/ci.yml"], title="換工具")
        text = compared(r, last(), "1=#900")[0]
        self.assertEqual(row(text, "等待時間中位數")[6], "達到")
        self.assertIn("又有 1 個改動改過檢查的設定：#950（2026-03-11）", text.partition("## 檢查的設定又改過")[2])


class StillWaiting(unittest.TestCase):
    """改善之後的時間，只看改善之後才開的 PR；還沒合併的也要算進去。"""

    def test_half_of_them(self):
        """6 個完成（10 到 60），2 個到 25 還沒完成。完成 20 時剩 6/8；到 30 時只剩 4 個還看得到，剩 6/8 × 3/4；到 40 時再乘 2/3，是 0.375，低於一半，所以是 40。只看完成的會說 35。"""
        self.assertEqual(figures.mid([10, 20, 30, 40, 50, 60], still=[25, 25]), 40)
        self.assertEqual(figures.mid([10, 20, 30, 40, 50, 60]), 35)
        self.assertEqual(figures.mid([10, 20, 30, 40, 50], still=[90] * 5), 50)  # 剛好一半完成
        self.assertEqual(figures.mid([10, 20, 30, 40, 50, 60], still=[90] * 4), 55)  # 第 5 個完成時剛好一半，和下一個的中間
        self.assertIsNone(figures.mid([10, 20, 30, 40, 50], still=[90] * 6))  # 超過一半還沒完成，看不出來
        self.assertIsNone(figures.mid([10, 20, 30, 40], still=[90]))
        low, high = figures.spread([10, 20, 30, 40, 50, 60], still=[25, 25])
        self.assertTrue(low <= 40 <= high, (low, high))

    def rota(self, until=END):
        """每天開 2 個 PR。第 60 天 1 點排了審查輪值（#900）：之前每個等 10 天才有人審，之後都只等 1 天；審完 10 分鐘就合併。"""
        r, n = FakeRepo("x"), 0
        for d in range(1, 90):
            for h in (3, 9):
                n, t = n + 1, day(d, h)
                seen = t + mins((10 if d < 60 else 1) * DAY)
                merged = seen + mins(10) if seen + mins(10) < until else None
                r.pr(n, t, merged, changed=[f"src/{n}.py"])
                r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 5)])
                if merged:
                    r.event(n, "reviewed", seen, "bob", state="approved")
        r.pr(900, day(60, 0), day(60, 1), changed=[".github/CODEOWNERS"], title="排輪值")
        return r

    def test_opened_before_does_not_count(self):
        """第 71 天零點：第 60 到 69 天開的 20 個都合併了，每個等 1 天。更早開、這時候才合併的也有 20 個，等的是改善之前的 10 天，不能算進來。"""
        text, metrics, now = compared(self.rota(day(71)), last(goal(FIRST, 10 * DAY, DAY, "<= 2880")), "1=#900", until=day(71))
        self.assertEqual(row(text, "等第一次審查中位數")[1:7], ["10.0 天", "24.0 小時", "-90%", "24.0 小時（-90%）", "2.0 天以下", "達到"])
        self.assertEqual(row(text, "等第一次審查中位數")[7], "2026-03-01 起 20 個新開並已合併的 PR")
        self.assertIn("更早就打開的 PR，有 20 個在這段期間合併", metrics)
        self.assertEqual((now[FIRST], now["新開並已合併的 PR（個）"], now["合併的一般 PR（個）"]), (DAY, 20, 40))

    def test_not_enough_new_ones(self):
        """第 65 天零點：第 60 到 63 天開的 8 個合併了。還差 12 個；最近 30 天合併 60 + 8 + 1 = 69 個，每天 2.3 個，要 5.2 天；
        新開的 PR 以前要 10 天才合併，現在才過 4.96 天，還要再等 5.04 天；加起來 10.3 天，算 11 天，是 3 月 17 日。"""
        r, old = self.rota(day(65)), last(goal(FIRST, 10 * DAY, DAY, "<= 2880"), numbers={WHOLE: 10 * DAY})
        self.assertEqual(row(compared(r, old, "1=#900", until=day(65))[0], "等第一次審查中位數")[6], "還看不出來（要 20 個新開並已合併的 PR，現在 8 個）")
        text, _ = asked(r, old, "--live", "1=#900", until=day(65))
        self.assertIn(f"| {named('等第一次審查中位數')} | 1 | 2026-03-01 | 20 個新開並已合併的 PR | 8 個 | 2026-03-17 |", text)

    def stuck(self):
        """第 60 天起每天開 3 個：一個 1 小時合併，一個 5 天合併，一個一直沒有人理。第 90 天零點看：1 小時的 30 個；5 天的 25 個合併了，5 個還沒滿 5 天；沒人理的 30 個。
        1 小時後剩 60/90；滿 5 天時還看得到 50 個（沒人理的只有 25 個開滿 5 天），其中 25 個在這時合併，剩 60/90 × 25/50 = 1/3，低於一半，所以是 5 天。只看合併的 55 個，會說是 1 小時。"""
        r = FakeRepo("x")
        for d in range(5, 60):
            r.pr(d, day(d, 3), day(d, 3) + mins(2 * DAY), changed=[f"src/{d}.py"])
            r.event(d, "reviewed", day(d, 3) + mins(2 * DAY - 10), "bob", state="approved")
        for d in range(60, 90):
            for i, wait in enumerate((HOUR, 5 * DAY, None), 1):
                n, t = d * 10 + i, day(d, 3 + i)
                done = wait and t + mins(wait) < END
                r.pr(n, t, t + mins(wait) if done else None, changed=[f"src/{n}.py"])
                r.run("pull_request", f"f{n}", f"h{n}", t, [("test", 0, 5)])
                if done:
                    r.event(n, "reviewed", t + mins(wait - 10), "bob", state="approved")
        r.pr(900, day(60, 0), day(60, 1), changed=[".github/CODEOWNERS"], title="排輪值", user="dependabot[bot]")
        return r

    def test_the_ones_nobody_answers(self):
        text, metrics, now = compared(self.stuck(), last(goal(WHOLE, 2 * DAY, DAY, "<= 1440"), goal(FIRST, 2 * DAY - 10, DAY, "<= 1440")), "1=#900")
        self.assertEqual((now[WHOLE], now[FIRST]), (5 * DAY, 5 * DAY - 10))
        self.assertEqual((row(text, "開出到合併中位數")[6], row(text, "等第一次審查中位數")[6]), ("**沒達到**", "**沒達到**"))
        self.assertIn("這段期間打開的一般 PR 有 90 個：合併了 55 個，還開著 35 個（最久的是 #603，已經開了 29.8 天）。", metrics)
        self.assertEqual((now["還沒合併的 PR（個）"], now["關掉、沒有合併的 PR（個）"]), (35, 0))

    def test_first_time(self):
        """沒有上一次也一樣：30 個合併的都開 1 小時；第 80 天開的 10 個還沒合併，另外 6 個關掉了。一半以上 1 小時內合併，所以還是 1 小時，但要說清楚有幾個沒有合併。"""
        r = FakeRepo("open")
        for n, _ in each(r, 30, 60):
            pass
        for n in range(101, 111):
            r.pr(n, day(80))
        for n in range(201, 207):
            r.pr(n, day(70), closed=day(75))
        m, text = measured(r)
        self.assertEqual((m[WHOLE], m["還沒合併的 PR（個）"], m["關掉、沒有合併的 PR（個）"]), (60, 10, 6))
        self.assertIn("這段期間打開的一般 PR 有 46 個：合併了 30 個，還開著 10 個（最久的是 #101，已經開了 9.9 天），關掉、沒有合併 6 個。", text)

    def test_where_open_ones_are_now(self):
        """還開著的 PR 停在哪一段：草稿、沒人審、審過還沒核准、核准了還沒合併。已經走完的那幾段，時間是確定的。"""
        r = FakeRepo("where")
        for n, t in each(r, 20, 300):
            r.event(n, "reviewed", t + mins(120), "bob", state="approved")
        for n in range(101, 106):  # #101 一直是草稿；#102 沒有人審；#105 開了又改回草稿
            r.pr(n, day(80), draft=n in (101, 105))
        r.event(105, "convert_to_draft", day(80) + mins(1), "alice")
        r.event(103, "reviewed", day(80) + mins(60), "bob", state="changes_requested")
        r.event(104, "reviewed", day(80) + mins(60), "bob", state="approved")
        m, text = measured(r)
        # 等第一次審查：20 個 120 分，加上 #103、#104 的 60 分，是 22 個；#102 到現在還沒有人審
        self.assertEqual(m[FIRST], 120)
        self.assertEqual(m["等合併中位數（分）"], 180)
        self.assertIn("這段期間打開的一般 PR 有 25 個：合併了 20 個，還開著 5 個", text)

    def test_merged_later_was_still_open(self):
        """只看到第 50 天為止：第 49 天開、第 60 天才合併的，那時候還開著。"""
        r = FakeRepo("then")
        for n, _ in each(r, 24, 60):
            pass
        r.pr(100, day(49), day(60))
        m, _ = measured(r, "--until", iso(day(50)), days="50")
        self.assertEqual((m["還沒合併的 PR（個）"], m[WHOLE]), (1, 60))



WAIT, BARE = "等待時間中位數（秒）", "沒有獨立驗證的 PR（%）"


def daily(checks, open_for=60, seen=None, until=90, begin=5):
    """每天 6 點開一個 PR，開 open_for 分鐘。checks(第幾天) 回傳那天跑哪些檢查：[(名稱, 排隊秒, 分鐘)]；seen 是開多久之後有人核准。改善是 #900，第 60 天 5 點合併。"""
    r = FakeRepo("x")
    for d in range(begin, until):
        t, wait = day(d, 6), open_for(d) if callable(open_for) else open_for
        r.pr(d, t, t + mins(wait), changed=[f"src/{d}.py"])
        if checks(d):
            r.run("pull_request", f"f{d}", f"h{d}", t, checks(d))
        if seen and seen(d):
            r.event(d, "reviewed", t + mins(seen(d)), "bob", state="approved")
    r.pr(900, day(60, 1), day(60, 5), changed=[".github/workflows/ci.yml"], title="改善")
    return r


def before(r, *goals, raw=False):
    """第 60 天做的上一次診斷。"""
    numbers = measured(r, "--until", iso(day(60)), days="60")[0]
    ready = [{**g, "原本": numbers[g["指標"]]} for g in goals]
    return {**last(*ready), "metrics.json": numbers, **({"github.json": kept(r, "--until", iso(day(60)), "--days", "60")} if raw else {})}


class FewerChecks(unittest.TestCase):
    """檢查少跑了，等待時間當然變短。要先查清楚為什麼少跑，才能說達到目標。"""
    AIM = goal(WAIT, 900, 480, "<= 600")
    E2E = staticmethod(lambda d: [("test (3.12)" if d < 60 else "test (3.13)", 0, 5)] + ([("e2e", 0, 15)] if d < 60 else []))

    def result(self, r, old, why=None):
        text = compared(r, old, "1=#900", hand=[], why=why)[0] if why is not None else compared(r, old, "1=#900")[0]
        return row(text, "等待時間中位數")[6], text.partition("## 比上次少跑的檢查")[2].partition("\n## ")[0]

    def test_dropped(self):
        """e2e 要 15 分鐘，test 要 5 分鐘。第 60 天起 e2e 不跑了：15 分變成 5 分，但不能說達到。test 只是換了版本，不算少跑。"""
        r = daily(self.E2E)
        old = before(r, self.AIM)
        self.assertEqual(old["metrics.json"][WAIT], 900)
        result, said = self.result(r, old)
        self.assertEqual(result, "**要先查原因**（e2e 變少了）")
        self.assertIn("| e2e | 每次推送都跑，中位數 15 分 0 秒 | 沒有跑 | 看不到它在別的地方跑 | **還沒寫** |", said)
        self.assertNotIn("| test", said)

    def test_reason_is_written(self):
        """查清楚、寫進計畫之後，再比一次：數字達到了，但要說是因為刪掉一項檢查。"""
        r = daily(self.E2E)
        result, said = self.result(r, before(r, self.AIM), {"e2e": "刪掉了"})
        self.assertEqual(result, "達到（e2e：刪掉了）")
        self.assertIn("| 刪掉了：", said)

    def test_only_when_needed(self):
        """只有三分之一的推送要跑 e2e：第 60 到 89 天的 30 次，10 次有跑。"""
        r = daily(lambda d: [("test", 0, 5)] + ([("e2e", 0, 15)] if d < 60 or d % 3 == 0 else []))
        result, said = self.result(r, before(r, self.AIM))
        self.assertEqual(result, "**要先查原因**（e2e 變少了）")
        self.assertIn("| 33% 的推送會跑，中位數 15 分 0 秒 |", said)
        self.assertEqual(self.result(r, before(r, self.AIM), {"e2e": "依改動的檔案略過"})[0], "達到（e2e：依改動的檔案略過）")

    def test_same_kind_of_push(self):
        """第 60 天起，三分之二的推送不必跑 e2e：中位數從 15 分變成 5 分。可是要跑 e2e 的那種推送，一樣等 15 分，並沒有變快。"""
        r = daily(lambda d: [("test", 0, 5)] + ([("e2e", 0, 15)] if d % 3 == 0 or d < 60 and d % 3 == 1 else []))
        old = before(r, self.AIM)
        text = compared(r, old, "1=#900")[0].partition("## 同一種推送放在一起比")[2].partition("\n## ")[0]
        self.assertIn("| e2e | 有跑 | 15 分 0 秒（20 次） | 15 分 0 秒（10 次） |", text)
        self.assertIn("| e2e | 沒跑 | 5 分 0 秒（10 次） | 5 分 0 秒（20 次） |", text)
        now, said = measured(r, days="30")
        self.assertEqual([now["每一項檢查"]["e2e"][k] for k in ("有跑時等多久（秒）", "沒跑時等多久（秒）")], [900, 300])
        self.assertIsNone(now["每一項檢查"]["test"]["沒跑時等多久（秒）"])
        self.assertIn("| e2e | 10 | 15 分 0 秒 | 20 | 5 分 0 秒 |", said)
        steady = daily(lambda d: [("test", 0, 5)])
        self.assertNotIn("同一種推送", compared(steady, before(steady, self.AIM), "1=#900")[0])

    def test_usual_ups_and_downs(self):
        """本來就只有一部分的推送會跑的檢查：30 次裡 15 次變成 12 次，可能只是剛好，不算變少。"""
        r = daily(lambda d: [("test", 0, 15 if d < 60 else 5)] + ([("docs", 0, 1)] if d % 2 == 0 and d < 84 else []))
        result, said = self.result(r, before(r, self.AIM))
        self.assertEqual((result, said), ("達到", ""))

    def test_fewer_copies(self):
        """測試本來分成 4 份，現在只跑 2 份：每次少跑兩項，也要查。"""
        r = daily(lambda d: [(f"test ({i}/4)", 0, 15 if d < 60 else 5) for i in range(1, 5 if d < 60 else 3)])
        result, said = self.result(r, before(r, self.AIM))
        self.assertEqual(result, "**要先查原因**（test 變少了）")
        self.assertIn("| test | 每次推送都跑，每次 4 項，中位數 15 分 0 秒 | 每次推送都跑，每次 2 項，中位數 5 分 0 秒 |", said)

    def test_where_it_went(self):
        """e2e 改成合併之後才在主線跑；lint 還在 PR 上跑，但規則不再要求它通過。"""
        r = daily(lambda d: [("test", 0, 5), ("lint", 0, 2)] + ([("e2e", 0, 15)] if d < 60 else []))
        r.rules = [required("test", "lint", "e2e")]
        old = before(r, self.AIM)
        for d in range(60, 90):
            r.run("push", "main", f"m{d}", day(d, 7), [("e2e", 0, 15)])
        r.rules = [required("test")]
        said = self.result(r, old)[1]
        self.assertIn("| e2e | 每次推送都跑，中位數 15 分 0 秒 | 沒有跑 | 主線 | **還沒寫** |", said)
        self.assertIn("| lint | 每次推送都跑，中位數 2 分 0 秒 | 有跑，但不用等它通過 | PR | **還沒寫** |", said)

    def test_failures_can_be_hidden_too(self):
        """常失敗的檢查拿掉，失敗率也會變好看：一樣要先查原因。"""
        r = daily(lambda d: [("test", 0, 5)] + ([("e2e", 0, 15, "failure" if d % 4 == 0 else "success")] if d < 60 else []))
        text = compared(r, before(r, goal("PR 檢查失敗（%）", 25, 0, "<= 5")), "1=#900")[0]
        self.assertEqual(row(text, "PR 檢查失敗")[6], "**要先查原因**（e2e 變少了）")

    def test_last_time_did_not_say(self):
        """上次沒有留下每一項檢查的紀錄，也沒有原始資料：不能確認，要說清楚。"""
        r = daily(lambda d: [("test", 0, 10 if d < 60 else 6)])
        text = compared(r, last(), "1=#900")[0]
        self.assertEqual(row(text, "等待時間中位數")[6], "達到")
        self.assertIn("看不出有沒有檢查比上次少跑", text)


class GotWorseElsewhere(unittest.TestCase):
    """數字達到了，卻是犧牲別的換來的，不算達到。"""
    AIM = goal(WHOLE, 600, 300, "<= 360")

    def less_care(self):
        """改善之後沒有人審、檢查也沒跑完就合併：10 小時變成 5 分鐘。"""
        r = daily(lambda d: [("test", 0, 20)], open_for=lambda d: 600 if d < 60 else 5, seen=lambda d: 540 if d < 60 else None)
        r.rules = [required("test")]
        return r

    def test_nobody_looks_any_more(self):
        """沒有設定要看什麼時，看獨立驗證。改善之後 30 個 PR 都沒有。"""
        r = self.less_care()
        text = compared(r, before(r, self.AIM), "1=#900")[0]
        self.assertEqual(row(text, "開出到合併中位數")[6], f"**不算達到**（{named('沒有獨立驗證的 PR')} 從 0% 變成 100%）")
        self.assertIn("有目標的 1 項：達到 0 項、沒達到 0 項、還看不出來 0 項、不算達到 1 項", text)

    def test_named_in_the_goal(self):
        """目標自己寫明哪個數字不能變差。等待時間沒有變，所以算達到；沒有說要看獨立驗證，就不看。"""
        r = self.less_care()
        text = compared(r, before(r, {**self.AIM, "不能變差": ["排隊中位數（秒）"]}), "1=#900")[0]
        self.assertEqual(row(text, "開出到合併中位數")[6], "達到")

    def test_counted_by_hand(self):
        """後端的測試有 1,000 個，不能變少。數字變大是好事，變小才是變差；數出來的數字沒有起伏，少 8% 也算。沒有再數一次，就不能說達到。"""
        tests = {"指標": "後端的測試（個）", "數值": 1000, "看了幾筆": 1, "哪天量的": "2026-02-28", "怎麼量": "看測試報告的總數", "越高越好": True}
        old = last({**GOAL, "不能變差": [tests["指標"]]}, hand=[tests])
        for value, said in ((1200, "達到"), (920, "**不算達到**（後端的測試 從 1,000 變成 920）")):
            text = compared(faster(), old, "1=#900", hand=[{**tests, "數值": value, "哪天量的": "2026-03-30"}])[0]
            self.assertEqual(row(text, "等待時間中位數")[6], said)
        for again in (None, [tests]):  # 沒有寫，或從上次照抄
            text = compared(faster(), old, "1=#900", hand=again)[0]
            self.assertEqual(row(text, "等待時間中位數")[6], "**還沒量**（不能變差的「後端的測試」還沒有再量）")
            self.assertIn("達到 0 項", text)

    def test_normal_ups_and_downs(self):
        """55 個裡 1 個沒有獨立驗證，變成 30 個裡 1 個：在平常的起伏之內，照樣算達到。"""
        r = daily(lambda d: [] if d in (20, 70) else [("test", 0, 20)], open_for=lambda d: 600 if d < 60 else 30)
        text = compared(r, before(r, self.AIM), "1=#900")[0]
        self.assertEqual(row(text, "開出到合併中位數")[6], "達到")


class AlreadyGettingBetter(unittest.TestCase):
    """本來就在變好，不能全部算成改善的功勞。"""
    AIM = goal(WHOLE, 600, 300, "<= 330")

    def falling(self, after):
        """第 5 到 32 天每個 PR 開 10 小時，第 33 到 59 天開 5 小時；第 60 天做了改善，之後開 after 分鐘。"""
        return daily(lambda d: [("test", 0, 5)], open_for=lambda d: (600 if d < 33 else 300 if d < 60 else after) + d % 5)

    def test_no_further(self):
        """上次整段的中位數是 10 小時左右（前半多一天），現在 5 小時，看起來少了一半；其實上次的後半段就已經是 5 小時。"""
        r = self.falling(300)
        text = compared(r, before(r, self.AIM, raw=True), "1=#900")[0]
        self.assertEqual(row(text, "開出到合併中位數")[6], "達到")
        self.assertIn(f"- {named('開出到合併中位數')}：上次的前半段是 10.0 小時，後半段已經是 5.0 小時。和後半段比，這次沒有再變好，所以不能算成這次改善的功勞。", text)

    def test_even_better(self):
        r = self.falling(100)
        text = compared(r, before(r, self.AIM, raw=True), "1=#900")[0]
        self.assertIn("後半段已經是 5.0 小時。和後半段比，這次又變了 -66%，所以只有這一部分可能是這次改善的功勞。", text)

    def test_cannot_tell(self):
        """沒有上次的原始資料，或上次的資料分成前後兩半之後不到 20 筆：看不出來就要說看不出來，不能不提。"""
        r = self.falling(300)
        self.assertIn(f"看不出「{named('開出到合併中位數')}」在改善之前是不是就已經在變好：沒有上次的原始資料。", compared(r, before(r, self.AIM), "1=#900")[0])
        r = daily(lambda d: [("test", 0, 5)], open_for=lambda d: (600 if d < 60 else 300) + d % 5, begin=30)
        self.assertIn(f"看不出「{named('開出到合併中位數')}」在改善之前是不是就已經在變好：上次的資料分成前後兩半之後，每一半不到 20 筆。", compared(r, before(r, self.AIM, raw=True), "1=#900")[0])

    def test_steady_before(self):
        r = daily(lambda d: [("test", 0, 5)], open_for=lambda d: (600 if d < 60 else 300) + d % 5)
        text = compared(r, before(r, self.AIM, raw=True), "1=#900")[0]
        self.assertEqual(row(text, "開出到合併中位數")[6], "達到")
        self.assertNotIn("後半段", text)


if __name__ == "__main__":
    unittest.main()
