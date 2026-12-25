/**
 * @file Dem_Types.h
 * @brief Diagnostic Event Manager types (host-build subset)
 */

#ifndef DEM_TYPES_H
#define DEM_TYPES_H

#include "Std_Types.h"

typedef uint32 Dem_EventIdType;
typedef uint8 Dem_EventStatusType;

#define DEM_EVENT_STATUS_PASSED     ((Dem_EventStatusType)0x00U)
#define DEM_EVENT_STATUS_FAILED     ((Dem_EventStatusType)0x01U)
#define DEM_EVENT_STATUS_PREPASSED  ((Dem_EventStatusType)0x02U)
#define DEM_EVENT_STATUS_PREFAILED  ((Dem_EventStatusType)0x03U)

#endif /* DEM_TYPES_H */
