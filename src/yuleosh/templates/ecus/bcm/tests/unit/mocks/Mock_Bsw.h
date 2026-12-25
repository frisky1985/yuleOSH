/**
 * @file Mock_Bsw.h
 * @brief Minimal CMock-style BSW mocks for host unit tests
 *
 * Expectations are consumed in declaration order.  Every unexpected call and
 * every unconsumed expectation fails the running test, so a test cannot pass
 * without driving the SWC through the calls it declares.
 */

#ifndef MOCK_BSW_H
#define MOCK_BSW_H

#include "Std_Types.h"
#include "Dio.h"
#include "Dem.h"
#include "Pwm.h"

/* ── Fixture ───────────────────────────────────────────────────────── */

void Mock_Reset(void);
void Mock_Verify(void);

/* ── Expectations ──────────────────────────────────────────────────── */

void Dio_WriteChannel_Expect(Dio_ChannelType Channel, Dio_LevelType Level);
void Dio_ReadChannel_ExpectAndReturn(Dio_ChannelType Channel, Dio_LevelType Level);
void Dem_ReportErrorStatus_Expect(Dem_EventIdType EventId, Dem_EventStatusType Status);
void Pwm_Init_Expect(const Pwm_ConfigType *Config);
void Pwm_SetOutputToIdle_Expect(Pwm_ChannelType Channel);
void Pwm_SetDutyCycle_Expect(Pwm_ChannelType Channel, uint16 Duty);
void Pwm_GetDutyCycle_ExpectAndReturn(Pwm_ChannelType Channel, uint16 Duty);

#endif /* MOCK_BSW_H */
