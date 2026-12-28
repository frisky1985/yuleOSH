/**
 * @file Adc.h
 * @brief ADC driver interface (host-build subset)
 */

#ifndef ADC_H
#define ADC_H

#include "Std_Types.h"

typedef uint8  Adc_GroupType;
typedef uint16 Adc_ValueGroupType;

typedef struct
{
    uint8 Reserved;
} Adc_ConfigType;

/* Host-build stub: 配置对象由集成层提供（无 Adc.c 实现）。 */
extern const Adc_ConfigType Adc_Config;

void Adc_Init(const Adc_ConfigType *ConfigPtr);
Std_ReturnType Adc_StartGroupConversion(Adc_GroupType Group);
Std_ReturnType Adc_ReadGroup(Adc_GroupType Group, Adc_ValueGroupType *DataBufferPtr);

#endif /* ADC_H */
