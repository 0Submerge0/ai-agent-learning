"""事件总线：把「发生了什么」按顺序记下来，让前端按 seq 增量拉取。

════════════════════════════════════════════════════════════
【为什么需要它】
终端里，agent 打印什么你就看到什么，顺序天然是对的。
网页里不一样：浏览器是「主动来问」的，而 agent 在后台线程里跑。
中间必须有一块地方把事件攒起来，浏览器才能按序号取走——
这块地方就是 EventBus。

【为什么用 seq 而不是「返回所有未读」】
因为网络会重试。浏览器可能重复请求同一段；
带 seq 之后，重复请求只会拿回同样的数据，前端按 seq 去重即可，
不会出现「同一条消息显示两遍」。

【为什么要清空却不清零 seq】
seq 是「全局第几条」，不是「当前剩几条」。
清空只是释放内存，序号继续往前，前端才不会因为 seq 回退而重复渲染。
════════════════════════════════════════════════════════════
"""

import threading

# 最多留多少条。一个 turn 通常几十条，2000 条够回溯很久；
# 再多的意义不大，反而占内存。
MAX_EVENTS = 2000


class EventBus:
    """线程安全的事件队列。后台线程写，HTTP 线程读。"""

    def __init__(self, max_events: int = MAX_EVENTS):
        self._lock = threading.Lock()
        self._items: list[dict] = []
        self._seq = 0
        self._max = max_events

    def emit(self, type_: str, **fields) -> int:
        """追加一条事件，返回它的序号。"""
        with self._lock:
            self._seq += 1
            item = {"seq": self._seq, "type": type_}
            item.update(fields)
            self._items.append(item)
            if len(self._items) > self._max:
                # 丢最老的。前端如果落后太多会漏事件，
                # 所以它拿到的 seq 太旧时应该改走 /api/state 全量刷新。
                del self._items[: len(self._items) - self._max]
            return self._seq

    def since(self, after: int) -> list[dict]:
        """取出 seq 大于 after 的所有事件。"""
        with self._lock:
            return [dict(i) for i in self._items if i["seq"] > after]

    def snapshot(self) -> list[dict]:
        """全量。首次加载时用。"""
        return self.since(0)

    def last_seq(self) -> int:
        with self._lock:
            return self._seq

    def clear(self) -> None:
        """清空内容，但序号继续往前。"""
        with self._lock:
            self._items.clear()
