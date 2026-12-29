/**
 * @file Can.h
 * @brief CAN driver interface (host-build subset)
 */

#ifndef CAN_H
#define CAN_H

#include "Std_Types.h"

typedef uint8 Can_ControllerType;
typedef uint32 Can_IdType;

typedef struct
{
    Can_IdType Id;
    uint8      Length;
    uint8      Data[8];
} Can_PduType;

typedef enum
{
    CAN_CS_UNINIT = 0,
    CAN_CS_STARTED = 1,
    CAN_CS_STOPPED = 2,
    CAN_CS_SLEEP = 3
} Can_ControllerStateType;

void Can_Init(const void *ConfigPtr);
Std_ReturnType Can_SetControllerMode(Can_ControllerType Controller, Can_ControllerStateType Transition);
Std_ReturnType Can_Write(Can_ControllerType Controller, const Can_PduType *PduInfo);
/* AUTOSAR 主函数：生成代码在循环里调用，缺声明触发 -Wimplicit-function-declaration。 */
void Can_MainFunction_Write(void);
void Can_MainFunction_Read(void);

#endif /* CAN_H */
