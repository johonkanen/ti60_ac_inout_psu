/*
 * FPGA update over the network, see fpga_update.h.
 */
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <zephyr/devicetree.h>
#include <zephyr/init.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/logging/log_ctrl.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/storage/flash_map.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/crc.h>
#include <zephyr/sys/sys_io.h>
#include <fpga_update.h>

LOG_MODULE_REGISTER(fpga_update, LOG_LEVEL_INF);

#define APPLICATION_IMAGE PARTITION_ID(fpga_application_partition)
#define GOLDEN_IMAGE PARTITION_ID(fpga_golden_partition)
#define STATE_AREA  PARTITION_ID(fpga_state_partition)
#define REGISTERS   DT_REG_ADDR(DT_INST(0, hvhdl_remote_update))

/* remote_update.vhd */
#define REG_ROLE        0
#define REG_STATUS      1
#define REG_RECONFIGURE 2
#define REG_FALLBACK    3
#define FALLBACK_ARMED  BIT(0)
#define FALLBACK_STOP   0x4f4b4f4bu     /* "OKOK" */
#define ROLE_MAGIC      0x52550000u     /* "RU" */
#define ROLE_GOLDEN     0
#define ROLE_APPLICATION 1
#define RECONFIGURE_TO_APPLICATION 0x52434601u  /* "RCF", image 1 */

/* the commit the running image was built from, bit 31 with changes: register 1335, remote_update's are 800.. */
#define RUNNING_BUILD (REGISTERS + 4 * (1335 - 800))
#define BUILD_DIRTY BIT(31)

/* the upload's header, make_images.py */
#define HEADER_SIZE     64
#define DEVICE          "Ti60F225 tsemac_soc"

#define SECTOR          4096
#define PAGE            256
#define BLOCK           (64 * 1024)

#define STATE_MAGIC     0x53475046u     /* "FPGS" */
#define STATE_VERSION   1               /* an application image */
#define STATE_GOLDEN    2               /* a golden image on trial: firmware before this takes no notice of it */
#define CLEARED         0u              /* a flag word programmed from all ones */

/* the state sector, its words written once each after an erase */
struct state_record {
	uint32_t magic;
	uint32_t version;
	uint32_t size;
	uint32_t crc32;
	uint32_t sequence;
	uint32_t header_crc32;  /* of the words before it */
	uint32_t build;         /* STATE_GOLDEN: the commit it was built from */
	uint32_t reserved;
	uint32_t tried;         /* CLEARED once the golden image has switched to it */
	uint32_t confirmed;     /* CLEARED once it ran long enough as the application */
	uint32_t failed;        /* CLEARED when the FPGA fell back from it to the golden image */
	uint32_t started;       /* STATE_GOLDEN: CLEARED once it runs from the application partition */
};

static struct {
	const struct flash_area *area;
	uint8_t header[HEADER_SIZE];
	uint32_t header_len;
	uint32_t expected_size;
	uint32_t expected_crc;
	uint32_t role;
	uint32_t build;
	uint32_t size;
	uint32_t crc;
	uint32_t erased;
	uint32_t sequence;
} up;

static uint8_t buffer[SECTOR];

/* this is a golden image on trial, running from the application partition */
static bool on_trial;

static uint32_t reg_read(int r)
{
	return sys_read32(REGISTERS + 4 * r);
}

static int role(void)
{
	uint32_t value = reg_read(REG_ROLE);

	return (value & 0xffff0000u) == ROLE_MAGIC ? (int)(value & 0xff) : -1;
}

static bool fell_back(void)
{
	return reg_read(REG_STATUS) & 1;
}

static bool read_state(struct state_record *s)
{
	const struct flash_area *area;
	bool valid;

	if (flash_area_open(STATE_AREA, &area)) {
		return false;
	}
	valid = flash_area_read(area, 0, s, sizeof(*s)) == 0 && s->magic == STATE_MAGIC &&
		(s->version == STATE_VERSION || s->version == STATE_GOLDEN) &&
		s->header_crc32 == crc32_ieee((const uint8_t *)s, offsetof(struct state_record, header_crc32)) &&
		s->size > 0 && s->size <= PARTITION_SIZE(fpga_application_partition);
	flash_area_close(area);
	return valid;
}

/* clears one flag word of the state record */
static void clear_flag(size_t offset)
{
	const struct flash_area *area;
	uint32_t zero = CLEARED;

	if (flash_area_open(STATE_AREA, &area) == 0) {
		(void)flash_area_write(area, offset, &zero, sizeof(zero));
		flash_area_close(area);
	}
}

static int crc_of(const struct flash_area *area, uint32_t size, uint32_t *crc)
{
	*crc = 0;
	for (uint32_t offset = 0; offset < size; offset += SECTOR) {
		uint32_t n = MIN(SECTOR, size - offset);
		int ret = flash_area_read(area, offset, buffer, n);

		if (ret) {
			return ret;
		}
		*crc = crc32_ieee_update(*crc, buffer, n);
	}
	return 0;
}

/* ------------------------------------------------------------------ the upload */

void fpga_update_begin(void)
{
	struct state_record s;

	if (up.area) {
		flash_area_close(up.area);
	}
	memset(&up, 0, sizeof(up));
	up.sequence = (read_state(&s) ? s.sequence : 0) + 1;
	if (flash_area_open(APPLICATION_IMAGE, &up.area)) {
		up.area = NULL;
	}
}

static int check_header(const char **error)
{
	const uint8_t *h = up.header;

	if (sys_get_le32(h + 8) != HEADER_SIZE) {
		*error = "unknown FPGA update header";
		return -EINVAL;
	}
	up.role = sys_get_le32(h + 12);
	up.build = sys_get_le32(h + 56);
	if (up.role != ROLE_APPLICATION && up.role != ROLE_GOLDEN) {
		*error = "neither an application nor a golden image";
		return -EINVAL;
	}
	if (up.role == ROLE_GOLDEN && (up.build == 0 || (up.build & BUILD_DIRTY))) {
		*error = "a golden image must be built from a commit, without changes";
		return -EINVAL;
	}
	if (sys_get_le32(h + 16) != up.area->fa_off) {
		*error = "built for another address than this board's application image";
		return -EINVAL;
	}
	if (strncmp((const char *)h + 28, DEVICE, sizeof(DEVICE)) != 0) {
		*error = "an image for another device or design";
		return -EINVAL;
	}
	up.expected_size = sys_get_le32(h + 20);
	up.expected_crc = sys_get_le32(h + 24);
	if (up.expected_size <= SECTOR || up.expected_size > up.area->fa_size) {
		*error = "the FPGA image does not fit its partition";
		return -EFBIG;
	}
	return 0;
}

int fpga_update_write(const uint8_t *data, size_t len, const char **error)
{
	const struct flash_area *state;
	int ret;

	if (!up.area) {
		*error = "no partition for the FPGA application image";
		return -ENODEV;
	}
	if (up.header_len < HEADER_SIZE) {
		size_t n = MIN(len, HEADER_SIZE - up.header_len);

		memcpy(up.header + up.header_len, data, n);
		up.header_len += n;
		data += n;
		len -= n;
		if (up.header_len < HEADER_SIZE) {
			return 0;
		}
		ret = check_header(error);
		if (ret) {
			return ret;
		}
		/* no record of an application image from here until the new one is in */
		if (flash_area_open(STATE_AREA, &state)) {
			*error = "no partition for the FPGA state";
			return -ENODEV;
		}
		ret = flash_area_erase(state, 0, state->fa_size);
		flash_area_close(state);
		if (ret) {
			*error = "erasing the FPGA state failed";
			return ret;
		}
	}
	if (len == 0) {
		return 0;
	}
	if (up.size + len > up.expected_size) {
		*error = "more FPGA image than its header says";
		return -EFBIG;
	}
	while (up.erased < up.size + len) {
		uint32_t n = MIN(BLOCK - up.erased % BLOCK, up.area->fa_size - up.erased);

		ret = flash_area_erase(up.area, up.erased, n);
		if (ret) {
			*error = "erasing the FPGA application image failed";
			return ret;
		}
		up.erased += n;
	}
	ret = flash_area_write(up.area, up.size, data, len);
	if (ret) {
		*error = "writing the FPGA application image failed";
		return ret;
	}
	up.crc = crc32_ieee_update(up.crc, data, len);
	up.size += len;
	return 0;
}

int fpga_update_finish(const char **error)
{
	const struct flash_area *state;
	struct state_record s, back;
	uint32_t crc;
	int ret;

	if (up.size != up.expected_size || up.crc != up.expected_crc) {
		*error = up.size != up.expected_size ? "the FPGA image is not complete"
						      : "the FPGA image does not match its CRC-32";
		return -EINVAL;
	}
	ret = crc_of(up.area, up.size, &crc);
	if (ret || crc != up.crc) {
		*error = "the FPGA image does not read back";
		return ret ? ret : -EIO;
	}

	memset(&s, 0xff, sizeof(s));
	s.magic = STATE_MAGIC;
	s.version = up.role == ROLE_GOLDEN ? STATE_GOLDEN : STATE_VERSION;
	s.size = up.size;
	s.crc32 = up.crc;
	s.sequence = up.sequence;
	s.build = up.role == ROLE_GOLDEN ? up.build : 0xffffffffu;
	s.header_crc32 = crc32_ieee((const uint8_t *)&s, offsetof(struct state_record, header_crc32));
	if (flash_area_open(STATE_AREA, &state)) {
		*error = "no partition for the FPGA state";
		return -ENODEV;
	}
	ret = flash_area_write(state, 0, &s, sizeof(s));
	if (!ret) {
		ret = flash_area_read(state, 0, &back, sizeof(back));
	}
	flash_area_close(state);
	if (ret || memcmp(&s, &back, sizeof(s)) != 0) {
		*error = "writing the FPGA state failed";
		return ret ? ret : -EIO;
	}
	LOG_INF("FPGA %s image %u: %u bytes, crc32 %08x", up.role == ROLE_GOLDEN ? "golden (on trial)" : "application",
		s.sequence, s.size, s.crc32);
	return 0;
}

bool fpga_update_fell_back(void)
{
	return role() >= 0 && fell_back();
}

uint32_t fpga_update_size(void)
{
	return up.size;
}

uint32_t fpga_update_crc(void)
{
	return up.crc;
}

/* ------------------------------------------------------------------ the golden image */

/* copies [from, to) of the image a sector at a time, which was erased before, and compares it */
static int copy(const struct flash_area *dst, const struct flash_area *src, uint32_t from, uint32_t to)
{
	static uint8_t back[SECTOR];

	for (uint32_t offset = from; offset < to; offset += SECTOR) {
		uint32_t n = MIN(SECTOR, to - offset);
		int ret = flash_area_read(src, offset, buffer, n);

		/* the last page first: what makes it an image is complete only when all after it is */
		for (int page = (n - 1) / PAGE; !ret && page >= 0; page--) {
			ret = flash_area_write(dst, offset + page * PAGE, buffer + page * PAGE,
					       MIN(PAGE, n - page * PAGE));
		}
		if (!ret) {
			ret = flash_area_read(dst, offset, back, n);
		}
		if (ret || memcmp(buffer, back, n) != 0) {
			return ret ? ret : -EIO;
		}
	}
	return 0;
}

/* no image at the start of the partition any more: its pages to zeros, each in under a
 * millisecond, then the erase, which takes some tens of them */
static int remove_start(const struct flash_area *dst)
{
	static const uint8_t zeros[PAGE];
	int ret = 0;

	for (uint32_t offset = 0; !ret && offset < SECTOR; offset += PAGE) {
		ret = flash_area_write(dst, offset, zeros, PAGE);
	}
	return ret ? ret : flash_area_erase(dst, 0, SECTOR);
}

static int install(const struct flash_area *dst, const struct flash_area *src,
		   const struct state_record *s, const char **error)
{
	uint32_t crc;
	int ret;

	if (s->size > dst->fa_size) {
		*error = "the golden image does not fit";
		return -EFBIG;
	}
	if (crc_of(src, s->size, &crc) || crc != s->crc32) {
		*error = "the tested image does not read back: nothing was written";
		return -EIO;
	}
	if (crc_of(dst, s->size, &crc) == 0 && crc == s->crc32) {
		return 0;       /* it is there already */
	}
	ret = remove_start(dst);
	for (uint32_t offset = SECTOR; !ret && offset < s->size;) {
		uint32_t n = MIN(BLOCK - offset % BLOCK, dst->fa_size - offset);

		ret = flash_area_erase(dst, offset, n);
		offset += n;
	}
	if (!ret) {
		ret = copy(dst, src, SECTOR, s->size);
	}
	/* from here the FPGA finds this image first */
	if (!ret) {
		ret = copy(dst, src, 0, SECTOR);
	}
	if (!ret) {
		ret = crc_of(dst, s->size, &crc);
	}
	if (ret || crc != s->crc32) {
		(void)remove_start(dst);
		*error = "writing it failed: the FPGA starts from the tested copy, keep that and try again";
		return ret ? ret : -EIO;
	}
	return 0;
}

int fpga_update_install_golden(uint32_t crc, const struct flash_area *rehearsal, const char **error)
{
	const struct flash_area *src, *golden = NULL;
	struct state_record s;
	int ret;

	if (!read_state(&s) || s.version != STATE_GOLDEN) {
		*error = "no golden image on trial";
		return -ENOENT;
	}
	if (s.crc32 != crc) {
		*error = "another golden image is on trial";
		return -EINVAL;
	}
	if (s.confirmed != CLEARED || s.failed == CLEARED) {
		*error = "the golden image on trial has not been seen working";
		return -EPERM;
	}
	if (flash_area_open(APPLICATION_IMAGE, &src)) {
		*error = "no partition for the FPGA application image";
		return -ENODEV;
	}
	if (IS_ENABLED(CONFIG_FW_UPDATE_FPGA_GOLDEN) && flash_area_open(GOLDEN_IMAGE, &golden)) {
		*error = "no partition for the golden image";
		ret = -ENODEV;
	} else {
		ret = install(golden ? golden : rehearsal, src, &s, error);
	}
	if (golden) {
		flash_area_close(golden);
	}
	flash_area_close(src);
	LOG_INF("golden FPGA image %08x %s: %d", s.crc32, golden ? "installed" : "rehearsed", ret);
	up.size = s.size;
	up.crc = s.crc32;
	return ret;
}

/* ------------------------------------------------------------------ switching */

void fpga_update_switch(void)
{
	struct state_record s;

	if (read_state(&s) && s.tried != CLEARED) {
		clear_flag(offsetof(struct state_record, tried));
	}
	LOG_INF("reloading the FPGA from the application image");
	LOG_PANIC();
	k_busy_wait(1000);
	sys_write32(RECONFIGURE_TO_APPLICATION, REGISTERS + 4 * REG_RECONFIGURE);
	/* the FPGA reloads within microseconds and nothing after this runs, unless it does not */
	k_busy_wait(200000);
	LOG_ERR("the FPGA did not reload: still the %s image (loaded over JTAG?)",
		role() == ROLE_GOLDEN ? "golden" : "application");
}

/*
 * The image works: the network is up. Stop the FPGA's fallback timer, which would reload the
 * golden image (remote_update.vhd), and mark the image confirmed.
 */
static void confirm(struct k_work *work)
{
	struct state_record s;

	ARG_UNUSED(work);
	if (role() != ROLE_APPLICATION && !on_trial) {
		return;
	}
	if (reg_read(REG_FALLBACK) & FALLBACK_ARMED) {
		sys_write32(FALLBACK_STOP, REGISTERS + 4 * REG_FALLBACK);
		LOG_INF("FPGA fallback timer stopped, %u s left", reg_read(REG_FALLBACK) >> 16);
	}
	if (read_state(&s) && s.confirmed != CLEARED) {
		clear_flag(offsetof(struct state_record, confirmed));
		LOG_INF("FPGA image %u confirmed", s.sequence);
	}
}

static K_WORK_DELAYABLE_DEFINE(confirm_work, confirm);

/*
 * A request served over the network: a TCP connection has been accepted and answered, so
 * frames have gone both ways through the FPGA's MAC. The confirmation follows
 * CONFIG_FW_UPDATE_FPGA_CONFIRM_S later.
 */
void fpga_update_network_works(void)
{
	static atomic_t seen;

	if ((role() == ROLE_APPLICATION || on_trial) && atomic_cas(&seen, 0, 1)) {
		k_work_schedule(&confirm_work, K_SECONDS(CONFIG_FW_UPDATE_FPGA_CONFIRM_S));
	}
}

static void confirm_when_the_network_works(void)
{
	if (reg_read(REG_FALLBACK) & FALLBACK_ARMED) {
		LOG_INF("FPGA fallback timer: the golden image in %u s unless a request is served",
			reg_read(REG_FALLBACK) >> 16);
	}
}

/* the golden image's decision at boot, see fpga_update.h */
static int fpga_update_boot(void)
{
	struct state_record s;
	int r = role();
	bool valid;

	if (r < 0) {
		return 0;       /* a design without remote_update */
	}
	if (r == ROLE_APPLICATION) {
		confirm_when_the_network_works();
		return 0;
	}
	valid = read_state(&s);
	if (fell_back()) {
		/*
		 * The FPGA loads no other image until it is powered off: an image installed
		 * since then has not been tried, and will be after the power cycle.
		 */
		LOG_WRN("the FPGA application image failed to load: running the golden image");
		if (valid && s.tried == CLEARED && s.failed != CLEARED) {
			clear_flag(offsetof(struct state_record, failed));
		}
		return 0;
	}
	if (!valid) {
		LOG_INF("golden FPGA image, no application image");
		return 0;
	}
	if (s.version == STATE_GOLDEN && s.tried == CLEARED) {
		/*
		 * Either the image on trial, just switched to, or the golden one after a power
		 * cycle: the build tells, and the first start only counts. Never switched to
		 * again by itself: it has the golden role too, and would switch for ever.
		 */
		if (s.started != CLEARED && sys_read32(RUNNING_BUILD) == s.build) {
			clear_flag(offsetof(struct state_record, started));
			on_trial = true;
			LOG_INF("golden FPGA image %u on trial", s.sequence);
		} else {
			LOG_INF("golden FPGA image; another, %u, was on trial", s.sequence);
		}
		return 0;
	}
	if (s.confirmed == CLEARED || s.tried != CLEARED) {
		LOG_INF("golden FPGA image: switching to application image %u%s", s.sequence,
			s.confirmed == CLEARED ? "" : ", a first try");
		fpga_update_switch();
		return 0;
	}
	LOG_WRN("golden FPGA image: application image %u was tried and never confirmed", s.sequence);
	return 0;
}

SYS_INIT(fpga_update_boot, APPLICATION, CONFIG_APPLICATION_INIT_PRIORITY);

/* ------------------------------------------------------------------ status */

bool fpga_update_running_image(uint32_t *crc)
{
	struct state_record s;

	if (role() != ROLE_APPLICATION || !read_state(&s) || s.version != STATE_VERSION ||
	    s.tried != CLEARED) {
		return false;
	}
	*crc = s.crc32;
	return true;
}

int fpga_update_status(char *buf, size_t size)
{
	struct state_record s;
	int r = role();
	int len;

	fpga_update_network_works();
	len = snprintf(buf, size, "{\"role\":\"%s\",\"fell_back\":%s",
		       r == ROLE_GOLDEN ? "golden" : r == ROLE_APPLICATION ? "application" : "none",
		       r >= 0 && fell_back() ? "true" : "false");
	if (r == ROLE_APPLICATION) {
		uint32_t fallback = reg_read(REG_FALLBACK);

		/* 0 with an image without the timer */
		len += snprintf(buf + len, size - len, ",\"fallback_s\":%u",
				fallback & FALLBACK_ARMED ? fallback >> 16 : 0);
	}
	if (read_state(&s)) {
		len += snprintf(buf + len, size - len,
				",\"on_trial\":%s,\"image\":{\"role\":\"%s\",\"sequence\":%u,\"size\":%u,\"crc32\":\"%08x\","
				"\"tried\":%s,\"confirmed\":%s,\"failed\":%s}",
				on_trial ? "true" : "false",
				s.version == STATE_GOLDEN ? "golden" : "application",
				s.sequence, s.size, s.crc32, s.tried == CLEARED ? "true" : "false",
				s.confirmed == CLEARED ? "true" : "false",
				s.failed == CLEARED ? "true" : "false");
	}
	len += snprintf(buf + len, size - len, "}");
	return MIN(len, (int)size - 1);
}
