"""存档：mode 字段要能存能读，旧存档没有它时按 task。

跑法：uv run python -m unittest tests.test_session_store -v
"""

import unittest

from agent.budget import Budget
from agent.session_store import SessionStore
from tests import temp_dir


class TestModeField(unittest.TestCase):
    def test_mode_round_trip(self):
        d = temp_dir("store")
        s = SessionStore(session_id="20261202-100000", sessions_dir=d)
        s.save(goal="聊聊", phase="idle", plan=None, messages=[], budget=Budget(), mode="chat")
        self.assertEqual(SessionStore.load(s.path)["mode"], "chat")

    def test_default_mode_is_task(self):
        d = temp_dir("store")
        s = SessionStore(session_id="20261202-100001", sessions_dir=d)
        s.save(goal="干活", phase="idle", plan=None, messages=[], budget=Budget())
        self.assertEqual(SessionStore.load(s.path)["mode"], "task")


if __name__ == "__main__":
    unittest.main()
