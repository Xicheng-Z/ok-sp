# 代码结构

记录入口、边界和不变量。细节以源码为准，改动入口或接口时同步更新本页。

## 入口

- `main.py` + `src/config.py`：OK（ok-script 3.0.26）应用入口与配置。只有一个普通启动流程：无参数直接打开 OK 主界面（`connect_unified()`），截图方式列表含 WGC 与 ChildSession，可在同一界面切换；`--child-session` 只是把初始截图方式设为 ChildSession。`--no-child-session` 与 `-h`/`--headless` 使用同一主界面的宿主配置（`connect_host_only()`，不提供 ChildSession），不再弹出等待窗口对话框。`-t`/`--task` 走命令行任务入口，`--tools` 与 `OK_SP_GAME_EXE` 保留只读诊断入口。路由测试见 `tests/test_main_cli_routing.py`。
- `src/child_session_runtime.py`：子会话适配器、截图/输入切换保护（`_install_switch_guards`）和标题进入。切换失败后旧驱动不再发送输入；任务运行或自动进入期间拒绝切换并提示。`OK_SP_CHILD_GAME_PATH` 无效时只警告，不影响本机模式。
- `src/windows.py`：自动绑定游戏窗口；只在自动任务运行时创建带窗口校验的键鼠实例。升级 ok-script 时复核其中替换的窗口元数据查询。
- `src/tasks/`：OK 原生任务入口（BaseTask），每个文件一项任务，例如 `DailyUnifiedTask.py`（一键日常）、`CombatTask.py`、`TrainingTask.py`、`ActivityTask.py`、`AutoEstateTask.py`。

## 启动入口的协作边界

以下是并行开发时的分工和兼容约定，正在评审的功能以各 PR 状态为准。

- 桌面界面负责显示主窗口、响应用户开始操作与连接前台游戏。直接显示主窗口不等于启动游戏。窗口身份、遮挡与紧急停止检查保持生效。
- 子会话负责会话内捕获、输入及切换。复用同一主窗口，切换时释放旧输入，初始化失败后不得继续向旧目标发送操作。
- 命令行复用已有的启动器识别和登录流程，保留各模式的业务编号。默认列表沿用 v0.0.33 编号，由 `main.resolve_task_args` 换成类名：`-t 1` 一键日常，`-t 3`/`4` 咖啡/红藤，`-t 6`/`7`/`8` 战斗/历练/旅馆；`-t 2`（原独立地产）和 `-t 5`（骑术）拒绝启动（#142）。`--combat -t 1` 为自动战斗。`--activities` 下 `-t 1`、`-t 2`、`-t 3` 依次为咖啡、红藤、骑术。启动失败不继续派发业务任务。
- 公共入口只保留一份模式选择和任务注册逻辑。只读诊断不启动游戏、不发送输入。改动公共入口时，连同其他模式的入口测试一起复核。

## 一键日常与功能模块

- `src/daily_flow/orchestrator.py` 的 `DailyOrchestrator` 只编排已有能力，不另建截图、OCR、输入或任务队列。
- `src/daily_flow/contracts.py` 是公共协议：`EvidenceLevel`（只有 `AUTO_EVIDENCE` 中的等级允许自动输入）、`ModuleStatus`、`DailyModule`、`ModuleResult`。改这里属于公共接口变动。
- `src/daily_flow/actions.py`：输入网关与窗口租约（任务互斥）。
- `src/daily_flow/journal.py`：领取前的待核记录（`configs/daily-pending.json`，旧版地产为 `configs/estate-pending.txt`）。结果不明时保留，任何模块都不得自动清除。
- `src/daily_flow/journal_parse.py`：待核记录的只读解析（从已读出的字节解析字段、校验时间和格式）。纯函数，不读写文件；`journal.py` 继续导出原名。
- `src/daily_flow/template_match.py`、`ocr.py`、`frame_gate.py`：模板匹配、OCR 与画面确认的公共实现，功能模块复用，不重复封装。
- `src/daily_flow/modules/`：各功能模块，按前缀分组（`training_*` 历练，`coffee_*` 咖啡工坊，`riding_*` 骑术，`vine_*` 红藤秘弈，`hotel_*` 希尔伯特旅馆，以及 `signin`、`mail`、`roam`、`detective`、`estate` 等）。
- `tests/test_architecture_interfaces.py` 检查模块间共用的接口。

## 模板与发布

- 所有玩法均可按 [模板贡献说明](../CONTRIBUTING.md#游戏识别模板) 新增、替换或补充游戏识别图。`assets/templates/` 中的 PNG 默认被忽略，请按文件名添加本次用到的图片并同步 `assets/templates.sha256`，只有清单内经核对的识别模板进入发布包。
- `tools/verify_release.py` 校验 Release 的 PyAppify 索引和公开包，其中写死了清单的哈希；清单变动时需要同时更新。
- `tools/build_portable.py` 构建便携包；`.github/workflows/` 负责 PyAppify 打包和 Mirror 酱发布。

## 测试

- 离线单测：`py -3.12 -m unittest discover -s tests -v`（Windows x64，CPython 3.12）。
- 合成窗口与回放工具在 `tools/`（如 `mail_synthetic_window.py`、`signin_synthetic_window.py`、`combat_replay.py`）。实测范围见 `TEST-RESULT.txt`。

## 本地、不入库

`configs/`、`logs/`、`screenshots/`、`reports/`、`cache/` 由 `.gitignore` 排除，可能含账号信息，不要提交或贴进 Issue。
