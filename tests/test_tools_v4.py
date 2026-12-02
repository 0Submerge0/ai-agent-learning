"""tools_v4：覆盖前备份。

注：确认闸门在 run_tool 里，不在 write_file 里，
所以这里直接调 write_file 验证落盘行为。

跑法：uv run python -m unittest tests.test_tools_v4 -v
"""

import unittest
from pathlib import Path

from agent.tools_v4 import search_files, write_file
from tests import temp_dir


class TestBackup(unittest.TestCase):
    def setUp(self):
        self.dir = temp_dir("tools_v4")

    def test_backup_created(self):
        f = self.dir / "a.txt"
        f.write_text("old", encoding="utf-8")

        write_file(str(f), "new", overwrite=True)

        self.assertEqual(f.read_text(encoding="utf-8"), "new")
        self.assertEqual((self.dir / "a.txt.bak").read_text(encoding="utf-8"), "old")

    def test_second_overwrite_keeps_old_bak(self):
        f = self.dir / "b.txt"
        f.write_text("v1", encoding="utf-8")

        write_file(str(f), "v2", overwrite=True)
        write_file(str(f), "v3", overwrite=True)

        self.assertEqual((self.dir / "b.txt.bak").read_text(encoding="utf-8"), "v1")
        self.assertEqual(len(list(self.dir.glob("b.txt.bak.*"))), 1)

    def test_no_backup_when_new_file(self):
        f = self.dir / "c.txt"
        write_file(str(f), "hello")
        self.assertFalse((self.dir / "c.txt.bak").exists())


class TestSearch(unittest.TestCase):
    def test_path_is_required(self):
        """不传 path 就拒绝：默认整盘 rglob 会把一轮拖死。"""
        with self.assertRaises(ValueError):
            search_files("*.txt")

    def test_search_stays_under_path(self):
        root = temp_dir("search")
        (root / "sub").mkdir(exist_ok=True)
        (root / "sub" / "hit.txt").write_text("x", encoding="utf-8")
        out = search_files("*.txt", str(root))
        self.assertIn("hit.txt", out)


if __name__ == "__main__":
    unittest.main()
