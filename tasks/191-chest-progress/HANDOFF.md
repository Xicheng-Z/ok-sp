# #191 进度层交接

- 分支 `feat/exploration-resume-191`，基线 `d5cf6e6`。下一步由 #190 协调器用已核准的地图、路线和普通箱集合调用进度层。
- `ChestProgress.filters()` 返回受阻段、排除站和整轮待核验标志。`visit()` 接收定位、走位、#189 和运行检查回调，走位前和到达后都要求新定位。调用方法见 [巡宝进度](../../docs/chest-progress.md)。
- 进度独立于静态路线和开箱账本。版本或文件变化时停用原档，保留原文件。开箱前先写待核验，#189 确认后落盘失败也不会自动重发。人工核对后只允许跳过。
- `tests/test_chest_open.py` 的入口检查接受进度模块引用 Outcome，并断言进度模块尚未接入应用。
- `python -S -m unittest tests.test_chest_progress tests.test_chest_open tests.test_route_format -q` 运行 90 项，全通过，含新增 16 项。
- `python -S -m unittest tests.test_architecture tests.test_import_cycles tests.test_architecture_entries -q` 运行 19 项，全通过。
- `python -m unittest tests.test_explore_map tests.test_explore_resources tests.test_chest_open tests.test_chest_read tests.test_chest_view tests.test_chest_watch tests.test_route_format tests.test_chest_progress -q` 运行 191 项，190 通过。系统缺少创建符号链接的权限，跳过原有地图越界链接测试。
- 合成两区、临时存档、真实网关及假画面与假键盘。需后续补选区、传送、窗口保护、持租约的协调器接入、录像和连续跨区实机验证。没有真实开箱或到账证据。
