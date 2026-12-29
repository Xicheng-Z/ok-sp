# 交接

入口为 exploration.lockbox.solve。已有任务取得窗口租约、确定唯一免费目标并进入转盘后，
传入 task、gateway、lease、native，按关键字提供 target_id、四位字符串 answer、check 和 opened。
check 在读盘、按键前与松开后核对接管、目标与许可。调用方应保留短暂的接管信号到下次检查。
opened 用奖励后的新画面单独核对同一目标已开。
solve 未自行注册为任务。没有这两项现场保障就不调用。不支持电网、撬锁或带消耗交互。

#819 暂停与取消回归先在旧版复现。原来持键时会进入默认等待恢复的 check_enabled()。
现在 80 毫秒按键期间使用 check_key_runtime，检查原生 F10、退出、暂停和任务禁用，
并保留租约、窗口和截止时间检查。持键期间不调用可能等待的任务或自定义检查。
合成键盘验证上述中断路径在下一次等待前松键、保留探索记录并拒绝重按。

共享待核记录原来只认 world 页的普通开箱。journal_parse 对 exploration 的 dial- 前缀限定
lockbox 页及四个转盘键，保留异常后的复核与归档，不更改普通箱规则。

本地复跑用 `python -m unittest tests.test_lockbox tests.test_chest_open tests.test_journal_parse tests.test_window_lease tests.test_f10_tap`。
107 项通过，架构检查 19 项通过。
个人版后台曾完成一只锁箱，分段到达并校准后自动转盘，奖励画面事后复核。原生实现只在本机
用两份去除底部的画面补黑到 1080p 验证初始盘面和首行两端数量，其他数位和完整操作用合成测试。
未验证主客户端连续帧实机、普通窗口前后台或不同缩放。
