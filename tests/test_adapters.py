"""适配器：WebAsk 替代 input()，WebLog 把结构化日志转成前端事件。

跑法：uv run python -m unittest tests.test_adapters -v
"""

import threading
import time
import unittest

from web.adapters import WebAsk, WebLog
from web.events import EventBus


def wait_for(bus, type_, timeout=2.0):
    """等某类事件出现（后台线程是异步的）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for ev in bus.since(0):
            if ev["type"] == type_:
                return ev
        time.sleep(0.01)
    raise AssertionError(f"等不到事件 {type_}")


class TestWebAsk(unittest.TestCase):
    def test_resolve_yes(self):
        bus = EventBus()
        ask = WebAsk(bus, timeout=5)
        out = {}

        t = threading.Thread(target=lambda: out.update(v=ask("创建目录：D:/x\n执行? (y/N) ")))
        t.start()

        ev = wait_for(bus, "pending")
        self.assertEqual(ev["kind"], "write")
        self.assertIn("D:/x", ev["body"])
        self.assertTrue(ask.resolve(ev["id"], "yes"))

        t.join(3)
        self.assertEqual(out["v"], "y")
        self.assertEqual(bus.since(0)[-1]["type"], "pending_clear")

    def test_plan_kind_detected(self):
        bus = EventBus()
        ask = WebAsk(bus, timeout=5)
        t = threading.Thread(target=lambda: ask("1. 做这个\n批准这个计划? (y/N) "))
        t.start()
        ev = wait_for(bus, "pending")
        self.assertEqual(ev["kind"], "plan")
        ask.resolve(ev["id"], "no")
        t.join(3)

    def test_timeout_is_reject(self):
        bus = EventBus()
        ask = WebAsk(bus, timeout=0.15)
        started = time.time()
        self.assertEqual(ask("x\n执行? (y/N) "), "n")
        self.assertLess(time.time() - started, 2)
        self.assertEqual(bus.since(0)[-1]["decision"], "timeout")

    def test_pending_snapshot_for_state(self):
        """页面漏掉 pending 事件时，/api/state 要能把卡片内容补出来。"""
        bus = EventBus()
        ask = WebAsk(bus, timeout=5)
        t = threading.Thread(target=lambda: ask("D:/x\n执行? (y/N) "))
        t.start()
        ev = wait_for(bus, "pending")
        snap = ask.pending
        self.assertEqual(snap["id"], ev["id"])
        self.assertEqual(snap["kind"], "write")
        self.assertIn("D:/x", snap["body"])
        ask.resolve(ev["id"], "no")
        t.join(3)
        self.assertIsNone(ask.pending)

    def test_resolve_unknown_id_returns_false(self):
        bus = EventBus()
        ask = WebAsk(bus, timeout=1)
        self.assertFalse(ask.resolve("nope", "yes"))


class TestWebLog(unittest.TestCase):
    def test_plan_text_becomes_message(self):
        bus = EventBus()
        log = WebLog(bus)
        log.log("plan_text", phase="planning", chars=2, text="你好")
        ev = bus.since(0)[0]
        self.assertEqual(ev["type"], "message")
        self.assertEqual(ev["role"], "assistant")
        self.assertEqual(ev["text"], "你好")

    def test_tool_call_and_result(self):
        bus = EventBus()
        log = WebLog(bus)
        log.log("tool_call", phase="executing", tool="list_dir", args={"path": "."})
        log.log("tool_result", phase="executing", tool="list_dir", ok=True, output="a")
        types = [e["type"] for e in bus.since(0)]
        self.assertEqual(types, ["tool_call", "tool_result"])

    def test_output_truncated_is_visible(self):
        bus = EventBus()
        log = WebLog(bus)
        log.log("output_truncated", phase="executing", limit=4096)
        ev = bus.since(0)[0]
        self.assertEqual(ev["type"], "message")
        self.assertIn("4096", ev["text"])
        self.assertIn("ARK_MAX_TOKENS", ev["text"])

    def test_plan_refresh_uses_getter(self):
        bus = EventBus()
        log = WebLog(bus, plan_getter=lambda: {"tasks": [{"id": 1, "title": "x", "status": "pending"}]})
        log.log("task_updated", task_id=1, status="done")
        ev = bus.since(0)[0]
        self.assertEqual(ev["type"], "plan")
        self.assertEqual(ev["tasks"][0]["title"], "x")

    def test_budget_exhausted_explains_itself(self):
        bus = EventBus()
        log = WebLog(bus)
        log.log("budget_exhausted", used=100, max_tokens=100)
        types = [e["type"] for e in bus.since(0)]
        self.assertEqual(types, ["budget", "message"])
        self.assertIn("预算已用完", bus.since(0)[1]["text"])

    def test_planning_give_up_is_visible(self):
        bus = EventBus()
        log = WebLog(bus)
        log.log("planning_give_up", limit=6)
        ev = bus.since(0)[0]
        self.assertEqual(ev["type"], "message")
        self.assertIn("6", ev["text"])

    def test_save_error_is_visible(self):
        bus = EventBus()
        log = WebLog(bus)
        log.log("session_save_error", error="磁盘满")
        ev = bus.since(0)[0]
        self.assertEqual(ev["type"], "error")
        self.assertIn("磁盘满", ev["message"])


    def test_chat_text_becomes_message(self):
        bus = EventBus()
        WebLog(bus).log("chat_text", text="这是回答")
        ev = bus.since(0)[0]
        self.assertEqual(ev["type"], "message")
        self.assertEqual(ev["role"], "assistant")
        self.assertEqual(ev["text"], "这是回答")

    def test_chat_limit_is_visible(self):
        bus = EventBus()
        WebLog(bus).log("chat_limit", limit=4)
        ev = bus.since(0)[0]
        self.assertEqual(ev["type"], "message")
        self.assertIn("4", ev["text"])

    def test_truncation_message_works_in_chat(self):
        bus = EventBus()
        WebLog(bus).log("output_truncated", limit=4096)
        ev = bus.since(0)[0]
        self.assertIn("ARK_MAX_TOKENS", ev["text"])
        self.assertIn("再发一句", ev["text"])


if __name__ == "__main__":
    unittest.main()
