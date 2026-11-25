"""approve_plan：计划必须完整地出现在 ask 的提示里，否则网页没法渲染卡片。

跑法：uv run python -m unittest tests.test_approve_plan -v
"""

import unittest

from agent.plan import Plan
from v5_planner import approve_plan


class TestApprovePlan(unittest.TestCase):
    def test_prompt_contains_plan(self):
        plan = Plan(goal="测试")
        plan.set_tasks(["列出目录", "按月份分组"])
        seen = {}

        def fake_ask(prompt):
            seen["p"] = prompt
            return "y"

        self.assertTrue(approve_plan(plan, ask=fake_ask))
        self.assertIn("按月份分组", seen["p"])
        self.assertIn("y/N", seen["p"])

    def test_default_is_reject(self):
        plan = Plan(goal="测试")
        plan.set_tasks(["x"])
        self.assertFalse(approve_plan(plan, ask=lambda p: ""))

    def test_anything_but_y_is_reject(self):
        plan = Plan(goal="测试")
        plan.set_tasks(["x"])
        self.assertFalse(approve_plan(plan, ask=lambda p: "yes"))


if __name__ == "__main__":
    unittest.main()
