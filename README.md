# 从零手写一个 AI Agent（V0 → V6）

一个**不用任何 agent 框架**、只用 `requests` 手写 HTTP 调用的小型 AI agent 学习项目。

目标不是尽快做出成品，而是通过**逐版加一个能力**，把 agent 的运行机制拆开看清楚：模型到底做了什么、你的代码做了什么、工具是怎么被调用的、记忆存在哪、权限边界在哪。

> 适合：会一门编程语言（尤其是 Java）、想弄懂 AI agent 内部怎么转的人。
> 不适合：想直接找一个生产级框架的人——这里刻意不引入 LangChain / CrewAI / 官方 SDK。

---

## 它现在能做什么

到 V6 为止，它是一个**会先提交计划、等你批准、再逐步执行、断了能接着做、卡住了你还能改计划**的助手。有两个入口：命令行（V0–V6 各一版）和浏览器（Web 版，日常用这个）。

- 多轮对话，记得你之前说过什么（`/clear` 可清空记忆）
- 自己决定要不要调用工具、调哪个、传什么参数
- 能列目录、读文件、建目录、移动文件、按模式搜文件、写文本文件
- **先规划、你批准、再执行**：计划是代码里的 `Plan` 对象，不是一段文字
- 执行时逐项更新任务状态（`pending / in_progress / done / failed / skipped`）
- **会话可存档可恢复**：`/resume` 接着上次的进度做，不用重来
- **计划可以改**：`/skip` `/retry` `/edit` `/add` `/rm`，改完 `/go` 接着跑（V6）
- **Web 版**：浏览器里对话，左栏看对话与确认卡，右栏看计划进度与执行流水；服务重启后接着做
- **可写范围是 `D:\` 与 `E:\`**（Web 版与 V3 起的命令行版共用同一个沙箱），`C:\` 一律拒绝
- **两道闸门**：计划审批 + 每个写操作确认；覆盖已有文件前自动留 `.bak`
- 每次会话写 JSONL 日志（`logs/`），并按 token 计预算（默认 100000，可用 `MAX_SESSION_TOKENS` 覆盖）
- **不提供删除工具**：这是有意为之的不变量

---

## 版本路线

| 版本 | 文件 | 新增能力 | 要讲清的核心概念 |
|---|---|---|---|
| **V0** | `src/v0_chat.py` | 一次问答 | HTTP 请求结构、`messages` 数组、`system`、token 用量、为什么模型没有记忆 |
| **V1** | `src/v1_tool.py` | 单工具调用 | JSON Schema、`tools` 定义、`stop_reason=tool_use`、`tool_result` 回填 |
| **V2** | `src/v2_repl.py` | 多轮对话 + 记忆 | 历史累积与全量重发、`/clear`、上下文成本、错误重试 |
| **V3** | `src/v3_files.py` | 文件整理 | 沙箱与路径校验、写操作确认、dry-run、按职责拆包 |
| **V4** | `src/v4_assistant.py` | 多工具 + 简单规划 + 日志 + 成本控制 | 工具选择策略、system prompt 如何驱动规划、JSONL 可观测性、token 预算 |
| **V5** | `src/v5_planner.py` | 显式计划 + 计划审批 + 断点恢复 | 计划作为数据结构、阶段化工具集、两道闸门、原子存档与状态恢复 |
| **V6** | `src/v6_control.py` | 计划可修改 + 人工接管 | 改计划的权限归属、接管点在轮次之间、保险丝软着陆、过期事实要重新告知 |

每一版的讲义在 [`docs/notes/`](docs/notes/)：

- [V0：一次问答](docs/notes/v0.md)
- [V1：模型自己决定调工具](docs/notes/v1.md)
- [V2：多轮对话与记忆](docs/notes/v2.md)
- [V3：文件整理、沙箱与「人把关」](docs/notes/v3.md)
- [V4：多工具、任务规划、日志与成本控制](docs/notes/v4.md)
- [V5：显式计划、两道闸门、断点恢复](docs/notes/v5.md)
- [V6：计划可修改、人工接管](docs/notes/v6.md)

---

## 快速开始

### 环境

- **Python 3.14**，用 [uv](https://github.com/astral-sh/uv) 管理解释器和依赖
- 依赖只有 `requests`（见 `pyproject.toml`）

```powershell
uv sync
```

### 配置 API Key

Key **只从环境变量读取**，不会写进任何文件：

```powershell
$env:ARK_API_KEY = "你的火山方舟 API Key"
```

`.env.example` 只是说明文件，程序不会读取它；里面的 `ARK_API_KEY=你的key` 是占位符。

### 换模型 / 换接口地址

V3 之后所有代码（含 Web 版）都走 `src/agent/client.py`，模型名和接口地址在那里读环境变量：

```powershell
# 临时（只影响当前窗口）
$env:ARK_MODEL = "doubao-seed-1-6-250615"
$env:ARK_MAX_TOKENS = "2048"

# 永久（新开窗口也生效）
setx ARK_MODEL "doubao-seed-1-6-250615"
```

不设置就用默认值 `deepseek-v4-1-flash-260910`。页面上看到「模型 …」就是当前生效的那个。

两条前提：新模型要能用 **Anthropic Messages 协议**调用（本项目发 `x-api-key` + `anthropic-version`），且你的账号有权限。
V0/V1/V2 是「抽公共模块之前」的教学版本，各自文件顶部仍写死了 `MODEL`，改那三个文件才影响它们。

### 运行

```powershell
# V0：一次问答
uv run python src/v0_chat.py "用一句话解释什么是 agent"

# V1：让模型自己决定调用工具
uv run python src/v1_tool.py "看看当前目录里有什么文件"

# V2：多轮对话（记住你说过什么）
uv run python src/v2_repl.py

# V3：文件整理（D:/E: 之内，写操作要确认）
uv run python src/v3_files.py

# V4：多工具助手（先勘察、再计划、再执行；带日志与预算）
uv run python src/v4_assistant.py

# V5：显式计划助手（先规划、你批准、再执行；可 /resume 接着做）
uv run python src/v5_planner.py

# V6：计划控制版（计划可改，/skip /retry /edit /add /rm，/go 接着跑）
uv run python src/v6_control.py

# 可选：给 V4 换一个更小的预算，演示「预算用完就停」
$env:MAX_SESSION_TOKENS = "800"
# V5 要跑两遍（规划 + 执行），实测一次完整流程约 63k tokens，建议给足
$env:MAX_SESSION_TOKENS = "80000"
```

V2 / V3 / V4 / V5 / V6 是交互式 REPL：

```
你> 把 D:\照片 里的图片都移动到 D:\照片\images
助手> （先列计划，问你是否确认）
你> y
[计划] 创建目录 D:/照片/images
执行? (y/N) y
...
/clear   # 清空记忆（V4 起同时重置预算；V5/V6 还清空计划，但不删存档）
/plan    # V5/V6：查看当前计划与进度
/resume  # V5/V6：恢复最近一次会话存档
/go      # V6：按当前计划继续执行
/skip 3  # V6：跳过任务 3（还有 /retry /edit /add /rm）
/exit    # 退出
```

相对路径现在落到 `D:\`（`sandbox.DEFAULT_ROOT`），所以跨盘操作请写全路径。

V4 / V5 启动时还会打印本次日志路径，例如 `logs/session-20261110-115235.log`。

---

## Web 版（推荐日常使用）

命令行版适合看原理，日常用浏览器版：同样的规划 / 审批 / 执行 / 恢复，但计划、每一步工具调用、确认卡都在页面上，不用盯着终端。

### 启动

```powershell
# 1) 从「用户环境变量」里取 key，避免每次手输（不会打印出来）
$env:ARK_API_KEY = [Environment]::GetEnvironmentVariable('ARK_API_KEY','User')

# 2) 可选：换端口（默认 8765）
$env:PORT = "8765"

# 3) 启动
uv run python src/web/server.py
```

然后打开 <http://127.0.0.1:8765/>。服务只绑 `127.0.0.1`，局域网里的其他机器访问不到。

### 页面上有什么

- **顶栏**：当前阶段（空闲 / 规划中 / 等批准 / 执行中 / 已完成 / 出错）、token 预算、当前模型名、「新建」
- **左栏（对话）**：你的话、助手的话、确认卡（允许 / 拒绝）、可折叠的工具调用行
- **右栏（驾驶舱）**：计划进度条、每个任务的跳转（跳过 / 重试）、执行流水
- **确认卡**：写操作会显示「写到哪个路径、多少字符、是否覆盖、内容预览」，点「允许」才落盘；不点就一直等（有超时，超时按拒绝处理）
- **执行中改计划**：右栏点「跳过」后，下一轮模型看到的就是改过的计划——不需要再补一句「我跳过了任务 4」

### 重启之后

关掉服务再启动，页面会恢复出上次的计划与对话历史，但**不会自动继续执行**：阶段停在「等批准」或「执行中」，你点「继续」或「批准」它才动。这是故意的——重启后环境可能已经变了，自动跑等于替你授权。

### 聊天模式（只读）

顶栏有「任务 / 聊天」开关。聊天模式用来问问题、看代码，不规划、不写盘：

- **能做**：直接对话；用 `list_dir` / `read_file` / `search_files` 看 `D:\`、`E:\` 下的文件和目录
- **不能做**：创建 / 修改 / 移动 / 删除文件，也不能跑命令。不是靠提示词劝模型别写，而是请求里的工具清单根本没有写工具——写工具在协议层就不存在
- **轮次上限**：一轮对话最多看 4 次文件，防止模型翻箱倒柜不回答
- **预算共用**：和任务模式用同一个 token 预算，页面上看到的是总数
- **想改文件**：点「转成任务」，它会把最后一句用户消息填进输入框（不自动发送），你确认后按 Enter 才进入规划

聊天历史与任务历史共用一份存档，切到聊天时会把任务历史里的工具块压平成纯文本，只保留对话内容。聊天中途关掉服务，重启后回到「空闲」，历史还在，但没有「继续」——聊天没有断点续跑。

### 接口

页面就是一个静态单页 + 几个 JSON 接口，没有框架、没有构建步骤：

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/state` | 阶段、模式、计划、预算、`running` / `can_resume` |
| GET | `/api/events?after=<seq>` | 增量事件（消息、工具调用、确认卡、计划变更、模式切换） |
| POST | `/api/message` | 发一句话，起一个 turn（任务模式规划，聊天模式直接对话） |
| POST | `/api/mode` | 切模式：`{"mode": "task" \| "chat"}` |
| POST | `/api/confirm` | 回答确认卡：`{"id": "...", "decision": "yes" \| "no"}` |
| POST | `/api/plan` | 改计划：`skip` / `retry` |
| POST | `/api/resume` | 从存档继续 |
| POST | `/api/reset` | 新会话（不删存档） |

想用脚本驱动（比如验收），直接打这些接口即可，和页面走同一条路径。逐条验收记录见 [`docs/notes/web-acceptance.md`](docs/notes/web-acceptance.md)。

### 已知限制

- **没有登录**：只适合本机单用户；不要把端口映射到公网。
- **一次只跑一个 turn**：正在跑时再发消息返回 409。
- **有没做完的计划时，先「继续」或「新建」**：直接发新消息会返回 409，避免把恢复点冲掉。
- **轮询 700ms**：单用户够用；多标签页各拉一份事件，没有做跨页同步。
- **页面只显示预算总量**：逐次 token 用量在 `logs/session-*.log` 里。

---

## 模型接入

项目使用火山方舟 Coding Plan 的 **Anthropic Messages API** 格式：

| 项 | 值 |
|---|---|
| 地址 | `https://ark.cn-beijing.volces.com/api/coding/v1/messages` |
| 请求头 | `x-api-key`、`anthropic-version: 2023-06-01` |
| 模型 | `deepseek-v4-1-flash-260910` |

注意：是 **Anthropic Messages API**，不是 OpenAI Chat Completions 格式。

---

## 代码结构

```
src/
  v0_chat.py          # V0：单轮对话
  v1_tool.py          # V1：单工具调用
  v2_repl.py          # V2：多轮 REPL + 记忆
  v3_files.py         # V3：文件整理入口
  v4_assistant.py     # V4：多工具 + 规划 + 日志 + 预算入口
  v5_planner.py       # V5：显式计划 + 审批 + 断点恢复入口
  v6_control.py       # V6：计划可修改 + 人工接管入口
  chat_phase.py       # Web 聊天模式：历史压平 + 只读对话循环
  web/                # 浏览器版（标准库 HTTP + 原生前端）
    server.py         #   路由、静态文件、只绑 127.0.0.1
    controller.py     #   后台 turn 线程、确认、计划命令、恢复
    adapters.py       #   WebAsk（替代 input）、WebLog（结构化日志转发）
    events.py         #   线程安全事件总线（seq 单调递增）
    static/           #   index.html / style.css / app.js，无构建
  agent/              # V3 起抽出的公共包
    client.py         #   和模型通信（发请求、重试、解析）
    tools.py          #   V3 的 4 个工具（V4/V5 不改它，保留快照）
    sandbox.py        #   路径校验（D:/ 与 E:/ 两个根）
    tools_v4.py       #   V4 的 6 个工具 + 日志摘要 + 覆盖前备份
    tools_v5.py       #   V5：阶段化工具集（规划只读 / 执行可写）
    plan.py           #   V5：Task / Plan 状态机（V6 加了 5 个人工操作方法）
    session_store.py  #   V5：会话原子存档（供 /resume）
    logger.py         #   JSONL 会话日志
    budget.py         #   token 预算（V5 加了 to_dict/restore）
tests/                # unittest（93 项），tests/__init__.py 负责把 src/ 放进 sys.path
workspace/            # V3–V4 教学示例用的目录；沙箱本身已放开到 D:/E:
logs/                 # 会话日志（已 gitignore）
sessions/             # 会话存档，含对话内容（已 gitignore）
docs/
  notes/              # v0.md ~ v6.md 讲义、web-acceptance.md 验收记录
  superpowers/
    specs/            # 设计文档
    plans/            # 每版实现计划
```

**为什么 V0/V1/V2 是独立单文件，V3 才拆包？** 因为抽象是被需求逼出来的：前三版单文件还能并排对照，V3 加了 4 个工具 + 沙箱 + 确认后，一个文件就读不清了。拆包不是「为了像样」，是「不拆就看不懂了」。

---

## 安全设计（V3 起）

### 1. 沙箱

所有文件操作只能发生在 `D:\` 或 `E:\` 之内，`C:\` 一律拒绝（包括只读工具）。实现是 `agent/sandbox.py` 里的 `safe_path()`：

```python
target = (p if p.is_absolute() else base / p).resolve()

# 先看是不是系统目录（回收站、卷影、MSI 临时目录）
if _is_denied(target):
    raise ValueError("该路径属于系统目录，不允许操作")

# 再确认落在任意一个允许的根之下
for allowed in ALLOWED_ROOTS:          # [D:/, E:/]
    if target.is_relative_to(allowed.resolve()):
        break
else:
    raise ValueError("路径越界，只允许操作以下磁盘：D:\\、E:\\")
```

`resolve()` 会把 `..` 和符号链接折回真实位置，所以 `../src`、绝对路径、软链接穿透都会被拒绝；`is_relative_to()` 按路径段比较，`D:\data_evil` 不会被误判成 `D:\data` 的子目录。`search_files` 会跟进符号链接，所以它对每个命中项再验一次根，不只验搜索起点。

注意：沙箱是**全局**的，V3–V6 命令行版与 Web 版共用同一份 `ALLOWED_ROOTS`。想改范围只改 `sandbox.py` 顶部那一处。

### 2. 两道闸门：先批计划，再批动作

V5 起，动手之前有两道独立确认：

**第一道，计划审批**（`v5_planner.py`）：规划阶段结束后打印整份计划，只有输入 `y` 才进入执行；回车或其他输入一律当作拒绝，磁盘不会发生任何变化。

```
批准这个计划? (y/N) y
```

**第二道，写操作确认**（`tools_v4.py`）：`mkdir` / `move_file` / `write_file` 默认只打印计划，用户答 `y` 才执行：

```python
WRITE_TOOLS = WRITE_TOOLS_V3 | {"write_file"}

if name in WRITE_TOOLS:
    plan = describe_write_v4(name, args)      # 含内容预览、是否覆盖
    answer = (ask or input)(plan + "\n执行? (y/N) ")
    if answer.strip().lower() != "y":
        return "用户拒绝了这次操作，未执行。"
```

`ask` 是注入的「问人」函数：命令行版用 `input`，Web 版用 `WebAsk`（把问题变成页面上的确认卡，超时按拒绝处理）。同一个闸门，两种界面。

为什么分开：批计划回答「这件事要不要做」，批写操作回答「这一步现在能不能落盘」。合成一道，等于批了一份 7 步计划就授权 20 次磁盘写入。

`write_file` 还会显示内容预览（前 40 字符），并且目标已存在时必须显式传 `overwrite=true`，否则拒绝覆盖。

### 3. 阶段隔离：规划阶段没有写工具

规划阶段发给模型的工具清单里只有 `list_dir` / `read_file` / `search_files` / `create_plan`，执行阶段才有 6 个写工具。模型自己编一个工具名也调不出来——分发函数会明确返回「规划阶段不能调用 write_file」。权限边界写在代码里，不写在提示词里。

V6 起还有一条：**改计划的能力只给人和页面**。`/skip` `/retry` `/edit` `/add` `/rm` 都不在模型工具清单里，Web 版也只有右栏的计划面板能改；模型能改的只有任务状态（`update_task`）。你批准的是这份计划，它就只能执行这份计划。

### 4. 不提供 shell

本阶段**不提供** `run_shell` 工具。沙箱的保护范围 = 你提供的工具集合；一旦能执行任意命令，应用层路径检查就不够了，需要升级到容器/虚拟机级别的隔离。

### 5. Key 不进文件

API Key 只从 `ARK_API_KEY` 环境变量读取，`.env` 已被 `.gitignore` 忽略。

> 如果这个 key 曾经出现在任何提交或公开位置，请立即去火山方舟控制台作废并重新生成。

### 6. 日志与存档不泄密

V4/V5 的日志写到 `logs/`（已 gitignore）。`user_message` 只记字符数、不记原文；`write_file` 的参数只记 `path / chars / overwrite`，不记全文。日志用于事后查「做了什么、花了多少」，不是用来存档聊天内容。

V5 的会话存档写在 `sessions/`（已 gitignore）。它**必须**保存完整 `messages`——否则恢复出来的模型就失忆了。所以它比日志敏感得多：目录不提交、不分享。日志里也不会出现 API Key（key 只从环境变量读，从不进 messages）。

### 7. Web 版的本机校验

只绑 `127.0.0.1` 还不够：你浏览的任意网页都能向 `127.0.0.1:8765` 发请求。所以 HTTP 层还加了三道：

- `Host` 必须是 `127.0.0.1` / `localhost`（挡 DNS rebinding）
- 带 `Origin` 的请求必须同源（挡跨站 fetch / 表单）
- `POST` 只收 `application/json`（跨站表单发不出这个类型，会先触发预检）

脚本 / curl 没有 `Origin`，照常可用——它们本来就能直接读写本地文件，不算额外风险。确认卡的超时按**拒绝**处理，服务重启后也不会自动续跑。

---

## 设计原则

1. **不用框架**：agent 的骨架很小——「问模型 → 执行工具 → 结果回喂 → 再问」，自己写一遍才能真正理解。
2. **一次只加一个概念**：每版都能独立跑通，且能说清「这一版新增的 X 行解决了什么问题」。
3. **抽象等需求逼出来**：V1/V2 刻意不拆包，V3 才拆。
4. **错误信息是给模型看的**：工具报错返回可读文字，而不是让程序崩——模型据此自我纠正。
5. **危险操作要有人把关**：模型可以提议，但不能单方面执行不可逆操作。
6. **状态要落盘，不能只活在内存里**：V5 的每一步都写 `sessions/`，断了能接着做——「可恢复」不是附加功能，是长任务的必需品。
7. **状态的改动要重新告知模型**：改了计划和预算，模型看不见，它只认对话历史（V6 的教训：过期事实会让它罢工）。

---

## 说明

这是一个**个人学习项目**，不是生产级工具。它的价值在于「每一行都能解释为什么」，而不在于功能完整或性能。

如果你也想走一遍这条路，建议按 `docs/notes/` 的顺序读，然后自己改数值、删一行看报错——那是成本最低的理解方式。
