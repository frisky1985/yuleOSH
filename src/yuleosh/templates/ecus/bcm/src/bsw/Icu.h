/**
 * @file Icu.h
 * @brief Input Capture Unit driver interface (host-build subset)
 */

#ifndef ICU_H
#define ICU_H

#include "Std_Types.h"

/* AUTOSAR ICU 常用接口：生成代码普遍调用 Icu_Init / Icu_StartChannel，
 * 缺声明会触发 -Wimplicit-function-declaration。 */
void Icu_Init(const void *ConfigPtr);
void Icu_StartChannel(uint8 Channel);
void Icu_StopChannel(uint8 Channel);
uint32 Icu_GetEdgeNumbers(uint8 Channel);
uint32 Icu_GetInputState(uint8 Channel);

#endif /* ICU_H */
