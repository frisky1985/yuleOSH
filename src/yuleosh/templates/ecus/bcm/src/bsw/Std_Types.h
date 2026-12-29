/**
 * @file Std_Types.h
 * @brief AUTOSAR standard types (host-build subset)
 *
 * Only the definitions needed to compile the SWCs on the host are provided;
 * the target build uses the MCU vendor's Std_Types.h.
 */

#ifndef STD_TYPES_H
#define STD_TYPES_H

#include <stdint.h>
#include <stddef.h>

typedef uint8_t   uint8;
typedef uint16_t  uint16;
typedef uint32_t  uint32;
typedef int8_t    sint8;
typedef int16_t   sint16;
typedef int32_t   sint32;
typedef uint8_t   boolean;

/* AUTOSAR boolean literals: generated code uses TRUE/FALSE. */
#ifndef TRUE
#define TRUE        ((boolean)1U)
#endif
#ifndef FALSE
#define FALSE       ((boolean)0U)
#endif

typedef uint8_t Std_ReturnType;

#ifndef E_OK
#define E_OK        ((Std_ReturnType)0x00U)
#endif
#ifndef E_NOT_OK
#define E_NOT_OK    ((Std_ReturnType)0x01U)
#endif

/* AUTOSAR memory-class macros are no-ops on the host build. */
#define FUNC(rettype, memclass)                  rettype
#define P2VAR(ptrtype, memclass, ptrclass)       ptrtype *
#define P2CONST(ptrtype, memclass, ptrclass)     const ptrtype *
#define CONSTP2VAR(ptrtype, memclass, ptrclass)  ptrtype * const
#define VAR(vartype, memclass)                   vartype

#ifndef NULL_PTR
#define NULL_PTR ((void *)0)
#endif

#endif /* STD_TYPES_H */
