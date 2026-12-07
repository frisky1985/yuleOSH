# Architecture Design — GPIO LED Chaser Firmware

> Version: 0.1.0 · Status: Draft · Scope: `run-20261207-090114`
> Derived from `spec.md` (Req-001…Req-007) and the reference implementation in `src/`.

---

## 1. Project Overview

| Item | Value |
|------|-------|
| Language | C (C99, freestanding-friendly) |
| Target (nominal) | STM32F103C8T6, Cortex-M3 @ 72 MHz (see §5.1 deviation table) |
| Host build | `gcc` + `make` (super-loop logic mirrored on host) |
| Source modules | 2 files — `src/led_chaser.h` (public API + compile-time constants), `src/main.c` (implementation + super-loop) |
| Test assets | `tests/test_main.c`, `tests/system/scenario_test.c` |
| Test harness | custom-Check — inline `CHECK` assertions executed by the host `make test` target |
| HAL strategy | Host-simulation seam (`gpio_write` / `gpio_read` / `gpio_write_mask` backed by `g_gpio_out` / `g_gpio_in` stub arrays) |
| Register reference | `led_chaser_target_init()` populates a `target_state_t` mirror; unit-tested, not codegen'd |
| Requirement set | 7 SHALL-level requirements (Req-001…Req-007), 5 acceptance scenarios |

The firmware is a **single-threaded super-loop** with one periodic interrupt source (TIM2, 200 ms). All pattern logic is expressed as **pure functions** over a position index, so the entire state machine is host-testable without any silicon. The only target-coupled code is the register mirror and the HAL seam.

---

## 2. Directory Structure

```
run-20261207-090114/
├── src/
│   ├── led_chaser.h      # Public API contract (spec §4a), compile-time constants (Req-007)
│   └── main.c            # Implementation: state machine, pure mask/duty functions,
│                         #   HAL stubs, target register mirror, super-loop entry
├── tests/
│   ├── test_main.c       # Unit-level custom-Check assertions (Req-001…Req-006, MISRA guard)
│   └── system/
│       └── scenario_test.c  # Scenario-level assertions mirroring spec §2
└── (build artifacts: host binary + test runner via make)
```

**Module roles**

- **`src/led_chaser.h`** — the single source of truth for the API. It declares the `led_mode_t` enum, the seven compile-time constants (`LED_TICK_MS`, `LED_COUNT`, `LED_DEFAULT_MODE`, `LED_PWM_STEPS`, `LED_DEBOUNCE_MS`, `LED_DEBOUNCE_TICKS`, `LED_TIMER_PERIOD_MS`), the lifecycle/control functions, the pure mask/duty functions, the `target_state_t` mirror type, and the HAL stub prototypes. Every downstream document must align to these exact signatures.
- **`src/main.c`** — holds all mutable state (`g_pos`, `g_dir`, `g_pwm_phase`, `g_mode`, `g_tick_pending`, `g_tick_count`, `g_switched`, debounce counters) and implements:
  - the pure functions `led_chaser_chase_mask`, `led_chaser_bounce_mask`, `led_chaser_breathe_duty`, `led_chaser_breathe_mask`;
  - the state-advancing `led_chaser_tick()` and the minimal `led_chaser_on_timer_isr()`;
  - the debounced `led_chaser_handle_button()`;
  - the HAL stubs and the `led_chaser_target_init()` register mirror;
  - the super-loop `main()`.
- **`tests/test_main.c`** — unit assertions against the pure functions, the tick/ISR split, the debounce latch, and the register mirror (including write ordering).
- **`tests/system/scenario_test.c`** — end-to-end scenario assertions corresponding to the five acceptance scenarios in spec §2.

---

## 3. Bounded Contexts

The specification decomposes into four bounded contexts. Each owns its state and exposes a narrow interface; none reaches into another's internals.

### 3.1 Pattern Generation (Req-001, Req-002)
Owns the mapping *position → 8-bit output mask*. Four strategies share one interface shape (`pos → mask`), selected by `led_mode_t`:
- `CHASE`: `led_chaser_chase_mask(pos)` — single bit, wraps at `LED_COUNT`.
- `BOUNCE`: `led_chaser_bounce_mask(pos)` — single bit; direction is advanced inside `led_chaser_tick()`, not passed as a parameter.
- `BLINK_ALL`: inlined in `led_chaser_current_mask()` as `(g_pos & 1) ? 0xFF : 0x00` — deliberately not extracted into a separate function.
- `BREATHE`: `led_chaser_breathe_duty(phase)` (triangular duty level) composed with `led_chaser_breathe_mask(phase, pwm_phase)` (time-sliced on/off).

### 3.2 Timing & Scheduling (Req-003, Req-005)
Owns the tick contract. `led_chaser_on_timer_isr()` has **minimal responsibility**: set `g_tick_pending` and increment `g_tick_count`. It does **not** advance the pattern. Pattern advancement happens in `led_chaser_tick()`, called from the super-loop when the pending flag is observed. `led_chaser_wfi()` is the idle seam.

### 3.3 Input Handling (Req-002, Req-004)
Owns button sampling and debounce. `led_chaser_handle_button()` is called once per tick from the super-loop (never from the ISR). It counts consecutive stable-low samples against `LED_DEBOUNCE_TICKS` and uses the `g_switched` latch to guarantee one mode advance per physical press.

### 3.4 Platform / HAL (Req-006, Req-007)
Owns the boundary between portable logic and hardware. Contains the HAL stub functions, the `target_state_t` register mirror, and the compile-time constants. On host, the HAL writes into `g_gpio_out`; on target, the same call sites map to `RCC`/`GPIOx` register writes.

---

## 4. Architecture Decision Records

### ADR-001 — Pure-function pattern core with a thin mutable shell
**Context.** The spec demands host-testability (NFR "可测试性") and O(1) per-tick computation (NFR "确定性"). Register-dependent logic cannot be unit-tested on a host.

**Decision.** All pattern computation is expressed as pure functions over an index (`chase_mask`, `bounce_mask`, `breathe_duty`, `breathe_mask`). Mutable state (`g_pos`, `g_dir`, `g_pwm_phase`, `g_mode`) lives in a thin shell (`led_chaser_tick`, `led_chaser_current_mask`) that calls the pure functions. No pure function reads or writes globals.

**Consequences.** The state machine is fully exercisable by custom-Check assertions with no hardware. The cost is a small indirection layer and the discipline of keeping direction state out of `bounce_mask` (it takes only `pos`). This directly satisfies the spec's prohibition on adding a `dir` parameter to `led_chaser_bounce_mask`.

### ADR-002 — TIM2 periodic interrupt as the sole time base; SysTick rejected
**Context.** Req-003 requires a hardware-timer-driven 200 ms step and forbids busy-waiting. Req-005 requires idle `WFI` with wake only on TIM2/SysTick/EXTI. A 1 kHz SysTick would wake the core every millisecond, negating the low-power benefit.

**Decision.** TIM2 generates the 200 ms period interrupt (`PSC = 7199`, `ARR = 1999`, derived from 72 MHz: (7199+1)·(1999+1)/72e6 = 200 ms). SysTick@1 kHz is explicitly rejected; if SysTick were ever used it must be prescaled to 200 ms before serving as a wake source. The ISR is minimal — it sets `g_tick_pending` and increments `g_tick_count` only.

**Consequences.** One wake per 200 ms, maximizing sleep residency. Pattern computation is deferred to the super-loop, keeping ISR latency bounded. The `PSC`/`ARR` values are captured in the `target_state_t` mirror and asserted by tests.

### ADR-003 — Time-sliced duty-cycle PWM for BREATHE (host-compilable), with explicit 8× slowdown deviation
**Context.** Req-002 makes BREATHE a SHALL mode with a genuine duty-cycle breathing effect (dark → bright → dark triangular wave). The reference implementation must compile and test on a host with no hardware PWM peripheral.

**Decision.** BREATHE is implemented as **time-sliced duty-cycle PWM**. `led_chaser_breathe_duty(phase)` returns the triangular duty level for phase 0..7 as the sequence `0, 2, 4, 6, 8, 6, 4, 2` (endpoints 0, midpoint `LED_PWM_STEPS = 8` full duty, symmetric descent; phase 7 → 2, not 0). `led_chaser_breathe_mask(phase, pwm_phase)` compares the carrier sub-phase against the duty level to emit `0xFF` or `0x00`.

**Runtime mechanism (as implemented).** In `led_chaser_tick()`, the carrier sub-phase `g_pwm_phase` advances **one level per tick** (0..`LED_PWM_STEPS`−1, i.e. 0..7). The breathing phase `g_pos` advances one level **only when `g_pwm_phase` wraps** — i.e. once every 8 ticks. Consequently:
- **One PWM carrier period = 8 ticks × 200 ms = 1.6 s** (the 8 duty levels are time-sliced across 8 ticks).
- **One complete triangular breathing cycle = 8 phases × 8 ticks = 64 ticks × 200 ms = 12.8 s.**

The two figures differ by 8× and must not be conflated.

**Deviation (must be recorded).** The spec's ideal semantics place the 8 sub-phases *within a single 200 ms tick*, giving a complete breath of ≈1.6 s. The reference implementation advances only one sub-phase per tick, so the complete breath is 12.8 s — **8× slower than the spec's ideal semantics**. This is an **implementation-means degradation, not a semantic degradation**: the "genuine duty-cycle breathing" SHALL is still met. On target, TIMx CHx hardware PWM (or calling `breathe_mask` eight times per tick and averaging) upgrades to the spec's literal 1.6 s breath. The gap analysis must record this as a deviation. Silent degradation (constant `0xFF`, or LED-count stepping) is forbidden.

**Consequences.** BREATHE is host-testable and visually correct in shape, at the cost of a slower cycle on the reference build. The implicit coupling between `LED_PWM_STEPS` and `LED_COUNT` (both currently 8) is a latent fault: if the constants diverge, the phase-advance logic breaks. This coupling is documented as a design risk (§5.2).

### ADR-004 — Register mirror instead of codegen'd driver
**Context.** Req-006 requires a compilable, reviewable register-init sequence for STM32F103C8T6, but the pipeline must not depend on codegen to produce it.

**Decision.** `led_chaser_target_init()` populates a `target_state_t` struct with the exact register values (`apb2enr = 0x0C`, `gpioa_crl = 0x22222222`, `gpiob_crl = 0x00000008`, `gpiob_odr |= 0x1`, `tim2_psc = 7199`, `tim2_arr = 1999`) and records the write order in `init_order[]` / `init_order_len`. The mirror is unit-tested, including the ordering invariant that `apb2enr` (clock enable) is written first.

**Consequences.** The register sequence is reviewed and regression-tested rather than blindly generated. The mirror is a *description* of target writes, not a live driver; on target the same values are written to real registers under `LED_CHASER_TARGET`.

---

## 5. Key Design Considerations

### 5.1 HAL boundary and target deviations

The HAL functions (`gpio_write`, `gpio_read`, `gpio_write_mask`) are a **host-simulation seam**. On the host they read/write the `g_gpio_out` / `g_gpio_in` stub arrays; they are **not** real silicon drivers. No concrete MCU peripheral (real register map, radio/PHY, hardware PWM) is implemented in this reference build.

| Deviation | Spec ideal | Reference implementation | Disposition |
|-----------|-----------|--------------------------|-------------|
| BREATHE timing | 8 sub-phases within one 200 ms tick → breath ≈1.6 s | One sub-phase per tick → breath = 12.8 s (8× slower) | Implementation-means degradation; upgrade via TIMx CHx hardware PWM on target |
| EXTI button wake | PB0 EXTI wake from `WFI` | Not implemented; `led_chaser_wfi()` is a no-op placeholder | Target-only future work (needs NVIC EXTI line + PB0 ISR) |
| MCU part | STM32F103C8T6 | Register mirror only; no live silicon binding | Target-specific; mirror is reviewed, not executed on hardware |
| Hardware PWM | TIMx CHx duty modulation | Time-sliced software PWM | Same as BREATHE row |

### 5.2 Constraints and trade-offs

- **Implicit constant coupling.** `LED_PWM_STEPS` and `LED_COUNT` are both 8; the phase-advance logic in `led_chaser_tick()` depends on this equality. Divergence is a latent fault — flagged as a design risk, not a silent assumption.
- **Debounce quantization.** `LED_DEBOUNCE_TICKS = 2` at a 200 ms tick means ≥400 ms of stable-low, comfortably covering the 50 ms nominal floor (`LED_DEBOUNCE_MS`). Because the button is sampled exactly once per tick, tick-counting and time-counting are strictly equivalent — there is no "call-count masquerading as milliseconds" hazard.
- **ISR minimality.** The ISR touches only `g_tick_pending` and `g_tick_count` (both `volatile`). All pattern work is in the super-loop, keeping ISR latency bounded and satisfying Req-003.
- **MISRA-C:2012 posture.** Deterministic types only (`uint8_t`/`uint32_t`), no implicit int, no unbounded loops, no `goto`, `volatile` reserved for ISR-shared state. `led_chaser_set_mode()` ignores out-of-range values (tested). Advisory deviations, if any, are recorded in gap analysis.
- **Footprint.** Pure functions and a small state set keep the reference well within the <4 KB Flash / <1 KB RAM budget.

### 5.3 Patterns used

- **Strategy-by-index** for the four pattern modes (uniform `pos → mask` shape).
- **Flag-and-poll** decoupling of ISR from super-loop (`g_tick_pending`).
- **Latch** (`g_switched`) for one-press-one-advance semantics.
- **Mirror object** (`target_state_t`) for reviewable register configuration.

---

## 6. Design Units

| DES-ID | Module | Satisfies | Interfaces |
|--------|--------|-----------|------------|
| DES-001 | `src/led_chaser.h` — compile-time constants | Req-007 | `LED_TICK_MS`, `LED_COUNT`, `LED_DEFAULT_MODE`, `LED_PWM_STEPS`, `LED_DEBOUNCE_MS`, `LED_DEBOUNCE_TICKS`, `LED_TIMER_PERIOD_MS` |
| DES-002 | `src/main.c` — chase pattern | Req-001 | `led_chaser_chase_mask(uint8_t pos)` |
| DES-003 | `src/main.c` — bounce pattern | Req-002 | `led_chaser_bounce_mask(uint8_t pos)`; direction advanced in `led_chaser_tick()` |
| DES-004 | `src/main.c` — blink-all + mode dispatch | Req-002 | `led_chaser_current_mask(void)` (inlines `(g_pos&1)?0xFF:0x00`), `led_chaser_set_mode(led_mode_t)`, `led_chaser_get_mode(void)` |
| DES-005 | `src/main.c` — BREATHE duty/mask | Req-002 | `led_chaser_breathe_duty(uint8_t phase)`, `led_chaser_breathe_mask(uint8_t phase, uint8_t pwm_phase)` |
| DES-006 | `src/main.c` — tick engine & ISR split | Req-003 | `led_chaser_tick(void)`, `led_chaser_on_timer_isr(void)`, `led_chaser_tick_count(void)`, `led_chaser_tick_pending(void)` |
| DES-007 | `src/main.c` — button debounce | Req-004 | `led_chaser_handle_button(void)` |
| DES-008 | `src/main.c` — idle/WFI seam | Req-005 | `led_chaser_wfi(void)` |
| DES-009 | `src/main.c` — HAL stubs + register mirror | Req-006 | `gpio_write`, `gpio_read`, `gpio_write_mask`, `led_chaser_target_init(void)`, `led_chaser_target_state(void)`, `target_state_t` |
| DES-010 | `src/main.c` — lifecycle & super-loop | Req-001, Req-003, Req-005 | `led_chaser_init(void)`, `main(void)` |
| DES-011 | `tests/test_main.c`, `tests/system/scenario_test.c` — verification | Req-001, Req-002, Req-003, Req-004, Req-005, Req-006, Req-007 | custom-Check `CHECK` assertions via host `make test` |

**Coverage check.** Every requirement Req-001…Req-007 appears in at least one row's *Satisfies* column: Req-001 (DES-002, DES-010, DES-011), Req-002 (DES-003, DES-004, DES-005, DES-011), Req-003 (DES-006, DES-010, DES-011), Req-004 (DES-007, DES-011), Req-005 (DES-008, DES-010, DES-011), Req-006 (DES-009, DES-011), Req-007 (DES-001, DES-011). Every row carries a `DES-xxx` identifier and satisfies at least one requirement.

---

*End of architecture document.*