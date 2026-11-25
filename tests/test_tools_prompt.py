"""确认闸门：ask 收到的字符串里必须包含「要做什么」的预览。

跑法：uv run python -m unittest tests.test_tools_prompt -v
"""

import unittest

from src.agent.tools import run_tool


class TestAskPrompt(unittest.TestCase):
    def test_prompt_contains_preview(self):
        seen = {}

        def fake_ask(prompt):
            seen["p"] = prompt
            return "n"

        run_tool("mkdir", {"path": "D:/__t_should_not_exist"}, ask=fake_ask)
        self.assertIn("D:/__t_should_not_exist", seen["p"])
        self.assertIn("y/N", seen["p"])

    def test_rejected_does_not_touch_disk(self):
        from pathlib import Path

        target = Path("D:/__t_should_not_exist_really")
        run_tool("mkdir", {"path": str(target)}, ask=lambda p: "")
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
