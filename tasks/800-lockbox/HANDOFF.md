# 交接

入口为 exploration.lockbox.solve。已有任务取得窗口租约、确定唯一免费目标并进入转盘后，
传入 task、gateway、lease、native，按关键字提供 target_id、四位字符串 answer、check 和 opened。
check 要能随时拒绝接管、F10、目标或许可变化。opened 用奖励后的新画面单独核对同一目标已开。
solve 未自行注册为任务。没有这两项现场保障就不调用。不支持电网、撬锁或带消耗交互。

共享待核记录原来只认 world 页的普通开箱。journal_parse 对 exploration 的 dial- 前缀限定
lockbox 页及四个转盘键，保留异常后的复核与归档，不更改普通箱规则。

本地复跑用 python -m unittest tests.test_lockbox tests.test_chest_open tests.test_journal_parse。
个人版后台曾完成一只锁箱，分段到达并校准后自动转盘，奖励画面事后复核。原生实现只在本机
用两份去除底部的画面补黑到 1080p 验证初始盘面和首行两端数量，其他数位和完整操作用合成测试。
未验证主客户端连续帧实机、普通窗口前后台或不同缩放。
