/*
 * FPGA update over the network, for designs with ti60_ac_psu's remote_update block (the
 * Titanium's internal reconfiguration): no JTAG, which cannot be used safely while the power
 * supply runs.
 *
 * The flash holds a golden image at 0, which the FPGA loads at power-up and which an upload
 * never writes (see below), an application image (fpga-application partition) and a state sector
 * (fpga-state) recording the application image: its size, CRC-32 and sequence, and words
 * cleared, without an erase, as it is tried and confirmed. Both images are the same design,
 * built as golden or application; the role register tells the software which one runs.
 *
 * At boot the golden image switches to the application image if that one has been
 * confirmed, or has never been tried (then it is marked tried first). It stays golden if the
 * application image was tried but never confirmed (it hung: the board was power cycled) or
 * if the FPGA fell back to golden after the application image failed its CRC. The
 * application image confirms itself CONFIG_FW_UPDATE_FPGA_CONFIRM_S after its network has
 * worked (fpga_update_network_works: a request served, GET /update or the application's own),
 * and stops the FPGA's fallback timer then: unless stopped,
 * the application image reloads the golden image 120 s after it started (remote_update.vhd),
 * which then stays (tried, never confirmed). No JTAG or power cycle is needed to get a board
 * with a broken image back.
 *
 * After a fallback the FPGA loads no other image until it is powered off (its error flag
 * stays set, even through a reload of the golden image): an image installed then waits,
 * untried, for the next power cycle.
 *
 * An upload (fw_update, POST /update) is images/application_update.bin of the design's
 * make_images.py: a header ("TI60FPGA", role, address, size, CRC-32, device) and the image as
 * the combined flash image holds it. The state sector is cleared before the image is
 * erased, so an interrupted upload leaves the golden image running; after the image reads
 * back the new state is written and the FPGA reloads from it.
 *
 * A new golden image (images/golden_update.bin) goes the same way first: to the application
 * partition, on trial. It is switched to once, tells itself from the golden image at 0 by the
 * commit it was built from (so a trial of the same commit as the one at 0 proves nothing), and
 * is confirmed as an application image is. It has no fallback timer: if it hangs, a power cycle
 * brings the old one back. Only then fpga_update_install_golden() copies it over the golden
 * image. At power-up the FPGA loads the first valid image from address 0 up (Efinix AN 033), so
 * the start of the old one goes first and the start of the new one comes last: a power cut in
 * between starts the tested copy. What is left are the moments the start itself changes, page
 * by page. Afterwards an application image is uploaded as ever.
 */
#ifndef FPGA_UPDATE_H
#define FPGA_UPDATE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <zephyr/storage/flash_map.h>

#define FPGA_UPDATE_MAGIC "TI60FPGA"

/* the upload, from fw_update: the whole file in pieces, then finish */
void fpga_update_begin(void);
int fpga_update_write(const uint8_t *data, size_t len, const char **error);
int fpga_update_finish(const char **error);
uint32_t fpga_update_size(void);
uint32_t fpga_update_crc(void);

/*
 * Copy the golden image on trial, confirmed and with this CRC-32, over the golden image. Without
 * CONFIG_FW_UPDATE_FPGA_GOLDEN a rehearsal: the same to the start of this area, the golden image
 * is not touched.
 */
int fpga_update_install_golden(uint32_t crc, const struct flash_area *rehearsal, const char **error);

/* the FPGA fell back to the golden image: it takes no other image before a power cycle */
bool fpga_update_fell_back(void);

/* the CRC-32 of the application image running; false for a golden one or one the record is not of */
bool fpga_update_running_image(uint32_t *crc);

/*
 * Reload the FPGA from the application image now: this design and the CPU stop. Returns, with
 * an error logged, only if the FPGA did not reload.
 */
void fpga_update_switch(void);

/*
 * The network works: a request has been served. Confirms the application image a while later
 * (see above); GET /update calls it, an application calls it on its own requests.
 */
void fpga_update_network_works(void);

/* the role, fallback and application image as JSON, for GET /update; returns its length */
int fpga_update_status(char *buf, size_t size);

#endif
