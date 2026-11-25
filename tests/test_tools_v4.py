"""tools_v4：覆盖前备份。

注：确认闸门在 run_tool 里，不在 write_file 里，
所以这里直接调 write_file 验证落盘行为。

跑法：uv run python -m unittest tests.test_tools_v4 -v
"""

import tempfile
import unittest
from pathlib import Path

from agent.tools_v4 import write_file


class TestBackup(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir="D:/"))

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


if __name__ == "__main__":
    unittest.main()
