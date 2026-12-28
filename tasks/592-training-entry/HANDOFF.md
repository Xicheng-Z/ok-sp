# 行装入口交接

已同步主线并处理五处冲突。下一步核对 PR 检查。四个行装副本仍需分别验证实际落点和开启提示。

- 只有核对目标且点击快速移动后才启用落地识别。连续确认大世界按键后按住 W，累计上限 2.16 秒。提示出现即松键，重新核对「开启历练」和 F。
- 移除钟门专属状态，初始导航和换本复用原大世界识别。滚石战后双环只提供方向。
- 仅导航且无提交时，首次入场超时保留未确认结果和已核实的主菜单落点。地产收益继续按真实经过时间复核，冲突时保留待核记录。
- 回归见 tests/test_training_travel.py、test_training_run.py、test_training_catalog.py、test_training_queue.py、test_daily_training_budget.py、test_stop_outcome.py 和 test_estate_run.py。
- Windows 离线历练、日常、停止分类及地产相关 650 项通过。架构等 35 项中 33 项通过，2 项跳过。
- 既有滚石实机观察只验证持续前进到出现开启提示。此次未操作游戏，未确认四个副本完整入场或地产实际到账。
