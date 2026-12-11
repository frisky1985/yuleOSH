# 系统集成 (SYS.4)

## 概述

本集成规划自 `docs/system-architecture.md` 的 34 个系统元素确定性派生，按元素顺序生成集成步骤，每步标注集成对象与接口验证点。

## 集成策略

- 集成顺序按系统元素依赖关系自底向上，先集成无依赖元素。
- 桩/驱动按接口规范构造。
- 集成序列在 `.osh/ci/` 中复现（软件层集成测试 SWE.5 提供执行记录）。

## 集成序列

| 集成步骤 | 系统元素 | 覆盖需求 | 集成内容与验证点 |
|:---------|:---------|:---------|:----------------|
| INT-001 | SE-01 | SYS-REQ-001 | 集成 SE-01（承载「← RS-001 — 系统应满足「RS-001」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-002 | SE-02 | SYS-REQ-002 | 集成 SE-02（承载「← SWR-001.1 — 系统应满足「SWR-001.1」（SHALL）…）；验证接口数据流正确性 |
| INT-003 | SE-03 | SYS-REQ-003 | 集成 SE-03（承载「← SWR-001.2 — 系统应满足「SWR-001.2」（SHALL）…）；验证接口数据流正确性 |
| INT-004 | SE-04 | SYS-REQ-004 | 集成 SE-04（承载「← SWR-001.3 — 系统应满足「SWR-001.3」（SHALL）…）；验证接口数据流正确性 |
| INT-005 | SE-05 | SYS-REQ-005 | 集成 SE-05（承载「← RS-002 — 系统应满足「RS-002」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-006 | SE-06 | SYS-REQ-006 | 集成 SE-06（承载「← SWR-002.1 — 系统应满足「SWR-002.1」（SHALL）…）；验证接口数据流正确性 |
| INT-007 | SE-07 | SYS-REQ-007 | 集成 SE-07（承载「← SWR-002.2 — 系统应满足「SWR-002.2」（SHALL）…）；验证接口数据流正确性 |
| INT-008 | SE-08 | SYS-REQ-008 | 集成 SE-08（承载「← RS-003 — 系统应满足「RS-003」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-009 | SE-09 | SYS-REQ-009 | 集成 SE-09（承载「← SWR-003.1 — 系统应满足「SWR-003.1」（SHALL）…）；验证接口数据流正确性 |
| INT-010 | SE-10 | SYS-REQ-010 | 集成 SE-10（承载「← SWR-003.2 — 系统应满足「SWR-003.2」（SHALL）…）；验证接口数据流正确性 |
| INT-011 | SE-11 | SYS-REQ-011 | 集成 SE-11（承载「← RS-004 — 系统应满足「RS-004」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-012 | SE-12 | SYS-REQ-012 | 集成 SE-12（承载「← SWR-004.1 — 系统应满足「SWR-004.1」（SHALL）…）；验证接口数据流正确性 |
| INT-013 | SE-13 | SYS-REQ-013 | 集成 SE-13（承载「← RS-005 — 系统应满足「RS-005」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-014 | SE-14 | SYS-REQ-014 | 集成 SE-14（承载「← RS-006 — 系统应满足「RS-006」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-015 | SE-15 | SYS-REQ-015 | 集成 SE-15（承载「← RS-007 — 系统应满足「RS-007」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-016 | SE-16 | SYS-REQ-016 | 集成 SE-16（承载「← RS-008 — 系统应满足「RS-008」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-017 | SE-17 | SYS-REQ-017 | 集成 SE-17（承载「← SWR-008.1 — 系统应满足「SWR-008.1」（SHALL）…）；验证接口数据流正确性 |
| INT-018 | SE-18 | SYS-REQ-018 | 集成 SE-18（承载「← SWR-008.2 — 系统应满足「SWR-008.2」（SHALL）…）；验证接口数据流正确性 |
| INT-019 | SE-19 | SYS-REQ-019 | 集成 SE-19（承载「← SWR-008.3 — 系统应满足「SWR-008.3」（SHALL）…）；验证接口数据流正确性 |
| INT-020 | SE-20 | SYS-REQ-020 | 集成 SE-20（承载「← RS-009 — 系统应满足「RS-009」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-021 | SE-21 | SYS-REQ-021 | 集成 SE-21（承载「← SWR-009.1 — 系统应满足「SWR-009.1」（SHALL）…）；验证接口数据流正确性 |
| INT-022 | SE-22 | SYS-REQ-022 | 集成 SE-22（承载「← SWR-009.2 — 系统应满足「SWR-009.2」（SHALL）…）；验证接口数据流正确性 |
| INT-023 | SE-23 | SYS-REQ-023 | 集成 SE-23（承载「← RS-010 — 系统应满足「RS-010」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-024 | SE-24 | SYS-REQ-024 | 集成 SE-24（承载「← RS-011 — 系统应满足「RS-011」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-025 | SE-25 | SYS-REQ-025 | 集成 SE-25（承载「← RS-012 — 系统应满足「RS-012」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-026 | SE-26 | SYS-REQ-026 | 集成 SE-26（承载「← SWR-012.1 — 系统应满足「SWR-012.1」（SHALL）…）；验证接口数据流正确性 |
| INT-027 | SE-27 | SYS-REQ-027 | 集成 SE-27（承载「← SWR-012.2 — 系统应满足「SWR-012.2」（SHALL）…）；验证接口数据流正确性 |
| INT-028 | SE-28 | SYS-REQ-028 | 集成 SE-28（承载「← RS-013 — 系统应满足「RS-013」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-029 | SE-29 | SYS-REQ-029 | 集成 SE-29（承载「← SWR-013.1 — 系统应满足「SWR-013.1」（SHALL）…）；验证接口数据流正确性 |
| INT-030 | SE-30 | SYS-REQ-030 | 集成 SE-30（承载「← SWR-013.2 — 系统应满足「SWR-013.2」（SHALL）…）；验证接口数据流正确性 |
| INT-031 | SE-31 | SYS-REQ-031 | 集成 SE-31（承载「← SWR-013.3 — 系统应满足「SWR-013.3」（SHALL）…）；验证接口数据流正确性 |
| INT-032 | SE-32 | SYS-REQ-032 | 集成 SE-32（承载「← RS-014 — 系统应满足「RS-014」（SHALL）。」能力；对…）；验证接口数据流正确性 |
| INT-033 | SE-33 | SYS-REQ-033 | 集成 SE-33（承载「← SWR-014.1 — 系统应满足「SWR-014.1」（SHALL）…）；验证接口数据流正确性 |
| INT-034 | SE-34 | SYS-REQ-034 | 集成 SE-34（承载「← RS-015 — 系统应满足「RS-015」（SHALL）。」能力；对…）；验证接口数据流正确性 |

## 集成覆盖矩阵

| 系统元素 | 集成步骤 | 覆盖状态 |
|:---------|:---------|:---------|
| SE-01 | INT-001 | ✅ Covered |
| SE-02 | INT-002 | ✅ Covered |
| SE-03 | INT-003 | ✅ Covered |
| SE-04 | INT-004 | ✅ Covered |
| SE-05 | INT-005 | ✅ Covered |
| SE-06 | INT-006 | ✅ Covered |
| SE-07 | INT-007 | ✅ Covered |
| SE-08 | INT-008 | ✅ Covered |
| SE-09 | INT-009 | ✅ Covered |
| SE-10 | INT-010 | ✅ Covered |
| SE-11 | INT-011 | ✅ Covered |
| SE-12 | INT-012 | ✅ Covered |
| SE-13 | INT-013 | ✅ Covered |
| SE-14 | INT-014 | ✅ Covered |
| SE-15 | INT-015 | ✅ Covered |
| SE-16 | INT-016 | ✅ Covered |
| SE-17 | INT-017 | ✅ Covered |
| SE-18 | INT-018 | ✅ Covered |
| SE-19 | INT-019 | ✅ Covered |
| SE-20 | INT-020 | ✅ Covered |
| SE-21 | INT-021 | ✅ Covered |
| SE-22 | INT-022 | ✅ Covered |
| SE-23 | INT-023 | ✅ Covered |
| SE-24 | INT-024 | ✅ Covered |
| SE-25 | INT-025 | ✅ Covered |
| SE-26 | INT-026 | ✅ Covered |
| SE-27 | INT-027 | ✅ Covered |
| SE-28 | INT-028 | ✅ Covered |
| SE-29 | INT-029 | ✅ Covered |
| SE-30 | INT-030 | ✅ Covered |
| SE-31 | INT-031 | ✅ Covered |
| SE-32 | INT-032 | ✅ Covered |
| SE-33 | INT-033 | ✅ Covered |
| SE-34 | INT-034 | ✅ Covered |

## 可追溯性

- 集成步骤覆盖 `docs/system-architecture.md` 中的 34 个系统元素。
- 集成项 → 系统架构元素（SYS.2）映射见本文「集成覆盖矩阵」章节。
- 系统集成结果向上追溯至系统需求（SYS.1），向下关联软件组件（SWE.3）。
