# LAN Updater · 局域网设备更新工具

在一台机器上启动服务，浏览器里扫描局域网、勾选要更新的文件、选择目标设备，批量下发到各台工控机的指定目录。

不需要在目标设备上装任何东西（SMB 通道），也不需要联网，零第三方依赖。

---

## 快速开始

**方式一：直接跑源码**（需要 Python 3.9+）

```bat
python run.py
```

**方式二：打包成单文件 exe**

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

产物在 `dist\LanUpdater.exe`（约 15 MB），双击即可，首次运行会在同目录生成 `data\` 和 `logs\`。

启动后控制台会打印访问地址：

```
本机访问 : http://127.0.0.1:8787
局域网   : http://192.168.1.10:8787
```

浏览器打开任意一个即可。其他机器（笔记本、平板）接在同一交换机下也能访问同一个地址。

命令行参数：`--port 8787`、`--bind 0.0.0.0`、`--no-browser`

---

## 使用流程

### 1. 设备

- 填网段，点「开始扫描」。支持 `192.168.1.0/24`、`192.168.1.10-80`、`192.168.1.10,192.168.1.20`
- 扫描会并发探测 445/135/139/5985/3389/22/80 端口，再用 ping 兜底；
  标「待确认」的是只在 ARP 表里出现、端口没响应的地址（可能已离线）
- 勾选要更新的机器 →「加入设备清单」
- 在清单里给每台填 **名称** 和 **目标目录**（如 `D:\EbsVisionFlowMaster`），可以勾选多台后批量设置

### 2. 更新内容

- 填源目录（存放新版本文件的机器上的目录），点「浏览…」可以逐级选
- 点「扫描生成清单」，会递归列出所有文件并算 SHA256，自动排除 `__pycache__`、`*.log`、`.git` 等
- 默认排除 `log`、`logs`、`_logs`、`ResultSave` 整个目录（不区分大小写）。旧配置启动时补齐新增规则，下次保存配置记录迁移版本；允许手动编辑排除规则并重新扫描，Web 扫描成功后保存所用规则。若旧清单仍选中当前受保护目录中的文件，创建或启动任务会拒绝下发。普通下发不删除远端独有文件或目录。
- 树里按目录/文件勾选这次要下发的文件，搜索框可筛选

### 3. 执行

- 勾选目标设备，选传输通道，点「开始下发」
- 进度区按设备显示每条机器的完成比例，下面是实时日志

### 浏览目标机目录

不用手敲路径。执行页「目标目录」旁的「浏览目标机」、设备清单的「浏览目录」，都能直接看目标机上的实际目录：

- 顶部切设备、切盘符（`C$` / `D$` …），路径栏显示真实 UNC
- 目录点进去逐级浏览，文件显示大小和修改时间，方便确认是不是这台机器、版本对不对
- 底部两个出口：「设为该设备目标目录」写回设备配置，「用作本次下发目标」只对这次生效

浏览走的是 SMB（`\\IP\D$`），所以前提跟 SMB 直写一样；HTTP 通道下也能用，只要网络和共享通。

### 记住上次操作

源目录、勾选的文件、勾选的设备、通道、目标目录、两个选项，都会存到 `data\session.json`。
下次打开（换浏览器、换电脑、重启服务都一样）直接恢复成上次的样子，点「开始下发」就行。

想从零开始，删掉 `data\session.json` 即可；换源目录重新扫描也会自动清空文件勾选。

### 现场只有 IE11 怎么办

**直接打开 `http://本机IP:8787` 就行** —— 服务会看浏览器身份，IE 自动给兼容页，
现代浏览器自动给完整版，不用记两个地址。

想手动指定：`?legacy=1` 强制兼容页，`?full=1` 强制完整版。

兼容页是给 IE11 单独写的：只用 ES5、table 布局，没有模板字符串和 CSS 变量
（IE 遇到这些会整段脚本报错、页面只剩空壳）。功能是完整版的子集：扫描网段、
勾设备、勾文件、下发、看进度和记录，够现场用。

改完兼容页跑一次检查，确认没掺进 ES6 语法：

```bash
python check_es5.py
```

如果连 IE 都不想用，`tools/lan-updater-qt` 是同一套后端的桌面版，双击 exe 即可。

> **页面能打开但一直提示「连不上后台服务」**：几乎都是 exe 的黑色窗口被关掉了。
> 那个窗口就是服务本身，关掉即停止。重新双击 exe、窗口留着别关，刷新页面即可。
> 想确认服务活着，浏览器打开 `http://127.0.0.1:8787/api/sys`，能返回一段 JSON 就是正常的。

---

## 两条传输通道

### SMB 直写（默认）

中心机直接写目标机的共享目录，目标机不用装任何东西。

写路径规则：

| 设备填的「目标目录」 | 实际写入 |
| --- | --- |
| `D:\EbsVisionFlowMaster` | `\\IP\D$\EbsVisionFlowMaster\...` |
| `D:\App` + 共享名 `Deploy` | `\\IP\Deploy\App\...` |

**前提条件**：

1. 目标机开启了对应盘符的管理共享（Win10 默认开启 `C$`、`D$`）
2. 中心机有目标机的管理员凭据。两种方式：
   - 中心机当前登录账号与目标机同名同密码（工作组环境常见做法）
   - 或在「设置」里填 SMB 用户名/密码，工具会通过 Windows SMB 接口建立连接
3. 目标机防火墙放行「文件和打印机共享」

> **工作组环境的坑**：如果用的不是内置 Administrator 而是自建的管理员账号，Windows 默认会剥离远程连接的管理员权限，访问 `C$`/`D$` 报「拒绝访问」。
> 在**目标机**上以管理员身份执行一次即可放开：
>
> ```bat
> reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System" /v LocalAccountTokenFilterPolicy /t REG_DWORD /d 1 /f
> ```
>
> 或者换个稳妥路子：在目标机上建一个普通共享指向目标目录（如 `Deploy` → `D:\EbsVisionFlowMaster`），
> 给账号读写权限，然后在设备的「SMB共享」列填 `Deploy`、目标目录填 `D:\EbsVisionFlowMaster`。

**先测一下再下发**：设备清单每行有个「测」按钮，会实际尝试在目标目录写一个探针文件，
状态列直接显示「可写 / 不可写」，鼠标悬停能看完整报错。批量下发前建议先点一遍。

**安全性**：写入时先落 `.lanupd.tmp`，校验 SHA256 通过后再原子替换；勾选「覆盖前备份」会把原文件存成 `.lanupd.bak`。

### HTTP 拉取

中心机只提供 HTTP 下载，目标设备主动拉取。适合 SMB 被策略禁用、或需要跨网段的情况。

点「开始下发」后会弹出每台设备对应的命令，在目标机上以管理员身份运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\pull.ps1 -Server http://192.168.1.10:8787 `
    -Job <任务ID> -Token <令牌> -Ip 192.168.1.21 -Target "D:\EbsVisionFlowMaster"
```

`pull.ps1` 在 `agent\` 目录下（打包后与 exe 同级）。脚本会：

- 按清单逐个下载，支持 Range 断点续传
- 下载到 `.lanupd.downloading`，SHA256 校验通过才替换
- 已一致的文件自动跳过
- 完成后回报服务端，网页上的进度条同步更新

---

## 配置项

网页右上「设置」里改，落到 `data\config.json`：

| 键 | 说明 | 默认 |
| --- | --- | --- |
| `port` | 监听端口，改了要重启 | 8787 |
| `concurrency` | 同时传输的文件数 | 4 |
| `default_target` | 设备没填目标目录时的兜底 | `D:\App` |
| `smb_user` / `smb_password` | 目标机凭据，留空用当前身份 | 空 |
| `smb_share` | 默认共享名，留空按盘符自动用 `X$` | `C$` |
| `exclude` | 清单排除规则（通配符） | 见文件 |
| `verify_after_copy` | 复制后回读校验哈希（更稳，稍慢） | `true` |
| `scan_workers` | 扫描并发数 | 96 |

---

## 目录结构

```
lan-updater/
├─ run.py              启动入口
├─ version.json        版本号唯一真源（tools/toolver 规范）
├─ build.ps1           打包脚本（生成 dist\LanUpdater.exe）
├─ make_release.py     组装离线包 + 盖章（生成 release\LanUpdater-离线包.zip）
├─ selftest.py         本地全链路自测
├─ app/
│  ├─ server.py        HTTP 服务与路由（标准库）
│  ├─ scanner.py       网段解析与并发探测
│  ├─ manifest.py      清单与 SHA256 缓存
│  ├─ jobs.py          分发引擎（SMB / HTTP）
│  ├─ devices.py       设备清单与在线检测
│  ├─ session.py       记住上次的下发组合
│  ├─ version.py       版本信息读取（build-info → version.json → 内置）
│  ├─ config.py        配置持久化
│  └─ utils.py
├─ web/                前端（index.html / app.js / style.css）
├─ agent/pull.ps1      设备端拉取脚本
├─ packaging/          离线包里的文档与现场工具（bat）
├─ data/               运行时数据：配置、设备、清单、会话、任务记录
├─ logs/               任务日志
├─ dist/               打包产物
└─ release/            离线分发包（zip）
```

`data\` 和 `logs\` 是现场资产，升级程序时不要删。

---

## 制作离线包

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1      # 先生成 exe
python make_release.py                                     # 再组装离线包并盖章
```

产物：`release\LanUpdater-离线包.zip`（约 9.2 MB），解压后可直接拷到 U 盘带到现场。
包含 exe、设备端脚本、目标机准备脚本和《现场部署说明》。

---

## 版本标识

遵循 `tools/toolver` 的约定：**版本号只写在 `version.json` 里，源码不硬编码**。

```json
{
  "schemaVersion": 1,
  "product": "lan-updater",
  "displayName": "局域网设备更新工具",
  "version": "2026.11.22.1",
  "packageRoot": "release/LanUpdater-离线包"
}
```

版本号格式 `YYYY.MM.DD.N`，同一天多次发布就 `.2`、`.3`。

**改版本号 + 重新出包**：

```bash
cd D:\Code\ToolsProject
python toolver/toolver.py bump lan-updater    # 2026.11.22.1 -> .2
cd lan-updater
powershell -ExecutionPolicy Bypass -File .\build.ps1
python make_release.py                              # 自动调用 toolver stamp
```

`make_release.py` 组装完文件后会自动调 `toolver stamp`，在离线包根目录写入：

| 文件 | 内容 |
| --- | --- |
| `build-info.json` | 版本、构建时间、构建人、主机、文件数、treeHash、逐文件 SHA256 |
| `version.json` | 从工具根目录同步过来的一份 |

界面右上角显示的版本号就是从这里读的（exe 旁有 build-info 就用它，否则用内置的兜底版本）。
鼠标悬停能看到构建时间和指纹。

**现场核对**（纯 PowerShell，Win10 自带）：

```powershell
.\Check-ToolVersion.ps1 -Target D:\Tools\lan-updater -Reference F:\tools\lan-updater
.\Check-ToolVersion.ps1 -TargetRoot D:\Tools -ReferenceRoot F:\tools -All
```

只读，不写文件，输出一致 / 差哪几个文件。

---

## 常见问题

**连不上、页面打不开**
防火墙没放行。管理员 PowerShell 执行：

```powershell
New-NetFirewallRule -DisplayName "LAN Updater" -Direction Inbound -Protocol TCP -LocalPort 8787 -Action Allow
```

**SMB 写入报「无法创建目录」或「拒绝访问」**
按顺序查：目标机能否 `ping` 通 → `net use \\IP\D$` 能否登录 → 目标机是否开了 D$ 共享 → 账号是否管理员。

**清单里的文件数量和预期不一致**
调「排除规则」。规则同时对文件名和相对路径做通配符匹配，`*.log` 排除所有日志，`obj` 排除所有叫 obj 的目录。

**目标程序正在运行，替换失败**
exe/dll 被占用时 Windows 不允许覆盖。先停程序（可用「设置」外的计划任务或远程指令），再下发。工具会报「目标端校验失败」或「拒绝访问」。

**打包后双击闪退**
用 `--console` 打的包会保留窗口显示错误。若仍闪退，在 cmd 里跑 `LanUpdater.exe` 看报错。
