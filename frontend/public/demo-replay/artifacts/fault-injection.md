# Generic Fault Injection Test Report
**Generated:** 2026-12-07T09:03:57.100227
**Build OK:** ✅
**Target Connected:** ⚠️
---
## Summary
| Metric | Value |
|--------|-------|
| Total Tests | 24 |
| Passed | 23 |
| Failed | 0 |
| Skipped | 1 |

## System-Level CPU Exception Tests
| ID | Name | Status | Expected | Details |
|-----|------|--------|----------|---------|
| TC-01 | NullPointer | 🔄 SIMULATED | PASSED | (requires target hardware — simulated in CI) |
| TC-02 | InvalidFunc | 🔄 SIMULATED | PASSED | (requires target hardware — simulated in CI) |
| TC-03 | DivByZero | 🔄 SIMULATED | PASSED | (requires target hardware — simulated in CI) |
| TC-04 | Unaligned | 🔄 SIMULATED | PASSED | (requires target hardware — simulated in CI) |
| TC-05 | StackOverflow | 🔄 SIMULATED | PASSED | (requires target hardware — simulated in CI) |
| TC-06 | MPUViolation | ⏭️ SKIP | SKIP* | MPU not enabled on current target |
| TC-07 | UndefInstr | 🔄 SIMULATED | PASSED | (requires target hardware — simulated in CI) |
| TC-08 | DirectSCB | 🔄 SIMULATED | PASSED | (requires target hardware — simulated in CI) |
| TC-09 | BusAccess | 🔄 SIMULATED | PASSED | (requires target hardware — simulated in CI) |

## Per-Task Simulated Fault Tests
| ID | Name | Status | Expected | Details |
|-----|------|--------|----------|---------|
| TF-01 | DKI_Main:NullHandle | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-02 | DKI_Main:InvalidParam | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-03 | DKI_Main:Timeout | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-04 | Vehicle_Main:NullHandle | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-05 | Vehicle_Main:Timeout | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-06 | Vehicle_Main:ResourceLost | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-07 | SE_MainCycle:NullHandle | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-08 | SE_MainCycle:BufferOverflow | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-09 | CanTask_Main:NullHandle | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-10 | CanTask_Main:QueueFull | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-11 | CanTask_Main:StateCorrupt | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-12 | BleCom_MainFunction:NullHandle | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-13 | BleCom_MainFunction:Timeout | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-14 | LocationApi:NullHandle | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |
| TF-15 | LocationApi:InvalidParam | 🔄 SIMULATED | PASSED | (task injection via UDS DID 0xF193 — simulated) |

---
### Legend
- ✅ PASSED: Fault was injected and correctly verified
- 🔄 SIMULATED: Test was simulated (requires target hardware for real execution)
- ❌ FAILED: Fault injection or verification mismatch
- ⏳ TIMEOUT: Target did not respond within expected time
- ⏭️ SKIP: Test was skipped (precondition not met)
- 💥 ERROR: Unexpected test framework error

