"""Controller：并发闸门 + 重启后不自动写盘。

这里**不调模型**：把 planning_phase 换成一个假函数。
这正是控制器把阶段函数当模块级名字 import 的好处——
测试可以在不改代码的情况下把它替掉。

跑法：uv run python -m unittest tests.test_controller -v
"""

import json
import time
import unittest
from pathlib import Path

import web.controller as ctrl_mod
from agent.budget import Budget
from agent.client import ModelError
from agent.plan import Plan
from agent.session_store import SessionStore
from tests import temp_dir
from web.controller import Controller


def _tmpdir() -> Path:
    """所有测试目录集中在 D:/_agent_test_tmp（sandbox 只允许 D:/E:）。"""
    return temp_dir("controller")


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
            raise ModelError("请求失败：HTTP 400 测试")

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


class TestResumeGate(unittest.TestCase):
    """resume() 的闸门：被拒绝 / 已完成的计划不能因为一个 POST 就跑起来。"""

    def _seed(self, tmp: Path, phase: str) -> Controller:
        plan = Plan(goal="整理照片")
        plan.set_tasks(["列出目录", "移动文件"])
        store = SessionStore(session_id="20261125-140000", sessions_dir=tmp / "sessions")
        store.save(
            goal="整理照片",
            phase=phase,
            plan=plan,
            messages=[{"role": "user", "content": "整理照片"}],
            budget=Budget(),
        )
        return Controller(sessions_dir=tmp / "sessions", logs_dir=tmp / "logs")

    def test_rejected_plan_cannot_resume(self):
        tmp = _tmpdir()
        c = self._seed(tmp, "rejected")
        called = []
        orig = ctrl_mod.execution_phase
        ctrl_mod.execution_phase = lambda *a, **k: called.append(1) or "done"
        try:
            self.assertFalse(c.resume(), "被拒绝的计划不允许执行")
        finally:
            ctrl_mod.execution_phase = orig

        self.assertFalse(called, "execution_phase 一次都不该被调用")
        self.assertEqual(c.state()["phase"], "rejected")
        self.assertFalse(c.state()["running"])

    def test_done_plan_cannot_resume(self):
        tmp = _tmpdir()
        c = self._seed(tmp, "done")
        self.assertFalse(c.resume())

    def test_awaiting_approval_rejection_stops(self):
        tmp = _tmpdir()
        c = self._seed(tmp, "awaiting_approval")
        called = []
        orig = (ctrl_mod.approve_plan, ctrl_mod.execution_phase)
        ctrl_mod.approve_plan = lambda p, ask=None: False
        ctrl_mod.execution_phase = lambda *a, **k: called.append(1) or "done"
        try:
            self.assertTrue(c.resume())
            _wait_idle(c)
        finally:
            ctrl_mod.approve_plan, ctrl_mod.execution_phase = orig

        self.assertFalse(called)
        self.assertEqual(c.state()["phase"], "rejected")

    def test_executing_resume_runs(self):
        tmp = _tmpdir()
        c = self._seed(tmp, "executing")
        orig = ctrl_mod.execution_phase
        ctrl_mod.execution_phase = lambda *a, **k: "done"
        try:
            self.assertTrue(c.resume())
            _wait_idle(c)
        finally:
            ctrl_mod.execution_phase = orig

        self.assertEqual(c.state()["phase"], "done")

    def test_send_blocked_while_unfinished(self):
        """有未收口计划时，直接发新消息会把恢复点冲掉——应当拒绝。"""
        tmp = _tmpdir()
        c = self._seed(tmp, "executing")
        self.assertFalse(c.send("换个任务"))


class TestCorruptSession(unittest.TestCase):
    def test_corrupt_plan_falls_back_to_idle(self):
        """存档形状不对时服务必须能起来，不能整个进程崩掉。"""
        tmp = _tmpdir()
        sessions = tmp / "sessions"
        sessions.mkdir(parents=True, exist_ok=True)
        bad = sessions / "session-20261125-150000.json"
        bad.write_text(
            json.dumps({
                "goal": "x",
                "phase": "executing",
                "plan": {"tasks": {"not": "a list"}},
                "messages": [],
                "budget": {},
            }),
            encoding="utf-8",
        )

        c = Controller(sessions_dir=sessions, logs_dir=tmp / "logs")
        st = c.state()
        self.assertEqual(st["phase"], "idle")
        self.assertFalse(st["running"])
        self.assertTrue(any(e["type"] == "error" for e in c.events(0)))


class TestChatMode(unittest.TestCase):
    def _new(self, tmp):
        return Controller(sessions_dir=tmp / "sessions", logs_dir=tmp / "logs")

    def test_default_mode_is_task(self):
        self.assertEqual(self._new(_tmpdir()).state()["mode"], "task")

    def test_set_mode_chat(self):
        c = self._new(_tmpdir())
        self.assertTrue(c.set_mode("chat"))
        self.assertEqual(c.state()["mode"], "chat")
        self.assertFalse(c.set_mode("voice"))

    def test_set_mode_flattens_history(self):
        c = self._new(_tmpdir())
        with c._lock:
            c._messages = [
                {"role": "user", "content": "整理照片"},
                {"role": "assistant", "content": [
                    {"type": "text", "text": "先看看"},
                    {"type": "tool_use", "id": "t1", "name": "create_plan", "input": {}},
                ]},
                {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": "计划已创建"},
                ]},
            ]
        self.assertTrue(c.set_mode("chat"))
        with c._lock:
            self.assertTrue(all(isinstance(m["content"], str) for m in c._messages))
            self.assertEqual([m["role"] for m in c._messages], ["user", "assistant"])

    def test_chat_send_does_not_plan(self):
        c = self._new(_tmpdir())
        c.set_mode("chat")
        orig = (ctrl_mod.planning_phase, ctrl_mod.chat_phase)

        def boom(*a, **k):
            raise AssertionError("聊天模式不该调用 planning_phase")

        ctrl_mod.planning_phase = boom
        ctrl_mod.chat_phase = lambda messages, budget, log, max_iterations=None: "chat"
        try:
            self.assertTrue(c.send("你好"))
            _wait_idle(c)
        finally:
            ctrl_mod.planning_phase, ctrl_mod.chat_phase = orig

        st = c.state()
        self.assertEqual(st["phase"], "idle")
        self.assertEqual(st["tasks"], [])
        self.assertFalse(st["running"])
        self.assertTrue(any(e["type"] == "message" and e.get("role") == "user" for e in c.events(0)))

    def test_chat_keeps_history_between_messages(self):
        c = self._new(_tmpdir())
        c.set_mode("chat")
        orig = ctrl_mod.chat_phase

        def fake(messages, budget, log, max_iterations=None):
            # 模拟真实流程：每轮聊天都会回一句 assistant，下一句用户消息才不会并进来。
            messages.append({"role": "assistant", "content": "好"})
            return "chat"

        ctrl_mod.chat_phase = fake
        try:
            c.send("第一句")
            _wait_idle(c)
            c.send("第二句")
            _wait_idle(c)
        finally:
            ctrl_mod.chat_phase = orig
        with c._lock:
            texts = [m["content"] for m in c._messages]
        self.assertIn("第一句", texts)
        self.assertIn("第二句", texts)

    def test_send_after_tool_result_keeps_roles_alternating(self):
        # 轮次上限 / 预算用完时，历史最后一条是 user 的 tool_result。
        # 这时再发一句话必须并进同一条 user 消息，否则出现连续两个 user，
        # 下一次请求会被服务端以「角色必须交替」拒绝。
        c = self._new(_tmpdir())
        c.set_mode("chat")
        orig = ctrl_mod.chat_phase
        ctrl_mod.chat_phase = lambda *a, **k: "chat"
        try:
            with c._lock:
                c._messages = [
                    {"role": "user", "content": "看看"},
                    {"role": "assistant", "content": [
                        {"type": "tool_use", "id": "t1", "name": "list_dir", "input": {}},
                    ]},
                    {"role": "user", "content": [
                        {"type": "tool_result", "tool_use_id": "t1", "content": "a.txt"},
                    ]},
                ]
            c.send("继续")
            _wait_idle(c)
        finally:
            ctrl_mod.chat_phase = orig
        with c._lock:
            roles = [m["role"] for m in c._messages]
            last = c._messages[-1]["content"]
        self.assertEqual(roles, ["user", "assistant", "user"])
        self.assertTrue(any(b.get("type") == "text" and b.get("text") == "继续" for b in last))

    def test_set_mode_blocked_while_plan_open(self):
        c = self._new(_tmpdir())
        plan = Plan(goal="整理照片")
        plan.set_tasks(["列目录", "移动"])
        with c._lock:
            c._plan = plan
            c._phase = "executing"
            c._can_resume = True
        self.assertFalse(c.set_mode("chat"))

    def test_set_mode_blocked_by_incomplete_plan_without_resume(self):
        # 预算用完时 can_resume 是 False，但计划并没有收口；
        # 这时候放行会把「还有一半没做」的计划晾在那里。
        c = self._new(_tmpdir())
        plan = Plan(goal="整理照片")
        plan.set_tasks(["列目录", "移动"])
        with c._lock:
            c._plan = plan
            c._phase = "executing"
            c._can_resume = False
        self.assertFalse(c.set_mode("chat"))

    def test_mode_is_restored(self):
        tmp = _tmpdir()
        store = SessionStore(session_id="20261202-120000", sessions_dir=tmp / "sessions")
        store.save(
            goal="聊聊", phase="idle", plan=None,
            messages=[{"role": "user", "content": "你好"}], budget=Budget(), mode="chat",
        )
        c = self._new(tmp)
        self.assertEqual(c.state()["mode"], "chat")

    def test_chatting_phase_restores_as_idle(self):
        tmp = _tmpdir()
        store = SessionStore(session_id="20261202-120001", sessions_dir=tmp / "sessions")
        store.save(
            goal="聊聊", phase="chatting", plan=None,
            messages=[{"role": "user", "content": "你好"}], budget=Budget(), mode="chat",
        )
        c = self._new(tmp)
        st = c.state()
        self.assertEqual(st["phase"], "idle")
        self.assertFalse(st["can_resume"])

    def test_chat_error_lands_in_error_phase(self):
        c = self._new(_tmpdir())
        c.set_mode("chat")
        orig = ctrl_mod.chat_phase

        def boom(*a, **k):
            raise ModelError("请求失败：HTTP 500 测试")

        ctrl_mod.chat_phase = boom
        try:
            c.send("x")
            _wait_idle(c)
        finally:
            ctrl_mod.chat_phase = orig

        st = c.state()
        self.assertEqual(st["phase"], "error")
        self.assertFalse(st["running"])
        self.assertFalse(st["can_resume"])


if __name__ == "__main__":
    unittest.main()
