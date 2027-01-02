# 验证记录

- 基于主线 `36c13cf`。OK 3.0.26 的显式调窗按主屏居中。启动时仅对尺寸不符的副屏窗口，使用所在屏幕的工作区计算外框。
- 主屏沿用框架调窗，未指定尺寸时沿用原有尺寸选择顺序。调窗后仍须核对原窗口、客户区和连续新帧。
- 仅模拟了副屏位置、边框和 150% 缩放，未在实体双屏上测试。已开始游戏任务后框架自行保持尺寸的行为不在本次修改范围内。
- Windows Python 3.12 下运行 `python -m unittest tests.test_startup_resize tests.test_native_resize_contract tests.test_launcher_start`，188 项通过。
