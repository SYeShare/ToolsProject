# CL-201 本地多角色群聊设计与交付

状态：2026-11-27，v0.2.0 源码版，Mock 群聊实际后端调度已实现并验证。不同于原前端内存群聊演示；不代表真实付费模型已经接通。

## 范围和交互
- 本地聊天模式下新建会话时选择私聊或群聊；群聊 2～10 个启用的 Mock 角色，按选择列表顺序执行，成员管理可添加、移除、上下移动调整发言顺序。
- 一次用户输入触发默认3条、可设置1～10条 AI 回复；@指定首位角色，没有 @ 时从上次发言角色的下一个可用成员开始。用户消息只创建一次 run，不递归触发新 run。
- 群聊默认所有成员使用 Mock；非 Mock、归档或停用角色不能开始群聊，真实模型私聊原有审批流程保留。Mock 固定示例回复用于测试调度，不是语义对话。跨多个外部供应商的群聊授权、费用风险和真实供应商验证留待 CL-202 后续评审。
- 群聊运行中禁止再次提交及成员变更。停止保留完整已提交回复，未完成轮次不入历史；失败/中断只能重试最近一次运行，生成新 run 并只执行旧运行剩余轮次，保留成功轮次和用户原消息。
- 新入群及重新入群的角色默认从加入后的首条消息开始读取，原成员历史范围保留；已退出角色的历史仍可由本地用户查看。仅群聊公共已提交历史进入提示构建，其他私聊不进入群聊。

## 实现与契约
| 模块 | 改动 |
|---|---|
| storage.py | schema v3，conversations.kind 支持 group；members.position；runs.request_mention；v2→v3 事务迁移和一致备份；旧私聊保留 |
| service.py | 成员/顺序校验、计划快照、单 run 多 turn、每轮独立预算预留和终态提交、部分重试、成员历史隔离 |
| main.py | POST /conversations；PATCH /conversations/{id}/members（expected_revision/member_ids）；POST messages max_turns/mention_ids；run_view current_character_id/completed_turns；历史 turn_index |
| Local.tsx / Characters.tsx | 新建及管理群成员、会话类型和顺序，刷新恢复选中会话 |
| LocalChat.tsx / Chat.tsx / Details.tsx | 按 run/turn 合并 SSE、已提交消息去重、当前发言人和完成轮次；使用旧有取消/重试/导出接口 |
| test_group.py / smoke-ui.mjs | 新增7项后端测试及13项真实浏览器群聊检查 |

数据库仍使用单本地 owner，单进程、每会话至多1个活动 run。每轮获取当前配置可用性，角色设定/模型快照按 run 冻结，禁止模型自动决定权限。SSE message.committed 附带持久化 message（包括 turn_index），重放时去重；最终仍以数据库快照为准。预算按每轮预留，同一 run 后续轮次超预算则停止，不撤销已提交回复。组运行复用现有并发槽，单轮超时保留，整体超时及背压压测归 CL-202。

## 升级及回退
新前端产物 dist-v3，旧 dist/dist-v2 不覆盖，不重启用户当前服务。用户正常 Ctrl+C 停止旧服务再双击 Start-CyberLife.bat。首次 v2→v3 自动备份到用户数据根目录 backups/schema-v2-*.sqlite3；v1 则依次备份 v1/v2 并升级。旧 v0.1.0 不认识 v3，回退需先备份新库，再用兼容的迁移前备份（不能自动删除迁移后历史）。Git 初始标签 cyberlife-v0.1.0 对应 P1 基线，不自动移动标签。

## 验证与剩余事项
27项 pytest、TypeScript/Vite 正式构建、48项 Edge 冒烟均通过，使用临时数据库、假模型接口及随机环回端口，无真实模型调用。CL-201 UI 截图 frontend/logs/ui-smoke/local-group-1280x800.png。验证详情见 validation.md。
待补：真实模型多角色授权和实际调用、并发/队列压力、实际断线、异常重启与存储故障完整矩阵、全局暂停、独立单步继续按钮（可用1轮发送代替部分场景）、DPI/输入法、人工视觉验收。尚无真实长期记忆、外部渠道、发布包。

CL-202B 增量：上述 Mock 限制是 CL-201 当时范围，现允许已启用兼容模型加入群聊，外部发言需要按本次计划明确确认，详见 group_gateway_design.md。
