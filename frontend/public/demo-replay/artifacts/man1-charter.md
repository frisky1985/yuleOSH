# 项目章程（MAN.1）

- 生成时间：2026-12-07T01:04:01+00:00
- 章程来源：.osh/project/charter.json（存在=True）

## 项目目的

见下表。

| 字段 | 值 |
|:---|:---|
| 项目目的 | 为 STM32F103C8T6 提供低功耗、可模式切换的 GPIO 流水灯固件参考实现，演示嵌入式固件从需求到合格性的完整工程链路。 |
| 范围与交付 | ['目标硬件 STM32F103C8T6（ARM Cortex-M3，72 MHz，20 KB RAM，64 KB Flash）', 'GPIOA PA0–PA7 驱动 8 路 LED（外接 220 Ω 限流电阻）', 'GPIOB PB0 上拉输入按钮，消抖后循环切换 CHASE/BOUNCE/BLINK_ALL/BREATHE 四种模式', 'TIM2 @ 72 MHz 产生 200 ms 周期中断驱动 pattern step，ISR 最小职责', '空闲 WFI 低功耗（参考实现为占位空操作，EXTI 按钮唤醒列为 target-only future work）', 'RCC/GPIO 寄存器级初始化镜像 led_chaser_target_init() 与 MISRA-C:2012 合规约束', '宿主机 gcc + cmake + ctest 可编译可单测的纯逻辑镜像（HAL 桩）', '不在范围：RTOS、DMA、RTT 日志、OTA、低层驱动自动生成'] |
| 负责人 | 未声明 |
| 预算 | 未声明 |
| 进度 | 未声明 |
| 主要风险 | BREATHE 模式需 PWM：参考实现采用时间分时占空比 PWM，完整呼吸周期为 12.8 s，较 spec 理想语义 1.6 s 慢 8×，属实现手段降级（deviation），目标侧需升级为 TIMx CHx 硬件 PWM 以对齐 spec 字面语义。 |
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
