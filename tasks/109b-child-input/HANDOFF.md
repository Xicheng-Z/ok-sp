# 交接

- 下一步：开 PR 等待审查；需要授权的 Windows 实机按下方清单确认
- 记录时间：2026-12-23
- 分支与核对过的提交：`feat/split-b-child-input`，基于 origin/main cecb953；与含 #180 的 main 5b1da78 合并无冲突
- 一行状态：离线完成，未做实机验证
- 来源：#176（原 #109）的 a862057、bc38e86、a84ad31，作者 xuan06zyx；第一个提交取自原代码，其余提交是本方修复
- 已核实结论（真实 AgentClient 与 agent 代码经 TCP 复现，只模拟 Windows API）：
  - main 的 `click_client`（任务点击、领奖、标题）、地产领取、`training_scroll`、`hotel_scroll` 总会报「光标偏移」：
    移动后的复核没有带坐标，agent 便不确认光标到位。ESC 等按键、普攻按住和 `training_turn` 在 main 上可用
  - `AgentClient.call` 在断线或 15 秒超时后重发同一命令；点击可用后，丢失一次应答就会点两次
- 与 #176 的差别：
  - 未带入 `_ok_active_child_adapter`、`_call` 的切换序号检查（切片 C）和标题预留、回执（切片 E）
  - 输入命令经 `_send_once` 只发一次；结果不明抛 `InputUnclear`，确定未发送抛 `InputNotSent`
  - C 在 `_call` 加切换检查时须继续放行 `key_up`/`mouse_up`；E 的标题点击应使用 `_press_call`，
    并保留「点击结果不明也记为已点击」
  - 普攻按住不设坐标锚点（只与 #176 不同，与 main 一致）；任一核验失败立即松开，不等任务退出
- 跑过的检查与结果（Linux，限内存 Docker）：
  - 全量 plain：134 个文件 2428 项，跳过 322，失败 0；ok：2433 项，跳过 108，失败 0
  - 子会话、战斗、骑术、地产等模块同一进程运行：989 项，跳过 69，失败 0
  - 丢失一次应答：修复前点击、按键、滚动、拖拽、转向和地产各执行两次；修复后各一次并停止
  - 定向变异全部被捕获；其中「仅最外层松开」经变异证实多余，已删除
- 待验证：
  - `ChildSessionRuntimeTests` 只在 Windows 上运行；Linux 用模块替身试跑，剩余 7 项失败与 main 相同，都是缺少 Windows API
  - 实机：普通点击、标题点击、历练列表滚动、普攻长按、骑术组合键；长按时按 F10、切走窗口、手动按键后是否立即松开
- 已知限制：
  - agent 完全失联或宿主进程被强制结束时，按住的键无法由宿主松开
  - 按下命令在 agent 内停顿超过 15 秒时，可能在松开之后才生效并保持按住（main 相同，宿主无法处理）
  - `_send_once` 使用 ok-script 客户端的非公开成员；升级后由 `test_child_agent_transport` 报错，缺失时拒绝发送
  - 启动器的 `launcher_start`、`launch` 仍走会重发的 `client.call`，不在本切片范围，留给切片 F
