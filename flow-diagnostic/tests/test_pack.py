"""交件前的檢查和打包：少一項、留白、順序不對、數字查不到出處、有電子郵件或密鑰、日期算錯，都不能打包。"""
import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helper import asked, gh_api, measure, named, pack, plain, previous, run, gates
from test_measure import by_hand
from test_previous import NUMBERS

ROWS = [str(n) for n in range(1, 60)]
LETTERS = list("ABCDEFGHIJKLMNOP")
PLAN = {"kind": "計畫", "repo": "acme/multi", "建議": [{"編號": "1", "做什麼": "測試分成兩份同時跑", "看哪裡": [".github/workflows/ci.yml"], "預計做完": "2026-04-10"}],
        "目標": [{"指標": "等待時間中位數（秒）", "原本": 381, "預期": 230, "目標": "<= 250", "靠哪幾項": ["1"], "需要": 20, "不能變差": ["沒有獨立驗證的 PR（%）"]}],
        "自己量的": [{"指標": "說明有寫驗證方式的 PR（%）", "數值": 40, "看了幾筆": 30, "怎麼量": "平均抽 30 個合併的 PR，看說明", "哪天量的": "2026-03-31", "越高越好": True}],
        "失敗原因": [{"原因": "程式或測試寫錯", "次數": 7, "怎麼看出來的": "建置的錯誤訊息，後來沒有合併"}, {"原因": "疑似誤報", "次數": 7, "怎麼看出來的": "沒改程式，重跑就過"}],
        "證據": [{"問題": 1, "重點": "等待時間", "把握": "中", "根據": "看最近 21 次自動檢查的紀錄，還沒有試改過"}],
        "把關確認": [{"檢查": "test", "是什麼": "真的檢查", "怎麼看出來的": "設定檔執行全部的測試"}]}
WAIT, BARE = named("等待時間中位數"), named("沒有獨立驗證的 PR")
WORDS = "\n".join(f"- **{word}**：{plain.TERMS[word]}。" for word in ("PR", "合併", "推送", "自動檢查", "中位數", "誤報", "獨立驗證"))
CONFIRMED = "獨立驗證（合併之前，有作者以外的人或程式確認過）：有改程式的 PR 有 21 個，全部都確認過。"
UNSEEN = "作者打開 PR 之前花了多久寫程式，GitHub 沒有紀錄，所以量不到。"
said = plain.TERMS.get
TOLD = "".join(f"先說明{word}（{said(word)}）。" for word in ("推送", "自動檢查", "中位數"))
FATE = "這段期間打開的一般 PR 有 35 個：團隊合併了 28 個，另外 7 個被關掉、沒有合併。"
QUICK = "自動檢查沒有通過的時候，作者等 70 秒才看到第一個失敗。"
NEXT = "做完之後，最後才跑完的自動檢查會變成 test (3.11)。"
SURE = "**把握：中**。量測程式看了 21 次自動檢查，結果都一樣"
GUARD = f"等待的時間變短的同時，「{BARE}」不能變高。"
FIRST = "這份報告是第一份基準，沒有上一次可以比較。"
REPORT = f"""# multi 診斷報告書

版本：{pack.VERSION}。這份報告看的是 2026-02-10 到 2026-03-31 的紀錄。{FIRST}

## 摘要

自動測試只有一份，所以作者每次推送（{said("推送")}）都要多等。建議把測試分成兩份同時執行，等待的時間可以少四成。

**最有感的發現**

1. **每次都要等。** 作者推送改動之後，等自動檢查（{said("自動檢查")}）跑完的時間是 6 分 21 秒。
2. **失敗有一半不是程式的錯。** 最近 14 次失敗裡，疑似誤報（{said("誤報")}）有 7 次。
3. **沒有人跳過檢查。** 有改程式的 PR（一份等大家確認的改動）有 21 個，合併（把改動放進正式版本）之前全部都確認過。

這次沒有需要你決定的事。

## 現況基準

{FATE}

作者推送改動之後，等自動檢查跑完的時間是 6 分 21 秒，看的是中位數（{said("中位數")}）。{UNSEEN}

最近 14 次失敗的原因：程式或測試寫錯 7 次、疑似誤報 7 次。{QUICK}

{CONFIRMED}

## 問題與原因

**問題 1：測試只分成一份**

- **發生了什麼事**：最後才跑完的自動檢查，每一次都是 test (3.12)。
- **有什麼影響**：作者每次推送都要等 6 分 21 秒。
- **為什麼會發生**：設定檔只寫了一份測試。
- {SURE}。

## 建議：改什麼、怎麼改

**建議 1：把測試分成兩份同時執行**

- **誰要做什麼**：負責人在設定檔把測試分成兩份。
- **做完會怎樣**：作者每次推送都少等四成。{NEXT}
- **怎麼確認做好了**：負責人看 20 次自動檢查的時間。
- **怎麼復原**：負責人把設定改回一份。

## 風險

沒有。

## 下次的目標

| 指標 | 現在 | 目標 |
|---|---|---|
| {WAIT} | 6 分 21 秒 | 4 分 10 秒以下 |

{GUARD}

建議下次診斷：2026-05-18 以後（4 月 10 日前做完的話）。

壓縮檔的原始資料裡有人名和帳號，使用或分享的時候請小心。

## 名詞表

{WORDS}
"""

def aims(report, *rows):
    """在「下次的目標」那張表多加幾列。"""
    return report.replace("| 4 分 10 秒以下 |", "\n".join(["| 4 分 10 秒以下 |", *rows]))


def grid(names, skip=(), **cells):
    """檢查表。cells 是 {編號: 換掉的那一列}。"""
    rows = [cells.get(f"r{n}", f"| {n} | 第 {n} 項 | .github/workflows/ci.yml | 測試占等待時間的 40%。 | 採用，寫在建議 1。 |") for n in names if n not in skip]
    return "\n".join(["| 編號 | 檢查什麼 | 看了什麼 | 這個專案的情況 | 怎麼處理 |", "|---|---|---|---|---|", *rows])


START = """## 開工用的文字

### 建議 1：把測試分成兩份同時執行

```text
請在 GitHub 專案 acme/multi 把測試分成兩份同時執行。

## 為什麼要做：test (3.12) 只有一份，作者每次推送都要多等。
要做什麼：修改 .github/workflows/ci.yml。
不要做什麼：不要刪掉任何測試。
試過的改動：還沒有試過。
怎麼確認做好了：執行的測試數量和現在一樣。
什麼時候停下來：等待的時間少不到兩成，就先不要合併。
怎麼復原：還原同一個 PR。
```
"""


def appendix(items=None, people=None, start=START):
    return f"# 附錄\n\n## 75 項檢查結果\n\n### 合作方式（16 項）\n\n{people or grid(LETTERS)}\n\n### 自動檢查（59 項）\n\n#### 量測\n\n{items or grid(ROWS[:20])}\n\n#### 其他\n\n{'' if items else grid(ROWS[20:])}\n\n{start}\n## 其他\n\n| 1 | 別的表 |\n"


class Packing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """量一次，之後每個測試都用這份結果。"""
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.base = Path(folder.name)
        run(measure, by_hand(), "--out", folder.name, "--tz", "+00:00", "--days", "49")

    def packed(self, report=REPORT, notes=None, plan=PLAN, files=(), drop=()):
        """把這些檔案放在一起打包。回傳（壓縮檔的內容, 印出來的文字）；被擋下時回傳（None, 原因）。"""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        out, said = Path(folder.name), io.StringIO()
        whole = {**{p.name: p.read_text(encoding="utf-8") for p in self.base.iterdir() if p.is_file()}, "診斷報告書.md": report, "附錄.md": notes or appendix(), "plan.json": json.dumps(plan, ensure_ascii=False), **dict(files)}
        for name, text in whole.items():
            if name not in drop:
                (out / name).write_text(text, encoding="utf-8")
        try:
            with contextlib.redirect_stdout(said):
                pack.main([str(out)])
        except SystemExit as stop:
            self.assertEqual(list(out.glob("*.zip")), [])
            return None, str(stop)
        self.made = next(out.glob("*.zip"))
        with zipfile.ZipFile(self.made) as z:
            self.flags = {i.filename: i.flag_bits for i in z.infolist()}
            return {i.filename: z.read(i).decode("utf-8") for i in z.infolist()}, said.getvalue()

    def refused(self, expected, **changes):
        made, said = self.packed(**changes)
        self.assertIsNone(made, f"應該要擋下來：{expected}")
        self.assertIn(expected, said)


class Pack(Packing):
    def test_complete(self):
        made, said = self.packed()
        self.assertEqual(sorted(made), ["原始資料/github.json", "原始資料/metrics.json", "原始資料/metrics.md", "原始資料/plan.json", "診斷報告書.md", "附錄.md"])
        self.assertEqual(self.made.name, "診斷報告書_multi_2026-03-31.zip")
        self.assertTrue(all(bits & 0x800 for name, bits in self.flags.items()), "中文檔名要標明是 UTF-8")
        self.assertIn("人名", said)
        self.assertIn("## 下次比較用的數字", made["附錄.md"])
        self.assertEqual(made["診斷報告書.md"], REPORT)

    def test_can_be_read_next_time(self):
        """交出去的壓縮檔，下次讀得回來，而且不連網路就能重算出同樣的數字。只拿到附錄時，數字和計畫也都在。"""
        self.packed()
        last = previous.read(str(self.made))
        first = json.loads((self.base / "metrics.json").read_text(encoding="utf-8"))
        numbers = gates.settle(first, PLAN["把關確認"])  # 交出去的是確認過的數字
        self.assertEqual(numbers["沒有獨立驗證的 PR（%）"], 0)
        self.assertEqual((last["metrics"], last["plan"]["目標"], last["版本"]), (numbers, PLAN["目標"], pack.VERSION))
        with mock.patch.object(gh_api, "fetch", side_effect=AssertionError("不應該連網路")):
            again = measure.again(last["raw"])[0]
        self.assertEqual({k: v for k, v in json.loads(json.dumps(again)).items()}, first)
        with zipfile.ZipFile(self.made) as z:
            only = self.made.with_name("附錄2.md")
            only.write_bytes(z.read("附錄.md"))
        self.assertEqual((previous.read(str(only))["metrics"], previous.read(str(only))["plan"]["建議"]), (numbers, PLAN["建議"]))

    def test_every_item_is_there(self):
        """75 項（合作方式 16 項、自動檢查 59 項）都要列，一格都不能空，也不能寫同上。"""
        self.refused("75 項檢查少了：37", notes=appendix(grid(ROWS, skip=("37",))))
        self.refused("75 項檢查少了：L", notes=appendix(people=grid(LETTERS, skip=("L",))))
        self.refused("75 項檢查重複：5", notes=appendix(grid([*ROWS, "5"])))
        for bad in ("", "—", "同上", "略", "N/A"):
            self.refused("第 12 項有空格", notes=appendix(grid(ROWS, r12=f"| 12 | 名稱 | ci.yml | {bad} | 占比太小，先不改。 |")))
        self.refused("第 12 項有空格", notes=appendix(grid(ROWS, r12="| 12 | 名稱 | ci.yml | 先不改 |")))
        self.refused("第 52 項沒有說明為什麼不適用", notes=appendix(grid(ROWS, r52="| 52 | Docker 快取 | Dockerfile | 不適用 | 不適用 |")))
        self.assertIsNotNone(self.packed(notes=appendix(grid(ROWS, r52="| 52 | Docker 快取 | 檔案清單 | 專案裡沒有 Dockerfile。 | 不適用。 |")))[0])
        self.refused("附錄找不到「75 項檢查結果」", notes=appendix().replace("## 75 項檢查結果", "## 別的"))

    def test_numbers_have_a_source(self):
        """報告裡的數字，要在量到的資料、計畫或附錄裡找得到。目標讓等待時間少 34.4%，預期少 39.6%。"""
        wrong = REPORT.replace("跑完的時間是 6 分 21 秒", "跑完的時間是 7 分 21 秒")
        self.refused(f"第 {wrong[:wrong.index('7 分 21 秒')].count(chr(10)) + 1} 行「7 分 21 秒」", report=wrong)
        self.assertIsNotNone(self.packed(REPORT.replace("可以少四成", "可以少 34% 到 40%"))[0])
        mine = REPORT.replace("可以少四成", "可以少 25% 到 47%")
        self.refused("「25%」", report=mine)
        self.assertIsNotNone(self.packed(mine, notes=appendix() + "\n拿 21 次的紀錄重算，等待時間少 25% 到 47%。\n")[0])

    def test_number_in_the_wrong_place(self):
        """6 分 21 秒是等檢查的時間，寫成等合併的時間，要擋下來。"""
        wrong = REPORT.replace("沒有。", "審查的人平均 6 分 21 秒就回覆。")
        self.refused("「6 分 21 秒」：資料裡是「", report=wrong)
        self.assertIsNotNone(self.packed(wrong, notes=appendix() + "\n審查的人多久回覆：6 分 21 秒。\n")[0])

    def test_same_wrong_number_is_listed_once(self):
        made, said = self.packed(REPORT.replace("沒有。", "9 分 59 秒、9 分 59 秒。\n\n9 分 59 秒。"))
        self.assertIsNone(made)
        self.assertEqual(said.count("9 分 59 秒"), 1)

    def test_goal_table(self):
        """每個目標一列，現在的數字和目標要和 plan.json 一樣。3 分 50 秒是預期，不是目標。"""
        row = f"| {WAIT} | 6 分 21 秒 | 4 分 10 秒以下 |"
        for changed in (row.replace("4 分 10 秒", "3 分 50 秒"), row.replace("6 分 21 秒", "4 分 10 秒"), "等待時間要更短。"):
            self.refused(f"「下次的目標」裡「{WAIT}」", report=REPORT.replace(row, changed))
        self.assertIsNotNone(self.packed(REPORT.replace(row, "| 每次等檢查 | 381 秒 | 250 秒以內 |"))[0])  # 名稱和單位可以換好懂的

    def test_confidence(self):
        """每個問題都要寫把握高低和理由；把握低的，要列進「請挑戰這幾點」。"""
        self.refused("把握", report=REPORT.replace(f"- {SURE}。\n", ""))
        self.refused("2 個問題", report=REPORT.replace("## 建議：", "**問題 2：沒有人看**\n\n- 現象：等很久。\n\n## 建議："))
        low = REPORT.replace(SURE, "把握：**低**，只看了設定檔")
        guess = {**PLAN, "證據": [{**PLAN["證據"][0], "把握": "低", "根據": "只讀過設定檔"}]}
        self.refused("請挑戰這幾點", report=low, plan=guess)
        self.assertIsNotNone(self.packed(low.replace("## 風險", "## 請挑戰這幾點\n\n問題 1 的原因。\n\n## 風險"), plan=guess)[0])
        part = REPORT[REPORT.index("## 問題與原因"):REPORT.index("## 建議：")]
        self.assertIsNotNone(self.packed(REPORT.replace(part, ""))[0])  # 沒有找到問題時，不必有這一段

    def test_what_cannot_be_measured(self):
        """從開 PR 才開始量，要說清楚之前的量不到。不走 PR 的專案沒有這件事。"""
        silent = REPORT.replace(UNSEEN, "")
        self.refused("打開 PR 之前", report=silent)
        numbers = json.loads((self.base / "metrics.json").read_text(encoding="utf-8"))
        self.assertIsNotNone(self.packed(silent, files={"metrics.json": json.dumps({**numbers, "最花時間的一段": None}, ensure_ascii=False)})[0])

    def test_independent_check_is_always_reported(self):
        self.refused("獨立驗證", report=REPORT.replace(CONFIRMED, ""))
        self.refused("獨立驗證", report=REPORT.replace(CONFIRMED, "").replace("沒有。", "沒有獨立驗證。"))  # 要寫在現況基準
        self.assertIsNotNone(self.packed(REPORT.replace(CONFIRMED, f"{BARE}是 0%。"))[0])  # 用量測結果的名稱也可以

    def test_failure_reasons(self):
        """列出來的 14 次失敗，每一次都要分類，而且報告要寫出來。"""
        first, second = PLAN["失敗原因"]
        for expected, changed in {"14 次失敗": [first], "不認得的原因「運氣不好」": [{**first, "原因": "運氣不好"}, second], "「程式或測試寫錯」要有次數和怎麼看出來的": [{**first, "怎麼看出來的": ""}, second],
                                  "加起來是 0 次": []}.items():
            self.refused(expected, plan={**PLAN, "失敗原因": changed})
        self.refused("現況基準沒有寫到失敗的原因：疑似誤報", report=REPORT.replace("疑似誤報 7 次", "其他 7 次"))
        numbers = json.loads((self.base / "metrics.json").read_text(encoding="utf-8"))
        self.assertEqual(pack.check_plan({**PLAN, "失敗原因": []}, {**numbers, "要看原因的失敗（次）": 0}), [])

    def edited(self, **more):
        """量到的數字換掉幾個。"""
        return {"metrics.json": json.dumps({**json.loads((self.base / "metrics.json").read_text(encoding="utf-8")), **more}, ensure_ascii=False)}

    def test_rework_is_confirmed(self):
        """程式找到的返工只是候選：每一組都要打開看過、寫清楚怎麼看出來的。報告、附錄和下次比較用的，都是確認過的數字：20 個裡 1 個，5%。"""
        found = self.edited(**{"合併滿 7 天的 PR（個）": 20, "返工的候選": [[2, 30, 24], [5, "abc1234", 24]], "返工的候選（個）": 2, "返工的 PR（%）": 10})
        no, yes = {"原本": 2, "後來": 30, "是返工": "不是", "怎麼看出來的": "修的是更早的錯"}, {"原本": 5, "後來": "abc1234", "是返工": "是", "怎麼看出來的": "說明寫了修 #5"}
        for sure in ([], [yes], [yes, {**no, "是返工": "可能"}], [yes, {**no, "怎麼看出來的": ""}]):
            self.refused("#2 → #30", files=found, plan={**PLAN, "返工確認": sure})
        both = {**PLAN, "返工確認": [no, yes]}
        made, said = self.packed(files=found, plan=both)
        self.assertIsNotNone(made, said)
        self.assertEqual((json.loads(made["原始資料/metrics.json"])["返工的 PR（%）"], json.loads((self.made.parent / "metrics.json").read_text(encoding="utf-8"))["返工的 PR（%）"]), (5, 10))
        self.assertIn('"返工的 PR（%）": 5', made["附錄.md"])
        self.refused("確認過的是 5%", files=found, plan=both, report=REPORT.replace("沒有。", "合併之後又要修一次的 PR 占 10%。"))
        self.assertIsNotNone(self.packed(files=found, plan=both, report=REPORT.replace("沒有。", "合併之後又要修一次的 PR 占 5%。"))[0])
        self.assertIsNotNone(self.packed(files=found, plan=both, report=REPORT.replace("沒有。", "看起來又要修一次的 PR 占 10%，團隊打開看過之後，真的又要修的占 5%。"), notes=appendix() + "\n可能又要修一次的有 2 個，占 10%。\n")[0])

    def test_gates_are_confirmed(self):
        """綠燈的檢查要打開設定檔看過、寫清楚怎麼看出來的，才能打包。都只看格式的話，21 個全部沒有獨立驗證，報告不能寫都確認過。"""
        real = PLAN["把關確認"][0]
        for sure in ([], [{**real, "是什麼": "應該是測試"}], [{**real, "怎麼看出來的": ""}], [{**real, "是什麼": "只看格式"}]):
            self.refused("build（21 個 PR 靠它", plan={**PLAN, "把關確認": sure})
        form = {**PLAN, "把關確認": [{**real, "檢查": name, "是什麼": "只看格式"} for name in ("test", "build", "mac", "lint")]}
        self.refused("21 個裡 21 個沒有，100%", plan=form)
        made, said = self.packed(REPORT.replace(CONFIRMED, "獨立驗證（合併之前，有作者以外的人或程式確認過）：有改程式的 PR 有 21 個，其中 21 個（100%）沒有。"), plan=form)
        self.assertIsNotNone(made, said)
        self.assertEqual(json.loads(made["原始資料/metrics.json"])["沒有獨立驗證的 PR（%）"], 100)

    def test_facts_that_change_the_meaning(self):
        """量到這些事，現況基準就要說，不然讀的人會看錯數字。沒有這些事的時候，不必寫。"""
        for expected, gone in {"7 個關掉、沒有合併": FATE, "第一個失敗": QUICK}.items():
            self.refused(expected, report=REPORT.replace(gone, ""))
            self.refused(expected, report=REPORT.replace(gone, "").replace("沒有。", gone))  # 要寫在現況基準
        self.assertIsNotNone(self.packed(REPORT.replace(FATE, "").replace(QUICK, ""), files=self.edited(**{"關掉、沒有合併的 PR（個）": 0, "看到第一個失敗中位數（秒）": None}))[0])
        many = self.edited(**{"還沒合併的 PR（個）": 1234})
        self.refused("1,234 個還沒合併", files=many)
        self.assertIsNotNone(self.packed(REPORT.replace(FATE, f"{FATE}還沒合併的有 1,234 個。"), files=many)[0])

    def test_settings_changed(self):
        """檢查的設定改過：現況基準要先說哪一天改了什麼。"""
        changed = self.edited(檢查的設定改過={"改過設定的 PR": [[48, "2026-03-15"], ["abc1234", "2026-03-20"]], "中途才有的檢查": {"前端": "2026-03-20"}, "後來沒有的檢查": {}})
        for part in ("#48（2026-03-15）", "「前端」從 2026-03-20 才開始執行"):
            self.refused(part, files=changed)
        self.assertIsNotNone(self.packed(REPORT.replace(FATE, f"{FATE}團隊在 3 月 20 日改過自動檢查的設定，所以等待的時間混合了兩種情況。"), files=changed)[0])

    def test_changed_after_approval(self):
        """核准之後又改了內容、沒有人再看過就合併：在獨立驗證那一段要說。"""
        found = self.edited(**{"有人核准過的 PR（個）": 24, "核准後又改的 PR（%）": 20.8})
        self.refused("核准之後又改了內容", files=found)
        self.assertIsNotNone(self.packed(REPORT.replace(CONFIRMED, f"{CONFIRMED}有人核准過的 PR 有 24 個，其中 20.8% 在核准之後又改了內容。"), files=found)[0])
        self.assertIsNotNone(self.packed(files=self.edited(**{"有人核准過的 PR（個）": 24, "核准後又改的 PR（%）": 0}))[0])

    def test_what_becomes_the_slowest(self):
        """要縮短等檢查的時間，就要說做完之後最慢的會變成哪一項。只改快 test (3.12) 最多降到 315 秒，預期卻寫 230 秒，要提醒。"""
        gone = REPORT.replace(NEXT, "")
        self.refused("「test (3.11)」", report=gone)
        self.refused("最多降到 5 分 15 秒，比預期的 3 分 50 秒還久", report=gone)
        self.assertIsNotNone(self.packed(gone, files=self.edited(接下來最慢的工作=None))[0])
        self.assertIsNotNone(self.packed(gone.replace("少等四成。", "少等四成。最慢的會變成 test。"), files=self.edited(接下來最慢的工作="test（24 種組合）"))[0])
        slower = {**PLAN["目標"][0], "指標": "開出到合併中位數（分）", "原本": 54.8, "預期": 40, "目標": "<= 45", "不能變差": ["等待時間中位數（秒）"]}  # 不是在縮短等檢查的時間
        other = gone.replace(f"| {WAIT} | 6 分 21 秒 | 4 分 10 秒以下 |", f"| {named('開出到合併中位數')} | 54 分 48 秒 | 45 分鐘以下 |").replace(GUARD, f"{GUARD}「{WAIT}」也不能變長。")
        self.assertIsNotNone(self.packed(other, plan={**PLAN, "目標": [slower]}, notes=appendix() + "\n作者推送之後等四成。\n")[0], self.packed(other, plan={**PLAN, "目標": [slower]})[1])

    def test_text_to_start_with(self):
        """每一項新的建議，附錄都要有一段貼上就能開工的文字：說清楚哪個專案、改哪裡、不要做什麼、怎麼確認。"""
        self.refused("少了「開工用的文字」", notes=appendix(start=""))
        self.refused("「開工用的文字」少了：建議 1", notes=appendix(start=START.replace("### 建議 1：", "### 第一項：")))
        for lost in ("acme/multi", ".github/workflows/ci.yml", "不要做什麼"):
            self.refused(f"「開工用的文字」的建議 1 沒有寫到：{lost}", notes=appendix(start=START.replace(lost, "這裡")))
        two = {**PLAN, "建議": [*PLAN["建議"], {"編號": "2", "做什麼": "刪掉重複的檢查", "看哪裡": [], "預計做完": "2026-04-10"}]}
        self.refused("「開工用的文字」少了：建議 2", plan=two)

    def test_numbers_in_text_to_start_with(self):
        """開工用的文字只是抄報告的數字，不能當成出處。動手的人照著做，所以裡面的數字也要查得到。"""
        slow = START.replace("作者每次推送都要多等。", "作者每次推送都要多等 77 分鐘。")
        self.refused("「開工用的文字」裡有 1 個數字查不到出處", notes=appendix(start=slow))
        self.refused("報告裡有 1 個數字查不到出處", report=REPORT.replace("作者每次推送都少等四成。", "作者每次推送都要多等 77 分鐘。"), notes=appendix(start=slow))
        made, said = self.packed(notes=appendix(start=slow) + "\n- 測試只有一份的時候，作者要多等 77 分鐘，自己量的。\n")
        self.assertIsNotNone(made, said)

    def test_ask_another_ai(self):
        """附錄自動加上一段文字，讓使用者貼給另一個 AI 挑錯。自己寫好的（例如別的語言）就不再加。"""
        made = self.packed()[0]["附錄.md"]
        self.assertEqual(made.count("\n## 請另一個 AI 挑錯\n"), 1)
        for word in ("acme/multi", "先假設", "證據不夠"):
            self.assertIn(word, made.split("## 請另一個 AI 挑錯")[1].split("\n## 原始資料")[0])
        own = self.packed(notes=appendix() + "\n<!-- 挑錯 -->\n## Ask another AI to challenge this\n\n...\n")[0]["附錄.md"]
        self.assertNotIn("## 請另一個 AI 挑錯", own)

    def test_order(self):
        self.refused("少了「現況基準」", report=REPORT.replace("## 現況基準", "## 其他"))
        self.refused("少了「建議」", report=REPORT.replace("## 建議：改什麼、怎麼改", "## 不建議做的"))
        self.refused("順序", report=REPORT.replace("## 摘要", "## 暫").replace("## 現況基準", "## 摘要").replace("## 暫", "## 現況基準"))
        self.refused("第一段要是「摘要」", report=REPORT.replace("## 摘要", "## 前言\n\n很長。\n\n## 摘要"))
        self.refused("第一份基準", report=REPORT.replace(FIRST, ""))
        self.refused("版本", report=REPORT.replace(f"版本：{pack.VERSION}。", ""))
        self.refused("人名", report=REPORT.replace("人名和帳號", "資料"))

    def test_improvement_comes_first(self):
        """有上一次的診斷時，改善分析一定是第一段，而且每個上次的目標都要提到。"""
        r = by_hand()
        old = {"metrics.json": {**NUMBERS, "repo": "acme/multi", "to": "2026-02-01T00:00+00:00", "版本": "2"}, "plan.json": {**PLAN, "目標": [{**PLAN["目標"][0], "原本": 600}]}}
        kept = {}

        def work(out):
            run(measure, r, "--out", out, "--tz", "+00:00")
            kept.update({p.name: p.read_text(encoding="utf-8") for p in Path(out).iterdir() if p.is_file()})

        asked(r, old, "--live", "1=2026-02-08", then=[work])
        alone = REPORT.replace(FIRST, "")
        row = f"| {WAIT} | 10 分 0 秒 → 6 分 21 秒 | 少 36% | 沒達到 |"  # 381 ÷ 600 = 63.5%
        for word in ("推送", "自動檢查", "中位數"):  # 改善分析解釋過了，後面不必再解釋
            alone = alone.replace(f"{word}（{plain.TERMS[word]}）", word)
        better = alone.replace("## 摘要", f"## 改善分析\n\n版本不同，但不影響下面的數字。{TOLD}\n\n{row}\n\n## 摘要")
        made, said = self.packed(better, files=kept)
        self.assertIsNotNone(made, said)
        self.assertIn("原始資料/compare.md", made)
        self.refused("第一段要是「改善分析」", report=alone, files=kept)
        self.refused("第一段要是「改善分析」", report=alone.replace("## 現況基準", f"## 改善分析\n\n版本不同。\n\n{row}\n\n## 現況基準"), files=kept)
        self.refused(f"沒有提到上次的目標：{WAIT}", report=better.replace(f"| {WAIT} | 10", "| 變快 | 10"), files=kept)
        for changed in (row.replace("沒達到", "達到"), row.replace("沒達到", "還看不出來"), row.replace("10 分 0 秒", "6 分 21 秒"), row.replace("→ 6 分 21 秒", "→ 4 分 10 秒")):
            self.refused(f"「改善分析」的「{WAIT}」和 compare.md 不一樣", report=better.replace(row, changed), files=kept)
        self.assertIsNotNone(self.packed(better.replace(row, row.replace("沒達到", "4 分 10 秒以內：**沒有達到**")), files=kept)[0])
        self.refused("版本不同", report=better.replace("版本不同，但", "都"), files=kept)

    def test_private_things(self):
        for expected, text in {"電子郵件": "請洽 someone@corp.example.com", "密鑰": "用 ghp_" + "a1B2" * 9, "技能": "由 flow-diagnostic 產生"}.items():
            self.refused(expected, report=REPORT + text)
            self.refused(expected, notes=appendix() + text)
        fine = "uses: actions/checkout@v4.1.0，git@github.com:acme/multi.git，pnpm@9.1.0"
        self.assertIsNotNone(self.packed(notes=appendix() + fine)[0])

    def test_mail_in_raw_data_is_removed(self):
        """PR 標題裡如果有電子郵件，打包時換掉，不必人工處理。"""
        raw = (self.base / "github.json").read_text(encoding="utf-8").replace('"title": "改"', '"title": "通知 boss@corp.example.com"', 1)
        made, _ = self.packed(files={"github.json": raw})
        self.assertNotIn("boss@corp", made["原始資料/github.json"])
        self.assertEqual(json.loads(made["原始資料/github.json"])["kind"], "原始資料")

    def test_next_date(self):
        """最近 30 天合併 16 個 PR：20 個要 37.5 天，算 38 天。4 月 10 日做完，5 月 18 日以後可以再診斷。"""
        self.refused("2026-05-18", report=REPORT.replace("2026-05-18", "2026-05-01"))
        self.refused("建議下次診斷", report=REPORT.replace("建議下次診斷：2026-05-18 以後", "之後再說"))
        for written in ("2026 年 5 月 18 日以後", "5 月 18 日以後", "2026/5/18 以後"):
            self.assertIsNotNone(self.packed(REPORT.replace("2026-05-18 以後", written))[0], written)
        self.refused("預計做完", plan={**PLAN, "建議": [{"編號": "1", "做什麼": "x"}]})

    def test_next_date_of_things_measured_by_hand(self):
        """自己數、又不是每個 PR 都有的事：每天 0.5 筆，20 筆要 40 天，4 月 10 日做完就是 5 月 20 日。在電腦上量的時間，做完那天就能量。"""
        handled = {"指標": "失敗後有人處理（%）", "數值": 50, "看了幾筆": 20, "怎麼量": "看最近 20 次失敗後來有沒有修", "每天幾筆": 0.5, "哪天量的": "2026-03-31"}
        local = {"指標": "本機跑完全部測試比改善前少（%）", "數值": 0, "看了幾筆": 5, "怎麼量": "改善前是 abc1234，和那時候的版本輪流各跑 5 次", "哪天量的": "2026-03-31"}
        goal = {"預期": 30, "靠哪幾項": ["1"], "需要": 20, "不能變差": ["等待時間中位數（秒）"]}
        rare, quick = {**goal, "指標": handled["指標"], "原本": 50, "目標": ">= 90"}, {**goal, "指標": local["指標"], "原本": 0, "預期": 60, "目標": ">= 50", "需要": 5}
        both = {**PLAN, "目標": [*PLAN["目標"], rare, quick], "自己量的": [handled, local]}
        report = aims(REPORT, "| 失敗後有人處理 | 50% | 90% 以上 |", "| 本機測試比改善前少 | 0% | 50% 以上 |")
        self.refused("2026-05-20", report=report, plan=both)
        self.assertIsNotNone(self.packed(report.replace("2026-05-18", "2026-05-20"), plan=both)[0])
        self.refused("2026-04-10 以後", plan={**PLAN, "目標": [quick], "自己量的": [local]}, report=report.replace("（4 月 10 日前做完的話）", ""))
        self.refused("每天幾筆", plan={**both, "自己量的": [{**handled, "每天幾筆": "很少"}, local]})

    def test_which_way_is_worse(self):
        """自己數的列進「不能變差」，要說變大是好事還是壞事，不然測試變多會被當成變差。"""
        tests = {"指標": "後端的測試（個）", "數值": 1000, "看了幾筆": 1, "怎麼量": "看測試報告的總數", "哪天量的": "2026-03-31"}
        plan = lambda **more: {**PLAN, "目標": [{**PLAN["目標"][0], "不能變差": [tests["指標"]]}], "自己量的": [{**tests, **more}]}
        report = REPORT.replace("不能變差", "後端的測試（個）不能變差，不能變差", 1)
        self.refused("越高越好", plan=plan(), report=report)
        for up in (True, False):
            self.assertNotIn("越高越好", self.packed(report, plan=plan(越高越好=up))[1])

    def test_goal_needs_enough_data(self):
        """不到 20 筆的只能參考，不能訂目標。自己數的要是全部都看過了，就可以。"""
        few = {"指標": "開工前寫清楚的 PR（%）", "數值": 40, "看了幾筆": 10, "怎麼量": "平均抽 10 個合併的 PR，看說明", "哪天量的": "2026-03-31"}
        goal = {"指標": few["指標"], "原本": 40, "預期": 95, "目標": ">= 90", "靠哪幾項": ["1"], "需要": 20, "不能變差": ["等待時間中位數（秒）"]}
        plan, report = lambda **more: {**PLAN, "目標": [*PLAN["目標"], goal], "自己量的": [{**few, **more}]}, aims(REPORT, "| 開工前寫清楚 | 40% | 90% 以上 |")
        self.refused("只看了 10 筆", report=report, plan=plan())
        self.assertIsNotNone(self.packed(report, plan=plan(怎麼量="這段時間全部 10 個 PR 都看過"))[0])
        self.assertIsNotNone(self.packed(report, plan=plan(看了幾筆=20))[0])
        numbers = json.loads((self.base / "metrics.json").read_text(encoding="utf-8"))
        self.refused("只看了 12 筆", files={"metrics.json": json.dumps({**numbers, "通過的檢查（次）": 12}, ensure_ascii=False)})
        kept = {**PLAN["目標"][0], "原本": 600}  # 上次就做完、沿用到這次的，原本的數字是上次量的
        self.assertIsNotNone(self.packed(plan={**PLAN, "建議": [{**PLAN["建議"][0], "做完": "2026-03-01T00:00+00:00"}], "目標": [kept]}, report=REPORT.replace("2026-05-18", "2026-05-08"), files={"metrics.json": json.dumps({**numbers, "通過的檢查（次）": 12}, ensure_ascii=False)})[0])

    def test_wide_numbers(self):
        """換一批 PR 就會差兩倍以上的數字：要一起寫出範圍，不能當發現，目標也要在範圍之外。"""
        numbers = json.loads((self.base / "metrics.json").read_text(encoding="utf-8"))
        numbers["起伏"]["等待時間中位數（秒）"] = [200, 900]
        files = {"metrics.json": json.dumps(numbers, ensure_ascii=False)}
        self.refused("現況基準的「" + WAIT + "」要一起寫出範圍", files=files)
        self.refused("不要當成最有感的發現", files=files)
        self.refused("目標要在範圍之外", files=files)
        report = REPORT.replace("跑完的時間是 6 分 21 秒，看的是", "跑完的時間是 6 分 21 秒，看的是").replace("跑完的時間是 6 分 21 秒。\n2.", "跑完，最近 21 次都一樣。\n2.").replace("4 分 10 秒以下", "3 分 0 秒以下").replace(UNSEEN, "等自動檢查跑完的時間是 6 分 21 秒（可能在 3 分 20 秒到 15 分 0 秒之間）。" + UNSEEN)
        plan = {**PLAN, "目標": [{**PLAN["目標"][0], "預期": 170, "目標": "<= 180"}]}
        made, said = self.packed(report, plan=plan, files=files)
        self.assertIsNotNone(made, said)

    def test_plan(self):
        goal = PLAN["目標"][0]
        for expected, changed in {"原本": {**goal, "原本": 500}, "靠哪幾項": {**goal, "靠哪幾項": ["9"]}, "目標要寫成": {**goal, "目標": "快一點"}, "沒有量到": {**goal, "指標": "合併佇列中位數（分）"},
                                  "不知道怎麼量": {**goal, "指標": "沒聽過的（%）"}, "預期": {k: v for k, v in goal.items() if k != "預期"}}.items():
            self.refused(expected, plan={**PLAN, "目標": [changed]})
        rare = {**goal, "指標": "疑似偶發失敗（%）", "原本": 9.1, "預期": 2, "目標": "<= 3", "需要": 20}
        self.refused("至少要 33", plan={**PLAN, "目標": [rare]})  # 300 ÷ 9.1
        going = {**PLAN, "建議": [{**PLAN["建議"][0], "做完": "2026-03-01T00:00+00:00"}], "目標": [{**rare, "原本": 15, "需要": 20}]}
        numbers = json.loads((self.base / "metrics.json").read_text(encoding="utf-8"))
        self.assertEqual(pack.check_plan(going, numbers), [])  # 沿用上次的目標：要累積幾次，照當初的 15% 算，不是這次的 9.1%
        self.refused("改用「疑似偶發失敗（%）」", plan={**PLAN, "目標": [{**goal, "指標": "疑似偶發失敗（次）", "原本": 7, "預期": 0, "目標": "<= 0"}]})
        self.refused("看了幾筆", plan={**PLAN, "自己量的": [{"指標": "x（%）", "數值": 3}]})
        for date in (None, "上週", "2026-13-01"):
            self.refused("哪天量的", plan={**PLAN, "自己量的": [{**PLAN["自己量的"][0], "哪天量的": date}]})
        self.refused("plan.json", files={"plan.json": "{壞掉"})

    def test_what_must_not_get_worse(self):
        """每個目標都要寫：達到的同時，哪個數字不能變差。名稱要量得到，報告的「下次的目標」也要說。"""
        goal = PLAN["目標"][0]
        for expected, guard in {"少了：不能變差": None, "「不能變差」寫了不知道怎麼量的：品質": ["品質"], "「不能變差」要寫別的數字": [goal["指標"]]}.items():
            self.refused(expected, plan={**PLAN, "目標": [{**goal, "不能變差": guard}]})
        self.refused(f"「下次的目標」沒有寫到不能變差的：{BARE}", report=REPORT.replace(GUARD, ""))
        self.assertIsNotNone(self.packed(plan={**PLAN, "目標": [{**goal, "不能變差": ["說明有寫驗證方式的 PR（%）"]}]}, report=REPORT.replace(f"「{BARE}」不能變高", "「說明有寫驗證方式的 PR」不能變少"))[0])

    def test_fewer_checks_are_explained(self):
        for expected, said in {"「變少的檢查」有不認得的原因": {"e2e": "不需要了"}, "「變少的檢查」要寫成": ["e2e"]}.items():
            self.refused(expected, plan={**PLAN, "變少的檢查": said})
        self.assertIsNotNone(self.packed(plan={**PLAN, "變少的檢查": {"e2e": "刪掉了"}})[0])

    def test_improvement_is_not_overstated(self):
        """改善分析不能只報好消息：檢查少跑了、別的數字變差了、改善之前就已經在變好，都要寫出來。"""
        last = {"版本": pack.VERSION, "plan": {"目標": [{"指標": "等待時間中位數（秒）"}]}}
        row = lambda result: f"\n## 目標達到了沒有\n\n| 指標 | 上次 | 這次 | 變化 | 預期 | 目標 | 結果 | 看了多少資料 |\n|---|---|---|---|---|---|---|---|\n| {WAIT} | 10 分 0 秒 | 6 分 21 秒 | -36% | 6 分 0 秒 | 7 分 0 秒以下 | {result} | 30 個 PR |\n"
        less = "\n## 比上次少跑的檢查\n\n| 檢查 | 上次 | 這次 | 現在還在哪裡跑 | 為什麼變少 |\n|---|---|---|---|---|\n| e2e | 每次推送都跑 | 沒有跑 | 主線 | {} |\n"
        again = "\n## 檢查的設定又改過\n\n上次的改善做完之後，又有 1 個改動改過檢查的設定：#950（2026-03-11）。\n"
        early = f"\n## 改善之前就已經在變好的\n\n- {WAIT}：上次的前半段是 10 分 0 秒，後半段已經是 6 分 30 秒。\n"
        good, wrong = f"| {WAIT} | 10 分 0 秒 | 6 分 21 秒 | {{}} |", lambda text, compared: "\n".join(pack.check_improvement(text, last, compared))
        self.assertEqual(wrong(good.format("達到"), row("達到")), "")
        for text, compared, expected in (
                (good.format("達到"), row("**要先查原因**（e2e 變少了）") + less.format("**還沒寫**"), "再跑一次 compare.py"),
                (good.format("達到"), row("達到（e2e：刪掉了）") + less.format("刪掉了：沒有檢查會抓"), "沒有提到少跑的檢查：e2e"),
                (good.format("達到"), row("**不算達到**（沒有獨立驗證的 PR 從 0% 變成 50%）"), "結果 不算達到"),
                (good.format("達到"), row("達到") + again, "又有別的改動改過檢查的設定"),
                (good.format("達到"), row("達到") + early, f"「{WAIT}」在改善之前就已經在變好，報告沒有說")):
            self.assertIn(expected, wrong(text, compared))
        self.assertEqual(wrong(good.format("達到，因為 e2e 刪掉了"), row("達到（e2e：刪掉了）") + less.format("刪掉了：沒有檢查會抓")), "")
        self.assertEqual(wrong(good.format("達到") + "\n\n團隊在 3 月 11 日又改了檢查的設定。", row("達到") + again), "")
        self.assertEqual(wrong(good.format("不算達到，因為沒有人審的 PR 變多"), row("**不算達到**（沒有獨立驗證的 PR 從 0% 變成 50%）")), "")
        self.assertEqual(wrong(good.format("達到") + f"\n\n{WAIT}在做完改善之前，就已經從 10 分鐘降到 6 分 30 秒。", row("達到") + early), "")

    def test_everyone_can_read_it(self):
        """寫法的規則在 test_plain.py；這裡只確認打包的時候真的有檢查，附錄的 75 項也一樣。"""
        self.refused("第 " + str(REPORT[:REPORT.index("沒有。\n\n## 下次")].count("\n") + 1) + " 行「它」", report=REPORT.replace("沒有。", "因為它很慢。"))
        self.refused("- **主線**：", report=REPORT.replace("沒有。", "主線的檢查失敗了。"))
        self.refused("建議 1 少了：怎麼復原", report=REPORT.replace("- **怎麼復原**：負責人把設定改回一份。\n", ""))
        two = {**PLAN, "建議": [*PLAN["建議"], {"編號": "2", "做什麼": "刪掉重複的檢查", "預計做完": "2026-04-10"}]}
        self.refused("plan.json 有 2 項建議，報告只說明了 1 項", plan=two)
        for bad in ("沒有", "因為它太慢了。"):
            self.refused("第 12 項", notes=appendix(grid(ROWS, r12=f"| 12 | 名稱 | ci.yml | {bad} | 之後再看。 |")))

    def test_carried_over(self):
        """上次就做完、沿用到這次的建議，寫在改善分析，不必再說明一次。"""
        old, new = {"編號": "1", "做完": "2026-03-01"}, {"編號": "2"}
        self.assertEqual(pack.fresh({"建議": [old, new]}, last={"版本": "5.0"}), [new])
        self.assertEqual(pack.fresh({"建議": [old, new]}, last=None), [old, new])  # 沒有上一次：做完了也是這次提的

    def test_too_long(self):
        self.refused("太長", report=REPORT.replace("沒有。", "這一段很長。" * 1000))
        self.assertIsNotNone(self.packed(REPORT.replace("沒有。", "這一段很長。" * 400))[0])  # 2,000 字上下

    def test_missing_files(self):
        self.refused("plan.json", drop=("plan.json",))
        self.refused("附錄.md", drop=("附錄.md",))

    def test_other_language(self):
        """報告跟著專案的語言。不是繁體中文時，在標題前面用註解標明是哪一段。"""
        report = f"""# multi diagnosis

<!-- 版本 -->Version: {pack.VERSION}

<!-- 第一份基準 -->This is the first baseline.

<!-- 摘要 -->
## Summary

Waiting can be 40% shorter.

<!-- 現況基準 -->
## Where we are

6m 21s. <!-- 量不到的時間 -->Time spent before opening a PR is not recorded.

<!-- 獨立驗證 -->All 21 code PRs passed a check before merging.

<!-- 問題 -->
## Problems

**The tests run as one group.** <!-- 把握 -->Confidence: high, measured 21 times.

<!-- 建議 -->
## What to change

Split the tests. The slowest check will then be test (3.11).

<!-- 下次的目標 -->
## Goals

From 6m 21s to under 4m 10s.

<!-- 建議下次診斷 -->Next diagnosis: on or after 2026-05-18.

<!-- 人名 -->The raw data contains names. Handle with care.
"""
        notes = appendix().replace("## 75 項檢查結果", "<!-- 檢查結果 -->\n## All 75 checks")
        made, said = self.packed(report, notes)
        self.assertIsNotNone(made, said)
        for expected, gone in {"少了「現況基準」": "<!-- 現況基準 -->", "打開 PR 之前": "<!-- 量不到的時間 -->", "獨立驗證": "<!-- 獨立驗證 -->", "把握": "<!-- 把握 -->"}.items():
            self.refused(expected, report=report.replace(gone, ""), notes=notes)
        self.refused("「8m 21s」", report=report.replace("6m 21s. ", "8m 21s. "), notes=notes)  # 英文的單位也看得懂
        korean = report.replace("6m 21s. ", "8분 21초. ").replace("From 6m 21s to under 4m 10s.", "6분 21초 → 4분 10초")  # 看不懂的單位就不查
        made, said = self.packed(korean, notes)
        self.assertIsNotNone(made, said)
        self.assertIn("沒有核對數字講的是不是同一件事", said)
        self.assertNotIn("沒有核對數字講的是不是同一件事", self.packed()[1])


if __name__ == "__main__":
    unittest.main()
