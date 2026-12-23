/*
 * The first fault, kept over the restart that follows it.
 *
 * Zephyr's fault handler reports a fault and calls k_sys_fatal_error_handler, which restarts
 * the firmware. A fault within that report never got there: it was reported again, faulted
 * again, and so on down through the whole RAM (2026-12-23: 9447 times, the board silent until a
 * power cycle and the first fault nearly lost). With CONFIG_CRASH_RECORD a trap entry in front
 * of Zephyr's (crash_trap.S) saves the first fault without using the stack and lets Zephyr
 * report it; on a second one, or when the stack pointer is not in RAM, it restarts the firmware
 * at once from a stack of its own, and on a third it only jumps to the bootloader. Interrupts
 * go through it to Zephyr's entry.
 *
 * What it cannot help: a report that hangs without a fault, and a trap entry that itself does
 * not execute as written (it runs from the same RAM and cache as everything).
 */
#ifndef CRASH_RECORD_H
#define CRASH_RECORD_H

/* struct crash_record's offsets, for crash_trap.S */
#define CRASH_MAGIC_VALUE 0x48535243 /* "CRSH" */
#define CRASH_MAGIC   0
#define CRASH_LEVEL   4
#define CRASH_MCAUSE  8
#define CRASH_MEPC    12
#define CRASH_MTVAL   16
#define CRASH_MSTATUS 20
#define CRASH_RA      24
#define CRASH_SP      28
#define CRASH_T0      32
#define CRASH_T1      36
#define CRASH_S0      40
#define CRASH_A0      44
#define CRASH_CODE    76
#define CRASH_NESTED_MCAUSE 84
#define CRASH_NESTED_MEPC   88
#define CRASH_BAD_SP  92

#define CRASH_STACK_SIZE 1024

#ifndef _ASMLANGUAGE
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

struct crash_record {
	uint32_t magic;   /* a crash is recorded */
	uint32_t level;   /* faults since the start */
	uint32_t mcause, mepc, mtval, mstatus;
	uint32_t ra, sp, t0, t1, s0, a[8];
	uint32_t code[2]; /* what the RAM held at mepc (word aligned): against the image */
	uint32_t nested_mcause, nested_mepc; /* the second fault, 0xffffffff: none */
	uint32_t bad_sp;  /* the stack pointer was not in RAM: no report was tried */
	uint32_t starts;  /* starts since the crash, 1 in the one that follows it */
};

/* the last crash since power-up, NULL without one */
const struct crash_record *crash_record_get(void);

/* it as JSON, "null" without one; returns the length */
int crash_record_json(char *buf, size_t size);
#endif

#endif
