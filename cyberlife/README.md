# CyberLife（赛博生活）

状态：v0.3.4 开发版 | 2026-11-27 | CL-304B1 受控 AI 记忆/日记草稿（模拟验证通过）

## 1. 背景与依据

将单一 AI 伴侣扩展为可配置多个虚拟角色、具有独立记忆、支持群聊和可控主动行为的个人 AI 社交实验平台。以本地聊天为核心，再接入授权的 QQ、X、B站等渠道，逐步扩展信息获取、内容创作与数字生活能力。

原始参考：[用户指定的共享方案](https://chatgpt.com/s/t_6b07dcbfe3308191a53fa3f5e21bac35)。本次只获得共享页外壳，未能获取正文。已知需求来自此前讨论：可设置人格、QQ聊天、查看X信息、B站发帖、多角色群内自行对话。其他细节（技术栈、默认限制、模块结构等）是本轮拟定方案，并非原文或用户已确认决定。需在编码前完成原文对照和技术选型确认。

## 2. 范围

- MVP：本地单用户、角色编辑、私聊、有限轮次的多角色群聊、模型配置、聊天持久化、取消、重试、费用上限。
- 后续：长期记忆、角色主动消息与日程、可授权渠道、内容草稿与审核、可选图片/语音。
- 非目标：真实社交账号替代或伪装、绕过平台限制、无审核对外发帖、无限自动对话、生产视觉工程集成。严禁访问主工程、PLC、工控机、内部服务或凭据。

项目物理位置为 D:\Code\ToolsProject\cyberlife，现随独立工具仓库管理，后续仍可独立建库，不与 VisionFlowMaster 链接或共享运行数据。首批前后端及兼容模型网关已建立，具体环境和验证结果见 validation.md；DeepSeek 普通聊天已由用户人工确认返回内容；本轮自动化不调用真实供应商。

## 3. 文档入口

| 文件 | 用途 |
|---|---|
| [详细设计.md](详细设计.md) | 功能、系统架构、模块、状态机、运行策略 |
| [data_contract.md](data_contract.md) | 数据库、接口、事件、配置约束 |
| [ui_design.md](ui_design.md) | 页面、交互、错误和权限状态 |
| [frontend_design.md](frontend_design.md) | 方案 B：浅紫三栏 UI、组件文件职责、接口字段映射 |
| [model_gateway_design.md](model_gateway_design.md) | CL-104B 模型网关、授权、迁移及预算设计 |
| [group_chat_design.md](group_chat_design.md) | CL-201 群聊调度、成员、迁移及验收 |
| [runtime_design.md](runtime_design.md) | CL-202A 并发、暂停、超时及启动退出管理 |
| [group_gateway_design.md](group_gateway_design.md) | CL-202B 多模型群聊、发言计划及授权 |
| [memory_design.md](memory_design.md) | CL-301 本地长期记忆、检索与隐私边界 |
| [social_design.md](social_design.md) | CL-302 角色关系、日记、构建版本标识 |
| [provider_compatibility.md](provider_compatibility.md) | 供应商兼容候选及验证计划 |
| [provider_gateway_design.md](provider_gateway_design.md) | CL-303A 供应商预设、局域网白名单、DPAPI 密钥与协议兼容 |
| [context_design.md](context_design.md) | CL-304A 私聊记忆、关系外发授权及预算 |
| [draft_generation_design.md](draft_generation_design.md) | CL-304B1 受控 AI 记忆和日记草稿 |
| [deployment.md](deployment.md) | Windows开发与发布、数据保护、渠道准入 |
| [task.md](task.md) | 分阶段任务及依赖 |
| [validation.md](validation.md) | 验收用例与验证记录 |
| [decision_log.md](decision_log.md) | 设计取舍与待确认项 |
| [AGENTS.md](AGENTS.md) | 后续 AI 编码约束 |
| [Git 本地管理规范](../GIT_WORKFLOW.md) | 每批功能验证、审查、独立本地提交及回退 |

## 4. 建议实施顺序

先做 Mock 模型可验证的本地聊天闭环，再接入真实模型，之后完成群聊和记忆；外部社交平台与主动行为最后接入。阶段门槛见 task.md。外部调用默认关闭。兼容模型网关、多模型群聊及授权已实现并通过本地模拟接口验证；真实供应商联调、金额上限及完整异常矩阵仍待完成。

## 5. Windows 一键启动与开发入口

日常使用：双击 `Start-CyberLife.bat`，保持控制台开启。FastAPI 同时提供网页及 API，默认监听 http://127.0.0.1:8765/，启动成功后自动打开本地私聊。顶部按钮可以切换独立演示模式；刷新保留模式，不自动重发消息。关闭浏览器不会停止服务；在启动控制台按 Ctrl+C 并退出可停止，正常退出保留历史。

CL-202A 起，重复双击启动会验证同一数据目录的管理实例身份，通过后打开已有网页，不启动第二个服务。退出可在系统设置的“调度与服务”中点击“退出软件”，或双击 Stop-CyberLife.bat。Restart-CyberLife.bat 先安全停止已验证实例，成功后启动；端口空闲时直接启动，端口被未知实例占用或停止失败则中止，不强杀进程。退出后网页显示已退出，双击 Start-CyberLife.bat 或 Restart-CyberLife.bat 启动，再打开新网页或点击“启动后重新连接”；浏览器不能直接启动本机脚本。首次从 CL-201 或更旧版本升级仍需先用原控制台 Ctrl+C 退出。新版构建目录为 frontend/dist-v7-drafts，保留旧资源，数据库首次启动时自动备份并迁移至 schema v7。

默认允许2个会话运行并发，额外等待队列32个，排队超时60秒，整个执行运行超时300秒，单轮超时120秒；可在用户数据目录 config.toml 的 runtime 段配置，参考 config.example.toml。全局暂停只拒绝新任务，已有运行和排队任务继续。停止服务取消全部活动及排队运行，保留已提交消息。设置页显示运行与等待数量。

首次准备或源码更新后：双击 `Prepare-CyberLife.bat`，需要已安装 Python 3.11 和 Node.js/npm，并允许下载依赖。脚本创建/复用 .venv、安装后端、按 npm 锁文件安装前端依赖并重新构建。启动脚本不自行安装，不杀占用端口的其他程序。自定义端口以用户配置为准，单服务启动无需另改代理。

独立 API 开发或手工准备也可从本目录执行：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".\backend[dev]"
.\.venv\Scripts\python.exe -m cyberlife
# 另开终端验证：
Invoke-RestMethod http://127.0.0.1:8765/api/v1/health
# 自动化用例：
.\.venv\Scripts\python.exe -m pytest backend/tests
```

GET /api/v1/session 获取进程级临时 token，随后业务请求携带 X-Session-Token；写请求必须使用 application/json（取消传空对象）。仅限本地环回，不提供公网部署方案。默认用户数据位于 %LOCALAPPDATA%\CyberLife，配置文件 config.toml 可参考 config.example.toml。Mock 预算采用保守 UTF-8 字节估算，不代表真实模型 token 或费用；真实费用为空。

## 6. 首版 Web 界面

见 [frontend/README.md](frontend/README.md)。先安装适配的 Node.js LTS（建议 22），在本目录执行：

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev
```

打开 http://127.0.0.1:5173 ，默认显示独立群聊演示。演示无需后端、不会写数据库，预算为样例；切换顶部“演示模式”按钮进入本地私聊后，才连接已启动的 Mock 后端。前端开发代理使用默认后端端口 8765。已生成 package-lock.json，日常重建依赖使用 npm ci；前端构建及演示浏览器验证通过，详情见 validation.md。

## 7. CL-104B 模型配置

先正常退出旧服务，再双击 Start-CyberLife.bat。当前构建目录为 frontend/dist-v7-drafts，旧 dist、dist-v2、dist-v3 保留；旧库逐级迁移至 schema v7，各阶段在用户数据根目录 backups 生成一致的 SQLite 备份。

在本地模式“系统设置 → 模型管理 → 添加模型”填名称、供应商公开 HTTPS Base URL（包含相应 /v1 等前缀）、模型 ID、专用密钥环境变量名及参数。密钥环境变量名须以 CYBERLIFE_API_KEY_ 开头；不需要密钥的服务留空。新增后停用，编辑启用后，可在角色库编辑角色并绑定模型。点击获取模型列表需单独确认，只查询 /models；手填模型 ID 也可。发送私聊及失败重试时会确认模型地址及历史数据范围。

密钥不填入软件表单或仓库文件。以当前 PowerShell 进程为例，在停止旧服务后执行以下命令（变量名须与模型配置一致）：

```powershell
cd D:\Code\ToolsProject\cyberlife
$secret = Read-Host "API Key" -AsSecureString
$env:CYBERLIFE_API_KEY_DEFAULT = [System.Net.NetworkCredential]::new('', $secret).Password
try { & .\Start-CyberLife.bat } finally { Remove-Item Env:CYBERLIFE_API_KEY_DEFAULT -ErrorAction SilentlyContinue; Remove-Variable secret -ErrorAction SilentlyContinue }
```

此方式仅本次进程及子进程可读取环境变量，不持久化到应用数据库；环境变量并非 OS 凭据保险库，图形化安全密钥存储待后续。API 仅支持兼容文本 Chat Completions SSE（要求正常 finish 与 [DONE]，请求 usage），暂不兼容所有供应商或私网、本地模型地址。Token 预算是本地估算/报告结算控制，非供应商账单硬上限；实际金额未知。真实 API 调用会发生外部数据传输及可能费用。

## 8. CL-201 本地群聊

在本地模式（顶部“本地私聊”为当前模式名称），先在角色库创建至少两个启用的角色，可使用 Mock 或已启用的兼容模型。点击新建会话，选择群聊，勾选2～10个角色，可上下移动调整发言顺序并填写名称。聊天顶部设置1～10条回复（默认3）；@可指定首位发言者。一次发送产生一个有限 run，所有已完成的 AI 回复存入实际群聊数据库。运行中可以停止；已完成回复保留。管理成员需停止运行，新加入或重新加入角色仅读取加入后消息。失败重试只补最近失败运行未完成轮次，不重复写用户消息。CL-202B 已支持外部模型参与群聊；发送与重试时先取得本次计划，涉及外部请求时必须确认角色、供应商地址、轮次、历史范围及输出上限。不同供应商可能接收彼此的回复，输入量和金额未知，预算不足可能提前停止。修改成员、角色、模型或历史后旧授权失效；运行中配置变化停止后续轮次，已开始的请求不能撤回。纯 Mock 计划无需外发确认。Mock 回复为固定测试文本，不代表模型真实思考。详细设计见 group_chat_design.md。

## 9. CL-202B 多模型群聊使用步骤

先设置并启用兼容模型（密钥环境变量、HTTPS Base URL 和模型 ID 见第7节），在角色库绑定模型；新建群聊或管理现有群成员，设置回复轮次，发送时审阅发言计划并明确确认。建议首次只用不含敏感信息的单轮测试。任何模型调用仍可能产生实际费用，取消不代表不计费。没有供应商硬金额上限，不将测试接口通过视为真实供应商验证。CL-202B 当时 schema v3 不变；CL-301 首次升级将迁移至 v4。

## 10. CL-301 长期记忆

本地模式左侧“记忆”进入管理页，选择私聊或群聊，手动新增记忆或点击“从聊天提炼”。本地规则扫描最近50条用户消息，候选经批准才参与关键词检索。每会话最多500条，单条最多1000字符，每轮最多检索3条、合计2048 UTF-8字节。私聊按角色和会话隔离，群聊新成员按来源消息序号或手工记忆创建时间隔离。全 Mock 会话才自动使用长期记忆，外部及混合模型暂不注入。Mock 显示命中数量，不代表真实模型理解；删除不擦除聊天原文、历史回复或旧备份。供应商兼容留待独立阶段，见 provider_compatibility.md。

## 11. CL-302 角色关系与日记

本地模式左侧点击“关系与日记”，选择会话、角色及关系对象（用户或同群其他角色）。可手工设置关系名称、亲密度0–100、备注和启用状态，关系方向独立，支持删除；不自动增减亲密度，不影响对话授权或模型提示。日记可手动创建或从当前角色最近一条已提交回复摘录待审核草稿，支持编辑、批准、拒绝和删除，不调用 AI、不自动转为记忆、不外发。离群后旧作用域隐藏，重新加入使用新作用域；旧记录留在数据库，当前页不提供历史作用域管理。详见 social_design.md。

左下角显示 CyberLife 版本、构建日期时间（浏览器当地时区）和阶段。构建读取 version.json 并产生 dist-v5-social/build-info.json，内含 UTC 时间；重启不改变构建时间。开发预览标记开发启动时间。更新版本时同步后端 __version__、pyproject.toml 与前端 package/lock 版本；不手填界面时间。软件版本 0.3.0 为开发版，正式发布标签尚未创建。

## 12. CL-303A 模型供应商接入

系统设置→模型管理→添加模型→选择供应商预设（DeepSeek、LongCat、TeamoRouter、OpenRouter、可信局域网、自定义）。模型 ID 可先留空并保存停用配置；点击设置密钥，输入 Key 后由 Windows DPAPI 当前用户加密保存；原环境变量引用方式仍可使用。连接测试/模型列表经确认后仅 GET /models，可选择返回 ID 填入编辑表单，保存后启用模型；不支持列表的厂商手填 ID。创建角色绑定模型，先以不含敏感信息的单轮私聊测试实际聊天接口；仍需确认授权、预算，不自动重试。流式用量兼容选项关闭时不发送 stream_options，缺少 usage 继续保守预留，非真实费用估算。

局域网需在 %LOCALAPPDATA%/CyberLife/config.toml（或 CYBERLIFE_HOME 对应目录）中配置 [gateway] trusted_lan_base_urls，填实际 RFC1918 IPv4 字面地址、端口及 API Base URL（非 /keys 管理页），重启后选择预设或填精确地址；默认空白名单。HTTP 明文传输，须在可信网络内使用；不要在 Git 中保存实际地址、密钥或数据。公网固定已验证的 DNS 地址，TLS Host/SNI 仍使用原域名；不跟随重定向。当前只支持 Chat Completions 文本 SSE，未承诺所有模型和协议可用。

DPAPI 密钥与模型地址绑定，修改密钥增加 revision 并停用，改地址须先清除；不会返回明文或密文。旧备份可能保留密文；跨机器/账号迁移须重新设置。此机制不防同 Windows 账户恶意进程。真实供应商尚未请求，详细边界见 provider_gateway_design.md。

## 13. CL-304A 私聊记忆及关系上下文

外部模型私聊输入区新增“本次使用长期记忆与关系（发送前确认资料）”，默认未选中。先在记忆页选该私聊新增或批准记忆，在关系与日记页设置当前角色对用户的启用关系；输入相关问题，勾选后发送，先确认原历史和模型目的地，再查看额外资料预览并确认。取消不提交。仅该私聊该角色已批准且关键词相关的记忆（最多3条、合计2048字节）及启用的用户关系设定进入系统提示；未批准、其他会话、群聊、日记不额外外发。预览绑定消息、模型和资料版本，排队期间修改/删除后拒绝执行；重试重新确认，原历史回复可能已转述资料。额外内容计入预算，不自动省略已批准资料。未勾选时行为不变。实际真实模型使用记忆的效果待用户体验，AI 自动语义提炼和日记生成待 CL-304B。schema v6 不变。

CL-304A 修复：用户报告无记忆选项；环回健康接口确认实际运行 v0.3.1，最新构建 v0.3.2。普通启动遇旧实例明确提示 Restart-CyberLife.bat；新网页检查前后端版本。记忆入口移到聊天顶部，预览和完成状态显示记忆条数；常见爱好、习惯等类别及明确回忆提问支持本地有限检索，重复已批准内容拒绝保存。仍逐次确认，非自动外发。

## 14. CL-304B1 AI 草稿

新版 v0.3.4 启动后可在已绑定真实模型的私聊记忆页点击“AI 提炼记忆”，或在关系与日记页点击“AI 生成日记”。每次只预览并发送该私聊最近一条已提交用户消息（记忆）或当前角色最近一条回复（日记），最多6000 UTF-8字节；确认模型与实际片段后才发起单次请求。生成草稿进入待审核列表，不写聊天记录、不自动批准。可停止、刷新任务；同一请求键幂等，失败后重新预览。不发送其他会话或额外记忆、关系、日记。真实生成效果待用户验证，非全历史自动提炼或向量检索。schema v6→v7 启动自动备份迁移，原聊天、模型和密钥保留。
