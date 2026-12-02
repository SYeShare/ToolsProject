# 供应商统一适配 CL-303A

本轮沿用 ModelProfile，不增加独立账号实体；供应商模板只是本地配置默认值，不自动调用供应商。DeepSeek https://api.deepseek.com、LongCat https://api.longcat.chat/openai/v1、TeamoRouter https://api.teamorouter.com/v1，局域网用户手填实际 API Base URL（不含 /keys 或 /chat/completions）。可选 OpenRouter、自定义兼容接口。模型列表显式确认后 GET /models，不发送聊天内容；可选择结果填入配置。列表成功不代表聊天成功；聊天验证走既有私聊发送、预算及授权，不另设绕过预算的测试接口。模型 ID 由用户选择，不硬编码厂商当前套餐。stream_options.include_usage 可关闭，不自动重试失败请求；缺少 usage 保留原估算预留，仍要求合法文本 SSE、finish、[DONE]。

LAN：默认无白名单。仅接受 RFC1918 IPv4 字面地址、显式端口（HTTP/HTTPS）、无凭据、查询、片段、重定向，路径仅安全 ASCII 段。用户在数据根目录 config.toml 的 [gateway] trusted_lan_base_urls 中明确列出完整 Base URL；启动时校验，保存和每次请求均精确匹配。不访问其他内网、回环、链路本地、主机名或非白名单 URL。HTTP 明文风险在配置和外发提示中提示。公网保持 HTTPS 与 DNS 公网校验；DNS 校验后固定已验证 IP，并保留 TLS Host/SNI，不进行二次域名解析；不构成完整网络沙箱。

密钥：继续支持 CYBERLIFE_API_KEY_* 环境变量；新增 Windows 当前用户 DPAPI 加密存储，密文单独表，API 不返回密文或明文；模型只显示密钥来源/是否配置。设置/清除需 revision，修改后版本增加并停用，重新启用和授权才使用。已保存密钥与当前模型 URL 绑定，不允许不清除密钥就改地址或环境变量。DPAPI 不防同 Windows 用户下恶意进程；同机同账号解密，备份包含密文，迁移电脑需重新设置；删除不清除旧备份。密钥不得进入日志、提示、快照或 Git。服务端只在请求前解密，配置版本二次校验。新增 schema v6，v5→v6 事务迁移及备份，保留旧配置。无新增依赖，无真实 API/内网调用。

验证：64项 pytest、79项 Edge、构建通过；真实 Windows DPAPI 仅使用测试字符串，真实供应商/TLS/费用及实际 LAN 未验证。版本0.3.1，输出 dist-v6-providers；用户自行重启后迁移正式库。

v0.5.1：首次保存界面可信LAN名单后，以数据库配置为准，无需重启，不修改TOML。删除目标停用对应模型、增加版本，排队及旧授权失效；仍保留原精确白名单和DNS/重定向边界。解析有效缓存命中量并传给本地估算，实际供应商账单未接入。详见 billing_design.md。

v0.5.2：保留精确接口地址、不自动追加 /v1 或重试；模型列表及固定短消息测试提供HTTP状态/固定原因，不展示供应商原始响应。诊断测试沿用预算/版本及流式解析，独立会话和角色终态归档。模型归档禁止再调用，历史快照保留。CL-602A 外部只读查询不使用模型网关凭据，见 model_diagnostics_design.md。
