"""
yuleOSH Evidence Engine — Report generation.

Provides the ``ReportBuilderMixin`` mixin class that implements report
generation methods (traceability matrix, coverage, acceptance, review logs)
for ``EvidenceCollector``.
"""

import json
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path

# @req RS-005

from yuleosh.evidence.analysis import categorize_uncovered
from yuleosh.alm.traceability import load_sys_swe_trace

log = logging.getLogger("evidence.report_builder")


class ReportBuilderMixin:
    """Mixin adding report-generation methods to EvidenceCollector."""

    def generate_traceability_matrix(self) -> str:
        """Generate a markdown traceability matrix + JSON export."""
        if not hasattr(self, 'req_to_tests') or not self.req_to_tests:
            self._build_requirement_to_test_map()
        uncovered = self._check_traceability_completeness()

        lines = [
            f"# Traceability Matrix\n",
            f"> Generated: {self.generated_at}",
            f"> Version: {self.version}\n",
            f"## Requirements → Implementation → Tests\n",
        ]

        for req in self.requirements:
            name = req.get("name", "Unknown")
            shall_count = req.get("shall_count", 0)
            req_id = req.get("req_id", "")
            lines.append(f"### {name}")
            if req_id:
                lines.append(f"- Req ID: {req_id}")
            lines.append(f"- SHALL statements: {shall_count}")
            impl_status = '✅ Covered' if shall_count > 0 else '❌ No implementation'
            lines.append(f"- Status: {impl_status}")

            matching_scenarios = [
                s for s in self.scenarios
                if name.lower() in s.get("name", "").lower()
            ]
            if matching_scenarios:
                lines.append(f"- Scenarios: {len(matching_scenarios)}")
                for s in matching_scenarios:
                    lines.append(f"  - {s['name']}: GIVEN({len(s['given'])}) → WHEN({len(s['when'])}) → THEN({len(s['then'])})")
            else:
                lines.append(f"- Scenarios: 0 ⚠️")

            matching_tests = self.req_to_tests.get(name, [])
            if matching_tests:
                lines.append(f"- Test files ({len(matching_tests)}):")
                for tf in matching_tests:
                    mode = self.match_modes.get(name, {}).get(tf, "keyword")
                    conf = self.match_confidences.get(name, {}).get(tf, 0.5)
                    mode_icon = "🎯" if mode == "exact" else "🔍"
                    lines.append(f"  - {tf} ({mode_icon} {mode}, confidence: {conf:.0%})")
            else:
                lines.append(f"- Test files: 0 ❌ Not covered by any test")

            lines.append(f"- SHALL details:")
            for shall in req.get("shall", []):
                is_covered = bool(matching_tests)
                icon = "✅" if is_covered else "❌"
                lines.append(f"  {icon} {shall[:80]}{'...' if len(shall) > 80 else ''}")

            matching_reviews = [
                r for r in self.reviews
                if name.lower() in r.get("task", "").lower()
            ]
            if matching_reviews:
                for r in matching_reviews:
                    lines.append(f"- Review: {r.get('decision', 'unknown')} by {len(r.get('reviews', []))} agent(s)")
            lines.append("")

        total = len(self.requirements)
        covered = sum(1 for r in self.requirements if r.get("shall_count", 0) > 0)
        test_covered = sum(1 for r in self.requirements if self.req_to_tests.get(r.get("name", ""), []))
        total_str = total if total > 0 else 1
        lines.extend([
            f"## Summary",
            f"- Total Requirements: {total}",
            f"- Requirements with implementation: {covered} ({covered/total_str*100:.0f}%)",
            f"- Requirements with test coverage: {test_covered} ({test_covered/total_str*100:.0f}%)",
            f"- Uncovered SHALLs: {len(uncovered)}",
            f"- Scenarios: {len(self.scenarios)}",
            f"- Reviews: {len(self.reviews)}",
            f"- CI Runs: {len(self.ci_results)}",
        ])

        # M1.5 链路A: 系统层追溯 (SYS.1 → SWE.1) 并入主矩阵
        sys_trace = load_sys_swe_trace(self.project_dir)
        if sys_trace.get("sys_to_swe"):
            lines.append("")
            lines.append("## System Layer Traceability (SYS.1 → SWE.1)")
            lines.append("> 系统需求向上追溯至软件需求 (SWE.1, spec 派生)")
            for rid, target in sys_trace["sys_to_swe"].items():
                lines.append(f"- {rid} → {target}")

        content = "\n".join(lines)
        output_path = self.evidence_dir / "traceability-matrix.md"
        output_path.write_text(content)
        print(f"  ✅ Traceability matrix generated: {output_path}")

        ci_env = {
            "build_id": os.environ.get("BUILD_ID", ""),
            "commit_sha": os.environ.get("GIT_COMMIT", ""),
            "branch": os.environ.get("GIT_BRANCH", ""),
        }

        json_data: dict = {
            "generated": self.generated_at,
            "version": self.version,
            "build_id": ci_env["build_id"],
            "commit_sha": ci_env["commit_sha"],
            "branch": ci_env["branch"],
            "summary": {
                "total_requirements": total,
                "with_implementation": covered,
                "with_test_coverage": test_covered,
                "uncovered_shalls": len(uncovered),
                "total_scenarios": len(self.scenarios),
                "total_reviews": len(self.reviews),
                "total_ci_runs": len(self.ci_results),
            },
            "requirements": [],
            "sys_trace": load_sys_swe_trace(self.project_dir),
        }
        for req in self.requirements:
            req_name = req.get("name", "Unknown")
            matching_tests = self.req_to_tests.get(req_name, [])
            json_data["requirements"].append({
                "name": req_name,
                "req_id": req.get("req_id", ""),
                "shall_count": req.get("shall_count", 0),
                "shall_statements": req.get("shall", []),
                "matched_tests": [
                    {"file": tf, "mode": self.match_modes.get(req_name, {}).get(tf, "keyword"),
                     "confidence": self.match_confidences.get(req_name, {}).get(tf, 0.0)}
                    for tf in matching_tests
                ],
            })

        json_path = self.evidence_dir / "traceability-matrix.json"
        # A desktop-generated matrix (schema ``osh-traceability-v1``) is the
        # project's authoritative truth source — it backs the traceability
        # dialog, the TRACE gate and the evidence chain. The legacy LRT export
        # must never clobber it with its own (usually emptier) shape.
        try:
            existing = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
        if isinstance(existing, dict) and existing.get("schema") == "osh-traceability-v1":
            log.info(
                "Keeping authoritative traceability matrix at %s; "
                "legacy LRT JSON export skipped", json_path,
            )
            return str(output_path)

        json_path.write_text(json.dumps(json_data, indent=2, ensure_ascii=False))
        print(f"  ✅ Traceability JSON generated: {json_path}")
        return str(output_path)

    def generate_requirement_coverage(self) -> str:
        """Generate a markdown requirements coverage report.

        Uses actual test coverage (req_to_tests) to determine status,
        not shall_count. A requirement is only "Covered" when at least
        one test file maps to it.
        """
        if not hasattr(self, 'req_to_tests') or not self.req_to_tests:
            self._build_requirement_to_test_map()

        lines = [
            f"# Requirements Coverage Report\n",
            f"> Generated: {self.generated_at}\n",
            f"| Requirement | SHALLs | Tests | Status |",
            f"|:-----------|:------:|:-----:|:------:|",
        ]
        for req in self.requirements:
            name = req.get("name", "Unknown")
            sc = req.get("shall_count", 0)
            matching_tests = self.req_to_tests.get(name, [])
            test_count = len(matching_tests)
            status_icon = '✅' if matching_tests else '❌'
            lines.append(f"| {name} | {sc} | {test_count} | {status_icon} |")

        total = len(self.requirements)
        covered = sum(1 for r in self.requirements
                      if self.req_to_tests.get(r.get("name", ""), []))
        pct = (covered / total * 100) if total > 0 else 0
        lines.extend([
            "", f"**Requirement Coverage**: {covered}/{total} ({pct:.0f}%)",
            f"  (Status based on actual test-file mapping, not SHALL presence)",
            f"**Scenarios**: {len(self.scenarios)}",
            f"**Threshold**: 100%",
            f"**Pass**: {'✅' if pct >= 100 else '❌'}",
        ])

        content = "\n".join(lines)
        output_path = self.evidence_dir / "requirement-coverage.md"
        output_path.write_text(content)
        print(f"  ✅ Requirement coverage report: {output_path}")
        return str(output_path)

    def generate_code_coverage_report(self) -> str:
        """Generate a markdown code coverage report without treating missing metrics as zero."""
        lines = [f"# Code Coverage Report\n", f"> Generated: {self.generated_at}\n"]
        if self.coverage_data:
            def value(name):
                metric = self.coverage_data.get(name)
                return "未测量" if metric is None or metric == "" else f"{metric}%"

            def status(name, pass_name):
                metric = self.coverage_data.get(name)
                if metric is None or metric == "":
                    return "未测量"
                return "✅" if self.coverage_data.get(pass_name) else "❌"

            lines.extend([
                f"| Metric | Value | Threshold | Status |",
                f"|:-------|:-----:|:---------:|:------:|",
                f"| Line Coverage | {value('line_coverage')} | {self.coverage_data.get('threshold_line', 80)}% | {status('line_coverage', 'line_pass')} |",
                f"| Condition Coverage | {value('condition_coverage')} | {self.coverage_data.get('threshold_condition', 75)}% | {status('condition_coverage', 'condition_pass')} |",
            ])
        else:
            lines.append("覆盖率：未测量。No coverage data available — run CI Layer 1 first；不得按零值处理。")

        content = "\n".join(lines)
        output_path = self.evidence_dir / "code-coverage-report.md"
        output_path.write_text(content)
        print(f"  ✅ Code coverage report: {output_path}")
        return str(output_path)

    def aggregate_review_logs(self) -> str:
        """Aggregate review logs into a markdown summary + JSON export.

        Handles both the legacy review-session.json format (with
        task/decision/reviews) and the newer flat format (with
        review_type/status/findings/summary/agent).  Raw review JSON
        files are also copied to a reviews/ subdirectory in the
        evidence output for audit traceability.
        """
        SEV_ORDER = {"critical": 0, "major": 1, "minor": 2, "info": 3}
        MAX_DETAIL_ROWS = 50

        def _cell(value) -> str:
            """表格单元格转义：去掉换行、转义竖线，空值统一显示为 —。"""
            text = str(value if value is not None else "").replace("\n", " ").strip()
            text = text.replace("|", "\\|")
            return text or "—"

        def _sev_counts(items) -> dict:
            counts = {"critical": 0, "major": 0, "minor": 0}
            for item in items:
                for sev in counts:
                    try:
                        counts[sev] += int(item.get(sev, 0) or 0)
                    except (TypeError, ValueError):
                        continue
            return counts

        overview_rows: list[str] = []
        sections: list[str] = []
        agent_total = 0
        grand = {"critical": 0, "major": 0, "minor": 0}

        for idx, record in enumerate(self.reviews, start=1):
            if "task" in record:
                # Legacy format: task/decision/reviews
                name = record.get("task") or "N/A"
                decision = record.get("decision") or "unknown"
                agents = record.get("reviews") or []
                counts = _sev_counts(
                    (rev.get("finding_breakdown") or {}) for rev in agents
                )
                agent_total += len(agents)
                for sev in grand:
                    grand[sev] += counts[sev]

                overview_rows.append(
                    f"| {_cell(name)} | `{_cell(decision)}` | {len(agents)} "
                    f"| {counts['critical']} | {counts['major']} | {counts['minor']} |"
                )

                block = [
                    f"## {idx}. {_cell(name)}",
                    "",
                    "| 字段 | 值 |",
                    "|:--|:--|",
                    f"| 决策 | `{_cell(decision)}` |",
                    f"| 创建时间 | {_cell(record.get('created_at'))} |",
                    f"| 评审代理 | {len(agents)} 个 |",
                    "",
                ]
                if agents:
                    block += [
                        "| 评审代理 | 状态 | Critical | Major | Minor | 结论 |",
                        "|:--|:--:|--:|--:|--:|:--|",
                    ]
                    for rev in agents:
                        fb = rev.get("finding_breakdown") or {}
                        block.append(
                            f"| {_cell(rev.get('reviewer'))} "
                            f"| `{_cell(rev.get('status') or 'unknown')}` "
                            f"| {fb.get('critical', 0)} | {fb.get('major', 0)} "
                            f"| {fb.get('minor', 0)} | {_cell(rev.get('summary'))} |"
                        )
                    block += [
                        "",
                        "> 问题明细见 `review-log.json`；本报告仅汇总严重度分布。",
                    ]
                sections.append("\n".join(block))
            else:
                # New flat format: review_type/status/findings/summary/agent
                name = record.get("review_type") or "review"
                status = record.get("status") or "unknown"
                findings = [
                    f for f in (record.get("findings") or []) if isinstance(f, dict)
                ]
                sev_counts = {"critical": 0, "major": 0, "minor": 0, "info": 0}
                for f_item in findings:
                    sev = f_item.get("severity", "info")
                    sev_counts[sev] = sev_counts.get(sev, 0) + 1
                agent_total += 1
                for sev in grand:
                    grand[sev] += sev_counts.get(sev, 0)

                overview_rows.append(
                    f"| {_cell(name)} | `{_cell(status)}` | 1 "
                    f"| {sev_counts['critical']} | {sev_counts['major']} "
                    f"| {sev_counts['minor']} |"
                )

                block = [
                    f"## {idx}. 评审 · {_cell(name)}",
                    "",
                    "| 字段 | 值 |",
                    "|:--|:--|",
                    f"| 状态 | `{_cell(status)}` |",
                    f"| 评审代理 | {_cell(record.get('agent'))} |",
                    f"| 生成时间 | {_cell(record.get('generated_at'))} |",
                    f"| 构建 | {_cell(record.get('build_id'))} |",
                    f"| 结论 | {_cell(record.get('summary'))} |",
                    "",
                ]
                if findings:
                    ordered = sorted(
                        findings,
                        key=lambda f_item: SEV_ORDER.get(f_item.get("severity", "info"), 9),
                    )
                    block += [
                        "| 严重度 | 位置 | 描述 |",
                        "|:--:|:--|:--|",
                    ]
                    for f_item in ordered[:MAX_DETAIL_ROWS]:
                        block.append(
                            f"| `{_cell(f_item.get('severity') or 'info')}` "
                            f"| `{_cell(f_item.get('file'))}:{_cell(f_item.get('line'))}` "
                            f"| {_cell(f_item.get('message'))} |"
                        )
                    if len(findings) > MAX_DETAIL_ROWS:
                        block += [
                            "",
                            f"> 共 {len(findings)} 条问题，上表按严重度排序并仅展示前 "
                            f"{MAX_DETAIL_ROWS} 条，完整清单见 `review-log.json`。",
                        ]
                sections.append("\n".join(block))

        if not overview_rows:
            # 没有评审记录时也必须写占位内容：0 字节文件在审计视角下
            # 等同于“生成失败”，无法区分“未评审”和“报告损坏”。
            lines = [
                "# Review Log Summary",
                "",
                f"> Generated: {self.generated_at}",
                "",
                "本次证据生成未发现评审记录。",
                "",
                "可能原因：",
                "- 尚未执行代码评审 / 需求评审；",
                "- 评审记录未写入 `.osh/reviews/<task>/review-session.json`。",
                "",
                "评审完成后重新生成证据包即可纳入本报告。",
                "",
            ]
        else:
            lines = [
                "# Review Log Summary",
                "",
                f"> 生成时间：{self.generated_at} ｜ 评审任务：{len(self.reviews)} "
                f"｜ 评审代理：{agent_total} ｜ 问题：Critical {grand['critical']} / "
                f"Major {grand['major']} / Minor {grand['minor']}",
                "",
                "## 概览",
                "",
                "| 任务 / 评审 | 决策 | 代理 | Critical | Major | Minor |",
                "|:--|:--:|--:|--:|--:|--:|",
                *overview_rows,
                "",
                "---",
                "",
                "\n\n---\n\n".join(sections),
                "",
            ]

        content = "\n".join(lines)
        output_path = self.evidence_dir / "review-log-summary.md"
        output_path.write_text(content)

        json_path = self.evidence_dir / "review-log.json"
        try:
            with open(json_path, "w") as f:
                json.dump(self.reviews, f, indent=2, ensure_ascii=False)
        except (OSError, IOError) as e:
            import logging as _lg
            _lg.getLogger("evidence.report_builder").error(
                "Failed to write review-log.json to %s — %s", json_path, e)

        # ── Copy raw review JSON files to evidence/reviews/ subdir ──
        raw_reviews_dir = self.evidence_dir / "reviews"
        raw_reviews_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        # 源目录是评审真实产出区；此前从归档区自己拷自己（SameFileError
        # 被吞掉），实际从未归档过任何文件。
        rev_dir = Path(self.project_dir) / ".osh" / "reviews"
        if rev_dir.exists():
            for f in sorted(rev_dir.rglob("*.json")):
                if f.resolve() == (raw_reviews_dir / f.name).resolve():
                    continue
                dest = raw_reviews_dir / f.name
                # Avoid overwriting collisions by prepending subdir name —
                # bounded, so repeated runs can never grow the name
                # unboundedly (previously each run re-prefixed "reviews-"
                # until the path exceeded the OS filename limit →
                # OSError ENAMETOOLONG / Errno 63).
                if dest.exists():
                    alt_name = f"{f.parent.name}-{f.name}"
                    if len(alt_name) > 180:
                        import hashlib as _hl
                        digest = _hl.sha1(f.name.encode()).hexdigest()[:12]
                        alt_name = f"{f.parent.name}-{digest}.json"
                    dest = raw_reviews_dir / alt_name
                try:
                    shutil.copy2(str(f), str(dest))
                except OSError as e:
                    print(f"  ⚠️  Could not copy review file {f.name}: {e}")
                    continue
                copied += 1
        if copied:
            print(f"  📁 Copied {copied} raw review file(s) to {raw_reviews_dir}")

        print(f"  ✅ Review logs aggregated: {output_path}")
        return str(output_path)

    def generate_acceptance_matrix(self) -> str:
        """Generate a markdown acceptance matrix."""
        if not hasattr(self, 'req_to_tests') or not self.req_to_tests:
            self._build_requirement_to_test_map()

        lines = [
            f"# Acceptance Matrix\n",
            f"> Generated: {self.generated_at}",
            f"> Version: {self.version}\n",
            f"> **状态列语义**: ✅ = 该需求已有测试文件映射（exact/keyword 匹配），❌ = 无测试映射。"
            f"本矩阵只表达『需求 ↔ 测试』追溯映射，**不等同于全量验收验证**；"
            f"逐需求的验收状态（✅/🟡/⬜）以 `docs/qualification-strategy.md` §2 为准。\n",
            f"| Req ID | Requirement | SHALL | 验证方法 | 测试文件 | 匹配方式 | 置信度 | 状态 |",
            f"|:------:|:-----------|:------|:---------|:--------|:--------:|:------:|:----:|",
        ]

        total_shalls = 0
        covered_shalls = 0
        for req in self.requirements:
            name = req.get("name", "Unknown")
            req_id = req.get("req_id", "RS---")
            shall_list = req.get("shall", [])
            matching_tests = self.req_to_tests.get(name, [])
            test_str = ", ".join(matching_tests) if matching_tests else "—"
            status = "✅" if matching_tests else "❌"

            modes = self.match_modes.get(name, {})
            confs = self.match_confidences.get(name, {})
            if matching_tests:
                dominant_mode = "exact" if any(m == "exact" for m in modes.values()) else "keyword"
                best_conf = max(confs.values()) if confs else 0.0
            else:
                dominant_mode = "—"
                best_conf = 0.0

            for idx, shall in enumerate(shall_list):
                total_shalls += 1
                shall_status = status if matching_tests else "❌"
                if matching_tests:
                    covered_shalls += 1
                mode_str = dominant_mode if idx == 0 else ""
                conf_str = f"{best_conf:.0%}" if idx == 0 and matching_tests else ""
                lines.append(
                    f"| {req_id} | {name} | {shall} | Unit Test | {test_str} | {mode_str} | {conf_str} | {shall_status} |"
                )

        pct = (covered_shalls / total_shalls * 100) if total_shalls > 0 else 0
        lines.extend([
            "", f"## Summary",
            f"- Total SHALL statements: {total_shalls}",
            f"- Covered by tests: {covered_shalls} ({pct:.0f}%)",
            f"- Uncovered: {total_shalls - covered_shalls}",
            f"- Threshold: 100% → {'✅ PASS' if pct >= 100 else '❌ FAIL'}",
        ])

        content = "\n".join(lines)
        output_path = self.evidence_dir / "acceptance-matrix.md"
        output_path.write_text(content)
        print(f"  ✅ Acceptance matrix generated: {output_path}")
        return str(output_path)

    def pack_compliance_zip(self) -> str:
        """Delegate compliance ZIP packing to the compliance module."""
        from yuleosh.evidence.compliance import pack_compliance_zip as _pack
        return _pack(self)
