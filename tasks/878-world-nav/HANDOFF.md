# 交接：大世界公共导航（#878）第一阶段第 1 份

- 下一步：合入后做采集接入（下面「接入采集」），#879 合入后再做探索接入。实机由这两份验收。
- 分支：`feat/world-nav-878`，从 `b12c9b80` 分出。
- 状态：`world_nav.py` 已实现，只算决定，没有任务调用它。证据等级是合成测试。
- 阻塞：无。

## 接口

- `Nav(target, place, radius, deadline, route=, drift=, max_step=, allowed=, max_age=, patience=)`，长度都是 map_px。
- 松键时 `decide(now, fix, view, pushed=, stop=)`，返回 `Step`（方位、距离、落点、依据）、`LOOK` 或 `Result`。
- 按住走时每帧 `watch(now, fix, pushed, stop=)`，返回非 None 就松键。短步走不用它，改在下一次 `decide` 传 `pushed`。
- 依据：`SURVEYED` 在调用方给的已核实路段上，`STREET` 小地图上每一格都是看清的街道，`GUESS` 没有证据。默认不准 `GUESS`。
- `Detour` 是 `harvest_walk._Path` 的规则（米），找路仍用 `street_way.Way` 和 `street_map.plan`。`harvest_nav` 依赖本机资料且属于采集，没有引入；它的规划结果可以作为路线传入。

## 接入采集（第 2 份）会变的地方

- 坐标已相同：`world_nav` 内部的米 `(u, -v) × units_per_px/100` 就是采集现在用的全局米。
- `_Path` 换成 `Detour`，`frame` 换成 `view=lambda: street_map.read(frame())`。`lateral_stall` 留在采集，成立时调用 `Detour.hit()`。测试已这样替换：现有采集行走测试全过。
- 合成街区里只换 `_Path`，或把 `go()` 整个换成 `Nav`，逐帧位置和耗时都与现在相同（定位无断点时）。`go()` 换 `Nav` 须传 `allowed` 含 `GUESS`、`max_step` 至少 26（10 米）、`deadline` 240 秒，仍有四处不同：
  1. 到达要多看一张新画面。现在按住时扫过目标半径就算到，冲过头不再走回来；换后会走回来。
  2. 断开定位的时间不计入 6 秒换边，现在计入。
  3. 失锁、跳变、超时、方向相反由 `Result` 返回，现在抛异常。适配处要照原文案抛出。
  4. 定位轮次变化要重新核对两张。采集没有轮次，固定传 0 即不变。
- 留在采集：`follow()` 的 `Trail` 回线规则、翻越、取位过慢、换键 10 度余量、窗口和接管检查。
- `tests/test_harvest_walk.py` 中按异常文案和取样次数断言的用例，要靠适配保持，或随第 1 条改取样次数。

## 接入探索（第 3 份）

- 路段点作 `route`，`allowed=(SURVEYED,)`，与现在一样只走已核实路段。加 `STREET` 才会照小地图绕行。
- 用短步走法。松键等惯性停下（#879 为 0.7 秒）再取帧。`patience` 建议 20 秒，6 秒对短步太紧。
- 留在探索：冻结画面、镜头转动超过 20 度、位移方向差 55 度、`target` 提示、按键前再查定位剩余时间。

## 已知限制

- 绕行须在 `patience` 内比原来更靠近目标，否则换边。退出深死胡同要更久：合成的 16 米深口袋用 6 秒会报 `blocked`，12 秒能走出。采集现在也这样。
- 准许 `GUESS` 时，小地图找不到路仍会试着直走，与采集现在相同，由真实位移和次数上限停下。
- 小地图判色把路边或台阶认错时，`STREET` 也会错，最终仍以真实位移为准。
- 一张定位跳变就结束，不等它恢复。
