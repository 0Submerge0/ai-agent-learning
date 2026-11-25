"""Web 版的「大脑接线」：把 V5/V6 的阶段函数接到 HTTP 上。

════════════════════════════════════════════════════════════
【这个文件要解决的问题】
V5/V6 是一个 REPL：读一行、跑一轮、再读一行。
网页里没有「一行一行读」——浏览器随时可能发请求，
而且 agent 一跑就是几十秒。

所以这里做三件事：
1. 把一个 turn 放进后台线程，HTTP 线程永远不阻塞
2. 用一把锁保护三份共享状态（事件队列 / Plan / messages）
3. 把「阶段」翻译成页面能显示的状态机
════════════════════════════════════════════════════════════
"""

import threading
from pathlib import Path

from agent.budget import Budget
from agent.plan import Plan
from agent.session_store import SessionStore
from agent.sandbox import DEFAULT_ROOT
from agent.logger import SessionLogger

from v5_planner import approve_plan, execution_phase, planning_phase
from v6_control import iterations_for

from web.adapters import WebAsk, WebLog
from web.events import EventBus

# 页面能看到的阶段。和存档里的 phase 是同一套词，避免两套状态机对不上。
# 「error」是 Web 版新增的：终端里一次调用失败还能继续敲下一行，
# 页面上如果阶段停在 planning，用户会以为它还在想，所以必须有个明确的落脚点。
PHASES = ("idle", "planning", "awaiting_approval", "executing", "done", "rejected", "error")


class Controller:
    def __init__(self, root: Path | None = None, sessions_dir: Path | None = None,
                 logs_dir: Path | None = None):
        self._lock = threading.RLock()
        self._root = Path(root) if root else DEFAULT_ROOT

        self._bus = EventBus()
        self._ask = WebAsk(self._bus)
        self._log = WebLog(self._bus, None, plan_getter=self._plan_snapshot)

        self._file_log = SessionLogger(logs_dir) if logs_dir else SessionLogger()
        self._log._file = self._file_log

        self._sessions_dir = sessions_dir
        # 不传 sessions_dir 就用 SessionStore 的默认目录（仓库下的 sessions/）。
        self._store = SessionStore(sessions_dir=sessions_dir) if sessions_dir else SessionStore()

        self._budget = Budget()
        self._plan: Plan | None = None
        self._messages: list = []
        self._goal = ""
        self._phase = "idle"
        self._running = False
        self._can_resume = False

        self._restore()

    # ── 对外：HTTP 层只调这些 ────────────────────────────────

    def state(self) -> dict:
        with self._lock:
            return {
                "phase": self._phase,
                "goal": self._goal,
                "tasks": self._plan_snapshot()["tasks"],
                "running": self._running,
                "can_resume": self._can_resume,
                "awaiting_confirm": self._ask.is_waiting,
                "seq": self._bus.last_seq(),
                "root": str(self._root),
                "budget": {
                    "used": self._budget.used,
                    "max": self._budget.max_tokens,
                },
            }

    def send(self, text: str) -> bool:
        text = (text or "").strip()
        if not text:
            return False
        with self._lock:
            if self._running:
                return False  # HTTP 层翻译成 409
            self._running = True
            self._can_resume = False
            self._goal = text
            self._plan = None
            self._messages = []

        self._bus.emit("message", role="user", text=text)
        self._set_phase("planning")
        threading.Thread(target=self._turn, args=(text,), daemon=True).start()
        return True

    def confirm(self, rid: str, decision: str) -> bool:
        return self._ask.resolve(rid, decision)

    def events(self, after: int = 0) -> list[dict]:
        """给 HTTP 层的增量拉取。seq 大于 after 的全部返回。"""
        return self._bus.since(after)

    def plan_action(self, action: str, task_id: int | None = None, title: str = "") -> bool:
        with self._lock:
            if self._plan is None:
                return False
            try:
                if action == "skip":
                    self._plan.skip(int(task_id))
                elif action == "retry":
                    self._plan.retry(int(task_id))
                elif action == "add":
                    self._plan.add(title or "新任务")
                elif action == "rm":
                    self._plan.remove(int(task_id))
                elif action == "edit":
                    self._plan.rename(int(task_id), title or "")
                else:
                    return False
            except Exception as exc:
                self._bus.emit("error", message=f"改计划失败：{exc}")
                return False
            snap = self._plan_snapshot()
            phase = self._phase

        self._bus.emit("plan", **snap)
        self._save(phase)
        return True

    def resume(self) -> bool:
        """从存档继续。永远要人点一下才走——不自动开始写盘。"""
        with self._lock:
            if self._running or self._plan is None:
                return False
            self._running = True
            self._can_resume = False
            need_approval = self._phase == "awaiting_approval"
            self._messages = self._load_messages()

        threading.Thread(target=self._continue, args=(need_approval,), daemon=True).start()
        return True

    def close(self) -> None:
        """退出时把文件日志关掉。不关的话 Windows 上文件会被占住。"""
        try:
            self._file_log.close()
        except Exception:
            pass

    def reset(self) -> bool:
        with self._lock:
            if self._running:
                return False
            self._bus.clear()
            self._plan = None
            self._messages = []
            self._goal = ""
            self._phase = "idle"
            self._can_resume = False
            self._budget = Budget()
            self._store = SessionStore(sessions_dir=self._sessions_dir) if self._sessions_dir else SessionStore()
        self._bus.emit("phase", phase="idle")
        return True

    # ── 一个 turn 的两种入口 ────────────────────────────────

    def _turn(self, goal: str) -> None:
        try:
            plan, messages = planning_phase(goal, self._budget, self._log.log)
            with self._lock:
                self._plan = plan
                self._messages = messages
            if plan is None:
                self._set_phase("idle")
                return

            self._bus.emit("plan", **self._plan_snapshot())
            self._set_phase("awaiting_approval")
            self._save("awaiting_approval")

            # 第一道闸门：计划本身
            if not approve_plan(plan, ask=self._ask):
                self._bus.emit("message", role="assistant",
                               text="（计划未批准，已放弃；磁盘没有任何变化）")
                self._set_phase("rejected")
                self._save("rejected")
                return

            self._execute()
        except Exception as exc:
            self._report(exc)
        finally:
            self._finish()

    def _continue(self, need_approval: bool) -> None:
        try:
            if need_approval:
                with self._lock:
                    plan = self._plan
                if plan is None or not approve_plan(plan, ask=self._ask):
                    self._set_phase("rejected")
                    self._save("rejected")
                    return
            self._execute()
        except Exception as exc:
            self._report(exc)
        finally:
            self._finish()

    def _execute(self) -> None:
        with self._lock:
            plan, messages, goal = self._plan, self._messages, self._goal
        self._set_phase("executing")
        self._save("executing")
        phase = execution_phase(
            goal, plan, messages, self._budget, self._store, self._log.log,
            ask=self._ask,
            max_iterations=iterations_for(plan),
            soft_landing=True,
        )
        # 执行阶段停回 "executing" 只有两种原因：转满轮次 / 预算或输出被截断。
        # 两种都不是「做完了」，所以必须让页面出现「继续」按钮——
        # 否则界面会停在「执行中」，但后台其实已经停了，用户没有出路。
        if phase == "executing":
            with self._lock:
                self._can_resume = True
        self._set_phase(phase)
        self._save(phase)

    def _finish(self) -> None:
        with self._lock:
            self._running = False
            ok = self._phase != "error"
        self._bus.emit("turn_end", ok=ok)

    def _report(self, exc: Exception) -> None:
        # 先把阶段落到 error，再报错：这样前端刷新一次也不会一直显示「规划中」。
        self._set_phase("error")
        # 这里不能把 key 打出来：ModelError 的信息里已经做过打码，
        # 但其他异常仍可能是任意文本，所以只取类型 + 内容。
        self._bus.emit("error", message=f"{type(exc).__name__}: {exc}")

    # ── 内部小工具 ─────────────────────────────────────────

    def _set_phase(self, phase: str) -> None:
        with self._lock:
            self._phase = phase
        self._bus.emit("phase", phase=phase)

    def _plan_snapshot(self) -> dict:
        with self._lock:
            if self._plan is None:
                return {"tasks": []}
            return {
                "tasks": [
                    {"id": t.id, "title": t.title, "status": t.status} for t in self._plan.tasks
                ],
                "progress": self._plan.progress_text(),
            }

    def _save(self, phase: str) -> None:
        try:
            with self._lock:
                self._store.save(
                    goal=self._goal,
                    phase=phase,
                    plan=self._plan,
                    messages=self._messages,
                    budget=self._budget,
                )
        except Exception as exc:
            self._bus.emit("error", message=f"存档失败：{exc}")

    def _load_messages(self) -> list:
        try:
            data = SessionStore.load(self._store.path)
            return data.get("messages") or []
        except Exception:
            return []

    def _restore(self) -> None:
        """启动时读最近一次存档。只恢复现场，不自动续跑。"""
        latest = SessionStore.latest(self._sessions_dir) if self._sessions_dir else SessionStore.latest()
        if latest is None:
            return
        try:
            data = SessionStore.load(latest)
        except Exception as exc:
            self._bus.emit("error", message=f"存档读取失败：{exc}")
            return

        self._store.adopt(latest)
        with self._lock:
            self._goal = data.get("goal") or ""
            self._phase = data.get("phase") or "idle"
            self._messages = data.get("messages") or []
            plan_data = data.get("plan")
            if plan_data:
                self._plan = Plan.from_dict(plan_data)
            try:
                self._budget.restore(data.get("budget") or {})
            except Exception:
                pass

        self._emit_history(self._messages)
        if self._plan is not None:
            self._bus.emit("plan", **self._plan_snapshot())
        self._bus.emit("phase", phase=self._phase)

        # 只有「执行中」才值得提示继续；另外两种（待批准）靠 resume() 重发确认卡片。
        self._can_resume = self._phase in ("executing", "awaiting_approval") and self._plan is not None

    def _emit_history(self, messages: list) -> None:
        """把存档里的历史还原成消息事件，避免刷新后页面空白。"""
        for m in messages:
            role = m.get("role")
            content = m.get("content")
            if isinstance(content, str):
                if content.strip():
                    self._bus.emit("message", role=role, text=content[:2000], restored=True)
            elif isinstance(content, list):
                text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
                if text.strip():
                    self._bus.emit("message", role=role, text=text[:2000], restored=True)
