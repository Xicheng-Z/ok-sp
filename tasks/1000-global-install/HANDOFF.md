# 交接

- 分支 `fix/global-install-1000`，从 main 分出。
- 原因：国际服启动器把游戏装在旁边的 `SilverPalaceGamesGlobal`。`global_install` 只认启动器目录名，所以标题按国服认；启动器已打开时，也没有去查注册表，直接判为目录不符。
- 改动：`global_install` 加认 `GLOBAL_GAMES`（完整目录名）。这种目录的启动器从注册表取，核对签名后，接受根目录 `Launcher.exe` 或 `版本号/SilverPalaceLauncherGlobal.exe`。同时装着国服时不再算作两个候选。
- 已知：退出游戏时「一起关启动器」按游戏旁边的目录找，对这种安装仍找不到启动器，与原来一样，没有改。
- 未测：实机，没有国际服环境。
