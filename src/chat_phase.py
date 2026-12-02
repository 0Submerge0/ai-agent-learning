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
