# 采集和跑图漏认一张先重看

- 目标：点图钉、点「快速移动」、拖图和采集走路时，单张画面没认清或取位慢一次，先停手或松键重看，不停掉整轮。
- 文件边界：`gather_travel.py`、`atlas_travel.py`、`harvest_walk.py`、`material_walk.py`、`src/estate_live.py` 的 `run_route_action` 和对应测试。
- 验收：弹出别的页面、地点或位置真的变了照旧停下。断线前后的画面不算连着两张。F10、玩家接管、失焦和总超时不变。
- 所需证据：合成测试，加实机点图钉和走路各一次。
