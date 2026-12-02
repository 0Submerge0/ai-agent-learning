# 聊天模式设计（只读工具版）

日期：2026-12-02
状态：待批准
前置：Web 版已交付（`docs/superpowers/specs/2026-11-25-web-agent-design.md`），当前 65 项测试全绿。

## 1. 要解决什么

现在每发一句话都会被当成「任务」：先规划 3–8 个步骤、等你批准、再执行。想随口问一句「这个目录结构合理吗」，会被迫走一遍计划审批，很别扭；闲聊还会空转 6 轮然后停。

本次加一个**聊天模式**：直接对话，不规划、不弹批准、不出现计划面板。它可以用三个只读工具看文件，所以能回答「这个文件在干什么」「目录结构合理吗」这类问题；**不能写盘**，想改文件就切回任务模式。

不做的事（本次范围外）：

- 不做「聊天里直接改文件」（留到 diff 预览做出来之后）
- 不做意图自动识别（不猜你现在想聊天还是想干活）
- 不加 shell / 删除 / 二进制读写
- 不改 V0–V6 的讲义代码路径（新逻辑只加在 `src/agent/chat_phase.py` 和 `src/web/`）

## 2. 用户看到的样子

顶栏多一个两段开关：`任务 | 聊天`，高亮当前模式。

**聊天模式**

- 右侧「计划」面板隐藏，「执行流水」占满，仍然能看见每一次工具调用
- 输入框占位：「随便问…（Enter 发送，Shift+Enter 换行）」
- 空状态文案换成：「问点什么，或者让我看看某个文件 / 目录」
- 顶栏多一个「转成任务」按钮
- 徽章在对话进行中显示「对话中」，答完回到「空闲」
- 不出现确认卡

**任务模式**：和现在完全一样。

**切回任务**：点「转成任务」不会自动发消息，它只是切到任务模式并把**你上一条消息**填进输入框，你改完自己按回车。避免「它自作主张开始规划」。

## 3. 边界与闸门

| 情况 | 行为 |
|---|---|
| 聊天里模型想调写工具 | 请求里根本没有写工具（协议层）；万一历史里残留，分发时拒绝并回一句「聊天模式只能看文件」 |
| 有未收口计划时切模式 | 拒绝（409），提示先「继续」或「新建」 |
| 正在跑一个 turn 时切模式 | 拒绝（409） |
| 聊天中途关掉页面 / 杀进程 | 重启后回到聊天模式，历史还在，**没有「继续」**（聊天没有断点续跑） |
| 聊天中模型调用失败 | 走现有的 error 阶段 + 错误气泡，不重试、不自动继续 |
| 预算用完 | 和现在一样提示，点「新建」重置 |

不变量保持不变：无删除工具、`C:\` 拒绝、key 只从环境变量读、一次只跑一个 turn、写盘必须经计划审批。

## 4. 聊天一轮怎么跑

新文件 `src/chat_phase.py`（和 `v5_planner.py` 同一层：都是「阶段驱动器」），纯函数，不碰 HTTP：

```
chat_phase(messages, budget, log, max_iterations=4) -> "chat" | "chat_limit"
```

循环（最多 4 轮）：

1. 预算见底 → 记 `budget_exhausted`，返回
2. `call_model(messages, READ_TOOLS, CHAT_SYSTEM)`（`READ_TOOLS` 就是现有的 3 个只读工具）
3. 原样回填 assistant 的 content，记账
4. `stop_reason != "tool_use"` → 这轮说完了，记 `chat_text`，返回 `"chat"`
5. 是 `tool_use` → 逐个执行：
   - 名字在只读白名单 → `run_v4_tool(...)`
   - 不在 → 返回拒绝文案（不执行）
   - 回填 tool_result，继续下一轮

4 轮还没收口 → 记 `chat_limit`，返回 `"chat_limit"`（页面提示「这一轮看了 4 次文件，先停下，可以接着问」）。

`CHAT_SYSTEM` 要点：你是本地文件助手；可以看文件但不能改；回答简短；想改文件请让用户切到「任务」模式；不需要看文件就直接回答，别乱调工具。

### 4.1 历史压平（切到聊天时做一次）

任务的历史里有 `create_plan` / `update_task` / `write_file` 的 tool_use 和 tool_result 块。把这些原样发给「只声明了 3 个只读工具」的请求，有两个问题：模型可能以为自己还在执行旧计划；不同网关对「历史里出现当前工具清单之外的工具」容忍度不一致。

所以 `set_mode("chat")` 时把历史压平一次：每条消息只保留文本块，纯工具消息整条丢掉，相邻同角色合并。压平只发生一次，之后的聊天轮次正常追加（用的是同一套只读工具，协议合法）。

代价：切到聊天后，模型看不到「刚才读了哪些文件」的细节，但看得到对话结论。这个取舍是有意的——聊天要的是上下文，不是执行日志。

## 5. 代码改动

| 文件 | 改动 |
|---|---|
| `src/chat_phase.py` | 新增：`CHAT_SYSTEM`、`flatten_messages()`、`chat_phase()` |
| `src/agent/session_store.py` | `save()` 增加 `mode: str = "task"` 并写入 payload（旧存档没有这个字段就按 task） |
| `src/web/controller.py` | `_mode`、`state()["mode"]`、`set_mode()`、`send()` 分两条路、`_chat_turn()`、`_save()` 带 mode、`_restore()` 读 mode 且 `chatting` 归一到 `idle`；`PHASES` 加 `chatting` |
| `src/web/adapters.py` | `chat_text` → 消息事件；`chat_limit` → 提示消息；`output_truncated` 文案通用化（现在写的是「点继续」，聊天里没有继续按钮） |
| `src/web/server.py` | `POST /api/mode`（400 参数非法 / 409 不能切） |
| `static/index.html` | 模式开关、两个空状态、`转成任务` 按钮 |
| `static/app.js` | `applyMode()`、切模式请求、转成任务、按模式改占位与空状态、`chatting` 徽章文案 |
| `static/style.css` | `.modeswitch` 样式；`.mode-chat .plan-panel { display:none }`；`chatting` 徽章配色 |

`send()` 的两种分支：

- 任务：现在的行为（清空 messages、规划、批准、执行）
- 聊天：不清空 messages，压平由 `set_mode` 负责；追加 user 消息 → `chatting` → 后台线程跑 `chat_phase` → `idle`

## 6. 接口

```
GET  /api/state
  + "mode": "task" | "chat"

POST /api/mode   {"mode": "chat"}
  200 {"ok": true, "mode": "chat"}
  400 mode 不是 task/chat
  409 正在跑，或有未收口计划
```

## 7. 测试

新增约 10 项：

`tests/test_chat_phase.py`

- 不调工具直接回答 → 返回 `chat`，messages 末尾是 assistant，日志有 `chat_text`
- 先 `read_file` 再回答 → 工具被执行、tool_result 回填、第二次请求的历史里有结果
- 模型硬调 `write_file` → 拒绝文案，`write_file` 一次都没被执行
- 预算耗尽 → 立即返回，不再调模型
- 连续 4 轮 tool_use → 返回 `chat_limit` 且日志有 `chat_limit`
- `flatten_messages`：丢掉 tool_use/tool_result，保留文本，合并相邻同角色

`tests/test_controller.py`

- 默认 `mode == "task"`；`set_mode("chat")` 后 `state()["mode"] == "chat"`
- 聊天消息不产生计划（patch `chat_phase` 为假函数，断言没调 `planning_phase`）
- 正在跑 / 有未收口计划时 `set_mode` 返回 False
- 存档里的 `mode` 能被恢复

`tests/test_server.py`

- `/api/mode` 200 / 400 / 409
- `/api/state` 含 `mode`

## 8. 验收（手动）

1. 切聊天，问「`D:\zjy\AI\src` 目录结构合理吗」→ 列目录 + 回答，全程无确认卡、无计划
2. 说「把 README 改一下」→ 它说明只能看，提示切任务
3. 「转成任务」→ 模式变任务、输入框里是上一条消息、**没有自动发送**
4. 切回任务发一个文件任务 → 照旧规划 + 批准 + 执行
5. 计划停在待批准时切聊天 → 提示先继续或新建
6. 聊天中刷新页面 → 历史在、模式还是聊天
7. 聊天中杀进程重启 → 模式聊天、历史在、没有「继续」
8. 中文输入法选词时按回车不发送（回归）
9. 全量单元测试全绿

## 9. 风险

| 风险 | 应对 |
|---|---|
| 任务历史里的工具块让网关报 400 | 切模式时压平为纯文本（§4.1），不依赖网关行为 |
| 聊天一轮读太多文件烧预算 | 4 轮上限 + 预算条 + 用尽提示 |
| 用户忘了自己在哪个模式 | 顶栏高亮、占位文案、空状态文案、计划面板隐藏，四处都在提示 |
| 「转成任务」被误当成自动执行 | 只填输入框，不发送；按钮文案写「转成任务」而不是「开始执行」 |
| 聊天被当成能改文件 | 拒绝文案明确说「只能看文件」，并指向任务模式 |
