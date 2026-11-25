"""Controller：并发闸门 + 重启后不自动写盘。

这里**不调模型**：把 planning_phase 换成一个假函数。
这正是控制器把阶段函数当模块级名字 import 的好处——
测试可以在不改代码的情况下把它替掉。

跑法：uv run python -m unittest tests.test_controller -v
"""

import tempfile
import time
import unittest
from pathlib import Path

import web.controller as ctrl_mod
from agent.budget import Budget
from agent.plan import Plan
from agent.session_store import SessionStore
from web.controller import Controller


def _tmpdir() -> Path:
    """在 D: 下开一个临时目录（sandbox 只允许 D:/E:）。"""
    return Path(tempfile.mkdtemp(dir="D:/"))


def _wait_idle(controller, timeout=3.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not controller.state()["running"]:
            return
        time.sleep(0.01)
    raise AssertionError("后台 turn 没有在预期时间内结束")


class TestSendConcurrency(unittest.TestCase):
    def setUp(self):
        self.tmp = _tmpdir()
        self._orig = ctrl_mod.planning_phase

    def tearDown(self):
        ctrl_mod.planning_phase = self._orig

    def _make(self) -> Controller:
        return Controller(
            sessions_dir=self.tmp / "sessions",
            logs_dir=self.tmp / "logs",
        )

    def test_second_send_while_running_returns_false(self):
        def slow_planning(goal, budget, log):
            time.sleep(0.3)
            return None, []  # 假装没拿到计划，立刻收尾

        ctrl_mod.planning_phase = slow_planning
        c = self._make()

        self.assertTrue(c.send("第一件事"))
        # 第二个 turn 必须被拒绝，而不是排队、也不是并行
        self.assertFalse(c.send("第二件事"))

        _wait_idle(c)
        # 收尾之后又能发
        self.assertTrue(c.send("第三件事"))
        _wait_idle(c)

    def test_empty_text_rejected(self):
        c = self._make()
        self.assertFalse(c.send("   "))
        self.assertFalse(c.state()["running"])

    def test_confirm_unknown_id_returns_false(self):
        c = self._make()
        self.assertFalse(c.confirm("不存在的id", "yes"))


class TestRestore(unittest.TestCase):
    def _write_session(self, sessions: Path, phase: str, goal: str = "整理照片") -> Path:
        plan = Plan(goal=goal)
        plan.set_tasks(["列出目录", "按月份分组"])
        store = SessionStore(session_id="20261125-120000", sessions_dir=sessions)
        store.save(
            goal=goal,
            phase=phase,
            plan=plan,
            messages=[{"role": "user", "content": goal}],
            budget=Budget(),
        )
        return store.path

    def test_executing_session_does_not_autostart(self):
        """重启后最危险的事：自动接着写盘。这条测试专门钉住它。"""
        tmp = _tmpdir()
        sessions = tmp / "sessions"

        self._write_session(sessions, "executing")

        c = Controller(sessions_dir=sessions, logs_dir=tmp / "logs")
        st = c.state()

        self.assertEqual(st["phase"], "executing")
        self.assertFalse(st["running"], "恢复现场后不能自己跑起来")
        self.assertTrue(st["can_resume"], "但要把「可以继续」告诉页面")
        self.assertEqual(len(st["tasks"]), 2)
        self.assertEqual(st["goal"], "整理照片")

    def test_awaiting_approval_can_resume(self):
        tmp = _tmpdir()
        sessions = tmp / "sessions"
        self._write_session(sessions, "awaiting_approval")

        c = Controller(sessions_dir=sessions, logs_dir=tmp / "logs")
        st = c.state()
        self.assertEqual(st["phase"], "awaiting_approval")
        self.assertFalse(st["running"])
        self.assertTrue(st["can_resume"])

    def test_done_session_is_not_resumable(self):
        tmp = _tmpdir()
        sessions = tmp / "sessions"
        self._write_session(sessions, "done")

        c = Controller(sessions_dir=sessions, logs_dir=tmp / "logs")
        self.assertFalse(c.state()["can_resume"])

    def test_history_is_replayed_into_events(self):
        tmp = _tmpdir()
        sessions = tmp / "sessions"
        self._write_session(sessions, "executing")

        c = Controller(sessions_dir=sessions, logs_dir=tmp / "logs")
        events = c._bus.since(0)
        messages = [e for e in events if e["type"] == "message"]
        self.assertTrue(any(e["text"] == "整理照片" for e in messages))


class TestPlanAction(unittest.TestCase):
    def test_skip_updates_state(self):
        tmp = _tmpdir()
        sessions = tmp / "sessions"
        plan = Plan(goal="整理照片")
        plan.set_tasks(["列出目录", "按月份分组"])
        store = SessionStore(session_id="20261125-130000", sessions_dir=sessions)
        store.save(
            goal="整理照片",
            phase="awaiting_approval",
            plan=plan,
            messages=[],
            budget=Budget(),
        )

        c = Controller(sessions_dir=sessions, logs_dir=tmp / "logs")
        self.assertTrue(c.plan_action("skip", task_id=1))
        self.assertEqual(c.state()["tasks"][0]["status"], "skipped")

    def test_plan_action_without_plan_returns_false(self):
        tmp = _tmpdir()
        c = Controller(sessions_dir=tmp / "sessions", logs_dir=tmp / "logs")
        self.assertFalse(c.plan_action("skip", task_id=1))


class TestErrorPhase(unittest.TestCase):
    def test_model_error_stops_at_error_phase(self):
        """一次调用失败后，阶段不能停在 planning，否则页面会一直显示「规划中」。"""
        tmp = _tmpdir()
        orig = ctrl_mod.planning_phase

        def boom(goal, budget, log):
            raise ctrl_mod.ModelError("请求失败：HTTP 400 测试")

        ctrl_mod.planning_phase = boom
        try:
            c = Controller(sessions_dir=tmp / "sessions", logs_dir=tmp / "logs")
            self.assertTrue(c.send("做点什么"))
            _wait_idle(c)
        finally:
            ctrl_mod.planning_phase = orig

        st = c.state()
        self.assertEqual(st["phase"], "error")
        self.assertFalse(st["running"])
        self.assertFalse(st["can_resume"])
        self.assertTrue(any(e["type"] == "error" for e in c.events(0)))


class TestSoftStop(unittest.TestCase):
    def test_stop_in_executing_offers_resume(self):
        """转满轮次/被截断时停在 executing：必须给用户一个「继续」，否则界面死在那。"""
        tmp = _tmpdir()
        orig = (ctrl_mod.planning_phase, ctrl_mod.approve_plan, ctrl_mod.execution_phase)
        plan = Plan(goal="整理照片")
        plan.set_tasks(["列目录", "移动文件"])
        ctrl_mod.planning_phase = lambda goal, budget, log: (plan, [])
        ctrl_mod.approve_plan = lambda p, ask=None: True
        ctrl_mod.execution_phase = lambda *a, **k: "executing"
        try:
            c = Controller(sessions_dir=tmp / "sessions", logs_dir=tmp / "logs")
            self.assertTrue(c.send("整理照片"))
            _wait_idle(c)
        finally:
            ctrl_mod.planning_phase, ctrl_mod.approve_plan, ctrl_mod.execution_phase = orig

        st = c.state()
        self.assertEqual(st["phase"], "executing")
        self.assertFalse(st["running"])
        self.assertTrue(st["can_resume"], "停在 executing 时必须能继续")

    def test_done_does_not_offer_resume(self):
        tmp = _tmpdir()
        orig = (ctrl_mod.planning_phase, ctrl_mod.approve_plan, ctrl_mod.execution_phase)
        plan = Plan(goal="x")
        plan.set_tasks(["a"])
        ctrl_mod.planning_phase = lambda goal, budget, log: (plan, [])
        ctrl_mod.approve_plan = lambda p, ask=None: True
        ctrl_mod.execution_phase = lambda *a, **k: "done"
        try:
            c = Controller(sessions_dir=tmp / "sessions", logs_dir=tmp / "logs")
            self.assertTrue(c.send("x"))
            _wait_idle(c)
        finally:
            ctrl_mod.planning_phase, ctrl_mod.approve_plan, ctrl_mod.execution_phase = orig

        self.assertFalse(c.state()["can_resume"])


if __name__ == "__main__":
    unittest.main()
