# 日志和打轴小窗共用定位

- 从 `axis_overlay.py` 和 `log_overlay.py` 提取重复的系统隐藏恢复、物理坐标定位和无焦点置顶到 `src/overlay_window.py`。
- 保留各自布局、触发、刷新、异常停表和隐藏行为。用 `tests/test_log_overlay.py` 覆盖恢复后需要重绘的情况。
