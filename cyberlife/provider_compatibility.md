# 供应商兼容候选（后续独立阶段）

用户已选择 DeepSeek 官方、LongCat、局域网模型网关、TeamoRouter，先完成 CL-301，之后统一适配。不保存实际内网地址、管理页凭据或密钥。以下为公开文档地址及 OpenAI Chat Completions 基础地址，非实际联调结论。

| 优先 | 供应商 | Base URL | 文档 |
|---|---|---|---|
| P0 | DeepSeek | https://api.deepseek.com | https://api-docs.deepseek.com/ |
| P0 | LongCat | https://api.longcat.chat/openai/v1 | https://longcat.chat/platform/docs/api/chat.html |
| P0 | 用户局域网网关 | 用户配置，待核对 API 路径 | 管理页不是 API；不访问实际服务 |
| P1 | TeamoRouter | https://api.teamorouter.com/v1 | https://teamorouter.com/docs/api-integration |
| P2 | OpenRouter | https://openrouter.ai/api/v1 | https://openrouter.ai/docs/ |
| P2 | 硅基流动、百炼、智谱、Ollama | 待评估 | 候选，不宣称兼容 |

统一 ProviderProfile / ModelProfile，按配置模板填写 endpoint、模型ID、密钥引用、能力、超时、输出限制及用量口径；适配 chat/completions、models 可选、SSE delta/finish/[DONE]/usage 差异；真实接口逐供应商最小文本验证，失败保留原适配。私网 HTTP 当前明确禁止，后续只允许用户主动配置确切可信主机/端口/路径、单独确认明文风险、禁止重定向、限制 DNS/连接目标，不放开通用内网访问。供应商切换不得自动转发数据或绕过授权。费用按供应商独立价格及币种，不能假定免费额度长期有效。记忆模块与供应商无关；未来语义检索、提炼采用可选适配器，默认本地。

CL-303A 已实现上述四类配置及 OpenRouter、自定义模板，现有 ModelProfile 加流式用量开关、DPAPI 密钥与局域网精确地址白名单，见 provider_gateway_design.md。DeepSeek 文档 https://api-docs.deepseek.com/zh-cn/api/list-models/ 与 https://api-docs.deepseek.com/zh-cn/api/create-chat-completion/，LongCat https://longcat.chat/platform/docs/api/chat.html 与 https://longcat.chat/platform/docs/zh/api/models.html，TeamoRouter https://teamorouter.com/docs/api-integration 于本轮公开核对，未进行真实 API 调用。模型列表动态选择，不假定套餐可用；实际接口验收 CL-303B。

CL-303B 人工验收记录（用户报告）：DeepSeek 聊天已有返回数据。具体模型、流式用量及异常未核对；其余供应商待人工验证，不视为全量兼容验收。
