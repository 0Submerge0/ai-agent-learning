# 聊天模式 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给 Web 版加一个「聊天」模式：直接对话、可用三个只读工具看文件、不规划、不写盘；写文件仍走任务模式。

**Architecture:** 新增一个阶段驱动器 `src/chat_phase.py`（和 `v5_planner.py` 同层），里面是纯函数：压平历史 + 只读对话循环。`Controller` 增加 `mode` 状态与两条 `send()` 分支，HTTP 层加 `POST /api/mode`，前端加模式开关。聊天与任务共用 `messages` / 预算 / 存档，存档多一个 `mode` 字段。

**Tech Stack:** Python 3.14 标准库 + `requests`；`unittest`；原生 HTML/CSS/JS（无构建）。

**Spec:** `docs/superpowers/specs/2026-12-02-chat-mode-design.md`

## Global Constraints

- 依赖只允许标准库 + `requests`；测试只用 `unittest`，不得引入 pytest。
- 前端无构建：不引入 npm / 打包 / 框架；JS 只用 `let` / `const`，不用 `var`。
- 可写范围 `D:\` 与 `E:\`；`C:\` 必须被拒绝；不提供删除工具。
- key 只从 `ARK_API_KEY` 环境变量读，任何输出、日志、事件都不得打印 key。
- 新代码与注释用中文；文件头保留项目既有的「读完这个文件你应该能回答」风格。
- 测试命令必须带 `-t .`：`uv run python -m unittest discover -t . -s tests -v`。
- 提交只在本地，**不执行 `git push`**。
- 不修改 V0–V6 讲义代码（`v0_chat.py` … `v6_control.py`、`agent/tools*.py`、`agent/plan.py` 等），只加新文件与 Web 层。

## Review Focus

- 模型一次返回多个 `tool_use` 时，必须逐个执行并按原顺序回填，否则下一次请求会缺 `tool_result`（Task 2）。
- 任务历史切到聊天后，压平结果不能含空 content、纯工具消息或非字符串 content（Task 1 + Task 4）。
- 聊天中杀进程重启后，阶段不能停在 `chatting`，也不能出现「继续」（Task 4）。
- 聊天里模型硬调 `write_file` 必须被拒绝且真的没写盘（Task 2）。
- 预算在聊天中途耗尽时，`running` 必须复位、页面有可见提示（Task 2 + Task 4）。

---

### Task 1: 历史压平 `flatten_messages`

**Files:**
- Create: `src/chat_phase.py`
- Test: `tests/test_chat_phase.py`

**Interfaces:**
- Produces: `flatten_messages(messages: list) -> list[dict]` — 只保留文本内容，丢掉 `tool_use` / `tool_result` 块，相邻同角色用 `"\n\n"` 合并，不修改入参。

- [ ] **Step 1: 写失败的测试**

```python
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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run python -m unittest tests.test_chat_phase -v`
Expected: FAIL / ERROR，`ModuleNotFoundError: No module named 'chat_phase'`

- [ ] **Step 3: 实现 `flatten_messages`**

文件头写清「为什么聊天要压平历史」：任务历史里有 `create_plan` / `write_file` 的工具块，直接发给只声明 3 个只读工具的请求会让模型以为还在执行旧计划，不同网关容忍度也不一致。

实现要点：字符串 content 非空则原样保留；列表 content 只拼 `type == "text"` 的块；拼完为空就整条丢掉；`out` 最后一条角色相同就追加 `"\n\n" + text`。全程新建 dict，不改入参。

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run python -m unittest tests.test_chat_phase -v`
Expected: 4 项 PASS

- [ ] **Step 5: 提交**

```bash
git add src/chat_phase.py tests/test_chat_phase.py
git commit -m "feat(chat): 历史压平，切聊天时只保留文本"
```

---

### Task 2: 只读对话循环 `chat_phase`

**Files:**
- Modify: `src/chat_phase.py`
- Modify: `tests/test_chat_phase.py`

**Interfaces:**
- Consumes: `agent.tools_v5.READ_ONLY_NAMES`、`agent.tools_v4.run_tool`、`agent.tools_v4.summarize_args`、`agent.client.call_model`、`v5_planner.apply_budget`、`v5_planner.log_tool_result`
- Produces: `CHAT_MAX_ITERATIONS = 4`、`CHAT_SYSTEM: str`、`chat_phase(messages: list, budget: Budget, log, max_iterations: int = CHAT_MAX_ITERATIONS) -> str`（返回 `"chat"` 或 `"chat_limit"`）
- 日志事件（字段与现有 `WebLog` 约定一致）：`model_request`、`model_response`、`chat_text`、`tool_call`、`tool_result`、`budget_warning`、`budget_exhausted`、`output_truncated`、`chat_limit`

- [ ] **Step 1: 写失败的测试（追加到 `tests/test_chat_phase.py`）**

```python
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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run python -m unittest tests.test_chat_phase -v`
Expected: 新 7 项 FAIL（`ImportError: cannot import name 'chat_phase'`）

- [ ] **Step 3: 实现 `chat_phase`**

结构（每轮）：

1. `budget.used >= budget.max_tokens` → `log("budget_exhausted", phase="chatting", used=..., max_tokens=...)`，返回 `"chat"`
2. `log("model_request", phase="chatting", message_count=len(messages))`；`data = call_model(messages, READ_TOOLS, CHAT_SYSTEM)`
3. `log("model_response", ...)`（字段照 `v5_planner.execution_phase` 抄：`phase` / `stop_reason` / `elapsed_ms` / `input_tokens` / `output_tokens` / `text`）
4. `messages.append({"role": "assistant", "content": data["content"]})`
5. `apply_budget(data, budget, messages, log, "chatting")`，`exhausted` 就返回 `"chat"`
6. 有文本 → 终端打印 + `log("chat_text", phase="chatting", chars=len(text), text=text[:2000])`
7. `stop != "tool_use"` → 若 `stop == "max_tokens"` 先 `log("output_truncated", phase="chatting", limit=MAX_TOKENS)`，然后返回 `"chat"`
8. `stop == "tool_use"` → 遍历 `data["content"]` 的 `tool_use` 块：`log("tool_call", phase="chatting", tool=..., args=summarize_args(...))`；名字在 `READ_ONLY_NAMES` 才调 `run_v4_tool(name, args, log=log)`，否则返回 `f"聊天模式不能调用 {name}。只能看文件（list_dir / read_file / search_files）。要改文件请切到「任务」模式。"`；`log_tool_result(log, "chatting", name, output)`；按原顺序追加 `{"type": "tool_result", "tool_use_id": block["id"], "content": output}`；最后 `messages.append({"role": "user", "content": results})`，`continue`

循环结束 → `log("chat_limit", phase="chatting", limit=max_iterations)`，返回 `"chat_limit"`。

`CHAT_SYSTEM` 必须写明：你是本地文件助手；可以看文件但不能创建/修改/移动/删除；不需要看文件就直接回答；用户想改文件时提示切到「任务」模式；回答简短。

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run python -m unittest tests.test_chat_phase -v`
Expected: 11 项 PASS

- [ ] **Step 5: 提交**

```bash
git add src/chat_phase.py tests/test_chat_phase.py
git commit -m "feat(chat): 只读对话循环，4 轮上限"
```

---

### Task 3: 存档增加 `mode` 字段

**Files:**
- Modify: `src/agent/session_store.py:76`
- Test: `tests/test_session_store.py`（新建）

**Interfaces:**
- Produces: `SessionStore.save(*, goal, phase, plan, messages, budget, mode: str = "task")`；payload 增加 `"mode"`；`load()` 返回的 dict 里一定有 `mode`。

- [ ] **Step 1: 写失败的测试**

```python
"""存档：mode 字段要能存能读，旧存档没有它时按 task。"""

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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run python -m unittest tests.test_session_store -v`
Expected: FAIL（`TypeError: save() got an unexpected keyword argument 'mode'`）

- [ ] **Step 3: 改 `SessionStore.save`**

签名加 `mode: str = "task"`，payload 加 `"mode": mode`。文件头「存了哪几样东西」的列表补一行 `mode`。

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run python -m unittest tests.test_session_store -v`
Expected: 2 项 PASS

- [ ] **Step 5: 提交**

```bash
git add src/agent/session_store.py tests/test_session_store.py
git commit -m "feat(store): 存档记录聊天/任务模式"
```

---

### Task 4: Controller 的模式与聊天入口

**Files:**
- Modify: `src/web/controller.py`
- Modify: `tests/test_controller.py`

**Interfaces:**
- Consumes: `chat_phase(messages, budget, log)`、`flatten_messages(messages)`（Task 1–2）、`SessionStore.save(..., mode=...)`（Task 3）
- Produces: `Controller.set_mode(mode: str) -> bool`；`state()["mode"]`；`send()` 在聊天模式下不清空历史；`_chat_turn()`；`PHASES` 含 `"chatting"`

- [ ] **Step 1: 写失败的测试（追加到 `tests/test_controller.py`）**

```python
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
        ctrl_mod.chat_phase = lambda *a, **k: "chat"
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

    def test_set_mode_blocked_while_plan_open(self):
        c = self._new(_tmpdir())
        plan = Plan(goal="整理照片")
        plan.set_tasks(["列目录", "移动"])
        with c._lock:
            c._plan = plan
            c._phase = "executing"
            c._can_resume = True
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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run python -m unittest tests.test_controller -v`
Expected: 新 9 项 FAIL（`AttributeError: 'Controller' object has no attribute 'set_mode'`）

- [ ] **Step 3: 改 `Controller`**

按设计文档 §5 实现：

- `PHASES` 加 `"chatting"`
- `__init__`：`self._mode = "task"`
- `state()` 返回 `"mode": self._mode`
- `set_mode(mode)`：非法值返回 False；`self._running` 或（`self._can_resume and self._plan is not None`）返回 False；同值直接 True；切到 chat 时 `self._messages = flatten_messages(self._messages)`；emit `("mode", mode=...)`；`self._save(self._phase)`
- `send()`：锁内判断不变；锁内取 `mode = self._mode`；chat 分支只 `self._messages.append({"role": "user", "content": text})`，task 分支保持原来的 `_plan = None` / `_messages = []`；锁外 emit 用户消息；chat 走 `_set_phase("chatting")` + 线程 `_chat_turn`，task 走原来的 `_set_phase("planning")` + `_turn`
- `_chat_turn()`：取 `messages` 快照 → `chat_phase(messages, self._budget, self._log.log)` → `_set_phase("idle")` → `_save("idle")`；异常走 `_report`；`finally: _finish()`
- `_save(phase)`：`save(..., mode=self._mode)`
- `_restore()`：`self._mode = "chat" if data.get("mode") == "chat" else "task"`；`phase == "chatting"` 归一成 `"idle"`；`can_resume` 条件不变（不含 chatting）
- `reset()` 不改 mode

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run python -m unittest tests.test_controller -v`
Expected: 全部 PASS（含原有并发 / 恢复 / 坏存档用例）

- [ ] **Step 5: 提交**

```bash
git add src/web/controller.py tests/test_controller.py
git commit -m "feat(web): Controller 支持聊天模式"
```

---

### Task 5: 事件映射（聊天文本、轮次上限、截断文案）

**Files:**
- Modify: `src/web/adapters.py:119-181`
- Modify: `tests/test_adapters.py`

**Interfaces:**
- Consumes: Task 2 的日志事件 `chat_text` / `chat_limit` / `output_truncated`
- Produces: `chat_text` → `message`（`role="assistant"`）；`chat_limit` → `message`；`output_truncated` 文案同时适用于两种模式

- [ ] **Step 1: 写失败的测试**

```python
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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run python -m unittest tests.test_adapters -v`
Expected: 3 项 FAIL（`IndexError` / 文案不含「再发一句」）

- [ ] **Step 3: 改 `WebLog._dispatch`**

- `if event == "plan_text"` 改成 `if event in ("plan_text", "chat_text")`
- 新增 `elif event == "chat_limit"`：`text=f"（这一轮看了 {f.get('limit')} 次文件，先停下；可以直接接着问。）"`
- `output_truncated` 文案改成：「（模型输出被截断：单次上限 N tokens。想接着说就再发一句；任务模式下也可以点「继续」。想一次说更多就调大 ARK_MAX_TOKENS 再启动。）」

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run python -m unittest tests.test_adapters -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add src/web/adapters.py tests/test_adapters.py
git commit -m "feat(web): 聊天文本与轮次上限进事件流"
```

---

### Task 6: HTTP 接口 `POST /api/mode`

**Files:**
- Modify: `src/web/server.py:215-245`
- Modify: `tests/test_server.py`

**Interfaces:**
- Consumes: `Controller.set_mode(mode)`（Task 4）
- Produces: `POST /api/mode {"mode": "task"|"chat"}` → `200 {"ok": true, "mode": ...}` / `400` 参数非法 / `409` 不能切

- [ ] **Step 1: 写失败的测试**

```python
def test_set_mode(self):
    status, data = self._post("/api/mode", {"mode": "chat"})
    self.assertEqual(status, 200)
    self.assertEqual(data["mode"], "chat")
    status, body = self._get("/api/state")
    self.assertEqual(json.loads(body)["mode"], "chat")

def test_bad_mode_is_400(self):
    status, data = self._post("/api/mode", {"mode": "voice"})
    self.assertEqual(status, 400)
    self.assertIn("error", data)

def test_state_has_mode(self):
    status, body = self._get("/api/state")
    self.assertEqual(json.loads(body)["mode"], "task")
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run python -m unittest tests.test_server -v`
Expected: 3 项 FAIL（404）

- [ ] **Step 3: 加路由**

在 `/api/resume` 之前加：`mode` 不在 `("task", "chat")` → 400「mode 只能是 task 或 chat」；`controller.set_mode(mode)` 为 False → 409「现在不能切模式：正在跑，或还有没做完的计划（先点「继续」或「新建」）」；成功 → `{"ok": True, "mode": mode}`。

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run python -m unittest tests.test_server -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add src/web/server.py tests/test_server.py
git commit -m "feat(web): POST /api/mode 切换聊天/任务"
```

---

### Task 7: 前端模式开关与「转成任务」

**Files:**
- Modify: `src/web/static/index.html`
- Modify: `src/web/static/style.css`
- Modify: `src/web/static/app.js`

**Interfaces:**
- Consumes: `state.mode`、`POST /api/mode`（Task 4/6）
- Produces: 顶栏 `#modeswitch`（两个 `button.mode[data-mode]`）、`#btn-promote`、`#empty-task` / `#empty-chat`；`applyMode(mode)`；`switchMode(next)`

- [ ] **Step 1: 改 HTML**

- `brand` 之后加：

```html
<div class="modeswitch" id="modeswitch">
  <button class="mode" data-mode="task" type="button">任务</button>
  <button class="mode" data-mode="chat" type="button">聊天</button>
</div>
```

- `btn-resume` 之后加 `<button class="btn ghost hidden" id="btn-promote" type="button">转成任务</button>`
- `#empty` 内部改成两个块：`#empty-task`（现有三段文案）与 `#empty-chat.hidden`（「问点什么，或者让我看看某个文件 / 目录」+ 例子 + 「聊天模式只能看文件，不能改；要改文件点右上角「转成任务」」）

- [ ] **Step 2: 改 CSS**

- `.modeswitch`：`display:flex; border:1px solid var(--line); border-radius:8px; overflow:hidden;`
- `.modeswitch .mode`：透明底、`font-size:13px`、`padding:5px 12px`、`color:var(--muted)`、`cursor:pointer`
- `.modeswitch .mode.active`：`background:#1c2330; color:var(--text);`
- `.modeswitch .mode:disabled`：`opacity:.45; cursor:not-allowed;`
- `body.mode-chat .plan-panel { display: none; }`
- `.badge[data-phase="chatting"]`：蓝色（和 `executing` 同色）

- [ ] **Step 3: 改 JS**

- `PHASE_TEXT` 加 `chatting: "对话中"`
- 顶部 `let mode = "task";`
- `applyMode(m)`：设置 `mode`；`document.body.classList.toggle("mode-chat", mode === "chat")`；两个模式按钮切 `active`；切 `#empty-task` / `#empty-chat` 的 `hidden`；`#btn-promote` 只在聊天模式显示；调 `syncComposer()`
- `applyState(s)` 里：`applyMode(s.mode)`；模式按钮 `disabled = s.running`
- `switchMode(next)`：同值直接返回；POST `/api/mode`；非 2xx 把 `data.error` 写进 `bannerNote` 并 `renderBanner()`；成功 `applyMode(next)`
- 两个模式按钮的 click → `switchMode(btn.dataset.mode)`
- `#btn-promote` click：取 `stream.querySelectorAll(".msg.user")` 最后一条的 `textContent` → `switchMode("task")` → 成功则 `input.value = text`、`autoGrow()`、`input.focus()`（**不发送**）
- `syncComposer()` 空闲占位：chat 用「随便问…（Enter 发送，Shift+Enter 换行）」，task 保持原文案

- [ ] **Step 4: 静态检查**

Run: `node --check src/web/static/app.js`
Expected: 无输出（语法正确）

- [ ] **Step 5: 浏览器验证（不需要模型）**

启动服务后打开页面：

1. 点「聊天」→ 右侧「计划」面板消失、按钮高亮、输入框占位变成「随便问…」、空状态换成聊天文案
2. 刷新页面 → 仍是聊天模式（来自 `state.mode`）
3. 点「任务」→ 计划面板回来
4. 控制台零报错

- [ ] **Step 6: 提交**

```bash
git add src/web/static/index.html src/web/static/style.css src/web/static/app.js
git commit -m "feat(web): 聊天模式开关与转成任务"
```

---

### Task 8: 文档、全量测试与真实冒烟

**Files:**
- Modify: `README.md`（Web 版章节后加「聊天模式」）
- Modify: `docs/notes/web-acceptance.md`（追加聊天模式验收表）

**Interfaces:** 无新代码接口。

- [ ] **Step 1: 补 README**

写清：怎么切、聊天能做什么（只读三工具）、不能做什么（不能写、不能删、不能跑命令）、4 轮上限、预算共用、想改文件用「转成任务」、聊天历史与任务共用一份存档。

- [ ] **Step 2: 全量单元测试**

Run: `uv run python -m unittest discover -t . -s tests -v`
Expected: 全部 PASS（原 65 项 + 新增约 21 项）

- [ ] **Step 3: 真实冒烟（聊天读文件）**

起服务后跑一个临时脚本（放临时目录，不进仓库）：

1. `POST /api/reset`
2. `POST /api/mode {"mode": "chat"}`
3. `POST /api/message {"text": "D:\\zjy\\AI\\src 下有哪些 .py 文件？挑三个说说它们各自干什么。"}`
4. 轮询 `/api/events`：断言出现 `tool_call`（`list_dir` 或 `search_files`）、出现 `assistant` 消息、**没有** `pending` 事件、`phase` 最终回到 `idle`
5. 断言 `GET /api/state` 的 `mode == "chat"`、`tasks == []`

Expected: 有工具调用、有回答、零确认卡。

- [ ] **Step 4: 手动验收（按设计 §8）**

逐条记录到 `docs/notes/web-acceptance.md`：9 条里至少覆盖 1–7（8 是回归、9 是全量测试）。每条写「怎么做的 / 看到什么」。

- [ ] **Step 5: 提交**

```bash
git add README.md docs/notes/web-acceptance.md
git commit -m "docs: 聊天模式说明与验收记录"
```

---

## 完成标准

- `uv run python -m unittest discover -t . -s tests -v` 全绿
- 浏览器里能在两种模式间切换，聊天无确认卡、无计划面板，刷新/重启后模式与历史保留
- 聊天中模型调写工具被拒绝，磁盘无变化
- 真实模型完成一次「聊天里读文件并回答」
- 全部改动已提交，**未 push**
