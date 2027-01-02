# 多选设置回写

- 限定 `src/look/controls.py` 的 `Field._make` 多选分支和 `tests/test_look_desk.py`。回写直接使用 `Chips.changed` 提供的选中项。
- 保留原值类型、声明顺序和同名标签的选择行为，不改配置刷新、其他控件或翻译。
