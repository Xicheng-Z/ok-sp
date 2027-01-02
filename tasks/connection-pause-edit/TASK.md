# 连接后修改交互方式

- 来源为用户反馈和 v0.0.44 Windows 连接面板截图，暂无关联任务卡。
- 分支为 `fix/connection-pause-edit`，改动范围为 `src/look/shell.py` 和 `tests/test_look_connection.py`。
- 目标是在游戏已连接且顶栏隐藏暂停按钮时，从连接面板暂停助手，修改截图和交互方式。
- 验收时检查任务启动、运行、排队和操作游戏期间的保护，以及暂停和恢复时已打开面板的状态。沿用 OK 的设备切换流程。
