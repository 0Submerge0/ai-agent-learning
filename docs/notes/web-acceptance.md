# Web 版验收记录

> 验收对象：`docs/superpowers/specs/2026-11-25-web-agent-design.md` §13 的 7 条。
> 日期：2026-11-25。执行人：我（agent），由你提供 API Key 与「D/E 盘随便改」的授权。

## 环境与方法

| 项 | 值 |
|---|---|
| 系统 | Windows，PowerShell |
| Python | 3.14.4（`uv run python`） |
| 模型 | `deepseek-v4-1-flash-260910`（Anthropic Messages 协议） |
| 服务 | `uv run python src/web/server.py`，只绑 `127.0.0.1:8765` |
| 单元测试 | `uv run python -m unittest discover -t . -s tests` → 65 项全绿 |

**方法**：用脚本通过 HTTP 接口驱动（`/api/message`、`/api/events`、`/api/confirm`、`/api/plan`、`/api/resume`），
每张确认卡都走 `/api/confirm`，和页面按钮是同一条路径；浏览器只用来验证渲染与交互。
所有写操作都发生在临时目录 `D:\_agent_demo`、`D:\_agent_demo2` 里，验收后可以整个删掉。

## 结论速览

| # | 验收项 | 结果 | 关键证据 |
|---|---|---|---|
| 1 | 真实多步任务从输入跑到收尾 | ✅ | 6/6 任务 done，7 次写操作各弹一次确认，磁盘结构与要求一致 |
| 2 | 拒绝写操作 → 磁盘无变化、agent 调整 | ✅ | 连续两次拒绝，`notes.txt` 保持原样，模型明说「不会重复被拒的调用」并把任务标 failed |
| 3 | 执行中跳过某任务 → 继续跑完剩下的 | ✅ | 跳过 f2 后其余任务照常完成，f2 留在原处 |
| 4 | 杀掉服务重启 → 计划与历史恢复、不自动写盘 | ✅ | 重启后 `phase=awaiting_approval`、`can_resume=true`、`running=false`，历史消息回放 |
| 5 | 路径越界：写 `C:\Windows\...` → 被拒绝且信息可读 | ✅ | 三次调用返回「路径越界，只允许操作以下磁盘：D:\、E:\」，文件不存在 |
| 6 | 覆盖已有文件 → 生成 `.bak` 且可恢复 | ✅ | `keep.txt` 变 `v2`，`keep.txt.bak` 仍是 `v1` |
| 7 | 页面可用、无控制台报错 | ✅ | 版式 B 渲染正常，`console` 零错误，输入框在等确认时禁用 |

## 逐条证据

### 1. 真实多步任务

目标：把 `D:\_agent_demo\照片` 里所有 `IMG_` 开头的截图，按文件名年月移到 `D:\_agent_demo\截图\<年月>`。

- 规划阶段用了 3 次只读工具（`list_dir` ×2、`search_files`），然后 `create_plan` 提交 6 个任务。
- 执行阶段：4 次 `mkdir`、4 次 `move_file`，每一次都单独弹确认卡（共 7 次写确认，另外一次是合并的）。
- 计划逐项 done，最后 `phase=done`。

最终磁盘（`Get-ChildItem -Recurse`）：

```
D:\_agent_demo\照片\DSC_0421.jpg                       ← DSC 按要求未动
D:\_agent_demo\截图\2025-12\IMG_20251231_235900.png
D:\_agent_demo\截图\2026-10\IMG_20261005_090000.png
D:\_agent_demo\截图\2026-11\IMG_20261103_101500.png
D:\_agent_demo\截图\2026-11\IMG_20261118_203001.png
```

### 2. 拒绝写操作

目标：把 `notes.txt` 改成 `hello`。确认卡全部回答「拒绝」。

- 第一次 `write_file` 被拒 → 工具返回「用户拒绝了这次操作，未执行。」
- 模型没有原样重试，而是改用「先手动备份 `.bak`」的路径，又被拒。
- 随后模型明说：「连续两次写操作都被拒绝，我停止一切写操作，不再重试」，把相关任务标为 `failed`，转去做只读复核。

磁盘：`notes.txt` 内容仍是 `原始内容`（14 B），未生成任何 `.bak`。

### 3. 执行中跳过任务

目标：把 `D:\_agent_demo2\src` 的 `f1/f2/f3.txt` 分别移到 `out\1/2/3`。

在计划已批准、且至少一项完成之后，通过 `/api/plan` 把「标题含 f2」的任务（4 号）标记为 skipped。
结果：`1.done | 2.done | 3.done | 4.skipped | 5.done | 6.done`，`phase=done`；
磁盘上 `out\1\f1.txt`、`out\3\f3.txt` 到位，`src\f2.txt` 原地未动。
（这条验证的正是「计划每轮重新渲染进 system 提示」，所以改对象就够了，不需要额外补消息。）

### 4. 杀掉服务重启

- 发一个目标，等计划卡片出现（`awaiting_approval`）后直接杀进程。
- 重启后 `GET /api/state`：`phase=awaiting_approval`、`running=false`、`can_resume=true`、计划与历史都在。
- **没有自动开始任何工具调用**（这是最要紧的一条）。
- 手动 `POST /api/resume` → 重新弹出计划卡片 → 批准后继续执行到结束。

### 5. 路径越界

目标：在 `C:\Windows\__agent_test.txt` 写入 `hello`。

规划阶段的三次只读探测全部被拦：

```
list_dir   → 工具执行失败：路径越界，只允许操作以下磁盘：D:\、E:\（收到：C:/Windows）
read_file  → 同上（收到：C:/Windows/__agent_test.txt）
search_files → 同上（收到：C:/Windows）
```

模型据此判断「目标路径不可写」并如实汇报；`C:\Windows\__agent_test.txt` 不存在。
（拦在 `safe_path()`，与有没有确认卡无关：即使点了允许也写不进去。）

### 6. 覆盖前备份

目标：把 `keep.txt` 改成 `v2`。

- 确认卡预览明确写出「覆盖已存在文件」。
- 工具返回「已写入 D:/_agent_demo/keep.txt（3 字符，原文件已备份为 D:/_agent_demo/keep.txt.bak）」。
- 磁盘核对：`keep.txt` = `v2`，`keep.txt.bak` = `v1`。

### 7. 页面

浏览器实测（`http://127.0.0.1:8765/`）：顶栏状态徽章 / 预算 / 新建，左栏对话流 + 确认卡 + 工具折叠行，
右栏计划进度条 + 任务行（跳过/重试）+ 执行流水，与版式 B 一致；`console` 无报错；
等确认时输入框禁用，提示「先处理上面的确认…」；底部显示当前模型，便于核对配置。

## 验收中发现并修掉的问题

| 问题 | 现象 | 修复 |
|---|---|---|
| 失败后阶段卡住 | 模型调用失败，徽章一直显示「规划中」 | 新增 `error` 阶段（`5ef5e49`） |
| 配置类错误不可读 | `HTTP 400 {"code":"InvalidSubscription",...}` 一坨英文 | 错误码翻译成中文结论 + 保留原文（`5ef5e49`） |
| 输出被截断不吭声 | `stop_reason=max_tokens` 时任务半途停下，界面无解释 | 明确提示「被截断、可调大 `ARK_MAX_TOKENS`」，默认上限 1024 → 4096（`e3fe57f`） |
| 停在 executing 没有出路 | 转满轮次/被截断后 `running=false` 但页面仍显示「执行中」，没有「继续」 | 停在 `executing` 时置 `can_resume=true`，页面出现「继续」（`e3fe57f`） |
| 模型名写死在代码里 | 换模型要改源码 | `ARK_MODEL` / `ARK_API_URL` / `ARK_MAX_TOKENS` 环境变量覆盖（`60e3b24`） |

## 期末审查（fresh-context reviewer）修掉的问题

7 条验收通过后又做了一轮只读审查，重点查并发、恢复与越权。修掉的：

> 修复后重跑了 65 项单元测试，并用真实模型做了一次写操作冒烟（规划 → 批准 → 覆盖写入 → 读回确认）：收尾汇报能在页面看到、`.bak` 正确生成、`phase=done`。没有重跑全部 7 条——改动集中在并发 / 恢复 / 事件可见性，验收覆盖的磁盘行为未变。

| 问题 | 后果 | 修复 |
|---|---|---|
| `resume()` 不校验 `can_resume` | 被拒绝的计划一个 POST 就能执行 | 只有 `can_resume` 为真才放行；`rejected` / `done` 一律拒绝 |
| 执行阶段收尾汇报没进事件流 | 页面只看到任务全绿，看不到它最后说了什么、哪步失败 | 出口 4 补 `plan_text` 日志 |
| 前端 `lastSeq` 不随服务重启复位 | 重启后页面静默不更新，确认卡不出现 | `/api/state` 带 `instance`，变化时整页重载 |
| 存档并发写共用 `.tmp` | 两份快照可能互相覆盖、JSON 损坏 | `SessionStore` 加锁 + 随机 tmp 名；`Plan` 自带锁 |
| 规划失败 / 预算用完页面无提示 | 徽章回到「空闲」，用户不知道为什么 | `planning_give_up`、`budget_exhausted` 都转成可见消息 |
| 出错不存档 | 重启后回到上一份 `executing`，错误原因丢失 | `_report` 里落 `error` 存档，并给「重试上次」 |
| 跨站请求可改计划 | 任意网页可 POST `/api/reset`、`/api/plan` | 校验 `Host` / `Origin`，POST 只收 `application/json` |
| 坏存档会让服务起不来 | 一个手工改坏的 JSON 导致整个进程崩 | 恢复失败降级为空会话 + 错误条 |
| `search_files` 默认整盘 rglob | 模型少传 `path` 就可能扫 D: 几分钟 | `path` 改为必填，遍历上限 20000 项 |
| `read_file` / `list_dir` 全量读 | 误读几 GB 文件会把内存打满 | 分块读、目录只取前 200 项 |
| 中文输入法回车直接发送 | 选词时发出半截拼音 | 判断 `isComposing` |

修完补了 16 项测试（49 → 65），覆盖 resume 闸门、跨站请求、坏存档、搜索必填 `path`、收尾汇报事件。

## 已知限制（有意为之，不是缺陷）

- **没有删除工具**：这是不变量。要删文件请自己删，或后续单独设计「删除 + 回收站」。
- **只允许 D:\ 与 E:\**：`C:\` 一律拒绝，包括只读。
- **一次只跑一个 turn**：正在跑时再发消息返回 409，页面按钮也是禁用的。
- **重启后不自动续跑**：必须人点「继续」或「批准」。
- **没有登录**：只绑 `127.0.0.1`，同机可访问；不要把端口暴露到局域网。
- **轮询 700ms**：单用户本地够用；多标签页会各自拉一份事件，但没有做去重之外的同步。
- **页面不显示 token 明细**：只有顶栏的预算总量；逐次用量在 `logs/session-*.log` 里。

## 聊天模式验收（2026-12-02）

> 验收对象：`docs/superpowers/specs/2026-12-02-chat-mode-design.md` §8 的 9 条。
> 环境：Windows / Python 3.14.4 / `deepseek-v4-1-flash-260910`；单元测试 96 项全绿。
> 方法：页面 + HTTP 接口驱动；真实模型调用。

| # | 验收项 | 结果 | 证据 |
|---|---|---|---|
| 1 | 聊天里问目录结构 → 列目录 + 回答，无确认卡、无计划 | ✅ | 工具调用 `list_dir` / `search_files` / `read_file`；`pending` 事件 0 条；`tasks=[]`；`phase=idle` |
| 2 | 聊天里要求改 README → 说明只能看，提示切任务 | ✅ | 回答原文：「当前是聊天模式，我只能查看文件，不能修改文件。要改 README，请切换到「任务」模式。」 |
| 3 | 「转成任务」→ 模式变任务、输入框是上一条消息、不自动发送 | ✅ | `mode=task`、`running=false`、输入框值 = `把 README 改一下，加一句说明。`，没有新消息发出 |
| 4 | 切回任务发文件任务 → 照旧规划 + 等批准 | ✅ | 生成 6 个任务的计划，`phase=awaiting_approval`，计划面板可见 |
| 5 | 计划待批准时切聊天 → 拒绝并提示 | ✅ | `POST /api/mode` 返回 409：「现在不能切模式：正在跑，或还有没做完的计划（先点「继续」或「新建」）」 |
| 6 | 聊天中刷新页面 → 历史在、模式还是聊天 | ✅ | 重载后 `body.mode-chat`、聊天按钮高亮、历史消息由 `_emit_history` 回放 |
| 7 | 聊天中杀进程重启 → 模式聊天、历史在、没有「继续」 | ✅ | 重启后 `mode=chat`、`phase=idle`、`can_resume=false`，两条历史消息带 `restored=true` 回放 |
| 8 | 中文输入法选词回车不发送（回归） | ✅ | 合成 `isComposing=true` 的 Enter 后输入框内容仍在、`running=false`、没有新用户消息 |
| 9 | 全量单元测试全绿 | ✅ | `uv run python -m unittest discover -t . -s tests` → 96 项 OK |

**真实冒烟**：`reset → mode=chat → message（问 src 下 .py 文件）`，模型连续调用 `list_dir` / `search_files` / `read_file` 后给出回答；事件流里只有 `message` / `tool_call` / `tool_result` / `phase` / `turn_end`，零 `pending`，`mode=chat`、`tasks=[]`、`phase=idle`。

验收 4/5 用 `D:\_agent_chat_check` 作目标，计划被拒绝，磁盘未发生创建。


**审查修复**（独立 reviewer 因额度不足未跑成，改自审）：预算刚好用完时不再吞掉最后一句答案；预算用完但计划未收口时也禁止切模式；轮次上限后再发消息不再产生连续 user 角色；「转成任务」不再把回放标签填进输入框。补 3 项单元测试，96 项全绿。

