/* crash_record.h */
#include <stdio.h>
#include <string.h>
#include <zephyr/arch/cpu.h>
#include <zephyr/init.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/shell/shell.h>
#include <crash_record.h>

LOG_MODULE_REGISTER(crash_record, LOG_LEVEL_INF);

#define CHECK(offset, member) BUILD_ASSERT(offsetof(struct crash_record, member) == offset)
CHECK(CRASH_LEVEL, level);
CHECK(CRASH_MSTATUS, mstatus);
CHECK(CRASH_S0, s0);
CHECK(CRASH_A0, a);
CHECK(CRASH_CODE, code);
CHECK(CRASH_NESTED_MEPC, nested_mepc);
CHECK(CRASH_BAD_SP, bad_sp);

#define NONE 0xffffffffu

extern void crash_trap(void);
void sys_arch_reboot(int type);

__noinit struct crash_record crash_record_data;
__noinit __aligned(16) uint8_t crash_stack[CRASH_STACK_SIZE]; /* crash_trap.S */

/* from crash_trap.S, on crash_stack, interrupts off: nothing of the kernel's is used */
__used FUNC_NORETURN void crash_restart(void)
{
	sys_arch_reboot(0);
	CODE_UNREACHABLE;
}

const struct crash_record *crash_record_get(void)
{
	return crash_record_data.magic == CRASH_MAGIC_VALUE ? &crash_record_data : NULL;
}

int crash_record_json(char *buf, size_t size)
{
	const struct crash_record *r = crash_record_get();
	int len;

	if (r == NULL) {
		return snprintf(buf, size, "null");
	}
	len = snprintf(buf, size,
		       "{\"cause\":%u,\"pc\":\"%08x\",\"tval\":\"%08x\",\"ra\":\"%08x\","
		       "\"sp\":\"%08x\",\"code\":\"%08x %08x\",\"bad_sp\":%s,\"nested\":",
		       r->mcause, r->mepc, r->mtval, r->ra, r->sp, r->code[0], r->code[1],
		       r->bad_sp ? "true" : "false");
	if (len < size) {
		len += r->nested_mcause == NONE
			       ? snprintf(buf + len, size - len, "null")
			       : snprintf(buf + len, size - len, "{\"cause\":%u,\"pc\":\"%08x\"}",
					  r->nested_mcause, r->nested_mepc);
	}
	if (len < size) {
		len += snprintf(buf + len, size - len, ",\"starts\":%u}", r->starts);
	}
	return len;
}

static int crash_record_init(void)
{
	/* noinit: anything after power-up, the record after a restart */
	if (crash_record_data.magic == CRASH_MAGIC_VALUE) {
		crash_record_data.starts = crash_record_data.level ? 1 : crash_record_data.starts + 1;
	} else {
		memset(&crash_record_data, 0, sizeof(crash_record_data));
	}
	crash_record_data.level = 0;
	csr_write(mtvec, (uintptr_t)crash_trap);
	return 0;
}

static int crash_record_report(void)
{
	static char text[320];

	if (crash_record_get() != NULL) {
		crash_record_json(text, sizeof(text));
		LOG_WRN("crashed since power-up: %s", text);
	}
	return 0;
}

SYS_INIT(crash_record_init, EARLY, 0);
SYS_INIT(crash_record_report, APPLICATION, 0);

#ifdef CONFIG_SHELL
static int cmd_show(const struct shell *sh, size_t argc, char **argv)
{
	static char text[320];

	crash_record_json(text, sizeof(text));
	shell_print(sh, "%s", text);
	return 0;
}

static int cmd_clear(const struct shell *sh, size_t argc, char **argv)
{
	crash_record_data.magic = 0;
	return 0;
}

#ifdef CONFIG_CRASH_RECORD_TEST
static void illegal(void)
{
	__asm__ volatile(".insn 2, 0x0000");
}

static void in_interrupt(struct k_timer *timer)
{
	illegal();
}

static K_TIMER_DEFINE(crash_timer, in_interrupt, NULL);

/* the handler's code replaced in RAM: a restart loads the image again */
static void spoil(void *function)
{
	*(volatile uint16_t *)function = 0;
	__asm__ volatile("fence\nfence.i");
}

static int cmd_test(const struct shell *sh, size_t argc, char **argv)
{
	extern void z_fatal_error(unsigned int reason, const struct arch_esf *esf);

	if (strcmp(argv[1], "illegal") == 0) {
		illegal();
	} else if (strcmp(argv[1], "interrupt") == 0) {
		k_timer_start(&crash_timer, K_MSEC(10), K_NO_WAIT);
	} else if (strcmp(argv[1], "panic") == 0) {
		k_panic();
	} else if (strcmp(argv[1], "nested") == 0) {
		spoil(z_fatal_error); /* the crash of 2026-12-23 */
		illegal();
	} else if (strcmp(argv[1], "third") == 0) {
		spoil(z_fatal_error);
		spoil(sys_arch_reboot);
		illegal();
	} else if (strcmp(argv[1], "stack") == 0) {
		__asm__ volatile("li sp, 0x54a81de5\nsw zero, 0(sp)");
	} else {
		shell_error(sh, "illegal, interrupt, panic, nested, third or stack");
		return -EINVAL;
	}
	return 0;
}
#endif

SHELL_STATIC_SUBCMD_SET_CREATE(crash_commands,
	SHELL_CMD(show, NULL, "the last crash since power-up", cmd_show),
	SHELL_CMD(clear, NULL, "forget it", cmd_clear),
	IF_ENABLED(CONFIG_CRASH_RECORD_TEST,
		   (SHELL_CMD_ARG(test, NULL, "crash: illegal|interrupt|panic|nested|third|stack",
				  cmd_test, 2, 0),))
	SHELL_SUBCMD_SET_END);
SHELL_CMD_REGISTER(crash, &crash_commands, "Crash record", cmd_show);
#endif
