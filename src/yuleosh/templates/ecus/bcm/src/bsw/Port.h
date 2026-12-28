/**
 * @file Port.h
 * @brief Port driver interface (host-build subset)
 */

#ifndef PORT_H
#define PORT_H

#include "Std_Types.h"

typedef uint16 Port_PinType;
typedef uint8  Port_PinModeType;

void Port_Init(const void *ConfigPtr);
void Port_SetPinMode(Port_PinType Pin, Port_PinModeType Mode);

#endif /* PORT_H */
