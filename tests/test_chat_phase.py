"""聊天模式：历史压平 + 只读对话循环。

跑法：uv run python -m unittest tests.test_chat_phase -v
"""

import unittest

import chat_phase as chat_mod
from agent.budget import Budget
from chat_phase import chat_phase, flatten_messages


class TestFlatten(unittest.TestCase):
    def test_keeps_plain_text(self):
        msgs = [
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "在"},
        ]
        self.assertEqual(flatten_messages(msgs), msgs)

    def test_drops_tool_blocks_and_merges_same_role(self):
        msgs = [
            {"role": "user", "content": "整理照片"},
            {"role": "assistant", "content": [
                {"type": "text", "text": "我先看看目录。"},
                {"type": "tool_use", "id": "t1", "name": "create_plan", "input": {}},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "计划已创建"},
            ]},
            {"role": "assistant", "content": [{"type": "text", "text": "好了"}]},
        ]
        out = flatten_messages(msgs)
        self.assertEqual([m["role"] for m in out], ["user", "assistant"])
        self.assertIn("我先看看目录。", out[1]["content"])
        self.assertIn("好了", out[1]["content"])

    def test_empty_and_tool_only_turns_are_dropped(self):
        msgs = [
            {"role": "user", "content": "   "},
            {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "read_file", "input": {}},
            ]},
        ]
        self.assertEqual(flatten_messages(msgs), [])

    def test_does_not_mutate_input(self):
        msgs = [{"role": "assistant", "content": [{"type": "text", "text": "x"}]}]
        out = flatten_messages(msgs)
        self.assertIsInstance(msgs[0]["content"], list)
        self.assertEqual(out, [{"role": "assistant", "content": "x"}])


def _resp(content, stop="end_turn"):
    return {"content": content, "stop_reason": stop,
            "usage": {"input_tokens": 10, "output_tokens": 5}}


def _log_into(events):
    def log(event, **fields):
        events.append({"event": event, **fields})
    return log


class TestChatPhase(unittest.TestCase):
    def setUp(self):
        self._orig = (chat_mod.call_model, chat_mod.run_v4_tool)

    def tearDown(self):
        chat_mod.call_model, chat_mod.run_v4_tool = self._orig

    def test_answers_without_tools(self):
        seen = {}

        def fake(messages, tools, system, retries=2):
            seen["tools"] = [t["name"] for t in tools]
            return _resp([{"type": "text", "text": "这是回答"}])

        chat_mod.call_model = fake
        msgs = [{"role": "user", "content": "1+1?"}]
        events = []
        self.assertEqual(chat_phase(msgs, Budget(), _log_into(events)), "chat")
        self.assertEqual(sorted(seen["tools"]), ["list_dir", "read_file", "search_files"])
        self.assertEqual(msgs[-1]["role"], "assistant")
        self.assertIn("chat_text", [e["event"] for e in events])

    def test_runs_read_tool_then_answers(self):
        ran = []
        chat_mod.run_v4_tool = lambda name, args, log=None: ran.append(name) or "a.txt"
        responses = [
            _resp([{"type": "tool_use", "id": "t1", "name": "list_dir",
                    "input": {"path": "D:/"}}], stop="tool_use"),
            _resp([{"type": "text", "text": "目录里有 a.txt"}]),
        ]
        chat_mod.call_model = lambda *a, **k: responses.pop(0)
        msgs = [{"role": "user", "content": "看看 D 盘"}]
        self.assertEqual(chat_phase(msgs, Budget(), _log_into([])), "chat")
        self.assertEqual(ran, ["list_dir"])
        results = msgs[-2]["content"]
        self.assertEqual(results[0]["tool_use_id"], "t1")
        self.assertEqual(results[0]["content"], "a.txt")

    def test_runs_all_tools_in_one_batch(self):
        ran = []
        chat_mod.run_v4_tool = lambda name, args, log=None: ran.append(name) or f"{name} ok"
        responses = [
            _resp([
                {"type": "tool_use", "id": "t1", "name": "list_dir", "input": {"path": "D:/"}},
                {"type": "tool_use", "id": "t2", "name": "read_file", "input": {"path": "D:/a.txt"}},
            ], stop="tool_use"),
            _resp([{"type": "text", "text": "看完了"}]),
        ]
        chat_mod.call_model = lambda *a, **k: responses.pop(0)
        msgs = [{"role": "user", "content": "看看"}]
        chat_phase(msgs, Budget(), _log_into([]))
        self.assertEqual(ran, ["list_dir", "read_file"])
        self.assertEqual([r["tool_use_id"] for r in msgs[-2]["content"]], ["t1", "t2"])

    def test_refuses_write_tool(self):
        ran = []
        chat_mod.run_v4_tool = lambda name, args, log=None: ran.append(name) or "不该执行"
        responses = [
            _resp([{"type": "tool_use", "id": "t1", "name": "write_file",
                    "input": {"path": "D:/x.txt", "content": "x"}}], stop="tool_use"),
            _resp([{"type": "text", "text": "我不能写文件"}]),
        ]
        chat_mod.call_model = lambda *a, **k: responses.pop(0)
        msgs = [{"role": "user", "content": "帮我写个文件"}]
        chat_phase(msgs, Budget(), _log_into([]))
        self.assertEqual(ran, [])
        self.assertIn("聊天模式不能调用", msgs[-2]["content"][0]["content"])

    def test_budget_exhausted_stops_before_call(self):
        budget = Budget(max_tokens=100)
        budget.input_tokens = 100
        calls = []
        chat_mod.call_model = lambda *a, **k: calls.append(1)
        events = []
        self.assertEqual(chat_phase([{"role": "user", "content": "x"}], budget, _log_into(events)), "chat")
        self.assertEqual(calls, [])
        self.assertIn("budget_exhausted", [e["event"] for e in events])

    def test_stops_after_max_iterations(self):
        chat_mod.run_v4_tool = lambda name, args, log=None: "x"
        chat_mod.call_model = lambda *a, **k: _resp(
            [{"type": "tool_use", "id": "t", "name": "list_dir", "input": {}}], stop="tool_use"
        )
        events = []
        out = chat_phase([{"role": "user", "content": "x"}], Budget(), _log_into(events), max_iterations=3)
        self.assertEqual(out, "chat_limit")
        self.assertIn("chat_limit", [e["event"] for e in events])

    def test_truncated_output_is_logged(self):
        chat_mod.call_model = lambda *a, **k: _resp([{"type": "text", "text": "半句"}], stop="max_tokens")
        events = []
        chat_phase([{"role": "user", "content": "x"}], Budget(), _log_into(events))
        self.assertIn("output_truncated", [e["event"] for e in events])

    def test_answer_is_logged_even_when_budget_runs_out(self):
        # 这句话是用户真正要的答案。用量恰好在这轮超限，不能因为「预算用完」
        # 就把它吞掉——页面会只看到一句「预算用完」，以为模型没回答。
        chat_mod.call_model = lambda *a, **k: _resp([{"type": "text", "text": "最后一句"}])
        budget = Budget(max_tokens=10)
        events = []
        self.assertEqual(chat_phase([{"role": "user", "content": "x"}], budget, _log_into(events)), "chat")
        self.assertIn("chat_text", [e["event"] for e in events])
        self.assertIn("budget_exhausted", [e["event"] for e in events])


if __name__ == "__main__":
    unittest.main()
