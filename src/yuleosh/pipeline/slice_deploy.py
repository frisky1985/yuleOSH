"""把切片产物回灌为"已部署代码"（2027-01-02）。

问题：主流水线的 ``codegen-deploy`` 只认 ``development --generate-code`` 的
整篇产物。不开那个模式时它一律 skipped，下游 test-qualification / coverage /
TRACE 门禁就没有代码可评估，只能记 skipped —— 一条"全绿"的流水线其实什么
都没验。

而切片链（``spec run-slices``）才是证据更强的那条：冻结头、逐片编译链接、
派生测试、故障注入。这个模块把**已验证的切片产物**作为本次 run 的部署代码
交给 ``codegen-deploy``，让下游门禁基于真实代码计算，同时把切片的验证事实
（verified 数、派生测试、故障注入结论）一并写进报告，避免"代码有了但不知道
它凭什么可信"。

部署规则：
  * 只部署 ``.c`` / ``.h``，跳过切片自己的 ``tests/``（那是派生测试，属于
    证据，不属于产品代码）；
  * 落到 ``<project>/src/generated/<Module>/``，不覆盖既有 ``src/`` 手写代码；
  * 切片未全部 verified 时**不部署**（返回 None，交回原逻辑），宁可 skipped
    也不要把半成品塞进 src/。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

log = logging.getLogger("pipeline.slice_deploy")

#: 显式开启回灌（由 ``pipeline run --slices`` 设置）
ENV_SLICE_SOURCE = "OSH_PIPELINE_SLICE_SOURCE"
#: 部署到项目里的相对目录
DEPLOY_SUBDIR = Path("src") / "generated"
EXTENSIONS = (".c", ".h")


def slice_source_enabled() -> bool:
    return os.environ.get(ENV_SLICE_SOURCE, "").strip() == "1"


def _summary_paths(project_dir: Path) -> tuple[Path, Path]:
    base = project_dir / "artifacts" / "generated-code"
    return base / "subspecs", base / "subspec-run.json"


def deploy_slice_code(project_dir: Path, session) -> dict | None:
    """把已验证的切片产物部署到 ``src/generated/``；不适合部署时返回 None。"""
    project_dir = Path(project_dir)
    code_root, summary_path = _summary_paths(project_dir)
    if not summary_path.exists():
        log.info("slice-deploy: 无 subspec-run.json（未跑切片链）")
        return None
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("slice-deploy: 切片报告不可读（%s）", exc)
        return None

    overall = str(summary.get("overall") or "")
    verified = int(summary.get("verified") or 0)
    total = int(summary.get("slice_count") or 0)
    if overall != "verified":
        print(f"  ⏭️  [小明] codegen-deploy: 切片未全部 verified"
              f"（{verified}/{total}）— 不部署切片产物")
        return None

    files = sorted(
        path for path in code_root.rglob("*")
        if path.is_file()
        and path.suffix in EXTENSIONS
        and "tests" not in path.relative_to(code_root).parts
    )
    if not files:
        log.info("slice-deploy: 切片目录下没有可部署的源码")
        return None

    deployed: list[str] = []
    for source in files:
        rel = source.relative_to(code_root)
        target = project_dir / DEPLOY_SUBDIR / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        deployed.append(str(target.relative_to(project_dir)))

    tests = [
        {"slice_id": entry.get("slice_id"), "status": entry.get("status"),
         "files": len(entry.get("files") or []),
         "test_modules": len((entry.get("tests") or {}).get("modules") or [])}
        for entry in summary.get("slices", [])
    ]
    report = {
        "status": "deployed",
        "source": "slices",
        "code_root": str(code_root),
        "deploy_dir": str(DEPLOY_SUBDIR),
        "deployed": deployed,
        "skipped_empty": [],
        "slices": {
            "verified": verified,
            "total": total,
            "details": tests,
            "fault_injection": summary.get("fault_injection") or [],
            # 实现自述缺失的接口：契约冻结不完整的证据，下游用例失败时可直接对上根因
            "contract_gaps": summary.get("contract_gaps") or [],
        },
    }
    gaps = report["slices"]["contract_gaps"]
    if gaps:
        print(f"  ⚠️  [小明] 切片实现自述缺失接口 {len(gaps)} 个: "
              f"{', '.join(gaps)} — 契约可能不完整")
    print(f"  ✅ [小明] codegen-deploy: 切片产物已部署 "
          f"（{len(deployed)} 文件 / {verified}/{total} 切片 verified）")
    return report
