# 均衡 Windows 离线测试

- 同步调整 `.github/workflows/pr-tests.yml` 和 `.github/workflows/release.yml` 的文件名分组。保留五组、测试命令、权限、时限和汇总条件。
- 在 `tests/test_axis_task.py` 首次创建 Qt 应用前设置离屏平台，消除分组顺序依赖。
- 检查每个测试文件恰好出现一次，复核 PR 与发布包的分组一致。
