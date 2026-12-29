# 显式调窗保留副屏位置

启动时指定 `--resize`，游戏在副屏上应留在该屏幕。放不下指定客户区时停止，保留原窗口，不降档或移到主屏。

- 窗口位置由 `src/windows.py` 读取，`src/startup_resize.py` 按工作区和边框计算目标外框。
- 用 `tests/test_startup_resize.py` 验证负坐标副屏、缩放、小屏幕和原有输入前确认。
