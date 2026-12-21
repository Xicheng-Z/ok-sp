# 子会话运行（Windows Child Session）

本功能把游戏放进 Windows 子会话，由子会话内的项目 agent 截取游戏画面并发送键鼠；宿主 ok-sp 只做识别、任务调度和结果核验，宿主桌面不发送游戏键鼠。

> 状态：代码、离线替身测试和**真实子会话内的启动、首帧及连续 WGC 画面**已验证；启动后的标题画面自动进入点击已实现，并用真实截图 OCR / 离线替身测试覆盖，尚未完成真实子会话内的点击与转场实机验证；其他实际键鼠输入、游戏到账、RDP 只读/断线重连和不同 Windows 版本仍待人工核验。涉及真实账号的领奖等操作请先人工确认。 本轮 #109 离线新增：仅显式启动后的可信自动进入使用有界退避同窗恢复请求；不会关闭其他窗口或模拟键鼠抢焦，恢复仍需新帧复核；未做本轮实机验收。 #109 重写为框架优先：复用 ok-script 3.0.26 原生 Input.bring_to_front/_blocker/PID-HWND 判定与重试循环；仅局部子类覆盖 `_clear` 去掉第三方弹窗关闭/Alt 合成/置顶凸起等副作用，并以能力握手保护旧 agent。

## 启用

- 无参数启动直接打开主界面，可在截图方式中选择 WGC 或 ChildSession。`--child-session` 指定初始选择为 ChildSession；切换前先停止正在执行的任务。切换失败时解除旧驱动绑定，可重新选择同一目标重试。
- 普通桌面沿用主线主窗口和前台连接流程，打开助手不会启动游戏。点击开始时，WGC 使用主线的前台启动步骤；ChildSession 交回 ok-script 原生 StartController。活动模式由 DeviceManager 判断，子会话运行时不触发宿主自动重连。CLI 任务编号和已移除任务的处理沿用当前主线。
- 需要原宿主窗口选择/绑定、WGC 采集、前台键鼠与 `start_exe=False` 行为时，显式传入 `--no-child-session`：`ok-sp.exe --no-child-session`（源码入口为 `python main.py --no-child-session`）。`--child-session` 与 `--no-child-session` 同时出现属于冲突，会在启动任何路由前拒绝。
- `-h`/`--headless` 无任务时直接使用宿主 WGC，不弹出选择框；指定 `-t`/`--task` 时仍走任务入口。`--tools` 和非空 `OK_SP_GAME_EXE` 保留诊断入口。显式 `--child-session` 与诊断或无界面参数互斥。Windows 提权重启保留 `--combat`、`--activities` 等原始参数，启动框架前移除项目开关。
- **打开 ok-sp（无论默认、带 `--child-session`，或普通模式）都不会自动登录/启动子会话，也不会自动启动 agent 或游戏**。需要进入子会话时，由用户在「Child Session」页手动点「Start」；或在游戏已进入子会话且 agent 就绪后，手动运行任务时按下方说明连接。手动 Start 连接就绪且 agent 为管理员后，会按下面说明的受保护流程启动一次游戏；若想连游戏也手动启动，把 Child Session 栏设置里的 `auto_start_game` 设为 `false`。取得游戏画面后按运行栏执行任务。
- 需要 Windows 已开启子会话支持，且宿主程序与子会话内 agent 能使用管理员权限（agent 通过框架启动器在子会话内提权）。已保存的 Windows 登录凭据由上游框架的 Windows 凭据管理器读取；本项目不读取、不记录、不提交凭据。
- 游戏可执行文件默认由框架从设备配置解析。若没有已知路径，可设置环境变量 `OK_SP_CHILD_GAME_PATH` 为完整路径；文件必须存在且文件名必须为 `SilverPalaceClient-Win64-Shipping.exe`，否则程序在准备阶段报错。
- 直接启动客户端 exe 没有官方启动器下发的短时 `-Key` 参数，客户端会很快退出。子会话模式的「开始游戏」改为在原官方启动器里点击已经确认的「开始游戏」按钮；启动器未打开时先按 `Launcher.exe` / `SilverPalaceLauncherCN.exe` 规则查找并打开，也可用 `OK_SP_CHILD_LAUNCHER_PATH` 指定官方启动器。启动按钮只有在启动窗口唯一可验证、位于前台、按钮未被遮挡且没有人工按键时才点击；显示「游戏运行中」或「设备校验中」时不会重复点击，也不会改用裸 exe 绕过校验。检测到多个匹配的启动器窗口或某个候选窗口身份无法读取时，会拒绝继续检查/点击并提示先只保留一个启动器窗口，绝不按 `EnumWindows` 的任意顺序选一个点击。
- 当前只开放 1920×1080。客户区必须可见、非最小化、无黑边且为受支持的 16:9 尺寸。
- 新进入游戏后若仍在静态标题/公告画面（「白银之城」等实际OCR标题变体、右侧公告/设置/登出/修复/退出等菜单按钮以及底部版号/版权/适龄提示/版本文字），运行前台游戏任务前分两阶段在子会话内进入：**① 静态标题唤醒（仅未出现开始提示时）**。绑定有效游戏 PID 与窗口后，须在限定时间内取得连续两张采集时间戳严格递增的新鲜静态标题帧，且明确识别到右侧菜单锚点≥2、底部版号/版权等法务锚点≥1、标题或足够菜单锚点；OCR 白名单严格按真实版面区域（标题中央上部、右侧竖排菜单、底部居中版号/版权、右上年龄提示/顶部评分、底部版本号）与归一后**完整文案**匹配——菜单仅精确「公告/设置/登出/退出/修复/注销」，标题仅已知实际 OCR 完整变体（白银之城/白钱之城/银之城/白银城/钱之城/银城）且位于标题区，法务仅完整版号 ISBN 行与完整著作权人/出版单位行、年龄仅「适龄提示」或 12+/16+/18+、版本仅完整 `版本号：1.0.0.36`；任何子串、叠层问句（如「是否退出白银之城？」）、截断/扩写文案或整串文字出现在异常区域均拒绝唤醒；按钮被遮挡无 OCR 菜单字导致锚点不足同样拒绝。所有非空框必须通过该分类，无未知弹窗文字/不明页面/提示候选；固定历史实测唤醒点 `(960,660)` 不落任何文字框（含安全边距）且预探针确认前台、落点未遮挡，才允许独立发送一次唤醒点击。唤醒与提示确认各自使用同进程原子 PID/HWND 预留和独立 receipt。有效 `CLICKTOSTART` 提示仅在绑定后按 PID+HWND 锁存：一旦见过一帧合法提示，即使它消失、该轮超时且没有点击/预留，后续调用也不得回落唤醒；绑定前其他窗口的 seed 不作可点击证据也不为当前窗口锁存有效提示。唤醒预留在同一 adapter 锁内复查已见提示锁存及现有确认 pending/entered，发现即拒绝，防并发回落。**② 可交互提示确认**。唤醒后等待连续两张新鲜严格递增、中心稳定（≤8px）、唯一高置信（≥0.90）且仅大小写/空白归一后精确为 `CLICKTOSTART` 的实际 OCR 提示框；若首帧/绑定后已有合法提示则直接进入确认、不再唤醒；只在稳定后点击**最新一帧提示框的实际中心**（例如离线实测有提示文字框约 x750–1169、y752–773、中心约960,763；代码不硬编码提示框，仍按实际 OCR 框计算），不回退固定提示点。提示缺失、重复/过期时间戳、异常、中心漂移、干扰或遮挡会重置/停止；两阶段各自有界（提示等待8秒），超时零点击该阶段。唤醒 RPC/提示 RPC 失败、被遮挡、F10/任务取消、前台/窗口身份变化均不重发不追加；同 PID 已唤醒阶段不再重入唤醒，同 PID 已确认点击进入原 pending 等待不重发，新 PID（游戏重启）重新取证。**若唤醒后下一张新鲜帧已离开静态标题（进入大世界/主界面/加载等非标题画面），不再发送确认点击**，改走原有进入验证（连续两张新鲜帧确认大世界或主菜单）并核验身份；已有合法 `CLICKTOSTART` 时直接确认无需唤醒。主界面/游戏 HUD 已识别时零标题输入；标题阶段只对前台游戏任务生效（只读预览/诊断不点）。点击后等待两帧连续确认项目已识别为大世界或主菜单，再把画面交给任务；加载期间或超过 300 秒仍未确认时停止任务，不在加载画面或未知画面继续盲点。若同一进程进入点击已发出但尚未确认进入，再次运行任务不会重复点击、也不会在标题/加载画面直接开始任务：会先等待连续两帧确认大世界/主菜单，确认后才继续执行任务；若 300 秒内仍未确认，会提示本次没有重复点击且任务未开始，需确认游戏已经进入后再运行。该能力的两阶段判据、失败不重发、同阶段不重入与换窗停止由离线假帧/纯桩验证；真实 `CLICKTOSTART` 提示出现时延、唤醒后转场和游戏到账仍待实机独立核验，不把离线假 OCR 框当作真实坐标证明。
- 宿主 GUI 必须以管理员权限启动；普通 PowerShell 启动的进程为 Low/非提权，RDP 连接会在客户端超时并报 516。该错误不是密码失效，安全日志中也不会出现登录失败。若需要用 PowerShell 启动，请先以管理员身份运行 PowerShell。


### 子会话启动后的自动进入（不依赖普通任务）

- 用户在 Child Session 页手动点「Start」或通过任务启动信号明确同意后，后台 `ChildSessionAutoGame-<session>` 工作线程接管启动：新开游戏由受保护官方启动器启动；已连接且已有游戏窗口时**跳过启动器，不因 `window_info.exists` 提前退出**，直接只读识别现有画面，再决定是否进入。整个过程不阻塞 GUI 线程，也不要求先运行普通任务。 显式启动后，前台等待先通过 `ok_focus_capabilities` 握手，仅在策略为 `native_no_side_effect_v1` 时按退避间隔有限次请求 `front`（旧版或不支持该策略的 agent 立即安全停止）。`front` 请求可能早于 `ok_probe`，agent 会先核验会话和游戏窗口身份，再将窗口置于前台；不关闭其他窗口、不模拟键鼠。
- 背景循环每次取 `client.frame()` 新帧并调用现有 OK OCR（`ocr_lib('default')`）读只读文字；标题判定必须组合右栏菜单/版号或版权锚点≥2 且标题变体（含现场实测 `i之城`）或足够右栏菜单，兼容 `16-` 等适龄/评分 OCR 变体；把 `CLICK TO START` / `CLICKTOSTART` 仅大小写空白归一后精确词识别为提示；`CLICK` 等单词残缺、未知弹窗文字、纯加载/着色器文字都不算标题也不会触发点击。
- 已确认标题且尚未消失时，通过子会话原生 `ChildInput.click_client('auto_center', (960,540), guard)` 按**动态客户区中心**点击（逻辑1920×1080 对应实际960,540；其它支持尺寸按比例例如1600×900→800,450）。首次可立即点；同一轮后续每次点击距离上次至少2秒，约每2秒一次。无论静态标题还是已出现 `CLICK TO START` 都只点中心，不改点提示文字框，不调用旧固定首击唤醒路径。
- 无效、低置信度（<0.90）、几何越界、重复/歧义或不在安全区的 `CLICKTOSTART` 提示候选不算无害提示，会使该帧不再被视为可点击静态标题（`invalid_prompt/unknown`），绝不授权中心点击；有效提示消失、转场/未知帧、或**点击后出现 frame None（无新帧）**均立即永久停止输入并 `break` 到只读 HUD 确认，不再因 continue 回主循环而点击后续标题帧。仅未点击前遇到 None/着色器/加载帧才继续只读等待。HUD 确认真实注册于项目 `assets/templates` 的五个模板名（`sp_auto_hud_h/tab/j/esc/alt`，与 `battle_mode`/`pc_ui` 同一区域阈值），`FeatureSet` 懒加载后经 `unique_hit` 只读校验；若模板缺失/不匹配还以同帧 OCR 多标签兜底（至少三个不同显式 HUD 词如任务追踪/地图/背包/角色/UID 等，低置信度噪声不计），模板或 OCR 任一确认即只读成功。超时未确认返回失败且不再点击，绝不回落旧唤醒/确认点击。若一开始已识别为世界 HUD（模板或OCR兜底）则零输入直接成功；启动前着色器编译/资源加载/黑帧/未知帧允许只读等待（总体受工作线程超时 AUTO_ENTRY_TIMEOUT（现为2400s）约束），期间零点击。 #109 将绝对上限显著延长为：`AUTO_ENTRY_READY_TIMEOUT=360s`、`AUTO_ENTRY_HUD_TIMEOUT=360s`、`AUTO_ENTRY_TIMEOUT=2400s`、`TITLE_LOAD_TIMEOUT=300s`、`CHILD_START_TIMEOUT=360s`；显式启动的前景等待在360s时报告超时后进入 120 秒恢复宽限期（`AUTO_ENTRY_RECOVERY_GRACE`），期间若前台仍未就绪，可按原退避和次数上限继续请求 `front`，恢复仍需 `ok_probe` 同一 PID/HWND/session 和全新帧，最多 `AUTO_ENTRY_FOCUS_MAX_ATTEMPTS=12` 次、退避 `(2,5,10,20,30,60)s`，绝无无限重试。
- 取消/断连/会话变化（`_auto_entry_cancelled`：页面 disposed、view 不再连接、Windows 子会话 ID 变化）、每次哨兵 `ok_probe` 检查的 PID/HWND/session 不一致、探针异常、前台/点被遮挡/manual/F10 等 guard 拒绝、窗口尺寸或驱动身份变化都会立即停止，绝不重复补点；同一 adapter 只允许一个活动 worker（全局锁 + `_ok_auto_entry_active`），重复 worker 返回 busy；worker 活动期间普通任务的 `maybe_enter_title_for_executor` 钩子跳过以避免标题点击并发，完成后恢复原 `ensure_title_entered` 普通任务保护，不改原提示双帧/唤醒预留/同PID不重发逻辑。 `front` 仅由显式启动自动进入启用：agent 拒绝不受信会话、停止锁、人工按键、窗口不唯一/身份或标题/类/exe 不符；对已验证的同一游戏 hwnd 复用原生 `Input.bring_to_front` 及其 `_blocker`/`FRONT_ATTEMPTS` 巡检，局部子类只覆盖 `_clear` 为最小无副作用策略（只对目标调用 SetForegroundWindow，不关闭第三方弹窗、不按 Alt/键鼠、不置顶 BringWindowToTop）。宿主先 `ok_focus_capabilities` 核对 `command=front/focus_policy=native_no_side_effect_v1/session`，旧 agent 不支持即停止且不发 front；成功回执不等于恢复，宿主下一轮 `window_info`/`ok_probe` 必须重新确认，恢复前旧 OCR/提示锁存全部丢弃，仅新帧可点击；取消/身份变化零输入停止。
- 自动进入轨迹脱敏记录在 `adapter._ok_auto_entry_last_trace`（code/clicks含时间与实际中心/prompt_seen/frames/标题帧数；不记录原始OCR/帧/账号）。纯桩离线覆盖节奏、中心点、提示持续点击后消失停手、HUD未确认只读超时、已世界零输入、着色器等待、弹窗/非词拒绝、取消/探针失败/身份变化零点击、独占与任务钩子互斥、新游戏/现有窗口启动接线。实际启动器、真实OCR、真实子会话点击及HUD到账仍待实机独立核验，不声称已实机运行。 #109 假时钟补测见 `T80ColdStartFocusAndRecoveryTests` 与 `FocusGameWindowTests`（有界退避、慢加载、失焦恢复、停止锁/取消/身份变化、最大尝试和超时零输入）；均为离线替身，不代表实机通过。

## 安全边界

每个输入前，宿主驱动向子会话 agent 发送只读 `ok_probe`；agent 不激活窗口、不移动鼠标、不发送输入。宿主校验并通过后才会下发输入：

- 子会话中存在且只存在一个窗口匹配（exe、窗口类、标题）；当前目标 hwnd 必须匹配，标题必须为 `SilverPalace`（去除尾部空白），exe/class 必须与项目配置一致。
- 窗口可见、未最小化、客户区尺寸受支持；前台 hwnd 必须等于目标 hwnd，且 agent 具备管理员权限；会话 id、agent pid、游戏 pid、exe、class、标题、尺寸任一变化即停止。
- 点击前在子会话内移动光标后重新探测：光标必须精确位于目标客户区点（或允许的归中容差），落点不能被其他窗口覆盖，鼠标必须位于游戏客户区内。
- 每次输入前读取子会话内键盘/鼠标键状态：除本驱动通过 agent 正在按住的键/按钮外，任何其他按下（含手动 E/Q/鼠标、左右 Shift 等）都会停止并锁定；F10 是独立紧急停止，宿主端和子会话端都检查。标题画面的一次进入点击同样经过窗口身份、前台、遮挡、光标落点和手动按键检查；检查不通过则不点击并停止任务。
- 宿主端也检查 F10，因此即使宿主焦点在 RDP 视图或子会话失去前台，也能触发停止。
- 失焦、窗口消失、最小化、agent 输入报错或未知探测结果都会锁定安全停止，不会自动重新激活窗口或重试输入。下一个任务启动时才清除上一任务的锁存，并立即重新检查 F10/前台/键状态。
- 输入异常时宿主会尽力发送释放（`key_up`/`mouse_up`）；任务销毁、驱动销毁或按住循环因暂停/手动键/F10 中断时释放本驱动已按住的键和按钮。
- 子会话 agent 在子会话内对点击/键盘/鼠标动作做同样的前台、最小化、目标点遮挡和人工按键检查；错误返回 `not sent:` 前缀，宿主不吞错并停止。
- 任务互斥继续复用 `acquire_window_lease()`、`ActionJournal` 与地产 `configs/estate-pending.txt`。地产 `BONUS`/`INCOME` 先落盘 pending 再点击；确认必须匹配；已有待核记录时驱动创建即被拒绝。
- 不读取游戏内存、不注入游戏进程、不修改网络封包；仅通过子会话 agent 的 WGC 截图与标准键鼠事件工作。

## 实现位置

- `src/child_session_runtime.py`：宿主适配器（`ChildSessionAdapter`，以及普通/地产两个前台驱动）、窗口/采集补丁、`ok_probe` 校验、按键/焦点检查、官方启动器启动路径与 `prepare_device_manager()`。
- `src/child_session_agent.py`：子会话内 agent 包装脚本。复用框架 agent 的协议、WGC 捕获和启动辅助模式；增加严格前台检查、人工键检测、错误释放、`ok_probe` / `ok_clear_stop` 命令，以及只读 `launcher_info` / 受保护的 `launcher_start`；原生 `front` 命令由局部 `FocusPolicyInput(Input)` 子类承接：继承上游 `Input.bring_to_front`/`_blocker`/重试，只覆盖 `_clear` 为无副作用策略（不关第三方弹窗、不合成键鼠、不置顶其他窗口；仅对可信会话已唯一验证的同一游戏窗口请求 SetForegroundWindow）；另提供 `ok_focus_capabilities` 握手，旧 agent 不支持时宿主不下发 front。WGC 捕获生命周期固定在持久 STA 线程，避免首帧请求时 COM 断开或进程崩溃；UIAutomation/comtypes 也固定在独立持久 STA 线程，避免在 socket 线程初始化和反初始化后留下悬空指针、空闲时在 `_ctypes.pyd` 崩溃。代理构造时对可信实例把框架原本启动的 180 秒清理入口原位替换为精确名单守护（不可信实例置为空操作，不回落原生清理）；仅沿用上游 `run()` 已调度的一次启动清理线程，`serve()` 结束或退出/重启时在 finally 仅停止并回收该有界线程。**不启动持续 watcher、不做清理后延时接管，也不恢复已被撤销的巡检。**
- `src/child_session_guard.py`：精确名单守护的独立实现（不改框架文件、不注册计划任务、不改系统启动项）。只接受 `trusted_child_session` 验证的当前代理：会话整数≥2、非活动控制台、子会话探测为真、当前进程确在该会话。启动快照仅为配置 `close_apps` 中经规范化、排除保护名与自身后的精确进程名集合；`TranslucentTB.exe`、`clash-verge.exe` 与其余全清单逐项处理，不扩展前缀/家族/后代，不事后更新清单。每个候选先按会话筛选并重开核对名称、创建时间，杀前再次`verify`信任、取消状态及会话/名称/创建时间复核；未知、失败或消失均跳过。只在启动窗口内工作：`STARTUP_CLEANUP_SECONDS` 默认 180 秒绝对单调截止，`STARTUP_CLEANUP_INTERVAL` 默认 2 秒；同一截止传给快照枚举、候选打开与终止前检查，慢枚举/慢身份读取/慢终止返回后即停，不再打开或终止后续候选，等待按剩余预算截断。退出事件、`stop_startup_cleanup`、信任丢失或截止到期即停止，无原生清理后备；**没有持续 watcher/延时清理**。**边界**：此守护只作用于当前可信子会话中的精确同名进程；仅覆盖启动窗口内的清理，窗口之后迟到自启、以及应用在启动瞬间已完成的单实例唤醒/唤醒宿主同名实例不会被本守护撤回；不证明宿主或其它会话中的进程不受影响；不修改系统设置、任务计划或框架安装目录。旧 `sweep` / `_close_configured` 供独立哨兵/历史参考，不在本代理实际接线路径。 180 秒从该 Agent 启动清理时起算，不是从 Windows 登录时起算；在同一子会话内重启 Agent 会重新开启这个窗口。
- `src/child_session_paths.py`：把宿主与子会话 agent 的端口/令牌状态文件放到项目目录 `.child_session_state`（可用 `OK_SP_CHILD_STATE_DIR` 覆盖）；宿主和 agent 的 `_install()` 都只调用同一个 `configure()`，agent 不会再覆盖成固定目录，因此设置自定义目录时双方读写同一路径。该目录已加入 `.gitignore`，不提交。
- `src/child_session_runtime.py`：打开 ok-sp 时不再触发框架的子会话自动连接（禁用 `_maybe_auto_start` 的上游自动登录）；只有用户手动点「Child Session」页的「Start」（或显式运行任务触发连接）才记录一次性连接同意。手动连接就绪且 agent 可用后，同一会话只自动启动一次游戏（不覆盖显式开始/运行任务的进度、不重复拉起；`auto_start_game=false` 可关闭）；子会话启动路径在已有高权限 agent 时同样先查询官方启动器状态，必要时通过受保护的按钮点击启动游戏。启动等待上限延长为 `CHILD_START_TIMEOUT=360s` 并在结束后恢复原值；启动窗口等待超时只做一次已有高权限游戏窗口的只读恢复，不重复点击启动器。在 `TaskExecutor` 准备一次性任务前调用标题画面识别与受保护点击，等待确认大世界/主菜单后才把控制交给任务。`AUTO_ENTRY_READY_TIMEOUT=360s`、`AUTO_ENTRY_HUD_TIMEOUT=360s`、`AUTO_ENTRY_TIMEOUT=2400s`、`TITLE_LOAD_TIMEOUT=300s` 均是有界绝对上限；显式启动自动进入的前景失焦先经 `ok_focus_capabilities` 核对，再仅以有限退避请求原生 `front`（最多12次）；agent 局部子类复用 `Input.bring_to_front` 但将 `_clear` 最小化为无副作用（不关其他窗口、不合成键鼠、不置顶窗口）；旧 agent 不支持即安全停止。恢复后仍需新探测和新帧复核，超时宽限结束即停，不无限重试。框架安装目录不被修改，全部通过进程内钩子完成。
- `src/config.py`：`build_config()` 默认不包含 `child_session`。
- `src/windows.py`：`connect_unified()` 只配置宿主 WGC，框架追加一次 ChildSession。默认宿主禁用直接启动游戏 exe；`connect_child_session()` 指定初始 ChildSession 并启用启动能力。
- `main.py`：无参数 GUI 直接调用 `connect_unified()`；图形模式 `--no-child-session` 走 `choose(allow_child_session=False)`，无界面模式走 `connect_host_only()`。
- `src/daily_flow/modules/combat.py`：子会话模式下鼠标/键盘与控制检查全部经由 adapter，不再对子会话 hwnd 调用宿主 `win32gui`/`pynput`。
- `src/daily_flow/modules/riding_input.py`：骑术手动键守护仅在子会话模式读取子会话 agent 的按键状态；普通宿主模式保留原有 `GetAsyncKeyState` 拦截列表（不把子会话用的 E/Q、鼠标侧键或 F10 扩展进普通模式）。普通模式如由框架设置为停止热键的 F10 仍按框架原有机制处理；本项目没有额外新增普通骑术的 F10 拦截。
- `src/tasks/AutoEstateTask.py`：子会话不查询宿主进程完整性；改为报告子会话身份、窗口尺寸和 agent 权限。

## 离线验证

`tests/test_child_session_runtime.py` 使用替身 agent，无真实键鼠/窗口/游戏：

- 默认配置不变；显式 `child_session` 配置及仅 1920×1080 接受。
- 点击坐标映射、先移动后 `guard()` 再点击；目标白名单与越界拒绝。
- 前台丢失、多窗口、隐藏/最小化、权限、分辨率、程序/类/标题变化均在输入前停止。
- 手动键、鼠标键、F10、agent 错误和锁存停止；失败的下发会释放已按住状态；暂停/销毁释放键。
- 骑术手动键守护在子会话模式下只使用 agent 状态；地产 pending 落盘、确认和已有锁保护。
- 标题画面识别（真实截图 OCR 替身、黑帧/加载帧/不完整文字拒绝、已知 HUD 优先）、前台拒绝/遮挡/手动键不点击、点击已发即按 PID 记一次（转场超时后同一 PID 重跑不重复点击）、待进入状态再次运行任务会等待并仅在确认大世界/主菜单后继续、等不到时明确提示且不开始任务、无法确认 PID 时拒绝继续；新 PID 可重新进入。点击后至少两帧确认大世界/主菜单、超时停止且不盲点。 #109 专项：假时钟覆盖慢启动超过旧上限后成功、显式启动失焦经能力握手与原生 front 有界退避恢复且只接受恢复后的新帧、取消/身份变化立即零输入、达到最大尝试和恢复宽限后停止；纯替身 test 不代表实机结果。
- 自定义 `OK_SP_CHILD_STATE_DIR`：用独立子进程运行真实 agent `_install()`，确认宿主和 agent 实际读写同一个自定义目录，默认项目目录不被使用。
- 打开应用/定时刷新不自动连接子会话；手动 Start 才记录连接同意并按当前 launch generation 绑定，断开/Stop 清空同意；`auto_start_game=false` 可进一步关闭游戏自动启动。
- `create_app()` 在子会话模式下的钩子/设备选择（用模拟 OK 对象验证）。
- 精确名单子会话守护独立纯桩：`tests/test_child_session_exact_guard.py` 用合成 close_apps 名单（不读取本机真实配置；含 TranslucentTB.exe、clash-verge.exe、PowerToys.exe、msedge.exe 等）和内存假进程/临时假 ok 模块覆盖精确名单、保护名/自身豁免、宿主及其他会话同名保留、PID复用/身份/信任丢失零终止、180秒内每2秒重试及到期安静停止、最后等待按剩余预算截短、慢枚举/慢打开/慢终止跨截止不再操作、退出/重启仅停一个启动清理线程与无持久 watcher 的接线；不调用真实进程枚举/终止或注册任务。

运行：

```powershell
python -X utf8 -m unittest tests.test_child_session_runtime -v
```

## 实机验证记录

已完成（Windows 11，真实子会话）：

- 子会话登录成功；高完整性（High Mandatory Level + elevated）agent 可 `ping`、`window_info` 和 `ok_probe`。
- 子会话连接就绪后可自动启动官方启动器并进入游戏；游戏窗口为 `UnrealWindow` / `SilverPalace  `、1920×1080，进程在子会话内持续运行。
- `front` 后 `ok_probe` 返回 `exists=true`、`foreground=true`、`point_clear=true`、`safety_stop=false`。
- 持久 STA WGC 线程连续返回真实 1920×1080 图像，agent 与游戏进程保持存活。

## 实机验证待办

1. 在真实子会话内执行实际键鼠任务前，先人工确认游戏处于允许操作的界面；不要直接领奖。
2. 逐个验证：普通任务点击、地产 pending 落盘/核验、战斗长按释放、骑术组合键、F10 与失焦停止。
3. 标题画面一次点击与转场等待、#109 冷启动聚焦与超时恢复、以及真实子会话内按钮键鼠/到账/RDP 只读视图等，目前只用真实截图 OCR 离线替身和假时钟验证；真实焦点锁竞争、慢加载、同窗恢复和不同 Windows 版本仍需在授权实机窗口另行确认。
