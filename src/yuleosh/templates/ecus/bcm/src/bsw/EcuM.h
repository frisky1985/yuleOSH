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

void EcuM_Init(void);
Std_ReturnType EcuM_RequestRUN(EcuM_WakeupSourceType Source);
void EcuM_StartWakeupSource(EcuM_WakeupSourceType Source);
void EcuM_StopWakeupSource(EcuM_WakeupSourceType Source);
void EcuM_GoDown(void);

#endif /* ECUM_H */
