# v0.0.37 日常能力接入 — HANDOFF（2026-12-25）

- 分支与核对基线：`feat/v037-daily-merged`（fork `MAXture0716/ok-sp`）。先合并官方 `v0.0.37`（`24b5b1e`，得到 `c8cd241`），再合并 `origin/main` `3c317eb`（含 #303/#309/#312/#314/#327/#328/#329/#330）；随后上游 main 前进到 `672321b`（#324/#326/#333 仅改旅馆源码与测试），本地按上游文件同步这 3 个提交的内容，PR 已创建 **#341**（https://github.com/Xicheng-Z/ok-sp/pull/341），fork 分支 `feat/v037-daily-merged` head `e596388`（父链 `672321b → 2e9cc87 → a235832 → e596388`），43 个改动文件。
- 一行状态：新增日常能力已接入 v0.0.37 并对齐最新 main；离线测试完成；PR #341 的 4 组离线测试 + Windows x64 聚合 + 文件重叠提示全部 success，GitHub 判定 mergeable / clean。未实机、未发布。
- 已接入（相对官方 v0.0.37 / main 的增量）：
  - **一键日常内嵌设置 UI**：新增 `src/consumption_ui.py`、`src/daily_flow/consumption_plan.py`，扩展 `src/task_settings.py`、`src/tasks/DailyUnifiedTask.py`。新增「自动战斗」分组（自动重案回顾、自动历练、战斗设置）与「历练精力消耗」两种计划（次数消耗/全部消耗）；未选择不执行，默认关闭；旧配置迁移关闭消费授权，迁移失败按安全值写回；保留上游「地产协助」「每日送礼」「战斗设置」首屏布局和迁移规则。
  - **历练执行器**：新增 `src/daily_flow/modules/training_reward_star.py`；在 v0.0.37 官方 `training_run.py` 上增量加入 `AUTO_DAILY_RUNS`、`TrainingReceipt.charged/retry_cost`、星芒领奖识别/翻页、auto_rate 扣费核验、按实际余额选单/双倍、`DailyTrainingCount`/`DailyTrainingAll` 轮转分配；`energy_refill.py` 仅扩展为按计划扣费列表补给并保留体力药上限，`daily_training.py` 接入计数与全部消耗模块。`training_nav.py`、`training_return.py`、`training_vision.py` 仅保留上游已有调用所需的兼容增强。
  - **自动重案回顾**：新增并注册 `src/tasks/WeeklyReviewTask.py`，新增 `weekly_review.py`、`weekly_review_runner.py`、`weekly_plan_runner.py`、`weekly_ledger_ui.py`；`estate_live.py` 只做纯追加的周扫描/旅馆转向等辅助（上游原方法全部保留）；支持次数/全部消耗、阶段执行、耗尽记录与手动清理、待核验记录停手。
  - **保留上游能力**：训练 approach/search/reread、领奖识别、retry/恢复与失败文案以 v0.0.37 官方版为底稿；官方 F10 快捷开关、打轴、地产协助、旅馆/礼宾/抽卡/刷狼人改动全部保留。旧 fork 的转向比例硬编码仅保留在已有的周扫描/旅馆转向辅助中，未做动态校准。
- 保留的边界：独立「自动历练」`TrainingTask` 仍使用官方 v0.0.37 的原设置与原执行器（含队列/培养目标/补能/预算/预留），本次新内嵌消耗计划 UI 与 auto_rate 执行只在「一键日常」生效；这是有意保留以免削弱/回归上游独立能力。测试按此混合契约同步（上游训练验证保留，日常新功能有新增断言）。
- 本地产出：为旧 fork `feat/v036-daily-upgrades` 历史提交 `73e72eb` 的能力子集；真实战后帧不入库（`tests/test_weekly_review_runner.py` 缺素材自动 skip，支持本地 env 指路）。未新增模板/资源文件，未改发布元数据。
- 跑过的检查（嵌入 Python 3.12.10，`PYTHONDONTWRITEBYTECODE=1`，与 `.github/workflows/pr-tests.yml` 相同分组/参数）：
  - `python -S -m unittest tests.test_resolution tests.test_daily_plan -v`：Ran 16，OK（skipped=2）。
  - 4 组 `unittest discover -s tests -p <CI 通配符> -v`（内嵌 Python 3.12.10）：合并 `3c317eb` 后第 1 组 Ran 465 OK（skipped=3）；第 2 组 Ran 491 OK；第 3 组 Ran 700 OK。PR 初版 CI 的 group4 在 `test_pending_records` 确定崩溃（退出码 1/-1073741819），根因不是环境：新增 `tests/test_consumption_ui.py` 留下未销毁的离屏控件，延迟删除在后续 `PendingRecordsDialog.ask_confirm()` 的嵌套 `exec()` 中执行时崩溃。已在各用例 `tearDown` 关闭并销毁记录的控件、清空 DeferredDelete 队列；修复后本地完整第 4 组 Ran 2615 tests（skipped=21），仅剩自增 `test_weekly_review_runner` 的模块列表漏了 main 新增的 `estate_assist`（已在两个断言补上，该模块 59 OK / skipped=7）。最终 PR head `e596388` 的 GitHub Actions：group1-4 全 success，聚合 `Windows x64 / Python 3.12` success，mergeable_state=clean。
- 未测与已知问题：
  - 未做真实游戏实机操作与到账验证；本轮只离线/离屏测试，不能证明游戏内自动重案回顾/历练扣费成功。
  - 转向灵敏度/动态校准问题用户决定先不处理；`training_nav.training_turn`、周扫描转向仍依赖固定比例，需后续实机或移植新方案后再验收。
  - 未重新构建/校验 v0.0.37 便携包；先前本地打包脚本的旧快照已因基线变化作废。
  - 独立自动历练如需切到新消耗计划 UI，须另开任务并保留其队列/目标/补能能力。
- 下一步：PR #341 等待审查/合并；未做实机验证；独立自动历练的新 UI 与转向动态校准仍为后续工作。
