#!/usr/bin/env bash
# Coverage sub-gate: per-module minimum coverage for production-critical paths.
# P1-3d: ensures key modules don't regress below their threshold.
set -euo pipefail

VENV_PYTHON="${VENV_PYTHON:-python}"
fail=0

run_subgate() {
  local module="$1"
  local tests="$2"
  local threshold="$3"
  echo "== $module (>= ${threshold}%) =="
  $VENV_PYTHON -m coverage run --source=yuleosh --branch \
    -m pytest $tests -q --no-header -o addopts="" -p no:randomly 2>&1 | tail -5
  $VENV_PYTHON -m coverage report --include="$module" --fail-under="$threshold" || fail=1
  echo ""
}

run_subgate \
  "src/yuleosh/plugins/sandbox.py" \
  "tests/test_sandbox_security_deep.py tests/test_plugins.py tests/test_plugins_smoke.py" \
  85

# 原 "src/yuleosh/sil/adapter.py (>= 80%)" 子门禁暂不执行：pyproject 的
# [tool.coverage.run].omit 排除 "src/yuleosh/sil/*"，coverage report --include
# 只会得到 "No data to report."，随后被 --fail-under 判失败。这是配置冲突，
# 不是无法测试：adapter 当前为 stub/mock，已有 tests/test_sil_adapter_deep.py。
# 恢复门禁前应先移出 omit，并用专项测试实测覆盖率后重新设定阈值（见 P1-3b/3d）。

run_subgate \
  "src/yuleosh/llm/client.py" \
  "tests/test_llm_*.py" \
  70

if [ $fail -eq 1 ]; then
  echo "❌ Coverage sub-gate FAILED — see thresholds above."
  exit 1
fi

echo "✅ Coverage sub-gates passed."
