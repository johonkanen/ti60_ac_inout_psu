/*
 * /reg: read and write the FPGA's high-resolution PWM test registers (fpga/source/hrpwm/
 * hrpwm_harness.vhd, docs/hrpwm_plan.md) from a script, nothing else of the register bus.
 *
 *   GET  /reg?a=<address>[&n=<count>]          reads count registers (default 1) from address
 *   POST /reg?a=<address>&w=<v0>[,<v1>...]     writes v0 to address, v1 to address + 1, ...,
 *                                              then reads them back
 *
 * Addresses are the register bus's (fpga_registers_pkg.vhd), decimal; values decimal or 0x hex.
 * The answer is JSON: {"a":1400,"v":[626,200]}. Everything outside HRPWM_FIRST..HRPWM_LAST is
 * refused (400), so a typo cannot reach the power stage's registers. The request body is
 * ignored: the URL carries everything.
 */
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/devicetree.h>
#include <zephyr/net/http/server.h>
#include <zephyr/sys/sys_io.h>
#include "scope.h"

#define SCOPE_NODE DT_INST(0, hvhdl_scope_capture)
#define REGISTERS  DT_REG_ADDR_BY_NAME(SCOPE_NODE, registers)

/* fpga_registers_pkg.vhd's hrpwm_registers */
#define HRPWM_FIRST 1400
#define HRPWM_LAST  1463
#define MAX_COUNT   (HRPWM_LAST - HRPWM_FIRST + 1)

#define REGISTER(a) (REGISTERS + 4 * (uintptr_t)(a))

static char reply[24 + 12 * MAX_COUNT];

/* the value of name=... in the URL's query, copied into out; false if it is not there */
static bool query_value(const char *url, const char *name, char *out, size_t size)
{
	const char *q = strchr(url, '?');
	size_t n = strlen(name);

	while (q != NULL) {
		q++;
		if (strncmp(q, name, n) == 0 && q[n] == '=') {
			size_t len = strcspn(q + n + 1, "&#");

			if (len >= size) {
				return false;
			}
			memcpy(out, q + n + 1, len);
			out[len] = '\0';
			return true;
		}
		q = strchr(q, '&');
	}
	return false;
}

static bool parse_number(const char *text, char **end, uint32_t *value)
{
	unsigned long v;

	errno = 0;
	v = strtoul(text, end, 0);
	if (errno != 0 || *end == text || v > UINT32_MAX) {
		return false;
	}
	*value = (uint32_t)v;
	return true;
}

static void respond(struct http_response_ctx *response, enum http_status status, size_t len)
{
	response->status = status;
	response->body = (const uint8_t *)reply;
	response->body_len = len;
	response->final_chunk = true;
}

static void refuse(struct http_response_ctx *response, const char *why)
{
	respond(response, HTTP_400_BAD_REQUEST,
		snprintf(reply, sizeof(reply), "{\"error\":\"%s\"}\n", why));
}

static int reg_cb(struct http_client_ctx *client, enum http_transaction_status status,
		  const struct http_request_ctx *request_ctx, struct http_response_ctx *response,
		  void *user_data)
{
	const char *url = (const char *)client->url_buffer;
	char text[12 * MAX_COUNT];
	uint32_t address, count = 1, value;
	char *end;

	ARG_UNUSED(request_ctx);
	ARG_UNUSED(user_data);

	if (status == HTTP_SERVER_TRANSACTION_ABORTED ||
	    status == HTTP_SERVER_TRANSACTION_COMPLETE) {
		return 0;
	}
	/* a POST's body, if any, is ignored: answer once, at its end */
	if (client->method == HTTP_POST && status != HTTP_SERVER_REQUEST_DATA_FINAL) {
		return 0;
	}

	if (!query_value(url, "a", text, sizeof(text)) || !parse_number(text, &end, &address) ||
	    *end != '\0') {
		refuse(response, "a=<address> missing");
		return 0;
	}

	if (client->method == HTTP_POST) {
		const char *p;

		if (!query_value(url, "w", text, sizeof(text))) {
			refuse(response, "w=<values> missing");
			return 0;
		}
		/* check every value and the range first, then write */
		count = 0;
		for (p = text; *p != '\0'; p = *end == ',' ? end + 1 : end) {
			if (!parse_number(p, &end, &value) || (*end != ',' && *end != '\0')) {
				refuse(response, "bad value");
				return 0;
			}
			count++;
		}
		if (count == 0 || address < HRPWM_FIRST || address + count - 1 > HRPWM_LAST) {
			refuse(response, "outside the HRPWM registers");
			return 0;
		}
		uint32_t a = address;

		for (p = text; *p != '\0'; p = *end == ',' ? end + 1 : end) {
			parse_number(p, &end, &value);
			sys_write32(value, REGISTER(a));
			a++;
		}
	} else {
		if (query_value(url, "n", text, sizeof(text)) &&
		    (!parse_number(text, &end, &count) || *end != '\0')) {
			refuse(response, "bad n");
			return 0;
		}
		if (count == 0 || count > MAX_COUNT || address < HRPWM_FIRST ||
		    address + count - 1 > HRPWM_LAST) {
			refuse(response, "outside the HRPWM registers");
			return 0;
		}
	}

	size_t len = snprintf(reply, sizeof(reply), "{\"a\":%u,\"v\":[", address);

	for (uint32_t i = 0; i < count; i++) {
		len += snprintf(reply + len, sizeof(reply) - len, "%s%u", i ? "," : "",
				sys_read32(REGISTER(address + i)));
	}
	len += snprintf(reply + len, sizeof(reply) - len, "]}\n");
	respond(response, HTTP_200_OK, len);
	return 0;
}

struct http_resource_detail_dynamic hrpwm_reg_resource = {
	.common = {
		.type = HTTP_RESOURCE_TYPE_DYNAMIC,
		.bitmask_of_supported_http_methods = BIT(HTTP_GET) | BIT(HTTP_POST),
		.content_type = "application/json",
	},
	.cb = reg_cb,
};
