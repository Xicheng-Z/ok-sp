# 恢复经典模式前复用主页判断

战斗、历练和一键日常收尾时，`battle_mode.ensure_simple` 用任务的 `main_page(frame)` 在同一帧复核大世界或主菜单。保留弹窗、战斗、窗口和接管检查。

范围限于 `src/daily_flow/battle_mode.py` 和 `tests/test_settings_page.py`。用合成画面验证两个起点的操作顺序，页面判断冲突时不得发送输入。
