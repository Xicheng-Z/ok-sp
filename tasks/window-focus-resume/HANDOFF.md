# 窗口失焦恢复交接

分支 `fix/focus-resume-1231`，基于 `4357f173`。规则提交 `1064ac0e`，首次恢复实现 `795c790e`，随后追加人工走门与切回按键修复。未推送，未操作游戏。下一步按末尾顺序做 Windows 实机验收。

## 调用与时限

- `estate_live.LiveInput.check` 先看 F10、原窗口和进程绑定。普通前台切出时 Alt、Win 或鼠标属于别的窗口。通过 blocked 携带原驱动只读复核函数，退出持键栈后才等待。保留显式开启的抢焦选项，默认关闭。
- 旅馆经 HotelTask → CombatTask → run_hotel → sample / guard → native.check。原来除人工过门等路径外异常会直接到 StopReport。现由房间循环接住，清除候选帧，保留房号、登记和待确认卡组。检查大段循环时用 `git diff -w 4357f173 HEAD` 排除新增异常边界的缩进。
- 红藤经 VineTask → _ActivityTask.run → run_activity → _play。原取帧、识别后与按下前已有部分复核，这次补了活动导航、换角色、选关、悬停和商店等路径。已提交未核的收费操作仍由原账本处理。单纯战斗光标覆盖等无窗口探针的局部错误保留原来的三次短复核。
- 人工走门在循环开始和取帧中途切窗都只复核窗口及绑定，观察时不要求松手。继续由 DoorWait 判断何时交回助手。切走的时间占用本次 180 秒人工时限，仍受旅馆与日常总时限约束。
- 自动恢复时，普通按键或鼠标活动只重置连续稳定的 2 秒。用 Windows 最近输入时刻识别轮询间的短按。启动器和日常仍等松手，恢复后的前台接管规则不变。
- 普通自动输入单次窗口暂停最多 120 秒，默认日常 600 秒、旅馆每轮 1800 秒、红藤新配置 7200 秒。沿用已有网络重连计时规则。窗口暂停占用任务总时限，旅馆步骤时钟扣除暂停。切回本身不算进展，日常以新增已核验回执或无回执标识时核验数创新高复位，单项连续重进上限仍为两次。
- 保留后台 `_idle_cursor`、`_sync_cursor`、`_sync_window`、`click_client` 中的切窗、拖动、光标偏离、保护失效、WindowPos 原位和落点遮挡、归位检查。子会话仍由 ChildInputBase.check 复核，不要求宿主游戏前台。

## 后续单独处理

- #738（`5a0a9b3f`）与本次同改 orchestrator、report、failure、DailyUnifiedTask、test_failure_messages。基点 `3ba1a721` 的五份三方文本预检无冲突，未合入。同步后需复测待核保留、预算占用和停止原因。#815 的商店待核逻辑、#900 的页面操作、#902 的接管检查也要复核。
- `recover_daily` 已支持确认大世界或下一项可接手的菜单后继续。整轮停止、超时、全局待核、记录集合异常、周本声明 halt_on_failure、无法确认安全返回时不走或不能完成恢复。仅有当前项目待核且安全返回的特例沿用原规则。
- 穿插和尾部任务另走 `extras.run_one/run`，无结果、UNCERTAIN、锁变化、前后回城失败可能中断后续。不要在未核画面强制发 Esc。未改调度策略。
- `ResourceBudget.available` 在 pending、journal_locked 或余额不明时返回 0。已绑定未确认的消费不能按零消耗释放预算，也不记为已核验支出。只有证明没发送才可撤销，保留共享预留和上限。
- 旅馆「未确认下一步」另查页面候选、房号与转场的连续帧。红藤「回合开始」另查新回合、手牌及点击后提示变化。两处都不新增补点。

## 验证

- Windows 隔离环境（Python 3.12.10，ok-script 3.0.26）对齐 56 项锁定依赖。专项 474 项通过，架构与冷启动 19 项通过，增量 Ruff 0 问题。按 CI 五组运行 436 个文件，9,317 项中 9,247 通过，70 项因本机资料、可选组件、平台或权限跳过，无失败或错误。完整日志留在同级 sp-focus-runtime-1231/review-all1.err 至 review-all5.err。
- 未测真实失焦、窗口移动、前后台和子会话接管或领奖到账。先用免费、无需消耗的场景。旅馆人工走门时分段按 W 和鼠标，切出 150 秒后回来继续过门，红藤出牌后切出，分别核对无重复操作。再查暂停中的 F10 和关窗、后台遮挡及子会话宿主焦点。

## 改动前的生产引用清单

省略 src/ 和 daily_flow/ 前缀及 .py 后缀，含异常分类和只读检查，不含定义文件。

- WindowRetry（4）activities、modules/coffee_reward、modules/combat、page_run
- WindowTemporarilyBlocked（10）actions、activities、failure、modules/combat、modules/key_watch、modules/vine_shop、page_run、launcher、tasks/AssistTask、tasks/StoryTask
- INTERRUPTIONS（31）child_session_runtime、actions、activities、battle_mode、daily_checkpoint_runtime、extras、free_claim、journal、modules/daily_training、modules/detective、modules/estate、modules/estate_assist、modules/free_rewards、modules/gift、modules/go_home、modules/key_watch、modules/menu_rewards、modules/pc_cycle、modules/reward_cycle、modules/roam、modules/roam_list、modules/weekly_review_runner、orchestrator、reconnect、roam_runner、stop_outcome、estate_live、gacha/importer、launcher、tasks/AssistTask、tasks/DailyUnifiedTask
