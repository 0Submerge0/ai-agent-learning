# 本地 Agent Web 版 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 V0–V6 的 agent 能在浏览器里跑起来：对话、真实改 D/E 盘文件、看得见计划与每一步、写操作要人点确认。

**Architecture:** 标准库 `ThreadingHTTPServer` 提供 HTTP + 静态页；agent 跑在单个后台线程里，通过 `WebAsk`（替代 `input`）和 `WebLog`（转发既有结构化日志）与前端交换事件；前端每 700ms 轮询增量事件。agent 核心只改 4 处「把内容交出来」的地方。

**Tech Stack:** Python 3.14 标准库（`http.server` / `json` / `threading` / `unittest`）+ `requests`；前端原生 HTML/CSS/JS，无构建。

**Spec:** `docs/superpowers/specs/2026-11-25-web-agent-design.md`

## Global Constraints

- 只允许标准库 + `requests`，不得引入任何第三方包（含 pytest；测试用 `unittest`）。
- 前端不得使用 npm / 打包 / 框架。
- 可写范围仅 `D:\` 与 `E:\`；`C:\` 必须被拒绝。
- 没有删除工具，这一条是不变量。
- `ARK_API_KEY` 只从环境变量读，任何输出不得打印它。
- 所有对 `Plan` / `messages` / 事件队列的读写必须持同一把 `RLock`。
- 终端里跑测试用 `uv run python -m unittest ...`（无 `pytest`）。

## Review Focus

- **`C:\` 路径**：任何工具收到 `C:\Windows\x.txt` 必须报「越界」而不是尝试写入。由 Task 1 的测试钉住。
- **相对路径跨盘**：`E:\` 下的文件被 `rel()` 显示后，模型复述回来必须仍指向 `E:\`。由 Task 1 的测试钉住。
- **覆盖已有文件**：必须先生成 `.bak` 再写，且旧 `.bak` 不被覆盖。由 Task 3 的测试钉住。
- **确认超时**：没人点按钮时按「拒绝」处理，绝不能默认放行。由 Task 6 的测试钉住。
- **重启后不自动写盘**：`phase=executing` 恢复后必须停在等人点「继续」。由 Task 7 的测试钉住。

---

## File Structure

| 文件 | 职责 |
|---|---|
| `src/agent/sandbox.py`（改） | 多 root 路径校验 + 带盘符的相对显示 |
| `src/agent/tools.py`（改） | `run_tool` 把写操作预览拼进 `ask` 的 prompt |
| `src/agent/tools_v4.py`（改） | 同上；`write_file` 覆盖前备份；`search_files` 改按 root |
| `src/v5_planner.py`（改） | `approve_plan` 把计划渲染进 prompt；日志补 `text`；拒绝时保留历史 |
| `src/web/events.py`（新） | 线程安全事件总线（`seq` 单调递增） |
| `src/web/adapters.py`（新） | `WebAsk` / `WebLog` |
| `src/web/controller.py`（新） | turn 线程、计划命令、恢复 |
| `src/web/server.py`（新） | HTTP 路由 + 静态文件 |
| `src/web/static/{index.html,style.css,app.js}`（新） | 页面 |
| `tests/test_*.py`（新） | `unittest` 用例 |

---

## Task 1: sandbox 支持 D/E 两个根

**Files:**
- Modify: `src/agent/sandbox.py`
- Test: `tests/test_sandbox.py`（新建）

**Interfaces:**
- Produces:
  - `ALLOWED_ROOTS: list[Path]`
  - `DENY_PREFIXES: tuple[str, ...]`
  - `DEFAULT_ROOT: Path`（= `D:\`）
  - `safe_path(path: str, must_exist: bool = False, root: Path | None = None) -> Path`
  - `rel(p: Path) -> str` → 带盘符正斜杠形式，如 `D:/照片/a.png`

- [ ] **Step 1: 写失败测试** `tests/test_sandbox.py`

```python
import unittest
from pathlib import Path
from src.agent.sandbox import safe_path, rel, DEFAULT_ROOT

class TestSafePath(unittest.TestCase):
    def test_d_drive_allowed(self):
        self.assertEqual(safe_path("D:/zjy/AI/workspace"), Path("D:/zjy/AI/workspace").resolve())

    def test_e_drive_allowed(self):
        p = safe_path("E:/any/path", must_exist=False)
        self.assertTrue(str(p).upper().startswith("E:"))

    def test_c_drive_rejected(self):
        with self.assertRaises(ValueError):
            safe_path("C:/Windows/test.txt", must_exist=False)

    def test_relative_uses_default_root(self):
        self.assertEqual(safe_path("tmp"), (DEFAULT_ROOT / "tmp").resolve())

    def test_relative_uses_given_root(self):
        self.assertEqual(safe_path("tmp", root=Path("E:/")), (Path("E:/") / "tmp").resolve())

    def test_rel_keeps_drive(self):
        self.assertEqual(rel(Path("E:/照片/截图/a.png")), "E:/照片/截图/a.png")
```

- [ ] **Step 2: 跑测试，确认失败**

Run: `uv run python -m unittest tests.test_sandbox -v`
Expected: `ImportError: cannot import name 'DEFAULT_ROOT'`

- [ ] **Step 3: 实现**

`sandbox.py` 改动要点：
- `ALLOWED_ROOTS = [Path("D:/"), Path("E:/")]`，`DEFAULT_ROOT = ALLOWED_ROOTS[0]`
- `DENY_PREFIXES = ("$recycle.bin", "system volume information", "config.msi")`（比较时用小写）
- `safe_path`：`p.is_absolute()` 为真就用 `p`，否则拼 `(root or DEFAULT_ROOT)`；`resolve()`；再逐个 root 做 `is_relative_to`，任一通过即可；最后检查 lstat 前缀黑名单（用 `as_posix().lower()` 判断路径中任一段）。
- `rel(p)`：直接返回 `p.resolve().as_posix()`；若不是绝对路径则先 `resolve()`。

- [ ] **Step 4: 跑测试**

Run: `uv run python -m unittest tests.test_sandbox -v`  Expected: 6 项 PASS

- [ ] **Step 5: 回归既有工具**

Run: `uv run python -c "from src.agent.tools import list_dir; print(list_dir('.'))"`
Expected: 打印 `D:\` 下前若干项（不再报 workspace 相关错误）

- [ ] **Step 6: Commit**

```bash
git add src/agent/sandbox.py tests/test_sandbox.py
git commit -m "feat(sandbox): 支持 D/E 双根，rel 带盘符"
```

---

## Task 2: `run_tool` 把预览交给 ask

**Files:**
- Modify: `src/agent/tools.py`（`run_tool` 内部，约 171–205 行）
- Test: `tests/test_tools_prompt.py`（新建）

**Interfaces:**
- Consumes: `describe_write(name, args) -> str`（已存在）
- Produces: `ask` 收到的字符串 = `describe_write(...)` + `"\n执行? (y/N) "`

- [ ] **Step 1: 写失败测试**

```python
import unittest
from src.agent.tools import run_tool

class TestAskPrompt(unittest.TestCase):
    def test_prompt_contains_preview(self):
        seen = {}
        def fake_ask(prompt):
            seen["p"] = prompt
            return "n"
        run_tool("mkdir", {"path": "D:/__t_should_not_exist"}, ask=fake_ask)
        self.assertIn("D:/__t_should_not_exist", seen["p"])
        self.assertIn("y/N", seen["p"])
```

- [ ] **Step 2: 跑测试确认失败**
Run: `uv run python -m unittest tests.test_tools_prompt -v`  Expected: 断言失败（prompt 里没有路径）

- [ ] **Step 3: 实现**
把 `run_tool` 里 `answer = ask("执行? (y/N) ")` 改成先 `preview = describe_write(name, args)`，再 `answer = ask(preview + "\n执行? (y/N) ")`。答 `n` 时的返回文案保持原样。

- [ ] **Step 4: 跑测试**  Expected: PASS
- [ ] **Step 5: Commit**

```bash
git add src/agent/tools.py tests/test_tools_prompt.py
git commit -m "feat(tools): 确认提示带上写操作预览"
```

---

## Task 3: `tools_v4` 三项改造

**Files:**
- Modify: `src/agent/tools_v4.py`
- Test: `tests/test_tools_v4.py`（新建）

**Interfaces:**
- Consumes: Task 1 的 `safe_path`、`rel`
- Produces:
  - `write_file(...)` 覆盖前生成 `Path(str(target) + ".bak")`；若已存在则改用 `.bak.<YYYYmmdd-HHMMSS>`
  - `search_files` 使用 `safe_path(root)` 而不是 `WORKSPACE`
  - `run_tool_v4`（V4 版）的 ask prompt 同 Task 2

- [ ] **Step 1: 写失败测试**

```python
import unittest, tempfile, os
from pathlib import Path
from src.agent.tools_v4 import write_file

class TestBackup(unittest.TestCase):
    def test_backup_created(self):
        d = Path(tempfile.mkdtemp(dir="D:/"))
        f = d / "a.txt"; f.write_text("old", encoding="utf-8")
        write_file(str(f), "new", overwrite=True, ask=lambda p: "y")
        self.assertEqual(f.read_text(encoding="utf-8"), "new")
        self.assertEqual((d / "a.txt.bak").read_text(encoding="utf-8"), "old")

    def test_second_overwrite_keeps_old_bak(self):
        d = Path(tempfile.mkdtemp(dir="D:/"))
        f = d / "b.txt"; f.write_text("v1", encoding="utf-8")
        write_file(str(f), "v2", overwrite=True, ask=lambda p: "y")
        write_file(str(f), "v3", overwrite=True, ask=lambda p: "y")
        self.assertEqual((d / "b.txt.bak").read_text(encoding="utf-8"), "v1")
        self.assertEqual(len(list(d.glob("b.txt.bak.*"))), 1)
```

- [ ] **Step 2: 跑测试确认失败** Expected: `TypeError`/`AssertionError`
- [ ] **Step 3: 实现** 三项分别改；`.bak` 逻辑放在「用户点了 y 之后、真正写之前」。
- [ ] **Step 4: 跑测试** Expected: PASS
- [ ] **Step 5: Commit**
```bash
git add src/agent/tools_v4.py tests/test_tools_v4.py
git commit -m "feat(tools-v4): 覆盖前备份 + 搜索按根 + 确认预览"
```

---

## Task 4: V5 把计划交出去

**Files:**
- Modify: `src/v5_planner.py`（`approve_plan`；两处 `log("plan_text"...)`；`run_repl` 里计划被拒的分支）
- Test: `tests/test_approve_plan.py`（新建）

**Interfaces:**
- Produces: `approve_plan(plan, ask)` → `ask` 收到的字符串包含 `plan.render()` 全文与 `"y/N"`
- Produces: 事件 `plan_text` / `model_response` 增加 `text` 字段（超过 2000 字符截断）

- [ ] **Step 1: 写失败测试**

```python
import unittest
from src.agent.plan import Plan
from src.v5_planner import approve_plan

class TestApprovePlan(unittest.TestCase):
    def test_prompt_contains_plan(self):
        plan = Plan(); plan.set_tasks(["列出目录", "按月份分组"])
        seen = {}
        def fake_ask(prompt):
            seen["p"] = prompt
            return "y"
        self.assertTrue(approve_plan(plan, ask=fake_ask))
        self.assertIn("按月份分组", seen["p"])
        self.assertIn("y/N", seen["p"])

    def test_default_is_reject(self):
        plan = Plan(); plan.set_tasks(["x"])
        self.assertFalse(approve_plan(plan, ask=lambda p: ""))
```

- [ ] **Step 2: 跑测试确认失败** Expected: `AssertionError`（prompt 里没有任务标题）
- [ ] **Step 3: 实现**
  - `approve_plan`：保留 `print(plan.render())`，把 ask 调用改成 `ask(plan.render() + "\n批准这个计划? (y/N) ")`。
  - `plan_text` / `model_response` 的日志调用增加 `text=text[:2000]`。
  - 计划被拒的分支：`save_session(...)` 的 `messages` 传当前 `messages` 而不是 `[]`（`plan` 仍传 `None`）。
- [ ] **Step 4: 跑测试** Expected: PASS
- [ ] **Step 5: 跑一遍 V6 冒烟（不调模型）**
Run: `uv run python -c "import src.v5_planner as m; print('import ok')"` Expected: `import ok`
- [ ] **Step 6: Commit**

---

## Task 5: 事件总线

**Files:** Create `src/web/__init__.py`, `src/web/events.py`; Test `tests/test_events.py`

**Interfaces:**
- Produces:
  - `class EventBus: def emit(self, type_: str, **fields) -> int`
  - `def since(self, after: int) -> list[dict]`（每条带 `seq`）
  - `def snapshot(self) -> list[dict]`、`def clear(self) -> None`

- [ ] **Step 1: 写失败测试**：`emit` 两次后 `since(0)` 返回 2 条且 `seq` 为 1、2；`since(1)` 返回 1 条；`snapshot()` 与 `since(0)` 等长。
- [ ] **Step 2: 跑测试确认失败**（模块不存在）
- [ ] **Step 3: 实现**：`threading.Lock` + list，`emit` 里自增 `_seq`，返回新 seq。
- [ ] **Step 4: 跑测试** Expected: PASS
- [ ] **Step 5: Commit**

---

## Task 6: WebAsk / WebLog

**Files:** Create `src/web/adapters.py`; Test `tests/test_adapters.py`

**Interfaces:**
- Produces:
  - `class WebAsk: __init__(self, bus, timeout=600); def __call__(self, prompt: str) -> str; def resolve(self, rid: str, decision: str) -> bool; def wait_turn(self) -> None`
  - `class WebLog: __init__(self, bus, file_log=None); def log(self, event: str, **fields) -> None`

- [ ] **Step 1: 写失败测试**

```python
import threading, unittest
from src.web.adapters import WebAsk
from src.web.events import EventBus

class TestWebAsk(unittest.TestCase):
    def test_resolve_yes(self):
        bus = EventBus(); ask = WebAsk(bus, timeout=5)
        out = {}
        t = threading.Thread(target=lambda: out.update(v=ask("写 a.txt?")))
        t.start()
        ev = bus.since(0)[0]
        self.assertEqual(ev["type"], "pending")
        ask.resolve(ev["id"], "yes")
        t.join(3)
        self.assertEqual(out["v"], "y")
        self.assertEqual(bus.since(0)[-1]["type"], "pending_clear")

    def test_timeout_is_reject(self):
        bus = EventBus(); ask = WebAsk(bus, timeout=0.2)
        self.assertEqual(ask("x?"), "n")
```

- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现**：`__call__` 生成 `rid`（`uuid4().hex[:12]`），`emit("pending", id=rid, kind=..., title=..., body=prompt)`，`self._event = threading.Event()`，`wait(timeout)`；超时按 `n` 并在 `pending_clear` 里 `decision="timeout"`。`kind` 由 prompt 首行是否含「计划」判断。
- [ ] **Step 4: 跑测试** Expected: PASS 且总耗时 < 1s
- [ ] **Step 5: Commit**

---

## Task 7: Controller

**Files:** Create `src/web/controller.py`; Test `tests/test_controller.py`

**Interfaces:**
- Produces:
  - `class Controller: __init__(self, root: Path = DEFAULT_ROOT, sessions_dir=None, logs_dir=None)`
  - `def state(self) -> dict` → `{phase, goal, tasks, messages, pending, seq, running, budget}`
  - `def send(self, text: str) -> bool`（已在跑返回 False）
  - `def confirm(self, rid: str, decision: str) -> bool`
  - `def plan_action(self, action: str, task_id: int | None = None, title: str = "") -> bool`
  - `def resume(self) -> bool`
  - `def reset(self) -> None`

- [ ] **Step 1: 写失败测试**（不调模型，用假 phase 注入）
  - `test_second_send_while_running_returns_false`：把 `self._phase_runner` 替换成 `lambda: time.sleep(0.5)`，连续 `send` 两次，第二次为 `False`
  - `test_resume_executing_does_not_autostart`：写一个 `phase=executing` 的存档，`Controller()` 后 `state()["running"]` 为 `False`，且 `state()["can_resume"]` 为 `True`
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现**
  - `_lock = threading.RLock()`；`_bus = EventBus()`；`_file_log = SessionLogger(...)`
  - `_run_turn(text)`：`planning_phase` → 若 plan 为 None 收尾；`approve_plan(plan, ask=web_ask)` → 否则 `phase="rejected"` + `save_session`（带 messages）→ 否则 `execution_phase(..., ask=web_ask, soft_landing=True, max_iterations=iterations_for(plan))`
  - `_run_turn` 全程 `try/except ModelError` → `emit("error", ...)`；`finally` → `emit("turn_end")`、`running=False`
  - `resume()`：从 `sessions/` 读最新存档，按 spec §11 的表处理：`awaiting_approval` → 递一个合成 pending（`plan-<name>`，body 为 `plan.render()`）；`executing` → `state()["can_resume"]=True`，`resume()` 才启动线程
  - `plan_action`：直接改 `self._plan`（`skip`/`retry`/`add`/`rm`/`edit`），持锁，然后 `emit("plan", tasks=...)`
- [ ] **Step 4: 跑测试** Expected: PASS
- [ ] **Step 5: Commit**

---

## Task 8: HTTP 服务

**Files:** Create `src/web/server.py`; Test `tests/test_server.py`

**Interfaces:**
- Produces: `def make_server(controller, port: int = 8765) -> ThreadingHTTPServer`；`def main() -> None`

- [ ] **Step 1: 写失败测试**：起服务在随机端口，`GET /api/state` 返回 200 且 JSON 含 `phase`；`GET /api/events?after=0` 返回 `{"events": [...]}`
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现**
  - 路由表：`/`、`/static/*`、`/api/state`、`/api/events`、`/api/message`、`/api/confirm`、`/api/plan`、`/api/reset`
  - `POST /api/message` 在 `send()` 返回 False 时回 409
  - 静态文件必须做路径校验（`is_relative_to(static_dir)`）
  - 只绑 `127.0.0.1`
  - 启动时打印 `http://127.0.0.1:<port>`，并提示 `ARK_API_KEY` 缺失要在页面上报错而不是崩溃
- [ ] **Step 4: 跑测试** Expected: PASS
- [ ] **Step 5: Commit**

---

## Task 9: 页面

**Files:** Create `src/web/static/{index.html,style.css,app.js}`

**Interfaces:**
- Consumes: `/api/state`、`/api/events?after=`、`/api/message`、`/api/confirm`、`/api/plan`

- [ ] **Step 1: 写 `index.html`**：顶部条（状态徽章 / 预算 / 新建）、主区（对话流 + 输入框）、右栏（计划 + 执行流水）
- [ ] **Step 2: 写 `style.css`**：按 spec §10 的配色与层级；工具行默认折叠；`prefers-reduced-motion` 下不动画
- [ ] **Step 3: 写 `app.js`**：700ms 轮询、增量渲染、`pending` 卡片按钮、计划行「跳过/重试」、断线时顶部显示「已断开，重连中」
- [ ] **Step 4: 手动验证**：`uv run python src/web/server.py` → 打开页面 → 确认布局与 mockup B 一致、输入框在无待确认时可用
- [ ] **Step 5: Commit**

---

## Task 10: 验收

- [ ] 逐条跑 spec §13 的 7 条验收，记录结果到 `docs/notes/web-acceptance.md`
- [ ] 全量 `uv run python -m unittest discover -t . -s tests -v` 必须全绿
- [ ] `git add docs/notes/web-acceptance.md && git commit -m "docs: Web 版验收记录"`
- [ ] `git push origin master`
