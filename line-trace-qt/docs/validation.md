# 现场测试包验证记录 · 2026.12.27.2

交付文件位于 release/LineTraceQt-2026.12.27.2-win64.zip，47,568,791 字节。请完整解压再运行 LineTraceQt.exe。文件夹中的 _internal 包含 Qt、Python 运行库及许可说明。

SHA-256 为 86a3d5f832c16e94e0e2af3bf3335e5f9d91b687ede2be65fa0e8ec39d797607。

## 验证范围

Windows x64，Python 3.11.9、PySide6 6.12.0、PyInstaller 6.22.3。依据 072Project 的 ResultSaveConfig::selectedCsvBase、ResultSaveService 的 selectedColumns 和 appendSelectedCsv，生成 UTF-8 BOM、160 字节统计区、CRLF 表头和逐周期数据，包含白班、白班分表、跨午夜夜班、绝对图片路径、追加统计改写以及带引号、逗号和换行的字段。

五个本地隔离的工程目录模拟主控机和四台工控机，每台两个流程，每站两项必检。数据和图片均为合成样本。采集程序未连接现场共享或 PLC。

| 验证 | 实际结果 |
| --- | --- |
| 回归 | 11 项全部通过，含文件切换、截断、半行重读、断线、冲突周期和跨日同码。 |
| 首次采集 | 30 个文件，1,838 条，200 件。全站 OK 140，含 NG 30，NA 10，待定 20。到齐 170，疑似剔除 10，缺站 8，工位未齐 6，流转中 6。 |
| 迟到补录 | 追加 8 条后 1,846 条，仍为 200 件，到齐 171，疑似剔除 9。0000720170 的 NG 保留。重复扫描无新增。 |
| 原生 Qt 窗口 | 五源十流程、表头识别、工位勾选与调序、相邻超时、分页、工位统计、NG 筛选、条码查询、工件明细、两种 PNG 预览、暂停恢复及迟到纠正通过。 |
| 进程退出 | 首个候选包在带数据退出时出现异常，已撤出交付目录。修复退出时定时器和窗口释放顺序，后台线程限时收尾。修复版源码在 8 个关闭时点均返回 0。 |
| 成品 | 构建清单核对一致，ZIP CRC 和解压后的 216 项文件指纹通过。独立中文含空格目录，剔除 Python 和 Qt 环境变量、限制 PATH 后启动 EXE。无配置、五源采集、停机补录三次均显示真实主窗口并正常退出。验证 SQLite 完整性及 30 个读取位置通过。 |

## 复查命令

在 line-trace-qt 根目录分别运行以下命令。后两项会启动和关闭本次测试的窗口。用例不改运行中的生产数据。

    python -B -X utf8 -m unittest discover -s tests -v
    python -B -X utf8 tests/check_window.py
    python -B -X utf8 tests/check_portable.py

当前构建机禁用 PowerShell 脚本，未调整系统策略。使用本地独立构建环境按项目脚本依次执行 PyInstaller、package_assets.py prepare、toolver stamp 和 verify、package_assets.py zip。已生成的发布目录及同版本 ZIP 不应覆盖。测试样本和实际配置均未打入 ZIP。

## 待现场核对

确认主控机本地和四台 UNC 工程目录的读取权限、五机时间、条码列与图片列、真实节拍下的网络开销和站间耗时。先用同一条码逐站比对并检查图片，再按现场情况启用超时。无 PLC 反馈，疑似剔除仅供排查。未执行现场联网、登录启动项注册及现场更新。
