/**
 * @file Dio.h
 * @brief Digital Input/Output driver interface (host-build subset)
 */

#ifndef DIO_H
#define DIO_H

#include "Std_Types.h"

typedef uint8 Dio_ChannelType;
typedef uint8 Dio_LevelType;
typedef uint32 Dio_PortLevelType;

typedef struct
{
    uint8 Reserved;
} Dio_ConfigType;

/* Host-build stub: 输出通道组配置由集成层提供（无 Dio.c 实现）。 */
extern const Dio_ConfigType Dio_Config_Outputs;

#define STD_LOW     ((Dio_LevelType)0x00U)
#define STD_HIGH    ((Dio_LevelType)0x01U)

void Dio_WriteChannel(Dio_ChannelType ChannelId, Dio_LevelType Level);
Dio_LevelType Dio_ReadChannel(Dio_ChannelType ChannelId);
void Dio_WriteChannelGroup(const Dio_ConfigType *ConfigPtr, Dio_PortLevelType Level);

#endif /* DIO_H */
