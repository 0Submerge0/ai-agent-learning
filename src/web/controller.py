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
import uuid
from pathlib import Path

from agent.budget import Budget
from agent.plan import Plan
from agent.session_store import SessionStore
from agent.sandbox import DEFAULT_ROOT
from agent.logger import SessionLogger

from chat_phase import chat_phase, flatten_messages
from v5_planner import approve_plan, execution_phase, planning_phase
from v6_control import iterations_for

from web.adapters import WebAsk, WebLog
from web.events import EventBus

# 页面能看到的阶段。和存档里的 phase 是同一套词，避免两套状态机对不上。
# 「error」是 Web 版新增的：终端里一次调用失败还能继续敲下一行，
# 页面上如果阶段停在 planning，用户会以为它还在想，所以必须有个明确的落脚点。
PHASES = ("idle", "planning", "awaiting_approval", "executing", "done", "rejected", "error", "chatting")


class Controller:
    def __init__(self, root: Path | None = None, sessions_dir: Path | None = None,
                 logs_dir: Path | None = None):
        self._lock = threading.RLock()
        self._root = Path(root) if root else DEFAULT_ROOT
        # 每次启动一个新的实例标识。前端靠它发现「服务重启了」：
        # 重启后 EventBus 的 seq 从 1 重新开始，页面若还拿着旧的 lastSeq，
        # 会一直拉到空列表，看起来就是「页面卡住不动」。
        self._instance = uuid.uuid4().hex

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
        # "task" 走规划 → 批准 → 执行；"chat" 只对话 + 只读工具。
        self._mode = "task"
        self._running = False
        self._can_resume = False

        self._restore()

    # ── 对外：HTTP 层只调这些 ────────────────────────────────

    def state(self) -> dict:
        with self._lock:
            return {
                "phase": self._phase,
                "mode": self._mode,
                "goal": self._goal,
                "tasks": self._plan_snapshot()["tasks"],
                "running": self._running,
                "can_resume": self._can_resume,
                "awaiting_confirm": self._ask.is_waiting,
                # 页面漏掉 pending 事件时（重启、事件被裁剪），
                # 靠这份快照把确认卡补出来；否则输入框会锁死却看不到卡片。
                "pending": self._ask.pending,
                "seq": self._bus.last_seq(),
                "instance": self._instance,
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
            # 有未收口的计划时不允许直接开新话题：
            # 否则一个手滑就把「继续」的现场覆盖掉了（存档也会被新目标顶掉）。
            if self._can_resume and self._plan is not None:
                return False
            self._running = True
            self._can_resume = False
            self._goal = text
            mode = self._mode
            if mode == "chat":
                # 聊天不清历史：连续追问靠的就是这份 messages。
                # 压平已经在 set_mode("chat") 时做过一次，这里不再动。
                #
                # 但历史最后一条可能是 user 的 tool_result（轮次上限、预算用完，
                # 或进程在工具执行后被杀）。直接再 append 一条 user 会变成
                # 「连续两个 user」，服务端会以角色不交替拒绝整段历史。
                # 并进同一条：tool_result 在前、文本在后，是协议允许的顺序。
                if self._messages and self._messages[-1].get("role") == "user":
                    prev = self._messages[-1]
                    content = prev.get("content")
                    if isinstance(content, list):
                        content.append({"type": "text", "text": text})
                    else:
                        prev["content"] = f"{content or ''}\n\n{text}".strip()
                else:
                    self._messages.append({"role": "user", "content": text})
            else:
                # 任务每条消息都是新目标：旧历史带进来会让模型混淆。
                self._plan = None
                self._messages = []

        self._bus.emit("message", role="user", text=text)
        if mode == "chat":
            self._set_phase("chatting")
            threading.Thread(target=self._chat_turn, daemon=True).start()
        else:
            self._set_phase("planning")
            threading.Thread(target=self._turn, args=(text,), daemon=True).start()
        return True

    def set_mode(self, mode: str) -> bool:
        """切换聊天 / 任务。运行中或计划未收口时不允许。"""
        if mode not in ("task", "chat"):
            return False
        with self._lock:
            if self._running:
                return False
            # 只要还有没做完的计划就不让切，哪怕预算用完、can_resume 已经是 False：
            # 放行会把「还有一半没做」的计划晾在后台，用户切回来时已经没有「继续」了。
            if self._plan is not None and not self._plan.is_complete:
                return False
            if mode == self._mode:
                return True
            self._mode = mode
            if mode == "chat":
                # 任务历史里的 create_plan / write_file 块对聊天请求既没用、
                # 还可能被网关拒绝。切过去时压平一次。
                self._messages = flatten_messages(self._messages)
        self._bus.emit("mode", mode=mode)
        self._save(self._phase)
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
            self._bus.emit("plan", **snap)
            # 在锁内用当前阶段存档：先把 phase 读出来再存，
            # 中间可能被 turn 线程改成 done，存回去就成了倒退回 executing。
            self._save(self._phase)
        return True

    def resume(self) -> bool:
        """从存档继续。永远要人点一下才走——不自动开始写盘。"""
        with self._lock:
            # can_resume 是唯一的通行证：计划被拒绝 / 已经完成 / 出错的现场
            # 都不该因为一个 POST 就直接跑起来。尤其是 rejected——
            # 那是一份用户明确拒绝过的计划。
            if self._running or self._plan is None or not self._can_resume:
                return False
            self._running = True
            self._can_resume = False
            need_approval = self._phase == "awaiting_approval"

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
            # 立刻落一份空存档：否则重启后 latest() 还是旧会话，
            # 点了「新建」又会被旧计划顶回来。
            self._save("idle")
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
            approved = approve_plan(plan, ask=self._ask)
            # 文件日志要留下「批没批」，Web 版的事件流也靠它刷新计划面板。
            self._log.log("plan_approved" if approved else "plan_rejected", phase="awaiting_approval")
            if not approved:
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

    def _chat_turn(self) -> None:
        """聊天的一轮：调 chat_phase，结束后回到空闲。

        不落 plan，也不给「继续」——聊天没有断点续跑，
        历史本身就是现场，重启后接着问就行。
        """
        try:
            with self._lock:
                messages = self._messages
            chat_phase(messages, self._budget, self._log.log)
            self._set_phase("idle")
            self._save("idle")
        except Exception as exc:
            self._report(exc)
        finally:
            self._finish()

    def _continue(self, need_approval: bool) -> None:
        try:
            if need_approval:
                with self._lock:
                    plan = self._plan
                approved = plan is not None and approve_plan(plan, ask=self._ask)
                self._log.log("plan_approved" if approved else "plan_rejected", phase="awaiting_approval")
                if not approved:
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
                # 预算见底时不给「继续」：点了也只会立刻再停一次，成死循环。
                self._can_resume = self._budget.used < self._budget.max_tokens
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
        with self._lock:
            # 执行中出错时计划还在，给一个「继续」入口（重新调模型，不会自动写盘）；
            # 预算见底时不给，否则就是反复撞同一堵墙。
            self._can_resume = self._plan is not None and self._budget.used < self._budget.max_tokens
        # 出错也要存档：不然重启后 latest() 还是上一份 executing，
        # 页面看起来像「什么都没发生」，实际错误原因已经丢了。
        self._save("error")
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
                    mode=self._mode,
                )
        except Exception as exc:
            self._bus.emit("error", message=f"存档失败：{exc}")

    def _restore(self) -> None:
        """启动时读最近一次存档。只恢复现场，不自动续跑。"""
        latest = SessionStore.latest(self._sessions_dir) if self._sessions_dir else SessionStore.latest()
        if latest is None:
            return
        try:
            data = SessionStore.load(latest)
            if not isinstance(data, dict):
                raise ValueError("存档顶层不是对象")
        except Exception as exc:
            self._bus.emit("error", message=f"存档读取失败：{exc}")
            return

        # 存档可能是旧版本写的、也可能被手工改坏。
        # 这一段失败不能把服务带崩——大不了按空会话启动，总比打不开页面好。
        try:
            plan = Plan.from_dict(data["plan"]) if data.get("plan") else None
            messages = data.get("messages")
            if not isinstance(messages, list):
                messages = []
            phase = str(data.get("phase") or "idle")
            if phase not in PHASES:
                phase = "idle"
            # 聊天没有断点续跑：进程在对话中途没了，重启就回到空闲，
            # 历史还在，但不该出现「继续」。
            if phase == "chatting":
                phase = "idle"

            with self._lock:
                self._store.adopt(latest)
                self._goal = str(data.get("goal") or "")
                self._phase = phase
                self._mode = "chat" if data.get("mode") == "chat" else "task"
                self._messages = messages
                self._plan = plan
                try:
                    self._budget.restore(data.get("budget") or {})
                except Exception:
                    pass

            self._emit_history(self._messages)
            if self._plan is not None:
                self._bus.emit("plan", **self._plan_snapshot())
            self._bus.emit("phase", phase=self._phase)

            # 「执行中 / 待批准 / 出错」才值得提示继续。
            with self._lock:
                self._can_resume = (
                    self._phase in ("executing", "awaiting_approval", "error")
                    and self._plan is not None
                    and self._budget.used < self._budget.max_tokens
                )
        except Exception as exc:
            with self._lock:
                self._goal = ""
                self._phase = "idle"
                self._mode = "task"
                self._messages = []
                self._plan = None
                self._can_resume = False
            self._bus.emit(
                "error",
                message=f"存档内容损坏，已按空会话启动：{type(exc).__name__}: {exc}",
            )
            self._bus.emit("phase", phase="idle")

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
