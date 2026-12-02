# 系统需求规格 (SYS.1)

## 概述

本文件由 yuleOSH 系统需求获取步骤确定性派生，覆盖 V 模型左半顶端（系统需求分析）。

> 派生来源 (机读): `spec-derived`

## 系统需求

- **SYS-REQ-001** — 系统应提供「GPIO 流水灯 (LED Chaser) — OpenSpec Specification」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-002** — 系统应提供「0. 目标与范围」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-003** — 系统应提供「1. Core Functionality」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-004** — 系统应提供「Req-001: 8 路 LED 流水灯（基础跑马灯）」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-005** — 系统应提供「Req-002: 运行模式切换（按钮）」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-006** — 系统应提供「Req-003: 定时器驱动，禁止忙等」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-007** — 系统应提供「Req-004: 按钮消抖」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-008** — 系统应提供「Req-005: 低功耗空闲」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-009** — 系统应提供「Req-006: GPIO 与外设安全配置（MISRA-C 关注点）」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-010** — 系统应提供「Req-007: 可配置性（参数化）」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-011** — 系统应提供「2. Acceptance Scenarios」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-012** — 系统应提供「Scenario: 上电默认流水」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-013** — 系统应提供「Scenario: 按钮切换模式」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-014** — 系统应提供「Scenario: 消抖（单次按下只切一次）」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-015** — 系统应提供「Scenario: 低功耗空闲」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-016** — 系统应提供「Scenario: 安全配置」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-017** — 系统应提供「3. 非功能需求（NFR）」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-018** — 系统应提供「4. 交付物（pipeline 预期产物）」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-019** — 系统应提供「4a. 参考实现公共 API 契约（唯一事实来源）」能力（SHALL 满足该功能域需求）。
- **SYS-REQ-020** — 系统应提供「4b. 现有测试套件（事实，供 pipeline 文档引用，避免“0 测试”误述）」能力（SHALL 满足该功能域需求）。

## 可追溯性

- 每条 SYS-REQ 的上游来源: 项目 spec 标题（未解析到需求 ID，降级为功能域派生） —— **降级**：无涉众需求文件，SYS 需求由 spec 反推，V 模型方向（STAKE→SYS→SWE）在此倒置。
- SYS-REQ → SWE.1 映射见 `.osh/evidence/sys-to-swe-trace.json`。
