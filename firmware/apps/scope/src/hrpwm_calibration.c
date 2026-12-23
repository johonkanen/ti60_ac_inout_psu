/*
 * The high-resolution PWM's calibration at start-up: the tables and trims of
 * fpga/hrpwm/scripts/measure_phase_shift.py from a file in the flash into the FPGA
 * (fine_phase_shift_harness.vhd), which loses them with every reload and power cycle.
 *
 * They hold only for the routed image they were measured on, so the file names it: the CRC-32
 * of the application image and its build register. Any other image is left as it is, with its
 * even tables. The outputs are low while the registers are written; should those not read back,
 * they stay low.
 *
 *   GET  /hrpwm_calibration    what became of it
 *   POST /hrpwm_calibration    loads the file again (after the script has written a new one)
 *
 * The file, little endian, is struct calibration_file; "measure_phase_shift.py store" writes it.
 */
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <zephyr/devicetree.h>
#include <zephyr/fs/fs.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/net/http/server.h>
#include <zephyr/sys/crc.h>
#include <zephyr/sys/sys_io.h>
#include <fpga_update.h>
#include "scope.h"

LOG_MODULE_REGISTER(hrpwm_calibration, LOG_LEVEL_INF);

#define SCOPE_NODE DT_INST(0, hvhdl_scope_capture)
#define REGISTER(a) (DT_REG_ADDR_BY_NAME(SCOPE_NODE, registers) + 4 * (uintptr_t)(a))

/* fine_phase_shift_harness.vhd */
#define MODE       REGISTER(1400 + 3)
#define MODE_RUN   BIT(0)
#define HARNESS    REGISTER(1400 + 8)
#define HARNESS_ID 0x48500000u
#define SCHEME     REGISTER(1400 + 11)
#define SCHEME_PHASE_SHIFT 2
#define TAPS       REGISTER(1400 + 15)
#define TRIM(i)    REGISTER(1400 + 24 + (i))
#define TABLE_WORD REGISTER(1400 + 32)
#define TABLE_DATA REGISTER(1400 + 33)
#define TABLE_SUM  REGISTER(1400 + 34)
#define BUILD      REGISTER(1335)       /* the commit, bit 31 with changes */

#define PATH     "/web/hrpwm_calibration.bin"
#define MAGIC    0x4c435048u /* "HPCL" */
#define VERSION  1
#define EDGES    8              /* output 1's rise and fall, output 2's, ... */
#define ENTRIES  256            /* of a fast clock */
#define FAST_CLOCKS 6           /* in a pwm clock, each with a table of its own in the FPGA */
#define MAX_TRIM 2047

struct calibration_file {
	uint32_t magic;
	uint32_t version;
	uint32_t image;         /* the application image's CRC-32 */
	uint32_t build;
	uint32_t trims[EDGES];
	uint8_t taps[EDGES][ENTRIES];
	uint32_t crc32;         /* of all before it */
};

static struct calibration_file file;
static const char *state = "not looked for";
static uint32_t running;

static int read_file(void)
{
	struct fs_dirent entry;
	struct fs_file_t f;
	ssize_t n;

	if (fs_stat(PATH, &entry) != 0) {
		return -ENOENT;
	}
	if (entry.size != sizeof(file)) {
		return -EINVAL;
	}
	fs_file_t_init(&f);
	if (fs_open(&f, PATH, FS_O_READ) != 0) {
		return -EIO;
	}
	n = fs_read(&f, &file, sizeof(file));
	fs_close(&f);
	if (n != sizeof(file) || file.magic != MAGIC || file.version != VERSION ||
	    crc32_ieee((const uint8_t *)&file, offsetof(struct calibration_file, crc32)) !=
		    file.crc32) {
		return -EINVAL;
	}
	return 0;
}

static bool in_range(void)
{
	uint32_t taps = sys_read32(TAPS);

	for (int e = 0; e < EDGES; e++) {
		if (file.trims[e] > MAX_TRIM) {
			return false;
		}
		for (int i = 0; i < ENTRIES; i++) {
			if (file.taps[e][i] >= taps) {
				return false;
			}
		}
	}
	return true;
}

/* the FPGA counts and adds up what it took */
static bool write_table(int e)
{
	const uint8_t *t = file.taps[e];
	uint32_t sum = 0;

	sys_write32(512 * e, TABLE_WORD);
	for (int clock = 0; clock < FAST_CLOCKS; clock++) {
		for (int i = 0; i < ENTRIES; i += 4) {
			sys_write32(t[i] | t[i + 1] << 8 | t[i + 2] << 16 | (uint32_t)t[i + 3] << 24,
				    TABLE_DATA);
			sum += t[i] + t[i + 1] + t[i + 2] + t[i + 3];
		}
	}
	return sys_read32(TABLE_SUM) == sum &&
	       sys_read32(TABLE_WORD) == 512 * e + FAST_CLOCKS * ENTRIES / 4;
}

static bool write_all(void)
{
	bool ok = true;

	for (int e = 0; e < EDGES; e++) {
		sys_write32(file.trims[e], TRIM(e));
		ok = ok && sys_read32(TRIM(e)) == file.trims[e] && write_table(e);
	}
	return ok;
}

void hrpwm_calibration_load(void)
{
	uint32_t mode;
	int ret;

	running = 0;
	if (sys_read32(HARNESS) != HARNESS_ID || sys_read32(SCHEME) != SCHEME_PHASE_SHIFT) {
		state = "no phase shift modulator in this image";
		return;
	}
	ret = read_file();
	if (ret == -ENOENT) {
		state = "no file";
	} else if (ret != 0) {
		state = "the file is damaged";
	} else if (!fpga_update_running_image(&running)) {
		state = "the running image is not the one in the flash";
	} else if (running != file.image || sys_read32(BUILD) != file.build) {
		state = "the file is another image's";
	} else if (!in_range()) {
		state = "the file has values the lines do not take";
	} else {
		mode = sys_read32(MODE);
		sys_write32(mode & ~MODE_RUN, MODE);
		k_msleep(10); /* the modulator stops at a period's end */
		if (write_all()) {
			sys_write32(mode, MODE);
			state = "loaded";
			LOG_INF("calibration of image %08x loaded", running);
			return;
		}
		state = "not taken by the FPGA: the outputs are off";
		LOG_ERR("%s", state);
		return;
	}
	LOG_WRN("not calibrated: %s", state);
}

static int calibration_cb(struct http_client_ctx *client, enum http_transaction_status status,
			  const struct http_request_ctx *request_ctx,
			  struct http_response_ctx *response, void *user_data)
{
	static char reply[192];

	ARG_UNUSED(request_ctx);
	ARG_UNUSED(user_data);

	if (status == HTTP_SERVER_TRANSACTION_ABORTED ||
	    status == HTTP_SERVER_TRANSACTION_COMPLETE ||
	    (client->method == HTTP_POST && status != HTTP_SERVER_REQUEST_DATA_FINAL)) {
		return 0;
	}
	if (client->method == HTTP_POST) {
		hrpwm_calibration_load();
	}
	response->status = HTTP_200_OK;
	response->body = (const uint8_t *)reply;
	response->body_len = snprintf(reply, sizeof(reply),
				      "{\"loaded\":%s,\"state\":\"%s\",\"image\":\"%08x\","
				      "\"build\":%u}\n",
				      strcmp(state, "loaded") == 0 ? "true" : "false", state,
				      running, sys_read32(BUILD));
	response->final_chunk = true;
	return 0;
}

struct http_resource_detail_dynamic hrpwm_calibration_resource = {
	.common = {
		.type = HTTP_RESOURCE_TYPE_DYNAMIC,
		.bitmask_of_supported_http_methods = BIT(HTTP_GET) | BIT(HTTP_POST),
		.content_type = "application/json",
	},
	.cb = calibration_cb,
};
