"""聊天模式：只读对话，不规划、不写盘。

════════════════════════════════════════════════════════════
【这个文件解决什么问题】
V5/V6 的每一句话都会被当成「任务」：先规划、等你批准、再执行。
想随口问一句「这个目录结构合理吗」，也要走一遍计划审批，很别扭。

聊天模式把这条链路换成最简单的形状：

    messages 里追加一句用户消息
        ↓
    模型可以调 3 个只读工具看文件（list_dir / read_file / search_files）
        ↓
    它说话就结束（最多 4 轮工具调用）

【为什么聊天里没有写工具】
不是靠提示词劝它别写，而是请求的 tools 字段里根本没有 write_file。
这是 V5 就定下的规矩：把「安全」从「相信模型」变成「结构上不可能」。
写文件仍然走任务模式：先看计划，再批准，再执行。

【这个文件只有两件事】
    flatten_messages()  切到聊天时，把任务历史压成纯文本
    chat_phase()        跑一轮聊天，直到模型说话或用完轮次

【读完这个文件你应该能回答】
1. 为什么切模式时要压平历史，而不是原样发给模型？
2. 为什么聊天一轮最多 4 次工具调用？
3. 模型硬调 write_file 时会发生什么？为什么不会写盘？
════════════════════════════════════════════════════════════
"""

import json
import time

from agent.budget import Budget
from agent.client import MAX_TOKENS, call_model, extract_text
from agent.tools_v4 import run_tool as run_v4_tool, summarize_args
from agent.tools_v5 import READ_ONLY_NAMES, READ_TOOLS
# 记账和工具结果日志与任务模式完全一样，直接复用，避免两套口径。
from v5_planner import apply_budget, log_tool_result

# 一轮聊天最多让模型看几次文件。
# 4 次够「列目录 + 读两个文件 + 回答」；再多就不是在回答，是在翻箱倒柜。
CHAT_MAX_ITERATIONS = 4

CHAT_SYSTEM = (
    "你是本地文件助手，正在和用户聊天。\n"
    "你可以用 list_dir / read_file / search_files 查看文件，"
    "但不能创建、修改、移动或删除任何文件。\n"
    "不需要看文件就能回答时，直接回答，不要为了显得勤快而乱调工具。\n"
    "回答用中文，简短直接。\n"
    "如果用户想改文件，告诉他切到「任务」模式（聊天模式只能看）。"
)


def flatten_messages(messages: list) -> list[dict]:
    """把对话历史压成「只有文本」的形状。

    为什么需要它？
    任务历史里有 create_plan / update_task / write_file 的 tool_use 和
    tool_result 块。切到聊天后，请求只声明 3 个只读工具，把这些块原样
    发过去有两个问题：
      1. 模型会以为它还在执行那个旧计划；
      2. 不同网关对「历史里出现当前工具清单之外的工具」容忍度不一致，
         有的直接 400。

    所以只保留文本，工具消息整条丢掉。相邻同角色合并成一条——
    Anthropic 服务端本来也会合并，我们自己先合，网关行为不一致时更稳。

    不修改入参：返回的全是新 dict。调用方可能还拿着原历史做别的判断。
    """
    out: list[dict] = []
    for m in messages or []:
        role = m.get("role")
        content = m.get("content")

        # content 有两种合法形状：纯字符串，或者「块」的数组。
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            # 只拼 text 块：thinking / tool_use / tool_result 全部丢掉。
            text = "".join(
                b.get("text", "")
                for b in content
                if isinstance(b, dict) and b.get("type") == "text"
            )
        else:
            continue

        # 空文本（纯工具调用、空回复）不占位置，否则历史里会多出空消息。
        if not text.strip():
            continue

        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n\n" + text
        else:
            out.append({"role": role, "content": text})
    return out


def chat_phase(messages: list, budget: Budget, log, max_iterations: int = CHAT_MAX_ITERATIONS) -> str:
    """跑一轮聊天。返回 "chat"（说完了）或 "chat_limit"（轮次用完）。

    和 execution_phase 的区别：没有计划、没有 update_task、没有写工具，
    也不存档——聊天没有「断点续跑」这回事，历史本身就是现场。
    """
    for _ in range(max_iterations):
        # 1. 预算见底：连模型都不调，直接收。
        #    这里必须自己记一条日志：否则页面只会看到阶段回到空闲，不知道为什么。
        if budget.used >= budget.max_tokens:
            log("budget_exhausted", phase="chatting", used=budget.used, max_tokens=budget.max_tokens)
            return "chat"

        # 2. 调模型。tools 只给 3 个只读工具——写工具在协议层就不存在。
        log("model_request", phase="chatting", message_count=len(messages))
        started = time.time()
        data = call_model(messages, READ_TOOLS, CHAT_SYSTEM)
        usage = data.get("usage") or {}
        log(
            "model_response",
            phase="chatting",
            stop_reason=data.get("stop_reason"),
            elapsed_ms=round((time.time() - started) * 1000),
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            text=(extract_text(data) or "")[:2000],
        )

        # 3. 原样回填 assistant 的回复（含 thinking / tool_use 块）。
        messages.append({"role": "assistant", "content": data["content"]})

        # 4. 先把话说出来，再记账。
        #    顺序很重要：如果记账后发现预算刚好用完，这一句很可能就是用户要的
        #    答案；先 return 再 log 会让页面只看到「预算用完」，把答案吞掉。
        stop = data.get("stop_reason")
        text = extract_text(data)
        if text.strip():
            print("助手> " + text)
            log("chat_text", phase="chatting", chars=len(text), text=text[:2000])

        # 5. 记账。用尽时 apply_budget 会补一条「工具未执行」，保持历史合法。
        status, _ = apply_budget(data, budget, messages, log, "chatting")
        if status == "exhausted":
            return "chat"

        # 6. 它只是在说话 → 这一轮结束了。
        if stop != "tool_use":
            if stop == "max_tokens":
                # 被输出上限截断。不说出来的话，页面看起来像「它自己想停了」。
                log("output_truncated", phase="chatting", limit=MAX_TOKENS)
            return "chat"

        # 7. 它要看文件 → 逐个执行，按原顺序回填。
        #    顺序很重要：tool_result 必须和 tool_use 一一对应，
        #    少一条或顺序乱了，下一次请求会被服务端拒绝。
        results = []
        for block in data["content"]:
            if block.get("type") != "tool_use":
                continue
            name = block["name"]
            args = block.get("input") or {}
            print(f"[聊天工具] {name}({json.dumps(args, ensure_ascii=False)})")
            log("tool_call", phase="chatting", tool=name, args=summarize_args(name, args))
            if name in READ_ONLY_NAMES:
                # 只读工具不需要 ask（没有写操作），直接调 V4 的实现。
                output = run_v4_tool(name, args, log=log)
            else:
                # 防御第二层：即使历史里见过 write_file，这里也不执行。
                output = (
                    f"聊天模式不能调用 {name}。只能看文件（list_dir / read_file / search_files）。"
                    "要改文件请切到「任务」模式。"
                )
            log_tool_result(log, "chatting", name, output)
            results.append({"type": "tool_result", "tool_use_id": block["id"], "content": output})
        messages.append({"role": "user", "content": results})

    # 8. 4 轮还在翻文件：停下，让用户决定要不要继续问。
    log("chat_limit", phase="chatting", limit=max_iterations)
    return "chat_limit"
