# Architecture Design — GPIO LED Chaser Firmware (`run-20261207-010336`)

> Version: 0.1.0 | Status: Draft | Scope: reference firmware for STM32F103C8T6 (host-simulatable)
> Requirement authority: `spec.md` §1 `Req-001`~`Req-007` (7 SHALL clauses, §4c single source of truth)
> API authority: `spec.md` §4a — `src/led_chaser.h` exact signatures

---

## 1. Project Overview

| Item | Value |
|------|-------|
| Language | C (C99, `stdint.h` fixed-width types only) |
| Target | STM32F103C8T6 (Cortex-M3, 72 MHz HSE, 20 KB RAM / 64 KB Flash) — **target profile only** |
| Host build | `gcc` + `make` (host-simulation mirror) |
| Source modules | 2 files — `src/led_chaser.h` (public API + compile-time constants), `src/main.c` (implementation + super-loop) |
| Test suite | `tests/test_main.c` + `tests/system/scenario_test.c`, **59 inline `CHECK` assertions**, custom-Check harness driven by host `make test` |
| Test framework | custom-Check (in-repo assertion macro; **not** Unity, **not** CTest/CMake) |
| Coverage | no report collected — *pending measurement*, not fabricated |
| ASIL | not declared — no safety integrity claim is made |
| HAL layer | **host-simulation seam** (`g_gpio_out` / `g_gpio_in` stub arrays, `gpio_write*` / `gpio_read` stubs) |

The firmware is a super-loop application: a 200 ms timer tick (modelled on the host by an explicit `led_chaser_tick()` call) advances a pattern state machine, a debounced button handler cycles four display modes, and an idle hook models `WFI`. All target-specific register programming is expressed as a **compilable mirror** (`target_state_t`) rather than executed silicon access.

---

## 2. Directory Structure

```
run-20261207-010336/
├── src/
│   ├── led_chaser.h      # Public API contract + Req-007 compile-time constants
│   └── main.c            # Pattern state machine, button debounce, HAL stubs,
│                         #   target_state_t register mirror, super-loop
├── tests/
│   ├── test_main.c       # Unit-level CHECK assertions (pure functions, masks,
│   │                     #   debounce, register mirror + write order)
│   └── system/
│       └── scenario_test.c  # Scenario-level assertions (mode cycling, tick advance)
└── (build) Makefile / host toolchain
```

**Module roles**

- **`src/led_chaser.h`** — the single source of truth for configuration (`LED_TICK_MS`, `LED_COUNT`, `LED_DEFAULT_MODE`, `LED_PWM_STEPS`, `LED_DEBOUNCE_MS`, `LED_DEBOUNCE_TICKS`, `LED_TIMER_PERIOD_MS`) and the entire public API surface listed in spec §4a. It also carries the `led_mode_t` enum (`LED_MODE_CHASE` … `LED_MODE_COUNT`) and the `target_state_t` mirror type. No implementation lives here.
- **`src/main.c`** — owns all mutable state: `g_pos` (pattern position), `g_mode`, `g_dir` (bounce direction), `g_pwm_phase` (BREATHE sub-phase), `g_tick_pending`, `g_tick_count`, `g_switched` (one-press-one-switch latch), and the debounce counter. It implements the pure mask/duty functions, the tick state machine, the button handler, the ISR hook, the HAL stubs, and `led_chaser_target_init()`.
- **`tests/test_main.c`** — exercises pure functions and the register mirror directly; asserts the initialization write order (`init_order[0] == 0`, i.e. `APB2ENR` first).
- **`tests/system/scenario_test.c`** — drives the public API through acceptance-style sequences (init → tick → wrap; press → mode advance; held press → single advance).

---

## 3. Bounded Contexts

The specification decomposes into four bounded contexts with explicit, narrow interfaces between them:

| Context | Responsibility | Owns | Requirements |
|---------|----------------|------|--------------|
| **Pattern Generation** | Pure, side-effect-free computation of the 8-bit output mask for a given position/phase | `led_chaser_chase_mask`, `led_chaser_bounce_mask`, `led_chaser_breathe_duty`, `led_chaser_breathe_mask` | Req-001, Req-002 (BREATHE) |
| **Timing & Scheduling** | 200 ms tick production, ISR minimality, idle sleep | `led_chaser_on_timer_isr`, `led_chaser_tick`, `led_chaser_wfi`, `g_tick_pending`, `g_tick_count` | Req-003, Req-005 |
| **Input & Mode State Machine** | Debounced button sampling, mode cycling, direction/sub-phase advancement | `led_chaser_handle_button`, `led_chaser_set_mode`, `led_chaser_get_mode`, `g_mode`, `g_dir`, `g_pwm_phase`, `g_switched` | Req-002, Req-004 |
| **Board Bring-Up / HAL Seam** | Clock enable ordering, pin configuration, register mirror, host stubs | `led_chaser_target_init`, `led_chaser_target_state`, `gpio_write*`, `gpio_read`, `target_state_t` | Req-006, Req-007 |

**Context map.** *Board Bring-Up* is upstream of everything (no GPIO access before clock enable). *Timing* publishes a tick event consumed by *Input* and by the pattern-advance path. *Pattern Generation* is a pure downstream of *Input* state — it never writes state, which is what makes it host-testable. *Input* is the only context that mutates mode/direction; the pattern functions receive position as a parameter and cannot corrupt it.

---

## 4. Architecture Decision Records

### ADR-001: Host-simulation HAL seam instead of real peripheral drivers

**Context.** The pipeline must run build, unit test, and MISRA audit on a host (`gcc`), with no board attached. Real STM32 register access would be untestable and uncompilable off-target.

**Decision.** All GPIO access goes through `gpio_write(port, pin, val)`, `gpio_read(port, pin)`, and `gpio_write_mask(port, mask)`, backed on the host by `g_gpio_out` / `g_gpio_in` arrays. Target-specific register programming is captured as a **data mirror** (`target_state_t`: `apb2enr`, `gpioa_crl`, `gpiob_crl`, `gpiob_odr`, `tim2_psc`, `tim2_arr`, plus `init_order[]` / `init_order_len`) populated by `led_chaser_target_init()` and asserted by unit tests.

**Consequences.**
- (+) The register sequence is *reviewed and unit-tested*, not blindly generated; write ordering is verifiable (`APB2ENR` at `init_order[0]`).
- (+) The same source compiles on host and target; only the HAL bodies swap.
- (−) The mirror is **not** a silicon driver: no real register map is written, no radio/PHY/peripheral is exercised. Concrete MCU peripheral behaviour remains target-only work (see §7 deviation table).
- (−) Host tests validate logic, not interrupt timing or electrical behaviour.

### ADR-002: TIM2 200 ms periodic interrupt as the sole pattern timebase (SysTick rejected)

**Context.** Req-003 mandates a hardware timer interrupt and explicitly forbids busy-waiting. Two candidates existed: TIM2 with `PSC=7199`, `ARR=1999` (→ (7199+1)·(1999+1)/72 MHz = 200 ms), or SysTick at 1 kHz.

**Decision.** **TIM2 @ 200 ms** is adopted, per the single ruling in spec §1 Req-003. **SysTick@1 kHz is explicitly rejected**: a 1 ms wake-up would defeat the Req-005 low-power benefit; SysTick would only be acceptable if pre-divided to 200 ms.

**Consequences.**
- (+) One wake-up per 200 ms; idle CPU time is genuinely sleepable.
- (+) `LED_TIMER_PERIOD_MS` aliases `LED_TICK_MS`, keeping one timebase constant.
- (−) On the host, the tick is *simulated* by direct `led_chaser_tick()` calls; real ISR latency/jitter is out of test scope.
- (−) The ISR hook `led_chaser_on_timer_isr()` is deliberately minimal — it only sets `g_tick_pending` and increments `g_tick_count`; it must **not** advance the pattern. Pattern advancement belongs to `led_chaser_tick()` in the super-loop, and the test suite asserts this separation.

### ADR-003: Time-sliced duty-cycle PWM for BREATHE (software, no hardware PWM channel)

**Context.** Req-002 makes BREATHE a **SHALL** mode with a genuine duty-cycle ramp (dark → bright → dark triangular wave), and forbids silent degradation such as a constant `0xFF` or an LED-count staircase. The reference implementation has no TIMx CHx hardware PWM channel available in the host mirror.

**Decision.** Implement BREATHE as **time-sliced duty-cycle PWM** using two pure functions: `led_chaser_breathe_duty(phase)` returns the triangular duty level, and `led_chaser_breathe_mask(phase, pwm_phase)` returns `0xFF` or `0x00` by comparing the sub-phase against the duty level. The duty sequence over phases 0..7 is `0, 2, 4, 6, 8, 6, 4, 2` (endpoints 0, midpoint `LED_PWM_STEPS = 8` = full duty, symmetric descent; phase 7 → 2, not 0).

**Runtime mechanism (as implemented, exactly).** In `led_chaser_tick()`, the PWM carrier sub-phase `g_pwm_phase` advances **one level per tick** over `0..LED_PWM_STEPS-1` (0..7). The breathing phase `g_pos` advances **one level only when `g_pwm_phase` wraps**, i.e. once every 8 ticks, over `0..LED_COUNT-1` (0..7). This is correct only because `LED_COUNT == LED_PWM_STEPS == 8` today — a **latent coupling**: if the two constants diverge, the breathing ramp breaks. This coupling is a documented design hazard, not a feature.

**Timing consequences (must not be conflated).**
- One **PWM carrier period** = 8 ticks × 200 ms = **1.6 s** (the 8 duty levels are time-multiplexed across 8 ticks).
- One **complete triangular breathing cycle** = 8 phases × 8 ticks = 64 ticks × 200 ms = **12.8 s**.

**Deviation (recorded, same treatment as EXTI / hardware PWM).** The spec's ideal semantics are "modulate with `LED_PWM_STEPS = 8` sub-phases *within a single 200 ms tick*", i.e. a complete breath of ≈ 1.6 s. The reference implementation advances only one sub-phase per tick, so a complete breath takes **12.8 s — 8× slower than the spec's ideal semantics**. This is an **implementation-means degradation, not a semantic degradation**: the "true duty-cycle breathing" SHALL is still satisfied. The target side can upgrade to the spec's literal 1.6 s by using TIMx CHx hardware PWM, or by calling `breathe_mask` eight times per tick and taking the time average. The gap analysis must record this as a deviation.

**Consequences.**
- (+) BREATHE is genuinely duty-modulated and fully host-testable (both all-on and all-off sub-phases are observable).
- (−) 8× slower than ideal; requires the `LED_COUNT == LED_PWM_STEPS` invariant to hold.
- (−) No hardware PWM channel is implemented; that remains target-only work.

### ADR-004: Debounce counted in ticks, not raw call counts

**Context.** Req-004 requires time-unit debounce (nominal ≥ 50 ms) and forbids auto-repeat from a held press. The button is sampled once per 200 ms tick.

**Decision.** Count **consecutive stably-low ticks**: a press registers only after PB0 is low for ≥ `LED_DEBOUNCE_TICKS = 2` consecutive ticks (≥ 400 ms), which fully covers the 50 ms floor. Because sampling is exactly once per tick, tick-counting and time-counting are strictly equivalent here — there is no "call count masquerading as milliseconds" hazard. A `g_switched` latch guarantees one press = one mode advance.

**Consequences.**
- (+) Robust against mechanical bounce; no multi-mode jumps.
- (+) Debounce is testable by feeding synthetic tick sequences.
- (−) Worst-case response latency is ~400 ms — acceptable for a display mode switch, but it is a real UX cost of the 200 ms sampling granularity.

---

## 5. Key Design Considerations

**Constraints.**
- **Clock-before-access (Req-006).** `RCC->APB2ENR` must be written first; the mirror encodes this via `init_order[]` with `apb2enr` at index 0, and the test suite asserts the ordering. Touching `GPIOx` with the clock off can HardFault on some MCUs.
- **Pin configuration.** PA0–PA7 push-pull output at 2 MHz (`GPIOA->CRL = 0x22222222`); PB0 input with pull-up (`GPIOB->CRL = 0x00000008`, `GPIOB->ODR |= 0x1`). No floating or open-drain-without-pull pins.
- **ISR minimality.** The timer ISR sets a flag and increments a counter only; all pattern computation is deferred to the super-loop.
- **Budget.** < 4 KB Flash, < 1 KB RAM (excluding stack).
- **MISRA-C:2012.** Zero required-rule violations targeted; advisory deviations documented. Fixed-width types only, no implicit `int`, no unbounded loops, no `goto`, `volatile` reserved for ISR-shared state.

**Trade-offs.**
- *Purity vs. statefulness*: pattern functions are pure (position passed in), which costs an extra parameter but buys host testability and O(1) determinism per tick.
- *Software PWM vs. hardware PWM*: software time-slicing keeps the host mirror compilable but is 8× slower than ideal (ADR-003).
- *Tick granularity vs. responsiveness*: 200 ms sampling makes debounce trivially correct but bounds button latency.

**Patterns used.** Super-loop with deferred-work flag (ISR → flag → main-loop processing); pure-function pattern generators; data-mirror for hardware configuration; compile-time configuration via `#define` single source of truth (Req-007).

---

## 6. Design Units

| DES-ID | Module | Satisfies | Interfaces |
|--------|--------|-----------|------------|
| DES-001 | `src/led_chaser.h` — configuration constants (`LED_TICK_MS`, `LED_COUNT`, `LED_DEFAULT_MODE`, `LED_PWM_STEPS`, `LED_DEBOUNCE_MS`, `LED_DEBOUNCE_TICKS`, `LED_TIMER_PERIOD_MS`) | Req-007, Req-001, Req-003, Req-004 | `#define` macros; `led_mode_t` enum |
| DES-002 | `src/main.c` — chase pattern generator | Req-001 | `uint8_t led_chaser_chase_mask(uint8_t pos)` |
| DES-003 | `src/main.c` — bounce pattern generator (single bit; direction advanced in `tick()`) | Req-002 | `uint8_t led_chaser_bounce_mask(uint8_t pos)` |
| DES-004 | `src/main.c` — BREATHE duty + time-sliced mask (ADR-003) | Req-002 | `uint8_t led_chaser_breathe_duty(uint8_t phase)`, `uint8_t led_chaser_breathe_mask(uint8_t phase, uint8_t pwm_phase)` |
| DES-005 | `src/main.c` — mode state machine & current-mask composition (BLINK_ALL inline as `(g_pos&1)?0xFF:0x00`) | Req-002, Req-001 | `led_chaser_set_mode`, `led_chaser_get_mode`, `led_chaser_current_mask` |
| DES-006 | `src/main.c` — tick state machine (advances `g_pos`, `g_dir`, `g_pwm_phase`) | Req-001, Req-002, Req-003 | `void led_chaser_tick(void)` |
| DES-007 | `src/main.c` — timer ISR hook (flag + counter only) | Req-003 | `void led_chaser_on_timer_isr(void)`, `led_chaser_tick_pending()`, `led_chaser_tick_count()` |
| DES-008 | `src/main.c` — debounced button handler with `g_switched` latch | Req-004, Req-002 | `void led_chaser_handle_button(void)` |
| DES-009 | `src/main.c` — idle sleep hook (host no-op, target `__WFI`) | Req-005 | `void led_chaser_wfi(void)` |
| DES-010 | `src/main.c` — register mirror & init sequence | Req-006 | `void led_chaser_target_init(void)`, `const target_state_t* led_chaser_target_state(void)` |
| DES-011 | `src/main.c` — HAL host-simulation seam | Req-006, Req-001 | `gpio_write`, `gpio_read`, `gpio_write_mask` |
| DES-012 | `src/main.c` — lifecycle init & super-loop | Req-001, Req-003, Req-005 | `void led_chaser_init(void)`; `main()` |
| DES-013 | `tests/test_main.c`, `tests/system/scenario_test.c` — custom-Check assertion suite (59 inline CHECKs) | Req-001, Req-002, Req-003, Req-004, Req-005, Req-006, Req-007 | host `make test`; `CHECK(...)` macro |

**Coverage check.** Req-001 → DES-001/002/005/006/011/012/013; Req-002 → DES-003/004/005/006/008/013; Req-003 → DES-001/006/007/012/013; Req-004 → DES-001/008/013; Req-005 → DES-009/012/013; Req-006 → DES-010/011/013; Req-007 → DES-001/013. All seven requirements appear in at least one row.

---

## 7. Deviations & Target-Only Work

| ID | Spec expectation | Reference implementation | Status |
|----|------------------|--------------------------|--------|
| DEV-001 | BREATHE completes in ≈1.6 s (8 sub-phases per tick) | 12.8 s (one sub-phase per tick) — 8× slower | Implementation-means degradation; SHALL still met (ADR-003) |
| DEV-002 | EXTI button wake-up from sleep | Not implemented; `led_chaser_wfi()` is a host no-op | Target-only future work (Req-005 scope note) |
| DEV-003 | Hardware PWM on TIMx CHx | Software time-sliced PWM | Target-only upgrade path |
| DEV-004 | Concrete STM32F103C8T6 silicon peripheral drivers | `target_state_t` register **mirror** only; HAL is host-simulation stubs | Not asserted as done |
| DEV-005 | `ctest` green per spec §4b wording | Actual harness is custom-Check + host `make test` (59 CHECKs) | Framework naming corrected to repo reality |

---

## 8. Summary

The architecture separates four bounded contexts — pattern generation (pure), timing/scheduling, input/mode state machine, and board bring-up/HAL seam — behind the exact API contract of `src/led_chaser.h`. Four ADRs fix the key decisions: a host-simulation HAL seam with a tested register mirror (ADR-001), TIM2 as the sole 200 ms timebase with SysTick rejected (ADR-002), software time-sliced PWM for BREATHE with its 8× timing deviation recorded (ADR-003), and tick-counted debounce with a one-press latch (ADR-004). All seven SHALL requirements map to design units, and every target-specific gap is recorded as a deviation rather than claimed as delivered.