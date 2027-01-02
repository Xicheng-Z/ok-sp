# 通用打轴时机控制

- 目标：用现有动作备注控制补能、等亮和防闪，保留手动接管和原文本格式。
- 关联：#704 讨论，未认领或关闭该提案。分支 feat/axis-timing-controls。
- 范围：axis_play、axis_sender、AxisTask、combat 的 QTE 入口，相关测试和说明。
- 验收：未满不预排，超时不由错误角色执行，长按不截短，手动接管可恢复。
