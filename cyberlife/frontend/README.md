# CyberLife Web UI / CL-201

浅紫色三栏首版（用户已确认概念图）。本机已验证 Node 25.2.1、npm 11.6.2；仍建议长期使用受支持的 Node LTS。
本目录可独立启动演示，无需 Python、账号或网络 API。安装依赖仅在用户执行 npm install 时进行。

```powershell
cd D:\Code\ToolsProject\cyberlife
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev
```

打开 http://127.0.0.1:5173 。首次进入演示，聊天文本/轮次/预算均明确为演示数据，不写数据库。
实际本地私聊/群聊：另行安装并运行后端，再切换顶部本地模式。Vite 仅监听环回，/api 代理默认 127.0.0.1:8765；若后端自定义端口，需同时修改代理配置。CL-201 群聊为真实持久化 Mock 调度，非前端演示，暂不允许真实外部模型参与。
本地源码版支持由 FastAPI 同源提供构建产物：从项目根目录双击 Start-CyberLife.bat。完整 Windows 独立发行包仍待 P5。package-lock.json 已生成。

```powershell
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run build
node frontend/scripts/smoke-ui.mjs
# 包含实际后端 Mock 联调（自动启动隔离临时数据目录及 Edge）：
node frontend/scripts/smoke-ui.mjs --local
```

开发说明及字段映射见 ../frontend_design.md；实测记录见 ../validation.md。截图保存至 frontend/logs/ui-smoke，属于忽略的本地验证产物。
