"""事件总线：前端靠它拿到「发生了什么」。

跑法：uv run python -m unittest tests.test_events -v
"""

import unittest

from web.events import EventBus


class TestEventBus(unittest.TestCase):
    def test_emit_assigns_increasing_seq(self):
        bus = EventBus()
        self.assertEqual(bus.emit("phase", phase="planning"), 1)
        self.assertEqual(bus.emit("message", role="user", text="hi"), 2)

    def test_since_returns_only_newer(self):
        bus = EventBus()
        bus.emit("a")
        bus.emit("b")
        bus.emit("c")
        got = bus.since(1)
        self.assertEqual([e["seq"] for e in got], [2, 3])

    def test_snapshot_is_everything(self):
        bus = EventBus()
        bus.emit("a")
        bus.emit("b")
        self.assertEqual(len(bus.snapshot()), 2)

    def test_clear_keeps_seq_monotonic(self):
        bus = EventBus()
        bus.emit("a")
        bus.emit("b")
        bus.clear()
        self.assertEqual(bus.snapshot(), [])
        self.assertEqual(bus.emit("c"), 3)

    def test_returned_dicts_are_copies(self):
        bus = EventBus()
        bus.emit("a", x=1)
        got = bus.since(0)
        got[0]["x"] = 999
        self.assertEqual(bus.since(0)[0]["x"], 1)


if __name__ == "__main__":
    unittest.main()
