/**
 * @file Dio.h
 * @brief Digital Input/Output driver interface (host-build subset)
 */

#ifndef DIO_H
#define DIO_H

#include "Std_Types.h"

typedef uint8 Dio_ChannelType;
typedef uint8 Dio_LevelType;

#define STD_LOW     ((Dio_LevelType)0x00U)
#define STD_HIGH    ((Dio_LevelType)0x01U)

void Dio_WriteChannel(Dio_ChannelType ChannelId, Dio_LevelType Level);
Dio_LevelType Dio_ReadChannel(Dio_ChannelType ChannelId);

#endif /* DIO_H */
