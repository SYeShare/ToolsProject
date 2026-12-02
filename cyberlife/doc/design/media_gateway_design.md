# 媒体服务、资源与费用共享架构（v0.7.0 起）

状态：详细设计，2026-12-01，未实现。适用 [语音](voice_design.md) 与 [图片](vision_image_design.md)；以 v0.6.2/schema17 实际实现为基线。所有数值为建议默认值，开发前用测试验证，不当作现行配置。

## 1. 设计原则及源码落点
- 保持 Python/FastAPI、React/TS/Vite、SQLite、WinForms 托盘 + Edge --app；单机环回及现有 session 鉴权，不增加常驻云服务。
- 聊天使用 service.py/gateway.py/providers.py，搜索用 info_tools.py/tool_runtime.py。新媒体业务独立于文本模型、搜索和外部渠道；不得假设 DeepSeek 或任意中转支持音频、视觉或图片生成。
- 新增建议 media.py（生命周期/权限/预算）、assets.py（文件）、media_providers.py（适配契约），后续分 voice.py/images.py；main.py 接口、storage.py 迁移、maintenance.py 备份恢复、config.py 配置、credentials.py 凭据、billing.py 汇总投影；前端 components/MediaSettings.tsx、VoicePlayer.tsx、AttachmentPanel.tsx，pages/LocalChat.tsx 管理请求和取消。
- 复用现有 Problem 错误响应、owner/会话/成员边界、revision CAS、UUID 幂等、持久运行状态、全局暂停、金额预留思想；不把媒体任务伪装成聊天 turn，不重复计聊天 Token。
- 供应商适配器固定能力集合 stt/tts/vision/image_generate（分别声明协议、输入/输出类型、声线、语言、尺寸及计费单位）。禁止由模型输出任意 URL、路径、脚本或任意 HTTP 动作。Mock 优先，真实服务默认关闭。

## 2. 供应商和凭据
建议 media_profiles(id, owner_id, label, adapter, capability, endpoint, model_name, secret_ref, credential_revision, options_json, enabled, revision, created_at, archived_at)。一个 profile 只对应一种能力；不同能力可共享供应商但不自动共享 Key。profile 更新目标或能力时清除旧价格、撤销依赖授权；删除已绑定 profile 拒绝，先解绑；历史使用快照保留。
- Mock 不外发；优先开发明确协议的 OpenAI 兼容音频与图像适配（仅经能力探测/真实用户验证的模型）；官方 API 参考 https://platform.openai.com/docs/ ，型号、价格、兼容性、授权条件在该批实施前复核，不硬编码宣传价格。其他云端或本地适配列入扩展，未实现的能力不展示为可用。
- API Key 仅 OS DPAPI/独立环境变量引用，例如 CYBERLIFE_MEDIA_<PROFILE_ID>_KEY；引用值严格枚举/校验，使用与模型密钥相同的安全机制但独立命名空间，不写日志、导出、前端存储。清除或变更密钥增加 revision。恢复后真实 profile 默认停用，重新确认身份和地址。
- 公网 HTTPS 精确地址白名单、DNS/实际连接一致性及 TLS 校验，拒绝凭据内嵌、重定向、私网及回环。可信本地服务仅在用户明确独立授权且精确 host/port/path 后启用，不能继承聊天 LAN 白名单；禁止访问任意文件、管理端或云元数据；HTTP 明文警告。无已验证局域网/本地适配时仅允许固定 Mock/官方地址。
- 连接测试分本地格式校验和显式真实短请求；后者走同一预算、审批与审计，不发送聊天内容。禁止自动扫描端口或回退到别的供应商。

## 3. 资产与生命周期
媒体文件使用 CYBERLIFE_HOME/assets/{uuid 前两位}/{uuid}.{规范后缀}，临时上传位于同卷 staging。数据库只存受控相对路径和元数据，不存任意用户路径、不信任文件名/Content-Type。asset(id,owner_id,kind,mime,bytes,sha256,relpath,state,created_at,expires_at,source_asset_id,meta_json)；asset_refs(asset_id,ref_kind,ref_id,scope_id) 唯一，ref_kind=message/character/job/draft；按所有者和会话成员授权查找，直接传 UUID 不代表有权访问。音频默认临时录音（转写完成或取消即删除/标记待清理），TTS 缓存与头像、聊天附件区分；重要附件不能因普通缓存清理而消失。
上传流式累计大小、校验签名和实际解码、限制像素/时长/解压量；仅支持明确白名单格式。禁止 SVG/HTML/脚本、可执行内容、压缩包；清理 EXIF/隐私 metadata（图片）。文件写临时、hash 与解码完成、原子 rename，然后事务提交 ready；失败清理，启动扫描孤立 staging/无引用文件，记录但不覆盖已有文件。数据库引用必须与 ready 资产同事务写入；删除先事务标记 pending_delete，异步回收并可幂等恢复。读接口认证、Cache-Control private/no-store、nosniff、正确 MIME、Range 音频播放；不暴露目录列表/绝对路径。浏览器 blob URL 在切换会话/卸载时释放，不向第三方嵌入远程 URL。
默认限制（拟）：录音 60秒/10MiB，TTS 500字符/次与10MiB 响应，图片10MiB/单张/1600万像素，缓存512MiB、7天；总资产 2GiB 可配置，临时资产24小时清理、每日缓存回收。头像/历史附件/备份不按缓存删除；容量不足拒绝新上传，不擅删历史；先展示清理预览，用户确认。并发媒体任务2、排队8（建议范围1–4/1–32），与聊天分开；CPU/磁盘全局限制，排队不占执行连接。网络连接10秒、语音60秒、图片120秒（可配置有上限），整任务有截止时刻。
缓存键 = owner + scope + profile/credential/config revision + model + voice/options + canonical text hash；仅同一已授权范围复用，不跨角色/会话泄漏，命中不发生外部调用；生成旧文件保留历史标识，改音色不篡改旧记录。

## 4. 媒体任务与接口契约（草案）
media_jobs(id, owner_id, capability, profile_id, conversation_id?, character_id?, source_message_id?, client_key, request_hash, snapshot_json, state, error_code, result_asset_id?, created_at, started_at, ended_at, execution_nonce)；UNIQUE(owner_id,client_key)；同 key 不同请求返回409。media_usage(job_id PK,capability,provider_snapshot,unit,quantity_reserved,quantity_actual,currency,price_snapshot_json,estimated_nanos,hold_nanos,status,day_utc,month_utc)。不存原始音频、完整 provider 回包或签名。
状态 queued→running→completed/failed/cancelled/unknown；queued 取消释放预留，running 取消本地终止/忽略迟到结果，若已外发费用可能未知；重启将 running 标为 unknown，不自动重发。提交文件和完成态事务一致，CAS execution_nonce 防止重复/迟到写入；外发前复查权限、profile revision、暂停、预算、资产 hash；提交前再查 owner/目标/任务 token。网络明确未发送可释放；超时、断流、未知结果保守保留费用，不自动重试。用户主动重做必须新 UUID/新确认；不能用重复点击增加收费。
统一前缀 /api/v1：
| 方法与路径 | 请求/返回 |
|---|---|
| GET /media/profiles | 公开配置、能力、是否有凭据、revision |
| POST/PATCH /media/profiles[/{id}] | label/capability/adapter/endpoint/model/options/enabled/expected_revision；201/200 |
| POST/DELETE /media/profiles/{id}/credential | key 或清除 + revision；只返回状态 |
| POST /media/profiles/{id}/test | confirm、revision、client_key；真实调用进入 task |
| POST /assets | multipart 文件 + kind + scope；201 asset_view（id/mime/size/duration/dimensions/state） |
| GET /assets/{id}/content | 授权流式读取（不返回路径） |
| DELETE /assets/{id} | 引用检查；已引用拒绝409，移除引用须通过原功能 |
| POST /media/preview | capability、profile_id、来源ID/正文/参数、client_key；返回可外发实际数据/目标/估算、有效期、approval_token |
| POST /media/jobs | 同预览输入 + approval_token/confirm；202 job_view |
| GET /media/jobs/{id} | 状态/结果引用/错误/费用摘要，非完整响应 |
| POST /media/jobs/{id}/cancel | 幂等取消 |
| GET/PATCH /media/settings | limits、storage、expected_revision；保存立即生效、旧授权失效 |
| GET /media/usage | 按能力/币种/日期、已知费用/未知及预留，分页 |
审批 token 复用短时 HMAC（2分钟单次，含 client_key、精确摘要、资产 hash、目标 URL/model/profile 及版本、角色/会话成员 revision、媒体设置/预算价格 revision）；凭据永不出现在 preview。旧 token、跨会话或改内容拒绝。轮询状态首版即可，若接 SSE 仅增加独立 media 状态事件，不改变 /runs/events 语义。错误：MEDIA_DISABLED(403), CAPABILITY_UNSUPPORTED(400), MEDIA_APPROVAL_REQUIRED(403), ASSET_INVALID(400), ASSET_TOO_LARGE(413), STORAGE_LIMIT(409), REVISION_CONFLICT(409), MEDIA_LIMIT(429), PROVIDER_ERROR(502), RESULT_UNKNOWN(504)。

## 5. 计费、预算、恢复与迁移
每能力独立次数/单位上限，默认真实服务 off、每日真实请求0，启用必须设正次数与有效预留。STT 按毫秒/供应商报告单位，TTS 字符或音频 Token，图片张数/规格或真实报告 Token；仅在能确定最坏预留时启用金额预算；金额采用整数 nanos、分币种，价格快照及未知处理沿用 billing.py 原则。日/月 UTC，按受理事务原子 reserve/settle，Mock 单列不计费；自动媒体调用不能绕过金额上限。图片理解走聊天账本一次结算，媒体账本只记录资产/能力调用计数，不重复计算 Token；语音及生成费用与搜索/文本分别展示，不混加币种，不承诺远端硬上限。未知报告、未知价格、发送后取消/重启明确标 unknown/hold；未配置价格且存在金额预算时阻止。报告可显示各类已知估算与未知数，CSV 不含正文/密钥。
v0.7.0 计划 schema18（最终迁移号按实际源码定）；v0.7.1 复用资产/任务结构，必要时 schema19。迁移前 v17 一致 DB backup；新增媒体文件后数据库单文件备份不足：停机一致备份包含 DB、已引用保留资产、manifest(hash/size/schema)、必要非秘密配置可选，临时音频及缓存不必备份；缺非关键缓存显示可重新生成，不自动付费。每日备份也须 DB+引用资产一致，媒体写入/清理与快照共用维护锁；禁止只复制 WAL。恢复先隔离校验 ZIP/相对路径/无 symlink/大小/哈希/引用完整性/空间，旧 DB+资产整体备份，用同卷 staging 和恢复日志可崩溃回滚，禁止声称两目录 rename 天然原子；启动处理未完成恢复。迁移前旧库备份不改。恢复清除自动媒体授权、停用外部 profile、暂停任务及渠道，unknown 不重发。旧程序只读兼容旧备份，不直接读新库。备份不含明文凭据，DPAPI 同用户限制；用户应知数据目录及备份非默认加密。涉及平台留存删除规则以渠道设计为准。
依赖：首版不强制 FFmpeg/GPU/模型大文件；实际使用解码库需安全审查、版本锁和许可证，若缺必需能力则禁用对应格式；独立运行时不把开发依赖塞进 ZIP。

## 6. 验证计划
自动化：MockTransport 协议边界、错误回包/无权限、错 hash/大小/截断、跨 scope 访问、上传异常清理、并发预算竞争、相同 key 不重复调用、取消迟到/重启、价格变更、缓存隔离、资产缺失、恢复崩溃及 v17 迁移。浏览器：键盘/录音许可、播放控件与页面切换、窄宽与 DPI、无未捕获异常。发布：干净机、无网络、无额外 Python/Node、隔离目录测试。实际语音/图片服务须独立用户验收。

## 7. CL-603A alpha.1 实际实现边界（2026-12-01）

本节为当前实现，前文仍为目标设计。schema18 新增 media_settings、media_profiles、media_jobs、media_usage；media_settings(id=1, daily_stt_limit, daily_tts_limit, revision)，默认10/20、范围0–100，统计 UTC 日所有已受理模拟尝试；profiles 单能力 stt/tts、仅 adapter=mock、新增停用、归档保留记录，最多20活跃配置；jobs 保存 profile label/revision 快照、UUID client_key/请求摘要、状态与固定样本元数据；usage 记录模拟毫秒/字符及 mock/mock_failed/unknown，不关联聊天 Token。当前只使用本地同步有界样本任务，不启用媒体队列、持久资产、真实费用、外部凭据及真实接口。WAV PCM 校验：10MiB/60s、16bit、1/2声道、8–48kHz、RIFF 长度及实际帧数据；固定样本100ms、16000Hz、单声道静音。非用户音频，非真实识别/合成。
实际 API /api/v1：GET/POST /media/profiles（POST id/label/capability/adapter=mock）；PATCH /media/profiles/{id}（label/enabled/expected_revision）；DELETE 同路径（expected_revision）；GET/PATCH /media/settings（PATCH daily_stt_limit/daily_tts_limit/expected_revision）；POST /media/profiles/{id}/test（expected_revision/settings_revision/client_key/confirm，返回200 job）；GET /media/jobs、GET /media/jobs/{id}；全部使用现有本地 session，配置 revision CAS，confirm 拒绝、暂停拒绝、额度为0拒绝，重复 key 相同请求返回原任务、不同请求409。未支持端点、凭据、上传及真实费用字段直接拒绝；对外能力标 real_available=false/persistent_assets=false。真实适配、资产表/目录与一致备份按下一子批次实施。

## 8. alpha.2 / STT 实际契约（2026-12-01）

schema19 新增 stt_settings(id,enabled,daily_calls,daily_seconds,daily_budget_micros,revision) 和 stt_requests(id,owner_id,conversation_id,provider,profile_id,client_key,request_hash,state,day_utc,duration_ms,estimated_micros,created_at,ended_at,error_code)，唯一 owner+client_key，UTC 日索引。真实 STT 单一固定官方 profile=openai-stt，model=gpt-transcribe，独立启动环境 CYBERLIFE_STT_OPENAI_KEY；仅返回 has_key，真实默认 off/额度0。Mock profile 仍按原表管理，录音与诊断共用模拟 STT 次数；真实独立日次数0–100、日秒数0–3600、估算预算0–1000000百万分之一美元，启用必须均为正且 Key 有效。金额为本地估算（75微美元/整秒向上取整），不保证远端价格及金额；失败/未知保留用量，不重试。

新增 API /api/v1：GET/PATCH /media/stt-settings（enabled/daily_calls/daily_seconds/daily_budget_micros/expected_revision）；GET /media/stt-requests（最近100条元数据）；POST /conversations/{cid}/stt-preview（provider=mock|openai、profile_id、client_key、sha256、bytes、duration_ms，返回目标/估算及120秒 HMAC approval_token）；POST /conversations/{cid}/stt-transcribe（Content-Type audio/wav、X-Session-Token、X-Media-Approval，raw body；返回 id/state/text/simulated/replayed）。不增加任意上传路径。仅私聊，服务忙/暂停/无配置/额度不足拒绝；哈希/实际 WAV 时长/大小与确认一致，守卫绑定会话成员角色模型 revision、媒体设置和真实 Key 指纹。执行前事务预留并持久状态，完成前复核守卫，迟到/撤权结果丢弃；同签名重复请求仅返回旧状态，无正文、不重发。服务重启 running→unknown，恢复停用真实 STT 与 Mock profile。错误 MEDIA_DISABLED/MEDIA_LIMIT/MEDIA_APPROVAL_REQUIRED/MEDIA_KEY_MISSING/MEDIA_APPROVAL_REVOKED/ASSET_INVALID 等。

原始录音及转写正文均只在内存中处理，无用户文件落盘、持久资产或新文件备份；单声道 PCM16 标准44字节头，无附加块，8–48kHz、最长60s/5760044字节，单执行限制；本地试听 blob URL 释放。真实外部请求仅发送固定模型与当前录音 WAV，不附历史/角色/记忆/聊天 Key，TLS、禁重定向及代理继承、10s连接/65s总超时、128KiB响应上限。浏览器关闭取消只保证不插入迟到结果，不能撤回已发外部请求。后续真实 TTS/持久音频/通用资产契约必须补齐一致备份及资源权限。

## 9. alpha.3 / 本地 TTS 实际契约（2026-12-02）
schema20新增 tts_settings（enabled、daily_calls、daily_characters、revision）、character_voice（character_id、provider=off/mock/windows、profile_id、voice_id、rate=-5..5、revision）、tts_requests（owner/conversation/message/character、provider/voice/rate快照、characters、client_key唯一、request_hash/guard_hash、state、UTC日期与时间、error_code）、tts_audio（job_id唯一引用、BLOB、bytes、duration_ms、sha256）。试听使用角色范围、无 conversation/message；消息仅已提交角色回复。真实 Windows 默认关闭，次数0–100/字符0–50000，启用为正；Mock 合成和原 TTS 诊断共用原日次数。合成任务独立于 STT/聊天/联网，不产生云端API费用。保存音频每条≤4MiB/60s、逻辑总量64MiB，生成前保守预留4MiB，超过拒绝，不自动删除。文字1–500字符，原文确认、不静默截断；目前不做 Markdown 口语化清洗。既有音频播放不占额度，显式重新生成可保留多个声音快照；删除 BLOB 不删除文字/审计、逻辑容量释放而不保证磁盘缩小或旧备份删除。
新增 API /api/v1：GET/PATCH /media/tts-settings（enabled/daily_calls/daily_characters/expected_revision）、GET /media/tts-voices（本机已安装音色）、GET /media/tts-requests（最近100任务元数据）、GET/PATCH /characters/{rid}/voice（provider/profile_id/voice_id/rate/expected_revision）。GET /characters/{rid}/speech 列表；POST /characters/{rid}/speech/preview（client_key）返回精确文字、音色、语速及120秒批准；POST /characters/{rid}/speech（approval_token）；GET /characters/{rid}/speech/{jid}/audio（鉴权WAV）；DELETE /characters/{rid}/speech/{jid}（confirm=true）；消息模式 query cid/mid，试听不传。会话/角色/配置/源文本摘要绑定、生成前及提交前检查，重复有效 key 返回旧结果、重启令牌失效；音色绑定阻止归档 Mock profile。单操作，STT/TTS 互斥生成，取消/断开不能保证已开始的本地任务不产生历史音频，前端不会自动插入或播放。
真实本地适配 voice_engine.py 通过 Windows PowerShell/System.Speech 固定脚本，文本和音色仅 stdin JSON；25s上限、有效音色实际选择，WAV校验（无网络客户端）。Mock两种短提示音，非真实朗读；没有云端 TTS 或任意URL。音频BLOB和完成状态同一事务；既有 SQLite backup/restore 包含音频，校验容量、格式、长度、hash、时长、job completed，损坏拒绝，v19迁移前备份。恢复停用STT/本地TTS/Mock，保留历史音频，running→unknown。未来统一图片/大文件资产与备份、全局历史/归档资源清理另批实施。

## 10. alpha.4 前台自动朗读契约（2026-12-02）
schema21 在 tts_requests 增加 auto_mode INTEGER 默认0，自动合成=1；部分唯一索引 tts_auto_message(conversation_id,message_id) WHERE auto_mode=1，按 owner/conversation/day UTC 索引统计每会话5次自动尝试。旧任务保持手动标记，原音频不变，v20迁移备份。自动权限仅服务内存，恢复/重启不恢复；继续使用原TTS额度/容量/音频事务、历史删除、备份验证。
API /api/v1/conversations/{cid}：POST /voice-policy/preview（continuous bool，返回一次性preview_id、全部角色音色与语速、10min/5次/每轮3条），POST /voice-policy（preview_id，返回 grant_id、remaining、seconds_left、continuous），GET /voice-policy/{gid} 心跳/复核，DELETE /voice-policy（grant_id）撤销，POST /voice-next（grant_id）单条拉取，返回 idle/exhausted/ready及 seq/clip 元数据。仅本地鉴权；单个活动授权、预览120秒、最长600秒、服务端心跳20秒；角色/模型/成员/音色/额度 revision 变化、暂停、失效均拒绝并撤权。授权起始最大消息seq及新用户消息触发限制；仅成功运行的已提交角色消息，排除 proactive/diagnostic/retry；每轮最多3条，消息 seq 递增。单槽与原STT/TTS执行互斥，不建立后台队列、不自动重试。原TTS guard 及额外自动授权提交前后检查；已完成历史音频保留，撤权后未完成音频不提交。播放器加载既有鉴权WAV端点，前端隐藏/退出停止、16秒连接看门狗，自动播放受阻要求用户点击；前端队列不跨会话。连续模式仅私聊，播放结束给出手动录音入口；仍使用原逐次转写、编辑、手动发送。固定限制，不支持实时通话、云端TTS或持久自动授权。

## 11. alpha.5 音频资源及缓存契约（2026-12-02）
schema22 新增 audio_policy(id,capacity_mib,retention_days,auto_cleanup,revision) 默认64/30/关闭；audio_cleanup_log(id,mode,count,bytes,created_at)；audio_cache_hits(owner_id,client_key,request_hash,job_id,day_utc,created_at) 唯一 owner+client_key。继续使用 tts_audio BLOB，不改变历史音频引用。有效容量=min(配置MiB,64MiB硬上限)，降低容量不立即删除；允许暂时超配置但不超过硬上限，备份仍校验硬上限、长度/时长/hash/完成状态。恢复保留策略值、停用自动清理并递增revision，既有音频/记录保留。
API /api/v1：GET /media/audio?offset=0（50条/页，settings/next_offset；含归档角色/会话标记）、PATCH /media/audio-policy（capacity_mib 4–64,retention_days 0–365,auto_cleanup,expected_revision）、GET /media/audio-usage（UTC日Mock配额与次数、真实STT尝试/时长/估算、Windows TTS次数/字符、分状态自动/手动统计、cache_hits、最近20清理日志）、GET /media/audio/{jid}/wav（本地鉴权、校验BLOB）、DELETE /media/audio/{jid}（confirm=true）、POST /media/audio-cleanup/preview（候选及120秒签名）、POST /media/audio-cleanup（approval_token）。批量对象按UTC日期、已保存保留/容量策略、最旧优先，每批≤200；保护当天音频。手动批量预览签名绑定计划摘要与策略版本，变更拒绝；逐条删除显式确认，归档资源仍可管理。自动清理默认关，空闲每60秒检查，暂停/退出/存储故障/活动语音时跳过定时清理；成功合成前后权限与策略检查，实际音频有效后在同一事务内按容量需求/保留策略清理并保存。保守预留单条4MiB；不能满足时拒绝新合成，不因失败删除历史。删除仅释放逻辑BLOB容量，旧备份及历史任务不改写，不保证实际文件缩小。
TTS 手动 preview 增 cached 字段与绑定 cache_id/policy_revision 的签名；generate 命中返回原clip+cached=true 并原子写 cache hit，重复确认键不重复计数，若缓存删除/变化拒绝而不静默生成。匹配同会话/消息/角色及完整guard_hash；不跨消息复用，试听/自动仍生成。策略变化撤销自动朗读及旧合成审批。STT和TTS计量不混入模型Token或联网费用。短音频资源中心为后续通用资产设计提供接口参考，不代表图片文件资产已实现。
