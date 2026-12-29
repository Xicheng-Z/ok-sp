# 白银之城助手 2.3.0 独立源码

Windows x64，TapTap PC 客户端。此目录是独立实现，入口、依赖和数据均与仓库主程序隔离。请在单独的 Python 环境中试验，避免同时运行两套控制任务。只在符合游戏规则和授权的情况下使用。

## 后台模式

- `bg_capture.py` 用 Windows Graphics Capture 按窗口句柄取帧。核对进程、客户区和帧时间，拒绝旧帧、黑屏和最小化窗口。
- `background.py`、`bg_pointer.py` 和 `compat_tabs.py` 将按键、滚轮及点击发往原游戏窗口。处理菜单时检查前台窗口、指针、焦点与鼠标捕获，发生变化就中断。后台路径不接管桌面指针。
- `menu_shield.py` 针对单屏全尺寸无边框游戏，短暂平移被遮挡的游戏窗口，让按钮与静止指针对齐。部分遮挡时临时保留游戏画面，退出时恢复原位。此方式受桌面布局、权限和游戏版本影响，强制终止进程可能导致窗口未复位。
- `resumable.py` 和 `atlas_job.py` 处理暂停、停止和恢复。按 F9 请求停止。任务执行前请保持游戏展开并用其他窗口遮住。未设置客户端目录时不能匹配游戏。若游戏要求管理员权限，某些控制任务会触发 Windows 授权提示。
- `assistant.pyw` 是另一个**前台**入口，使用桌面输入。请勿将它当作后台模式使用。

## 其他入口

- `chest_run.py`、`chest_routes.py` 和 `atlas_cv.py` 实现小地图定位、A* 规划、记录受阻位置、有限改道、开箱前复核和奖励凭据。平面路径不能证明楼层或实际可达性。
- `atlas_guide.py` 提供机关指引及锁箱线索。到达与解谜完成分别记录，尚不支持自动完成所有机关。
- `today_run.py`、`ash_flow.py`、`growth.py`、`party_plan.py` 涵盖日常、战斗、指定角色养成及配队。启用实际控制后可能消耗游戏中的经验书、精力和盎司。默认角色名单留空，请自行在配队页设置。
- `silver_api.py` 是本机 Python 队列，`api_cli.py` 和 `silver_http.py` 提供命令行与可选的回环 HTTP 服务。详见 [API.txt](API.txt)。`SilverStart.cs` 为可选 Windows 启动器源码，直接用 Python 运行时不需要编译。

## 离线检查

在此目录用 Windows PowerShell 和带 Tk 的 Python 3.12 或 3.13 运行。下列测试不需要打开游戏。缺少地图或实机样本的测试会跳过。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -v
```

地图浏览和任务队列需要另行准备 [Gucia Library](https://github.com/Mercynuonuo/gucia-library-map) 资料。请核对该项目及素材的许可。以下首条命令会联网取得指定版本的文件，保存在本地，后两条命令只做预演。

```powershell
.\.venv\Scripts\python.exe -X utf8 map_fetch.py
.\.venv\Scripts\python.exe -X utf8 api_cli.py run ChestRun
.\.venv\Scripts\python.exe -X utf8 api_example.py
```

使用 `python explorer_app.pyw` 打开任务中心，`python bg_app.pyw` 打开后台面板。将环境变量 `SILVER_PALACE_HOME` 设为包含 `SilverPalace/Binaries/Win64` 的游戏安装目录。后台对齐在 1920 × 1080 单屏无边框环境标定过。账号切换时请隔离本地存档。

## 素材与限制

本次仅提交源码、说明和可公开的测试。没有附带游戏画面、识别模板、地图、个人进度、账号配置、密钥、运行时或已编译程序。缺少模板时，相关画面判断和控制流程无法完整运行。不要用空白图代替模板。

- 基础识别需要本地标定的 `menu.png`、`chat.png`、`task.png` 及对应的 `_live.png`，日常与启动另需 `claim.png`、`tier.png`、`session_label.png`。
- `chest_key.npz` 需有交互按键、提示文字和奖励图标的裁图，字段为 `key`、`label`、`gem`、`coin`、`rep`。其余养成与日常专项模板参见相应模块。
- 地图、角色及游戏素材权利归原权利人所有。后台消息时序参考 [MaaFramework](https://github.com/MaaXYZ/MaaFramework) 的公开实现，配队建议参考 [Silver Palace Companion](https://spcompanion.com/zh-cn/builds/)。运行使用本地 OpenCV 和 RapidOCR，不接入云端模型。
