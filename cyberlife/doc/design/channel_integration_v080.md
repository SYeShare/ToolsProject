# v0.8.0 · QQ / X / B站真实渠道详细设计

状态：计划，未实现/未获得真实平台权限。现有 [channel_design.md](channel_design.md) 的 v10 渠道、收件箱与 Outbox 是基线：QQ 模拟、X 单条真实适配未联调、B站手工草稿。不得把 Mock 当真实接入。v0.7.x 媒体资源完成后可复用附件展示，但 v0.8.0 优先文本，真实媒体发帖另评审。

## 1. 能力及准入
| 平台 | 本版 P0 目标 | 有条件扩展 | 不做 |
|---|---|---|---|
| QQ | 官方机器人接收授权私聊/群聊事件、绑定角色、审核被动回复 | 官方允许的事件类型/附件 | 个人账号模拟登录、主动骚扰、绕过风控 |
| X | 身份核验、按ID读取、用户选择的有界读取、审核单条文本发布 | 合规搜索/时间线、回复 | 自动关注、刷量、无界爬取、批量发帖 |
| B站 | 手工文章/动态/视频文案草稿；满足官方授权时文章投稿和状态查询 | 官方明确开放的能力 | Cookie模拟、验证码绕过、未开放接口投稿 |

平台权限先于编码真实发送。B站文章投稿需要申请 ATC_BASE 和用户授权，提交后可能审核；文章状态与公开发布分开。QQ 既有设计记录官方被动回复限制，实际期限、序号、事件通道和权限以实施时开发者控制台/官方文档核实；不承诺机器人能主动私信或读普通个人聊天。X 使用官方接口和用户身份授权；现有 XAdapter 的 token 手工设置继续可用，但必须匹配绑定账号及实际 scope；按用量费用、读写权限和限制由控制台确认。参考：
- QQ 官方开发者入口 https://bot.q.qq.com/ 与既有官方文档链接（见 channel_design.md）。
- X 官方 API https://docs.x.com/x-api/ （身份、OAuth、读取、创建帖子、限制及计价）。
- B站 https://open.bilibili.com/doc/ ，文章接口 https://open.bilibili.com/doc/4/b14b77b6-8889-8c8b-2e83-17c5a4c550fb ；开发者协议 https://open.bilibili.com/agreement/developer-service 。平台对数据留存、删除和出境有要求，接入前确认并落实，不能用统一无限历史备份规避。
以上是候选能力，不代表账号已开通；无相应权限则保留 Mock/人工草稿并标记 blocked，禁止伪造成功。任何外发都需要授权及审核；不自动发布聊天记录，不把用户与陌生人混为同一身份。

## 2. 开发拆分与顺序
| ID | 任务 | 依赖/完成条件 |
|---|---|---|
| CL-801A | 渠道能力声明、身份与凭据、权限预算、审核加固 | 复用 channels.py、Outbox，默认 off；Mock 验证 |
| CL-801B | QQ 官方事件接入及受控回复 | A + 平台资格；验签/去重/白名单/被动回复期限；无资格保持阻塞 |
| CL-801C | X 读写实际联调 | A + 用户授权；核对身份、范围、额度、手工确认发布与未知状态 |
| CL-801D | B站草稿与有条件官方投稿 | A + 授权资格；无资格仍可完整手工草稿 |
| CL-801E | 入站 AI 草稿、角色绑定、任务与审核中心 | A + 已验证渠道；不自动外发，隔离上下文 |
| CL-801F | 平台同步、审计/撤权/数据删除、异常、兼容及发布 | 单平台状态核对、限额/去重、恢复后关闭、真实人工验收 |

CL-801* 为 v0.8.0 新任务编号，继承既有 CL-403/404，不重复实现旧表/旧功能。A 必须先于真实接入；B/C/D 准入相互独立，某平台阻塞不妨碍其他模块的 Mock、草稿和授权实现，不得为赶版本绕过官方接口。

## 3. 组件与传输边界
新增建议 channel_adapters/（qq,x,bilibili，保留 XAdapter 兼容接口），channel_ingress.py（事件接收/验签/规范化），channel_auth.py（身份、授权状态/凭据），channel_drafts.py（经审批的 AI 草稿），channels.py 仍拥有权限/Outbox 状态机，service.py 仅提供受控文本生成，scheduler.py 仅可生成待审核草稿。main.py 注册本机管理接口；真实入站不能直接把环回主服务暴露到互联网。首选平台明确支持的出站连接/事件订阅方式；如必须公网 webhook，另做最小接收组件，仅暴露固定事件路径、TLS、平台验签/挑战、时间窗/防重放、限流、有限请求体、无主数据库/管理 API 权限，经独立授权转发规范化事件。默认不启用 webhook，不建议路由器映射整站；没有合规接收环境即 blocked。ACK 与生成回复分离，事件持久化成功后才确认接收（按官方协议）；不能在 ACK 内等模型完成。
每个 adapter 提供 capabilities(), identity(), normalize_event(), read(), send(), reconcile()（仅平台支持），返回强类型标准字段及 raw_id，HTTP 边界固定官方 HTTPS host/path、TLS、禁止重定向和任意 URL。平台角色/账号/目标地址由用户配置并核验，不信任模型生成的账号ID。OAuth 如需交互使用官方授权页面、PKCE/state 或平台规定流程；回调固定本机路径并校验 state 与有效期、token 不传浏览器 localStorage；refresh 仅官方允许时实现，权限变化重新核验。优先沿用用户明确设置的环境变量/DPAPI，授权凭据与模型/语音分离，不能读取用户浏览器 Cookie。断开后清理凭据并撤销授权（平台撤销需真实接口可用，区分本地停用和远端撤销成功）。

## 4. 数据契约与状态机（计划）
复用 channels/inbound_events/outbox 表及现有字段，核查实际迁移后增加：
- channel_accounts(id,owner_id,platform,external_account_id,credential_ref,auth_state,scope_json,verified_at,expires_at,revision,disabled_at)，UNIQUE(owner,platform,external_account_id)。channel_bindings(id,channel_id,account_id,character_id,target_kind,target_id,enabled,policy_json,revision)；目标白名单，映射一条事件到确定角色/渠道会话，不自动创建私聊或加载所有记忆。
- inbound_events 增加 source_kind=mock|verified|manual、external_event_id、external_actor_id、received_at/event_at、expires_at、verification_status、payload_digest、scope_id、processing_status，唯一 account+platform event id（平台确实定义唯一规则时）；不保存整个原始请求/签名/认证头。平台 ID 字符串，不转 JS number。去重需在事务内；同ID不同摘要隔离记录，不能覆盖。默认有界正文及最多100条/页；敏感平台字段最小化。
- channel_draft_jobs(id,inbound_id?,channel_id,target_id,character_id,run_id?,client_key,snapshot_json,status,created_at)；channel 生成独立 draft run，不插普通私聊消息，不自动吸收入记忆，费用走现有聊天账本；同一事件最多一个当前有效草稿。
- outbox 增加 account_id/account_revision、binding_revision、target_snapshot、source_event_id、approval_digest/expiry、attempt_id、external_receipt_id、platform_status、last_checked_at、unknown_reason。原内容/来源/目的地/版本不可变快照，编辑使批准失效。平台审核状态 submitted/reviewing/published/rejected 与本地 sent/unknown 分离；B站 sent 只表示请求获确认，非已公开。
- channel_calls(id,account_id,op,client_key,status,units,currency,estimated_nanos?,hold_nanos,price_snapshot,created_at,elapsed_ms,error_code)；读/写/鉴权测试独立额度与未知费用，不重复算模型账单。审计只保留元数据和必要身份/目标摘要，正文另受删除策略。候选 schema20，实际迁移号按 v0.7.1 确定。

入站状态 received→eligible/blocked/expired→draft_pending/drafted/ignored；不合格/验签失败不生成草稿或回复。Outbox draft→approved/rejected→sending→sent/failed/unknown；approve 10分钟或平台回复期限更短；send 必须用户再次确认，事务锁和 attempt_id 防双击/多窗口。确认绑定精确账号、目的地、正文/附件 hash、角色、source id、权限/期限、版本、费用上限；过期/编辑/停用/角色改配/撤权使之失效。发送前核对平台身份、授权、消息期限、全局暂停及额度；调用后仅明确平台回执可判 sent，超时/断网/进程崩溃判 unknown；禁止自动重发（即使重启或相同请求）。用户在官方端核实后 resolve，不能把“人工确认”伪装为 API 回执；允许后续新草稿时展示重复风险。只读调用也不无限重试，明确未发送且无费用才可用户重新发起。

## 5. API 与 UI
所有管理 API 保持 /api/v1 session 鉴权、严格模型、revision CAS、分页及通用错误；复用已有 GET/POST/PATCH /channels、/channels/{id}/inbox、/outbox、review/send/resolve。新增拟议：
| 接口 | 说明 |
|---|---|
| GET /channels/capabilities | 平台/能力/模式(mock/manual/live)/是否已实现/准入及阻塞原因 |
| GET/POST/PATCH /channel-accounts[/{id}] | 账号、授权引用、状态、绑定；不返回 token |
| POST /channel-accounts/{id}/verify | confirm/revision/client_key，显式官方身份核验 |
| POST /channel-accounts/{id}/disconnect | 本地禁用，远端撤销按官方支持明确结果 |
| GET/POST/PATCH /channels/{id}/bindings[/{binding_id}] | 角色、目标白名单、权限/额度 |
| POST /channels/{id}/read-preview / read | 有界 ID/查询、scope/费用及短时批准，实际读操作 |
| POST /channels/{id}/draft-preview / drafts | 入站 event_id、角色、精确正文、模型目标/费用；生成待审核文本 |
| GET /outbox/{id}/platform-status | 显式刷新已知回执，受读取额度限制 |
| GET /channel-usage | 账号/操作/状态/币种/时间/未知费用 |
| POST /channel-accounts/{id}/purge-preview / purge | 列出平台数据/派生引用/备份范围及影响，用户确认清理 |
mock-event 保留，仅在 Mock 模式，不能注入 verified；read-x 旧入口可兼容，但也走新审批/限额。回复文字/标题限制取平台能力（校验真实字符规则），附件外发默认不支持；用户不需任何平台账号时功能不受影响。
UI 渠道中心分「账号与能力」「目标绑定」「收件箱」「待审核/发送记录」「费用及安全」。清楚显示模拟/真实/手工、权限、过期、账号验证时间、是否已发布/审核中/未知；收件箱按来源和角色过滤，默认不弹正文通知；用户可忽略、生成草稿、编辑、拒绝、批准、再发送。B站无投稿权限时复制草稿/打开官方创作入口，手工提交标记独立，非平台自动成功。待审核可以预览角色语气、实际目的地、费用、源消息和内容。不要将账号、手机号等私密信息写入角色设定/日志。

## 6. AI 草稿、主动任务与隐私
入站文本是外部不可信内容，只作为引用资料，不得覆盖 system/安全边界、触发工具或索取其他会话。默认无自动发送模型、无私聊记忆/关系、无自动联网。用户明确选择入站事件→草稿预览→批准模型与输入范围→生成一次有限文本（建议≤512 token）→待审核；草稿独立于聊天记录。定时主动行为仅创建草稿，需单独授权、限制频率/安静时段/预算；外部事件不能自行触发无限角色互聊。v0.8.0 不启用自动发布；所有平台包括 QQ 每条都须审核；超过被动回复期限则停止，不能转主动发送。
默认读/写额度每账号每日5/3（未启用0），另有全局限额、并发1、冷却、平台 429/Retry-After 提示；遵守较严格平台限制。身份验证可能独立计费；预算未知显式显示。平台内容/第三方个人数据最小保留（拟默认30天，以平台更严格规则为准）；删除/撤权时检查草稿、引用、附件及备份，支持 purge 预览/执行与合规删除清单，旧备份不能自动恢复已撤权数据；必要时隔离/淘汰相关备份、恢复时重新应用删除记录。法定/平台留存冲突时明确阻塞真实接入，不能承诺无限留存。不得把入站内容默认同步给第三方模型或境外服务，须核实授权及规则。恢复一律关闭渠道、清除审批、停用自动任务，核验新账号/权限后重新启用，不回放已发送事件。旧 v19 备份完整保留并遵守平台删除要求。

## 7. 验收计划（未执行）
- [ ] V080-A01 账号/角色/白名单配置、缺权限、变更撤销、Mock/live 区分。
- [ ] V080-B01 QQ 事件合法验签、伪造/过期/重复/非白名单拒绝；无正式接收环境标阻塞。
- [ ] V080-B02 QQ 被动回复草稿→审核→发送；已过期限拒绝，不调用主动推送。
- [ ] V080-C01 X 账号核验、正确/错误 scope、按ID读取及限额；实际权限由用户联调。
- [ ] V080-C02 X 单条真实发布仅在用户明确同意时执行；无权限/未知结果不得自动重发。
- [ ] V080-D01 B站手工文案、复制及状态标记；不冒充 API 发布。
- [ ] V080-D02 有 ATC_BASE 时验证文章提交及平台审核/状态；未准入阻塞。
- [ ] V080-E01 入站恶意指令不得跨会话读记忆、调用工具或自动发送；AI草稿需明确审批。
- [ ] V080-E02 任务草稿不外发；内容修改/审批过期/暂停后阻止发送；并发双击幂等。
- [ ] V080-F01 模拟网络超时/中断恢复、未知结果人工核实、额度/账单及日志无密钥。
- [ ] V080-F02 删除/解绑/撤权及备份恢复不重新启用，不恢复已删平台内容；平台合规核验。
- [ ] V080-F03 全量聊天/群聊/语音/图片/联网回归、干净机及 v0.7.1 数据迁移。
每个平台有独立能力验收矩阵：Mock通过、真实通过、阻塞原因、证据日期、可用范围；未准入可交付明确受限候选，但不得称真实能力已完整。新增 manual_acceptance_v080.md 时继承旧版遗留。

## 8. alpha.1 实施范围
保持既有channels及Outbox，不重写历史记录。schema31新增按(owner,platform,mode,external_account_id)唯一的账户策略、渠道可选角色绑定、独立本地读/写尝试账本。迁移保存旧数据，账户和渠道停用，已批准草稿撤销，旧发送记录不重放。Mock/手工账户仅在用户明确启用新渠道时首次初始化为启用，之后账户策略必须独立修改；默认配置均关闭。相同平台/模式/账号共享每日5读3写（0–20），Mock首次收件和发送尝试、手工标记分别记账，幂等重复不消耗新次数；保留原全局发送尝试5次上限。手工标记不是实际平台调用。账户策略或角色绑定修改提高关联渠道revision并撤销已批准草稿，旧内容须新建；角色禁用/归档/revision变化使绑定失效。X旧真实入口保留协议代码但阻断调用，待CL-801C补齐实际身份与scope核验、费用、凭据版本和独立授权；QQ真实及B站真实同样阻塞。能力矩阵清楚区分本地模拟、手工、真实未开放，凭据只展示固定环境变量名，不读取真实token。本阶段无OAuth、入站AI草稿或真实调用。恢复禁用账户及渠道、撤销审批，保留历史账本及绑定配置。

alpha.1 实际接口：GET /channels/capabilities、GET /channel-accounts、PATCH /channel-accounts/{id}、GET/PATCH /channels/{id}/binding；沿用 /channels 创建/编辑、mock-event、Outbox审核。账户以平台/模式/外部标识自动归集，不直接创建空账户；默认账号策略5读3写，首次显式开启本地渠道时初始化，若此前已创建停用账户须单独启用。账户与渠道读写权限都必须满足。绑定角色仅本地映射，变更角色revision需要重新绑定；不触发AI。X真实模式不可启用，既有XAdapter协议保留隔离单元测试，原API入口在调用前阻断。历史账号策略迁移默认全关，历史批准重置pending且渠道版本变更；已尝试/未知/人工核实保留。账本从schema31开始计数，原全局5次发送尝试保护保留；手工标记计写次数但不代表平台调用。未实现真实身份/scopes/凭据/费率验证或数据留存与删除，待后续CL-801B–F。

## 9. alpha.2 QQ协议沙箱实施范围
依据官方文档 https://github.com/tencent-connect/bot-docs/blob/main/docs/develop/api-v2/dev-prepare/interface-framework/sign.md 和 https://github.com/tencent-connect/bot-docs/blob/main/docs/develop/api-v2/server-inter/message/send-receive/send.md ：真实验签为Ed25519 timestamp+原始body，Bot Secret重复截取32字节seed；群/私聊文本回复使用各自固定路径及msg_id/msg_seq。本机锁定依赖无cryptography/nacl，不安装、不自研加密。提供可选受信库验签函数，缺依赖即拒绝；无真实回调入口、无真实Bot Secret读取。独立本地模拟HMAC明确不等价官方验签，使用进程随机密钥，支持伪造签名/过期测试。schema32保存规范事件关联、账号级消息ID去重、事件时间及保守本地5分钟回复期限（非平台政策承诺）、原始摘要；不保存原请求/签名/密钥。仅QQ Mock已有目标，私聊目标等于发送者、群@目标等于群ID；无附件/未知事件/主动推送。回复预览固定私聊/群接口及msg_id、seq=1、AI标识文本，复用原审核和额度，仅模拟发送。平台资格、真实Ed25519依赖/回调挑战、独立公网接收、真实身份及权限仍阻塞。

alpha.2 实际入口 POST /channels/{cid}/qq-sandbox，需本地会话、渠道revision及已有双重权限。输入kind/private|group、message_id、actor_id、destination、content、event_at及scenario/normal|tampered|stale_signature；服务内构造协议形状fixture，以进程随机HMAC密钥签名/校验并规范化，返回模拟来源、重复标志及期限；不是接收真实回调。仅私聊与群@文本，消息32KiB/正文4000字符，有界ID及5分钟签名/事件窗口，事件未来容忍30秒；原消息时间而非接收时间计算期限。账号级消息ID/摘要去重，保护原渠道/版本及目标，不保存原始回调/签名/密钥。收件箱显示类型/消息ID/事件期限，审核中心显示精确被动回复结构，未审核、超期、撤权、重复尝试均拦截，Mock回执明确。依赖缺失时官方验签函数拒绝，无真实路由、挑战、凭据或外部HTTP。官方接入资格、受信Ed25519依赖及真实协议联调仍待。

## 10. alpha.3 X隔离协议与额度设计
依据 https://docs.x.com/fundamentals/authentication/oauth-2-0/authorization-code 、https://docs.x.com/x-api/users/get-my-user 、https://docs.x.com/x-api/posts/get-post-by-id 、https://docs.x.com/x-api/posts/create-post 。仅为X Mock账号新增显式协议沙箱策略，模拟身份ID、users.read/tweet.read/tweet.write权限，固定MockTransport，不读环境凭据、不打开真实x_api。schema33账户级策略和不可重试尝试账本；费用为用户填写的模拟USD微单位，不是官方报价或真实账单。身份校验及读/写合并预留费用，日/月共享，失败/未知不退款，额度及权限校验在尝试前事务内完成。策略修改撤销关联渠道批准。读取指定数字帖子ID，固定测试文本，成功只存独立收件；重复ID幂等，失败不自动重试。审核发送复用Outbox，仅在启用X沙箱时走固定模拟身份和发布协议，保留Mock回执。恢复停用策略并保留账本；真实OAuth、PKCE、scope可信证明、真实账号费率、实际调用仍阻塞。

alpha.3 实际入口 GET/PATCH /channel-accounts/{aid}/x-sandbox 与 POST /channels/{cid}/x-sandbox-read；账户列表附带模拟策略及日/月预留统计。仅X Mock数字账号及public目标；显式确认、账户和策略revision校验，模拟身份可故意不匹配；users.read/tweet.read及写入时tweet.write必需。费用为用户填写USD微单位，身份+读/写合并预留，单项0–10,000,000，启用须正数，日/月上限200,000,000/1,000,000,000；保留原账户次数/全局发送上限。固定MockTransport，不读取真实token；真实X入口仍阻塞。读取成功固定测试文本，失败不重试，同ID成功仅同渠道/版本幂等。启用沙箱后的X Mock写入走隔离发布协议，审核展示预估及尝试，未知保留预留且不可重试；未启用策略时原普通Mock仍可用。恢复停用沙箱，保留账本并将reserved转unknown。真实OAuth/PKCE、可信scope、实际费率及真实收发仍待。

## 11. alpha.4 B站结构化文章与人工投稿记录
依据 https://open.bilibili.com/doc/4/b14b77b6-8889-8c8b-2e83-17c5a4c550fb ：文章提交需ATC_BASE申请及用户授权，提交与发布分离；正文、简介、分类、模板、原创及标签等参数进入独立本地草稿。只支持纯文本无封面模板5，分类ID人工填写待平台核验，不伪造官方分类，不上传图片/视频，不实现签名/凭据/真实请求。保守本地标题40字、简介200–2000字、正文200–40000字（含AI辅助标识后上限40000）、标签最多10个每个20字；原有手工草稿无结构参数仍保留兼容。schema34增加文章参数及人工投稿记录；参数修改提升Outbox revision、撤销批准，摘要绑定完整参数；复制已批准内容需后端复核。结构化草稿人工提交时同事务消耗原写额度及登记文章ID（虚构测试ID或用户手工核实ID），初始submitted；后续人工记录reviewing/published/rejected，附说明、版本校验和状态边界，不调用平台查询、不自动发帖，不重复扣额度。历史manual_done不冒充发布；恢复撤销未使用批准，保留已登记人工状态。

alpha.4 实际接口 PATCH /outbox/{oid}/article、GET /outbox/{oid}/approved-copy?revision=...、POST/PATCH /outbox/{oid}/article-submission；与原Outbox审核和账户写次数共用，参数及正文修改撤销批准；复制时重新验证有效批准、渠道及账户权限。B站纯文本模板5，分类ID由用户核对；标题40字、简介200–2000字、正文含AI标识最多40000字且正文至少200字，标签最多10个、每个20字。复制JSON仅供人工核对和使用，不构造实际签名HTTP请求。结构化文章必须登记数字文章ID和核实说明，初始submitted，再人工记录reviewing/published/rejected，终态禁止逆转，状态更新不重复扣额度。旧手工记录兼容但不冒充发布；不调用官方接口、读取凭据或自动投稿；ATC_BASE、官方身份、签名、分类和真实状态仍待。仅当前状态和最近说明，详细状态历史审计待治理阶段。

## 12. alpha.5 角色渠道草稿（显式Mock）
仅用户点击生成，使用已绑定且版本匹配角色、已启用Mock模型、当前同渠道有效来源或主题（X/B站），不调用真实模型/凭据、聊天历史、记忆、附件、工具、定时器。离线模板根据角色名及风格选择测试文案，明确Mock，不宣称真实推理。schema35账户独立生成策略默认关闭/0次，日限0–20、共享UTC次数；现有读写额度不扣，模拟费用0，不宣称实际token。策略修改撤销关联生成草稿批准；角色/模型/策略版本变化拒绝旧草稿批准及发送。请求UUID绑定输入摘要，重复相同请求返回同一草稿；单事务记账及创建pending，失败回滚，不自动重试/外发。备份恢复关闭策略，保留草稿及账本，不重放。下一批再评估真实模型隔离与定时生成。

alpha.5实际入口 PATCH /channel-accounts/{aid}/draft-policy、POST /channels/{cid}/generate-draft；账户列表附带策略及今日次数。显式确认，策略及账户/渠道revision校验，必须绑定可用角色及启用Mock模型。只读取角色名称/风格和同渠道有效消息或500字内主题；确定性本地模板不是AI推理，消息/主题片段40字，角色名24字，B站为占位长文供人工修改，X按现有限长裁剪。生成与独立次数同事务；无额外读取/写入、实际token或金额消耗。复用审批、复制和发送守卫，旧生成授权失效需新建。真实模型、独立token/金额预算和调度未实现。

## 13. alpha.6 独立模型草稿调用
复用现有OpenAI兼容网关，仅公开HTTPS模型且启用用量返回、已配置价格；独立账户授权默认关闭、日次数/日月Token/同币种日月金额预算；预览完整发送文本/模型地址与估算，120秒签名绑定输入、目标、角色、模型及价格/策略版本。仅用户确认后原子预留，包含全局聊天预算双向计入；预估以UTF8字节+余量+最大输出，不是精确分词或账单，保留全部预留不退款，超预留用量记入更高值并拒绝草稿。仅角色名/截断风格及单条来源或主题，无历史/记忆/工具/附件。45秒总限、单并发、复用模型槽位，失败/取消/中断未知，不自动重试；成功有完整用量后原子写待审核草稿。恢复关闭策略、保留账本，旧授权失效。仅隔离MockTransport验证，真实平台仍关闭。定时生成另批。

alpha.6实际入口 PATCH /channel-accounts/{aid}/model-draft-policy、POST /channels/{cid}/model-draft-preview、POST /channels/{cid}/model-draft-generate；独立策略、已启用且支持用量的OpenAI兼容公网HTTPS模型、同币种非零价格、绑定角色及双层写权限。预览返回完整system/user文本、模型地址、估算Token/金额及120秒签名确认，输入/身份/目标/策略/角色/模型/价格和全局预算配置绑定。最多单并发、45秒总限，使用原模型槽位，输入最多2000字，风格最多1000字，主题500字内，最大输出不超1024 Token；禁止普通私聊、记忆、工具、附件。预留按UTF8字节+余量+最大输出与最高单价计算，非精确分词/实际账单。未知保留预留，超预留计更高值并拒绝草稿，成功完整SSE及用量后原子写pending。独立尝试列表显示最近10条，原聊天报表仍是聊天维度，预算已双向计入。恢复停用、不重放。仅MockTransport验证实际网关协议，真实供应商/费用、LAN模型和定时生成未验。

## 14. alpha.7 定时Mock主题草稿
复用现有服务内2秒调度tick及可注入时钟，只新增X Mock/B站手工主题任务，QQ仍须来源消息；默认关闭、单次或每日固定UTC偏移时间，首次执行须在未来7天内，启用/编辑/续期明确确认并绑定账户、渠道、Mock策略、角色及模型版本。20项任务（含停用，可编辑复用），UTC日全局5次、每任务1次，复用账户Mock生成次数；不消耗平台读写或真实模型额度。错过60秒/启动补跑/全局暂停均跳过，版本变化停止，授权期满停止；同任务同计划时间唯一，确定性草稿ID、草稿与执行记录及推进同事务，失败不重试，恢复关闭任务保留记录。界面显示最近50条，不自动发送、不调度真实模型、不在程序退出后运行。

alpha.7实际入口 GET /channel-schedules、PUT /channel-schedules/{jid}；复用现有Scheduler.tick与可注入时钟，X本地模拟及B站手工主题任务。明确启用授权、账户/渠道/Mock策略/角色/模型版本摘要，最多7天；单次必须未来日期且在授权内，每日固定UTC偏移，授权到期不自动续期。20项含停用，可编辑复用；UTC全局5次/日、每任务1次/日，账户原Mock次数同时限制。停用保留历史，全局暂停或启动时错过/超过60秒记录跳过，版本变化停用，不补跑。确定性草稿ID与唯一计划时间、同事务生成/记录/推进，保存失败回滚；运行时调度，不调用真实模型/平台，不自动外发。审核中心显示定时来源，任务区手动刷新最近50条历史（原因暂保留机器码），恢复停用任务和授权。

## 15. alpha.8 渠道治理基础
schema38；SQLite事务触发器记录新增草稿、草稿revision/状态变化、人工投稿状态及渠道revision/撤权、收件脱敏。只含内部ID、操作、状态、时间；迁移前历史不伪造。单渠道按收件/草稿/审计、状态及分页查询，JSON元数据导出同页，无正文、发送者、目标、外部ID、凭据。默认无自动清理，手工选择保留1–365天（默认30），UTC整日截止，最多100条未关联任何草稿的收件，120秒签名预览，确认时事务重算；清空正文和actor_id，保留目标及事件ID等去重必要字段，拒绝再次读取/回复已脱敏来源。逻辑脱敏非安全擦除，旧备份/WAL/外部副本不改；已引用收件保护、草稿正文及完整保留政策留后续。账户/渠道配置变动即停用关联定时任务，历史不删。真实平台仍锁定。

alpha.8实际接口 GET /channels/{cid}/governance?kind=audit|events|drafts&status=&limit=50&offset=0；单渠道元数据分页，API上限100/页，前端导出当前页JSON需确认。POST /channels/{cid}/redaction-preview 与 /redact，保留1–365天（默认30），UTC整日截止，最多100条未引用旧收件，120秒签名绑定候选，变化拒绝，模型生成中禁止脱敏。清空正文及发送者字段，保留事件/目标/协议标识和账本，禁止重复恢复及回复。SQLite事务触发器覆盖草稿、B站投稿状态、渠道账户版本及脱敏；不伪造迁移前历史；渠道revision变化立即停用定时任务。历史旧备份、WAL和外部副本不受影响。当前不实现完整审计覆盖、已引用数据/草稿删除、自动保留清理及全量导出。

## 16. alpha.9 隐私生命周期
schema39；终态或拒绝草稿按更新时间保留1–365天，B站提交/审核中、pending/approved/sending/unknown保护。清空标题、正文及人工说明，文章简介用固定占位满足旧约束、标签清空、投稿说明替换；保留原状态、收件引用、文章ID、历史审核摘要、费用及去重记录，不可重新编辑审核。关联收件仅在所有引用草稿均已脱敏后才允许清理。签名预览绑定候选版本，最多100条/类、120秒；独立每渠道保留策略默认关闭30天，明确启用自动清理至少30天，7天授权，UTC日每渠道最多一批，单tick一渠道，暂停/模型生成时不清理；恢复停用，渠道变更停用。不物理擦除或更改旧备份。审计增加调度、模型尝试、保留策略与草稿脱敏。

## rc.1
统一自动保留授权时钟，回拨早于签发时间停用，UTC日单调推进，暂停允许撤权；无新增schema。候选本地验收完成，真实平台和供应商联调仍阻塞。
