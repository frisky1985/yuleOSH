/**
 * @file Wdg.h
 * @brief Watchdog driver interface (host-build subset)
 */

#ifndef WDG_H
#define WDG_H

#include "Std_Types.h"

typedef enum
{
    WDGIF_OFF_MODE   = 0,
    WDGIF_SLOW_MODE  = 1,
    WDGIF_FAST_MODE  = 2
} Wdg_ModeType;

void Wdg_Init(const void *ConfigPtr);
void Wdg_Trigger(void);
Std_ReturnType Wdg_SetMode(Wdg_ModeType Mode);

#endif /* WDG_H */
