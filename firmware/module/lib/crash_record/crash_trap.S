/*
 * The trap entry, crash_record.h. mscratch is free: Zephyr uses it only with SMP or user mode.
 * Nothing here uses the stack until the second fault, and that a stack of its own.
 */
#include <zephyr/toolchain.h>
#include <zephyr/linker/sections.h>
#include <zephyr/devicetree.h>
#include <crash_record.h>

#define RAM_START DT_REG_ADDR(DT_CHOSEN(zephyr_sram))
#define RAM_END   (RAM_START + DT_REG_SIZE(DT_CHOSEN(zephyr_sram)))
#define IMAGE_START DT_REG_ADDR(DT_CHOSEN(zephyr_flash))
#define EXC_ECALL_M 11
#define ESF_ROOM  512 /* at least this much RAM below the stack pointer for the report's start */

GTEXT(crash_trap)
GTEXT(_isr_wrapper)
GTEXT(crash_restart)
GDATA(crash_record_data)
GDATA(crash_stack)

	.balign 4
SECTION_FUNC(TEXT, crash_trap)
	csrw mscratch, t0
	csrr t0, mcause
	bgez t0, exception
to_zephyr:
	csrr t0, mscratch
	j _isr_wrapper

exception:
	la t0, crash_record_data
	sw t1, CRASH_T1(t0)
	lw t1, CRASH_LEVEL(t0)
	bnez t1, nested

	/* k_panic and k_oops: Zephyr's own way, a fault in the report is then the first here */
	csrr t1, mcause
	addi t1, t1, -EXC_ECALL_M
	beqz t1, ecall

	li t1, 1
	sw t1, CRASH_LEVEL(t0)
	csrr t1, mcause
	sw t1, CRASH_MCAUSE(t0)
	csrr t1, mepc
	sw t1, CRASH_MEPC(t0)
	csrr t1, mtval
	sw t1, CRASH_MTVAL(t0)
	csrr t1, mstatus
	sw t1, CRASH_MSTATUS(t0)
	csrr t1, mscratch
	sw t1, CRASH_T0(t0)
	sw ra, CRASH_RA(t0)
	sw sp, CRASH_SP(t0)
	sw s0, CRASH_S0(t0)
	sw a0, (CRASH_A0 + 0)(t0)
	sw a1, (CRASH_A0 + 4)(t0)
	sw a2, (CRASH_A0 + 8)(t0)
	sw a3, (CRASH_A0 + 12)(t0)
	sw a4, (CRASH_A0 + 16)(t0)
	sw a5, (CRASH_A0 + 20)(t0)
	sw a6, (CRASH_A0 + 24)(t0)
	sw a7, (CRASH_A0 + 28)(t0)
	li t1, -1
	sw t1, CRASH_NESTED_MCAUSE(t0)
	sw t1, CRASH_NESTED_MEPC(t0)
	sw zero, CRASH_BAD_SP(t0)
	sw zero, CRASH_CODE(t0)
	sw zero, (CRASH_CODE + 4)(t0)
	li t1, CRASH_MAGIC_VALUE
	sw t1, CRASH_MAGIC(t0)

	/* a0 is saved: the code at mepc, where that is in the image or the RAM */
	csrr t1, mepc
	andi t1, t1, -4
	li a0, IMAGE_START
	bltu t1, a0, code_done
	li a0, RAM_END - 8
	bgtu t1, a0, code_done
	lw a0, 0(t1)
	sw a0, CRASH_CODE(t0)
	lw a0, 4(t1)
	sw a0, (CRASH_CODE + 4)(t0)
code_done:
	andi a0, sp, 3
	bnez a0, bad_sp
	li a0, RAM_START + ESF_ROOM
	bltu sp, a0, bad_sp
	li a0, RAM_END
	bgtu sp, a0, bad_sp
	lw a0, CRASH_A0(t0)
ecall:
	lw t1, CRASH_T1(t0)
	j to_zephyr

bad_sp:
	li t1, 1
	sw t1, CRASH_BAD_SP(t0)
	j restart

nested:
	addi t1, t1, -1
	bnez t1, bootloader /* the restart faulted as well */
	csrr t1, mcause
	sw t1, CRASH_NESTED_MCAUSE(t0)
	csrr t1, mepc
	sw t1, CRASH_NESTED_MEPC(t0)
restart:
	li t1, 2
	sw t1, CRASH_LEVEL(t0)
	la sp, crash_stack + CRASH_STACK_SIZE
	fence.i
	j crash_restart

bootloader:
	csrw mie, zero
	fence
	fence.i
	li t0, CONFIG_CRASH_RECORD_RESTART_ADDRESS
	jr t0
