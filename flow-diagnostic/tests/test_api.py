"""讀 GitHub 的那一層：哪些錯誤要重試、哪些要馬上停、讀不到時怎麼說。"""
import io
import json
import os
import subprocess
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from helper import gh_api

GONE = "gh: Not Found (HTTP 404)"
USED_UP = "gh: API rate limit exceeded for user ID 1. (HTTP 403)"
TOO_FAST = "gh: You have exceeded a secondary rate limit. Please wait a few minutes before you try again. (HTTP 403)"
PLAN = "gh: Upgrade to GitHub Pro or make this repository public to enable this feature. (HTTP 403)"


class Fetch(unittest.TestCase):
    def fetch(self, *answers):
        """假裝 gh 依序這樣回答（字典是成功，文字是錯誤），回傳（結果或錯誤, 叫了幾次, 總共等幾秒）。"""
        done = [subprocess.CompletedProcess([], 0, json.dumps(a), "") if isinstance(a, dict) else subprocess.CompletedProcess([], 1, "", a) for a in answers]
        with mock.patch.object(gh_api, "GH", "gh"), mock.patch("subprocess.run", side_effect=done) as run, mock.patch("time.sleep") as sleep:
            try:
                out = gh_api.fetch("repos/a/b")
            except gh_api.ApiError as e:
                out = e
        return out, run.call_count, sum(c.args[0] for c in sleep.call_args_list)

    def test_temporary_error_is_retried(self):
        self.assertEqual(self.fetch("gh: Bad Gateway (HTTP 502)", "error connecting to api.github.com", {"ok": 1}), ({"ok": 1}, 3, 7))

    def test_permanent_errors_stop_at_once(self):
        for text, why in ((GONE, "不存在，或沒有權限看"), ("gh: Git Repository is empty. (HTTP 409)", "repo 還是空的"), ("gh: Resource not accessible (HTTP 403)", "沒有權限"), (PLAN, "這個方案沒有這個功能"), (USED_UP, "GitHub 這個小時的查詢次數用完了")):
            error, calls, _ = self.fetch(text)
            self.assertEqual((calls, error.why()), (1, why))

    def test_too_fast_waits_longer(self):
        out, calls, waited = self.fetch(*[TOO_FAST] * 4, {"ok": 1})
        self.assertEqual((out, calls), ({"ok": 1}, 5))
        self.assertGreaterEqual(waited, 60)

    def test_without_gh(self):
        """沒有 gh 時用權杖直接讀；公司自己架的 GitHub 看 GITHUB_API_URL。"""
        answer = mock.MagicMock()
        answer.__enter__.return_value = io.BytesIO(b'{"ok": 1}')
        with mock.patch.object(gh_api, "GH", None), mock.patch.object(urllib.request, "urlopen", return_value=answer) as get, \
                mock.patch.dict(os.environ, {"GITHUB_TOKEN": "t0", "GITHUB_API_URL": "https://git.example.test/api/v3/"}):
            self.assertEqual(gh_api.fetch("repos/a/b"), {"ok": 1})
        asked = get.call_args.args[0]
        self.assertEqual((asked.full_url, asked.get_header("Authorization")), ("https://git.example.test/api/v3/repos/a/b", "Bearer t0"))


class Gaps(unittest.TestCase):
    def read(self, text):
        gaps = gh_api.Gaps()

        def load():
            raise gh_api.ApiError("repos/a/b/x", text)
        return gaps.read("東西", "影響", "補法", load, "代替"), gaps

    def test_no_permission_is_noted_and_goes_on(self):
        value, gaps = self.read("gh: Resource not accessible (HTTP 403)")
        self.assertEqual((value, gaps.rows), ("代替", {"東西": ("沒有權限", "影響", "補法")}))

    def test_not_in_plan_is_not_a_gap(self):
        value, gaps = self.read(PLAN)
        self.assertEqual((value, gaps.rows), ("代替", {}))

    def test_stop_when_everything_else_would_fail_too(self):
        """次數用完、沒登入、連不上：後面的也都會失敗，要停下來講清楚，不能當成「沒有資料」繼續。"""
        for text in (USED_UP, "gh: Bad credentials (HTTP 401)", "error connecting to api.github.com"):
            with self.assertRaises(gh_api.ApiError):
                self.read(text)

    def test_times_in_queries(self):
        """GitHub 看標準時間。換算只寫在一個地方，其他程式不能自己把時間排成網址要的格式。"""
        self.assertEqual(gh_api.stamp(gh_api.when("2026-03-01T09:00+08:00")), "2026-03-01T01:00:00Z")
        scripts = Path(gh_api.__file__).parent
        self.assertEqual([p.name for p in scripts.glob("*.py") if "%SZ" in p.read_text(encoding="utf-8")], ["gh_api.py"])


if __name__ == "__main__":
    unittest.main()
