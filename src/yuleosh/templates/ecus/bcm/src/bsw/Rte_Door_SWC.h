/**
 * @file Rte_Door_SWC.h
 * @brief RTE interface of Door_SWC (host-build stub)
 */

#ifndef RTE_DOOR_SWC_H
#define RTE_DOOR_SWC_H

#include "Std_Types.h"

Std_ReturnType Rte_Read_DoorLockCommand(uint8 *Data);
Std_ReturnType Rte_Read_UnlockMask(uint8 *Data);
Std_ReturnType Rte_Write_DoorStatus(uint8 DoorIndex, uint8 Status);
Std_ReturnType Rte_Read_MirrorCommand(uint8 *Data);
Std_ReturnType Rte_Read_MirrorPositionH(uint8 *Data);
Std_ReturnType Rte_Read_MirrorPositionV(uint8 *Data);

#endif /* RTE_DOOR_SWC_H */
