"""把 agent 接到 Web 上的两个适配器。

════════════════════════════════════════════════════════════
【这个文件的地位：整个 Web 化的关键 90 行】
agent 核心（V5/V6）从来不知道「谁在跟它交互」。
它只认两个东西：

    ask(prompt) -> "y" / "n"       要不要执行
    log(event, **fields) -> None   发生了什么事

V3 起就做成了可注入的（`ask=None`、`log=None`）。
在终端里，ask 是 `input`，log 是 `SessionLogger`。
在网页上，只需要换两个实现：

    WebAsk  把「要你确认」推进事件队列，然后阻塞等按钮
    WebLog  把同一条结构化日志，既写文件、又转成前端事件

所以 Web 化不是「重写一个 agent」，是「给它换两只手」。
════════════════════════════════════════════════════════════
"""

import threading
import uuid


class WebAsk:
    """替代 input()：把确认请求推给页面，然后等页面点按钮。

    为什么用 threading.Event 而不是轮询？
    因为 Event.wait() 不占 CPU，而且可以被立刻唤醒。
    HTTP 线程调 resolve() 时 set()，后台线程当场就醒了。

    超时按「拒绝」处理——这条不能反过来。
    没人看屏幕的时候，安全的默认值是「不执行」。
    """

    def __init__(self, bus, timeout: float = 600):
        self._bus = bus
        self._timeout = timeout
        self._lock = threading.Lock()
        self._event: threading.Event | None = None
        self._decision: str | None = None
        self._rid: str | None = None
        self._pending: dict | None = None

    def __call__(self, prompt: str) -> str:
        """签名必须和 input 一致：收一个字符串，返回一个字符串。"""
        rid = uuid.uuid4().hex[:12]
        # 计划批准和写操作确认，在页面上长得不一样，所以区分种类。
        kind = "plan" if "批准这个计划" in prompt else "write"
        title = "批准执行这个计划？" if kind == "plan" else "要执行一个写操作"

        with self._lock:
            self._rid = rid
            self._event = threading.Event()
            self._decision = None
            # 存一份完整内容：页面漏掉 pending 事件时，靠 /api/state 补卡片。
            self._pending = {"id": rid, "kind": kind, "title": title, "body": prompt}

        self._bus.emit("pending", id=rid, kind=kind, title=title, body=prompt)

        woke = self._event.wait(self._timeout)

        with self._lock:
            decision = self._decision or ("timeout" if not woke else "no")
            self._rid = None
            self._event = None
            self._decision = None
            self._pending = None

        self._bus.emit("pending_clear", id=rid, decision=decision)
        return "y" if decision == "yes" else "n"

    def resolve(self, rid: str, decision: str) -> bool:
        """页面点了按钮。返回 False 表示这个 id 已经过期（比如重复点击）。"""
        with self._lock:
            if self._rid != rid or self._event is None:
                return False
            self._decision = decision
            self._event.set()
            return True

    @property
    def is_waiting(self) -> bool:
        with self._lock:
            return self._event is not None

    @property
    def pending(self) -> dict | None:
        """当前等待中的确认卡（给 /api/state 用）。没有就返回 None。"""
        with self._lock:
            return dict(self._pending) if self._pending else None


class WebLog:
    """把 agent 的结构化日志转成前端事件。

    注意它是「转发」而不是「取代」：
    文件日志照旧写（事后复盘要用），只是多推一份给页面。
    """

    def __init__(self, bus, file_log=None, plan_getter=None):
        self._bus = bus
        self._file = file_log
        # plan_getter 是一个无参函数，返回当前计划的快照。
        # 为什么用函数而不是直接存 Plan 对象？
        # 因为 Plan 会被就地修改，存引用会让「过去的事件」跟着变。
        self._plan_getter = plan_getter

    def log(self, event: str, **fields) -> None:
        if self._file is not None:
            try:
                self._file.log(event, **fields)
            except Exception:
                # 写日志失败不该影响主流程
                pass
        self._dispatch(event, fields)

    def _dispatch(self, event: str, f: dict) -> None:
        if event in ("plan_text", "chat_text"):
            text = f.get("text") or ""
            if text.strip():
                self._bus.emit("message", role="assistant", text=text)

        elif event == "tool_call":
            self._bus.emit(
                "tool_call",
                name=f.get("tool"),
                args=f.get("args") or {},
                phase=f.get("phase"),
            )

        elif event == "tool_result":
            self._bus.emit(
                "tool_result",
                name=f.get("tool"),
                ok=f.get("ok"),
                preview=f.get("output") or "",
                chars=f.get("output_chars"),
            )

        elif event in ("plan_created", "task_updated", "plan_approved", "plan_rejected"):
            if self._plan_getter is not None:
                self._bus.emit("plan", **(self._plan_getter() or {}))

        elif event in ("budget_warning", "budget_exhausted"):
            self._bus.emit("budget", used=f.get("used"), max=f.get("max_tokens"))
            if event == "budget_exhausted":
                # 只更新预算条不够：用户看到阶段停了却不知道原因。
                self._bus.emit(
                    "message",
                    role="assistant",
                    text="（会话预算已用完，本轮停止。点右上角「新建」开始新会话；"
                         "要跑更长任务就调大 MAX_SESSION_TOKENS 再启动。）",
                )

        elif event == "planning_give_up":
            self._bus.emit(
                "message",
                role="assistant",
                text=f"（规划阶段转了 {f.get('limit')} 轮仍没有交出计划，先停下。"
                     f"可以把目标说得更具体一点再发一次。）",
            )

        elif event == "chat_limit":
            # 聊天里模型一直翻文件不回答。说清楚「是我叫停的」，别让它看起来像卡死。
            self._bus.emit(
                "message",
                role="assistant",
                text=f"（这一轮看了 {f.get('limit')} 次文件，先停下；可以直接接着问。）",
            )

        elif event == "session_save_error":
            # 存档是恢复的唯一依据，写失败必须让用户看见，不能只在终端打一行。
            self._bus.emit("error", message=f"存档失败：{f.get('error')}")

        elif event in ("soft_landing", "max_iterations"):
            self._bus.emit("message", role="assistant", text="（已到本轮上限，先停在这里）")

        elif event == "output_truncated":
            # 输出被 max_tokens 截断。这条必须让用户看见，否则他只会看到
            # 「任务没做完就停了」，不知道为什么。
            self._bus.emit(
                "message",
                role="assistant",
                text=f"（模型输出被截断：单次上限 {f.get('limit')} tokens。"
                     f"想接着说就再发一句；任务模式下也可以点「继续」。"
                     f"想一次说更多就调大 ARK_MAX_TOKENS 再启动。）",
            )
