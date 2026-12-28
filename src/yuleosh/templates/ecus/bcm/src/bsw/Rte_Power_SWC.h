/**
 * @file Rte_Power_SWC.h
 * @brief RTE interface of Power_SWC (host-build stub)
 */

#ifndef RTE_POWER_SWC_H
#define RTE_POWER_SWC_H

#include "Std_Types.h"

Std_ReturnType Rte_Write_PowerMode(uint8 Mode);
Std_ReturnType Rte_Write_Kl15Voltage(uint16 Voltage_mV);
Std_ReturnType Rte_Write_Kl30Voltage(uint16 Voltage_mV);
Std_ReturnType Rte_Read_Kl15State(uint8 *State);
Std_ReturnType Rte_Read_SleepRequest(uint8 *Request);
Std_ReturnType Rte_Write_SleepRequest(uint8 Request);

#endif /* RTE_POWER_SWC_H */
