# Casper Memory

小猪与 Casper 共用的本地优先 AI 运行时。聊天记录、长期记忆和来源证据保存在本机 SQLite；模型只是可替换的生成引擎。

[本地启动](#启动) · [更新记录](CHANGELOG.md) · [运行时架构](docs/architecture.md) · [数据模型](docs/data-model.md) · [界面性能](docs/ui-performance.md)

## 文件与跨平台协作

- 在小家或已绑定的主号私聊里，可以说「把今天的清单做成一份 Markdown 文件，再给我一张 PNG 文字卡片」。每轮最多四份，支持 TXT、Markdown、CSV、JSON、纯文本 Word、文字排版 PDF、PNG 和文本组成的 ZIP。Word、PDF、ZIP 目前只供下载。图片与文件由本机生成，模型不能通过文件名读取本地路径。
- 在「渠道管理 → TG/DC → 人物管理」填好友的数字账号。可以同时填写 QQ、Telegram 和 Discord。只有确认是同一个人才打开共用记录。人物的每日回应上限合计计算，群聊和主号独立。暂停人物会同时暂停关联账号。
- 普通好友只能聊天和使用已开放的附件功能。选择「可信协作者」并勾选项目后，对方可以用本机 Codex 执行开发命令、修改代码、构建测试、提交、用本机 Git 身份推送主线或新分支，并将成果发回发起任务的私聊。工作范围限制写入，不能保证隔离所有文件读取。请只授权可信账号。全选只包括保存时的项目。
- 有项目的好友可以直接在私聊描述工作，或用 `/委派 检查测试失败原因` 明确开工。单独发 `/任务` 查进度，不排队、不调用模型、不扣轮数。开启共用记录后可跨平台查询。已有项目登记沿用之前的交付范围，切换「普通好友」撤销派工。主人身份只来自本机绑定。
- 可分两次说「修复并测试，暂不提交」「把刚才的结果提交并推送」。专用副本初始应处于仓库主分支，要求另开分支时可以指定名称，之后沿用该分支。本机副本使用同名原项目 origin 的 GitHub HTTPS 地址，面板导入的副本使用选中的 GitHub 仓库地址和本机 gh 身份，推送包含当前分支此前的本地提交，不强推。交付前请核对副本中已有改动，多个仓库逐个交付，遇错停止。
- 「从 GitHub 选择仓库」通过本机已登录的 gh 读取自己、组织和受邀协作的项目。搜索和多选后保存，首次只下载所选的新副本。GitHub 不可用时仍可选本机项目。可信协作者能以本机 GitHub 身份在所选仓库提 Issue、评论、发 PR、查看 CI、审查和按要求合并。仅给信任的人开放。不会自动授权以后新增的仓库。主号打开「可修改工作区」后也能用，TG/DC 主号私聊请加 /委派 前缀。详见 [从聊天操作 GitHub](docs/qq.md#从聊天操作-github)。
- `CASPER_QQ_WORKSPACES` 指向独立的 Git 协作副本父目录。`CASPER_PROJECT_TARGETS` 可选，指向同名原项目的父目录。面板只导出相对协作起点的已跟踪改动，包括新增且已加入暂存区的文件。原项目工作区干净、原项目 HEAD 与协作起点相同、预览未过期才允许应用。该操作不提交、不推送。
- Telegram 和 Discord 机器人各自设置主号的主动联系。按电脑时区，每 15 分钟检查一次。只对有过回复的主号生效，模型可选择跳过。同一个聊天节点不会因网络错误自动重发。

## 从一轮聊天开始

1. 在电脑上[启动服务](#启动)，打开 <http://127.0.0.1:8787>。可以先用 `demo` 验证界面和消息保存，再接入本机 Codex 或 API。
2. 想把几句话一起发给模型时，点「即时回复」切到「手动回复」。每次点箭头只把消息存到本地。输入框清空后，原位出现「生成」，点它才会合并请求。继续打字会切回箭头。
3. 点 Casper 名字旁的「详情」，按需查看本轮参考、插件状态和模型返回的用量。缓存命中数取自模型服务，和主屏幕应用的版本缓存无关。

## 在小家设置里调整回复

| 想做什么 | 在哪里调 |
| --- | --- |
| 给长对话补充早期线索 | 「插件管理」中启用动态上下文压缩。它按剩余预算摘录早期内容，不另调模型，也不改原文。时间感知和近期生活与约定可分别开关。 |
| 让一轮回复分成几条 | 「插件管理 → 回复气泡」选择单条或最多 2～4 条。短回复可以只发一条。 |
| 让 Casper 主动问候 | 启用「近期生活与约定」，在目标窗口的「对话选项」勾选「在这里主动问候」。在「插件管理 → 自主活动」打开全天候，或按电脑时间选择时段（如 22:35 至次日 06:20），然后保存。约每 15 分钟检查一次，全天候仍遵守空闲时间、尝试间隔、每日上限、等回复和暂停设置。主动生成可能消耗模型额度。 |
| 更新主屏幕应用 | 点「检查更新」，有新版时按提示刷新。无需删除主屏幕图标。 |

## iPhone 主屏幕与回复通知

用 Safari 打开 自己部署的 HTTPS 地址，通过「分享 → 添加到主屏幕」安装。若有「作为网页 App 打开」，保持开启。iOS 16.4 及以上从主屏幕图标启动，进入侧栏底部的「小家设置 → 回复通知」，点「开启通知」并允许，再发一条测试通知。

通知按设备订阅。小家的即时回复和手动生成成功后都会通知所有已订阅的设备。默认「私密提醒」不含聊天内容。也可按设备选择「Casper 写一句」或「正文预览」，前者可能透露话题，后者会在锁屏显示原话。点通知可打开对应对话。关闭推送后，站内主动问候仍可运行。电脑端需要运行并联网，手机不用常开网页。关闭通知可在同一个面板操作。重装服务时保留本地数据库和 `data/webpush.pem`（首次订阅时生成的签名私钥），不要提交到仓库。

## 当前能力

- 本地 PWA 聊天界面，适配桌面和手机
- 手动模式下，待回复消息独立于其他窗口，不参与记忆提炼和历史检索，生成失败可重试。模式偏好保存在当前浏览器。
- 点消息旁的「•••」可修改本地消息或从聊天与检索中隐藏单条记录。导入原文只读。不会重写后续回复或单独保存的记忆，不清除原始附件及账单。
- SQLite + FTS5 保存会话、消息、候选/正式记忆和修订记录
- 增量导入 ChatGPT 的 `conversations.json` 或完整 ZIP。已有窗口保留本地标题和项目，原消息按 ID 去重，旧包不会覆盖较新时间戳对应的分支。网页逐个提交 ZIP 分片，中断后可重选同一文件续补。
- 每轮带最近最多 24 条消息。在剩余预算内，按关键词从更早的可见对话中找原话，最多 3 段、约 384 Token。没有合适结果时再从之前的 48 条用户发言中提取约定。历史片段不会自动成为长期记忆。
- 聊天历史默认全局检索，同项目优先。在项目设置勾选「仅在本项目内检索聊天」可双向隔离该项目的历史。独立审核启用的记忆仍全局共享。设 `CASPER_CROSS_WINDOW_RECALL=0` 关闭跨窗。
- 新窗口首轮额外带入最多三个其他窗口近期发言，不写回用户消息。追问会参考最近几轮话题。五星记忆和四星偏好、关系优先常驻。默认文本目标 16384 Token（`CASPER_TEXT_TOKENS`），先保护当前问题与近期对话，超长当前问题保留全文。
- 在回复详情里点「查看原文」可按当前权限查看引用及前后文。手动提炼每批最多 12 条，仅产生候选。有效返回后标记本批已处理，编辑未引用的消息后可再次提炼。
- 缺少历史细节时，模型可按提示输出 `SEARCH_HISTORY: 关键词` 主动补查一次。自动检索只在本地运行，主动补查会把最多 3 段结果交给模型再生成一次，API 用量累加。回复详情里区分本窗、跨窗与补查数量。
- 按关键词检索相关正式记忆，并显示本轮使用的记忆
- 可在界面编辑、导入和导出独立人格 JSON，保存后自动留下主体状态修订记录
- `demo` 模型用于无密钥验证
- OpenAI Responses 与 OpenAI-compatible Chat Completions 两套可替换适配器
- Runtime 可在本机 Codex 聊天与当前 API 档案之间切换；两边共用会话、人格和记忆
- 界面可查看非敏感配置状态并做真实连接测试，测试不会写入聊天记录
- “模型接口”可保存、编辑、切换和删除多个 API 档案（如 OpenAI、DeepSeek 或其他兼容服务）
- 宅邸主题可实时预览、保存到运行时，并支持 JSON 导入导出；内置夜灯、奶油晨光和深海玻璃预设
- API 密钥只从环境变量读取，不写入数据库或前端
- 页面提交的档案密钥会用 Windows 当前账户 DPAPI 加密后写入忽略的 `.env`；后端永不把明文返回页面
- Codex 本地插件可按需读取主体状态、正式记忆和会话证据，并只能提交待审核候选记忆
- 可选的监工模型 → Codex 工人 → 监工验收闭环；默认关闭且单轮最多派工一次

## 可选的本机语义召回

在项目虚拟环境运行 `python -m pip install -e ".[semantic]"`。从
[Xenova/bge-small-zh-v1.5](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/main)
下载 `tokenizer.json` 和 `onnx/model_quantized.onnx`，放入数据目录的
`models/bge-small-zh-v1.5/`，后者重命名为 `model.onnx`。没有模型时仍可使用关键词检索。
在 .env 中设置 `CASPER_SEMANTIC=0` 并重启相关进程可以关闭。模型不随 Git 分发。

短词直接命中时跳过向量计算，其他查询将高置信的语义结果和词面命中一起排序。每个进程独立运行单线程 CPU 推理，按重要度和更新时间取前 128 条已启用记忆，
用标题与标题加正文的余弦相似度均值排序。首名至少 0.50 且领先至少 0.025 才补一条。
每段输入最多 256 个分词，长文后部仍由全文检索覆盖。分数不是概率。
向量只在进程内按标题和正文缓存，重启后重算。原始聊天、附件和待审记忆不进入向量检索。

## Codex 接入

“模型接口”中的“本机 Codex”可直接作为 Runtime 的聊天引擎，不需要 API Key。它与 Codex 工人共用同一个底层 CLI 调用器，但聊天和施工权限保持独立；可用 `CASPER_CODEX_CHAT_MODEL` 指定聊天模型，留空则使用 Codex 当前默认模型。

Codex 通过本地 stdio MCP 子进程接入，不依赖网页服务或 ngrok 常驻。插件启动时使用本项目虚拟环境运行 `python -m app.mcp_server`，访问的仍是 `data/casper.db`。

当前工具包括：

- `get_home_context`：按任务读取主体状态与少量相关正式记忆
- `search_reviewed_memories`：定向搜索已审核记忆
- `list_recent_conversations` / `read_conversation`：按需查看原始会话证据
- `propose_shared_runtime_memory`：仅在用户明确要求同步到 Runtime/宅邸时提交共享候选记忆，不能直接激活、覆盖或删除正式记忆

本地插件 `casper-home-memory` 通过本机 marketplace 单独安装。插件变更后需重新安装，并新建 Codex 任务以加载新的工具定义。

普通的“记住这个”由 Codex 自己的本地记忆处理；Runtime 不自动镜像本地记忆。只有“同步到 Runtime”“放进宅邸共享记忆”这类明确指令才会调用共享候选工具，并继续经过人工审核。

## 监工与 Codex 工人

在 `.env` 中配置：

```dotenv
CASPER_CODEX_MODE=disabled
CASPER_QQ_CODEX_MODE=disabled
CASPER_CODEX_WORKDIR=D:\path\to\trusted-workspace
```

`CASPER_CODEX_MODE` 可取 `disabled`、`read-only` 或 `workspace-write`。启用后按小家当前引擎选择执行方式。

- 本机 Codex 在工作目录内直接回答、按需联网或执行任务，遵守配置的读写权限。普通轮次只启动一次 CLI。按需追查旧对话时会带着检索结果再请求一次。要单独派工并复核，在消息开头写 `/委派`。
- API 模型按需派工，随后审阅报告。独立搜索任务运行在临时目录，使用只读 `codex --search exec --ephemeral` 并核对联网事件。Codex 消耗登录账号的额度，API 决策和复核分别计费。
- PigLink 和 `disabled` 模式不启用本机直接执行或派工。

第一版不递归派工、不自动返工。Codex 失败会作为明确失败报告交回监工，不会伪装成施工成功。

## 启动

PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m app
```

环境已经安装过以后，也可以直接运行：

```powershell
.\start.ps1
```

让服务在关闭终端后继续运行：

```powershell
.\start-background.ps1
.\status.ps1
```

没有自有域名时，可使用 ngrok 账号附带的固定开发域名：

```powershell
.\start-ngrok.ps1
.\status-ngrok.ps1
.\stop-ngrok.ps1
```

首次使用前需要运行一次 `ngrok config add-authtoken <账号令牌>`。访问地址只代理本项目的 `8787` 端口，不会改变系统或模型 API 的代理出口。

本机使用从 ngrok 官方下载页取得的独立客户端，放在 `tools/ngrok/ngrok.exe`；该二进制不进入 Git。

远程入口可选。请先将部署配置改为自己的域名和源站。Cloudflare Worker 会把请求转发给固定 ngrok 源站并去掉免费版浏览器警告；Worker 源码和 Wrangler 配置保存在 `cloudflare/`。重新部署使用：

```powershell
npx --yes wrangler@latest deploy --config .\cloudflare\wrangler.jsonc
```

这条链路仍依赖本机 Runtime 与 ngrok 进程在线；Cloudflare 不会保存聊天或记忆数据。

需要登录 Windows 后自动启动本地运行时与远程入口时：

```powershell
.\install-autostart.ps1
```

撤销使用 `.\remove-autostart.ps1`。ngrok 在进程存活时会自行重连；自启项不会改变浏览器、模型 API 或其他程序的代理设置。

打开 <http://127.0.0.1:8787>。端口可通过 `.env` 中的 `CASPER_PORT` 修改。

默认使用 `demo` 供应商。推荐运行配置脚本，密钥输入不会回显：

```powershell
.\configure-provider.ps1
```

使用 OpenAI 官方 Responses API 时，在 `.env` 中对应为：

```dotenv
CASPER_PROVIDER=openai-responses
CASPER_MODEL=your-model-id
CASPER_API_BASE=https://api.openai.com/v1
CASPER_API_KEY=your-key
```

使用第三方或本地的 OpenAI-compatible Chat Completions 服务时，对应为：

```dotenv
CASPER_PROVIDER=openai-compatible
CASPER_MODEL=your-model-id
CASPER_API_BASE=https://api.openai.com/v1
CASPER_API_KEY=your-key
```

修改后需重启后台服务。模型密钥不会通过状态接口或前端返回；“模型接口”页面只显示是否已配置，并用一条不入库的短请求验证连接。

## 后台自动恢复

运行 `install-autostart.ps1` 会安装隐藏的 Windows 任务 `CasperMemory-Recover`，替代旧的注册表登录启动项：进入 Windows 桌面时及之后每分钟执行一次短检查，先检查本地服务，再检查 ngrok；已有进程不会重复启动。任务以当前 Windows 用户运行，不保存账号密码，也不增加常驻轮询程序。

意外退出后通常在下一次检查恢复；不保证修复进程卡死、账号授权失效或持续网络故障。睡眠、关机、注销期间不提供远程服务。

需要长期停止时，先运行 `remove-autostart.ps1`，再运行两个 stop 脚本；否则恢复任务会把手工停止的进程重新启动。ngrok 日志位于 `data/runtime/ngrok.*.log`，上一轮保存在同名 `.previous` 文件。

## 数据位置

- `data/casper.db`：主数据库
- `config/personality.json`：当前人格源文件；可用 `CASPER_PERSONALITY_PATH` 改成其他绝对或相对路径
- `config/personality.default.json`：新建人格文件时使用的默认模板
- `config/theme.json`：电脑和手机共用的当前宅邸主题
- `config/theme.default.json`：初始主题模板
- `data/imports/`：导入文件的本地副本（首版尚未自动保存）
- `backups/`：未来的加密备份目录

`data/`、`backups/` 和 `.env` 默认不进入 Git。

修改 `.env` 中的人格路径后需要重启服务。界面里的“人格配置”支持 JSON 导入、导出和保存；保存会原子替换源文件，再同步到数据库。文件里删掉一项不会自动删除数据库中的既有主体状态，避免一次误删造成身份丢失。

## 安全边界

服务默认只监听 `127.0.0.1`。通过 ngrok 远程访问时仍由 `CASPER_APP_TOKEN` 做应用层鉴权；不要直接把端口暴露到公网。
