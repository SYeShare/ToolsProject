# v0.6.2 通用工具网关设计

状态：CL-602E1 已实现源码；CL-602E2 待实现。保持 Python/FastAPI + React + SQLite，不增加第三方依赖。

## E1 实际实现

InfoTools 保留固定端点、TLS、代理、45 秒整体超时、512 KiB 响应限制、搜索不重试。配置支持 brave（CYBERLIFE_SEARCH_BRAVE_KEY）、tavily（CYBERLIFE_SEARCH_TAVILY_KEY）、off。Tavily 采用官方 POST /search，basic、最多5条，不取全文/答案/图片，不自动切换供应商。仅返回标准摘要结构，来源是不可信资料。参考官方文档：https://docs.tavily.com/documentation/api-reference/endpoint/search

日次数按 UTC 复用 info_calls，搜索与天气独立，不按实际费用结算；天气地理查询/重试也计数。配置由用户数据目录 config.toml 读取，界面只读显示。原 auto_info 规则流程保留，授权 guard 包含供应商和额度，新请求绑定供应商，旧授权不继承。数据库 schema v16 不变。

## E2 待实现设计及验收

1. 工具注册与能力：固定名称 web_search/weather，参数 JSON schema、参数校验、供应商与预算类别、只读/写入权限标记；角色设置和会话开关控制可用工具，不由模型自授。
2. 模型网关：支持能力声明的 OpenAI 兼容模型解析 tool_calls（包括流式分片、工具 ID、名称和参数），未知能力走现有手动或规则模式。普通文本响应不猜测为工具指令。
3. 调度：在现有 run 及授权边界内进行，模型提议工具不直接执行；预览目标、实际查询词及可能收费，用户确认或有效有限授权后执行。初始默认每轮最多2次工具、最多2轮工具迭代，受既有超时/取消/会话与日预算控制；实际硬上限在实现时验证。模型工具提议本身可能产生模型费用。
4. 结果回传：标准 role=tool/tool_call_id 关联，外部内容明确不可信、截断、保留来源/获取时间；重新校验模型和工具授权、预留预算再生成回复。失败提示，允许用户选择继续不联网，不静默改路由。主动任务默认不联网。
5. 安全及测试：阻止未知工具、额外参数、私密数据、重复工具 ID、超限、配置变更、取消、网络失败；模拟支持和不支持 tool_calls 的模型；真实接口仅用户明确授权验收。

语音/图片供应商沿用统一权限、预算、取消和审计，但不强行共享搜索协议。外部平台写操作单独批准，不能因自动联网授权而开放。


## CL-602E2 已实现：DeepSeek Search / Fetch

官方协议：https://api-docs.deepseek.com/zh-cn/guides/search/ 。独立 POST /v1/tools/search 固定 api.deepseek.com、Bearer 独立搜索 Key，query 2～128字符、count=5、need_content=false，映射 snippet 为 description；不传原始聊天、IP localization、记忆或模型凭据。Fetch POST /v1/tools/fetch，仅 deepseek 供应商且配置 deepseek_fetch_enabled=true，逐次明确用户确认。固定 API 目标、公开 HTTPS 域名、无 IP/端口（443例外）/凭据/查询参数/片段，真实请求前校验公网 DNS；供应商端的最终 DNS 与重定向不能由客户端锁定。正文按纯文本预览，最多4000字符，标注截断及来源；不会自动注入。搜索与阅读共用现有 search 次数，保留无重试、512 KiB 响应上限、代理及网络超时；额外公网 DNS 检查最多8秒。无数据库迁移。

## CL-602E3 原生联网（待开发，不向正式模型发送 tools）

官方 https://api-docs.deepseek.com/zh-cn/guides/web_tools/ 与 https://api-docs.deepseek.com/zh-cn/guides/build_a_chatbot/ 。仅已明确验证官方端点及支持的 deepseek-flash 能力可开启；局域网/中转不可按名称自动启用。原生调用由服务端决定，可能忽略部分请求生成参数，不能保证客户端严格限制单次搜索次数和上下文 Token。必须单独授权、默认关闭、明确区分原生工具与客户端工具；新增服务端事件解析 server_tool_event/server_tool_calls/annotations、usage.server_tool_use（搜索/抓取/图片搜索），原生工具结果不重放至其他供应商，签名/多轮历史与资料隔离需另评审。现有模型预算预留与结算不可直接照搬；失败、未知计费、取消以及不可事前限制的风险需明确，避免自动降级至另一个付费搜索。在完成预算及授权设计前保持现有网关不声明服务端工具。
后续 E4 对应上文原 E2 通用工具方案；E5 联网策略与可编辑设置，E6 回归和验收。

## E3–E6 实施边界

第一版工具模式限逐次授权的单轮私聊、公开问题，不发送角色设定/历史/记忆给工具模式模型；普通聊天仍原样。原生仅官方 Flash，关闭深度思考，原生服务端次数只事后统计，预留额外 token，禁止已设置金额硬预算时使用；不回传签名或历史工具数据。通用工具调用只开放 web_search，最多一轮工具、两次模型请求；模型提出的搜索词必须为本次已确认公开输入中的原文片段，不得从历史生成查询。结果截断、标注不可信、再次校验授权后通过 tool 消息回传。取消、失败均不自动重试。智能模式仅在已授权能力中选择，不在失败时切换。设置界面持久化独立搜索配置，变更后旧授权失效。若无法安全完成某项，不宣称已交付。


## v0.6.2 候选实现及限制（E3–E6）

E3：Gateway 按官方 Flash 与固定官方 Base URL 声明 deepseek_web_search 或 deepseek_read_url（两者分模式），关闭 thinking；解析 choice.server_tool_event、最终 delta.server_tool_calls/annotations 与 usage.server_tool_use 的必要字段，传递工具进度、引用列表及次数；不保存/回传加密签名及原始思考，后续轮次不复用网页历史。原生阅读只接受单个公开 HTTPS URL、沿用手动阅读开关和公网 DNS 校验。模型请求日额度为0时关闭，金额预算存在时拒绝，Token 预留是保守估算而非服务端硬限。原生响应未提供用量且工具被观察到时次数未知。来源以文本展示，不自动打开 URL。

E4：客户端注册 web_search 工具，仅支持明确授权的公开单轮问题；模型自动决定调用与否。流式分片聚合单个 tool call，拒绝未知名称/多个调用/重复 JSON key/不在当前已确认文本的查询；按原有供应商/日额度执行，再发送 role=tool/tool_call_id，第二次不开放 tools；结果限制4000 UTF-8字节（截断时标记），两轮合计预留、结算报告 Token。失败、暂停、取消或授权变化停止，不重放工具或自动重试。当前未开放通用天气函数、任意网页抓取函数、多轮工具循环、群聊或后台调用；保留原手动与规则天气。用户选择通用/智能模式即逐次确认尝试兼容 tool_calls，实际供应商能力仍需验证。

E5：系统设置可编辑供应商和额度，DB revision 统一保护，TOML 初始值兼容；私聊执行方式单独选择，逐次授权。E6：请求尝试日志与 DeepSeek 独立请求估算（¥0.005/有结果的成功请求），原生次数及模型 Token 单独展示；其他工具实际费用未知不记零。原生额外工具费按官方规则为0，金额/Token 无法严格事前限制。没有访问真实 API 或正式数据库。

已通过135项后端、154项隔离 Edge 检查及 v0.6.2 前端生产构建；真实模型、真实费用与用户实际窗口验收仍待完成。
