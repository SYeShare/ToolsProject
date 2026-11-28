# toolver · 工具版本标识

`tools/` 下的工具原先没有任何版本标识：现场拿到一个目录，无法判断它是不是最新的那一份。
本模块把「版本号」和「内容指纹」收敛到两处，源码里不再手写版本字符串。

## 两个文件

| 文件 | 位置 | 谁写 | 作用 |
|---|---|---|---|
| `version.json` | 工具根目录（site-console 在 `runtime/`） | 人工 `bump` | 版本号唯一真源 |
| `build-info.json` | 产物根目录 | 打包脚本自动生成 | 版本 + 构建时间 + 逐文件 SHA256 |

`version.json` 字段：

```json
{
  "schemaVersion": 1,
  "product": "plc-simulator",
  "displayName": "PLC TCP 并发模拟器",
  "version": "2026.11.20.1",
  "packageRoot": "dist/plc-simulator",
  "include": ["plc_simulator", "scenarios", "run_gui.bat"],
  "exclude": ["*.log"]
}
```

- `packageRoot`：产物目录，相对工具根；`build-info.json` 与复制过去的 `version.json` 都落在这里。
- `include`：清单覆盖哪些文件/目录（前缀匹配）。留空 = 整棵树。
- `exclude`：额外排除的 glob。`__pycache__`、`_logs`、`logs`、`state`、`*.pyc`、`*.log`、
  `last_session.json` 等已在代码里硬排除，不用重复写。

## 命令

```bash
python toolver/toolver.py show plc-simulator     # 看源码版本与产物清单摘要
python toolver/toolver.py bump plc-simulator     # 日期式版本号 +1
python toolver/toolver.py stamp --all            # 重建全部 build-info.json
python toolver/toolver.py verify plc-simulator   # 产物目录与自身清单比对
```

`stamp` 由打包脚本自动调用，手工只在 site-console 这种没有打包脚本的工具上执行。

## 版本号规则

`YYYY.MM.DD.N`，例如 `2026.11.20.1`。同一天多次发布就 `.2`、`.3`。
现场人员只需比大小，不需要理解语义化版本的含义。

## 现场比对

见仓库根 `Check-ToolVersion.ps1`（纯 PowerShell，Win10 自带，不需要 Python）。
