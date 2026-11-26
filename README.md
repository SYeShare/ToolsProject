# ToolsProject 独立工具集合

本地根目录：D:\Code\ToolsProject。与 D:\Code\072Project 平级，独立 Git 管理；无需依赖视觉主工程即可开发大多数工具。生产部署契约仍由 072Project 管理。

## 工具索引

| 工具 | 用途 | 开发/启动入口 |
|---|---|---|
| [cyberlife](cyberlife/README.md) | 多角色 AI 生活平台 | Start-CyberLife.bat |
| [exercise-reminder](exercise-reminder/README.md) | 办公室锻炼提醒 | run.bat |
| [lan-updater](lan-updater/README.md) | 局域网更新 Web 版及共享后端 | run.py |
| [lan-updater-qt](lan-updater-qt/README.md) | 局域网更新桌面版 | main.py，依赖同级 lan-updater 后端 |
| [plc-simulator](plc-simulator/README.md) | PLC 通信模拟 | run_gui.bat |
| [site-console](site-console/docs/README.md) | WinForms 现场向导 | SiteConsole.cmd |
| [site-console-pyqt](site-console-pyqt/README.md) | PySide6 现场向导 | run_gui.bat |
| [site-image-viewers](site-image-viewers/README.md) | 现场离线看图工具包 | Prepare-Payload.bat / Install-Viewers.bat |
| Sysinternals | 第三方诊断工具（本地保留，不提交） | 官方发布文件 |
| [toolver](toolver/README.md) | 版本号、构建清单及 SHA256 | toolver/toolver.py |
| video-idea-notes | 视频创意记录页面 | index.html |

根目录 Check-ToolVersion.ps1 用于只读核对已发布工具版本及指纹。

## 与 072Project 的关系

- 主工程打包资源唯一取源：`../072Project/EbsVisionFlowMaster/VisionFlowMaster/scripts/deployment-support/`。主工程不依赖本仓库。
- 两个现场向导可通过打包页选择主工程，默认发现同级 072Project；生成部署包仍调用主工程脚本。
- 工具内的产品执行脚本是独立工具发布副本；修改产品核心脚本后需明确同步并核对，不允许旧副本反向覆盖主工程资源。
- lan-updater 与 lan-updater-qt 共用后端，保持同级目录关系；toolver 为多工具共用版本管理组件。各工具版本独立，不要求整个仓库统一版本。

## Git 和本地数据

仓库仅收录源码、配置模板、必要静态资产、测试源码和文档。运行配置、聊天或个人数据、虚拟环境、离线依赖、编译产物、第三方下载包和日志留在本地。忽略规则不等于秘密扫描；首次暂存前仍须审查文件及敏感内容。不要直接 git add -f 或提交整个目录中的运行数据。

## 迁移状态（2026-11-26）

旧目录 D:\Code\072Project\tools 已完整复制至此；复制时 10,889 个文件、1,505,803,920 字节逐文件 SHA256 一致。随后在新目录独立维护。旧目录保留作回退，禁止在验收前删除。复制来的生成品及虚拟环境不是重新构建结果，绝对路径、IDE/快捷方式及虚拟环境可能需更新。实际启动、完整打包、现场测试未执行。开发任务从本目录的 AGENTS.md 和工具自身文档开始。


## 本地版本维护与备份

- 当前采用单一 Git 仓库管理全部自研工具，默认仅本地维护，不要求 GitHub 或其他远程仓库。保留 `lan-updater`、`lan-updater-qt` 和 `toolver` 的同级依赖，不为独立开源提前拆分目录。
- 首次提交前使用 `git status --short --untracked-files=all` 检查候选清单，按工具显式暂存已审查文件，再检查 `git diff --cached --stat` 和暂存差异。CyberLife 已获持续本地提交授权，详见 [GIT_WORKFLOW.md](GIT_WORKFLOW.md)；其他工具仍需用户确认。各工具沿用自己的 `version.json`。
- 本地 Git 不是异机备份。定期将仓库（含 `.git`）复制到受控的独立磁盘或加密备份位置，并单独备份必须保留的忽略文件；备份包含现场信息时不得公开共享。恢复时核对本地配置和打包依赖。
- 如未来需要公开 GitHub，优先评估 `plc-simulator`、`exercise-reminder` 和局域网更新工具，先核实源码归属、许可、现场协议与截图脱敏、依赖许可证及提交历史。现场向导及产品相关脚本默认不公开。未经明确授权不添加远程、不推送、不公开。

### 首次提交的临时隔离项

静态检查发现以下四个文件包含相同的固定默认密码，当前以精确忽略规则保留在本地，避免进入 Git 历史：

- `lan-updater/docs/legacy-scripts/目标机-设置统一密码.bat`
- `lan-updater/packaging/工具/目标机-工具.bat`
- `lan-updater/packaging/现场部署说明.md`
- `lan-updater-qt/packaging/现场部署说明.md`

本次隔离不修改原脚本、不影响本地现有目录运行；但仅从 Git 恢复的工作树将缺少上述文件，不能视为完整的现场打包输入。后续应单独评估兼容性，将固定密码改为运行时输入或受控本地配置，并以无真实密码的说明/模板替代；完成审核、打包验证后再解除相应忽略。若默认密码已用于现场，按现场授权流程评估轮换，不在本次整理中修改设备账户。
