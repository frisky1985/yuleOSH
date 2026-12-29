/**
 * @file EcuM.h
 * @brief ECU State Manager interface (host-build subset)
 */

#ifndef ECUM_H
#define ECUM_H

#include "Std_Types.h"

typedef enum
{
    ECUM_WAKEUP_SOURCE_LIN = 0,
    ECUM_WAKEUP_SOURCE_CAN = 1,
    ECUM_WAKEUP_SOURCE_KL15 = 2
} EcuM_WakeupSourceType;

/* AUTOSAR EcuM 常用类型：生成代码会声明 EcuM_UserType 形参/变量。 */
typedef uint8 EcuM_UserType;

typedef struct
{
    uint32 Reserved;
} EcuM_ConfigType;

extern const EcuM_ConfigType EcuM_Config;

void EcuM_Init(const void *ConfigPtr);
Std_ReturnType EcuM_RequestRUN(EcuM_WakeupSourceType Source);
void EcuM_StartWakeupSource(EcuM_WakeupSourceType Source);
void EcuM_StopWakeupSource(EcuM_WakeupSourceType Source);
void EcuM_GoDown(void);

#endif /* ECUM_H */
