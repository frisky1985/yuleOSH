# 配置管理计划（SUP.8）

- 生成时间：2026-12-02T07:57:42+00:00
- 配置项数量：108
- 清单摘要（manifest_sha256）：`3415cb6cb71e1602887abaf13a3ec34921d711f784d0f288efbfca3d0b464571`

## 配置项识别

- `.yuleosh/knowledge_graph.db`
- `.yuleosh/reports/codegen-deploy.json`
- `.yuleosh/store.db`
- `CMakeLists.txt`
- `cmake-build-coverage/CMakeCache.txt`
- `cmake-build-coverage/CMakeFiles/3.28.3/CMakeCCompiler.cmake`
- `cmake-build-coverage/CMakeFiles/3.28.3/CMakeDetermineCompilerABI_C.bin`
- `cmake-build-coverage/CMakeFiles/3.28.3/CMakeSystem.cmake`
- `cmake-build-coverage/CMakeFiles/3.28.3/CompilerIdC/CMakeCCompilerId.c`
- `cmake-build-coverage/CMakeFiles/3.28.3/CompilerIdC/a.out`
- `cmake-build-coverage/CMakeFiles/CMakeConfigureLog.yaml`
- `cmake-build-coverage/CMakeFiles/CMakeDirectoryInformation.cmake`
- `cmake-build-coverage/CMakeFiles/CMakeRuleHashes.txt`
- `cmake-build-coverage/CMakeFiles/Makefile.cmake`
- `cmake-build-coverage/CMakeFiles/Makefile2`
- `cmake-build-coverage/CMakeFiles/TargetDirectories.txt`
- `cmake-build-coverage/CMakeFiles/check.dir/DependInfo.cmake`
- `cmake-build-coverage/CMakeFiles/check.dir/build.make`
- `cmake-build-coverage/CMakeFiles/check.dir/cmake_clean.cmake`
- `cmake-build-coverage/CMakeFiles/check.dir/compiler_depend.make`
- ……共 108 个配置项（完整清单见 `baselines/pipeline-baseline.json`）

## 基线

- 基线清单：`baselines/pipeline-baseline.json`（逐项 SHA256 + 清单摘要）。
- 基线一经批准不得原地修改；变更须走 `docs/change-requests.md`（SUP.10）。

## 变更控制

- 配置项变更须经变更请求评审与批准后实施。
- 待人工确认：基线批准人、批准日期与版本标识。

## 数据来源

- `walk:project`（排除 .osh, .git, .venv, node_modules, __pycache__, .pytest_cache, dist, build-venv, baselines）
