# 国际服独立版冷启动（#1000 问题 1、2）

- 目标：游戏装在 `SilverPalaceGamesGlobal`、启动器在 `SilverPalaceLauncherGlobal` 时，能认出是国际服，并接受版本目录里的启动器。
- 范围：`launcher_readonly.py`、`game_start.py` 的安装目录判断，对应测试。
- 不改：签名核验、注册表读取、点击条件、国服和 TapTap、Epic 的判断。
- 不做：问题 3（显卡驱动提示自动点「忽略」），需维护者先定。
- 所需证据：报告人在国际服冷启动一次，启动器先开和后开各试一次更好。
