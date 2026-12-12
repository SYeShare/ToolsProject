# CyberLife 文档索引

当前开发入口为[优化核对清单](development/optimization_review_v100.md)。

项目入口：[README](../README.md)；开发约定：[AGENTS](../AGENTS.md)。
文档按职责归档，历史设计与验证记录保留原内容。文档正文中的文件名可通过此索引查找。

## 系统与功能设计

- [详细设计.md](design/详细设计.md)
- [data_contract.md](design/data_contract.md)
- [ui_design.md](design/ui_design.md)
- [frontend_design.md](design/frontend_design.md)
- [billing_design.md](design/billing_design.md)
- [channel_design.md](design/channel_design.md)
- [context_design.md](design/context_design.md)
- [desktop_design.md](design/desktop_design.md)
- [draft_generation_design.md](design/draft_generation_design.md)
- [group_chat_design.md](design/group_chat_design.md)
- [group_gateway_design.md](design/group_gateway_design.md)
- [memory_design.md](design/memory_design.md)
- [model_diagnostics_design.md](design/model_diagnostics_design.md)
- [model_gateway_design.md](design/model_gateway_design.md)
- [provider_gateway_design.md](design/provider_gateway_design.md)
- [runtime_design.md](design/runtime_design.md)
- [scheduler_design.md](design/scheduler_design.md)
- [social_design.md](design/social_design.md)
- [tool_gateway_design.md](design/tool_gateway_design.md)

## v0.7.0 至 v1.0.0 详细设计（CL-603A/B/C/D/E/F 本地语音与媒体资源已实施）

- [media_gateway_design.md](design/media_gateway_design.md)：媒体共享网关、资源、权限、预算和一致备份
- [voice_design.md](design/voice_design.md)：v0.7.0 语音交互（CL-603A–G）
- [vision_image_design.md](design/vision_image_design.md)：v0.7.1 图片及视觉（CL-604A–E）
- [channel_integration_v080.md](design/channel_integration_v080.md)：v0.8.0 真实渠道（CL-801A–F）
- [personalization_v090.md](design/personalization_v090.md)：v0.9.0 深度个性化（CL-901A–F）
- [stable_release_v100.md](design/stable_release_v100.md)：v1.0.0 稳定发布（CL-1001A–G）

## 开发计划与技术决策

- [roadmap_v070_v100.md](development/roadmap_v070_v100.md)：后续总路线、逐批任务、回归映射和门槛
- [scope_convergence_v100.md](development/scope_convergence_v100.md)：当前开发收敛决策、四类模块取舍及v1.1体验候选
- [security_baseline_v100.md](development/security_baseline_v100.md)：CL-1001C基础核对、已知依赖风险及实际升级复验
- [manual_quickcheck_v100.md](testing/manual_quickcheck_v100.md)：v1.0.0-rc.1精简人工验证（14核心/4可选，当前待验）
- [manual_acceptance_v100.md](testing/manual_acceptance_v100.md)：v1.0.0-rc.1集中验收及245项历史详细补测
- [task.md](development/task.md)
- [decision_log.md](development/decision_log.md)
- [provider_compatibility.md](development/provider_compatibility.md)

## 部署与发布

- [deployment.md](deployment/deployment.md)
- [release_design.md](deployment/release_design.md)

## 测试与人工验收

- [acceptance_index.md](testing/acceptance_index.md)：版本人工验收总索引、历史记录及增量规则
- [manual_acceptance_v090.md](testing/manual_acceptance_v090.md)：当前245项候选验收
- [manual_acceptance_v090_alpha7.md](testing/manual_acceptance_v090_alpha7.md)：历史241项开发追踪
- [manual_acceptance_v090_alpha6.md](testing/manual_acceptance_v090_alpha6.md)：历史237项开发追踪
- [manual_acceptance_v090_alpha5.md](testing/manual_acceptance_v090_alpha5.md)：历史233项开发追踪
- [manual_acceptance_v090_alpha4.md](testing/manual_acceptance_v090_alpha4.md)：历史229项开发追踪
- [manual_acceptance_v090_alpha3.md](testing/manual_acceptance_v090_alpha3.md)：历史225项开发追踪
- [manual_acceptance_v090_alpha2.md](testing/manual_acceptance_v090_alpha2.md)：历史221项开发追踪
- [manual_acceptance_v090_alpha1.md](testing/manual_acceptance_v090_alpha1.md)：历史217项开发追踪
- [manual_acceptance_v080.md](testing/manual_acceptance_v080.md)：历史214项候选验收
- [manual_acceptance_v080_alpha9.md](testing/manual_acceptance_v080_alpha9.md)：历史212项开发追踪
- [manual_acceptance_v080_alpha8.md](testing/manual_acceptance_v080_alpha8.md)：历史208项开发追踪
- [manual_acceptance_v080_alpha7.md](testing/manual_acceptance_v080_alpha7.md)：历史204项开发追踪
- [manual_acceptance_v080_alpha6.md](testing/manual_acceptance_v080_alpha6.md)：历史200项开发追踪
- [manual_acceptance_v080_alpha5.md](testing/manual_acceptance_v080_alpha5.md)：历史196项开发追踪
- [manual_acceptance_v080_alpha4.md](testing/manual_acceptance_v080_alpha4.md)：历史192项开发追踪
- [manual_acceptance_v080_alpha3.md](testing/manual_acceptance_v080_alpha3.md)：历史188项开发追踪
- [manual_acceptance_v080_alpha2.md](testing/manual_acceptance_v080_alpha2.md)：历史184项开发追踪
- [manual_acceptance_v080_alpha1.md](testing/manual_acceptance_v080_alpha1.md)：历史180项开发追踪
- [manual_acceptance_v071.md](testing/manual_acceptance_v071.md)：历史176项候选验收
- [manual_acceptance_v071_alpha10.md](testing/manual_acceptance_v071_alpha10.md)：历史174项开发追踪
- [v071_rc1_quickcheck.md](deployment/v071_rc1_quickcheck.md)：候选包快速验收
- [manual_acceptance_v071_alpha9.md](testing/manual_acceptance_v071_alpha9.md)：历史171项开发追踪
- [manual_acceptance_v071_alpha8.md](testing/manual_acceptance_v071_alpha8.md)：历史167项开发追踪
- [manual_acceptance_v071_alpha7.md](testing/manual_acceptance_v071_alpha7.md)：历史163项开发追踪
- [manual_acceptance_v071_alpha6.md](testing/manual_acceptance_v071_alpha6.md)：历史158项开发追踪
- [manual_acceptance_v071_alpha5.md](testing/manual_acceptance_v071_alpha5.md)：历史153项开发追踪
- [manual_acceptance_v071_alpha4.md](testing/manual_acceptance_v071_alpha4.md)：历史148项开发追踪
- [manual_acceptance_v071_alpha3.md](testing/manual_acceptance_v071_alpha3.md)：历史143项开发追踪
- [manual_acceptance_v071_alpha2.md](testing/manual_acceptance_v071_alpha2.md)：历史138项开发追踪
- [manual_acceptance_v071_alpha1.md](testing/manual_acceptance_v071_alpha1.md)：历史134项开发追踪
- [acceptance_workflow_v100.md](testing/acceptance_workflow_v100.md)：连续开发与最终集中验收维护规范
- [manual_acceptance_v070.md](testing/manual_acceptance_v070.md)：历史RC1集中128项人工验收
- [manual_acceptance_v070_alpha5.md](testing/manual_acceptance_v070_alpha5.md)：上一阶段120项增量验收
- [rc1_quickcheck.md](deployment/rc1_quickcheck.md)：独立候选包快速验收说明
- [manual_acceptance_v070_alpha4.md](testing/manual_acceptance_v070_alpha4.md)：上阶段110项验收
- [manual_acceptance_v070_alpha3.md](testing/manual_acceptance_v070_alpha3.md)：上阶段100项验收
- [manual_acceptance_v070_alpha2.md](testing/manual_acceptance_v070_alpha2.md)：上阶段87项验收
- [manual_acceptance_v070_alpha1.md](testing/manual_acceptance_v070_alpha1.md)：上阶段历史验收
- [manual_acceptance_v062.md](testing/manual_acceptance_v062.md)：历史完整验收及待复验
- [validation.md](testing/validation.md)：自动化及历史证据
