# 大世界公共导航（#878）第一阶段第 1 份：规则和结果

- 需求方：维护者，Part of #878
- 目标：采集（#873）和自动探索（#871）共用的导航决定。只算下一段往哪走、走多远，或以什么结果结束。不发输入，未接入任何任务。
- 执行者（负责 HANDOFF.md）：yyan160
- 文件边界：`src/daily_flow/modules/world_nav.py`、`tests/test_world_nav.py`、本目录。需要登记分层时才改 `tests/test_architecture.py`。
- 不做：改采集和探索的现有文件、按键、转镜头、传送、跨区、换楼层、路网保存和上传。
- 先读：`harvest_walk.py`、`street_map.py`、`street_way.py`、`harvest_nav.py`、`exploration/step_walk.py`、`exploration/locate.py`，以及 #878 的评论约定。

## 约定

- 坐标是 `map_px` 浮点 (u, v)，向右、向下为正；附 resource_id、coord_version、region_id、floor、units_per_px。版本或楼层不一致、楼层未知时停止。首批只走 ground。
- 到达半径、时限、现场检查和可用动作由调用方给。到达要两张连续新画面都在半径内且同层。
- 结果分 `arrived`、`blocked`、`lost`、`aborted`，附原因、实际路径、最后可信定位（时间、楼层、轮次）。
- 受阻按真实位移判断。先停，再有限次换边或绕行。失锁先停，不沿旧方向走，也不记成封路。
- 可通行信息只来自本机：实时小地图读到的街道、已核实路段。未知不等于可走，写明依据。
- 公共层不导入采集、探索的任务和配置，不按任务名分支。

## 验收

- 合成街区：直线、墙挡住要绕、死路、门洞窄、来回摆动、定位跳变、断帧恢复、楼层变化、超时、调用方中止。
- 采集现有的行为能用同一套规则表达；写明接入时会变的地方。
- 证据等级：合成测试。实机由后两份 PR 验收。
