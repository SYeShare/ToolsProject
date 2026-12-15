# 开发环境、部署与运维

## 通用文件故障时恢复到独立目录

已登记的通用文件缺失或内容损坏时，启动校验和原地恢复前的备份都可能失败。保留原目录和完好备份，不覆盖原文件。停止测试实例，在新终端将 CYBERLIFE_HOME 指向另一个空目录，按 Q100-13 配置独立空闲端口，用匹配版本 Restore-CyberLife.bat 选择故障前完整 ZIP，启动后核对文件、历史及全局暂停状态，再决定是否恢复运行。含通用文件的 ZIP 对数据库大小限制为 512 MiB，超出会出现 Database exceeds bundle limit，勿将仅数据库副本当成完整备份。没有完好备份时不能保证恢复缺失文件。

## v1.0.0-rc.1 当前候选说明（2026-12-10）

保持 Windows x64 免安装 ZIP、schema46、现有控制器和安全停止；程序、数据目录分离。候选只有在本轮自动化及包烟测完成并明确交付后用于人工验证，不等于正式发布。优先阅读随包 manual_quickcheck_v100.md 与 使用说明.txt；旧版内容作为历史。源码开发先安装 backend/runtime-lock.txt 约束中的运行依赖并按 npm lock 构建（Prepare-CyberLife.bat，原环境未擅自升级）；新前端目录 dist-v46-v100-rc1，不覆盖旧 dist。独立包内置 Python3.11.9 x64 与构建后静态文件，不需 Node/开发 Python；原生入口需系统 .NET Framework 4.8/Edge，脚本入口使用浏览器。

升级前停止相应旧实例并保留其程序目录、数据库一致备份与配置；另目录解压新包，Verify 校验完整性后启动。当前支持路径为近期 v0.8.0-rc.1/schema39 和 v0.9.0-rc.1/schema46，以本轮实际隔离验证为准；更早版本不承诺直升。回退使用匹配旧包与升级前备份，先保留新版数据，禁止用旧包直接覆盖或尝试打开未知高schema库。真实模型/平台及付费测试单独授权。实际24小时耐久、极端矩阵改为可选；核心人工体验、数据可恢复与已知严重缺陷仍是正式发布门槛。未签名；哈希不是发布者身份验证。

状态：v0.1 | 2026-11-26。本地源码一键启动已编写；实际验证见 validation.md，独立发布包待 P5。

## 1. Windows 独立开发

建议 Windows 10 x64、Python 3.11、Node.js LTS（P0 核对 Windows 10 支持及依赖版本）、Git、VS Code。Qt/C++ 主工程不受影响。使用独立 .venv 与锁定依赖，后续确定包管理器及版本锁，禁止向主工程虚拟环境安装。预期开发步骤（源码完成后才可运行）：

```powershell
Set-Location D:\Code\ToolsProject\cyberlife
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".\backend[dev]"
npm.cmd --prefix frontend ci
.\.venv\Scripts\python.exe -m uvicorn cyberlife.main:app --host 127.0.0.1 --port 8765
# 另开终端
npm.cmd --prefix frontend run dev
```

前端开发代理 /api 指向默认环回后端 8765，开发/预览代理源码已实现。日常源码版直接使用 Start-CyberLife.bat（python -m cyberlife --ui --open-browser），不需要启动 Node 服务；当前提供 dist-v3/index.html 和 dist-v3/assets，API 不做 SPA 兜底。首次准备使用 Prepare-CyberLife.bat，已经生成 npm 锁文件。服务绑定端口后才初始化数据；端口冲突不杀其他程序，启动失败不开浏览器。浏览器关闭不停止后端，控制台 Ctrl+C 正常退出。默认 Mock；私聊及多模型群聊的外部调用需显式确认。独立发布包及干净机验收仍待 P5。

## 2. 数据隔离

建议 %LOCALAPPDATA%\CyberLife\：config.toml、data/cyberlife.sqlite3、assets/、logs/、backups/。不依赖工作目录，运行数据不进入 Git。已增加工具专属 .gitignore（.venv、node_modules、dist、*.db、.env、本地配置等），不修改主仓库忽略规则。密钥从 Windows Credential Manager/受控环境变量读取，外发前展示提供商和数据范围；不得读取 072Project 的源码、设备信息、内部模型服务或凭据作为默认知识库。

## 3. 发布与恢复

P5 将前端静态产物、Python 后端依赖及启动器打成独立 Windows zip（优先可移植目录或独立安装包，待验证）；不包含 API key、聊天数据库或开发工具。启动器检查端口与数据库版本、启动后端并打开默认浏览器；关闭可停止所有任务。发布包包含 version.json、build-info.json/文件 SHA256 清单、许可证与第三方依赖说明；版本命名待确认，可参考仓库现有工具的日期式标识。更新先备份数据、停服务、替换程序目录、启动迁移；失败回退程序与兼容备份，不跨版本直接覆盖数据库。卸载保留用户数据为默认，彻底清理需确认。

CL-201 数据库 schema v3 首次升级前自动产生 schema-v2-* 一致备份；旧版 v0.1.0 无法读取 v3。回退先停止服务、备份当前数据，再恢复对应兼容迁移前备份；迁移后新增消息需另行保留。Git 标签与数据库备份独立，详见 ../GIT_WORKFLOW.md 和 group_chat_design.md。

CL-202A 保持 schema v3，前端输出 dist-v3-runtime。首次从旧版升级需原控制台 Ctrl+C；后续支持 Start/Stop/Restart-CyberLife.bat 和设置页退出。CLI 通过本地实例密钥及挑战验证身份，不能确认时不停止，退出等待端口释放，最多等待15秒（HTTP 请求耗时另计）；失败提示检查原控制台。instance.identity 和 instance.lock 属于私有运行文件，不提交。重复启动打开已有网页不会加载新代码，更新需要安全重启。关闭浏览器不会停止后端。

## 4. 运维

日志滚动：建议 5 MiB × 5；默认脱敏；状态页显示模型连通性、队列长度、活跃 run、DB schema、预算和渠道授权。数据库备份建议在用户授权后手动或定时，保留策略可配置（默认7份仅建议），清理仅限 CyberLife 备份目录。对外发送异常时禁用渠道并处理 unknown 记录。API 限流、网络超时、磁盘空间不足、系统重启均要显示明确状态。

## 5. 外部服务准入

P0 只确认模型 API 文档及测试账号；P4 针对 QQ/X/B站逐个记录官方文档 URL、接口/权限范围、机器人身份、回调验签、发帖合规、费用/配额、数据保留与撤销方式。未经确认默认 disabled；无授权合法接口时只实现本地草稿/人工操作。没有计划部署公网 webhook 或后台常驻服务，若需要单独评审网络安全。

退出交互补丁：当前构建输出 dist-v3-runtime-fix，Start/Restart 从已退出状态均可启动。离线网页提示先双击本机脚本，再连接；网页本身不启动服务。

CL-202B 输出 dist-v3-group-gateway，旧前端目录保留。安全重启即可加载新版；schema v3 不变，真实密钥环境变量需要在新启动进程中设置。未执行正式用户服务重启及真实供应商联调。

CL-301 输出 dist-v4-memory，首次启动将 schema v3→v4，并生成 backups/schema-v3-*.sqlite3 一致备份；旧版代码无法读取 v4，回退必须先备份新版数据、停止服务并恢复兼容旧库，不能直接覆盖。记忆内容及来源属于私有数据，不入 Git。当前未触及正式数据。

CL-302 输出 dist-v5-social，新增构建元数据 build-info.json（version、stage、built_at UTC、kind），与前端内嵌显示使用相同值；不用系统启动时间冒充构建时间。源代码版本统一 0.3.0 开发版。v4→v5 迁移前生成 backups/schema-v4-*.sqlite3；旧版不能读新库，回退需先保留新库及迁移后数据，再恢复兼容备份。未重启正式服务。

CL-303A 输出 dist-v6-providers，版本0.3.1；构建信息 2026-11-27T06:46:46.029Z。首次启动 v5→v6 自动生成 backups/schema-v5-*.sqlite3，旧程序不支持 v6，回退先备份新库并恢复兼容旧备份。DPAPI 密文保存在独立表，备份也可能含密文；同机同 Windows 用户可解密，跨机器/账户需重设，不将数据目录纳入发布。局域网白名单仅在用户数据根目录 config.toml 配置，修改需重启；本轮未改正式配置。

CL-304A 版本0.3.2，输出 dist-v6-context，构建时间2026-11-27T07:29:23.458Z；schema v6 不变，正常重启加载新版。已有 DPAPI 密钥及会话保持兼容；未读取或修改正式库。

v0.3.3 使用 dist-v6-context-fix，schema v6 不变。普通启动发现已运行不同版本不再打开旧服务，提示 Restart-CyberLife.bat；不自动停止。网页检查版本及能力，重启后旧页面需刷新。

CL-304B1 v0.3.4 输出 dist-v7-drafts，构建 UTC 2026-11-27T08:26:50.836Z；首次启动 schema v6→v7 自动一致备份 backups/schema-v6-*.sqlite3。旧版不读 v7，回退必须先停止、保留新库及新增数据，再恢复兼容备份。用户正常执行 Restart-CyberLife.bat 并刷新旧页面。

CL-304B2a v0.3.5 输出 dist-v7-memory-plus，保留旧静态构建，不升级数据库结构（schema v7）。用户自行重启并刷新；本地会话开关保存在当前浏览器，而非数据库或授权凭证。

CL-304B2b v0.3.6 输出 dist-v7-batch-memory；schema v7 不变，原构建保留，用户安全重启刷新。无新依赖、无需下载 Embedding 模型或构建额外索引。

CL-401A v0.4.0 输出 dist-v8-scheduler，首次启动从 schema v7→v8 生成 backups/schema-v7-*.sqlite3。旧版不支持 v8；回退先停止服务并保留新版数据库及新数据，再恢复兼容备份。用户自行安全重启；调度仅在后端进程运行时执行，浏览器关闭不会停止，关机或退出后过期不补发。无新依赖。

CL-401B/C v0.4.1 输出 dist-v9-proactive，schema v8→v9 自动备份，原任务 generation=text。无新增依赖，真实模型主动调用仅启用并确认任务后发生；7日授权到期失效。

CL-402～404 v0.4.2 输出 dist-v10-channels，schema v9→v10 自动备份；旧资源保留。用户正常退出后重新启动或使用 Restart-CyberLife.bat。渠道默认关闭，不主动联网。X 官方 API 实网验收须用户自行申请并配置具有所需用户权限的 OAuth 令牌到 CYBERLIFE_X_USER_TOKEN，重新启动进程，填写数字账号 ID；令牌不提交 Git、不填聊天、不写日志。真实读写会计费，需单次确认。QQ 真实机器人及B站直接投稿仍待平台准入。

v0.4.3 输出 dist-v11-memory-policy，schema v10→v11 一致备份。旧版不兼容 v11；回退前停止进程并保留新版库，再恢复对应备份。原有会话、模型、记忆不改写，默认不授予持续权限。用户自行 Restart-CyberLife.bat 并刷新；无需安装依赖。

## v0.5.0 / CL-501 免安装候选

Build-Release.bat 先构建再打包；现有 .venv 必须符合 release_tools/build_release.py 中锁定依赖及 CPython3.11.9 x64。发布路径 releases/CyberLife-v0.5.0-win64-<UTC>-<id>，同名ZIP及.sha256；不覆盖旧包。目标机解压全目录，Verify→Start；运行依赖已内置，不需要开发环境，仍需浏览器。停止旧版后备份，解压新版本到新目录，启动后保留已有数据根，更新失败保留新数据与旧程序，schema v11 兼容 v0.4.3。包内 Backup/Restore 脚本；恢复必须退出软件并确认同 schema 备份，前置快照、原子替换、授权撤销及全局暂停。配置及环境变量须单独安全备份，不自动删除任何备份；每日首次打开已有库创建一致备份。详见 release_design.md。

v0.5.1 输出 dist-v12-billing，schema v11→v12 自动备份；需停止旧版后再启动新版，旧版不能打开v12。退回旧版应先保留v12库，再恢复迁移前v11备份。恢复同schema数据库会清除LAN界面白名单、停用局域网模型，授权按既有机制撤销。界面白名单保存在数据库，备份包含价格、用量及预算；config.toml不被改写，首次保存界面名单后其优先于TOML。

v0.5.2 输出 dist-v13-diagnostics，schema v12→v13 自动备份；回退v0.5.1需迁移前v12备份。无新增运行依赖。搜索需用户自行配置独立 CYBERLIFE_SEARCH_BRAVE_KEY 环境变量并重启，勿提交密钥；天气个人非商用免费端点。实际网络连通性及供应商费用由用户验证。

v0.5.3 输出 dist-v14-network；数据库 v13→v14 迁移前自动备份，回退旧版须相应备份。联网设置无需重启；系统代理读取后端进程环境和 Windows 静态代理，若未发现或不适用则提示手动HTTP代理，不改模型网关。恢复数据库时代理模式重置直连。

v0.5.4 输出 dist-v15-auto-info，schema v14→v15 自动备份。回退至v0.5.3需迁移前v14备份。恢复关闭联网授权。无新增依赖。

## v0.6.0 CL-601A/B/C 桌面候选

保留 Python/React/SQLite 及 schema v15，新增 Windows WinForms 原生托盘控制器，使用现有 Microsoft Edge --app 独立聊天窗口和独立用户资料目录。不是嵌入式 WebView2：本机未发现开发SDK，无需新增依赖，不声称完全摆脱浏览器。发布包根 CyberLife.exe；源码双击 Desktop-CyberLife.bat，单独编译用 Desktop-CyberLife.bat --build-only。原浏览器脚本仍可使用；先停止旧版本，旧服务/未知占用不自动杀进程。原实例锁/身份/版本检查、完整性校验保持。控制器关闭/最小化隐藏托盘，托盘打开聊天、显示控制器、安全退出。开机启动默认关闭，明确勾选后才写当前用户Run项；自定义数据根禁用开机注册，旧路径配置不覆盖。通知只读主动消息数量，首次连接基线、不补发历史；控制器位置和通知开关独立保存。Edge应用窗口本身由浏览器管理，控制器不会强行关闭Edge，不保证重复打开仅一个窗口。系统需要 Windows 10 x64 的.NET Framework 4.8及Edge，控制器未签名。桌面实际窗口、托盘、登录自启动及通知受用户系统环境影响，需人工验收。详见 desktop_design.md。

v0.6.1：dist-v16-companion；v15→v16自动备份，回退须用v15备份。原桌面方式及依赖不变；原自动联网授权降为逐次确认，重新授权才能恢复自动天气/显式搜索。自然语言搜索需逐次确认。


## v0.6.2 受控自主联网候选版部署

版本 v0.6.2，schema v17，前端资源 dist-v17-tools。先正常停止旧服务并备份旧数据；新程序启动前自动备份 v16 并迁移。旧程序不可直接打开 v17，回退须恢复适配 v16 备份。新旧资源独立。首次验收优先使用独立测试数据目录；正式数据库、真实接口、API Key 均由用户授权配置。界面保存联网配置即时生效，数据库恢复关闭原生联网和网页阅读、撤销自动授权。完整验收见源项目 doc/testing/manual_acceptance_v062.md。

## v0.7.0-rc.1 / CL-603G 语音发布候选

当前候选 schema22，dist-v22-voice-rc1；与 alpha.5 数据库结构一致，旧 schema17–21 通过现有逐级迁移机制备份并升级。候选包不代表正式发布。先退出旧服务，保留旧程序、备份库和私有配置；完整解压到新目录，Verify-CyberLife.bat 校验 SHA256，首次使用独立 CYBERLIFE_HOME/独立端口，验收后才考虑正式升级。不要把新库交给旧程序；回退使用匹配旧版的备份及程序，并保留新版新增消息。候选包内置锁定 Python3.11.9 x64 运行环境及前端静态资源，无须 Python/Node 开发环境；桌面控制器仍需要系统 .NET Framework 4.8 及 Microsoft Edge。Windows 本地 TTS 依赖本机 PowerShell/System.Speech 已安装声音，不随包分发系统音色。真实 STT 独立密钥、默认关闭、确认后才收费；不含云端 TTS 或通用图片资产。短音频与数据库一致备份，恢复后停用真实 STT、本地 TTS、Mock 媒体、自动清理及其他原有外部授权，自动朗读授权不恢复。逻辑容量不代表数据库和旧备份磁盘占用。候选包不含用户数据、配置、密钥；使用示例配置。独立包、实际清洁机器与真实音质/长时运行需分别记录证据。人工验收见源项目 doc/testing/manual_acceptance_v070.md；候选包内另附精简说明。

## v0.9.0-rc.1 候选
schema46，当前包内附 [v090_rc1_quickcheck.md](v090_rc1_quickcheck.md)。在独立目录解压并Verify；升级前停止旧实例、使用一致备份，先在独立CYBERLIFE_HOME和端口验证39→46（或当前旧schema→46）及权限撤销。保留全部旧包和旧备份；回退不得直接打开新版库，使用匹配备份及旧包。真实平台、真实自主交流、干净Win10/11、耐久与签名未验；完整241项历史用例加候选验证见源码验收文档。

2026-12-15　源码开发先退出旧实例，再双击 Desktop-CyberLife.bat。--prepare-only 按需构建两端，--build-only 强制只编译控制器。首次或更换依赖用 Prepare-CyberLife.bat。独立 ZIP 入口不变。
