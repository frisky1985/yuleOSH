/**
 * @file Dem.h
 * @brief Diagnostic Event Manager interface (host-build subset)
 */

#ifndef DEM_H
#define DEM_H

#include "Std_Types.h"
#include "Dem_Types.h"

void Dem_ReportErrorStatus(Dem_EventIdType EventId, Dem_EventStatusType EventStatus);

#endif /* DEM_H */
