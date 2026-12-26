# 数据、配置与接口契约

## 2026-12-26 · rc.29 角色级长期记忆

会话 /role-memory GET 返回 active，PATCH 接收 enabled、revisions 字典和提升时的 memory-policy/preview 令牌。数据目录 role-memory.json v1 原子替换，不复制正文。缺失或损坏时不引入角色记忆，损坏禁止覆盖。schema 46 不变，备份需同步，恢复建议不带授权文件。used_contexts.sources 只在完成轮次记录来源，不传给模型。

## 2026-12-26 · rc.28 角色账号

GET /api/v1/characters/{rid}/accounts 返回 revision 和当前角色 items。PATCH 要求 revision 和 record，新增省略 id，编辑携带 id，解除携带 id 且 record 为 null。仅本机会话。role-accounts.json v1 使用同目录临时文件原子替换，按文件版本防止陈旧写入。缺失时空白初始化，损坏拒绝覆盖。schema 46 不变，随数据库停服备份、恢复该文件，旧版忽略它。

## 2026-12-25 · 1.0.0-rc.27.10

会话授权保护 /api/v1/edge/status、pair、revoke。仅 /api/v1/edge/bridge 的 POST 接受目标环回 Host 与扩展 Origin，配对码有效 120 秒、最多 5 次。绑定后使用带时间与随机数的 HMAC 请求、签名响应和一次性任务票据。本机 edge-pair.json 仅存扩展来源和密钥，禁止分发或导入其他配置。无数据库迁移。

2026-12-13 候选后源码，API v1、schema46。GET /usage 保留 daily_reserved、monthly_reserved 原义，新增 channel_daily_reserved、channel_monthly_reserved 表示渠道模型占用，global_daily_reserved、global_monthly_reserved 分别为两来源合计，按 UTC 计算，未知结果保留。运行详情和会话 latest_run 的图片运行增加可选 vision=true，旧客户端可忽略。写入及确认接口不变。

状态：草案 v0.1 | CL-001 | 2026-11-26。字段为拟定稳定英文 key。业务时间 UTC ISO8601，显示按用户时区。ID 使用 UUID 字符串。所有表默认单本地 owner，仍保留 owner_id 作为授权边界。

## 1. SQLite schema（设计草案，当前实现 v16）

v0.5.2 增加 model_profiles.archived_at、diagnostic_runs(run_id,conversation_id,character_id,detail)、info_calls(id,kind,created_at)。DELETE /models/{mid} {expected_revision} 归档并清除当前凭据，禁止活动/角色引用；POST /models/{mid}/chat-test {approved_revision} 返回 accepted run，GET /runs/{rid} diagnostic{detail,reply}，沿用取消/用量，诊断不进入普通会话/角色列表。POST /info/geocode {query,confirm:true} 返回候选；POST /info/weather {latitude,longitude,confirm:true} 返回 text/source/retrieved_at；POST /info/search {query,confirm:true} 返回 items/source/retrieved_at。查询计数不存关键词。v12→v13 备份迁移。

v0.5.1 新增 lan_settings(owner_id,urls_json,revision)、model_prices(model_id,target_json,price_json,revision,updated_at)、money_budgets(currency,daily_nanos,monthly_nanos,revision)、billing_entries(usage_id,price_json,currency,reserved_nanos,cost_nanos,cached_tokens,source)。GET/PATCH /lan-settings（urls,expected_revision,confirm）；GET/PATCH /models/{mid}/price（price含currency,input_mills,output_mills,cache_mills；expected_revision,model_revision）；POST /models/{mid}/price/backfill（版本、confirm、preview_token）；GET/PATCH /money-budgets[/{currency}]；GET /billing/report?period=today|month|all&dimension=date|model|character|supplier，GET /billing/export?period=... 返回csv。整数nanos为权威本地估算金额，usage.estimated_cost为兼容字段，实际cost仍null。turn_metrics新增estimated_cost/currency/cached_tokens，/usage新增estimated_costs。v11→v12备份；详见 billing_design.md。

v0.5.0 无 schema 变更：正常完成的聊天/主动 turn.model_snapshot_json 增加可空 elapsed_ms（单调时钟，非排队）；run_view.turn_metrics 与消息 model_source 返回 turn_index、character_name、provider、model_label、model_name、base_url、status、elapsed_ms、input_tokens/output_tokens（仅 reported，否则 null）、usage_status。SSE提交消息和历史分页使用同一安全投影，不回传完整模型快照/密钥。旧回复通过历史快照还原模型，旧耗时未知。发布备份与恢复不新增业务表。

v0.4.3 新增 memory_policy_defaults(owner_id,mode) 与 conversation_memory_policies(conversation_id,mode,revision,grant_json,updated_at)，mode off/confirm/auto，初始默认 off；旧会话无记录时维持原行为。GET/PATCH /memory-policy-default {mode}；GET /conversations/{cid}/memory-policy 返回 mode/revision/valid/configured，POST /memory-policy/preview 返回一次性 approval_token、revision、kind、targets；PATCH /memory-policy {mode,expected_revision,approval_token?}，auto 必须提交匹配令牌，grant_json 为会话/成员/角色/模型版本与目标地址绑定，不含凭据。发送和重试新增 auto_context:bool=false，true 仅在持久授权有效时允许；每轮校验 auto_policy_revision 与授权范围及上下文摘要。已完成 turn 快照增加 used_context（text/local_memories），run_view.used_contexts 含 turn_index、character_name、text、local_memories；原消息/记忆删除不自动清除历史快照。v10→v11 备份迁移。

CL-402～404 新增 channels、inbound_events、outbox、channel_reads；v9→v10 备份迁移。渠道按账号/目标/模式绑定，默认停用、读写关闭，修改采用 expected_revision。GET/POST /channels、PATCH /channels/{id}；GET /channels/{id}/inbox、POST /channels/{id}/mock-event、POST /channels/{id}/read-x（post_id、expected_revision、confirm=true）。GET/POST /outbox、PATCH /outbox/{id}、POST /outbox/{id}/review（decision、review_digest、expected_revision）、/send（confirm=true、expected_revision）、/resolve（decision、note、expected_revision）。批准十分钟有效，正文与绑定版本固定；发送领取事务标记 sending，随后 sent/failed/unknown；启动恢复 sending 为 unknown。终态禁止重发。手工提交标记不代表平台回执。X 令牌只从环境变量读取；模拟收件和公开帖子内容不自动进入聊天或记忆。详见 channel_design.md。

CL-401B/C 增加 scheduled_jobs generation(text/ai), window_end(可空), idle_minutes, turns, approval_json；新增 proactive_runs(run_id,job_id,scheduled_at,job_revision)，外键关联 occurrence。POST /scheduled-jobs/preview 接 JobConfig，返回 approval_token、topic、instruction、roles、authorization_days、daily_calls、daily_tokens；启用 AI 的 POST/PATCH 需要该令牌。授权绑定角色/模型/会话版本及具体配置，7日有效。主动运行使用 system 触发消息（非用户）、现有 run/turn/usage；历史 occurrence 关联 run_status,error_code，run_view.proactive=true；禁止聊天重试。队列延迟>60秒拒绝，暂停或编辑取消；独立每日6次/12000Token及每角色3次，估算非金额硬上限。v8→v9备份迁移。

CL-401A：新增 scheduled_jobs（id、owner_id、conversation_id、character_id、title、content、kind greeting/reminder、frequency daily/once、local_date、clock HH:mm、offset_minutes、quiet_start/end、enabled、next_due_at UTC、revision、created_at/updated_at/archived_at）；scheduled_occurrences（job_id+scheduled_at 唯一、recorded_at、character_id、conversation_id、title 快照、status sent/skipped、reason、message_id）；scheduler_state 单行 paused，原全局暂停跨重启恢复。GET /scheduled-jobs 返回 items/history（最近100条）及 global_daily_limit=10 / role_daily_limit=3；POST 同路径 {id UUID,config} 幂等创建，PATCH /{id} {expected_revision,config}，DELETE /{id} revision 归档。GET /conversations/{cid}/scheduled-messages?after_seq=0 返回至多100条新增定时消息。定时文本 sender_kind=character、run_id=null，不插入 run、turn、usage；与 occurrence 及下一次触发同事务。任务一次/角色三次/全局十次每UTC日；启动过期合并跳过，运行延迟>60秒跳过；安静、暂停、忙、角色不可用、限额均不补发。v7→v8 自动备份。

CL-304B2b 无 schema 变更。草稿预览/提交新增互斥 source_ids:UUID[]（2至5条不同来源，仅 memory）；source_id 单条契约保持。批量预览 source_ids、source_text（完整 [{seq,content}] JSON，最多6000 UTF-8字节）、source_seq（第一条）、truncated=false、instruction、目标模型及 max_output_tokens。HMAC 绑定有序来源、摘要、角色/模型版本及请求键；turn.draft_guard 保存来源 ID 列表和摘要，运行前校验。模型输出必须为每个来源序号恰好一项的 [{seq,content:string|null}]，不允许其他字段、未知或重复序号；内容1至1000字符，null 无候选。事务写入每条来源的待审核记忆，规范化重复跳过；无效整批回滚。turn 快照 draft_result 保存 results（source_id/source_seq/outcome/result_id）及 created_count，run_view.draft 返回该摘要；draft_jobs.result_id 兼容保留首个新增 ID。未新增历史消息或表。

CL-304B2a 无 schema 变更。群聊预览、发送、重试预览及重试新增可选 include_group_memory:bool=false；授权令牌绑定该开关及逐轮记忆摘要，turn 返回 context_text / memory_count，快照 group_context_guard 保留 member_epoch、记忆ID/版本及摘要；执行前重算，变化 REVISION_CONFLICT。完成轮次的 group_memory_deliveries 统计发送条次。GET /conversations/{cid}/drafts/sources?kind=memory|diary&before_seq=... 返回 items（id、seq、excerpt、has_draft）、next_cursor（每页30条）；预览与提交可选 source_id UUID，预览返回实际 source_id，已受理请求键不可换来源。未指定仍取最近一条，执行按已绑定来源，不随新消息漂移。浏览器会话记忆偏好仅 localStorage，不是服务器授权。

CL-304B1 新增 draft_jobs(run_id,conversation_id,kind,request_key,outcome,result_id)，关联现有 runs/turns/usage，(conversation_id,request_key) 唯一。kind memory/diary。POST /conversations/{cid}/drafts/preview（kind、request_key UUID）返回 approval_token、source_text/source_seq/truncated、instruction、base_url/model_name/max_output_tokens。POST /conversations/{cid}/drafts 同字段加 approval_token，202 返回 run_view；GET /conversations/{cid}/drafts?kind=memory|diary 查询最近任务；GET /runs/{id} 和取消仍复用，draft 字段含 kind/outcome/result_id，outcome created/no_candidate/duplicate 或 null。普通聊天 latest_run、幂等和 retry 排除草稿。新草稿仅 pending，来源消息ID保留；无聊天消息插入。v6→v7 自动备份迁移。

CL-304A 无 schema 变更。私聊 POST /conversations/{cid}/preview、POST /runs/{rid}/retry/preview 返回 context_approval、context_text、base_url、model_name、model_id、model_revision；原群聊契约不变。发送/重试可选 context_approval（64位十六进制 HMAC），仍必须确认模型 ID 与 revision。绑定正文/重试目标、幂等键、历史尾序号、角色/模型快照和资料版本。turn 快照 context_guard 保存相关记忆/关系 ID 与 revision、角色 revision、member_epoch 与资料摘要；执行前重算并检查，变化拒绝。只对外部私聊生效，资料作为 JSON 参考数据加到系统提示且计入预算；未提供授权则不增加额外资料。

CL-303A：model_profiles 增加 include_usage（默认1）、secret_source（env/dpapi，默认 env）；model_credentials 独立保存 model_id、ciphertext（Windows DPAPI BLOB）。GET /model-presets 返回公网模板、当前本机可信 LAN 地址、local_encryption；模型 API 仅增加来源、配置状态，不返回 Key 或密文。POST /models/{mid}/credential（expected_revision、key），DELETE 同路径（expected_revision）；修改/清除停用模型并增加 revision。同源路径变化保留密钥，跨来源或改用环境变量时可同步清除或替换原加密密钥。GET 模型列表允许停用且未填写模型 ID 的配置，启用时必填模型 ID。POST /models/{mid}/probe 仍需批准 revision，仅 GET /models；不支持列表返回 MODELS_UNSUPPORTED；402 聊天返回 PROVIDER_BALANCE；LAN 非白名单 ENDPOINT_BLOCKED。配置 [gateway] trusted_lan_base_urls 默认空列表，启动时规范化，每次请求校验。v5→v6 备份迁移，旧配置保留。

CL-302 新增 relations（id、owner_id、conversation_id、character_id、target、member_epoch、target_epoch、label、affinity、note、enabled、revision、updated_at）与 diaries（id、owner_id、conversation_id、character_id、member_epoch、title、content、status、source_message_id、revision、created_at、updated_at）。GET /conversations/{cid}/social/{rid} 返回 relations/diaries，POST/DELETE /relations/{target}（相对于该路径；target 为 user 或同群其他角色ID）；新增关系 expected_revision=0，更新/删除校验版本。POST /diaries、POST /diaries/extract、PATCH/DELETE /diaries/{did}；草稿 pending，审核可 approved/rejected。关系方向独立，成员入群 epoch 限制范围；旧 scope 不在当前列表显示。没有自动提示注入或模型请求。v4→v5 自动备份迁移。

CL-301 新增 memories 表：id、owner_id、conversation_id、character_id（群聊为空）、content、status、source_message_id、anchor_seq、revision、created_at、updated_at。每会话最多500条；内容1–1000字符；同一会话同一源消息唯一。GET/POST /conversations/{id}/memories，POST /conversations/{id}/memories/extract，PATCH/DELETE /conversations/{id}/memories/{memory_id}（expected_revision）。仅批准的同作用域记忆进入全 Mock 轮次，外部模型不注入；schema v3→v4 一致备份与事务迁移。详见 memory_design.md。

CL-202B 不新增 schema。POST /conversations/{id}/preview 与 POST /runs/{id}/retry/preview 使用对应发送/重试请求结构，仅返回本次计划：approval_token、requires_confirmation、turns（角色、模型、地址、模型版本、history_from_seq、max_output_tokens）、external_requests、max_external_output_tokens。外部群聊发送/重试提交 group_approval（64位十六进制 HMAC）；绑定客户端幂等键、消息、@、轮次、成员及角色/模型版本、历史尾序号或重试目标。事务内重新计算，不匹配拒绝 403。外部计划的 turns 快照内新增 group_guard，后续每轮核对成员与配置版本。私聊原有 approved_model_id/revision 兼容。

CL-202A 不改变 schema。新增受本地会话 token 保护的 GET /runtime（executing、queued、max_parallel_runs、queue_capacity、queue_timeout_sec、run_timeout_sec、paused、closing、storage_fault、managed），POST /runtime/pause（paused 布尔值），POST /runtime/stop（管理实例专用，CLI 可提交 instance_proof）。GET /instance/proof 使用64位十六进制随机挑战和本机实例密钥 HMAC 验证身份；不返回密钥。新增 QUEUE_TIMEOUT、RUN_TIMEOUT、PAUSED 错误；单轮超时保留 NETWORK_TIMEOUT。运行和排队超时不撤销已提交轮次。

CL-201 实际增量：conversations.kind 支持 private/group；members.position 控制发言顺序，新增/重入 history_from_seq 为当前下一消息序号；runs.request_mention 记录指定首位角色，消息幂等比较正文、轮次与指定角色。群聊2～10个 Mock 角色，默认3轮、范围1～10，mention_ids 最多1个。PATCH members 使用 expected_revision 和完整有序 member_ids，运行中拒绝。RunSnapshot 额外 current_character_id、completed_turns；Accepted 返回 max_turns；历史及 message.committed 事件带 turn_index，事件包含持久化 message 对象。失败/中断仅最近运行可重试，剩余轮次建立新 run 并保留已提交回复。v2→v3 迁移自动备份。见 group_chat_design.md。

CL-104B 实际增量：model_profiles 允许 mock/openai_compatible，增加 base_url/secret_ref；v1→v2 自动备份及事务迁移。POST /models 默认停用，PATCH /models/{id} 使用 expected_revision/config，POST /models/{id}/probe 使用 approved_revision 返回模型列表（不是聊天探测）。POST messages/retry 外部模型增加 approved_model_id/approved_model_revision，匹配后才允许请求。GET /usage 返回本地占用与日内已报告输入/输出 Token；金额仍为 null。实际范围见 model_gateway_design.md。

| 表 | 主字段（除非标注，非空） | 约束 |
|---|---|---|
| owners | id, display_name, created_at | MVP 单 owner |
| model_profiles | id, owner_id, label, provider, base_url, model_name, context_tokens, secret_ref, temperature, max_output_tokens, enabled, revision | secret_ref 仅引用；不存明文 |
| characters | id, owner_id, name, avatar_ref?, persona, style, background, boundaries, model_profile_id, enabled, archived_at?, revision, created_at, updated_at | FK，名称1–64字符，persona等合计≤12000字符 |
| conversations | id, owner_id, kind(private/group), title, created_at, archived_at?, revision | private 仅1个活跃角色 |
| members | conversation_id, character_id, joined_at, history_from_seq, left_at? | 复合键；重入使用新成员记录或显式修订起点 |
| messages | id, conversation_id, seq, sender_kind(user/character/system), character_id?, display_name_snapshot, content, status(committed/partial/failed/cancelled), client_message_id?, run_id?, created_at | UNIQUE(conversation_id,seq)，UNIQUE(conversation_id,client_message_id)；只有 committed 可用于上下文 |
| runs | id, conversation_id, trigger_message_id, status, max_turns, current_turn, execution_token?, error_code?, created_at, started_at?, ended_at? | 同会话至多一个 active run；终态不可逆 |
| turns | id, run_id, turn_index, character_id, character_revision, model_snapshot_json, status, message_id?, error_code? | UNIQUE(run_id,turn_index)，快照不得含密钥 |
| usage | id, turn_id, attempt_no, input_tokens?, output_tokens?, estimated_cost?, currency?, status, created_at | UNIQUE(turn_id,attempt_no)；未知为 NULL，不伪造0 |
| memories (P3) | id, owner_id, character_id?, conversation_id?, scope, type, content, source_message_id?, confidence?, status, created_at, updated_at | scope=private/group/shared，pending/approved/rejected；共享须显式确认 |
| jobs (P4) | id, owner_id, character_id, conversation_id, rule_json, timezone, next_due_at, enabled, revision | 安静时段，任务上限；occurrences 表 UNIQUE(job_id,scheduled_at) |
| channel_bindings (P4) | id, owner_id, channel, account_ref, external_conversation_id, conversation_id, enabled | 同一授权账号/外部会话唯一映射 |
| inbound_events (P4) | channel, account_ref, external_event_id, received_at, status | 组合唯一键；验签后入库 |
| outbox (P4) | id, owner_id, channel, destination, content, content_hash, status, approved_at?, expires_at?, external_message_id?, idempotency_key, error_code? | 目的地/内容与批准绑定；发送结果未知禁止自动重发 |
| schema_migrations | version, applied_at, checksum | 单调升级 |

所有 FK 开启；conversation_id+seq 索引、记忆范围索引、任务 due_at 索引；按 owner 检查资源归属。活跃状态 queued/running/cancel_requested 使用部分唯一索引保障每会话唯一。群成员退出保留历史；物理删除按明确依赖顺序事务处理。聊天导出 JSON/Markdown 仅本地用户授权，默认不含密钥；删除会话同时清理其消息、turn、run、usage关联、派生记忆、索引和待发送任务，并告知已导出/平台侧内容无法自动撤回。删除不等于擦除旧备份，另提供备份清理操作。

## 2. API v1

统一 JSON 请求 UTF-8；成功 200/201/202；错误体 {error:{code,message,request_id,retryable}}；资源无权限返回404，不泄露存在性。所有写入携带本地会话授权，revision 冲突409。列表 cursor 分页。下列为规划，未运行。

| 方法及路径 | 输入 | 成功输出 |
|---|---|---|
| GET /api/v1/health | - | version, readiness, db_schema |
| GET/POST /api/v1/characters | cursor / CharacterDraft | page / Character |
| PATCH /api/v1/characters/{id} | expected_revision, changed_fields | Character |
| DELETE /api/v1/characters/{id} | 归档意图 | archived |
| GET/POST /api/v1/models | cursor / ModelDraft | page / ModelProfile（脱敏） |
| POST /api/v1/models/{id}/probe | 受控测试输入 | latency, capability, error? |
| GET/POST /api/v1/conversations | cursor / kind,title,member_ids | page / Conversation |
| PATCH /api/v1/conversations/{id}/members | add/remove, history_access, expected_revision | members |
| GET /api/v1/conversations/{id}/messages | before_seq,limit | page, next_cursor |
| POST /api/v1/conversations/{id}/messages | client_message_id,content,mention_ids?,max_turns? | 202: message_id,run_id,status |
| GET /api/v1/runs/{id} | - | RunSnapshot |
| GET /api/v1/runs/{id}/events | Last-Event-ID | SSE |
| POST /api/v1/runs/{id}/cancel | - | 当前状态，幂等 |
| POST /api/v1/runs/{id}/retry | client_request_id | 新 run_id，引用旧输入；不重复用户消息 |
| GET /api/v1/usage | from,to | tokens,cost_by_currency,unknown_count |
| GET/POST /api/v1/memories (P3) | scope / MemoryDraft | page / Memory |
| PATCH/DELETE /api/v1/memories/{id} (P3) | 状态或内容更新/删除确认 | Memory / deleted |
| GET/POST /api/v1/jobs (P4) | cursor / JobDraft | page / Job |
| GET /api/v1/outbox (P4) | status,cursor | page |
| POST /api/v1/outbox/{id}/approve (P4) | content_hash,expected_destination | approved |
| POST /api/v1/outbox/{id}/reject (P4) | - | rejected |

示例发送：
```json
{"client_message_id":"b3e19d44-749c-4564-875c-1448939241ef","content":"今天想聊电影","mention_ids":[],"max_turns":3}
```
重复 client_message_id 且内容一致返回原 run；不同内容冲突409。群聊 max_turns 1–10，私聊固定1。每次 retry 建新 run，仅失败/中断的 run 可重试；已经成功的子 turn 保留，重试只补未完成轮次，不删除成功消息。失败或取消时历史仍可读取。

SSE 事件结构：
```text
id: 7
event: message.delta
data: {"run_id":"...","seq":7,"turn_index":1,"character_id":"...","delta":"你好"}
```
事件名 run.started、turn.started、message.delta、message.committed、turn.failed、run.completed、run.failed、run.cancelled、resync、heartbeat。run_id 内 seq 严格递增；客户端丢弃重复 seq，缺口或 resync 后读取快照并重建未完成显示，最终以数据库消息为准。心跳每15秒（建议），不含聊天内容。错误码 INVALID_ARGUMENT(400), UNAUTHORIZED(401), NOT_FOUND(404), REVISION_CONFLICT/RUN_BUSY(409), CONTEXT_LIMIT(422), BUDGET_EXCEEDED/QUEUE_FULL/RATE_LIMITED(429), PROVIDER_AUTH/PROVIDER_ERROR(502), NETWORK_TIMEOUT(504), STORAGE_ERROR(503), CHANNEL_UNSUPPORTED(422), APPROVAL_REQUIRED(403)。运行错误码也经 SSE 和快照返回。

## 3. 模型网关契约

ModelRequest：request_id、profile_id、model_name、messages[{role,content}]、temperature、max_output_tokens、timeout、可选 tools schema。ModelEvent：kind(delta/usage/finish/error)、delta?、finish_reason?、usage?、error_code?。同一 stream 只能有一个终止事件，缺终止事件按失败处理。能力声明 supports_streaming、supports_tools、supports_vision；缺能力明确禁用 UI 选项。Mock 固定响应/可配置延迟/失败，默认不联网。OpenAI-compatible 适配器优先只实现文本 chat completions SSE（具体厂商差异 P0 验证），其他协议单独适配，不能以兼容名义默默丢字段。

## 4. 配置

拟定 config.example.toml，用户级配置覆盖示例默认值，环境变量只用于密钥；更改 provider/profile/预算即时作用于下一 run；host/port/db_path 重启生效。非法配置启动失败并报告字段，不回退到公网监听。

```toml
[server]
host = "127.0.0.1"
port = 8765
[runtime]
max_parallel_runs = 2
queue_capacity = 32
max_group_turns = 3
max_group_turns_limit = 10
max_input_chars = 8000
max_output_tokens = 2048
connect_timeout_sec = 10
first_token_timeout_sec = 30
turn_timeout_sec = 120
run_timeout_sec = 600
max_retries = 2
[budget]
daily_token_limit = 50000
monthly_token_limit = 1000000
[features]
auto_memory = false
proactive_messages = false
external_channels = false
external_posting = false
```

上述限值是建议初值，P0 确认；并发1–8、队列1–128、超时1–600s（整 run 可至1800s）、重试0–2。预算令牌按请求预留输入估算+最大输出，结束结算真实 usage；跨并发原子预留，未知 usage 保留保守占用，无法核实的金额显示未知。另可配置日/月费用上限及币种，未配置价格时禁用自动付费任务，禁止把不同币种直接合计。模型 key 使用 OS 凭据引用或环境变量；导出不得包含密钥。

## 5. 迁移、备份与恢复

SQLite 启动检查 schema_version；迁移前以 SQLite backup API 生成一致备份（不能直接复制活动 WAL 主文件），迁移与版本写入同一事务，失败回滚并进入只读/维护提示。未知更高版本拒绝写入，旧数据不覆盖。备份包含 DB、必要头像/配置，排除凭据；恢复前验证 schema/文件 hash、路径安全、临时目录空间，关闭写入并保留恢复前备份；导入不得接受绝对路径、..、符号链接逃逸或超额附件。用户需知晓 SQLite 默认非加密，后续若需要磁盘级保密再评估 SQLCipher 或 OS 加密。

v0.3.3：health 增加 private_context；私聊预览新增 memory_count / relation_included，运行快照增加 context_memory_count / context_relation_included（已批准资料计数，仅完成态显示发送结果）。已批准记忆规范化重复返回 DUPLICATE_MEMORY。无 schema 变更。

v0.5.3: info_network(id=1,mode,proxy,revision)，GET/PATCH /info/settings（mode,proxy,expected_revision,confirm:true）；POST /info/test {service:weather|search,confirm:true} 返回 ok/service/elapsed_ms；weather 返回 cached 与原 retrieved_at；无凭据代理地址存库，恢复重置直连，v13→v14 迁移前备份。

v0.5.4: info_policies(conversation_id,mode,revision,guard,expires_at)、info_audit(id,conversation_id,kind,query,status,source,elapsed_ms,error_code,created_at)，GET/PATCH /conversations/{cid}/info-policy (mode,expected_revision,confirm:true)，POST /info-preview {text} -> plan/policy/approval_token，POST /info-execute {text,approval_token,confirm} -> text/id/source，GET /info-audit -> items。单次计划不持久化，恢复撤销自动授权；迁移前v14备份。

v0.6.0 不新增schema，GET /desktop/notifications（同源会话鉴权）返回 {count}：仅未归档会话已提交的定时/主动角色消息总数，不返回正文、角色或密钥。CLI --desktop-state 只输出 state/free|blocked|version_mismatch|ready、port、ready时notification_count；--desktop-open仅验证后打开固定环回URL。

v0.6.1: scheduled_jobs 增加 include_memory/include_relation 默认0、cooldown_minutes 默认0；JobConfig 对应布尔与0~10080分钟，固定文本禁止额外上下文；群聊禁止关系资料。AI preview.roles[].context_text 包含精确材料，approval_json.guard 在开启资料时包含成员guard及各轮资料版本/摘要；原无资料guard兼容。run.used_contexts沿用原结构。info-preview.plan 增加可选 natural=true，info-execute对此需要confirm:true。迁移撤销旧auto联网授权（降为confirm），保留其他配置和历史。


## CL-602E1 搜索配置与状态

新增用户 config.toml [info]：search_provider 为 brave/tavily/off；daily_search_limit 与 daily_weather_limit 为 0～1000 严格整数，默认分别 5、20。启动读取，既有配置缺省兼容；0 禁止查询类型（天气零额度也禁止缓存返回），不增加数据库表或迁移。

GET /api/v1/info/status（需 session token）返回 provider、provider_name、providers[{id,name,key_env}]、limits{search,weather}、used{search,weather}、day_utc，不返回密钥或实际账单。POST /info/search、/info/test（search）、/conversations/{cid}/info-execute（search）接受 expected_provider，默认 brave 仅兼容旧客户端；不匹配 403，off 403，额度不足 429。搜索预览增加 provider/provider_name；既有 guard 失效，自动授权需重新确认。结果结构保持 items/title/url/description/source/retrieved_at。


## CL-602E2 DeepSeek 接口补充

search_provider 枚举新增 deepseek；[info].deepseek_fetch_enabled 为严格布尔（默认 false）。GET /info/status 增加 fetch_enabled 与 search_max_chars（DeepSeek=128，其余=200）。expected_provider 支持 deepseek；POST /info/fetch {url,expected_provider:"deepseek",confirm:true} 返回 {title,text,url,source,retrieved_at,truncated}；无效 URL 400，未授权/关闭 403，超额度 429，返回无正文 502。Fetch 共用 info_calls.kind=search，不新增 schema。search 响应保持兼容。原生 server_tool_calls/annotations 尚无持久化契约。


## CL-602E3–E6 v17 接口与迁移

v17 迁移备份 v16；info_network 新增 search_provider、daily_search_limit、daily_weather_limit、fetch_enabled（NULL 表示沿用 TOML）以及 daily_native_limit（0 默认关闭，0～100）。配置使用同一 revision；PATCH /api/v1/info/config {provider,daily_search_limit,daily_weather_limit,fetch_enabled,daily_native_limit,expected_revision,confirm:true} 即时生效，返回 /info/status。GET /info/status 增加 revision/native_limit/native_used/fetch_preference/request_stats。GET /info/requests 返回最近100条请求元数据（不含正文/密钥）。native_tool_runs 按 run_id 记录受理的原生请求，info_request_details 记录独立请求 provider/operation/status/elapsed_ms/cost_mills（人民币千分之一元，NULL 未知）。旧 info_calls 保留，无历史费用补算。恢复关闭原生及阅读并撤销授权；中断中的请求标记 unknown。

POST /conversations/{cid}/messages 增加 tool_mode=off/native/native_read/universal/auto、tool_confirm、tool_revision；非 off 仅单轮外部模型私聊，必须提供已确认模型 id/revision，不允许自动上下文、额外记忆或群聊授权；幂等键绑定原模式。工具模式计划保存在 turn.model_snapshot_json，配置/成员/角色/模型版本变更后不继续。tool.progress 事件 phase=searching/completed；完成的 turn_metrics/tool_summary 包含 mode/counts/sources（未知 counts=null），不持久化原始服务端签名或思考。工具失败/取消无自动重试，缺最终用量为 unknown。普通消息默认 off 保持兼容。通用一次 web_search，最多2个模型请求，合并两次已报告 Token；任一缺用量时整体未知。

## 后续契约草案（v0.7.0–v1.0.0）

实际基线仍为 v17。计划媒体资源、任务及权限契约见 [media_gateway_design.md](media_gateway_design.md)，语音角色/策略见 [voice_design.md](voice_design.md)，图像附件/视觉见 [vision_image_design.md](vision_image_design.md)，渠道账号、事件、草稿及状态见 [channel_integration_v080.md](channel_integration_v080.md)，人格/事件/关系/策略见 [personalization_v090.md](personalization_v090.md)。v1.0 兼容契约见 [stable_release_v100.md](stable_release_v100.md)。拟 schema18–21，最终按实际迁移链分配；本次不调整现行 API、数据库或版本。

## alpha.2 schema19 实际契约

v0.7.0-alpha.2 已使用 schema19（新增 stt_settings/stt_requests；旧 v18 迁移校验保留）。实际字段、STT 专用 raw WAV API 与授权、配额、恢复及内存资产边界见 [media_gateway_design.md](media_gateway_design.md) 第8节。未来版本不复用 schema19 号，按实际迁移链递增。

## alpha.3 schema20 实际契约
新增 tts_settings/character_voice/tts_requests/tts_audio，短音频 BLOB 和任务原子提交，历史音色快照、语音范围校验及备份检查；详见 [媒体架构](media_gateway_design.md) 第9节。schema20 为实际基线，未来迁移顺延。

## alpha.4 schema21 实际契约
tts_requests.auto_mode 默认0、自动=1，自动消息部分唯一索引、自动日额度索引；授权仅运行期内存。语音资源及历史契约不变，实际API详见 [媒体架构](media_gateway_design.md) 第10节。

## alpha.5 schema22 实际契约
新增 audio_policy、audio_cleanup_log、audio_cache_hits，继续使用 tts_audio BLOB；新增统一音频管理API与缓存复用确认，备份恢复关闭自动清理。详见 [媒体架构](media_gateway_design.md) 第11节。未来迁移顺延。

## v0.7.1-alpha.1 schema23
avatar_assets(id,owner_id,character_id UNIQUE,width,height,thumb_side,data,thumbnail,bytes,sha256,thumbnail_sha256,created_at)。短图有界 BLOB，事务替换/删除并递增角色revision；角色列表附 avatar_asset_id；图片不进入模型请求。v22备份及v23恢复校验见 [图片设计](vision_image_design.md) 第6节。

## v0.7.1-alpha.2 schema24
image_resources(id,owner_id,scope=library|role,scope_id,width,height,thumb_side,data,thumbnail,bytes,sha256,thumbnail_sha256,created_at)，role_avatars(character_id,asset_id)，message_avatars(message_id,asset_id)。迁移v23头像保持ID；提交消息触发器保存历史引用，引用保护及有界备份见 [图片设计](vision_image_design.md) 第7节。

## v0.7.1-alpha.3 schema25
vision_capabilities(model_id PRIMARY KEY,enabled,revision,model_revision)；message_assets(message_id,position,asset_id)，按消息有序且同图不重复；图资源删除同时保护头像、消息头像、消息附件引用。普通私聊本地Mock附件，保存签名摘要及运行快照，恢复停用视觉能力。详见 [图片设计](vision_image_design.md) 第8节。

## v0.7.1-alpha.4（沿用schema25）
vision_capabilities 使用既有模型绑定revision；公网HTTPS模型可显式开启Chat Completions图片协议。运行快照vision_guard增加端点、模型名、配置上下文预留、输出限制、价格快照及HMAC凭据指纹；只保存图片资源ID/hash等元数据，实际PNG字节从授权资源取出，仅内存组装请求。billing_entries仍用既有live类型，视觉price_json=null、金额未知；文本历史补算通过vision_guard标识排除视觉记录。备份恢复关闭所有视觉能力。JPEG/WebP仅客户端转换，image_resources仍为PNG。

## v0.7.1-alpha.5 schema26
image_generation_settings(id=1,enabled,daily_limit,revision)，默认关/5张；image_generation_jobs(id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at,ended_at,error_code,preview_png,sha256,asset_id,saved_at,discarded_at)，owner+client_key唯一；running→completed/failed，重启running→unknown。completed预览或已保存/已丢弃状态互斥；保存后的库图引用ON DELETE SET NULL，生成记录保留。预览BLOB与已存库图不重复持有；图片列表新增generated来源标识；图片生成提示词原文不持久化、无真实费用。迁移保留v25，恢复停用生成。

## v0.7.1-alpha.6 schema27
image_generation_live(id=1,enabled,base_url,model,daily_limit,unit_micros,daily_micros,monthly_micros,revision)，默认关及0金额；专用环境密钥不入库。image_generation_jobs 原子重建，保留v26数据并增加provider/model/estimated_micros/endpoint；Mock默认model=mock-pattern-v1、预留0；真实单张1024、预留>0。生成资产元数据增加generation_provider，库图删除仍ON DELETE SET NULL，记录与预留保留。真实费用是用户声明预留、非实际账单；恢复停用两类生成，保留任务及预留。

## v0.7.1-alpha.7 schema28
image_generation_comfy(id=1,enabled,base_url,checkpoint,daily_limit,revision)，默认关、环回8188、checkpoint空、5张。image_generation_jobs重建保留v27数据，provider新增comfyui（512方图、预留0），remote_prompt_id及phase记录本地任务进展；停止等待标unknown/LOCAL_CANCELLED，已用次数保留，迟到结果拒绝。库图generation_provider区分三类来源。备份恢复关闭三类生成及视觉能力；远端ComfyUI自身输出/历史不属于CyberLife备份。

## v0.7.1-alpha.8 schema29
image_policy(id=1,limit_bytes,retention_days,revision)，默认33554432/0/1；limit_bytes限制4194304–33554432，retention_days 0–365，策略修改不删除图。image_cleanup_log(id,mode,count,bytes,created_at)，mode=single|manual，仅成功删除审计，最近20条查询。库图容量按原图+缩略图逻辑字节，生成预览独立，不改变原表/引用和生成任务记录；备份保留策略及审计，仍以原硬上限校验，不要求既有数据低于动态上限。v28迁移备份保留。

## v0.7.1-alpha.9 schema30
file_assets(id,owner_id,name,bytes,sha256,created_at)，id UUID，owner local，文件路径由ID派生为CYBERLIFE_HOME/file-assets/UUID.bin；不持久化原文件路径。单文件32MiB，独立物理256MiB/1024对象。短图、语音和生成预览表不变。索引仅在文件写入并校验完成后登记；失败或恢复后旧对象可能未索引，计入物理容量，暂不删除。完整备份含文件索引时用ZIP，清单hash与库一致，先文件后库切换，恢复不改变原外部授权停用策略。

## v0.7.1-alpha.10（保持schema30）
file_assets原表及备份格式不变。显式删除先删除索引再删除磁盘对象，失败保留未索引文件；不产生新指向缺失文件的索引。未索引清理为签名计划，120秒、mtime至少24小时、每批最多200，实际成功及失败分开返回。无新增持久清理审计表；未来引用表接入前须补齐引用保护。旧备份不删除，完整ZIP可恢复删除文件。

## v0.7.1-rc.1

冻结schema30，保持alpha.9/10的SQLite/ZIP完整备份格式，不新增数据库迁移或业务字段。

## v0.8.0-alpha.1 schema31
channel_accounts(id,owner_id,platform,mode,external_account_id,enabled,allow_read,allow_write,daily_read,daily_write,revision,created_at)，唯一(owner,platform,mode,external_account_id)，最多100个身份；X真实账号CHECK强制enabled=0。channel_role_bindings(channel_id PK,character_id,character_revision)，可选绑定已启用未归档角色，角色revision变化拒绝动作；身份/目标改变移除绑定。channel_account_calls(id,account_id,channel_id,op,reference_id,created_at)，op=read|write|manual，唯一(op,reference_id)，记录本地尝试、UTC日统计，非外部账单。保留原channels/inbound_events/outbox，关联账户或绑定修改增加渠道revision并撤销approved状态；既有草稿快照不会被改写，须新建。迁移保留schema30备份并停用旧渠道及账户、撤销批准，历史不回放；恢复同样停用账户并保留账本。新账本只记录schema31后的尝试，不追溯历史次数。

## v0.8.0-alpha.2 schema32
qq_sandbox_events(inbound_id PK,account_id,message_id,event_type,event_at,expires_at,payload_digest)，UNIQUE(account_id,message_id)，仅存本地模拟消息的规范元数据及原始摘要。关联inbound_events.source=qq_sandbox，external_id为保留qqsim:摘要标识；原普通Mock收件禁止伪造此前缀。账号/目标/渠道版本及原始摘要匹配时幂等，否则拒绝；读额度和事件元数据同事务写入。回复预览由事件类型、绑定目标及消息ID派生，固定文本类型0与seq1；仅Mock发送。审批期限取原10分钟和事件expires_at较早者。恢复保留消息与账本并停用渠道/账户，旧批准撤销。schema31迁移备份保留。

## v0.8.0-alpha.3 schema33
x_sandbox_policy(account_id PK,enabled,fixture_identity,users_read,tweet_read,tweet_write,identity_micros,read_micros,write_micros,daily_micros,monthly_micros,revision)；仅X Mock账户，默认无策略/关闭/零费用及预算。x_sandbox_attempts(id,account_id,channel_id,op,reference_id,estimated_micros,state,created_at)，UNIQUE(channel_id,op,reference_id)，op=read|write，state=reserved|completed|failed|unknown；预留计入UTC日/月共享额度，失败或未知不退款。读来源x_sandbox，external_id=xsim:帖子ID，普通Mock不能使用保留前缀；读取成功的同渠道同版本ID幂等。写关联原Outbox ID，回执mock-x-，模拟策略变更撤销关联批准。恢复停用策略及账户/渠道，reserved转unknown，保留费用账本；schema32迁移备份保留。无真实OAuth令牌字段或真实费率。

## v0.8.0-alpha.4 schema34
bilibili_article_params(outbox_id PK,category,summary,tags,original,close_reply)，仅B站手工文章，纯文本模板5；保守本地长度及标签限制，分类为人工输入。bilibili_submissions(outbox_id PK,account_id,article_id,approved_digest,state,revision,note,created_at,updated_at)，UNIQUE(account_id,article_id)，状态submitted/reviewing/published/rejected，仅人工核实；登记时与原Outbox manual_done及账户写次数同事务提交，后续状态更新不扣次数、不外发。完整投稿参数纳入审核摘要，修改撤销批准；后端复核批准后提供复制文本/JSON。保留旧手工草稿兼容；恢复保留人工记录、关闭账户/渠道、撤销未使用批准。仅当前状态及最近说明，非逐次状态审计流水。

## v0.8.0-alpha.5 schema35
channel_draft_policy(account_id PK,enabled,daily_limit,revision)，默认无策略/关闭/0，账户共享UTC日次数0–20。channel_draft_generations(outbox_id PK,account_id,character_id,character_revision,model_id,model_revision,policy_revision,input_digest,created_at)，与Outbox pending草稿同事务保存，按请求UUID和摘要幂等。仅确定性Mock模板，不使用真实模型、私聊、记忆、工具、附件。记录角色和模型版本，旧生成策略或版本不匹配禁止批准/复制/发送。策略修改撤销关联生成草稿的批准，恢复停用策略及账户渠道并保留历史账本，不重放。

## v0.8.0-alpha.6 schema36
channel_model_policy(account_id PK,enabled,daily_calls,daily_tokens,monthly_tokens,currency,daily_nanos,monthly_nanos,revision)，默认关闭且零预算，仅本地渠道。channel_model_attempts(id PK,channel_id,account_id,character_id,character_revision,model_id,model_revision,policy_revision,price_revision,input_digest,currency,tokens,nanos,input_tokens,output_tokens,actual_nanos,state,created_at)，reserved/completed/unknown；预留按UTC日/月累加，与普通聊天全局预算双向计入。模型返回超预留用量时上调记录并拒绝生成；成功不退回预留，未知不重试。完成状态必须对应Outbox草稿，非完成状态不得关联草稿；不保存请求正文或真实凭据，保存摘要及版本。恢复停用策略、保留尝试及草稿，reserved转unknown；schema35备份保留。

## v0.8.0-alpha.7 schema37
channel_schedules(id PK,channel_id,title,topic,frequency,clock,offset_minutes,local_date,enabled,next_due_at,expires_at,guard_digest,updated_at,created_at,revision)，单次/每日固定UTC偏移，默认关闭；启用绑定账户、渠道、Mock策略、角色及模型revision，7天有效。channel_schedule_occurrences(job_id,scheduled_at PK组合,recorded_at,status,reason,outbox_id UNIQUE REFERENCES channel_draft_generations)，generated/skipped；生成、记录、推进同事务，确定性UUID5，跳过无草稿。UTC全局每日5次、每任务1次，复用账户Mock次数；最多20项任务含停用，最近50条历史展示，保留历史。恢复关闭并清除授权、保留草稿与历史，schema36迁移备份保留。

## v0.8.0-alpha.8 schema38
channel_redactions(event_id PK REFERENCES inbound_events,redacted_at)；逻辑脱敏清空content/actor_id，保留目标、事件标识及去重、预算记录。仅未被任何Outbox引用且早于UTC保留截止日的收件，最多100条，确认时重算签名候选。channel_audit(id INTEGER PK,channel_id,record_id,action,state,created_at)；事务触发器记录草稿创建/revision、B站投稿状态、渠道/账户revision及脱敏，不含正文或外部标识。渠道revision变化立即关闭关联定时任务并清除授权；恢复保留审计及脱敏标识，原权限停用机制维持。旧备份不修改，逻辑脱敏非物理擦除。

## v0.8.0-alpha.9 schema39
channel_draft_redactions(outbox_id PK REFERENCES outbox,redacted_at)，保留Outbox原状态、引用、ID及历史账本；标题、正文和核实说明清空；B站简介固定200字符占位满足旧CHECK，标签清空，投稿说明替换为脱敏标记，历史审核摘要及文章ID保留。脱敏草稿不可再次修改，数据库触发器保护；关联收件仅在无未脱敏草稿引用时可清理。channel_retention(channel_id PK,days,enabled,expires_at,last_run_day,revision)，默认关闭30天，启用自动至少30天，7天授权，UTC每渠道每日最多100草稿及100收件，单tick一渠道；渠道revision变更及恢复停用。扩展审计覆盖草稿脱敏、保留策略、模型尝试、定时发生结果。不改变旧备份，不保证物理擦除。

## v0.9.0-alpha.1 schema40
character_versions（角色ID、版本号、父版本、仅文本JSON、原因、来源、创建时间），首次修改记录基线；character_growth_proposals（角色、base_revision、style/background patch、原因、审核状态、revision）。审批同事务生效，角色revision变化使其他待审失效，恢复撤权。

## v0.9.0-alpha.2 schema41
memory_metadata(memory_id PK ON DELETE CASCADE,category,valid_from,valid_until,reviewed_at)，日期UTC左闭右开、独立表兼容旧memories，修改增加原记忆revision；life_events(id,cid,kind,title,description,event_date,valid_from,valid_until,source_message_id,status,anchor_seq,created_at,updated_at,owner_id,revision)，同会话可选用户消息来源，默认pending，200条/会话，标题及描述1800字节。结构化资料仅全Mock普通对话检索，外部和旧主动任务均排除。

## v0.9.0-alpha.3 schema42
memory_merges(source_id PK,replacement_id FK SET NULL,cid,source_revision,created_at,reason)，原记录拒绝且不可编辑；memory_shares(target_id PK FK CASCADE,source_id,source_cid,target_cid,source_revision,created_at)，来源标识可在删除后保留用于失效判断；目标记录为带metadata的精确只读副本，30天内及源有效期，源变化后不检索；恢复拒绝共享副本。memory_audit仅记录ID、操作、revision、时间，滚动1000/会话，查询100。

## v0.9.0-alpha.4 schema43
character_states(cid,rid,member_epoch PK,mood,energy,activity,enabled,locked,as_of,expires_at,revision)，最多100历史成员epoch/角色会话；状态明确授权1–24小时，仅全Mock普通对话，恢复撤权。relation_events(id,cid,rid,member_epoch,target,target_epoch,relation_id,base_revision,conversation_revision,role_revision,previous_label/affinity,proposed_label/affinity,reason,status,revision,created_at,reviewed_at)，单次±5，最多200条/会话角色；批准同事务改原关系标签及分数，角色/关系/成员修改时待审失效，恢复同样失效。

## v0.9.0-alpha.5 schema44
companion_policies(cid PK,enabled,allow_greeting,allow_event,quiet_start/end,offset_minutes,cooldown_minutes,issued_at,expires_at,guard_json,revision)，7天Mock私聊授权，120分钟以上冷却，非空安静时段。companion_jobs(job_id PK FK scheduled_jobs,cid FK policy,policy_revision,event_id,event_revision,created_at)，事件可删除保留来源ID供失效判断，单次固定文本、最多500条/会话。确认同事务写任务和关联；普通编辑禁止、删除允许；执行重新检查策略、来源及额度，恢复关闭全部策略及任务。

## v0.9.0-alpha.6 schema45
role_exchanges(run_id PK FK runs,cid FK conversations,request_id,request_json,material_digest,created_at)，会话+请求ID唯一；仅全Mock群聊，精确主题/顺序/资料摘要绑定120秒预览，复用原runs/turns/messages；每轮开始及提交前验证完整范围，普通重试禁止；恢复不续跑。

## v0.9.0-alpha.7 schema46
privacy_audit(id PK,cid FK,action delete/revoke/import,counts_json,created_at)，不存正文或授权，最近100、最多1000/会话。资料治理使用120秒签名预览，确认事务内复验范围及版本；导入记忆/事件新ID待审核，撤权关闭记忆/联网/定时/陪伴/状态/共享及自动朗读，删除选定资料及源共享副本，保留聊天/费用/历史快照/资产/备份。

## v0.9.0-rc.1
沿用schema46，不新增迁移或授权。旧schema39逐级迁移保留schema-v39至45一致备份；恢复保持原授权撤销，旧版回退使用匹配备份及独立目录。

## 模型地址与密钥编辑
PATCH /models/{id} 可选 clear_stored_key，默认 false。仅在已加密模型切换协议、主机、端口或环境变量且明确选择清除时，同一事务清除本机密钥并停用，保留旧备份。普通编辑保留密钥，旧客户端规则不变。可选 new_key 仅在用户提供新密钥时提交，替换后停用，失败整笔回滚，密钥不回显。无数据库迁移，回退前后端即可，清除的密钥需重新配置。验证取消、版本冲突、字段回显、密钥替换和窄屏。

## 2026-12-16 模型连接和编辑

DeepSeek 官方 HTTPS 根地址与 /v1 支持代理 198.18.0.0/16 映射，仍校验原域名证书，不跟随重定向。其他非公网解析返回明确的 DNS 提示。同协议、主机、端口的路径编辑保留加密密钥，跨来源仍需替换或明确移除。启用、模型列表和固定短消息测试由按钮直接触发，保留版本校验、费用提示和删除确认。无迁移，回退同步还原前后端。验证模拟解析、保留密钥和无弹窗操作。

## 2026-12-16 普通文字首次确认

仅记忆关闭时，用户主动发送或失败重试可记住当前浏览器、会话、角色和模型版本范围。群聊预览增加 text_scope（成员及本次发言目标、顺序和上限的稳定摘要），不含消息、密钥和审批令牌。每次仍使用新预览令牌，摘要缺失时逐次确认。浏览器仅保存标识、版本与计划摘要，拒绝不记录，支持撤销，存储不可用时逐次确认。记忆确认、记忆自动、联网、视觉和后台任务保持原授权；无迁移，回退忽略浏览器记录。验证取消、连发、撤销、计划变化与记忆隔离。


## 2026-12-16 会话联网与角色模型切换

PATCH info-policy 新增可选 public_search 布尔值，默认 false。仅新确认的 auto 授权设置 true 后可免逐次确认自然语言检索。沿用 guard 文本列，以 public: 前缀区分，旧授权不扩大，预览令牌仍绑定当前版本。


## 2026-12-16 · 1.0.0-rc.2 源码候选

build-info.json 增加 revision，值为项目 Git 短提交号，构建时存在未提交改动则追加 -dirty。无 Git 信息时为 null。数据库仍为 schema46。


## 2026-12-16 · 角色模型切换与自动记忆

conversation_memory_policies.grant_json 兼容原单个计划对象，新写入为完整计划数组。无需改表，关闭或逐次确认置空。旧版不能匹配新数组，回退时需重新确认。


## 2026-12-16 · 1.0.0-rc.3 聊天体验首批

数据库仍为 schema46。风格及示例沿用 style，属于发给所选模型的角色设定。dialogue 仅为内部普通聊天请求字段。已确认记忆最多 3 条、2048 字节。短追问使用上一条单行、不超过 180 字的用户消息检索。预览及执行仍使用相同授权校验。


## 2026-12-16 · 1.0.0-rc.4 回复节奏

分段仅在前端显示。沿用原始消息正文、运行及轮次标识、单次提交、用量、语音与历史。浏览器偏好键 cyberlife.pace.<会话ID>。未变更数据库或增加调用。


## 2026-12-16 · 联网方式与查询确认

POST /conversations/{cid}/tool-preview 接收 mode 和 text，返回 chat 或实际工具路由、供应商、网络配置版本和模型版本。只在本地计算，不调用外部服务。提交沿用 tool_confirm、tool_revision 和模型版本校验。

## 2026-12-16 · 1.0.0-rc.5 角色按需联网

聊天只保留地球开关，按会话授权 7 天，关闭后停止新查询。普通文字消息沿用角色设定、历史与已授权记忆。天气和明确搜索优先直接查询，闲聊不外查。对本地识别的部分开放问题，官方 DeepSeek Flash 可选择直接回答或调用一次搜索，再结合资料回复。其他模型按本地意图判断。仅当前消息中的公开问题或城市可提交查询，模型不能指定外发文本。查询失败时提示角色说明无法核实。图片不参与联网。保留现有供应商、授权范围和预算保护。 消息提交可携带 lookup_revision，绑定会话联网授权版本。原始消息用于上下文审核和召回，摘要仅加入当轮模型请求。

## 2026-12-16 · 1.0.0-rc.6 预算与联网状态

GET /usage 增加 token_budget_enabled 和 token_budget_revision。PATCH /token-budget 接收 expected_revision、enabled 和 1 至 10 亿整数 daily_limit、monthly_limit，冲突返回 409，成功返回新用量快照。会话模型来源和轮次指标可含 lookup，status 为 completed、failed、skipped 或 declined，可带 kind、source、code。使用现有轮次快照，无数据库迁移。

## 2026-12-16 · 1.0.0-rc.7 预算不足后的重试

预算不足时，可点击聊天提示中的「打开预算设置」。保存后回到原会话，手动重试最近失败的问题。仅当首轮未预留用量、原消息允许联网、原授权仍有效且版本未变时，重试才沿用按需查询。不会自动重发或补查已完成的群聊轮次。继续使用当前记忆授权与原消息，不新增用户消息。

## 2026-12-17 · 1.0.0-rc.8 天气与手动语音

GET /info/status 返回 weather_proxy_issue。系统代理模式按实际路由规则检查地理编码和天气两个域名，只返回问题代码或 null，不返回系统代理地址，不请求外部服务。null 不保证服务可达。

## 2026-12-17 · 1.0.0-rc.9 启动与退出

GET /runtime 新增 update_busy。POST /runtime/stop 接受可选 idle_only，忙碌返回 409。在 rc.9 以前，兼容路径只能在客户端复核可见的排队和执行状态，无法原子检查所有媒体任务。桌面偏好 desktop-ui.txt 兼容旧 5 项，第 6 项为 ask、hide 或 exit。

## 2026-12-17 · 1.0.0-rc.10 DeepSeek Search

PATCH /info/config 可选 search_model，含官方模型 id 与 revision。GET /info/status 返回引用，不返回密钥。数据目录 deepseek-search-model.json 仅存引用。切换供应商或改用环境变量时移除引用。网页阅读仍使用独立环境变量。旧版天气接口保留兼容。

## 2026-12-17 · 1.0.0-rc.11 搜索跟随角色

GET /info/status 增加 follow_role，provider 保留无角色请求所用的系统供应商。PATCH /info/config 接受 provider=auto，复用 info_network.search_provider 的 NULL 状态；系统配置 off 仍禁用。按请求保留模型 ID 和版本引用，共享用量、锁和缓存，不将密钥写入预览、状态或文件。

## 2026-12-17 · 1.0.0-rc.12 官方搜索代理兼容

直连时仅 DeepSeek 官方 /v1/tools/search 和 /v1/tools/fetch 复用聊天的 198.18.0.0/16 代理映射规则。固定解析地址并保留原域名 Host、TLS 校验和禁止重定向。用户链接和其他服务仍要求公网地址。无配置或数据库迁移，可回退至 rc.11。

## 2026-12-18 · 1.0.0-rc.15 公开榜单与联网能力

公开榜单问法按限定整句识别，只搜索原问题中的公开片段。联网能力问句不触发搜索。搜索服务 401/403 对应 INFO_ACCESS_DENIED。摘要不得作为用户粘贴内容、观看经历或已验证的实时排名。无迁移，可回退 rc.14。

## 2026-12-18 · 1.0.0-rc.16 数字生活离线筛选

角色库 → 编辑已有角色 → 数字生活。设置兴趣及排除词，点击「保存并筛选一次」。审核中心 → 数字生活可留存或忽略。独立保存，默认不定时，无真实联网、模型调用或发送。参见[试点和六个开源项目借鉴记录](../design/digital_life.md)。 GET/POST /api/v1/characters/{cid}/digital-life 读写，run=true 手动筛选。GET /api/v1/digital-life/inbox 获取待审，POST 角色路径加 /{key}/{saved|ignored}?revision=N 审核。沿用本地会话与版本校验。数据目录 digital-life-v1.json 版本 1，单文件临时写入后替换，首次使用为空。旧版忽略该文件，回退前停服单独备份并随数据目录恢复。损坏时保留原文件。SQLite schema 46 不变。

## 2026-12-18 · 1.0.0-rc.17 B 站公开视频搜索

编辑已有角色 → 数字生活 → 内容来源 → B 站公开搜索，指定预设主题。保存并联网搜索一次，或另行勾选每日联网并保存。每日任务沿用服务运行时间及暂停逻辑。只外发固定主题查询，联网搜索可能计费，自定义兴趣本机排序。审核中心可复制 BV 链接。检索时间不等于发布时间，不保证实时榜单。 profile.topic 默认为空（离线），线上限科技、电影、摄影、游戏、音乐、旅行。首次没有 digital-life-v2.json 时只读 v1 配置并强制离线，首次成功写入生成 v2。保留 v1，回退前停服备份两个文件，旧版不会读到 v2 新增状态。SQLite schema 46 不变。

## 2026-12-18 · 1.0.0-rc.18 公开消息识别与候选判断

聊天开启当前会话地球开关后，“看看最新科技消息”“看下b站热门信息”走明确公开查询。模型依据本轮资料回答，未启用时提示开关。数字生活 → 让角色挑一挑只处理当前来源下已保存、未判断的待审核候选，最多 5 条一次模型调用。角色可选一条写看法或全不选。审核中心展示结果，不修改审核状态、记忆或聊天。 POST /api/v1/characters/{cid}/digital-life/judge 校验 revision 和 scope（角色版本、绑定模型及其版本）。发送已保存角色名、人格、说话风格和候选序号、标题、截短摘要；不读聊天、长期记忆和兴趣词。外部调用仅由按钮触发，定时筛选维持原行为。Mock 固定首条并标注。意见字段缺省表示未判断、空串表示未选。digital-life-v2.json 增加可选 opinions 及 UTC 日 spending，预留计入全局 Token 和金额预算，未知保留预留，单独于聊天账单。回退前停服备份文件，旧版不能读取新增字段，恢复升级前备份，保留当前文件供恢复新版使用。

## 2026-12-18 · 1.0.0-rc.19 热门问法与角色发现

当前会话开启地球后，「看下b站热门消息」和「看下b站热门信息」均可搜索。B 站网页摘要不等于实时排行。数字生活中先让角色挑选，再在审核中心留存有看法的视频，展开「记入私聊」，预览并保存到选定私聊。也可从角色编辑页相应来源的已留存候选进入。 GET /api/v1/characters/{cid}/digital-life/{key}/memory?revision=N 只返回可选的有效同角色私聊及正文，POST 增加 conversation_id 并在事务内复核。复用已审核私聊记忆的查重、编辑、删除、授权和发送预览。写入检索日期、标题、BV、主题和角色观点，不写入原始摘要。多会话不默认代选，不追溯导入，不把模拟样本当经历。独立副本按会话管理，修改候选不改变已保存记忆。明确追问新发现优先按检索日期选择一条，具体话题按相关性召回。无数据库变更。

## 2026-12-19 · 1.0.0-rc.20 数字生活主动分享

任务中心 → 数字生活 · 主动分享。选择角色私聊、检查时间，再点开启。默认关闭；每个角色限一个启用目标。每天在 08:00–21:59 内指定时间按保存时 UTC 偏移检查，服务关闭或错过时不补发。停止分享会移除计划，保留已发消息和执行记录。 从该角色所有主题中选检索未满 7 天、已留存、有非模拟看法且未分享的最新 B 站视频。无合适内容跳过。每角色 24 小时最多一条，最近 15 分钟有消息、同会话上次分享后无用户回应、会话忙、全局暂停或冷却中跳过。只插入本地私聊，不触发检索或模型请求；后续聊天可能按正常历史发送该消息。 POST /api/v1/digital-life/sharing 接收 id、conversation_id、character_id、clock 和 offset_minutes，服务端构造受管定时文本。复用原计划表、成员加入时间、调度记录、会话刷新及 DELETE /scheduled-jobs/{jid}。计划标题与描述作为固定标识，执行记录标题含 BV 号，用于跨任务去重。SQLite schema 46 不变。回退前先停止所有主动分享任务，避免旧版把描述当成定时正文。

## 2026-12-19 · 1.0.0-rc.21 数字生活与主动陪伴

数字生活配置新增 auto_judge 和 judge_binding，默认关闭且绑定为空。分享请求增加 window_end、preferences（最多 10 个，每个 1–30 字）、allow_pick、remember、smalltalk。任务授权保存 options，列表返回 life_options。旧任务缺省关闭全部新能力。数据库仍为 schema 46。降级前停止新任务并恢复升级前备份，旧版可能拒读带新字段的配置。

## 2026-12-19 · 1.0.0-rc.22 近期兴趣与主动交流

复用 scheduled_occurrences、消息和数字生活候选，不新增字段或迁移。近期兴趣只在选取时计算，不改变角色资料、用户偏好和记忆授权。

## 2026-12-19 · 1.0.0-rc.23 近期私聊与主动关心

分享请求新增可选布尔 contextual，默认 false。沿用任务 options、列表 life_options 和现有消息，数据库结构不变。requested_quiet 表示用户近期希望暂停。

## 2026-12-25 · 1.0.0-rc.27.9 工作模式与桌面入口

cyberlife.appearance 仅保存在当前浏览器配置的本地存储，不参与聊天请求。--desktop-browser 打开常规 Edge，授权仍限当前页面。

## 2026-12-23 · 1.0.0-rc.27.8 分段阅读

info-policy 新增 split_read，默认关闭。Edge 领取时按授权返回 extended，回传上限 40000 字符，普通任务仍限 16000。lookup.sections、extra_calls、tail_chars、split_skip 表示分段数、额外调用、末段字符数和未整合原因。分段时 supplied 表示合计覆盖的原文字符数。

## 2026-12-23 · 1.0.0-rc.27.7 长文读取

Edge result.text 上限 16000 字符。聊天的 lookup.source_cut 表示来源截断，cut_reason 表示入模上限，omitted 表示因正文额外省去的早期消息条数。手工摘录与独立 /info/fetch 接口原上限保留。

## 2026-12-23 · 1.0.0-rc.27.6 Edge 连接检查

扩展后台 probe 查询站点权限，不访问页面。搜索阶段 edge_skipped 标明标准回答未启用 Edge，旧记录不推断。

## 2026-12-23 · 1.0.0-rc.27.5 Edge 辅助阅读

普通消息 edge_read 缺省 false，纳入幂等校验。认证 POST /runs/{rid}/edge-read 的 claim 返回一次性 ticket 和 url，result 提供相同 ticket、url 及 text/truncated 或 error。任务和票据不入库，撤销后拒收，正文走原有 15 分钟预览。

## 2026-12-21 · 1.0.0-rc.27.4 浏览器摘录与搜索匹配

info-policy 增加 share_title，旧策略默认关闭。搜索 attempts 返回 query_kind、matched 和 total。PAGE_UNRELATED 不注入摘要。私聊消息以【浏览器摘录】开头时跳过自动查询，引用作为普通聊天内容保存。

## 2026-12-21 · 1.0.0-rc.27.3 网页读取诊断与补充

info-policy 增加 fallback。POST /info/page-test 接收 url、expected_provider、confirm、expected_revision、可选 search_model，返回 attempts 和 text/source/truncated 或 code。lookup.summary 标识仅有摘要，attempts 中 http、size、ms、chars 和 code 均按实际阶段提供，不保存远端错误正文。

## 2026-12-21 · 1.0.0-rc.27.2 自动阅读与正文预览

info-policy 增加 public_pages，旧授权默认关闭。lookup 返回 received、supplied 和随机 preview，认证 GET /info/page-preview/{key} 返回 text，过期 404，禁止缓存。空正文 PAGE_EMPTY。

## 2026-12-21 · 1.0.0-rc.27.1 网页域名复核与记忆匹配

POST /info/page-dns 复用 InfoFetch 确认字段，返回 mode 为 public 或 verified_fake_ip。PAGE_NONPUBLIC 表示含非公网地址，PAGE_DNS_UNVERIFIED 表示公网复核失败。诊断不调用搜索、阅读或模型，不新增存储。Python 包使用 1.0.0rc27.post1。

## 2026-12-21 · 1.0.0-rc.27 事件跟进和网页阅读

CompanionPreview.kind 支持 followup。事件建议返回 can_remind 和 followup（available、scheduled、sent）。已批准计划完成时沿用 occurred，取消时沿用 rejected。未更改数据库结构。

## 2026-12-21 · 1.0.0-rc.26 记忆、时间与链接阅读

普通私聊发送可选 page_url，与正文中的唯一 HTTPS 地址严格一致，需 lookup_revision，纳入幂等检查。lookup.kind 增加 page，未授权不读取。完成后 run.memory_note 表示本轮提供状态。approval_changed 区分授权材料变化。无迁移。

## 2026-12-21 · 1.0.0-rc.25 自主行为调试

POST /behavior-debug 需要会话认证。local 为当地分钟，idle 为已过去分钟。返回 skipped、message、silence、invalid 或 preview。外部预览绑定场景及模型版本，五分钟内仅最近一次有效，确认后返回 202 和 run_id。无迁移。

## 2026-12-19 · 1.0.0-rc.24 自主表达

AI 私聊任务新增可选布尔 autonomous，默认 false，随授权 JSON 保存，停用只保留模式标记。模型只返回 message 字段，值为 null 或不超过 240 字的非空正文。chose_silence 表示主动沉默，conversation_changed 表示对话已更新。无数据库迁移。
