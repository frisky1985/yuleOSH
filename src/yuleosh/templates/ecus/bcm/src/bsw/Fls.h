/**
 * @file Fls.h
 * @brief Flash driver interface (host-build subset)
 */

#ifndef FLS_H
#define FLS_H

#include "Std_Types.h"

typedef uint32 Fls_AddressType;
typedef uint32 Fls_LengthType;

typedef enum
{
    MEMIF_UNINIT = 0,
    MEMIF_IDLE   = 1,
    MEMIF_BUSY   = 2
} MemIf_StatusType;

void Fls_Init(const void *ConfigPtr);
Std_ReturnType Fls_Read(Fls_AddressType TargetAddress, uint8 *SourceAddressPtr, Fls_LengthType Length);
Std_ReturnType Fls_Write(Fls_AddressType TargetAddress, const uint8 *SourceAddressPtr, Fls_LengthType Length);
Std_ReturnType Fls_Erase(Fls_AddressType TargetAddress, Fls_LengthType Length);
MemIf_StatusType Fls_GetStatus(void);

#endif /* FLS_H */
