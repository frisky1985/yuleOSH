/**
 * @file LinIf.h
 * @brief LIN Interface (host-build subset)
 */

#ifndef LINIF_H
#define LINIF_H

#include "Std_Types.h"

void LinIf_Init(const void *ConfigPtr);
void LinIf_Transmit(uint8 Channel, uint8 Data0, uint8 Data1);

#endif /* LINIF_H */
