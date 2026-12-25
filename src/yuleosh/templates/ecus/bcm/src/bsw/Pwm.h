/**
 * @file Pwm.h
 * @brief PWM driver interface (host-build subset)
 */

#ifndef PWM_H
#define PWM_H

#include "Std_Types.h"

typedef uint8 Pwm_ChannelType;

typedef struct {
    uint16 Period;
    uint16 DefaultDuty;
} Pwm_ConfigType;

/* Configured PWM channels (defined once by the BSW configuration). */
extern const Pwm_ConfigType Pwm_Config;

void Pwm_Init(const Pwm_ConfigType *ConfigPtr);
void Pwm_SetOutputToIdle(Pwm_ChannelType Channel);
void Pwm_SetDutyCycle(Pwm_ChannelType Channel, uint16 Duty);
uint16 Pwm_GetDutyCycle(Pwm_ChannelType Channel);

#endif /* PWM_H */
