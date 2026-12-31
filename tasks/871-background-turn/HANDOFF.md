# 后台观察点校正镜头（#871）

仅供已核实平地上的水平校正。会移动角色，不能代替战斗瞄准、上下看、持物转身或贴墙原地旋转。没有改动历练、战斗、普通宝箱和相对鼠标驱动。路线文件里的 heading 不会启动它。当前没有任务默认启用。

## 接入

沿用同一宿主窗口租约、WGC、任务和定位器。需要 1920×1080、随镜头转动的小地图、比例 1.368 以及绑定在段末且有 heading 的 observe 停靠点。角度按地图正上方为 0°、顺时针为正。先核实观察键为右键、角色可自由走动、无持物和待处理交互。

```python
from src.daily_flow.modules.exploration.step_scene import read_observation, read_turn_scene
from src.daily_flow.modules.exploration.step_turn import BackgroundTurn
from src.daily_flow.modules.exploration.step_walk import StepView, walk_segment


def inspect(frame):
    resource, floor = live_context(frame)
    return read_turn_scene(frame, task, resource=resource, floor=floor).to(StepView)


def observe(frame):
    resource, floor = live_context(frame)
    return read_observation(frame, task, resource=resource, floor=floor).to(StepView)


arrival = walk_segment(task, native, lease, route, segment_id, tracker, inspect,
                       ready=ready, turn=BackgroundTurn(clear=clear_disk, inspect=observe),
                       timeout=120., max_steps=150)
```

- `inspect` 沿用普通行走判读。仅在观察点使用的 `read_turn_scene` 与 `read_observation` 会复核提示框上沿或右侧的单独招牌文字。必须没有 F 键帽，重新识别按键、图标和文字起始区为空才可通过。观察准星仍在时，疑似地图金边还会查上下两端和地图按钮。普通路线和开箱仍用 `read_scene`。`live_context(frame)` 独立核实当前资源与地面层，不能用路线预期值代替。观察中要求小地图和未锁定的观察标记，出现揭发、红圈、战斗、弹窗或交互就停。观察中可以保持右键，取帧前必须先松方向键。
- `clear_disk(resource, center, radius)` 在当前地图按像素核实整个圆盘同层、可走、净空充足。默认半径 40，包含让位、一次横移和松键余量。宿主可按现场确认的半径显式传入 `radius_px`（14 至 40），整个圆盘仍需核实。小场地先在中心验证观察，再按每次停步位置和 3 像素松键余量缩短动作。横移短于 0.4 秒或观察移动短于 0.12 秒时拒绝该步。调用方必须排除楼梯、边缘和动态障碍。与 `ready()` 一样，持键期间只查最新有效的缓存和授权，不能阻塞、截图或跑 OCR。资料缺失或过期时不能返回 True。
- 先按原规则双帧到站。在观察中反向让位，退出观察后用 A 或 D 带动镜头，每次松键后重新定位。首步最多 0.9 秒，后续参考实测转速，最多 1.35 秒。普通横移松键后等 0.90 秒，观察移动等 0.52 秒。每次最小进展为横移秒数乘 2.5°，最低 1°，最高 2°。连续两次低于该值或最多 18 次转向后结束尝试。只有场地与输入条件仍有效才尝试移回终点。两帧都在轨迹终点和停靠点 2 像素内，且各自角误差不超过 6° 才报告到达。
- 观察键和移动共用路段的时间与步数预算。接管、失焦、丢失窗口绑定、姿态异常或超限时释放按键并终止。失败后位置可能变化，必须重新定位，不自动重放。不调用桌面光标、窗口搬移或前台相对鼠标输入。

## 实机验证

Windows x64、Python 3.12、ok-script 3.0.26，1920×1080 无边框后台。实机使用宿主 WGC、窗口租约、LiveInput 和本分支 walk_segment。测试宿主用本机地形核对一处半径 14 地图像素的平地，用本机底图做全图与邻域两次 SIFT 匹配，交给原有 Tracker 连续确认。两次匹配使用同一张小地图。场地、定位器和测试脚本没有随补丁提供。主线 Matcher 在附近曾给出 ambiguous，还需由接入方验证定位覆盖。

在同一观察点连续左转、右转。两次均有离站超过 2.5 像素的实测位置和观察模式下的回程。每次到达后另等 0.75 秒，取得两张相隔至少 0.2 秒的新画面复核，结果如下。

| 方向 | 目标朝向 | 复测两帧朝向 | 两帧角误差 | 两帧回站距离（地图像素） |
| --- | ---: | ---: | ---: | ---: |
| 左转 | 94.76° | 98.00° / 97.95° | 3.24° / 3.19° | 1.82 / 1.79 |
| 右转 | 107.76° | 103.56° / 103.56° | 4.20° / 4.20° | 1.02 / 1.02 |

两轮结束后没有残留按键，前台窗口保持不变，起止读取的桌面光标坐标相同。另一次中断后，测试宿主重新定位并调用普通短步回到原站，复测偏差 0.53 像素。补丁不自动重放中断动作。

## 复查范围

`python -B -m unittest tests.test_exploration_step_walk tests.test_step_scene tests.test_input_compat` 可检查合成画面、方向、位置和输入释放。

待在带边框的普通窗口、持续移动前台鼠标、大角度和不同角色下复测。关闭镜头跟随、切回游戏和 F10 的中断仍需实机复查。不能从两次起止坐标推断全程光标都没动，也不能把本次结果外推到其他街区或非平地。
