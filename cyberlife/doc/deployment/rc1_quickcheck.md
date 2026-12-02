# v0.7.0-rc.1 快速验收（非正式发布）

1. 完整解压到新目录，运行 Verify-CyberLife.bat。使用独立测试数据根及端口，避免接入已有正式服务。
2. 在当前 PowerShell 设置 $env:CYBERLIFE_HOME = 'D:\Code\CyberLife-Test-v070-rc1'，创建此目录的 config.toml，内容为 [server] 换行 port = 18771；从同一环境运行 Start-CyberLife.bat。若端口冲突换空闲端口。
3. Mock 聊天确认历史正常；系统设置启用 Mock STT/TTS，角色声音配置模拟音色。测试手动录音、转写、编辑发送、合成、播放、缓存复用、自动朗读/停止与资源中心。Mock 不是真实语音。
4. Windows 本地 TTS 可在系统设置独立启用并选择本机已安装的中文/英文声音；实际麦克风与扬声器听感需人工验证。真实 STT 是可选收费项，独立配置 CYBERLIFE_STT_OPENAI_KEY，默认关闭，确认后才调用，不在默认快速验收中执行。
5. 测试资源预览和确认删除，仅限测试音频。自动清理默认关闭，启用后批量保护 UTC 当天；容量为逻辑值，不删除历史消息或旧备份。
6. 在同一环境运行 Stop-CyberLife.bat，Backup-CyberLife.bat 备份；重启后音频仍存在。停止后用 Restore-CyberLife.bat 恢复同 schema22 备份，确认授权/自动清理停用。回退旧程序必须使用匹配旧库备份。
7. 另行验证独立桌面控制器、干净机器、长期运行和真实设备。不要操作正式数据、注册表开机启动或真实收费接口，除非用户明确授权。
8. 完整128项验收位于源码 doc/testing/manual_acceptance_v070.md；此快速说明不代表人工通过。云端 TTS 与通用图片资产不在本候选范围。未签名、无自动在线升级。
