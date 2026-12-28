/**
 * @file Gpt.h
 * @brief GPT timer driver interface (host-build subset)
 */

#ifndef GPT_H
#define GPT_H

#include "Std_Types.h"

typedef uint8 Gpt_ChannelType;
typedef uint32 Gpt_ValueType;

typedef enum
{
    GPT_MODE_NORMAL = 0,
    GPT_MODE_SLEEP  = 1
} Gpt_ModeType;

void Gpt_Init(const void *ConfigPtr);
Std_ReturnType Gpt_StartTimer(Gpt_ChannelType Channel, Gpt_ValueType Value);
Std_ReturnType Gpt_StopTimer(Gpt_ChannelType Channel);
Gpt_ValueType Gpt_GetTimeElapsed(Gpt_ChannelType Channel);
Std_ReturnType Gpt_SetMode(Gpt_ModeType Mode);

#endif /* GPT_H */
