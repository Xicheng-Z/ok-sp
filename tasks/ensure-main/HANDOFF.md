# 交接

ensure_main 复用 wait_until。主菜单和未知画面按 Esc，标题页优先处理，esc=False 只禁用返回键。
普通桌面复用 launcher 的新帧复核和点击保护。基类点击成功后等待 3 秒，重试由 wait_until 的超时控制。
子会话保留 TitleEntry 的独立输入与计次。现有业务未改用 ensure_main，#317 需同步后再接入。
验证使用 Windows 离线测试，未操作游戏。
