# 大世界地图定位资源准备说明（#389）

本说明仅面向**大世界探索定位与路线**。**希尔伯特旅馆没有小地图**，旅馆、日常、咖啡、红藤、战斗、历练与悬赏均不依赖地图定位资源；未安装地图资源时，这些功能完全照常运行。

## 为什么安装包不直接自带游戏底图

未获得书面再分发许可的游戏原底图、解包配置表、第三方点位和个人目录路径，**不得提交到 GitHub 仓库，也不得随便携包或工坊路线分发**。因此：

- 路线文件与工坊路线作品**只保存轻量的资源标识**（`resource_id`、`coord_version`、`region_id` 等），不携带整张底图。
- 本机通过便携版工作目录内的 `data/apps/ok-sp/working/configs/map_resources/`（源码目录运行时为 `configs/map_resources/`）管理地图定位资源；`working/configs/` 位于便携包升级保护目录内，自动更新不会覆盖或删除，也不写死任何开发机路径或改变助手的更新渠道。

## 两种资源方案对比

| 维度 | 方案 A：可再分发最小定位资源包 | 方案 B：玩家本机准备 / 导入标准资源包（当前实现） |
| --- | --- | --- |
| 来源 | 官方/明确授权底图，或纯原创脱敏灰度道路图 | 玩家本机持有的标准资源包目录（含 `manifest.json` + 灰度分块 PNG），或通过离线工具从本机资料包转换 |
| 许可边界 | 需明确书面再分发许可，否则不得入库或打包 | 仅在玩家本机离线使用（`redistributable: false`），不上传、不随安装包或工坊分发 |
| 首个候选区域 | 待授权来源确认后再定；优先选单区 4 分块短线区（如 #190 候选的临河区等） | 支持按分区裁剪或全图导出；**未经过实测参考点与录像回放的区域默认 `supported: false`，不标为支持** |
| 磁盘占用 | 单区灰度分块（4 块 1024×1024）约 1–3 MB；全图 24 块灰度约 6–12 MB（视纹理压缩率） | 资料包原始 24 块彩色 PNG 约 29.21 MB；本机转为 8 位灰度 PNG 后可显著缩小，单区 4 块更小 |
| 验证方式 | `manifest.json` SHA-256 校验 + 参考点坐标比对 + 实录回放误差核验 | `verify_resource_dir` 全量 SHA-256 与 PNG 尺寸校验 + 路径越界检查 + 参考点一致性核对 |
| 当前状态 | **暂无获准可再分发的真实游戏底图**（仓库内仅保留纯代码合成资源用于离线单测） | 已离线落地校验、导入、重启复用、失败回退、移除与路线兼容检查 |

## 普通玩家准备与使用步骤（Windows 便携版）

便携版解压后的实际目录结构为：

- 便携包根目录：`ok-sp.exe` 与 `data/apps/ok-sp/`
- 内置 Python 解释器：`data/apps/ok-sp/python/python.exe`
- 工作目录与工具脚本：`data/apps/ok-sp/working/`（内含 `tools/map_resource.py` 与受升级保护的 `configs/`）

以下命令请在便携版的 **`data/apps/ok-sp/working`** 目录下打开 PowerShell 或命令提示符执行，使用内置解释器 **`..\python\python.exe`**（无需系统安装 Python、开发机环境或内部资料库；若在源码仓库根目录运行，把 `..\python\python.exe` 替换为 `python` 即可）：

1. **查看当前状态**

   ```powershell
   ..\python\python.exe tools\map_resource.py status
   ```

   未安装时会提示 `missing`，并明确说明旅馆和其他日常任务不受影响。

2. **导入标准地图资源包**

   将包含 `manifest.json` 和分块 PNG 的资源目录导入便携版：

   ```powershell
   ..\python\python.exe tools\map_resource.py import <资源目录>
   ```

   导入过程会先在暂存目录核对：
   - 清单格式版本（`manifest_version: 1`）、坐标系（`map_px`）与楼层（`ground`）
   - 每个分块文件的路径安全（禁止 `..`、符号链接逃逸与绝对路径）
   - 每张 PNG 的尺寸与 SHA-256 摘要

   若任一项校验失败或写索引失败，导入会自动回滚：更新已有资源时恢复原目录与原索引，首次导入失败时不残留未登记的新目录，**不会破坏此前已安装且正常的资源**。

3. **重启后自动使用**

   导入成功后配置保存在 `data/apps/ok-sp/working/configs/map_resources/index.json`（源码目录运行时为 `configs/map_resources/index.json`；只记录相对目录名，不含本机绝对路径，且位于升级保护目录 `working/configs/` 下）。重启助手后自动识别已激活资源，无需重新导入。

4. **检查手里的路线能否在本机使用**

   ```powershell
   ..\python\python.exe tools\map_resource.py check-route <路线.json>
   ```

   - 输出分开报告资源兼容（`compatible` / `resource_compatible`）、路线可预览（`can_view_route`）、路线结构有效（`route_valid`）、分区已核验（`region_verified`）与允许移动（`can_move`）。
   - 仅当资源兼容、目标分区已通过实测核对（`supported: true`）且路线包含完整连续有效轨迹段时，才返回 `can_move: true`。
   - 当地图资源缺失、损坏、坐标版本不匹配、资源标识不匹配、分区缺失或分区未通过实测核对时：完整路线仍可预览（`can_view_route: true`），但返回 `can_move: false` 并立即作废旧定位。
   - 当输入仅含资源引用而缺少有效路线段、路线存在断口/损坏，或使用 `--allow-unverified-region` 诊断模式查看未核验分区时：均返回 `can_move: false` 且绝不沿用旧定位移动（诊断模式放宽区域限制不等于试走授权）。

5. **移除已安装的地图资源**

   ```powershell
   ..\python\python.exe tools\map_resource.py remove <resource_id>
   ```

   移除后自动清空激活状态并回到干净未安装状态，不影响其他任务。

## 路线与工坊共享的稳定资源引用接口

路线文件（#388）、单区执行（#190）与工坊纯数据路线预览（#387）统一通过以下字段引用地图资源，不携带底图：

```json
{
  "resource_id": "local:silverpalace_ground_20261218_222436",
  "coord_version": "20261218_222436",
  "coord_system": "map_px",
  "map_id": "main",
  "region_id": "100001001001",
  "floor": "ground",
  "units_per_px": 39.0625
}
```

## 已知缺口与待补验证

- 当前仓库内无获准再分发的真实游戏底图，离线单测使用纯代码生成的合成地图资源（已联合 #401 路线编辑器使用 3 列合成资源样例验证坐标跨列、参考点、路线兼容性与 `check-route`）。
- 真实小地图实录回放误差仍依赖 #188 的授权实录标定；完成实测前，所有真实游戏分区默认 `supported: false`。
- 尚未在第二台无开发环境的纯净 Windows 电脑上执行端到端便携包实测（本地已用模拟 `data/apps/ok-sp/working` 结构的全新临时目录验证离线全流程）。

## 实验性材料采集的本机目录（#687，仅地图/材料/传送数据准备）

采集和独立实时地图除了底图，还读取当前核对过的版本目录的传送、物品、采集和中文表。上面的标准灰度定位资源包**不包含这些表**，不能替代采集目录。仓库与便携包均不提供这些原始资料，也不提供未经授权的下载地址；请仅使用你本人有权在本机使用的资料。没有这种资料时继续使用原有巡逻点路线。

1. 关闭助手。在便携版 `data/apps/ok-sp/working` 目录打开 PowerShell，检查采集目录：

   ```powershell
   ..\python\python.exe tools\map_resource.py gather-status
   ```

2. 从你自己持有的本地版本目录导入（目前只接受本程序已核对的 `20261218_222436` 版本）：

   ```powershell
   ..\python\python.exe tools\map_resource.py import-gather "你的本机版本目录" --local-only
   ```

   不需要开发机目录结构。只复制地图几何 JSON、对应底图 PNG、传送/采集所需 CSV、中文名称表，以及本机资料中实际可选入口所用的图标 PNG；拒绝链接、越界、超限、损坏、错误版本及不完整资料。先在暂存目录完成真实图像解码、材料目录与入口解析，全部通过后才启用 `working/configs/gather_resources/版本_20261218_222436`。原始来源绝对路径不会写入配置；不会复制私人配置、代码、AGY 路网或其他数据，不上传、不分发。已有资料默认不覆盖；若需替换，关闭助手后显式加 `--replace`，校验失败保持原目录。

3. 再运行 `gather-status`，见 `catalog_ready: true` 后重启助手。已导入数据位于升级保护的 `configs`，原始来源目录不再需要。该状态只证明本机目录结构及解析可用，**不代表实机定位/路线已验收或授权移动**。查看 `ports_with_icon_template` / `ports_without_icon_template` 可分别确认有、缺本机识别模板的入口数。缺图标仍可浏览目录，但定向传送不会只凭坐标拖图或点击该入口；提示缺少模板时，可用有权使用的完整来源显式 `--replace` 后重启。模板齐全也仍需实时双帧、详情与落点核验，不是实机通过或自动规划可用的证明。

4. **不含自动规划路网。** V3/V4 导航栅格、V5 预置轨迹仍需单独的来源授权、格式核验及实机证据；本阶段没有可分发的数据或导入能力，不将这些区域标为已支持。缺少可用路网且没有选中已录路线时，自动规划在设置页和移动前拒绝；原巡逻点路线不受影响。地图/传送数据、采集录制回放、工坊路线与界面需分别验收，本步骤不等于整个采集功能已经可交付。
