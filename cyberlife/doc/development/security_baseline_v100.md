# CL-1001C 基础安全、隐私及依赖核对

日期：2026-12-10。初始审查基线 main 1c23ceb（0.9.0-rc.1/schema46），以下旧版核对及待办为历史记录；本轮经用户授权完成依赖升级和复验，当前候选v1.0.0-rc.1/schema46，C本地开发关卡完成，未正式发布。见文末实际复验。

## 已核对及实际证据

| 范围 | 实际依据 |
|---|---|
| 本地服务边界、版本契约 | main.py 环回服务、TrustedHost、Origin/Sec-Fetch-Site、session token、内容类型及浏览器写入版本门控；test_web_ui、test_release_compatibility |
| 凭据、模型及网络边界 | credentials.py DPAPI，gateway/service 的兼容模型目标限制；test_gateway、test_diagnostics、test_info_network，均隔离模拟 |
| 记忆与隐私 | test_context、test_memory_policy、test_privacy：会话范围、确认、撤权、资料删除和历史保留 |
| 文件、费用及外发 | test_file_assets、test_billing、test_channels：资产恢复/损坏、预算、渠道审核/幂等及未知状态 |
| 实际依赖 | build_release.py 16项 Python 运行依赖与本机虚拟环境、历史候选ZIP的 dependencies.json一致；4项随包前端依赖与 node_modules/npm lock/历史ZIP一致；开发依赖Vite锁6.3.6。版本一致不代表无漏洞。 |

执行既有11个测试文件（上述名称），61 passed、0 failed、1条既有AnyIO弃用警告，83.03秒，exit0，任务0c2638dd-8df6-4355-a4fe-92c4ce443691。测试不连接真实平台或模型、不使用正式聊天库。

## 需处理的实际依赖问题

公开上游公告核对（不是全面漏洞扫描，未发送项目文件/凭据或运行环境数据，不对用户环境做攻击复现）：

| 公告 | 当前版本/使用情况 | 处置 |
|---|---|---|
| [CVE-2025-62727](https://github.com/Kludex/starlette/security/advisories/GHSA-7f5h-v6xp-fcq8) | 高危7.5，Starlette 0.39.0～0.49.0 受影响，0.49.1修复该项；当前0.46.2，main.py首页FileResponse和/assets StaticFiles实际使用 | 正式候选阻塞；升级兼容依赖并复测静态资源，不额外引入防护框架 |
| [CVE-2026-48818](https://github.com/Kludex/starlette/security/advisories/GHSA-wqp7-x3pw-xc5r) | 高危7.5，Windows默认StaticFiles可因UNC路径引发非预期SMB访问及NTLM凭据暴露，1.1.0修复该项；本项目Windows及默认StaticFiles符合相关使用条件。环回和跨站限制减少暴露，不等于已修复 | 不做真实UNC/SMB测试；正式候选阻塞，与前项一并升级 |
| [CVE-2026-54283](https://github.com/Kludex/starlette/security/advisories/GHSA-82w8-qh3p-5jfq) | 高危，表单解析限制问题；当前业务使用JSON/原始媒体二进制，未发现request.form/UploadFile调用，不能据此宣称全局无影响；1.3.1修复该项 | 依赖升级选型时一并覆盖 |
| [CVE-2026-39363](https://github.com/vitejs/vite/security/advisories/GHSA-p9ff-h696-f583) | Vite 6.3.6处于受影响6.x范围，开发服务器WebSocket文件读取；正式包只含构建后静态文件，不随包部署Vite开发服务 | 保持仅环回、不启动开发服务器；评估兼容的已修复Vite版本及锁文件，开发依赖单列 |

本机FastAPI 0.115.12声明starlette>=0.40.0,<0.47.0，不能直接只改Starlette锁为1.3.1；需选择经核对的兼容且修复已知风险的FastAPI/Starlette组合，核对当前Python3.11支持、相关公告及真实依赖解析。1.3.1仅是上述三项已知问题的最低共同修复门槛，不承诺它是当前最新或覆盖全部漏洞。不得无视依赖约束或自行加临时安全框架。开发依赖Vite另核对修复范围、兼容性与实际打包影响。

下一步：取得依赖安装/更新明确授权后，使用隔离环境准备兼容版本、更新实际锁及打包清单，运行现有基础专项、前端构建、最终全量及包烟测；若升级带来问题先保留原环境/旧候选，按最小范围修复。C保持待完成，D/E独立准备不受阻，但不能发布已知高危未关闭的正式包。未进行pip-audit/npm audit全量扫描、安装、升级、漏洞利用、正式服务操作或发布。

## 人工验证安排

当前没有新的独立安装包；可先查看[新版精简验收清单](../testing/manual_quickcheck_v100.md)，在依赖修复且新候选提供后按核心场景执行。未勾选任何人工结果，不要求先重复245项旧验收，最终RC仍继承并按核心/可选/不支持分类。

## 2026-12-10 经授权更新与复验
隔离目录 logs/rc100-deps-593e9578（Git忽略），保留原.venv和前端node_modules。官方PyPI下载首次超时，复用原安装包后仅升级相关依赖；重装项目登记解决旧元数据冲突。FastAPI 0.166.0、Starlette 1.10.0，新增其必需 annotated-doc 0.0.7、opentelemetry-api 1.46.1；仅API依赖，未配置遥测导出器。pip check无冲突，18项运行依赖版本/许可证核对通过；统一backend/runtime-lock.txt用于开发准备及打包。Vite 6.4.6来自官方npm，npm lock仅Vite节点和根登记变化。上述已记录漏洞的修复版本门槛已满足；未进行全量漏洞扫描或真实漏洞利用。

联合既有基础/备份回归64/64（bb7f2087-2c3b-4fbe-aa06-003cb15b9200，90.85秒，1条Starlette TestClient httpx弃用警告，exit0）；前端隔离构建1621模块（40b4379a-860f-4ae2-a579-847a1cc9f8c7）；v1.0.0-rc.1前端独立构建1621模块（add1907f-909b-4732-9925-f81e1803f9e8）。未改业务授权或数据库schema。最终候选全量/包证据见validation.md。

最终候选281/281后端、完整Edge、两条实际旧包升级回退与ZIP完整性全部通过；C按收敛范围完成，未执行全面漏洞扫描、真实接口或攻击复现。F核心人工待验，详见[验证记录](../testing/validation.md)。
