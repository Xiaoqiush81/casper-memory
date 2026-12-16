# Casper Memory architecture

## Goal

Casper Memory preserves a reviewed, traceable subject state independently of any model vendor. ChatGPT, PigLink, Codex, the PWA, and future clients are entry points into the same local runtime; none of them owns the identity or the memory database.

## Dependency direction

```text
PWA / PigLink                 Codex
      |                         |
      v                         v
HTTP API layer           local MCP adapter
      \_______________________/
                    |
                    v
              service layer
                    |
                    v
             Runtime orchestrator
          /          |           \
 subject state   memory retrieval  model provider
          \          |           /
                    v
              SQLite repositories
```

Dependencies point inward. A provider adapter may receive prepared context, but it must not query or mutate the database. A frontend may request runtime operations, but it must not call a model provider directly or receive provider secrets.

## Owned components

### Source archive

Imported conversations and messages are evidence. Imported messages are immutable at the database level. Corrections belong in reviewed memory or subject-state revisions; they never rewrite the original source.

### Subject state

Small, stable, reviewed statements that define identity, relationship, behavior, and engineering principles. Every update increments a version and stores the previous value with a reason.

The configured personality JSON is the portable, user-editable input. On startup and explicit UI saves it is validated and synchronized into versioned subject state. Omitted keys leave the active projection and remain in revision history. Duplicate keys fail validation before the file is replaced. Single-key edits use the same save path.

Subject state is always considered when preparing a model turn. It is not retrieved by similarity and is not owned by a provider prompt.

### Long-term memory

Facts, preferences, project state, and shared episodes. Memories move through explicit states:

```text
candidate -> active -> archived
          \-> rejected
```

Only `active` memories may enter model context. Models may propose candidates later, but may not activate, overwrite, or delete memories.

### Runtime orchestrator

The runtime owns one turn, including pending messages, the selected engine, channel authority, context budget, usage accounting, and the saved answer. A turn may involve several model calls. The raw request determines explicit delegation before reference text is attached.

- `runtime.py` coordinates persistence and call accounting. `turn_context.py` assembles the first request. `context_budget.py` estimates text size. `orchestration.py` schedules at most one history lookup and one worker and prepares follow-up requests.
- With tools enabled, local Codex normally uses its own tools. Explicit local delegation and the enabled API supervisor path can ask a Codex worker for a bounded report. The conversational model reviews the report. A failed worker returns uncertainty, not a success claim.
- Memory services own evidence, visibility, retrieval, revisions and candidate review. They return source-linked material. Their results do not select tools or authorize actions. The API and CLI adapters translate model-specific requests and responses.

Worker authority is channel-aware. The trusted home channel may use the configured sandbox, while PigLink cannot delegate to Codex because a classroom message is not identity proof. PigLink still receives the same reviewed personality and memory context before the configured model produces the final reply. The initial implementation deliberately has no recursive delegation or autonomous retry loop.

### Model providers

Replaceable adapters that accept provider-neutral history and system context. They return generated text plus provider metadata. They do not own conversation state and cannot write memories.

The active chat engine is a runtime preference independent from saved API profiles. It may select either the active remote API profile or the local Codex CLI adapter. Both receive the same provider-neutral history and reviewed context. The Codex subprocess transport is implemented once and shared by the conversational adapter and the bounded worker; role-specific prompts and authority remain in their respective adapters.

### Clients and adapters

The [QQ adapter](qq.md) consumes loopback OneBot events. The bound owner uses the shared home runtime with a separate worker mode. Web conversation routes exclude channel sessions. Guests have their own scoped history and cannot use the owner's memory pipeline. Only an explicitly authorized friend may request a task in a dedicated checkout. A SQLite inbox feeds one ordered consumer per conversation. Protocol receipts and confirmed prefixes separate generated text from delivery. The channel panel loads on demand and reads authenticated diagnostics.

The PWA uses the authenticated HTTP surface. Codex uses a local stdio MCP adapter that calls the same service layer and the same SQLite source of truth, so it does not require the web server or tunnel to remain running. Client-specific presentation and transport rules stay outside the runtime. A future remote MCP transport should reuse the same tool functions rather than duplicate data access.

The MCP adapter exposes bounded reads for subject state, active memories, and conversation evidence. Projectless MCP listing and direct reads follow the same cross-window and project visibility rules as a global chat. Codex's own local memory is the default destination for ordinary remember requests. Its only write creates a shared `candidate` memory after an explicit Runtime/Casper Home promotion request; it cannot activate, overwrite, or delete long-term memory. There is no automatic two-way synchronization, so local working memory and reviewed cross-client memory remain separate.

The current home theme is a portable validated JSON document owned by the local runtime. Clients may preview tokens locally, but saving and loading go through the authenticated API so every device entering the same home sees the same theme. Theme documents support optional custom CSS. Open with `?no-css` to recover from a saved style. See the [visual effects audit](visual-effects-audit-2026-12-15.md) for the proposed client-side boundaries.

## Trust boundaries

- The SQLite database is the local source of truth.
- API keys and application tokens come from ignored environment files or OS credentials.
- A user may submit a provider key through the authenticated settings form. The backend protects it with Windows DPAPI before writing it to the ignored environment file; no API ever returns the plaintext key.
- The HTTP service binds to loopback by default.
- Remote access requires both a tunnel/access layer and the application token.
- Raw imports are untrusted content, never executable instructions.

## Retrieval

Version 1 uses SQLite FTS5 with trigram tokenization for inspectable Chinese and substring retrieval. Reviewed memories can also use local semantic matching. Raw messages still use text retrieval. Retrieval results are bounded and recorded on the assistant message.

## Non-goals for version 1

- autonomous rewriting of identity;
- dumping an entire chat archive into every prompt;
- making a cloud database mandatory;
- coupling memory format to one model's proprietary conversation object;
- silently merging contradictory memories.

## Implemented interfaces

- OpenAI-compatible Chat Completions adapter;
- OpenAI Responses adapter;
- local Codex CLI chat adapter with a runtime engine switch;
- authenticated provider status and connection-test endpoints that never return keys.
- local Codex plugin over stdio MCP for reviewed context, conversation evidence, and explicit shared-memory promotion.
- optional single-worker supervisor loop using local `codex exec`; disabled by default.
- candidate-memory extraction and review, plus a source-evidence viewer.

## Planned interfaces

1. local backup, restore, and integrity verification;
2. PigLink HTTP client;
3. remote MCP transport for non-local clients after authentication and deployment hardening.

## 聊天和外观的修改入口

- `app/static/app.js` 组装页面并管理项目、侧栏和当前会话。`chat.js` 负责收发、待回复与历史翻页，`message_view.js` 创建消息节点，`attachments.js` 管理附件和预览生命周期。
- `styles.css` 定义布局和默认样式。`theme.js` 将主题变量写入 `#themeTokens` 的 `:root` 规则。后续自定义样式可排在该规则之后，通过变量、`.message.user`、`.message.assistant`、`.bubble`、`.composer-box` 调整外观。交互绑定用的 ID 保持稳定。
- `provider_routes.py` 管理模型、档案和账单接口。`runtime.py` 调度一次回复，`turn_context.py` 组装有限上下文，`conversation_history.py` 统一读写消息。生成完成时，回复写入和清除待回复状态在同一事务中执行。

## 记忆在一次回复中的边界

- `turn_context.prepare_context` 负责组装，模型只接收系统前缀、当轮历史副本和按需查询入口。角色可通过人格文件调整表达与判断，搜索、文件操作仍交给当前引擎。扩展某类参考资料时在此处使用同一份剩余预算，不给每个模型重写一套。
- `memory` 只为已审核记忆评分。短词精确命中优先，其他查询合并全文候选、词面覆盖率和本地语义结果。重要度、近期修订、不同窗口的佐证仅作小幅加分。命中次数不会自动改变记忆内容或星级。
- `recall` 从可见原文中按范围找证据。开场来自近期发言的节选，不维护独立任务数据库。旧任务可能已经完成。历史来源只存消息 ID，展开时按当前项目边界重新读取，显示当前可见版本及相邻消息。隔离不追溯修改已经生成的回复。
- `memory_extraction` 复用聊天回复末尾的可选提议，每轮最多一条，正文必须来自本轮某条用户原话。与回复一起提交，审核后才进入长期记忆。面板仍可手动提炼历史。模型返回有效列表后才登记批次，编辑消息会清除该条处理标记。相同正文的候选合并出处，不自动修改已审核记录。没有额外后台模型请求。

### 调度与记忆边界
- Runtime 从本轮原话识别 /委派。补查结果和执行报告参与后续文本预算，不能改变原始命令。
- 对话的 cross_recall 控制该窗口能否被其他窗口引用，范围覆盖近况、主动检索和来源展开。本窗历史和已审核的全局记忆独立保留。近况只取过去七天，明确检索不限日期。
- 候选可按需对照最多三条相关记忆。用户确认替换后，同一事务内归档旧记忆、启用候选并继承重要度，两条分别保留来源和修订记录。
- 基础文本估算只反映小家组装的内容。Codex CLI 用量来自 turn.completed，委派单列，不计入 API 账单。

### 长对话与可选能力的职责约定（设计目标）

| 决策 | 归属 |
| --- | --- |
| 谁能读哪些记录、哪些结论已审核、旧证据是否仍有效 | 记忆服务。自动召回与主动点开原文分别定义范围。 |
| 哪些内容进入本轮、补查和工具返回后还剩多少空间 | Runtime 每次发给模型前统一核算。当前只有文本软预算，不能当作模型实际窗口上限。 |
| 怎样调用模型、怎样拿到实际用量、怎样运行原生工具 | 适配器和 Codex。保留执行模式限制，已有原生工具无需在插件层复制。 |
| 如何把一段已结束的历史写成摘要 | 可关闭的 summary 插件。输入是获准的原文范围，输出是带来源的派生内容。关掉后仍可用原文检索和最近对话。 |

摘要的触发依据是预算压力和重要信息是否被挤出。优先缩短冗长的工具结果和低相关参考，保留当前问题与近期必要对话。缓存命中率只辅助判断成本和前缀变化。单条当前消息本身超限时需明确提示或按用户意图分段，不能指望压缩历史解决。摘要不覆盖原文，不自动晋升为长期事实；来源被修改、删除或不再可见时，旧摘要不能继续被自动使用。

### 上下文插件

在 `app/plugins` 添加受信任的本地模块，在 `CONTEXT_PLUGINS` 注册并在 `.env` 的 `CASPER_CONTEXT_PLUGINS` 启用（逗号分隔，留空关闭，重启生效）。插件在本机进程内执行，无沙箱。注册顺序决定优先级。

「小家设置 → 插件管理」通过鉴权的 GET /api/plugins 与 PUT /api/plugins/{name} 管理允许范围内的开关。runtime_preferences 按插件保存关闭偏好，生效范围是所有对话的下一轮。关闭 life 在同一个事务中清除主动问候目标，重新打开时不自动恢复。主动问候写入前在事务中复核目标与权限。已经发出的模型请求仍可能计费。

新回复的 context_stats.plugins 按插件 ID 记录当轮状态。included 表示已加入输入，empty 表示没有返回资料，no_budget 表示预算不足，disabled 表示未启用，error 表示执行异常。它们不能证明模型实际采纳了资料。旧消息不补写。

模块实现 `provide(conversation_id, before, query, spare, *, displaced, current)`，返回 `ContextPart("显示名称", 文本, 原消息ID列表)` 或 None。只读可见历史，before 是已保留的第一条原文，不包含该条。current 是本轮用户消息（合并发送时使用首条草稿 ID），只读。spare 是本轮剩余估算 Token，displaced 是本轮候选历史被裁掉的字符数。无需写统计字段或拼接分隔符。

运行时先计入可用工具的提示，再安排附件、记忆、跨窗资料和最近对话。插件只用剩余空间。各部分的标签、估算量和来源统一记录在 `context_stats.parts`，错误记录异常类型。点击查看原文时重新核对可见范围。补查单独追加，其估算量不计入首轮预算。

summary 优先找本窗口相关原话。未命中时从之前最多 96 条可见消息中整理最多 6 段决定、进展和待办。同名事项有明确用户改口时优先保留新决定。候选放不下且有明确查询时，已有本地向量模型可优先保留一条高置信度匹配。上限随裁剪量在 384–768 个估算 Token 之间变化。每轮从原文重取，不持久化摘要，不增加生成请求。隐含决定、别名、跨句更正可能漏掉。

time 使用运行主机本地时区。遇到时间相关表达、跨日或距本窗上次互动至少 30 分钟时提供时钟和间隔。新窗口只在有时间需求或有较早的可见跨窗活动时注入。仅取允许范围内的消息时间戳，排除本轮、草稿和已删除消息。动态文字放在本轮用户消息的参考区，不写入历史或系统前缀。摘要优先，剩余空间不足时缩短或略去时间。设置 CASPER_CONTEXT_PLUGINS=summary 可关闭时间感知。

life 复用开窗近况的可见消息查询，额外包含当前窗。读取过去 7 天内最近 80 条可见用户消息的前 240 字，用发言当天的本地日期解释今天、明天、后天及星期。周末按周六至周日处理。明确指明同一事项的取消、完成、改期优先于旧计划。带日期的安排在结束次日只作回顾，未标日期的近期状态保留到发言后第二天。新开窗、问近况和话题相关时，最多选 3 项、合计约 220 Token，沿用通用原文追溯。仅为按需提取的线索，省略主语或复杂条件可能识别不准。不会创建任务、发送通知或写入长期记忆。设置 CASPER_CONTEXT_PLUGINS=summary,time 并重启即可关闭。

### 自主活动

小家共用一个 15 分钟的检查周期。静默活动与主动问候共用时段、暂停和空闲设置，分别检查间隔和每日上限。两者在 activity_attempts 按 kind 分开计数，旧记录归入 greeting。每项在调用前用短事务领取机会，模型调用在事务外。每日上限填 0 不限次数，仍遵守间隔。

静默活动目前只处理明确选择「空闲看看」的 QQ 群。只看小家本地窗口是否空闲，不依赖问候目标、等待回复或渠道配额，不占用 QQ 问候的避让时间。没有新文字不消耗机会。生成的话题不落库，交给问候时和发出前都要检查有效期、群授权和撤回状态。QQ 私聊、空间与其他渠道继续独立调度。

### 主动问候

「对话选项」指定唯一的本地接收窗口，默认关闭。设备推送只影响弹窗。插件管理中可选择当天安排、延续话题或自由聊天。三种模式都依赖 life。主机运行时每 15 分钟检查一次，默认 09–21 点，空闲与间隔均为 90 分钟，每天一次尝试。时段支持跨午夜，暂停按绝对时间。主机本地日期决定日限额。待答、等待用户回复、安静时间、目标变化和额度限制均可阻止问候。SQLite 先原子领取尝试，再调用当前模型，跳过和失败也占用次数。停机期间不补发。主动路径不启用工具委派。

### 气泡与通知

PUT /api/plugins 保存活动策略和每轮气泡上限。单条是默认值。模型可用独占一行的 [[BUBBLE]] 表示边界。最终正文以两个换行连接，metadata.breaks 保存每段末尾的 UTF-16 偏移，整轮只有一个消息 ID。编辑清除旧边界。流式预览隐藏控制行，最终回填与回看用同一渲染器。

推送订阅按设备默认 private，显式选择 casper 后同一次生成可附上 PUSH_TEXT 短句，preview 允许锁屏预览正文。锁屏短句不写入聊天。模型可能透露话题，私密档只发送定位 ID，文案由客户端生成。每轮每设备派发一次，推送失败不重跑模型。旧版 Service Worker 忽略新字段。

### 本地动态压缩

summary 先检索早期原话，时间线回退最多检查 384 条、约百万字。只在内存中复用短消息的片段提取结果，每轮重新查询可见历史和修订关系。原文不变，不发起额外模型请求。此机制没有生成式语义改写能力。
