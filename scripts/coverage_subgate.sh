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

# 原 "src/yuleosh/sil/adapter.py (>= 80%)" 一项已删除：pyproject 的
# [tool.coverage.run].omit 明确排除 "src/yuleosh/sil/*"（依赖真实 SIL Kit
# 运行时，CI 无法覆盖，见 P1-3b），该子门禁在 coverage 里恒为
# "No data to report." 并被 --fail-under 判失败 —— 即整条子门禁从未可能通过。
# 若将来补上硬件 mock，再按 omit 调整恢复。

run_subgate \
  "src/yuleosh/llm/client.py" \
  "tests/test_llm_*.py" \
  70

if [ $fail -eq 1 ]; then
  echo "❌ Coverage sub-gate FAILED — see thresholds above."
  exit 1
fi

echo "✅ Coverage sub-gates passed."
