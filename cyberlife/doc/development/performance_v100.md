# v1.0.0 CL-1001B 性能与稳定性基线

状态：进行中，2026-12-06；源码仍为0.9.0-rc.1/schema46，不是新候选包。此处只记录合成数据及Mock验证，不修改历史人工勾选。

## B-01/B-02 历史分页基线及优化
- [x] 50角色、100会话、每会话1000条消息，共100000条消息及50000条模型运行/轮次，独立临时SQLite库。
- [x] 识别逐消息附件、头像、轮次、用量查询及缺少message_id索引的turns扫描。使用已有conversation_id/seq、run_id/turn_index、turn_id/attempt_no等索引，先分页，再按当前页批量查询，最多6条SELECT；空页直接返回，不变更schema46。
- [x] 保持历史升序、before_seq/next_cursor、空页、资产顺序、头像快照、模型与最新用量及费用投影；保留现有单条消息/SSE投影。未改变会话访问校验。
- [x] 新旧返回字典完全相等（最近页、中间页、首条及空页），专项覆盖多页遍历无重漏、不同会话隔离、附件位置、头像、最新费用、缺失/未知用量和无关联运行的历史消息。

环境：Windows build 26300，20逻辑CPU，SQLite3.45.1；每种页大小12次计时，P95按最近秩，测后端查询和组装而非HTTP、DOM、冷启动或真实外部模型。未采集目标4核/8GB/SSD环境、5000记忆和1GiB资产负载，不能宣称整机性能验收完成。

| 页大小 | 优化前基线P95(ms) | 同轮旧逻辑P95(ms) | 同轮新逻辑P95(ms) | 同轮旧/新中位数(ms) | 旧/新SELECT |
|---|---:|---:|---:|---:|---:|
| 50 | 731.717 | 821.814 | 0.506 | 738.244 / 0.354 | 127 / 6 |
| 100 | 1538.526 | 1471.164 | 1.630 | 1396.751 / 0.675 | 252 / 6 |

证据：优化前基准9edaeb73-09e1-4150-a90c-24d8ee99cb35；同轮复测a7c0892b-56d3-4013-bbda-a90a54bc1d3c，exit0，新旧分页一致、外键检查通过。相关专项31/31通过，20.81秒，be859ad5-9831-4853-9266-d0092681e006，既有AnyIO弃用警告1条。

复现（仓库cyberlife目录、已安装开发环境，不读取真实CYBERLIFE_HOME）：

```powershell
.\.venv\Scripts\python.exe release_tools/benchmark_history.py --samples 12
.\.venv\Scripts\python.exe -m pytest backend/tests/test_history_performance.py -q
```

脚本仅构造临时合成库，运行结束关闭并清理；按原始接口逻辑与现行接口处理器作同库对照。测试文件明确检查结果一致性和查询上限，不以不稳定的耗时阈值作为单元测试断言。人工V100-B01仍待最终RC：隔离库加载最近及更早历史，核对翻页无重漏、附件与头像快照、费用与Token显示一致；另采集实际页面端到端耗时。

全量后端回归：259/259通过，192.77秒，exit0，任务5049072e-7da6-4571-a974-2fbe7df124c9，既有AnyIO弃用警告1条。v0.8.0与v0.9.0候选ZIP SHA256复核不变；未重新打包、未执行本轮全量Edge或人工验收。

## B-03 并发、队列与取消
- [x] 并发1/2/8路，队列4/8/128个；峰值执行流1/2/8，全部执行并关闭流5/10/136个（含取消排队后补入任务），满队列拒绝且不写历史。
- [x] 同一消息重复提交12次幂等、不同内容冲突、同会话繁忙拒绝；取消排队释放容量、各会话历史隔离；无未结算reserved用量、活动运行或外键错误。
- [x] 十轮群聊及ASGI活跃SSE断开/重连，从Last-Event-ID续传，不重调模型；本项不是实际网络故障或浏览器端到端测试。
- [x] 复现取消后适配器仍返回迟到数据时底层流未及时关闭的问题（保留强引用排除GC掩盖）。普通聊天、联网工具外层及两次模型请求显式aclosing；重复取消只在首次由活动态转为终态时取消worker，避免打断已终态worker的资源清理。完成关闭才释放并发槽位；迟到内容不提交、不广播。该验证使用Mock，不保证所有真实供应商都能即时取消远端生成或费用。

专项测试：新增backend/tests/test_runtime_pressure.py五个用例（含三个参数化档位）。首次基准3项通过、取消用例因测试缺少title失败，补齐后准确复现provider.active=1而worker已退出的缺陷；修复并扩充后与test_runtime.py/test_group.py/test_local.py合计27/27通过，28.92秒，exit0，任务9182b62e-6930-437f-b6ce-68bccca21d6a，既有AnyIO弃用警告1条。测试为隔离ASGI/Mock，未使用正式库或真实接口。

复现命令（仓库cyberlife目录）：

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_runtime_pressure.py backend/tests/test_runtime.py backend/tests/test_group.py backend/tests/test_local.py -q -s
```

全量后端回归：264/264通过，212.46秒，exit0，任务bb3f071c-6b60-4ecb-a086-8dab2c15182a，既有AnyIO弃用警告1条；v0.8.0与v0.9.0历史候选ZIP的SHA256再次核对不变。B-03本地开发与隔离自动化关卡完成，B-04仍待；未重新打包或运行全量Edge及人工验收。

最终RC人工V100-B01：使用隔离数据根及Mock，在runtime配置并发和队列上限后启动，在多个会话同时发送、观察系统状态中的执行/排队；满载拒绝不新增历史；排队取消后可重新受理；运行中连续停止，确认无迟到回复、其他会话不受影响；十轮群聊、关闭/重新打开接收界面并核对历史和已提交消息不重复。程序化压力档位、幂等与SSE断点由上述专项补充。人工仍未执行。

## B-04 内存占用、媒体并发及资源回收（2026-12-07）
- [x] 三项基线复现：图片解码/音色枚举在重复取消时过早释放占用；STT执行期间音色枚举仍被受理。基线707f3874-2387-4264-9221-9de7ee4e7f16为3 failed/2.76秒，属实际缺陷。
- [x] 新增resource_guard.guarded_thread，保护现有有界阻塞线程至退出，即使重复取消仍等待并回收异常，最终传播取消，不提交迟到结果；read_png与voice_engine共用，音色枚举与STT/TTS共用语音互斥限制。未改变现有上传上限、媒体预算、审批或schema。
- [x] 四个新增用例（重复取消图片/音色两个参数档、STT互斥、图片生成满载/取消/重放）。首次修复专项3/3，2.44秒，9f6bf43c-278c-4848-8565-9dbb2b46142e；加入生成模拟后九个媒体测试文件合计48/48，39.90秒，87ba533a-0194-4fec-949e-52262996e09d，既有AnyIO警告1条。验证阻塞期间同类请求被拒绝，取消不持久化图片，底层线程退出后可重新受理；生成任务取消保留unknown和预算，重放不重调供应商。
- [x] 短周期内存基线：43次Mock聊天（86条消息）、10张512×512合成PNG、5次Mock语音合成、15次历史/媒体列表查询；每批回收后采样，全部任务及占用标记清除，外键无异常。脚本release_tools/benchmark_resources.py，任务b06790a5-d5df-4b15-b72b-46f75dda9829，exit0。

| 批次（0为预热） | Python追踪存活字节 | Python本批峰值字节 | Windows进程工作集字节 | 批耗时ms |
|---|---:|---:|---:|---:|
| 0 | 104389 | 7509237 | 71270400 | 1969.2 |
| 1 | 127929 | 7596396 | 71045120 | 2381.8 |
| 2 | 148103 | 7624792 | 71401472 | 2437.8 |
| 3 | 149047 | 7624230 | 71639040 | 2410.2 |
| 4 | 166175 | 7621239 | 71884800 | 2426.6 |

末批相较预热工作集增加614400字节（约0.86%）；Python追踪存活增加61786字节（约59.2%，绝对量约60KiB），后者仍有增长，未判定长期无泄漏。工作集是采样时刻值而非峰值；tracemalloc峰值不包括所有原生内存、浏览器或子进程；计时含跟踪开销，不能代替UI响应指标。图片/音频列表已有元数据分页，不在本批改变查询；真实设备、实际供应商、慢网络/浏览器端到端、目标低配机器、大规模混合资产（原有分类型容量仍生效）和24小时测试未执行，留最终RC及B-07继续验证。

复现（已安装开发环境，临时数据根，外部调用均模拟）：

```powershell
.\.venv\Scripts\python.exe release_tools/benchmark_resources.py
.\.venv\Scripts\python.exe -m pytest backend/tests/test_media_pressure.py backend/tests/test_stt.py backend/tests/test_tts.py backend/tests/test_auto_speech.py backend/tests/test_audio_resources.py backend/tests/test_images.py backend/tests/test_image_generation.py backend/tests/test_comfy_generation.py backend/tests/test_live_image_generation.py -q
```

最终RC人工V100-B01：隔离Mock下从角色语音、会话录音、图片资源库及生成页面分别操作，语音合成/识别/音色查询忙碌时拒绝并在完成后恢复；连续取消上传后不出现新资源，取消生成后查看未知状态及额度记录、不自动重试；连续切换会话/媒体预览与播放，记录后端/浏览器工作集、响应时间和资源释放。程序化重复取消、满载和幂等由专项补充。人工结果仍未勾选。

全量后端回归：268/268通过，220.01秒，exit0，任务f02e22c9-92aa-44ee-90a3-e130dcaa5135，既有AnyIO弃用警告1条；v0.8.0/v0.9.0历史候选ZIP的SHA256复核不变。B-04本地开发与短周期隔离自动化子批完成，B-05仍待；未重新打包或执行全量Edge、真实设备及人工验收。

## B-05 磁盘、SQLite、日志及备份（2026-12-07）
- [x] 真实SQLite页数限制基线复现：原始SQLITE_FULL被无活动事务ROLLBACK覆盖为SQLITE_ERROR，完整性仍ok。修复Store.tx仅对活动事务回滚，保留原始错误；实际FULL API 507 DISK_FULL、锁定新运行，释放空间后安全重启隔离实例才能恢复。实际BUSY/LOCKED API 503 STORAGE_BUSY，可重试、不锁定。写满后若终态记录也无法提交，保留故障锁定、由启动recover处理，不猜测外部结果。
- [x] 数据盘固定64MiB安全余量（非硬配额，未新增配置），文本新运行/轮次预算、主要STT/TTS、图片生成/资源写入、文件导入、联网工具及渠道检查；对资源写入增加相应大小估计。低余量507 DISK_LOW/不可查询503 STORAGE_UNAVAILABLE，预检不足不锁定；保留旧历史读、已提交聊天幂等、取消及清理路径。定时文本/渠道任务到期不足跳过，不补发。普通设置等不统一强制空间预检，实际SQLite错误仍由异常处理。预检不是磁盘预留或所有并发写入容量保证。
- [x] WAL自动检查点1000页，journal_size_limit=16777216（16MiB保留阈值）。隔离测试持有第二连接读事务并写入18MiB合成BLOB，WAL达到19158032字节；释放读事务、PASSIVE检查点及下一次写入后回到16777216字节。不是WAL硬上限，长读事务/大事务可暂超；不在线强制TRUNCATE或VACUUM。
- [x] storage.log固定元数据错误码及时间，单文件1MiB、3份轮转、正常总量约4MiB；空间低于2MiB时跳过日志。只记录本地存储异常，不记录请求体、凭据或原始异常；不接管外部控制台/浏览器日志或DB业务审计保留。测试缩小轮转阈值512字节，100次写入后4份且各不超512字节，拒绝非白名单文本、模拟极低空间不写。
- [x] 迁移前备份改为估算空间、临时文件、SQLite integrity_check、完成后发布，旧schema与备份名称保持兼容；日常/手工及恢复已有容量预检。新增只读GET /api/v1/storage/backups统计最近7个UTC日历日及3份手工备份以外的候选，迁移前/恢复前及未知备份不列为候选，不删除任何备份。9份合成样例，2份候选、2份保护、1份未知，文件字节全部不变。暂不实现可配置保留或确认删除，留CL-1001D备份管理；不将候选视为可安全删除。
- [x] 系统设置“调度与服务”展示数据盘余量/预留/异常、备份数量/容量及保留建议；低余量禁用新聊天，保留停止；定时任务disk_low中文提示。字段为向后兼容的增量；前端隔离构建成功，1621模块，主JS361.24kB，任务46ea7d8e-1357-4877-bd29-aa24cb716dfe；实际浏览器交互留最终RC。

证据：基线真实SQLite页数限制输出SQLITE_ERROR cannot rollback - no transaction is active，原因为SQLITE_FULL；第一轮存储/维护/文件资产15/15通过，22.01秒，8542dfe1-c6bb-4d14-b2e0-6b2e773318e3；补充FULL API、隔离重启和到期任务后新增专项6/6，7.24秒，c320ba61-33dd-461e-b425-a21c89fb1dd2，既有AnyIO警告1条。6项包含先前4项，不重复加总。所有测试隔离数据根，不实际填满系统盘；使用SQLite真实页数上限/第二写连接及模拟磁盘余量。实际文件系统满盘、低配机、全部UI及长时耐久未验。

复现（仓库cyberlife目录，已安装开发环境）：

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_storage_pressure.py -q -s
.\.venv\Scripts\python.exe -m pytest backend/tests/test_maintenance.py backend/tests/test_file_assets.py -q
npm.cmd --prefix frontend run build -- --outDir logs/ui-smoke/storage-dist
```

最终RC人工V100-B01：隔离数据根/Mock，通过系统设置→调度与服务核对数据盘剩余、预留64MiB及备份统计；使用上述隔离故障用例（不要填满真实磁盘）核对历史、幂等及新任务拒绝、错误码、恢复后重新发送、到期任务跳过不补发；实际写满锁定后先释放空间、安全退出再启动，若启动所需备份空间不足则先释放足够空间，不跳过备份。查看隔离根logs/storage.log及轮转文件，确认只含时间/错误码；备份仅统计不删除、迁移/恢复前文件保持。最终RC实机核对界面及端到端恢复，不提前勾选人工结果。

全量后端回归首次273 passed、1 failed、1 warning，381.91秒，任务b22b8ce7-72a4-49ce-a5e1-68acfa69d519。失败test_info_network.py::test_public_addresses_and_direct_multi_ip因旧SimpleNamespace测试对象没有新增check_disk；仅修正该测试夹具为真实ChatService（仍注入MockTransport和DNS模拟），不改生产逻辑或绕过空间检查。联网/搜索/模型工具三文件复验15/15通过，19.56秒，任务be2795e9-7192-4603-b8da-dbc305c580ee，既有AnyIO警告1条。生产源码对应首次全量其余273项通过，失败项已专项复验；修正后尚未在单次全量运行得到274/274，下一批补跑。全量耗时较B-04增长，未单独测量迁移备份完整性检查影响；实际目标机冷启动仍待。历史v0.8.0/v0.9.0候选ZIP SHA256复核不变，未重新打包/正式发布、无真实外调、人工仍待。

2026-12-08 补跑修正后全量后端回归：274 passed、1条既有AnyIO弃用警告、0 failed，388.36秒，exit0，任务2d1af70d-0244-4107-bbf1-cb85fef3ecdf。上轮联网夹具失败已关闭；CL-1001A与B-01～B-05累计源码达到本地提交门槛。最终RC全量Edge、真实设备/满盘、长时耐久及人工验收仍待。

## 剩余关卡
- [ ] B-06 异常退出/恢复、重复外发防护、时钟变化及睡眠唤醒。
- [ ] B-07 24小时隔离耐久，记录内存、磁盘、异常及完整性；不以短压测代替。

后续保留CL-1001B未完成状态，逐批验证。最终RC全量Edge、独立包、干净机、真实接口及集中人工验收另行执行。
