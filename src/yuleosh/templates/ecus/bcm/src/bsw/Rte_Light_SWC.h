/**
 * @file Rte_Light_SWC.h
 * @brief RTE interface of Light_SWC (host-build stub)
 */

#ifndef RTE_LIGHT_SWC_H
#define RTE_LIGHT_SWC_H

#include "Std_Types.h"

Std_ReturnType Rte_Read_LightCommand(uint8 *Data);
Std_ReturnType Rte_Write_LightStatus(uint8 Status);

#endif /* RTE_LIGHT_SWC_H */
