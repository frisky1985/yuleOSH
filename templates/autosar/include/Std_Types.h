/**
 * @file Std_Types.h
 * @brief Minimal AUTOSAR standard type definitions (host-test stub).
 *
 * yuleASR BSW platform normally provides this header. This minimal stub lets
 * the autosar template's host tests (unit + system qualification) compile
 * without the full YULEASR_HOME checkout. It mirrors the subset of symbols
 * the config headers and tests reference.
 */

#ifndef STD_TYPES_H
#define STD_TYPES_H

#include <stdint.h>
#include <stdbool.h>

/* ─── Standard integer aliases (AUTOSAR convention) ──────────── */
typedef uint8_t   uint8;
typedef uint16_t  uint16;
typedef uint32_t  uint32;
typedef int8_t    sint8;
typedef int16_t   sint16;
typedef int32_t   sint32;

/* ─── Boolean ────────────────────────────────────────────────── */
typedef bool      boolean;
/* 2027-01-02: 生成代码常用 TRUE/FALSE 字面量（AUTOSAR 里由 Compiler.h /
 * Platform_Types.h 提供），最小 stub 缺它们会让一份正确实现编不过
 * （实测 ScmCan.c: `static boolean x = FALSE;` → 'FALSE' undeclared）。
 * 带 #ifndef 保护，工程若已定义不会被覆盖。 */
#ifndef TRUE
#define TRUE   1
#endif
#ifndef FALSE
#define FALSE  0
#endif

/* ─── Standard Return Type ───────────────────────────────────── */
typedef uint8     Std_ReturnType;
#define E_OK      0x00U
#define E_NOT_OK  0x01U

/* ─── Standard ON/OFF ────────────────────────────────────────── */
#ifndef STD_ON
#define STD_ON   0x01U
#endif
#ifndef STD_OFF
#define STD_OFF  0x00U
#endif

/* ─── Invalid / null handles ────────────────────────────────── */
#define NULL_PTR ((void *)0)
/* 2027-01-02: 生成代码常写 `ptr == NULL`（C 习惯写法）。AUTOSAR 体系用
 * NULL_PTR，但最小 stub 若不给 NULL，一份正确实现会编不过
 * （实测 ScmPwr.c: `'NULL' undeclared`，连带阻断依赖切片）。带保护，
 * 已包含 stddef.h 的工程不会被覆盖。 */
#ifndef NULL
#define NULL ((void *)0)
#endif

#endif /* STD_TYPES_H */
