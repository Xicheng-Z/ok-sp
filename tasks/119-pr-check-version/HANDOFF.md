# 交接

- 记录时间：2026-12-21
- 分支与核对过的提交：ci/pr-check-version，基于 origin/main `ceb761e`
- 一行状态：版本标识与只读复测判断已实现，合成历史测试通过；Actions 摘要待在真实 PR 上核对
- 下一步具体动作：开 PR 后查看本 PR 检查的 Summary，核对「实际检出提交」的两个父提交与事件 base/head；主线前进后按摘要命令运行一次 `tools/pr_recheck.py`
- 阻塞或待维护者决定：是否自动复跑（本次不做，不为每次 main 更新重跑开放 PR）
- 已做改动：
  - `.github/workflows/pr-tests.yml` 在检出后新增只读步骤，写入检查摘要：事件 PR head、事件 base、实际检出提交及其父提交，取不到写「未确认」；权限仍为 `contents: read`，无密钥，不用 pull_request_target，失败不阻断测试
  - `tools/pr_recheck.py` 只读离线判断：unchanged / in_main / docs_only 无需复测（退出 0）；head_changed / base_rewritten / same_file / manifest / interface / other_code 需在合并结果上复测（1）；conflict（3）；git 信息不全为未确认（2）
  - `tests/test_pr_recheck.py` 在临时仓库合成各类历史；CONTRIBUTING 补一条用法
- 已核实结论与证据路径：
  - 浅克隆下 `git rev-list --parents` 不给父提交，`git cat-file -p` 可以，已在本地浅克隆合并提交上核对摘要脚本
  - 用真实提交复现 #82/#94：在 `764cc72` 上只应用 #82 的改动作为新主线，PR 取 #94 head `15e1f15`。脚本判为 manifest + interface，退出 1；实际合并后 `tests.test_connection_check` 报 `414 != 412`，两边单独均无此失败
- 跑过的检查与结果：`tests.test_pr_recheck` 18 项通过；全量见 PR 说明；负对照（去掉清单规则、导入图、冲突检测、同文件规则，或把路径不相交当兼容）均使对应用例失败
- 待验证的假设：GitHub 在 pull_request 事件中检出 `refs/pull/N/merge`，第一父为当时主线，第二父为 PR head；事件载荷的 base.sha 可能滞后，以父提交为准
- 值得保留的失败尝试：无
- 已知限制：导入关系只看一层；docs/、context/、tasks/ 与 *.md 视为测试不读取，若今后测试读取这些文件须从 DOC_PATTERNS 移除；merge-tree 需 git 2.38+
