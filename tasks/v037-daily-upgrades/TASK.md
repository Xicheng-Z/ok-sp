# v0.0.37 日常能力接入

- 需求方：用户（本地维护委托）
- 任务卡：无；本机任务，后续按需在 PR 关联
- 目标：先对比旧 fork 新增与官方 v0.0.37 的差别，只把官方没有的日常能力接入，并保留官方已有功能：
  消耗计划与内嵌设置 UI（次数消耗/全部消耗/自动重案回顾）、独立重案回顾入口、重案回顾阶段执行与耗尽记录、
  历练星芒领奖/自动倍率/次数消耗执行器，以及旧 fork 相对 v0.0.36 新增的识别与安全补强。
- 分支：`feat/v037-daily-merged`（fork `MAXture0716/ok-sp`），基于官方 `v0.0.37`（`24b5b1e`），先合并 `origin/main` `3c317eb`（含 #303/#309/#312/#314/#327/#328/#329/#330），再同步后续 `origin/main` `672321b`（#324/#326/#333，仅旅馆文件；本地按上游内容同步本次 PR 的 43 个改动文件）。
- 执行者：lead（主智能体）；子代理 weekly-port、logic-ui、v037-audit、test-reconcile 曾并行分工。
- 文件边界：新增/修改 `src/consumption_ui.py`、`src/weekly_ledger_ui.py`、`src/daily_flow/consumption_plan.py`、`weekly_plan_runner.py`、`weekly_review.py`、`weekly_review_runner.py`、`training_reward_star.py`；在 v0.0.37 上增量修改 `training_run.py`、`daily_training.py`、`energy_refill.py`、`training_nav.py`、`training_return.py`、`training_vision.py`、`estate_live.py`、`task_settings.py`、`DailyUnifiedTask.py`、`config.py`、`failure.py`、`orchestrator.py`；注册 `WeeklyReviewTask.py`；相应 `tests/` 与任务笔记。
- 约束与不做的事：保留上游 v0.0.37 的训练 approach/search/reward/retry、旅馆/刷狼人/打轴/地产协助等全部已有逻辑；不复制未授权代码或素材；不提交整帧截图、日志、账号或配置；不改发布元数据；转向灵敏度/动态校准问题用户决定本轮先不管；未做真实游戏实机验证前不宣称到账成功。
- 已有资料与缺口：旧 fork `feat/v036-daily-upgrades`（v0.0.36 集成提交 `73e72eb`）及 backup 分支；v0.0.37 官方发布源码；本地合成/离屏测试环境。缺真实游戏窗口下的新能力实机素材与到账证据。
- 验收标准：相对最新 main 的差异只含上述日常新增能力；上游已有功能与测试保留；官方 PR CI 的 4 组 unittest 与 `python -S -m unittest tests.test_resolution tests.test_daily_plan -v` 本地通过；提交、推送 fork 并创建到 `Xicheng-Z/ok-sp:main` 的 PR。
- 所需证据等级：代码已实现 + 合成测试 / 离屏界面测试；实机操作与到账证据不在本次已完成范围。
- 相关笔记：`tasks/v036-daily-upgrades/`（旧基线历史，不在本分支保留）、`context/INDEX.md`、本目录 `HANDOFF.md`。
- 交付物：本目录 `TASK.md` 与 `HANDOFF.md`；fork 分支 `feat/v037-daily-merged`；上游 PR。
