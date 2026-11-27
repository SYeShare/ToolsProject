# CL-104A 首版前端文件级设计（方案 B）

已确认视觉基准：浅紫/蓝紫、半透明浅色卡片、三栏、角色头像、即时聊天气泡；群聊概念图优先。浏览器原生窗口控件不仿造；未提供独立头像素材时用本地渐变字母/汉字头像，后续替换；城市轮廓使用本地 SVG。无远程图片、字体或第三方跟踪。
本次目标：群聊/私聊演示 + 已有后端的本地 Mock 私聊、角色 CRUD、预算与运行状态可视化。群聊真正调度仍归 CL-201，真实模型配置、长期记忆、主动任务和外发均不启用。演示不持久化，不得自动将聊天转入真实模式。

## 文件职责
| 文件 | 职责 |
|---|---|
| frontend/package.json、tsconfig.json、vite.config.ts | React/TS/Vite、开发环回代理、类型检查、构建入口 |
| frontend/src/main.tsx、App.tsx | 根入口、演示/本地模式、共享壳及功能导航 |
| frontend/src/types.ts | 数据和运行状态类型 |
| frontend/src/components/Shell.tsx | 标题、连接状态、左导航、布局 |
| frontend/src/components/Chat.tsx | 消息、输入、滚动、停止、轮次等共享 UI |
| frontend/src/components/Details.tsx | 角色、运行、预算、记忆卡片 |
| frontend/src/components/Characters.tsx | 本地角色表单和会话创建 |
| frontend/src/pages/Demo.tsx、mock/demoData.ts | 内存演示数据及有限轮次、取消 |
| frontend/src/pages/Local.tsx | 本地会话与角色列表、工作台状态 |
| frontend/src/pages/LocalChat.tsx | 私聊历史/SSE/取消/恢复/失败重试 |
| frontend/src/api/client.ts | 临时 token、JSON、分页、SSE 重放及错误映射 |
| frontend/src/styles.css | CSS token、三栏布局、消息样式、窄屏适配 |
| backend/cyberlife/main.py | 增加只读会话详情、成员与最近运行摘要接口，原有契约保留 |

## 数据映射
| UI | 本地 API/字段 | 演示 |
|---|---|---|
| 连接状态 | GET /health、/session | 独立标记演示 |
| 会话栏 | GET /conversations 分页 | 三个私聊及一个群聊固定示例 |
| 角色资料 | GET /characters、会话详情 member_ids | 小满、晚星、琥珀 |
| 角色编辑 | POST/PATCH/DELETE /characters；expected_revision | 只读角色示例 |
| 新建私聊 | POST /conversations，kind=private、member_ids 单个 | 不写库 |
| 历史 | GET /conversations/{id}/messages，before_seq，next_cursor | 内存样例 |
| 发送 | POST /conversations/{id}/messages，UUID client_message_id，max_turns=1 | 有限本地模拟 |
| 流式 | GET /runs/{id}/events，X-Session-Token，seq、delta | 定时模拟 |
| 状态 | GET /conversations/{id} 的 latest_run；GET /runs/{id} | 显式模拟 |
| 停止/重试 | POST /runs/{id}/cancel、/retry（UUID client_request_id） | 取消定时器 |
| 预算 | GET /usage；daily_reserved/daily_limit、monthly_reserved/monthly_limit，unit=mock_utf8_estimate，cost=null | 样例数字，非真实账单 |
| 历史导出 | GET /conversations/{id}/export，浏览器本地 JSON 下载 | 不提供 |
| 群聊/记忆/任务/外发 | 本地未支持，禁用并说明 | 群聊仅视觉与交互演示 |

## 状态及约束
- 业务请求使用同源相对 /api/v1，token 仅内存；开发代理保留原始 Host/Origin，不削弱后端跨站检查。无自动调用外部模型。
- SSE 用 fetch 读取，UTF-8 增量解析、按 run_id/seq 校验，断线显式重连并从 seq=0 重放，避免漏字或重复拼接。终态以服务快照/数据库为准；取消前不假定成功。
- 切换会话/模式只取消前端订阅，不误取消后台运行；重新进入通过最近 run 恢复订阅。每个会话组件独立，防止串话。
- 发送/重试的幂等键在同一操作未知结果时保留；用户可重试相同请求，不自动发送新消息。刷新后先查最近运行及历史，不自动重发草稿。
- CL-202A 本地全局暂停已接入服务端，只拒绝新任务，不停止已有任务；演示暂停仍独立。设置页显示调度状态及安全退出入口；重同步先重新获取本地授权，再读取历史及运行状态。
- 预算显示真实后端提供的保守估算，不显示虚假精确 token、价格或流式百分比。真实费用未知。
- 不改 schema、不自动创建示例真实角色、不读取主工程数据；文本通过 React 转义，不执行 Markdown/HTML。演示与本地聊天无数据共享。
- 回滚：前端新增独立目录，后端新增只读 API，不涉及数据库迁移；保留原后端命令。
- 验收：1280x800、960x640、DPI 125/150%；中文输入法、长文本、切换会话、停止、刷新、断线、幂等、分页、revision 冲突、离线不降级伪造数据。已通过本机 27 项 Edge 基础冒烟，完整验收见 validation.md。
- 日常启动提供已构建的同源网页，不需要 Vite 服务；独立开发仍保留代理。启动 URL mode=local 进入本地私聊；用户可随时切换演示，刷新保持模式。后端测试采用隔离数据目录。
