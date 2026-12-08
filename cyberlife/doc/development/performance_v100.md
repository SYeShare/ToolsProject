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

## B-06 异常退出、恢复及时间变化（2026-12-08）
- [x] 新增backend/tests/test_crash_recovery.py：独立pytest临时数据根启动真实Python子进程，使用Mock完成一轮聊天、让第二轮模型流等待及另一个会话排队；实际X沙箱发送路径完成数据库占用及预算记录后，注入仅本地模拟的publish，确认outbox=sending/沙箱attempt=reserved，再开启未提交的SQLite历史修改事务并调用os._exit(73)。只终止测试子进程，不退出用户服务。
- [x] 子进程真实退出后重启隔离实例，验证单实例锁释放、未提交历史修改回滚、已提交历史完整、运行中/排队任务interrupted及单次终态SSE、同client_message_id重放返回原run、已预留额度不释放为可再次消耗、不自动调用模型；实际X沙箱外发unknown、费用60模拟微单位/写次数1保留，重复发送409。历史、用量、外键、integrity_check通过；重复recover不重复写终态事件，新手动聊天可正常执行。
- [x] 同一隔离子进程额外构造图片生成、TTS/STT、通用媒体及其usage、联网请求/审计、渠道模型费用的进行中记录；重启后unknown或既有审计failed语义，不产生预览或音频。旧会话令牌401、旧图片审批403；未执行真实图片/语音进程的强杀、真实网络或外部平台。费用unknown不代表已知实际账单或远端已停止。
- [x] Scheduler运行时采样UTC墙钟高水位和单调时钟（生产默认monotonic，可注入测试）。墙钟回拨时暂停自动消息及渠道定时草稿，恢复到高水位后将已到期槽位按过期跳过；两次采样墙钟正向间隔或单调间隔超过60秒，按错过槽位处理，不补发。原有启动/逾期、唯一发生记录、审批和额度规则保持。校时异常期间或恢复采样仅允许撤销无效渠道保留授权，不自动清理；正常采样再执行原规则。主动AI每轮出发与结果提交时检查回拨/发生时间，CLOCK_CHANGED阻止失效结果提交。已发请求仍可能消耗额度。
- [x] runtime新增向后兼容字段scheduler_clock_blocked，系统设置→调度与服务显示校时警告，普通手动聊天不因该标记禁用。不增加schema或依赖。回拨高水位为进程内状态，不声称防止跨重启恶意调时或涵盖所有手动授权的时钟攻击；重启仍用既有到期及幂等规则。60秒是本次保守阈值，不是系统休眠事件通知；实际Windows睡眠/唤醒、时间调整及页面端到端待最终RC。

专项证据：第一次3项中2通过，真实退出流程已到恢复检查但测试SQL status列名歧义，修正为u.status（ed995c4f-11fe-4055-8718-d903c2ef372f）；扩展回归21通过、1失败暴露时钟恢复窗口未撤销过期渠道保留授权（918ef04a-7485-4bd3-ac4f-d6ae6421b638）。修复恢复窗口revoke_only并补主动AI结果拒绝用例后，崩溃恢复/调度/渠道定时/渠道保留/主动任务23/23通过（c19b0695-ea13-47bc-8aac-388f7f451b73，36.92秒，exit0，既有AnyIO警告1条）。新增4项（含在途主动消息回拨拒绝）；前端TypeScript/Vite隔离构建通过（524ba7d9-f5ed-4268-8760-5caa7d5a917d，1621模块，主JS361.46kB）。

复现（仓库cyberlife目录，已安装开发环境，全部合成数据）：

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_crash_recovery.py backend/tests/test_scheduler.py backend/tests/test_channel_schedules.py backend/tests/test_channel_retention.py backend/tests/test_proactive.py -q
npm.cmd --prefix frontend run build -- --outDir logs/ui-smoke/clock-dist
```

最终RC人工V100-B01：先使用上述隔离用例验证真实子进程异常退出、历史和额度一致、锁释放、unknown不重复发送、旧授权失效及重启后重新手动聊天。使用独立Mock环境设置定时文字/主动任务和本地渠道草稿，记录计划时间与发生记录；在独立测试机或注入时钟模拟回拨、正向跳变和睡眠，进入系统设置→调度与服务检查回拨警告，确认过期不补发、正常下一时段可执行，旧主动结果不落盘、撤权可用。禁止在生产机改系统时间或强杀正式进程。实际Windows休眠/唤醒、真实外部接口、UI、跨重启校时等仍需分别验证；人工结果不勾选。

全量后端复验：278 passed、0 failed、1条既有AnyIO弃用警告，394.01秒，exit0（任务0ae037cc-cad0-4489-8f79-aac22d738883）。B-06本地开发子批达到独立提交门槛，schema46及两份历史候选ZIP SHA256保持不变；B-07真实24小时耐久及最终RC实际Windows校时/睡眠、UI与人工验收仍未执行。

## B-07 耐久工具及短时验证（2026-12-08）
- [x] 新增 release_tools/endurance.py：固定仓库内忽略目录 logs/endurance/run-随机名，每次新建独立根，不接收已有数据根、不使用CYBERLIFE_HOME、不监听端口；ASGI直接调用、Mock模型/媒体、关闭搜索、注入拒绝网络的MockTransport。默认真实86400秒，60秒每周期并发2个会话；每120周期Mock STT/TTS、128px PNG导入、256px Mock生成/读取/丢弃预览；每60周期注入时钟推进一个定时槽位（模拟日，不更改系统时钟），重复tick不重复消息。每轮重放聊天/媒体幂等、读取历史及资源列表、校验数据库实际计数、运行终态、额度占用、媒体互斥和调度存活。渠道外发不在本工具工作负载内，outbox必须为空；实际外发幂等已在B-06隔离验证。
- [x] 周期CSV记录UTC/单调运行秒数、模型调用/聊天/幂等重放/媒体/定时数量、当前进程CPU（单核百分比）、Windows工作集、DB/WAL/备份/存储日志/隔离目录大小与磁盘余量、周期耗时；启动/每60周期/结束使用独立SQLite连接执行既有maintenance.check完整性、外键及领域校验。周期30秒超时、最多2000周期、20组媒体、目录512MiB观察阈值和磁盘512MiB余量；失效退出非零，跳过错过周期不补跑，保留隔离结果，不自动删除。阈值为采样预警而非文件系统硬配额。
- [x] JSON报告先写running，正常/失败/Ctrl+C时原子替换最终报告；强制杀进程可保留running及已有CSV，不判通过。24h门槛：真实单调时长>=86400秒、墙钟与单调偏差<=5秒、采样覆盖>=95%、含首尾的最大采样间隔<=2倍周期+5秒；第2小时与最后1小时工作集平均比较，采样各达到预计80%（至少2条），增长<=20%。通过门槛仅标 backend_measurement_completed_review_required，仍需人工看资源趋势、CPU/磁盘、UI/原生进程及目标机；不声称无泄漏或发布验收完成。短时固定标 not_run_short_duration，缺采样/超限返回非零。默认预计1440周期、2880聊天、12组媒体、24次模拟定时；不预承诺实际次数。
- [x] 首轮12秒烟测（099963b7-fd2f-42ff-8e1d-358938320ea1）4样本/8聊天/20重放/4媒体/4定时、2次完整性检查，零异常；报告 logs/endurance/run-gu04asqt/report.json。随后完善墙钟偏差/首尾间隔门槛与连接释放；新增test_endurance_report.py 3项（短时、完整24h合成报告阈值与缺样本、失败报告和参数限制），联合崩溃/磁盘专项13/13，13.67秒（29c16ce6-a107-4f57-9185-8c3554bc1f97），既有AnyIO警告1条。合成24h样本只用于测试报告判定，不是实测。

第二轮完善后真实60秒混合负载烟测：任务e6eabc64-bc63-4561-a06c-679ce7b13608，exit0，报告logs/endurance/run-x75aj_dx/report.json及samples.csv；实际单调60.016秒/墙钟60.003秒，12/12样本，最大采样间隔5.078秒，最大墙钟偏差0.013秒，24次聊天/24次模型调用、42次幂等重放、6组媒体（各6次STT/TTS/PNG导入/Mock图片生成与丢弃）、6次模拟定时消息；失败/重复0、注入传输外部尝试0、完整性2/2。首末工作集69107712→69447680字节（约+0.49%），最低67854336、最高69992448字节；隔离目录26971530→29898141字节，末样本DB1400832、WAL4120032、备份24342528、存储日志0字节。周期耗时31～125ms，非HTTP/UI时延。Windows工作集只是进程采样，不代表整个系统或无泄漏。报告acceptance_24h=not_run_short_duration，memory.status=not_measured；24小时未执行。新增工具与测试无生产源码改动，前次278项全量回归仍为B-06证据，本轮只跑13项关联专项，不声称281项全量通过。

### 实际执行方式（本机PowerShell）

```powershell
cd D:\Code\ToolsProject\cyberlife
# 一分钟短测（验证工具，不作为耐久验收）
.\.venv\Scripts\python.exe release_tools/endurance.py --duration-sec 60 --interval-sec 5 --media-every 2 --schedule-every 2
# 真实24小时：独立终端运行，保持机器开机且不休眠
.\.venv\Scripts\python.exe release_tools/endurance.py
```

每次打印新生成的隔离目录，查看其中 samples.csv、report.json，退出码0仅表示短测完成或24h后端门槛满足；结合acceptance_24h字段区分。Ctrl+C安全中断并保留报告；机器重启/强杀会留下running报告，不将其视为完成。不要将多个短跑时长相加；24h内保持源码版本不变。按2026-12-08收敛决策，V100-B02为可选；选择执行时在独立目标机实际运行，记录CPU/内存/磁盘、完整时间序列趋势、UI/托盘/休眠校时及真实设备验证；本工具不覆盖浏览器和子进程的CPU/内存、真实外部调用，也不预装目标规模10万条历史/1GiB资产。报告目录为合成数据，可由用户确认后清理，绝不清理正式数据。

## 收敛后的可选专项与核心复验
- [ ] B-07 可选：实际24小时隔离耐久及报告趋势复核（工具及短测通过；未执行实际24h，不单独阻塞发布）。

2026-12-08用户确认[收敛决策](scope_convergence_v100.md)：CL-1001B开发子批完成，停止新增稳定性机制；最终RC复验实际核心场景、支持环境及独立包，不将未验专项标通过，不掩盖P0/P1。后续先进入C基础核对。
