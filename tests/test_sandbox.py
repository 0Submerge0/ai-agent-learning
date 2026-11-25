"""sandbox 的单元测试：多根路径校验 + 带盘符的相对显示。

跑法：uv run python -m unittest tests.test_sandbox -v
"""

import unittest
from pathlib import Path

from src.agent.sandbox import safe_path, rel, DEFAULT_ROOT


class TestSafePath(unittest.TestCase):
    def test_d_drive_allowed(self):
        self.assertEqual(
            safe_path("D:/zjy/AI/workspace"), Path("D:/zjy/AI/workspace").resolve()
        )

    def test_e_drive_allowed(self):
        p = safe_path("E:/any/path", must_exist=False)
        self.assertTrue(str(p).upper().startswith("E:"))

    def test_c_drive_rejected(self):
        with self.assertRaises(ValueError):
            safe_path("C:/Windows/test.txt", must_exist=False)

    def test_relative_uses_default_root(self):
        self.assertEqual(safe_path("tmp"), (DEFAULT_ROOT / "tmp").resolve())

    def test_relative_uses_given_root(self):
        self.assertEqual(safe_path("tmp", root=Path("E:/")), (Path("E:/") / "tmp").resolve())

    def test_rel_keeps_drive(self):
        self.assertEqual(rel(Path("E:/照片/截图/a.png")), "E:/照片/截图/a.png")


if __name__ == "__main__":
    unittest.main()
