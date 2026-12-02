# v0.7.1 · CL-604 图片、视觉理解与角色形象

状态：详细设计，未实现。依赖 [v0.7.0 语音](voice_design.md) 的共享 [媒体架构](media_gateway_design.md) 与一致备份。目标是独立角色头像、聊天图像附件、视觉模型理解与按需图片生成；不要求现有文本模型具备视觉能力。初版不做视频/动画、任意 URL 图片抓取、批量自动生成、自动发帖或无限代理循环。

## 1. 分批任务
| ID | 任务 | 完成边界 |
|---|---|---|
| CL-604A | 图片资产、头像、缩略图、剪裁及安全校验 | 本地上传/选择/删除，角色头像跨重启保留 |
| CL-604B | 多模态消息、视觉能力配置与授权 | 支持声明视觉的模型；不支持时阻止图片外发，允许文字降级 |
| CL-604C | 独立图片生成网关、任务及预览 | Mock + 一个明确协议适配；结果可保存、引用、删除 |
| CL-604D | 图片生成/理解体验、角色形象与历史 | 预览、明确发送/设置头像；不自动把内容写记忆 |
| CL-604E | 额度、隐私、安全、缓存/备份、部署及验收 | 全量验证、v0.7.1 候选 |

A→B→C→D→E；C 上线前必须已有预算和资产约束。

## 2. 图片资产与界面
允许 PNG/JPEG/WebP（仅解码器确实支持的格式），最大10MiB/张、1600万像素、最长边4096，最多4张/消息、总20MiB；解码后重新编码以去 EXIF/GPS、隐私元数据；拒绝 SVG、GIF 动画、伪装文件、解压炸弹和格式不匹配。原文件默认不保留；缩略图最长边256，头像显示128/256，裁剪预览仅生成派生资产，不覆盖原图。只在指定会话/角色 scope 使用，存储逻辑见媒体设计；通过上传预览可看将要外发的真实图。浏览器仅走本机鉴权资源；打开大图支持缩放、复制/下载由用户主动触发，不从不可信 URL 取图。
角色编辑：头像上传/从已有本人授权资产选择/恢复默认；头像 revision 更新且旧历史显示策略明确（消息采用显示名和 avatar_asset_id 快照，可在头像变更后保留旧缩略图；无快照使用默认头像，不追溯覆盖）。头像仅 UI，默认不随对话外发。角色形象设置可选外貌描述文本，初版由用户维护，不能自动提取用户照片身份；生成角色图时明确选择参考描述或图片，独立审核与付费。生成结果不会自动设头像。
聊天输入框新增图片按钮、拖拽/粘贴（主动操作），附件卡显示缩略图、大小、移除；发送前显示模型是否支持视觉和实际图片。仅接受当前已选择附件；新会话/取消清理未引用草稿，保留用户文本。文字模式不携带图片。消息历史显示图像、来源（用户上传/AI生成）、视觉处理情况，历史缺资源显示占位。图片生成面板展示 profile、提示词、尺寸、质量、张数、估算、生成进度、取消与失败原因；生成后先预览，明确「保存到本地」「插入消息草稿」「设为头像」，不自动发送。

## 3. 视觉理解接口及聊天改动
建议在 model_profiles 增加 capability_vision=false、vision_protocol=none|chat_completions_image_url、vision limits 与 revision（独立能力声明也可使用关联表，以迁移审查为准）；默认旧模型 false；用户按提供商文档与测试显式启用。不得从模型名猜测。首版只支持已验证的 OpenAI-compatible Chat Completions 多模态消息：content 数组含 text 和 image_url，image_url 使用由服务器从授权资产构造的 data URL（不允许调用方传任意 URL），实际格式/模型支持由供应商核对。参考 https://platform.openai.com/docs/ 。最大上传体积与 base64 扩张、模型上下文限制共同校验，拒绝过大 payload，不自动降级或截断附件。模型返回的链接、识别文字均为不可信数据，不能改变工具、权限或文件操作。
新增 message_assets(message_id,asset_id,position,role, PRIMARY KEY(message_id,position))，role=user_image/generated_image；characters.avatar_asset_id 可空，消息 avatar snapshot 可空；关系到 assets/asset_refs。消息正文仍 TEXT、seq/idempotency 不变。首版仅普通私聊视觉模型，tool_mode 必须 off、无群聊/主动任务视觉输入；不向历史轮自动重发原图，历史只保留原文字（可附“此消息有图片”固定非识别说明），用户要再次发送必须重新明确选图与授权；记忆/提炼不自动读取图片或 OCR。所有模型请求只携带本次选中、已授权资产与可见文字；记忆额外授权仍独立，并显示实际外发材料。兼容旧客户端附件为空。
API：
- PATCH /api/v1/models/{mid} 或独立 /vision-capability：enabled/protocol/max_images/max_bytes/expected_revision；能力测试仅用明确同意的测试图。
- PATCH /api/v1/characters/{id}/avatar：asset_id|null、expected_revision、确认作用域。
- POST /conversations/{cid}/preview 增加 attachment_ids[]（有序）、返回附件 MIME/尺寸/hash/缩略及视觉能力、approval_token/额度估计；签名绑定图片顺序及 hash、文本、模型/角色/成员/价格版本和 client_message_id。
- POST /conversations/{cid}/messages 同 attachment_ids 与确认令牌；重复 key 不同图片409。存消息/引用/预留同事务；服务在外发前再校验文件/hash/授权，取消或失败历史用户消息保留，未完成模型回复不保存。
- GET /conversations/{cid}/messages 返回 attachments[] {asset_id,mime,bytes,width,height,origin,available}；头像可选 avatar_asset_id。既有导出默认只文本和附件元数据，用户显式选导出带附件才打包，校验范围、路径、大小和隐私。
费用：视觉 Token 进入原聊天 usage/billing_entries 一次，预留必须包含供应商有界图像输入成本；没有可靠估算且启用金额预算时拒绝视觉，不编造 token 换算。无报告保留未知。媒体次数仅统计能力，不重复金额；错误 CAPABILITY_UNSUPPORTED/ASSET_INVALID/APPROVAL_REQUIRED。视觉不可用时显示选择其他模型或用户确认移除图片后发送文字；禁止静默丢图或替换模型。

## 4. 图片生成适配与状态
复用 media_profiles capability=image_generate 与 media_jobs，独立于聊天模型。Mock 生成确定的小样例（标记模拟）；首个真实适配为明确的 OpenAI 兼容图片生成协议（例如 /images/generations，实际参数 model/prompt/size/n/quality/response_format 按官方能力声明确认）；支持图像编辑/参考图须有专门能力和授权，默认不支持，不假设所有兼容网关返回同样格式。首版返回内联图片 bytes/base64 且限制解码体积；若仅返回 URL，禁用此适配方式，后续明确固定供应商存储域、安全下载与短期 URL 风险再扩展。绝不任意下载模型给出的地址。ComfyUI 等本地适配可在 C 后独立评估固定工作流、可信本地地址、任务 ID/取消、模型许可证与环境依赖；不自动启动/安装、执行用户 JSON 工作流或开放任意节点。
生成参数：提示词≤2000字符，张数1（扩展至4需预算），尺寸仅适配白名单（例如1024方图）、质量枚举、可选种子仅支持时显示。用户文字提示可从角色设定手动选择，不自动附聊天历史、照片或记忆。POST /media/preview capability=image_generate → 费用及精确提示/参考图 → /media/jobs → 轮询状态 → asset_refs(job)；完成后用户显式操作使用，取消/超时不自动重试，不以远端已生成证明本地可用。生成资产只允许合法格式/体积，记录模型/参数/AI生成标识，提示词按本地隐私设置保存有界快照，账单无正文。生成内容不自动发布，明确 AI 生成身份；禁止以克隆真实人物身份、未经同意的私密照片为设计目标。
建议默认真实关闭，开启后每日5张，独立额度及金额上限；已知单价按数量/质量/尺寸预留，token 型生成用供应商有界估算，不确定不启用自动付费；未知费用/失败与取消沿用媒体账本。头像/用户附件属于保留资产，缓存缩略图可重建；删除引用后回收。v0.7.1 候选 schema19，迁移备份 v18，历史语音资源不受影响。

## 5. 验收与测试计划（未执行）
- [ ] V071-A01 上传/剪裁/更换/移除头像，跨重启与历史显示符合策略。
- [ ] V071-A02 错 MIME/超限/损坏/EXIF/未授权 asset_id 被拒，未引用临时文件回收。
- [ ] V071-B01 视觉能力默认关，旧文本模型发送图片时阻止，明确文字降级。
- [ ] V071-B02 支持视觉模型预览精确附件，授权后正确理解公开测试图片；取消不外发。
- [ ] V071-B03 改图片/排序/模型/权限令牌失效；重发幂等、历史不自动重传；群聊/工具模式拒绝图片。
- [ ] V071-C01 Mock 生成/取消/失败/预览；真实供应商单张测试需用户同意费用。
- [ ] V071-C02 无效回包/未知结果/额度耗尽、价格不明拦截，不自动重试、不重复收费。
- [ ] V071-D01 生成图手动保存、插入草稿、设头像；均不自动发模型/平台。
- [ ] V071-E01 语音与文字、群聊/记忆/搜索及账单回归；资源容量/备份恢复/旧库迁移。
- [ ] V071-E02 Win10 x64 干净机、图片浏览和窄宽布局；无网络仍可看历史及头像。
后端 MockTransport 覆盖多模态数组、授权摘要、隔离、图片验证、取消、限额和迁移；浏览器覆盖拖拽/预览/键盘/切换，真实图像语义及费用仅人工确认。生成 manual_acceptance_v071.md 时继承 v070 及此前未关闭项。

## 6. 实施记录：v0.7.1-alpha.1
schema23 新增 avatar_assets，按角色唯一保存规范化原图及方形缩略图；8位 RGB/RGBA 非交错 PNG，最长边1024、输入5MiB、总逻辑容量32MiB、缩略图最大256。无 Pillow，使用有界 PNG 验证/解压/滤波/重新编码，拒绝动画、损坏、索引色及其他格式，不保留元数据。角色库「头像」选择图、X/Y/边长裁剪预览、保存/恢复默认；角色卡及当前会话展示新头像，已有消息文字头像不回溯。头像仅本地，原图和缩略图需会话鉴权；上传路由严格 image/png、流式大小限制，revision 冲突拒绝；备份检查图片哈希、尺寸及解码。API GET/POST/DELETE /characters/{rid}/avatar（POST query expected_revision,x,y,size,raw PNG；DELETE expected_revision），GET /characters/{rid}/avatar/original|thumbnail。迁移保留schema22备份。通用图片目录、资源引用/历史快照、其他格式、视觉附件与生成仍未实现，不勾选完整CL-604A。 [阶段验收](../testing/manual_acceptance_v071_alpha1.md)。

## 7. 实施记录：v0.7.1-alpha.2
schema24 建立 image_resources/role_avatars/message_avatars，迁移 v23 avatar_assets ID 和绑定，旧表移除；v23一致备份保留。图片资源库位于系统设置，导入本地PNG、原图/缩略图查看、引用数、50条分页、未引用显式删除；角色库头像可选择共享库图或上传专属图并裁剪。共享库图默认居中缩略图，角色专属图仅本角色上传。新提交角色消息事务触发器保存当时头像asset_id；旧无快照消息保留文字头像，历史引用不可删除；角色解除绑定时只回收无历史引用的角色专属资源，共享库图保留。总逻辑容量32MiB，不含语音，暂用BLOB及当前严谨PNG子集。原图和缩略图按asset ID鉴权/hash校验，备份校验尺寸、hash、容量及角色/消息引用范围。API GET/POST /media/images（GET offset/library_only，POST raw PNG），GET /media/images/{aid}/original|thumbnail，DELETE /media/images/{aid}（confirm=true），POST /characters/{rid}/avatar-select（asset_id,expected_revision），既有角色头像API兼容。消息视图新增 avatar_asset_id；图片未进入任何模型请求。当前仍非完整设计A：其他格式/通用大文件目录、视觉附件/生成待开发。[138项实际清单](../testing/manual_acceptance_v071_alpha2.md)。

## 8. 实施记录：v0.7.1-alpha.3
schema25 新增 vision_capabilities 与 message_assets，能力默认关闭，仅当前 Mock 模型可显式启用；真实模型视觉开关拒绝启用。普通单轮私聊从本地PNG库选择最多4张不同图片（单张原有5MiB/1024边、合计原图≤20MiB、库32MiB），可在聊天面板导入并选择/预览/移除；导入保存在本地图片库，移除草稿或取消发送不删除已导入库图。必须有非空文字。模型管理显示能力状态。POST /conversations/{cid}/preview 接收 attachment_ids，返回有序尺寸/hash/bytes、local_only及120秒签名 vision_approval；签名绑定cid/client_message_id/文本/有序图片hash/模型角色及能力版本；发送时复核并在同一事务保存消息/引用/运行。执行前再次校验；仅向本地 Mock 传递附件元数据，明确回复模拟接收、不识别图像内容，不向真实网关传图。普通私聊之外、联网工具、额外记忆、群聊拒绝；无历史图片自动重发，不自动OCR，失败图片任务需重新选图确认而非直接重试。GET/PATCH /models/{mid}/vision-capability（enabled,expected_revision,model_revision）；消息视图含 attachments；图片库历史引用数包含消息附件，引用保护及备份校验，恢复停用视觉能力。原v24迁移备份保留。当前仅完成B的Mock子批次，真实视觉协议/图像计费、JPEG/WebP、拖拽粘贴、大文件资产、C/D/E仍待开发。 [143项实际验收](../testing/manual_acceptance_v071_alpha3.md)。

## 9. 实施记录：v0.7.1-alpha.4
沿用schema25和vision_capabilities表，不新增迁移。显式声明公网HTTPS OpenAI-compatible Chat Completions image_url 协议，默认关，真实启用须confirm=true；不从模型名推断支持，不支持HTTP/局域网IP视觉。单轮普通私聊逐次预览，签名绑定当前文本、key、图顺序/hash、角色/模型/能力revision、地址、价格配置和服务端HMAC密钥指纹；凭据不返回前端。预览校验本地预算；排队、预留前及网关实际发送前复核授权与暂停/取消状态。真实请求仅角色设定、当前文字、服务器读取授权库图构建的PNG data URL，不含旧文字历史、旧图、记忆、联网工具；无自动降级/重试。原文本请求格式不变。4张、合计原图≤20MiB、单张输入及转换输出≤5MiB、最长边1024。真实视觉预留配置的整个上下文Token窗口（本地约束，不保证供应商费用）；任一币种金额硬预算开启即拒绝，金额未知，供应商上报Token按原usage记录结算一次，未报告保留未知，文本价格及历史补算不覆盖视觉费用。实际供应商计价/语义/兼容性待独立人工确认。
浏览器公共imageImport.ts支持常规8位JPEG及静态WebP：先检查容器与尺寸、拒绝动画/超限，再调用浏览器解码、canvas重编码PNG，不保留原始文件或元数据。头像、资源库及聊天均接入；服务端仍只接受规范PNG并校验。聊天支持单图拖入附件区域及消息输入框粘贴图，每次导入先确认，最多4张，导入时阻止发送；移除草稿不删已存库图。现有32MiB短图BLOB限制不变。官方协议参考：https://developers.openai.com/api/docs/guides/images-vision?api-mode=chat 。CL-604B协议子批次已完成，真实费用/兼容性待验证；CL-604A多格式浏览器入口完成、通用大文件目录仍待；D输入体验子批次完成，生成及完整体验待C/D/E。[148项清单](../testing/manual_acceptance_v071_alpha4.md)。

## 10. 实施记录：v0.7.1-alpha.5
CL-604C 首批仅本地确定性Mock几何图（mock-pattern-v1），不是AI语义绘画。独立 image_generation_settings 默认关闭、UTC每日5张（可设0–20，启用须正数）；1次1张256/512方图，提示词1–2000字符。POST /media/image-generation/preview 返回完整提示词、尺寸、模型、次数、120秒签名确认；POST /media/image-generation/jobs 提交原提示词、尺寸和签名，绑定客户端key、配置revision、提示词/参数摘要。同key同摘要幂等，失败/中断仍记一次，无自动重试。GET/PATCH /media/image-generation/settings 与 GET /media/image-generation/jobs 查询配置及最近100条记录。仅记录提示词字符数及摘要，不保存正文；无聊天、角色、记忆、真实外部模型密钥或外发内容。
生成同步有界执行，先写running记录，再验证并保存规范PNG或failed；启动恢复running为unknown。预览持久化但不自动进入库，最多8张且总逻辑8MiB，生成前按尺寸保守检查；GET /media/image-generation/jobs/{jid}/preview 鉴权/hash校验，POST /save 或 /discard（完整路径为jobs/{jid}/save|discard，confirm=true）分别原子入库或释放预览，不退额度。已入库图片仍受原32MiB图片资源限制及引用保护；库图删除后任务保留且不能复活，asset_id FK置空。用户可从头像/聊天附件已有图片选择器手动选择生成图，有Mock来源标识；不自动改头像、不自动发消息。配置变更撤销未提交确认；schema25→26留存迁移备份；备份检查生成预览尺寸/hash及资源引用一致，恢复关闭生成及视觉。真实图片生成/费用及ComfyUI未接入，完整CL-604C仍待。[153项阶段验收](../testing/manual_acceptance_v071_alpha5.md)。

## 11. 实施记录：v0.7.1-alpha.6
CL-604C 真实生成协议子批次。独立 image_generation_live 单配置（默认关闭，5张/UTC日，单张及日/月声明金额默认0），地址只允许公网HTTPS且以 /v1 结尾，模型名由用户声明支持协议。专用服务环境变量 CYBERLIFE_IMAGE_GENERATION_KEY；不复用聊天模型密钥，不保存明文，仅展示可用状态。启用须明确确认配置和价格，正数单张及日/月限额；任一币种全局金额硬预算存在即阻止真实生成，避免独立费用绕开全局约束。金额单位 USD micros，声明预留非供应商实际价格或硬账单上限。独立记录真实请求次数和日/月预留之和，失败或结果未知不退预留。
POST /media/image-generation/preview 与 /jobs 增加 provider=mock|openai_compatible；真实固定单张1024方图、low、PNG，提示词1–2000字符，确认绑定客户端key、提示词、provider、尺寸、模型配置revision、端点、金额及服务内HMAC凭据指纹，120秒。提交前检查额度、共用预览空间及单一running任务，再原子登记running/声明预留。配置/密钥变更及暂停等在真正HTTP前与保存结果前复核；不自动重试或降级；已外发的请求不能承诺取消供应商计费。真实发送仅 model/prompt/n=1/size=1024x1024/quality=low/output_format=png；不发送历史、记忆、参考照片等，不使用已弃用response_format。HTTP严格TLS、公网DNS校验及IP固定（正常生产路径），不跟随重定向、不读取环境代理，120秒总时限，响应≤7MiB，拒绝压缩编码；只接受单条内联b64_json，禁止远端URL下载；解码≤5MiB且通过原有PNG严格检查及尺寸复核。真实提交后失败一律保守unknown并保留预留；未实现独立取消/远程任务状态，重启running→unknown。原Mock仍独立0费用、256/512方图。
GET/PATCH /media/image-generation/live-settings 新增配置；schema27原子扩展任务表，旧Mock ID/预览及引用保持，真实任务增加provider/model/estimated_micros/endpoint。原共用8张/8MiB预览限制及32MiB库限制保持；结果手动保存/丢弃，预览可下载PNG，库、头像及附件选择器按来源显示AI生成图或Mock生成图。备份恢复关闭两类生成及视觉能力；不持久化提示词正文或密钥。当前仅模拟HTTP验证，不承诺任何实际供应商兼容性、生成质量或费用；ComfyUI、独立任务取消、通用大文件、真实供应商联调和候选包仍待。官方协议参考：https://developers.openai.com/api/reference/resources/images/methods/generate 。[158项阶段验收](../testing/manual_acceptance_v071_alpha6.md)。

## 12. 实施记录：v0.7.1-alpha.7
CL-604C 本地ComfyUI固定工作流。独立image_generation_comfy配置默认关闭，地址http://127.0.0.1:8188，独立UTC每日5张（0–20），checkpoint默认空。只允许数字IPv4环回HTTP有效端口、单个ASCII安全.safetensors文件名；不读取用户目录、不下载模型、不启动服务。启用须确认信任本地服务及模型；明确点击检测才GET /object_info/CheckpointLoaderSimple，检查配置模型是否在列表，不生成。固定sd15-basic-v1：CheckpointLoaderSimple、正/空负CLIPTextEncode、EmptyLatentImage、KSampler、VAEDecode、SaveImage，共7节点，512×512、batch1、20步Euler、normal、cfg7，种子由客户端key确定并纳入确认；不支持任意工作流或Wan视频。确认绑定端点、checkpoint、配置revision、工作流、seed、提示词、请求key和尺寸；120秒，三种生成独立日额度但共用单running、8张/8MiB预览、32MiB库。
提交先写running，再POST /prompt，校验UUID prompt_id，GET /history/{prompt_id}每2秒等待，阶段submitting/waiting/downloading；最多180秒，单HTTP请求10秒，禁止重定向、代理及压缩编码。仅接受成功历史中固定输出7的单张、匹配cyberlife_<任务UUID>_<序号>_.png、空subfolder、output类型；GET /view读取≤5MiB PNG，严格校验512方图并规范化，才存本地预览。只传提示词及固定工作流，不传聊天或密钥。停止等待接口仅将本地任务标unknown/LOCAL_CANCELLED，后续网络返回不得写入，不调用 /interrupt、/queue 或清除历史；正在等待的HTTP退出前仍占本地运行槽。远端可能继续运行及保存自身PNG和元数据，已用次数不退。超时COMFY_TIMEOUT、异常unknown，禁止自动重试；配置变更、暂停/停止在网络前后复核。重启running转unknown。任务记录增加remote_prompt_id及phase；不持久化提示词原文（ComfyUI自身历史及PNG可能保存）。预览、PNG下载、明确入库、头像/附件复用同既有流程，来源标注ComfyUI。schema28迁移保留v27，恢复关闭三类生成及视觉能力。实际GPU与checkpoint兼容仍未验证。官方路由参考：https://docs.comfy.org/development/comfyui-server/comms_routes 。[163项阶段验收](../testing/manual_acceptance_v071_alpha7.md)。

## 13. 实施记录：v0.7.1-alpha.8
CL-604D/E 图片治理子批次。schema29新增image_policy及image_cleanup_log；默认32MiB、保留0天，可设4–32MiB、0–365天，策略CAS。原32MiB物理逻辑硬上限不变；降低设置不删除既有图，原图/历史仍可读，新增导入、头像上传、生成图入库遵守策略，容量不足时原生成预览不丢失。已绑定库图仍可复用。生成待保存预览独立8张/8MiB，界面显示库图/未引用/待保存的数量及逻辑字节。GET /media/images 增加reference=all|unused|referenced、source=all|role|imported|mock|openai_compatible|comfyui，组合筛选后50条偏移分页；并发变更不保证稳定快照。GET/PATCH /media/image-policy 查询和保存策略及最近20条清理审计；仅手动批量清理，GET不产生副作用。POST /media/image-cleanup/preview 传JSON空对象，生成UTC当天之外、无角色头像/历史头像/消息附件引用的旧图计划，最多200个最旧候选；超过保留期（严格早于UTC今日减保留天数）或容量超限时纳入，返回ID/hash/字节/原因/剩余容量/是否达标、120秒签名。POST /media/image-cleanup 显式confirm=true，事务内复算签名计划、校验引用及hash/字节后原子删除和记录审计；策略或对象变化拒绝。生成运行中、ComfyUI等待未退出、暂停/退出/存储故障时拒绝批量清理。单张主动删除仍允许当天未引用图，新增单张审计；不影响历史引用或任务额度。清理仅释放逻辑容量，不承诺SQLite立即缩小；不删除旧备份或ComfyUI自身文件。备份校验仍按32MiB硬上限，保留低于已有占用的策略及审计，恢复暂停且关闭生成/视觉等原有能力。通用大文件目录与真正文件原子备份仍未实现，本批不标记完整CL-604A/E通过，也不发布候选。[167项阶段验收](../testing/manual_acceptance_v071_alpha8.md)。

## 14. 实施记录：v0.7.1-alpha.9
CL-604A/E 通用文件资产基础：schema30增加file_assets索引，单文件1字节–32MiB、总物理256MiB及1024个对象（包括遗留临时/未索引对象），现有图片、语音仍为原BLOB，不迁移。CYBERLIFE_HOME/file-assets/UUID.bin为不可变文件；显示原名仅元数据，不作为文件路径；拒绝分隔符、控制字符等非法文件名，拒绝符号链接/Windows重解析点及未知目录项。POST /media/files?name=...需本地会话token、application/octet-stream、单上传，30秒/32MiB有界缓冲，明确确认才导入；写同目录独占.tmp、flush/fsync、校验字节/hash、发布文件后提交数据库。失败可能保留未索引对象，但不自动删除。GET /media/files 返回索引、物理与未索引容量；GET /media/files/{id}鉴权、校验SHA-256，以附件/octet-stream下载。内容不解析、不执行、不上传给模型；不支持跨业务引用、文件删除或真正流式读写。
备份保留原--backup-db/--restore-db入口：无登记文件仍为SQLite一致快照，有登记文件则为ZIP（无压缩、manifest.json、cyberlife.sqlite3、files/UUID.bin），数据库大小上限512MiB，文件总量256MiB；清单包含数据库SHA-256及每个文件的ID/字节/hash，与快照索引一致。创建包先校验原文件与数据库，再复核实际包，原子发布；启动校验文件完整性，有登记文件日备份daily-v30-UTC日期.zip。ZIP恢复拒绝裸SQLite带文件索引、重复/额外/缺失成员、hash不符、超限及任意解压路径；显式逐成员写入临时目录，无extractall。恢复保留原库备份，检查UUID冲突及新旧物理容量；所有新文件先发布，再原子替换数据库，旧文件不删除，失败可能遗留未索引对象。恢复保持暂停及既有授权撤销。当前库若损坏导致无法生成恢复前备份，恢复会拒绝，需后续单独安全修复流程。备份不含未索引对象、配置或密钥；迁移原始v29备份不含新增文件。文件清理及引用生命周期、磁盘余量/更大规模和候选包仍待。[171项阶段验收](../testing/manual_acceptance_v071_alpha9.md)。

## 15. alpha.10 文件治理实施设计
保持schema30，避免同schema备份失效。显式单文件删除绑定ID及SHA-256、事务先移除索引再删除文件，失败保留未索引对象并返回明确状态；不存在或损坏的已登记文件拒绝操作。未索引对象仅手动预览及签名确认，24小时保护、最多200个、仅规范UUID.bin/tmp普通文件、重新核对索引及hash/大小/mtime，不自动清理旧备份。上传期间禁止删除/清理；恢复暂停规则不变。磁盘余量检查使用实际目标目录所在卷，保守估算快照、ZIP验证及恢复临时空间，留16MiB余量，不保证免于并发磁盘写入；错误不覆盖当前库。旧文件仍可由完整ZIP恢复。尚无跨业务文件引用、持久清理审计和大规模流式传输；当前不改变原媒体引用机制。

alpha.10 实际实现：DELETE /media/files/{id} 需confirm=true及expected_sha256，暂停/上传中拒绝；先校验文件并删除索引，随后再次校验及unlink，返回file_removed/released_bytes，失败保留未索引对象。POST /media/files/orphans/preview 与 /cleanup，签名绑定规范UUID对象名称、字节、hash及mtime_ns，120秒有效；按最后修改超过24小时选最多200个最旧未索引对象，保护登记文件。执行重算计划、逐个复核并删除，返回实际count/bytes/failed，非全批原子操作。目录拒绝链接/重解析点/非规范名称，普通文件要求单硬链接；下载有界读取。磁盘空间检查：导入实际对象目录卷、SQLite快照目标卷、ZIP生成（3倍库大小+2倍登记文件大小+2MiB）、ZIP提取与恢复（3倍源备份大小，恢复前备份另行预检），各保留16MiB余量；提取文件及ZIP发布前flush/fsync。检查不是持续预留，不能保证并发写盘下必然成功。schema30不变，原alpha.9 ZIP与SQLite格式保持；没有文件引用生命周期或持久审计，不迁出已有短图/音频BLOB。当前仍为开发阶段；候选部署下一批集中完成。[174项阶段验收](../testing/manual_acceptance_v071_alpha10.md)。

## 16. v0.7.1-rc.1 候选冻结

保持alpha.10的有界功能与schema30。源代码199后端/295浏览器及独立包实际Mock图片、视觉附件、文件与完整ZIP恢复验证通过；真实供应商、GPU/模型、账单、干净机及耐久仍待。详见[176项候选验收](../testing/manual_acceptance_v071.md)。
