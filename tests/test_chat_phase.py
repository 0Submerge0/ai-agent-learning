"""聊天模式：历史压平 + 只读对话循环。

跑法：uv run python -m unittest tests.test_chat_phase -v
"""

import unittest

from chat_phase import flatten_messages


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


if __name__ == "__main__":
    unittest.main()
