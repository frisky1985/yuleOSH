/**
 * @file Mcu.h
 * @brief MCU driver interface (host-build subset)
 */

#ifndef MCU_H
#define MCU_H

#include "Std_Types.h"

typedef enum
{
    MCU_MODE_NORMAL = 0,
    MCU_MODE_STOP   = 1,
    MCU_MODE_SLEEP  = 2,
    MCU_MODE_RESET  = 3
} Mcu_ModeType;

typedef enum
{
    MCU_RESET_POWER_ON = 0,
    MCU_RESET_WATCHDOG = 1,
    MCU_RESET_SOFTWARE = 2,
    MCU_RESET_EXTERNAL = 3
} Mcu_ResetType;

/* AUTOSAR 风格配置对象：生成代码普遍写 Mcu_Init(&Mcu_Config) 并用
 * Mcu_ConfigType 声明局部指针；缺这两个符号会直接 unknown type name。 */
typedef struct
{
    uint32_t ClockHz;
} Mcu_ConfigType;

extern const Mcu_ConfigType Mcu_Config;

void Mcu_Init(const void *ConfigPtr);
Std_ReturnType Mcu_SetMode(Mcu_ModeType Mode);
Mcu_ResetType Mcu_GetResetReason(void);
void Mcu_PerformReset(void);

#endif /* MCU_H */
