/**
 * @file Rte_Wiper_SWC.h
 * @brief RTE interface of Wiper_SWC (host-build stub)
 */

#ifndef RTE_WIPER_SWC_H
#define RTE_WIPER_SWC_H

#include "Std_Types.h"

Std_ReturnType Rte_Read_WiperCommand(uint8 *Command);
Std_ReturnType Rte_Read_WiperModeRequest(uint8 *Mode);
Std_ReturnType Rte_Read_RainSensor(uint16 *RainValue);
Std_ReturnType Rte_Write_WiperStatus(uint8 Mode, uint8 Speed);
Std_ReturnType Rte_Write_WiperParkRequest(uint8 Request);

#endif /* RTE_WIPER_SWC_H */
