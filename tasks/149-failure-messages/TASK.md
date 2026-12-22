# 任务说明

- 需求方：维护者（任务卡 #149，本文按卡面和认领评论转录）
- 任务卡：#149
- 目标：任务停止后，玩家在任务页看懂停在哪一步、为什么、下一步做什么；开发者能用同一份脱敏信息定位
- 分支：feat/failure-messages-149
- 执行者（负责 HANDOFF.md）：yyan160
- 文件边界：新增 src/daily_flow/failure.py；src/daily_flow/report.py、src/overview.py、src/preview.py、src/tasks/{DailyUnifiedTask,ActivityTask}.py 的展示部分；tests/test_failure_messages.py
- 约束与不做的事：只改信息呈现。不增加点击、消费、重试或超时，不改 F10、失焦保护、执行器流程和共用接口；不新建第二套结果窗口
- 本 PR 范围：共用格式；一键日常和咖啡工坊接入；其余任务只列清单
- 选咖啡的理由：`_ActivityTask.run` 边界接一处即可；停止文字少且固定；开工时未合并的 #158（已合入）、#138 都改红藤和 activities.py，咖啡不与它们重叠
- 验收标准：
  - 首行给出任务、步骤、原因和建议；长内容可展开、可复制；窄窗口和大字号可读
  - 区分窗口失焦、手动接管、页面未识别、识别冲突、等待超时、未提交、已提交待核验、已核验；显示实际次数及上限；没有发出证据时不写成已提交
  - 有待核验记录时直达 #143 的入口；不提示清日志、删文件或无条件重跑
  - 去重，保留首次原因和最终结果；显示、复制、保存均不含账号、UID、识别全文、密钥或个人路径
- 所需证据等级：合成测试、离屏界面测试；Windows 高缩放由维护者确认
- 相关笔记：[#42](../42-daily-result-view/HANDOFF.md)、[#143](../143-pending-recovery/HANDOFF.md)

## 尚未接入的任务

行号按 main 1aef561。接入都在任务的 `run()` 边界做，执行器不动；说明文字加进 `failure.KNOWN`，并在测试的 `SITES` 里核对原文。

| 任务 | 现有提示写在哪里 | 现有文字来源（例） | 接入方式 |
| --- | --- | --- | --- |
| 红藤秘弈 | src/tasks/ActivityTask.py:39 `结果` | activities.py:259、310-415、443、542-558、601-637、675、697、712、748、905；vine_reward.py:233-270；vine_shop.py:182-271 | 覆盖 `show_status` 和异常边界，同咖啡。`RewardUncertain` 可按类型归为待核验。等 #138 合入后做 |
| 自动战斗 | src/tasks/CombatTask.py:61 `结果` | modules/combat.py:498-556、652-662、696-729、822、852 | `run()` 外层整理返回文字和异常；654「看到战斗失败提示」是已结束，不是故障。等 #159 合入 |
| 希尔伯特旅馆 | src/tasks/CombatTask.py:61（继承）；modules/hotel.py:332-333 `旅馆停止`、`旅馆停止前证据` | modules/hotel.py:246、585-587、639-901、1051；src/tasks/HotelTask.py:69 | 同自动战斗；`旅馆停止前证据` 进详情前先确认不含识别原文。等 #140 合入 |
| 自动历练（单项） | src/tasks/TrainingTask.py:51、99、118 `结果`，另有 `历练停止原因` | modules/training_run.py:546-644、910-1139、1228-1277、1319-1401；training_nav.py:33-59 | `TrainingSkip` 按类型归为未提交；回执 `submitted` 在点击前就置位（training_run.py:1264），只能说「提交结果不明」 |
| 自动历练（队列） | src/tasks/TrainingTask.py:71、79 `结果` | modules/training_queue.py:71-98、175-179、232-328 | 每项一条说明，首行取停下的那一项；`QueueError` 归为设置无效 |
| 一键日常内的历练、漫游、地产等 | 已随一键日常接入 | 认不出的说明按「运行停止：原句」显示 | 后续按需把原文补进 `KNOWN` |
| 自动地产收益领取（已不注册） | src/tasks/AutoEstateTask.py:84-85 `任务结果` 和结果窗口（文字） | estate_run.py:146、197、257；estate_live.py 各处 | 若恢复入口，改传 `ResultView`；`driver.pending` 决定是否待核验 |
| 只读诊断：签到、邮件、历练识别、日常识别、轮询、巡检、地产专查、画面识别、截图 | SignInTask.py:31-42、MailReadTask.py:45-47、TrainingReadTask.py:34-36、DailyReadTask.py:23-25、DailyRoundTask.py:31-37、DailyInspectionTask.py:75-82、EstateTask.py:38-51、ScreenReadTask.py:27-29、PreviewTask.py:22 | Observation.note，如「未取得两次独立画面」 | 没有提交动作，只需「页面未识别」一类；画面识别窗口本来就显示识别文字，不接入 |
| 连接自检 | ConnectionCheckTask.py:48 | src/connection_check.py | #67 自带建议和可复制摘要，不重复接入 |
