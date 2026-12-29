/**
 * @file Dem.h
 * @brief Diagnostic Event Manager interface (host-build subset)
 */

#ifndef DEM_H
#define DEM_H

#include "Std_Types.h"
#include "Dem_Types.h"

/* 生成代码可能写 Dem_Init(NULL_PTR) 或 Dem_Init(&Dem_Config)，
 * 用 const void* 兼容两种调用。 */
void Dem_Init(const void *ConfigPtr);
void Dem_SetEventStatus(Dem_EventIdType EventId, Dem_EventStatusType EventStatus);
void Dem_ReportErrorStatus(Dem_EventIdType EventId, Dem_EventStatusType EventStatus);

#endif /* DEM_H */
