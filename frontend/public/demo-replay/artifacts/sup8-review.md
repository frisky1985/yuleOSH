# 配置管理计划（SUP.8）

- 生成时间：2026-12-07T01:03:58+00:00
- 配置项数量：195
- 清单摘要（manifest_sha256）：`0196919652becb99f7341b0aa3723d7568deff4f5adf27318fe435ca5103c5c0`

## 配置项识别

- `.yuleosh/knowledge-pending.json`
- `.yuleosh/knowledge_graph.db`
- `.yuleosh/reports/c-coverage.json`
- `.yuleosh/reports/codegen-deploy.json`
- `.yuleosh/reports/coverage-trend.jsonl`
- `.yuleosh/store.db`
- `CMakeLists.txt`
- `build/CMakeCache.txt`
- `build/CMakeFiles/3.28.3/CMakeCCompiler.cmake`
- `build/CMakeFiles/3.28.3/CMakeDetermineCompilerABI_C.bin`
- `build/CMakeFiles/3.28.3/CMakeSystem.cmake`
- `build/CMakeFiles/3.28.3/CompilerIdC/CMakeCCompilerId.c`
- `build/CMakeFiles/3.28.3/CompilerIdC/a.out`
- `build/CMakeFiles/CMakeConfigureLog.yaml`
- `build/CMakeFiles/CMakeDirectoryInformation.cmake`
- `build/CMakeFiles/CMakeRuleHashes.txt`
- `build/CMakeFiles/Makefile.cmake`
- `build/CMakeFiles/Makefile2`
- `build/CMakeFiles/TargetDirectories.txt`
- `build/CMakeFiles/check.dir/DependInfo.cmake`
- ……共 195 个配置项（完整清单见 `baselines/pipeline-baseline.json`）

## 基线

- 基线清单：`baselines/pipeline-baseline.json`（逐项 SHA256 + 清单摘要）。
- 基线一经批准不得原地修改；变更须走 `docs/change-requests.md`（SUP.10）。

## 变更控制

- 配置项变更须经变更请求评审与批准后实施。
- 待人工确认：基线批准人、批准日期与版本标识。

## 数据来源

- `walk:project`（排除 .osh, .git, .venv, node_modules, __pycache__, .pytest_cache, dist, build-venv, baselines）
