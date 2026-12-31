# 后台观察点校正镜头（#871，待实机）

仅供已核实平地上的水平校正。会移动角色，不能代替战斗瞄准、上下看、持物转身或贴墙原地旋转。没有改动历练、战斗、普通宝箱和相对鼠标驱动。路线文件里的 heading 不会启动它。当前没有任务默认启用。

## 接入

沿用同一宿主窗口租约、WGC、任务和定位器。需要 1920×1080、随镜头转动的小地图、比例 1.368 以及绑定在段末且有 heading 的 observe 停靠点。角度按地图正上方为 0°、顺时针为正。先核实观察键为右键、角色可自由走动、无持物和待处理交互。

```python
from src.daily_flow.modules.exploration.step_scene import read_observation
from src.daily_flow.modules.exploration.step_turn import BackgroundTurn
from src.daily_flow.modules.exploration.step_walk import StepView, walk_segment


def observe(frame):
    resource, floor = live_context(frame)
    return read_observation(frame, task, resource=resource, floor=floor).to(StepView)


arrival = walk_segment(task, native, lease, route, segment_id, tracker, inspect,
                       ready=ready, turn=BackgroundTurn(clear=clear_disk, inspect=observe),
                       timeout=120., max_steps=150)
```

- `inspect` 沿用普通行走判读。`live_context(frame)` 独立核实当前资源与地面层，不能用路线预期值代替。观察中要求小地图和未锁定的观察标记，出现揭发、红圈、战斗、弹窗或交互就停。观察中可以保持右键，取帧前必须先松方向键。
- `clear_disk(resource, center, radius)` 在当前地图按像素核实整个圆盘同层、可走、净空充足。当前半径 40，包含让位、一次横移和松键余量。调用方必须排除楼梯、边缘和动态障碍。与 `ready()` 一样，持键期间只查最新有效的缓存和授权，不能阻塞、截图或跑 OCR。资料缺失或过期时不能返回 True。
- 先按原规则双帧到站。在观察中反向让位，退出观察后用 A 或 D 带动镜头，每次松键后重新定位。首步最多 0.9 秒，后续参考实测转速，最多 1.35 秒。两次未改善至少 2° 或最多 18 次转向后结束尝试。只有场地与输入条件仍有效才尝试移回终点。两帧都在轨迹终点和停靠点 2 像素内，且各自角误差不超过 6° 才报告到达。
- 观察键和移动共用路段的时间与步数预算。接管、失焦、丢失窗口绑定、姿态异常或超限时释放按键并终止。失败后位置可能变化，必须重新定位，不自动重放。不调用桌面光标、窗口搬移或前台相对鼠标输入。

## 验证边界

`python -B -m unittest tests.test_exploration_step_walk tests.test_step_scene tests.test_input_compat` 可在本地检查合成画面、方向、位置和输入释放。方向与速度范围取自独立版记录，移植版仍须实机标定。

实机应在有足够净空的普通窗口后台，用前台应用持续移动鼠标，分别核对左转、右转、回站位置和两帧角差。再试关闭镜头跟随、切回游戏和 F10，核对没有遗留按键、没有抢焦点或移动桌面光标。不能把发出窗口消息当成游戏执行成功。
