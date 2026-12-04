# v0.9.0 · 深度个性化陪伴与角色成长

状态：详细设计，未实现。基线 [memory_design.md](memory_design.md)、[social_design.md](social_design.md)、[scheduler_design.md](scheduler_design.md) 与 v0.6.1 主动记忆/关系授权。目标不是宣称 AI 具有真实情绪，而是在用户可见可控的虚构角色状态下，形成长期一致的人格、关系、生活事件和角色互动。保持所有权限、预算及可退出控制独立于角色设定；不以使用频次、付费、情感压力作为成长目标，不推断用户真实精神状态或身份。

## 1. 分批功能
| ID | 任务 | 验收边界 |
|---|---|---|
| CL-901A | 角色档案版本、人格成长建议、预览/回滚 | 角色核心人格不会被模型静默改写 |
| CL-901B | 结构化生活事件与长期记忆治理 | 事件/偏好/事实可检索、审核、更正、撤销 |
| CL-901C | 可控角色状态及关系演进 | 虚构情绪、关系事件均可解释及编辑 |
| CL-901D | 主动陪伴策略与任务推荐 | 用户同意、安静时段、频率、冷却、有限预算 |
| CL-901E | 多角色互动及个性化上下文 | 私聊隔离、群聊成员边界、有限轮次 |
| CL-901F | 数据治理、审计、导出/删除、回归及发布 | 迁移、权限、长期运行与验收 |

A/B 先完成本地数据与审核，C/D 再使用；E 最后扩展群聊，F 完整闭环。语音/图片/真实渠道仍独立授权；不得由角色状态自动开启媒体/工具/渠道。

## 2. 人格档案及成长
现有 characters 的 persona/style/background/boundaries 是核心；新增 character_versions(id,character_id,version_no,parent_id,snapshot_json,reason,source_kind,created_at,approved_at)，当前角色 revision 继续 CAS；首次修改时懒创建旧快照或迁移初始化，历史不虚构。character_growth_proposals(id,character_id,conversation_id?,source_ids_json,proposed_patch_json,base_revision,status,created_at,reviewed_at,reason)；状态 pending/approved/rejected/stale，禁止覆盖核心安全边界、模型配置、权限、预算、凭据、账号、工具。可建议 style、虚构兴趣、背景细节；persona/boundaries 修改只能用户手工编辑并确认。用户预览差异、来源、适用范围，批准后同事务保存版本/角色 revision，使旧上下文授权失效；回滚创建新版本，不删除审计、不回滚其他会话数据。默认不自动提炼或应用。AI 草稿复用既有 draft_jobs 思想和模型预算，固定结构化 JSON schema，拒绝未知字段、过长/重复建议；模型无法变更权限。拟每角色最多100历史版本、待审50条；达到上限提示用户管理而非无声丢失。历史快照禁止保存密钥或完整上下文。

## 3. 事件与记忆数据
在既有 memories 基础增加可选结构化元数据：category preference/fact/event/plan/character_lore，origin user/assistant_proposal/manual_import，confidence 未知/用户确认而非模型伪精度，valid_from/valid_until、source_message_id/source_event_id、reviewed_at、revision、supersedes_id。原记录保持已批准/待审核语义，迁移只补默认，不把旧文本自动分类为事实。life_events(id,owner_id,conversation_id,character_id?,kind,title,description,event_date?,timezone?,status,source_refs_json,revision,created_at,updated_at)，默认只属当前会话，类型 用户计划/已发生事件/虚构角色事件/纪念日；用户确认才成为有效记忆。时间未知显式 unknown，不猜测。事件可用于提醒建议，但不自动创建任务；提醒需要原任务授权。更正/撤销后检索失效，历史快照/聊天源和备份不自动消除，删除页面明确区别。
检索 pipeline：scope 过滤（owner/cid/角色/成员可见起点）→只 approved 且有效期→本地关键词与现有 TF-IDF→可选本地语义 rerank（默认关闭、单独依赖及许可证评估）→去重、相关性、近因/重要性有界排序→最多3条/2048 UTF-8 bytes；不足不硬凑。用户可调低，不允许跨会话共享默认。首版可增加用户手动「共享资料」作为独立复制并授权到指定会话，记录来源/目的/有效期，不全局共享，不让群成员读其他私聊；新群成员仅当前加入后的可见记录。外部 Embedding 不在 P0，若未来引入需精确外发授权、成本、删除与索引更新。编辑/删除/成员变更立即更新检索缓存，不使旧 token 继续使用旧数据。提炼默认手动选源，复用记忆草稿与去重；近似重复显示候选合并，用户确认后建立 supersedes 链，不自动覆写冲突事实。
API 拟 GET/POST/PATCH/DELETE /conversations/{cid}/life-events[/{id}]，GET /.../memory-suggestions，POST /.../memories/merge-preview / merge，源/目标 revision 与内容摘要校验。旧 /memories 兼容，删除/纠错预览列出源、衍生事件、历史快照、外部已发内容及备份影响。查询分页按游标，全文搜索不返回不可见资料。

## 4. 虚构角色状态、关系与日记
character_states(conversation_id,character_id,member_epoch, mood_label,energy_level,activity_label,as_of,expires_at,revision)；mood 可选中性/开心/安静/忙碌等用户设定标签，energy 0–100 仅虚构设定；不推断用户情绪、不宣称角色有感受或意识。默认无状态，用户手动编辑、清空、锁定；变化来源明确 manual / approved proposal / deterministic rule。状态只控制语气/场景提示，不改变权限、模型、预算、是否必须回复。默认24h过期回中性，不持久化无限增长；可配置不自动变化。状态与会话/当前 member_epoch 绑定，不跨群继承。关系沿用有方向的 relations，新增 relation_events(id,cid,character_id,target_id,previous_value,proposed_value,reason,source_id,status,base_revision,created_at,reviewed_at)；模型可建议关系标签和虚构亲密度变化，用户批准才变更，单次调整默认±5/0–100；不按聊天次数、金额或持续在线自动增加。禁止将关系分数当作限制用户离开、付费门槛或对真实关系评分。既有日记支持用户选生活事件/已提交消息作为来源的待审核草稿，明示虚构创作/AI辅助，不自动写用户真实事实、不外发。
API GET/PATCH /conversations/{cid}/social/{rid}/state；GET/POST /.../growth-proposals、review；GET/POST /.../relation-events、review；均检查角色/目标当前成员、来源可见性、revision/授权与作用域。状态、关系、记忆加入 prompt 必须沿用当前上下文预览及具体资料摘要、7天有效授权；默认额外资料关闭，任何变更使旧授权失效。工具模式仍只允许独立公开问题，不附个人资料。

## 5. 主动陪伴和角色间互动
延续 scheduler.py：全局暂停、固定/随机时间窗、未交流条件、冷却、每日次数、有限轮次、独立预算、离线不补发。新增用户可选 companion_policies(id,cid,revision,enabled,allowed_event_types,quiet_window,timezone,frequency,context_permissions,expires_at)；默认停用，用户明确选择事件提醒/角色日记提示/轻量问候，预览主题、目标、精确资料、费用；建议默认每会话每日最多1次，全局3次，安静22–08，冷却≥120分钟，授权7天。若使用 IANA 时区，实施前锁定 tzdata 及 Windows 依赖，处理 DST 重复/缺失时刻一次或跳过；现有固定UTC偏移任务继续兼容，不自动转时区。规则引擎只产生候选任务或原调度运行，不创建无限子任务。授权绑定角色、模型、成员、资料及策略版本；撤销/暂停/归档/窗口外/超额/忙碌跳过，恢复不补发。事件提醒优先固定本地文本；需要 AI 只用用户已确认的主题及精确相关资料，最多私聊1轮/群聊2–3轮，输出≤512 token；不自动调用联网、媒体或渠道，外部草稿需另外渠道批准。默认无后台自动语音。
群聊可选用户发起「角色交流」：选择话题、角色名单、有限轮数（默认3、最大10沿用原限制）、模型目标与上下文，明确确认；不把某角色私聊记忆/用户关系带进群聊，按历史可见起点取群内资料；同一会话最多一运行，角色输出中的 @、命令、链接不能自行创建新任务。支持暂停/停止及继续（新的显式授权而非无限自动循环），离群/模型变更使计划失效。语气状态是虚构资料，不决定谁可见内容。人物之间可形成群内有向关系，用户审批，避免角色间自动升级关系或挤压用户控制。

## 6. 界面与审计
角色详情增加「人格版本」「成长建议」「声音/形象（复用）」。关系与日记页增加「状态」「关系事件」「生活事件」；时间线来源、作用域、审核状态、修改差异、撤销与删除。任务中心增加「陪伴策略」开关、安静时段/冷却/次数和明确授权预览；聊天详情显示本轮实际引用的状态/事件/记忆快照及来源，支持关闭个性化继续普通对话。顶部状态显示 AI生成/虚构设定标识，绝不显示“AI真实情绪”或因离开惩罚用户；可一键暂停主动任务、停止声音、撤销外发。输入字段有界（标题100、事件/建议2000字符等），列表分页，键盘可操作，错误不清空草稿。
个人数据最小化，本地单用户；导出可选角色设定、记忆、事件、关系及媒体，排除凭据、平台受限资料和内部授权 token；导入预览、冲突/版本/引用验证、只导入明确范围、默认关闭自动任务与外发。删除不声称擦除已送外部 API 或旧备份，提供清理计划、明确确认及平台删除例外。审计只存操作/来源 ID/摘要、版本/状态，不记重复敏感正文。拟 schema21，迁移备份实际 v20（若中间版本迁移号调整则按实际）；旧记忆/关系/日记原样保留，不自动启用个性化。恢复撤销主动/自动上下文/媒体/渠道授权，历史保持。

## 7. 验收与测试计划（未执行）
- [ ] V090-A01 人格编辑、版本历史、差异、审批与回滚，旧模型/权限不被改写。
- [ ] V090-A02 AI建议未知字段/恶意指令/版本冲突拒绝，不自动生效。
- [ ] V090-B01 创建/提炼生活事件、审核、更正、合并与到期，未审核不检索。
- [ ] V090-B02 两个私聊及新群成员隔离，删除立即从检索失效；显式共享副本范围可查。
- [ ] V090-C01 虚构状态标签、过期/锁定/重置、关系变化预览，默认不自动增长。
- [ ] V090-C02 对话显示实际使用资料，关闭或撤销后不附加；工具模式不带私人资料。
- [ ] V090-D01 事件建议不自动建任务，授权后固定/AI陪伴按次数、安静、冷却、预算执行。
- [ ] V090-D02 暂停/过期/撤权/重启/休眠和时钟跳变不补发、不越权。
- [ ] V090-E01 多角色话题有限轮次、停止、成员变更及群内记忆隔离；无无限循环。
- [ ] V090-F01 导出/导入、删除预览、恢复前备份及撤销授权；原历史/资产保留。
- [ ] V090-F02 语音/图片/搜索/渠道审核及费用回归；Win10 独立候选部署。
自动化重点是权限变更、并发、确定性检索、结构化输出拒绝、预算、计划失效、时间边界、迁移；人工重点是人格一致性、中文上下文质量与自主感受，不将主观语义效果标为自动化保证。新增 manual_acceptance_v090.md 时继承历史遗留。

## alpha.1 实施范围（CL-901A）
schema40，原角色手工文本修改前懒记录baseline及新版本，最多100版，不虚构迁移前历史。版本只含name/persona/style/background/boundaries；模型、启用、头像/音色、凭据、权限不入快照。用户手工拟定style/background建议，待审核50项，基于角色revision，重复拒绝；审批和版本写入同事务，其他待审建议自动stale，回滚新版本而非覆盖历史。角色归档/修改使待审失效。暂不调用模型自动提炼，后续单独验证。角色库显示当前及历史差异、明确批准/拒绝/回滚，不自动改动角色。
