# 交接

- 下一步：开 PR 等待审查；需要授权的 Windows 实机按下方清单确认
- 记录时间：2026-12-23
- 分支与核对过的提交：`feat/split-c-capture-switch`，基于 origin/main 7efabc5（含 #180、#181、#182、#130）；代码来源 #176 da6e89b
- 一行状态：离线完成，未做实机验证
- 来源：第一个提交取自 xuan06zyx 的代码，第二个提交是本方修复
- 与 #176 的差别：
  - 未带入：默认显示 ChildSession（G）、标题唤醒与回执（E）、自动进入和前台恢复（F）、`_child_game_path_notice`（路径配错在本切片仍直接终止启动，提示用不到，留给 G）、
    `CHILD_SESSION_CAPTURE_CONFIG`、`GAME_TITLE_PATTERN`（main 的 `GAME_TITLE_RE` 已够用）、启动器枚举窗口的 `return True`（未确认是缺陷，留给 F）
  - 切换改为逐个执行并以序号判断是否生效，替换原来的合并与重排逻辑。新用例在第一个提交上有 8 项失败：
    切走时不松键、不等在途点击、任务中刷新会中断驱动、并发刷新丢弃刚连上的窗口、宿主没有游戏被当成切换失败且「开始」被拒、
    失败时不松键也不提示、启动中和排队中仍可切换
- 状态与可发送方（`_install_switch_guards`）：
  - `seq == applied` 且未失败：只有当前截图对应的一方；`seq != applied`（排队或执行中）：都不能；`_ok_switch_failed`：都不能
  - 松开（`key_up`/`mouse_up`）始终放行；驱动创建后只要切换过就失效，切回来也不恢复
- 跑过的检查与结果（Linux，限内存 Docker）：
  - 全量 plain：142 个文件 2625 项，跳过 371，失败 0；ok：2630 项，跳过 121，失败 0
  - 相关模块同一进程运行：1588 项，跳过 113，失败 0
  - 只在 Windows 运行的用例用 win32 替身试跑：剩余 4 项失败与 main 完全相同，都因为 Linux 缺少对应 API
  - 22 项定向变异全部被捕获（4 项首轮漏过，补用例后捕获；另删除一处重复判断）
- 给后续切片：
  - E：新增的标题记录字段加进 `TITLE_RECORD` 即可跨切换保留；放行任务的字段须像 `_ok_title_entered_pid` 一样核对 agent
  - F：自动进入期间要在 `_ok_switch_busy` 返回原因；页面对象在 `dm._ok_child_tab`；启动前先判断 `child_selected(dm)`；驱动只经 `adapter._new` 创建
  - G：默认入口加上 `child_session` 配置后，`create_app` 不能再无条件调用 `activate_initial_capture`；路径配错改为使用时提示
- 待验证（实机）：WGC → ChildSession → WGC → ChildSession 每次切换后各跑一个短任务；任务中切换的提示和选项恢复；
  宿主没有游戏时切到 WGC 再点「开始」；切换后没有键保持按下；标题不重复点击
- 已知限制：
  - 切走时若 agent 完全失联，松键失败，按住的键要在子会话内手动按一下（与 main 相同）
  - `--child-session` 下使用 WGC 时没有 OK 原生的画面比例检查（与 main 的子会话配置相同），由启动流程和 `LiveInput` 的尺寸检查负责
