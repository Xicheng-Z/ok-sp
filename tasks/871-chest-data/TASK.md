# 随包提供普通宝箱数据和灰度底图

目标：不逐箱标定就能自动开普通宝箱。本任务只做数据和资源，不改开箱、识别、寻路和输入逻辑。

维护者已决定：自己解包的数据、缩小成灰度的大地图底图可以提交仓库并随包分发。第三方点位表、彩色原图和其他贴图不在这个决定里。

## 要做到（拆成两个 PR，都从最新 main 建分支）

### PR 1 宝箱数据
1. `assets/exploration/chests.json` 整理成正式格式，补格式版本、摘要。体积可以继续精简。
2. 在 `src/daily_flow/modules/exploration/` 新增只读加载模块：加载校验、版本判断、按平面位置和半径查候选。版本不符、损坏、重复编号时拒绝，并给出玩家看得懂的原因。先不接入任何任务。
3. 生成工具按仓库规范放进 `tools/`，参考本目录的 `chest_data_draft.py`。原始资料只在维护者本机，云端跑不了生成，不要伪造结果。
4. `docs/map-resources.md`：改掉「解包配置表不得提交或分发」，写明可以分发整理后的精简数据。`tasks/community-route-recording/TASK.md` 里冲突的一句同步修改。

### PR 2 灰度底图
1. 复用现有资源格式和校验，把随包底图作为内置资源，玩家不用自己导入。已导入的本机资源继续可用。
2. manifest 里的 `source`、`license`、`redistributable` 按维护者的决定改正，并补上版权说明：素材版权归游戏方。
3. 所有分区保持 `supported: false`，等实机核对后再放开。
4. 更新 `docs/map-resources.md` 的底图条款，确认打包和发布校验清单包含这些文件，写明安装包增加的体积。

## 不要改
`chest_open.py`、`chest_watch.py`、`chest_view.py`、`chest_station.py`、`nearby.py`、`explore_run.py`、`chest_progress.py`、`journal.py`、`world_nav.py` 和 `src/tasks/`。由 #871、#875、#878 的认领人负责。

## 验收
单元测试覆盖正常加载、版本不符、损坏、重复编号、半径查询和边界。架构、循环导入、冷启动、发布打包测试和 Ruff 增量检查通过。PR 按模板写清证据等级和未测范围，不合并。
