"""版本：不分大小版。不管差幾版，都要知道哪些數字不能直接比。"""
import unittest

import helper  # noqa: F401
import version


class Changed(unittest.TestCase):
    def test_any_version_can_change_numbers(self):
        self.assertIn("PR 檢查失敗（%）", version.changed("7.0", "7.1"))
        self.assertIn("PR 檢查失敗（%）", version.changed("6.1", "7.1"))
        self.assertEqual(version.changed("7.1", "7.1"), {})
        self.assertNotIn("PR 檢查失敗（%）", version.changed("6.1", "7.0"))

    def test_next_version(self):
        """已經改好、還沒發布的算法，發布之後就要重算或警告。"""
        self.assertEqual(set(version.changed("7.1", "7.2")), {"PR 檢查失敗（%）", "主線檢查失敗（%）", "排程檢查失敗（%）", "合併到上線中位數（小時）"})

    def test_order(self):
        """整數的新版比有小數點的舊版新，10 比 9 新；7.10 也照樣比 7.9 新。"""
        self.assertLess(version.order("7.3"), version.order("8"))
        self.assertLess(version.order("9"), version.order("10"))
        self.assertEqual(version.changed("7.10", "7.9"), {})
        self.assertIn("返工的 PR（%）", version.changed("4", "7.10"))
        self.assertIn("合併到上線中位數（小時）", version.changed("7.1", "8"))

    def test_no_big_or_small(self):
        """每一版都一樣看待，不再有判斷大版的程式。"""
        self.assertFalse(hasattr(version, "major"))


if __name__ == "__main__":
    unittest.main()
