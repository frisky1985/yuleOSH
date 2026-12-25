/**
 * @file Mock_Bsw.c
 * @brief Minimal CMock-style BSW mock implementation
 *
 * The queue is strict FIFO: the SWC must issue exactly the declared calls in
 * the declared order.  Unexpected calls and unconsumed expectations both fail
 * the running Unity test (see Mock_Verify()).
 */

#include <stdio.h>

#include "Mock_Bsw.h"
#include "unity.h"

#include "Rte_Door_SWC.h"
#include "Rte_Light_SWC.h"
#include "Icu.h"
#include "LinIf.h"

#define MOCK_MAX_EXPECTATIONS 64

typedef enum {
    EXP_DIO_WRITE = 1,
    EXP_DIO_READ,
    EXP_DEM_REPORT,
    EXP_PWM_INIT,
    EXP_PWM_IDLE,
    EXP_PWM_SET,
    EXP_PWM_GET
} MockKind;

typedef struct {
    MockKind kind;
    uint32   arg0;
    uint32   arg1;
    const void *ptr;
} MockExpectation;

static MockExpectation mock_queue[MOCK_MAX_EXPECTATIONS];
static int mock_head;
static int mock_tail;
static int mock_failures;

/* PWM configuration referenced by the SWCs and by Pwm_Init_Expect(). */
const Pwm_ConfigType Pwm_Config = { 1000U, 0U };

static void mock_push(MockKind kind, uint32 arg0, uint32 arg1, const void *ptr)
{
    if (mock_tail >= MOCK_MAX_EXPECTATIONS) {
        UnityFail("Mock_Bsw: expectation queue overflow", __LINE__);
        return;
    }
    mock_queue[mock_tail].kind = kind;
    mock_queue[mock_tail].arg0 = arg0;
    mock_queue[mock_tail].arg1 = arg1;
    mock_queue[mock_tail].ptr  = ptr;
    mock_tail++;
}

static MockExpectation *mock_pop(MockKind kind, uint32 arg0, uint32 arg1)
{
    if (mock_head >= mock_tail) {
        mock_failures++;
        UnityFail("Mock_Bsw: unexpected call (no expectation left)", __LINE__);
        return NULL;
    }
    MockExpectation *expected = &mock_queue[mock_head];
    /* For value-returning calls arg1 holds the return value, not an argument. */
    const int arg1_is_return_value =
        (kind == EXP_DIO_READ) || (kind == EXP_PWM_GET);
    if (expected->kind != kind || expected->arg0 != arg0
        || (!arg1_is_return_value && expected->arg1 != arg1)) {
        mock_failures++;
        UnityFail("Mock_Bsw: call does not match the next expectation", __LINE__);
        return NULL;
    }
    mock_head++;
    return expected;
}

void Mock_Reset(void)
{
    mock_head = 0;
    mock_tail = 0;
    mock_failures = 0;
}

void Mock_Verify(void)
{
    if (mock_head != mock_tail) {
        char msg[96];
        (void)snprintf(msg, sizeof(msg),
                       "Mock_Bsw: %d expectation(s) not consumed", mock_tail - mock_head);
        mock_failures++;
        UnityFail(msg, __LINE__);
    }
}

/* ── Expectation API ───────────────────────────────────────────────── */

void Dio_WriteChannel_Expect(Dio_ChannelType Channel, Dio_LevelType Level)
{
    mock_push(EXP_DIO_WRITE, (uint32)Channel, (uint32)Level, NULL);
}

void Dio_ReadChannel_ExpectAndReturn(Dio_ChannelType Channel, Dio_LevelType Level)
{
    mock_push(EXP_DIO_READ, (uint32)Channel, (uint32)Level, NULL);
}

void Dem_ReportErrorStatus_Expect(Dem_EventIdType EventId, Dem_EventStatusType Status)
{
    mock_push(EXP_DEM_REPORT, (uint32)EventId, (uint32)Status, NULL);
}

void Pwm_Init_Expect(const Pwm_ConfigType *Config)
{
    mock_push(EXP_PWM_INIT, 0U, 0U, Config);
}

void Pwm_SetOutputToIdle_Expect(Pwm_ChannelType Channel)
{
    mock_push(EXP_PWM_IDLE, (uint32)Channel, 0U, NULL);
}

void Pwm_SetDutyCycle_Expect(Pwm_ChannelType Channel, uint16 Duty)
{
    mock_push(EXP_PWM_SET, (uint32)Channel, (uint32)Duty, NULL);
}

void Pwm_GetDutyCycle_ExpectAndReturn(Pwm_ChannelType Channel, uint16 Duty)
{
    mock_push(EXP_PWM_GET, (uint32)Channel, (uint32)Duty, NULL);
}

/* ── Mocked BSW implementations ────────────────────────────────────── */

void Dio_WriteChannel(Dio_ChannelType ChannelId, Dio_LevelType Level)
{
    (void)mock_pop(EXP_DIO_WRITE, (uint32)ChannelId, (uint32)Level);
}

Dio_LevelType Dio_ReadChannel(Dio_ChannelType ChannelId)
{
    MockExpectation *expected = mock_pop(EXP_DIO_READ, (uint32)ChannelId, 0U);
    return (expected != NULL) ? (Dio_LevelType)expected->arg1 : (Dio_LevelType)0U;
}

void Dem_ReportErrorStatus(Dem_EventIdType EventId, Dem_EventStatusType EventStatus)
{
    (void)mock_pop(EXP_DEM_REPORT, (uint32)EventId, (uint32)EventStatus);
}

void Pwm_Init(const Pwm_ConfigType *ConfigPtr)
{
    MockExpectation *expected = mock_pop(EXP_PWM_INIT, 0U, 0U);
    if (expected != NULL && expected->ptr != (const void *)ConfigPtr) {
        UnityFail("Mock_Bsw: Pwm_Init called with unexpected config", __LINE__);
    }
}

void Pwm_SetOutputToIdle(Pwm_ChannelType Channel)
{
    (void)mock_pop(EXP_PWM_IDLE, (uint32)Channel, 0U);
}

void Pwm_SetDutyCycle(Pwm_ChannelType Channel, uint16 Duty)
{
    (void)mock_pop(EXP_PWM_SET, (uint32)Channel, (uint32)Duty);
}

uint16 Pwm_GetDutyCycle(Pwm_ChannelType Channel)
{
    MockExpectation *expected = mock_pop(EXP_PWM_GET, (uint32)Channel, 0U);
    return (expected != NULL) ? (uint16)expected->arg1 : (uint16)0U;
}

/* ── RTE / ICUM / LINIF stubs (not under test here) ────────────────── */

Std_ReturnType Rte_Read_DoorLockCommand(uint8 *Data)
{
    if (Data != NULL_PTR) {
        *Data = 0U;
    }
    return E_OK;
}

Std_ReturnType Rte_Read_UnlockMask(uint8 *Data)
{
    if (Data != NULL_PTR) {
        *Data = 0U;
    }
    return E_OK;
}

Std_ReturnType Rte_Write_DoorStatus(uint8 DoorIndex, uint8 Status)
{
    (void)DoorIndex;
    (void)Status;
    return E_OK;
}

Std_ReturnType Rte_Read_MirrorCommand(uint8 *Data)
{
    if (Data != NULL_PTR) {
        *Data = 0U;
    }
    return E_OK;
}

Std_ReturnType Rte_Read_MirrorPositionH(uint8 *Data)
{
    if (Data != NULL_PTR) {
        *Data = 0U;
    }
    return E_OK;
}

Std_ReturnType Rte_Read_MirrorPositionV(uint8 *Data)
{
    if (Data != NULL_PTR) {
        *Data = 0U;
    }
    return E_OK;
}

Std_ReturnType Rte_Read_LightCommand(uint8 *Data)
{
    if (Data != NULL_PTR) {
        *Data = 0U;
    }
    return E_OK;
}

Std_ReturnType Rte_Write_LightStatus(uint8 Status)
{
    (void)Status;
    return E_OK;
}

uint32 Icu_GetInputState(uint8 Channel)
{
    (void)Channel;
    return 0U;
}

void LinIf_Transmit(uint8 Channel, uint8 Data0, uint8 Data1)
{
    (void)Channel;
    (void)Data0;
    (void)Data1;
}
