"""HTTP 层：路由能通、状态码对、静态文件不越界。

跑法：uv run python -m unittest tests.test_server -v
"""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from web.controller import Controller
from web.server import make_server


def _tmpdir() -> Path:
    return Path(tempfile.mkdtemp(dir="D:/"))


class TestServer(unittest.TestCase):
    def setUp(self):
        self.tmp = _tmpdir()
        self.controller = Controller(
            sessions_dir=self.tmp / "sessions",
            logs_dir=self.tmp / "logs",
        )
        self.server = make_server(self.controller, port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    # ── 小工具 ────────────────────────────────────────────

    def _get(self, path):
        url = f"http://127.0.0.1:{self.port}{path}"
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")

    def _post(self, path, payload):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8")
            return exc.code, json.loads(body) if body else {}

    # ── 用例 ──────────────────────────────────────────────

    def test_state(self):
        status, body = self._get("/api/state")
        self.assertEqual(status, 200)
        self.assertIn("phase", json.loads(body))

    def test_events(self):
        self.controller._bus.emit("message", role="user", text="hi")
        status, body = self._get("/api/events?after=0")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(len(data["events"]), 1)
        self.assertEqual(data["events"][0]["text"], "hi")

    def test_events_after_filters(self):
        self.controller._bus.emit("a")
        self.controller._bus.emit("b")
        _, body = self._get("/api/events?after=1")
        events = json.loads(body)["events"]
        self.assertEqual([e["type"] for e in events], ["b"])

    def test_index_served(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("<html", body.lower())

    def test_message_rejects_empty(self):
        status, data = self._post("/api/message", {"text": "   "})
        self.assertEqual(status, 400)
        self.assertIn("error", data)

    def test_message_returns_409_when_busy(self):
        # 直接把「正在跑」这个标记立起来，不真的起线程
        with self.controller._lock:
            self.controller._running = True
        status, data = self._post("/api/message", {"text": "再来一件"})
        self.assertEqual(status, 409)

    def test_unknown_api_is_404(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/nope")
        self.assertEqual(ctx.exception.code, 404)

    def test_static_traversal_rejected(self):
        # 试图用 .. 跳出 static 目录
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/static/../server.py")
        self.assertEqual(ctx.exception.code, 404)

    def test_plan_action_without_plan_is_refused(self):
        status, data = self._post("/api/plan", {"action": "skip", "task_id": 1})
        self.assertEqual(status, 409)
        self.assertFalse(data["ok"])

    def test_config_never_leaks_key(self):
        status, body = self._get("/api/config")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertNotIn("ark_api_key", data)
        self.assertIn("has_key", data)


if __name__ == "__main__":
    unittest.main()
