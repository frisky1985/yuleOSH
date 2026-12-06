# 项目章程（MAN.1）

- 生成时间：2026-12-06T17:05:59+00:00
- 章程来源：.osh/project/charter.json（存在=True）

## 项目目的

见下表。

| 字段 | 值 |
|:---|:---|
| 项目目的 | 为 STM32F103C8T6 提供低功耗、可模式切换的 GPIO 流水灯固件参考实现，并演示从需求到合格性的完整嵌入式工程链路。 |
| 范围与交付 | ['目标硬件 STM32F103C8T6（Blue Pill，ARM Cortex-M3，72 MHz，20 KB RAM，64 KB Flash）', 'GPIOA PA0–PA7 驱动 8 路 LED（外接 220 Ω 限流电阻）', 'GPIOB PB0 按钮输入（低有效、外部上拉）', 'TIM2 @ 72 MHz HSE 派生 200 ms 周期中断驱动 pattern step', 'RCC + GPIOx 寄存器级初始化（无 LL/HAL 依赖）', '宿主机可编译参考实现（gcc + cmake + ctest，HAL 桩 g_gpio_out 模拟端口输出）', '不在范围：RTOS、DMA、RTT 日志、OTA、低层驱动自动生成、EXTI 按钮唤醒（target-only future work）'] |
| 负责人 | 未声明 |
| 预算 | 未声明 |
| 进度 | 未声明 |
| 主要风险 | BREATHE 模式需 PWM：参考实现采用时间分时占空比 PWM，每 tick 仅推进一级子相，完整呼吸周期为 12.8 s，较 spec 理想语义（约 1.6 s）慢 8×，属实现手段降级，须在差距分析中记为 deviation；目标侧有硬件 PWM 资源时应升级为 TIMx CHx 硬件占空比调制。 |
## 范围与交付

- 范围以 `docs/system-requirements.md` 为准。
- 待人工确认：交付物清单、验收标准、合同约束。

## 角色与资源

- 项目负责人、架构师、测试负责人角色待明确。
- 待人工确认：资源分配、外包比例、关键技能缺口。

## 预算与进度

- 预算与进度基线以 MAN.3 的里程碑为准。
- 待人工确认：风险储备预算与关键路径。

## 数据来源

- `file:.osh/project/charter.json`
- `auto:pipeline:man1-charter (LLM)`
