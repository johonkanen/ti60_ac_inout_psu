# High-resolution PWM: plan

Goal: find how finely the Ti60F225 can place both edges of a symmetric (center-aligned) PWM,
with three ways of getting below one clock period, and measure what each one actually
achieves on the board with the ADP3450 scope:

| Scheme | Fine step comes from | Expected step (to be measured) |
|---|---|---|
| A. Max clock + DDIO | the highest clock the PWM logic and the IO registers close timing at, both clock edges through the HSIO DDIO output register | half the clock period, ~1 ns at 500 MHz |
| B. Serializer | the HSIO output serializer (`OUT_REG = SERIAL`) fed by a fast and a slow clock from one PLL | one serial bit, below 1 ns |
| C. Tapped delay line | a hand-placed chain of carry or LUT cells (`.placeloc`), one tap selected per edge | tens of ps per tap, varies with process, voltage and temperature |

The schemes stack: A or B gives the coarse step and C covers one coarse step in fine taps. A
hybrid is the likely end result, but each scheme is measured on its own first.

Status (2026-12-21): phase 0 and phase 1 (scheme A) done: 800 MHz, 625 ps steps, is its usable top.
Phase 3's groundwork done: a hand-placed, frozen 96-tap carry delay line on b's pin, measured (see
"Phase 3 groundwork" and "Where we stopped" below). Phase 2 (serializer) not started. Decided: the
application image harness set from the network, about 200 kHz (626 clocks of 125 MHz, 199.68
kHz), and a target of 100 ps for the hand-placed delay line (scheme C).

## Read first: working in this worktree

- **Where.** This worktree (`~/dev/ti60_ac_psu/hrpwm`, branch `hrpwm`) belongs to the repository
  `ti60_ac_inout_psu` (github johonkanen/ti60_ac_inout_psu), whose main checkout is
  `~/dev/ti60_ac_psu/ti60_ac_inout_psu` (branch `main`, don't work there). The west workspace is
  `~/dev/ti60_ac_psu` (zephyr/ and modules/ beside the checkouts); `west` finds it from here.
  `~/dev/ti60_ac_psu/ti60_ac_psu` is an old checkout from before the rename: ignore it.
- **Safety.** Test images toggle the PSU's gate drive, relay and SDM clock pins. That is safe
  only while the control board is **out of the baseboard** (it was on 2026-12-20). If it might be
  back in the baseboard, ask the user before loading any test image. With the board in the
  baseboard JTAG is not safe either; there is no JTAG cable on the board now anyway, so every
  image goes over the network.
- **Efinity 2026.2** (`~/efinity/2026.2/bin/setup.sh`); 2026.1 is gone. `fpga/pin_id/build.sh`
  and, on this branch, `fpga/tsemac_soc/build.sh` default to 2026.2; the other older build
  scripts (board_test, ...) still default to 2026.1: run them with
  `EFINITY_SETUP=$HOME/efinity/2026.2/bin/setup.sh`. The tsemac_soc images on the board were built with 2026.1; images from
  2026.2 load fine as the application image (pin_id did).
- **Python.** A shell that sourced Efinity's setup.sh has `PYTHONHOME`/`PYTHONPATH` set for
  Efinity's own Python, which breaks every other interpreter. Run Efinity scripts with that
  environment, and everything else with it unset (`env -u PYTHONHOME -u PYTHONPATH ...`):
  the scope's venv `~/waveforms_setup_for_claude/venv/bin/python -I`, VUnit
  (`python3 vunit_run.py` from the repository root), and Zephyr (`source firmware/env.sh`).
- **Not in this worktree yet** (git ignores build outputs):
  - `fpga/tsemac_soc/ip/`: generate with `fpga/tsemac_soc/build.sh ips` (Java: the build
    script sets `JAVA_HOME=~/.local/opt/temurin17-jre`).
  - `fpga/tsemac_soc/images/`: `golden.hex` is needed by `fpga/pin_id/make_update.py`, and
    `application_update.bin` is the image that restores the board. Until this worktree builds
    its own, use the main checkout's (`../ti60_ac_inout_psu/fpga/tsemac_soc/images/`), which
    match the board (application image 1011847 bytes, CRC-32 8a615334, sequence 90 on
    2026-12-20); copying that folder here is simplest.
  - `firmware/.venv`: symlink the main checkout's (`ln -s ../../ti60_ac_inout_psu/firmware/.venv
    firmware/.venv`) or run `setup.sh`.
  - The nested submodule `fpga/source/fpga_communication/hVHDL_fpga_interconnect`: `git -C
    fpga/source/fpga_communication submodule update --init hVHDL_fpga_interconnect` (the
    builds and VUnit need it).
  - Careful: `build.sh images` (`make_images.py`) overwrites `images/application_update.bin`
    with this branch's image (the harness). The image that restores the board as `main` has it
    stays in the main checkout's `fpga/tsemac_soc/images/`.
- **The board on the network.** Zephyr at `192.168.20.11` (the PC's adapter "Ethernet 3",
  192.168.20.25; WSL reaches it through Windows NAT). `curl http://192.168.20.11/update` shows
  the running slot, the FPGA role (golden/application), and the application image's
  tried/confirmed/failed flags. An image is uploaded with

      curl -sS --max-time 120 -H 'Expect:' -H 'Content-Type: application/octet-stream' \
          --data-binary @<file> http://192.168.20.11/update

  (`firmware/fpga/ti60_evm_eth/update.sh <file> 192.168.20.11` does the same and waits). The board
  takes only files with the "TI60FPGA" header naming "Ti60F225 tsemac_soc" (see
  `fpga/pin_id/make_update.py`). After an image without the network (pin_id, a test design),
  wait for the golden image to come back (pin_id: 66 s), then upload
  `application_update.bin` again and check it reports `"confirmed":true` (about 10 s after its
  first request). An application image with the network confirms itself; a broken one reloads
  golden after 120 s by its own fallback timer.
- **The PHY sometimes stops** (PEF7071, MDIO reads 0xffff, no link): a hardware fault. If the
  board does not come back on the network, ask the user to unplug and replug the Ethernet
  cable before suspecting the image.
- **Scope**: the `adp3450-scope` skill. The ADP3450 must be attached to WSL (`usbipd.exe list`,
  then `usbipd.exe attach --wsl --busid <id>`; it was shared already, no admin needed).
- **Commits** end with the session's attribution lines, as the existing history does. Push only
  when the user asks.

## What is known already

- **Probe pins** (fpga/pin_id, 2026-12-20, the board out of the baseboard). The four probes sit
  on the right-hand header:

  | Scope | Pin | Ball | Kind | In the PSU design |
  |---|---|---|---|---|
  | CH1 | GPIOR_24 | N13 | HVIO | unused |
  | CH2 | GPIOR_N_13 | F15 | HSIO | `lcd_sck` |
  | CH3 | GPIOR_P_16 | E15 | HSIO | `lcd_led` |
  | CH4 | GPIOR_P_18 | D15 | HSIO | `touch_clk` |

  The captures assumed x10 probes (`--ch N:10`); the user has not confirmed that, so ask
  before trusting absolute voltages (timing does not depend on it). The scope is driven with
  the user-level `adp3450-scope` skill (`scope.py` for captures, `edges.py` for interpolated
  edge times and delays against a reference channel).

  The three HSIO pins (bank 3A, GPIOR_P/N_10..19, which also holds the 50 MHz reference input)
  are 1.8 V IO: the 3.3 V the scope sees is the far side of the board's level shifters (the
  user, 2026-12-20). Efinity allows only 1.2, 1.5 and 1.8 V on an HSIO bank, so 3A stays 1.8 V.
  Every edge measured at the header has been through a level shifter: its delay is in each
  channel's skew, and its edge shape and jitter in every measurement.
- **Loading without JTAG.** A test design goes to the board as the application image over the
  network (`/update`). It has no CPU or network itself, so it carries a fallback timer: after
  N seconds it reloads the golden image, which comes back on the network and stays (the image
  was tried and never confirmed). Then `tsemac_soc/images/application_update.bin` is uploaded
  again. `fpga/pin_id` does all of this (`make_update.py`, 60 s timer). Round trip about 70 s.
- **Efinity 2026.2 facts** that the schemes rely on:
  - HSIO single-ended outputs offer `REG`, `DDIO_RESYNC` and `SERIAL` registers. The design
    check, not the property setter, decides which pin and IO standard really allow them:
    check with a build.
  - `OUTDELAY` is a static output delay, 0..15 steps single-ended (0..63 differential). It
    cannot modulate, but it trims skew between pins and gives a known small delay step to
    test the measurement with.
  - `.placeloc` files fix primitives (EFX_LUT4, EFX_ADD, EFX_FF) to exact x, y, sub-block
    locations; `dump_placeloc = on` in `efx_pnr_settings.ini` writes the placer's own choice
    as a starting point. `Efx.CompArts` (post-place and post-route hooks) reads placements
    and timing paths from a script: use it to check that the delay line was placed and
    routed as meant, on every build.
  - With a local-feedback PLL, CLKOUT0 = Fin x M / N and M = 5 is rejected; the 125 MHz
    setup is M 4, N 1, O 2, CLKOUT0 /10 (200 MHz, feedback), CLKOUT1 /16. In general the VCO is
    Fin x M x O x (feedback output's divider) / N, it must be 2200..5500 MHz, and an output is
    VCO / O / its divider; PLL phase steps are a quarter of a 2000 MHz period (250 ps).
  - Design check of the probe pins (bank 3A at 1.8 V, 2026-12-20): `DDIO_RESYNC` with
    `OUTDELAY` 15 passes; `SERIAL` passes when the fast clock is exactly 4x the parallel clock
    (8 bits a parallel clock, the fast clock used on both edges) and lags it by 1/4..3/4 of a
    fast period. So the serializer's bit at a 125 MHz parallel clock is 1 ns (no better than
    DDIO at 500 MHz); 500 ps bits need a 250 MHz parallel and a 1 GHz fast clock, which passes
    the check (whether it closes timing and toggles the pin is for a build).
  - PLLs of the Ti60F225: PLL_TL0 (the Ethernet receive clock), PLL_TR0 (main: outputs 0..3
    used, CLKOUT4 free: IO registers only), PLL_BL0 and PLL_BR0 free. Both free ones take
    io_tseClk as a core reference (REFCLK_SOURCE CORE, M 2, N 1, O 2, CLKOUT0 /8 = 250 MHz as
    feedback and parallel clock, an output /2 = 1 GHz with phase setting 1) and pass the
    design check feeding the serializer on GPIOR_P_16. Their external reference pins are in
    use (GPIOR_29_PLLIN2 is adc_pri_sdo) or not wired to the oscillator.

## The PWM in every scheme

Symmetric PWM, both edges modulated: the carrier counts up and down over the period, the
duty D sets a rising edge at C - D/2 and a falling edge at C + D/2 around the period center C.
Both edge times are computed in fine units (the scheme's step) and split into a coarse part
(the clock count where the edge falls) and a fine part (the DDIO half, the serial bit or the
delay tap). The rising and falling edges are rounded independently, so an odd fine duty
moves only one of them; the center stays fixed to within half a step.

One VHDL entity per scheme with the same interface (period, duty in fine units, a
"period start" strobe, the output) so a test design and later the PSU modulators can swap
them. Each gets a VUnit testbench that checks the edge times against the requested duty for
every fine code: the DDIO and serializer ones fully in simulation, the delay line only for its
coarse timing and tap selection (its delays exist only on silicon).

## Measuring with the scope

**What phase 0 found (2026-12-20), and what `fpga/hrpwm/scripts/measure.py` does now:**

- **Per-edge interpolation does not work here.** The level-shifted edges are about 3 ns (10-90 %)
  at the scope, short against its 10 ns samples, so an edge time interpolated between two
  samples says mostly where the samples fell: single-edge errors of several ns, bimodal (peaks
  about 9 ns apart), and means off by hundreds of ps that do not average out.
- **Equivalent time instead.** The harness repeats exactly every period, and 5.008 us is not a
  whole number of samples, so a capture's samples fall at every phase of the period. The period
  is fitted to the reference's rising edges (counted edge to edge, then refined from the edge's
  drift across sixteen parts of the capture: the board's and the scope's clocks differ by
  about 6 ppm), every sample of every channel is placed by its phase and averaged into 25 ps
  bins, and edges are the mid-level crossings of those folded waveforms. One capture (2 M
  samples, 21 ms, 4200 periods) gives one delay per edge with a spread of about 20 ps over
  captures; 8 captures, about 7 ps. `measure.py waves` plots the folded waveforms.
- **Edges of different channels must be apart.** Switching together, the three outputs move
  each other's edges by 0.23..0.29 ns (crosstalk, through the level shifters and the probes'
  long ground leads: a low output dips 0.3 V when its neighbours rise, and every edge rings at
  about 8 ns), and a channel's edge near another's ringing reads up to 0.75 ns off. Measured
  800 ns apart (`ISOLATED` in measure.py), known shifts read back right.

The original reasoning, kept for the record (items 1 and 2 are superseded by the above):

The ADP3450 samples at 100 MS/s with four channels (125 MS/s requested gave 100) and its
analog bandwidth makes the edges a few ns long. That is far too coarse to see a 100 ps step
directly, but the edge time can be found much more finely than one sample:

1. **Edge time against a reference edge.** One HSIO pin of the test design outputs a fixed,
   unmodulated edge every period from the same clock and the same kind of output register
   (the reference). Each edge's crossing time is interpolated (linear between the two
   samples around the 50 % level, or a fit over the edge), on the PWM pin and on the
   reference, and the difference is taken. Both channels are sampled together, so the
   scope's own timebase drops out. Averaged over N edges the noise falls as 1/sqrt(N): from
   about 100 ps for one edge to the 10 ps range over thousands.
2. **The PWM period must not be a simple fraction of the scope's 10 ns sample period.**
   Otherwise the edges land at the same sample phase every time, and the interpolation error
   (which depends on that phase) does not average out. FPGA and scope run from separate
   crystals, but a period like exactly 5 us would still stay near one phase for long
   stretches. Pick periods such as 5.0037 us, so the edges walk across the sample period.
3. **Mean value as a cross-check of linearity.** The average of the PWM pin's voltage is
   duty x VCCIO; the ratio to the average of a 50 % reference pin in the same bank cancels the
   supply. One fine step at 200 kHz is about 2e-5 of the period: averaged over millions of
   samples this resolves single steps of 100 ps and more without any timing at all, and
   checks the edge method's INL.
4. **Calibrating the measurement itself first** (phase 0): both probes on one pin gives the
   channel-to-channel skew; a known 1-clock and a known DDIO half-period shift must read
   back as 8.000 / 2.000 ns (or whatever the clock is); `OUTDELAY` steps give a small known-ish
   delay to see the method's floor. Short ground springs on the x10 probes, not the long
   ground leads.

Per scheme and per fine code the script records: the rising and falling edge times relative
to the reference (mean, std), from which come the step size, DNL, INL, monotonicity,
edge jitter, the center position (symmetry) and the minimum and maximum duty. Plots in the
skill's dark style, data as `.npz`/CSV beside them.

The measurement script goes in `fpga/hrpwm/scripts/measure.py` and uses the WaveForms SDK
directly (many captures per code, no PNG per capture), sharing the conventions of the
adp3450-scope skill.

## The test harness

**Recommended: the HRPWM blocks inside the application image, set from the network.** The
blocks sit on the register bus of `tsemac_soc` at a free address range; the firmware gets a
small register read/write command (WebSocket or HTTP, limited to that range). The
measurement script then sets a duty, captures, and steps to the next code, so a full sweep
of every fine code with thousands of edges each runs unattended. The images are built and
loaded as today (`build.sh`, `/update`), the fallback timer catches a broken one, and the
result sits where the PSU modulators will use it. Cost: one firmware command, about 2 min of
build per image, and the LCD pins on the header are taken over by the PWM in these builds
(fine while the board is out of the baseboard; not for `main` as is).

Alternative: standalone test designs like `pin_id` that sweep the codes on their own and mark
each code step on a pin. No firmware, quicker builds, no SoC switching noise in the
measurement, but the script has to follow a sweep it does not control, and each run lasts
only until the fallback timer.

Pins for the measurements, with the probes where they are now:

| Scope | Pin | Use |
|---|---|---|
| CH1 | GPIOR_24 (HVIO) | trigger: a pulse at each period start, or at each code step |
| CH2 | GPIOR_N_13 (HSIO) | reference edge, unmodulated |
| CH3 | GPIOR_P_16 (HSIO) | PWM output of the scheme under test |
| CH4 | GPIOR_P_18 (HSIO) | second PWM output (another scheme, or the same one on another pin for pin-to-pin spread) |

## Phases

### 0. Ground work

- Bank voltage: ~~set the right-hand HSIO bank to 3.3 V~~ (wrong: the bank is 1.8 V behind
  level shifters, see above); the design check allows `DDIO_RESYNC` and `SERIAL` at 1.8 V on
  the three HSIO probe pins. Done.
- PLLs: find which of the Ti60's PLLs `tsemac_soc` leaves free, and where they can take
  their reference from (the 50 MHz pin, or a core clock), for the fast clocks of A and B. Done (above: BL0 and BR0, from a core clock).
- Firmware register command and the harness block on the bus (or the standalone sweep,
  depending on the decision below).
- Measurement script, and its calibration: probe skew, known clock and DDIO shifts,
  `OUTDELAY` steps. Exit: a known 2 ns shift reads back within +-20 ps, and repeat
  measurements of one code agree within +-10 ps.

### 1. Maximum clock + DDIO (scheme A)

- PWM counter and edge comparators in the fast domain; the two DDIO bits per clock come from
  the fine bit of each edge time. Keep the fast domain small (counter, two compares, the DDIO
  bits) and feed it duty values from the 125 MHz domain through a period-start handover, so
  only this small part has to run fast.
- Raise the PLL clock until timing no longer closes (C4 timing model), and also note where
  the IO register's own limit is. Take the highest closing clock. Also try one step above it
  on the board, to see how it fails (marked as out of spec, not for use).
- Measure: step = half the clock period, DNL/INL, jitter, the rise/fall difference of DDIO's
  two halves (duty distortion between the hi and lo halves shows as a DNL pattern of every
  other code).

### 2. Serializer (scheme B)

- `OUT_REG = SERIAL` with `OUTFASTCLK_PIN` from the same PLL as the slow clock, with the
  serializer's width and fast clock maximum from the design check and the datasheet. The
  word per slow clock is a thermometer pattern from each edge's fine part.
- Measure as in A: step = one serial bit; check for a pattern repeating every word (the
  serializer's bit-to-bit spacing is not perfectly even) and for the word boundary.

### 3. Tapped delay line (scheme C)

- A chain of EFX_ADD carry cells (the fastest, most regular path) or EFX_LUT4 cells, placed
  in one column with a generated `.placeloc`, as long as one coarse step plus margin. The
  coarse edge (from A's register) enters the chain; a tap multiplexer picks the tap; the
  selected edge goes to the pin through the output in BYPASS (no register after the fine
  delay). Both edges modulated: one line for the rising edge, one for the falling edge,
  combined so neither glitches (the output set by the delayed rise and cleared by the delayed
  fall), and the tap selects change only while their edge is not in the line.
- Check every build with an `Efx.CompArts` post-route hook: the chain cells where the
  `.placeloc` put them, and the routed delay per tap from the timing model (expected step and
  how even it is), failing the build if the placement moved.
- The tap delays drift with temperature and voltage. Measure: the step per tap, DNL (the
  mux paths differ), the span of the line against one coarse step, and the drift over a few
  minutes and with the board warmed. Then decide the calibration: a lookup table from the
  scope sweep alone, or an on-chip measurement of the line (a second chain sampled by
  registers as a time-to-digital converter, measuring how many taps one clock period is) that
  tracks the drift while it runs.

### 4. Hybrid and comparison

- The best coarse scheme (A or B) with the delay line covering one of its steps.
- One table across all schemes: step, DNL/INL, jitter, symmetry, minimum and maximum duty,
  logic used, clock, and what calibration it needs. Written into this document with the
  plots, and the decision on what the PSU modulators use.

## Decisions (the user, 2026-12-20)

1. **Harness:** the application image with a network register command.
2. **PWM frequency:** about 200 kHz: 626 clocks at 125 MHz, 5.008 us (199.68 kHz). 625 clocks
   would be exactly 500 scope samples.
3. **Accuracy target:** 100 ps steps for the hand-placed delay line (scheme C).

## Phase 0 as built (2026-12-20)

- **FPGA:** `fpga/source/hrpwm/hrpwm_harness.vhd` at registers 1400.. (`fpga_registers_pkg`
  reserves 1400..1463), in `tsemac_soc_top` on io_tseClk; three `ddio_edge_channel`s (reference,
  a, b) whose rise and fall are set in half clocks (4 ns) and taken at a period start, and the
  trigger. The LCD's SCK and LED and the touch screen's CLK pins are the harness's in this
  branch's image (the LCD stays dark). OUTDELAY of a and b from `HRPWM_OUTDELAY_A/B` when
  `gen_peri.py` runs (default 0), readable in the build register. VUnit:
  `hrpwm_harness_tb` (every rise and fall pair of an 8-clock period on all channels, settings
  only at a period start, trigger, build word). The image closes timing (io_tseClk 171.8 MHz,
  worst hold slack 26 ps), loads over the network and confirms itself.
- **Firmware:** `/reg` (`firmware/apps/scope/src/hrpwm_regs.c`):
  `GET /reg?a=1400&n=10` reads, `POST /reg?a=1403&w=401,1027` writes and reads back; refused
  outside 1400..1463. Installed on the board (slot 1, sequence 128).
- **Script:** `fpga/hrpwm/scripts/measure.py` (`info`, `edges`, `calibrate`, `sweep`,
  `waves`), results in `fpga/hrpwm/results/`.

### Phase 0 results

The calibration (`measure.py calibrate`, results/2026-12-20_135442_calibrate_phase0; the same with every edge together,
before `ISOLATED`: results/2026-12-20_135240_calibrate_edges_together_phase0), x10 probes with
their ground leads (not springs), 100 MS/s, 8 captures of 2 M samples per point, each point
twice:

| | rising edge | falling edge |
|---|---|---|
| whole-clock shifts (+-8, +16 ns) read back | -7.6 .. +9.0 ps | -8.5 .. +3.9 ps |
| half-clock (DDIO) shifts (+-4 ns) read back | +2.8 .. +14.4 ps | +18.8 .. +36.5 ps |
| one setting measured 6 times, peak to peak | 18.8 ps (a), 18.8 ps (b) | 9.9 ps (a), 9.3 ps (b) |
| skew to the reference, edges apart | a 0.297 ns, b 0.386 ns | a 0.253 ns, b 0.347 ns |
| skew to the reference, all switching together | a 0.527 ns, b 0.672 ns | a 0.481 ns, b 0.610 ns |

- The exit criteria are met for whole clocks and for rising edges: within +-20 ps of the
  asked shift, and one setting repeats within about +-10 ps. The falling edge's half-clock
  shifts read 20..35 ps long while its whole-clock shifts do not: the expected DDIO pattern,
  the LO half's falling edge about 25 ps off the HI half's, a property of the output, not of the
  measurement. Scheme A's measurement will show it as every other code's DNL.
- **OUTDELAY:** an image with b's OUTDELAY 15 (a's 0) against the one with both 0, edges apart,
  16 captures each: b's rising edge 0.728 ns later, its falling edge 0.778 ns, so a step is about
  49 ps (rising) to 52 ps (falling) on average over the 15; a moved +8 ps and 0 ps (the
  builds' own difference, within the noise). A fine static delay: no use for modulation, but
  for trimming one pin against another, and a hint at what a delay element in the IO is worth.
- Still to do some time: the probes' own skew (both probes on one pin). Skew does not enter any
  step size, only absolute delays.
- For the measurements to come: keep the channel under test's edges away from the other
  channels' (the harness lets each channel's edges be placed anywhere), and better probe
  grounding (springs) should reduce the ringing and the coupling.

## Phase 1 as built (2026-12-20, not committed yet at the stop)

The harness was rebuilt for scheme A; the phase 0 harness (`ddio_edge_channel`, rise and fall on
io_tseClk) is gone, its results stay in `results/*_phase0`.

- **FPGA** (`fpga/source/hrpwm/`): `hrpwm_pkg` (settings, edges, the symmetric arithmetic:
  rise = center - floor(duty / 2), fall = rise + duty, in fine steps of half a fast clock),
  `fast_edge_channel` (one DDIO output: 13-bit count compared for equality in a 3-stage
  pipeline of 2-bit compares and ANDs, a set/clear output stage, its own copy of its settings
  and of the period's wrap), `hrpwm_fast_core` (the carrier and four channels: trigger, ref, a,
  b), `hrpwm_harness` (bus side at 125 MHz: registers, the edges worked out, a request /
  acknowledge crossing, staging a bus clock before the request). New register map in
  `hrpwm_harness.vhd`: 0 period, 1/2 ref rise/fall, 3/4 a center/duty, 5/6 b rise/fall,
  7 trigger, 8 build, 9 periods, 10 fast clock kHz, 11 scheme (1), 12 settings applied.
  Defaults keep the channels' edges 1/8 period or more apart (ref 1/8..5/8, a 25 % centered at
  3/8, b 7/10..8/10). `hrpwm_harness_tb`: every rise/fall pair, every center/duty pair against an
  independent formula, settings crossing whole, defaults, registers; 5 of 5 pass.
- **Clock** (`gen_peri.py`, `HRPWM_FAST_MHZ`, default 250): PLL_BR0. Its core reference cannot
  be io_tseClk itself (a PLL output may not drive logic: "drives non-clock logic"), so a
  register toggled by io_tseClk (62.5 MHz) is the reference. The PLL takes M and N of 1, 2 or 4
  only and local feedback from CLKOUT0 only (which would stop at 250 MHz), so the feedback is
  CLKOUT1 through the core (FEEDBACK_MODE CORE, `hrpwm_pll_feedback`) and CLKOUT0 is the fast
  clock: fast = 62.5 x M x div1 / (N x div0), VCO near 4 GHz. `gen_peri.py` writes
  `hrpwm_build_pkg.vhd` and `hrpwm.sdc`; `build.sh` makes `tsemac_soc_<role>.sdc` from
  `tsemac_soc.sdc` and `hrpwm.sdc`.
- **Script** (`measure.py`, rewritten for scheme A): `info`, `edges`, `calibrate` (a's center
  moved 1, 2, -1, 4, -2, 8 steps, twice), `sweep --what center|duty --codes=-8:9` (step, DNL,
  INL; `inl.png`, `steps.png`), `waves`, `steps --codes=0:6` (a's rising edge folded at
  successive codes, overlaid). Each edge is the folded crossing nearest where the settings put
  it (the steepest crossing was occasionally another one). Writes wait for the applied counter.
  Note `--codes=-8:9` needs the `=` (argparse takes `-8:9` for an option).

### Phase 1 results so far

Timing (Efinity 2026.2, the whole application image):

| fast clock | fine step | fast domain setup slack | its Fmax | worst path |
|---|---|---|---|---|
| 250 MHz | 2 ns | 1.763 ns | 447 MHz | settings load enable, fan-out 112 |
| 500 MHz | 1 ns | 0.777 ns | 818 MHz | the same |
| 800 MHz | 625 ps | 0.264 ns | 1014 MHz (limit 1000: global clock network) | the same |
| 1000 MHz | 500 ps | 0.065 ns (hold 0.091) | 1069 MHz (limit 1000) | take -> ack (after the per-channel settings copies) |

The global clock network's 1000 MHz is scheme A's ceiling on this device: 500 ps steps. The
DDIO pins' clock to out is 1.484..2.226 ns (min..max corner) at every frequency, no warning about
the IO's rate.

On the board (8 captures of 2 M samples a point):

- 250 MHz (2 ns steps): known shifts of +-2..16 ns read back within -22.5..+18.9 ps
  (`results/*_calibrate_250MHz`; a build ran alongside: repeatability 24..40 ps p-p).
- 500 MHz (1 ns steps): known shifts within -31..+19 ps, repeatability 16..25 ps p-p
  (`*_calibrate_500MHz`). Center sweep: step 1000.1 ps (rise) / 999.8 ps (fall), DNL
  -0.027..+0.034, INL within +-0.027 steps (`*_sweep_center_500MHz`). Duty sweep: 999.0 / 1001.0
  ps, DNL and INL within +-0.017 steps (`*_sweep_duty_500MHz`). No even/odd (DDIO HI/LO) pattern
  above the noise at 1 ns. `*_steps_500MHz/steps_overlay.png`: six 1 ns steps (code 0's trace
  broader: its one capture folded less well).
- 800 and 1000 MHz: built, timing closed, 1000 MHz image loaded and running (sequence of the
  image after 92; CRC 835ca430, it confirmed itself; registers read 1 GHz, period 5008), not
  measured yet.

- **1000 MHz (500 ps steps), 2026-12-21** (`*_sweep_duty_1000MHz`, `*_sweep_center_1000MHz`, plots
  `linearity_width.png` / `linearity_edges.png` from `scripts/plot_linearity.py`): the falling edge
  is clean, step 500.0 ps, INL -32..+28 ps, DNL -49..+43 ps. The rising edge's mean step is right
  (500.3..500.5 ps) but some positions are off by 100..334 ps (center codes -15, -9, -3, -1, 0,
  +13; error bars about +-10 ps), and the same position is the worst in both sweeps (center -1
  = duty 2 and 3: fine position 2503), so it is reproducible and tied to where the rise sits. The
  folded edges are single steps, not a mixture of two positions (`*_steps` of 2026-12-21: codes
  -2 and -1 almost coincide). Not explained yet. Candidates: the fast domain's 65 ps slack at 1 GHz
  (the same sweep on the 800 MHz image, 264 ps slack, would tell), the DDIO's LO half on the
  rising edge (most bad codes are odd), crosstalk. Pulse width (duty sweep): gain 1.0004, INL
  -89..+339 ps, i.e. set by the rising edge's bad codes.
- **800 MHz (625 ps steps), 2026-12-21**, rebuilt from the committed design (fast domain setup
  slack 303 ps), the same sweeps (`*_sweep_duty_800MHz`, `*_sweep_center_800MHz`): the rising
  edge's bad codes are gone. Pulse width: gain 1.0002, INL -23..+24 ps, each step 597..658 ps
  (DNL -0.044..+0.052 steps). Edges: rise step 625.0 ps, INL -18..+13 ps, DNL -27..+22 ps; fall
  step 625.1 ps, INL -48..+26 ps (one code, -6), DNL -56..+58 ps with an every-other-code
  sawtooth of about +-20 ps: the DDIO halves on the falling edge, as phase 0 saw at 125 MHz.
  So the 1 GHz rising-edge errors come with the thin margin there (65 ps of slack against 303):
  **800 MHz is scheme A's usable top on this board, 625 ps steps**; 1 GHz builds and runs but is
  not trustworthy. (Why only the rising edge at 1 GHz is not known.)
- The first capture after the scope opens is still broader than the rest (one is already thrown
  away): visible as code 0 / code -3 in the `steps` overlays. Throw away more, or wait longer.

### Where phase 1 stopped (2026-12-20; 1 GHz measured 2026-12-21)

- 2026-12-21: the PC's USB Ethernet adapter (ASIX, usbipd bus 1-17) is attached to WSL as the
  board's link (192.168.20.25 on its interface there), not to Windows' "Ethernet 3". After it
  dropped out and was replugged, WSL got a new interface (eth1) and the address had to be moved
  to it by hand (`sudo ip addr flush dev <old>; sudo ip link set eth1 up; sudo ip addr add
  192.168.20.25/24 dev eth1`). With the link down at power-up the application image cannot
  confirm itself and falls back to golden; after a fallback the board needs a power cycle to
  load an application image again.
- Done: the same sweeps at 800 MHz (clean, above). The board now runs the 800 MHz harness image
  (CRC c59c488e). Next: phase 2 (serializer), or the groundwork for phase 3's hand-placed delay
  line (.placeloc, partitions, Efx.CompArts hooks: no skill exists for it yet).

- The board runs the 1000 MHz harness image; the firmware with /reg (slot 1, sequence 128).
- Nothing of phase 1 is committed: the work tree has the HDL, testbench, gen_peri.py /
  build.sh / top changes, measure.py and the results above. The last commit is phase 0's.
- Done 2026-12-21: duty and center sweeps at 1000 MHz (above); calibrate at 1000 MHz not run. Look for the DDIO HI/LO pattern (every other code) at 500 ps and whether the level
  shifters still follow 500 ps steps cleanly. Then the plan's "one step above" on the board is
  not possible through the clock network (1000 MHz cap); note it rather than force it.
- Then the phase 1 table row for the comparison (step 500 ps, DNL/INL, jitter), and phase 2.
- Jitter: per-edge times are not usable on this scope (phase 0), so measure.py records each
  folded edge's 20-80 % time instead (ref about 2.38 ns, a 2.84 ns at 250 MHz); jitter adds to it
  in quadrature with the edge's shape. Compare these across clocks rather than read them as
  jitter.
- Restoring the board to `main`'s image: upload the main checkout's
  `fpga/tsemac_soc/images/application_update.bin` (this worktree's `images/` holds harness
  builds).

## Phase 3 groundwork: hand placement and freezing (2026-12-21)

The how-to is the user-level skill `efinity-hand-placement` (~/.claude/skills); the findings:

- **Lab** `fpga/hrpwm/delay_lab/` (7 s compiles): a 64-cell EFX_ADD chain, each tap sampled.
  Synthesis destroys a naive chain three ways: (1) with the same propagate input on every cell
  it proves every carry equal to the input and rewires or removes the chain, syn_keep or not:
  each cell needs its own propagate input (enable(k), a shift register fed from a register the
  synthesis cannot know); (2) `insert-carry-skip = 1` (this repository's projects) rebuilds it as
  carry-select logic: 0 now in `tsemac_soc.xml` too (timing still closes, ram_clk -0.1 ns); (3)
  syn_keep on the carries pushes them into general routing. Timing model: 14 ps (fast) to 22 ps
  (slow) a carry; `.placeloc` moves the chain anywhere, crossing clock regions costs nothing.
- **Harness** (`carry_delay_line.vhd`, register 13 tap, 14 line on, 15 taps): b's pin is b's
  level (whole fast clocks) through a 96-cell chain and a one-hot AND-OR tree of named EFX_LUT4s
  (48 + 12 + 3 + 1), no output register. Hand placed by `scripts/make_line_placeloc.py 184 226
  185 187 188 189` (chain x 184 y 226..321, tree columns 185/187/188/189; 186 is block RAM),
  frozen by `scripts/lock_line.py` (placement + the 256 nets among the frozen cells) into
  `fpga/tsemac_soc/hrpwm_lock/`, enabled by `fpga/tsemac_soc/efx_pnr_settings.ini`;
  `scripts/check_line.py` checks every build (chain intact, per-tap delays from the timing
  model, against a reference json).
- **Freezing works, and needs both locks:** after an RTL change (the trigger's default) and an
  interface change (a's OUTDELAY), with .placeloc + .rcf all 96 taps' modelled delays were
  identical to the picosecond; with .placeloc alone all 96 changed, by hundreds of ps.
  Synthesis-made LUT names (the first, inferred tree) broke the .placeloc on the first change:
  everything placed must be a named instance.
- **The tree spoils the order:** in the model the taps are not monotonic (steps -790..+407 ps),
  their delays spread 2.2..4.4 ns (slow corner); sorted, the gaps average 23 ps, the largest 160 ps.
  So this line is used through a calibration table, or redesigned without a tree: inject the edge
  at a selectable cell and take the output from the chain's fixed end.
- **On the board** (`results/2026-12-21_072859_sweep_tap_800MHz_locked/line_taps.png`, the locked
  image, CRC 889a054d): every tap's delay at b's pin, rise and fall alike, follows the slow-corner
  model almost exactly (correlation 0.9965; span 2172 ps measured, 2213 ps modelled; the fast
  corner model predicts 1389). Sorted: 96 delays over 2.17 ns, gaps mean 23 ps, two over 100 ps
  (110, 260). Folded modulo the 1.25 ns coarse step (a tap 1.25 ns later with the coarse edge a
  clock earlier): a delay every 13 ps on average, one gap over 100 ps (178 ps rise, 137 ps fall).
  So the 100 ps target is met except for one hole, which comes from the tree's routing.
- **Where we stopped (2026-12-21):** the board runs the locked delay line image at 800 MHz (CRC
  889a054d; fpga/tsemac_soc/efx_pnr_settings.ini enables the locks for every build in that
  directory: delete or edit it to build without them). The how-to is the skill
  `efinity-hand-placement`; partitions are documented there but not tried.
- **The line without a tree (2026-12-22):** `carry_inject_line.vhd` replaces `carry_delay_line` on b's pin. The edge is launched
  into the chain at the selected cell and leaves at the chain's fixed end. Every cell has a launch
  register of its own on the 800 MHz clock, in the column beside it (chain x 184, y 200..295,
  registers x 185: `make_inject_placeloc.py 184 200 185`), so every tap has the same short route and
  differs only in its carries. Tap t is t carries later than tap 0. Placement alone left a few
  registers (1 of 96 in `fpga/hrpwm/inject_lab`, 7 in the full image) on detours of 150..350 ps;
  a maximum delay for each tap (`make_inject_sdc.py`, `hrpwm_inject/line.sdc`, added by build.sh)
  removes them. Result: **96 taps in order, every step 21 ps** (13 ps fast corner), span 1995 ps
  (1235 fast), largest gap 21 ps against the tree's measured 178. Frozen in
  `fpga/tsemac_soc/hrpwm_inject/`; after an RTL and an interface change 0 of 96 taps differ
  (`check_inject_line.py`). The model has no clock skew between the launch registers; silicon
  may, and the scope will show it (`measure.py sweep --what tap`). At the fast corner 96 taps span
  15 ps less than a coarse clock; the tapped line's silicon followed the slow corner.
- **Measured, the line without a tree** (image CRC 48667581, sequence 99, two passes of 4 captures a
  tap: `results/2026-12-22_sweep_tap_inject_800MHz_pass1` and `_pass2`, plot `line_taps.png` in
  the first, by `plot_inject_line.py`): 21.2 ps a tap on the rise, 21.3 on the fall (model, slow
  corner: 21), spans 2057 and 2002 ps, no jumps. Distance from a straight line -34..+56 ps (rise),
  -49..+39 (fall); steps -43..+85 ps. **Folded on the coarse clock the largest gap is 48 ps (rise),
  55 ps (fall): the 100 ps target is met, both edges.** Neighbouring taps are not always in order
  (9 of 95 rising steps, 28 falling ones go backwards): measurement noise is about 8 ps a tap, but
  the two passes agree on an unevenness of 15 ps rms (rise) and 18 (fall), so most of it is
  real. On the fall it is mainly every other carry cell, +-14 ps; the rise hardly has that.
  Not explained (clock skew between the launch registers and the carry cells themselves are the
  candidates). One board, room temperature; not repeated on a rebuilt image.
- **b as a PWM through the line (2026-12-22, on the board):** `hrpwm_harness` registers 16 center, 17
  duty (1/256 fast clock), 18 taps per clock x 256 (the calibration), 19 mode (1: PWM; 0: the
  manual tap of register 13). One line does both edges: `lead` launches the pulse at the rise's
  tap, `hold` takes over two clocks later at the fall's tap and ends it (`hrpwm_pkg`'s
  line_levels). New settings at a period start, the taps just after it while the line is low: the
  pulse lies between clock 64 (80 ns) and period - 8, and is at least 6 clocks (7.5 ns), or lead's
  own end would stretch it. Width swept in 98 ps steps over 6.25 ns, five clock boundaries, two
  runs each (`measure.py sweep --what pwm`, `plot_pwm.py`; `results/2026-12-22_sweep_pwm_800MHz_*`):

  | taps per clock | width error | rms | step, 98 ps asked |
  |---|---|---|---|
  | 58.8 (from the tap sweep's slope) | -63..+66 ps | 31 ps | 11..218 ps |
  | 57.6 (from the PWM's own drift over a clock) | -40..+56 ps | 22 ps | 48..165 ps |

  No step goes backwards. What is left is mostly the taps' own unevenness (the tap sweep
  predicts the first run's errors with a correlation of 0.79): a table of the taps' delays in
  place of the one factor should take the edges from about 20 to 12..14 ps rms. Register 18's
  power-up default is still 58.8. The settings were still while measured: the scope folds many
  equal periods, so changes from period to period are only tested in simulation.
- (2026-12-23: the image with the .rcf was rejected again, see "Images that do not load" below.)
- **The routing lock is off again (`efx_pnr_settings.ini`: placement only).** The first PWM image,
  built with hrpwm_inject's .rcf taken from the design before the PWM logic (CRC e9bc6019), was
  tried and never confirmed itself: back to golden. The same design with the placement and the
  per-tap limits but no .rcf (CRC 8c99d8d2) runs. The build with the .rcf had reported no error, no
  overlap and closed timing. Not proven to be the .rcf (the failing image was not tried twice),
  but it is not needed either: without it every step is still 21 ps in the model, only the fixed
  way to the pin differs (22 ps). The freeze tests before this compared models, not images.
- **The calibration table (2026-12-23, on the board, image CRC ec110e49):** mode 2 takes each edge's
  tap from a table of 256 fractions, one for the rise and one for the fall (registers 20..22,
  loaded over the network in a second and checked by a sum). `tap_table.py` makes it from tap
  sweeps, `calibrate_line.sh` does the whole of it. The table and the taps per clock (57.6) in
  turn, two runs each, widths in 98 ps steps over 6.25 ns
  (`results/2026-12-23_pwm_table_run1/table_vs_factor.png`):

  | | taps per clock | table |
  |---|---|---|
  | width error | -59..+60 ps, 26.7 rms | -52..+52 ps, 18.4 rms |
  | the same less the measurement's noise (13 ps) | 23 rms | 13 rms |
  | rise, fall, less the noise | 15, 18 rms | 12, 12 rms |
  | step, 98 ps asked | 32..158 ps | 45..162 ps |

  The table is near the best this line can do: by all four tap sweeps it leaves 10..11 ps rms an
  edge, an ideal one 8.5..9 (the taps are 21 ps apart and uneven). The taps' unevenness was the
  same as the day before on another build, to within the noise (11 ps rms), so a table stays
  good; the delay per tap was 1.3 % (rise) and 1.0 % (fall) longer, 13..17 ps over a clock.
  Whether that is temperature is not known. The table is in block RAM or registers of the image:
  it is gone after a reload, and nothing loads it at power-up yet.
- **To do later (the user, 2026-12-23): the temperature test.** It decides whether one stored table
  will do or the line must correct itself while it runs. Between 2026-12-22 and -23 the delay per
  tap moved by 1.0..1.3 % (13..17 ps over a clock), cause unknown. Warm the board gently (a
  hairdryer or a heat gun on low) with a thermometer at the FPGA, and at each temperature, once
  steady: a tap sweep (`measure.py sweep --what tap`, 4.5 minutes) for the slope and the
  unevenness, and one PWM sweep with a table made cold. Questions: ps per tap per kelvin; is it
  one factor for all taps (then a table and one number that follows it are enough); does the
  fixed way to the pin drift too. Note the supply voltage, which moves the delay as well.
- Next for scheme C: the drift with temperature (above), period-to-period changes,
  and the PSU's modulators. Before (done): ~~close the hole~~ (more taps or a better placed tree), the injection design
  without a tree, the drift with temperature, and the line in a PWM (rise and fall lines).

## The reusable block and the phase shift modulator (2026-12-23)

- **`fine_edge_output`** (`fpga/source/hrpwm/`): one output for any PWM on a 125 MHz clock. In: an
  edge (level, position in 1/2048 of the clock) and an enable; out: the pin, a fixed time later,
  to a tap of about 21 ps. Registers in front of everything, the coarse edge placed inside on a
  750 MHz clock (6 x 125 from the same PLL, PLL_BR0, so the paths between are timed), a table of
  taps for rises and one for falls. Edges of an output are at least 4 clocks (32 ns) apart; a rise
  sooner after a fall is left out, a fall sooner after a rise waits. About 380 registers, 315
  LUTs, 109 adders, 4 RAMs. An output is added in `make_fine_edge_constraints.py` (LINES).
- **`fine_phase_shift_modulator`**: two half bridge legs as `dhb_modulator_pkg` has them, phase and
  dead time in 3.9 ps. Every edge once a period in the same order at any phase (|phase| up to a
  quarter period less the dead time and 64 ns), so a jump of the phase skips and repeats nothing.
  `fine_phase_shift_harness`: registers 1400.. (scheme 2), outputs 1..4 on CH1..CH4: primary high,
  primary low, secondary high, secondary low. The earlier harness is at commit 9853643.
- **Lines:** four, three of them in new places (x 212, y 8, 112, 216; x 184, y 200). In the model
  every step of every line is 21 ps and all clocks close (fast 0.018 ns, 125 to 750 MHz 0.494).
  Placement and a limit for each tap, no routing lock. The FPGA was full (98.6 %): the LCD and the
  touch screen are left out (`with_panel` in `tsemac_soc_top.vhd`).
- **On the board** (image CRC 1a99f51b, `results/2026-12-23_phase_shift_waves.png`): phase and dead
  time are as set to fixed offsets from pin to pin (from the primary high's turn on 0.3..2.5 ns,
  e.g. 100 ns of dead time measured 98.2 and 100.9); they do not depend on the setting and are to
  be trimmed out. Phase stepped by 98 ps over 6.2 ns: error -42..+47 ps, 19 ps rms (16 less the
  noise), no step backwards (`results/2026-12-23_phase_shift.png`).
- **Does a calibration carry over?** In the same place, yes: output 4's line has the unevenness of
  the single line there before, with other logic and clocks around it (correlation 0.72 and 0.77,
  noise included). To another place, no: rises of different lines are unrelated, falls share only
  the odd/even pattern (+-14 ps). Every line needs its own table.
- **The calibrated tables gained next to nothing here** (secondary's edges 16..20 ps rms less the
  noise with even tables, 14..19 with calibrated). Why, as far as the data shows: a tap's delay was
  known to about 10 ps only (two sweeps, noisier than the single line's), so the tables follow
  noise; and a disturbance in step with the 125 MHz clock moves edges by about 9 ps rms depending
  on where in the 8 ns they fall (slot 4 of the 6 is 10..20 ps late; `measure_phase_shift.py
  slots`). The single line's 800 MHz clock was in no step with 125 MHz, so there it averaged out.
  Better: more sweeps a tap (four times the captures, about 70 minutes, halves the noise), or a
  measurement inside the FPGA; and a table over the whole 8 ns, 1536 entries, which would fit the
  RAMs already used.
- **Trims (done, 2026-12-23):** `fine_edge_output` has `rise_trim` and `fall_trim`, 0..2047 of
  1/2048 clock, added before the check of the edges' spacing; registers 1424..1431, written while
  the modulator is stopped. `measure_phase_shift.py trims` measures the offsets over 12 random
  phases and dead times, sets the trims and measures again (70 s; twice from zero). Offsets of
  0..2460 ps came down to -32..+12 ps, +-10 ps of noise; dead times within 32 ps
  (`results/2026-12-23_ps_trims.json`). The primary's falls never move, each is made by one tap,
  so they keep that tap's error. The scope's skew from channel to channel has not been measured
  and is in the trims between outputs. After 12 power cycles the same trims gave -33..+17 ps. Trims and tables are lost when the FPGA is loaded
  (`measure_phase_shift.py load FILE.json`).

### Images that do not load (cause most likely found and fixed, 2026-12-23)

The FPGA rejects an application image (cfg_ERROR), the board stays in the golden one until a power
cycle. It is the loading, not the design: golden is back after 50..58 s, the design's own fallback
timer takes 120 s, and the image had read back right from the flash. Two kinds:

- **The image built with the .rcf routing lock (CRC e9bc6019): rejected 2 of 2 times** (2026-12-22
  and 23), the second right after 138 good loads of others. So it is most likely the image, and the
  routing lock stays off. What in it the FPGA does not take is not known.
- **Good images, now and then:** 835ca430 (at power-up on 2026-12-21, after it had run), ae0db1c1
  and 3dde9b1b (2026-12-23, each at its first upload). The same bits loaded later. Not reproduced
  since: `fpga/hrpwm/scripts/reload_test.py` did 123 reloads without writing the flash and 15
  uploads (one image over itself, two in turn, ae0db1c1) without a rejection. Cause not known.
- Ruled out: the size (1 023 664 bytes loaded), many retries behind good loads (loading takes under
  a second; the 5..24 s until the board answers are the network's start). The configuration clock
  is at its slowest already (DIV8).
- 12 power-ups in a row, off for seconds each time (`power_up_log.py`,
  `results/2026-12-23_power_ups.txt`): 12 good loads. The rejection at a power-up came after a
  night off.
- **It is not one misread (2026-12-23):** Efinix's AN 010: the FPGA tries a new image 6 times, up to 41 s,
  before it goes back to golden, and golden did come back after 50..58 s. So all six tries fail, while
  the same file, uploaded again after a power cycle, loads. Either the flash holds something the FPGA reads
  differently from the firmware's check, or a state that lasts until the power is off. After every rejection so
  far the image was uploaded again, which rewrites the flash and hides which. **At the next
  rejection do not upload:** power cycle, then reload what is there (reload_test.py's devmem command).
- **The cause, most likely: a false pulse on cfg_CONFIG from the design that is left (2026-12-23,
  evening).** remote_update.vhd decoded cfg_CONFIG, which starts the reload asynchronously, from its state:
  `state[0] AND cfg_ENA`. From selecting (01) to enabling (10) both bits change, and where the falling one
  comes later the AND gives a short pulse 2 us too early, just as cfg_ENA rises. How late it comes is the
  routing's, so each build has its own (the timing model, slow and fast corner):

  | running design | state[0] to cfg_CONFIG later than cfg_ENA | rejected when it is left |
  |---|---|---|
  | 3ebbceda | 255, 166 ps: a pulse | 5 of 11, one of them 3 plain reloads after an upload |
  | 98a2239a | -21, -14 ps: none | 0 of 3 |
  | 05a89680 | build not kept | 0 of about 260, with and without uploads |
  | b23ce128, with the fix | no AND gate any more | 0 of 40 reloads |

  It is not the upload (3ebbceda was rejected in a plain reload of itself), not the new image (with a
  firmware that went through golden, golden itself was the load that failed: golden never marked the image
  as tried) and not the 3.3 V. Going through golden is no cure; that change was taken out again.
- **The fix:** cfg_ENA and cfg_CONFIG each from a register of its own. The build with it
  (b23ce128) loaded 40 of 40 times. That does not prove the cause by itself, since good builds of the
  old circuit reloaded as well; the pulse was not measured. Images built before this can still have it.
- The build with the fix is calibrated: `results/2026-12-23_b23ce128_tables.json` and `_trims.json`, edges within
  13 ps of where they were asked after the trims, as means over many phases and dead times. At one setting
  each edge keeps its taps' own error: loaded again after a reload, at the default dead time and five phases
  near 90 degrees, single edges were up to 55 ps off against output 1's rise. They hold for this image only.
- **The calibration is loaded at every start** (2026-12-23): `measure_phase_shift.py store`, `hrpwm_calibration.c`, in
  the guide. On the board: after an FPGA reload through golden all eight edges where they were, within 7.5 ps
  (3 captures at 10 settings); damaged files, another image's or build's and values out of range are refused, the
  outputs running on. After a power cycle too: loaded by itself, every edge
  within 10 ps of before. Not tried: the FPGA not taking a file.
- **The first trims of this build were wrong for output 4 by about 0.4 ns: CH4's ground clip was off** when they were measured
  (21:35; the capture of 21:34 has it: peaks of -1.4 and 4.7 V, the other channels -0.6 and 4.0). A channel without its
  ground reads 0.4..0.6 ns late; later the same evening it was CH1's, and all other outputs seemed early. With all four on,
  new trims (`_trims.json` replaced, the old ones in git, 2dc3a50): all edges within 37 ps in two checks of 6 settings,
  5..20 ps uncertain. `trims` now refuses a channel that overshoots by more than 1 V.
- **The alignment between outputs is known only to about 0.4 ns: the probes set the limit** (2026-12-24, x10 probes with clip
  leads). The trims line the edges up as each output's own probe shows them (37 ps, repeatable while nothing is touched),
  which is not the same as at the pins. Two probes on output 1 read the same edge 540 ps apart; with their cables
  swapped at the scope -336 ps, so about 440 ps the probe and its ground, 100 ps the scope's channel; one ground clip moved
  next to the other's: 70 ps. An output with a second probe on it also seemed 330..420 ps later.
  One probe taken from output to output did not settle it: output 4 against output 3 came out +390/+370 ps (rise/fall)
  with CH4's probe and -57/+14 ps with CH3's, after probes had been moved. No trims were made from this.
  Not affected: the steps, an output's edge against itself at other settings. To do better: ground springs or
  soldered coaxial leads, one probe a pin, nothing moved between a skew measurement and the trims. Worth it only if the
  power stage needs it: compare with the gate drivers' own delay differences first.
- main has the fix too (038050c). Its application image, built with Efinity 2026.2 (acda7109), loaded at its
  first upload and 30 of 30 reloads.
- **The golden image has the fix too** (2026-12-23): main's f0c4a2aa, written over the network in place of one of 9 October
  with the old circuit, which may have been the rejection of 2026-12-21. 7 of 7 reloads through it.
- **What was written is right:** after each of the rejections checked, a power
  cycle and a reload of the flash as it was loaded the image.
- **Not the 3.3 V:** in two recorded rejections the pins idle at a steady 3.3 V from the switch through the
  tries. The 5 V supply gives 220 mA with golden or the application, 155 mA while no design runs.
- **Another fault, seen once (17:53):** after a same-image upload nothing came back, golden neither, no
  Ethernet link, and the idle pins fell from 3.3 to 2.5..2.7 V every 31 us until the power cycle. The
  flash was right there too. Cause not known; the current was not read.
- The settings are Efinix's defaults: DIV8, sampling on the falling edge, flash power down on.
- Not tested: a power-up after hours off, an upload after hours of running. `power_up_log.py` and
  the board's /update tell a rejection (fell_back true) from an image that hangs.
- Found on the way: the Ethernet's, the SPI flash's and the HyperRAM's output pins had no timing constraints. **They have now**
  (2026-12-23, `tsemac_soc.sdc`, the Interface Designer's values), and `build.sh` stops on a build that misses
  its timing or whose pins need other values (`check_timing.py`). The images built before meet them too, timed
  afterwards: b23ce128 with 0.032 ns of hold left (a HyperRAM data output), main's golden f0c4a2aa 0.089 ns, main's application
  acda7109 0.251 ns. So the model gives no reason to blame these pins for the crash of 2026-12-23. A trial
  build with them: 0.107 ns or more at the pins, the delay lines' steps all 21 ps; not loaded on the board.
  Covered is core to pin register only, not the board's side (HyperRAM and PHY setup and hold).
- The image that runs with the trims (3dde9b1b) was built with placement seed 3, the project has 2.

## The lines measured inside the FPGA (2026-12-23)

- **The design is cut down** to the SoC, the HRPWM and the scope block (`tsemac_soc_top.vhd`; the
  power supply's blocks are on main, here up to f3cb1e8): 58.59% of the FPGA instead of 99, 49 % without
  the scope block. All gates, relays and gate supplies are tied low. Without the scope block two
  loads of an image ran and never came up on the network (golden after 120 s, fell_back false);
  with it the board came up at once. Most likely its DMA, cut down by synthesis, hangs the
  firmware; not proven (the same design without the meter or with another seed was not tried).
- **`fine_edge_meter.vhd`**: the internal oscillator (10 MHz, in no relation to the PLLs) samples each
  line's end and a marker a fast clock ahead of the line, while the outputs repeat a short
  pattern; the part of the samples between the two is the line's delay. No scope, all four lines,
  rises and falls at once. Registers 1436..1447, `scripts/measure_inside.py`.
- **Noise 3 ps rms in 0.2 s** with a pattern of 12 clocks (periods of 11 and 19 clocks: 14 ps, too
  near a simple ratio to 10 MHz). All taps of all lines, two sweeps: 47 s; the scope took 17
  minutes for about 10 ps.
- **It is right:** whole fast clocks read to 0.13 % or better; the taps' unevenness from patterns of 10,
  12 and 13 clocks agrees (correlation 0.93..0.98, 4..6 ps between two), and with the scope's as
  well as the scope's noise lets it (0.68..0.86).
- **Tables from it, checked with the scope** (phase in 98 ps steps, two runs each, less the noise):
  the secondary's edges 17.7..22.2 ps rms with even tables, 12.4..18.7 with the calibrated ones
  (`results/2026-12-23_inside_phase.png`); steps 61..152 ps instead of 37..165. The nearest tap
  leaves 8..11 ps by itself.
- **What is left: the fast clock's six edges in a pwm clock are not even.** Edges from the fifth
  (slot 4) come 8..24 ps late on the scope. The meter shows the same slot late, but by 23..39 ps: some of
  that is its own (all outputs and its reference switch together), so correct the slots
  from the scope, or find the cause.
- The pins' fixed offsets are within about 20 ps of the build before: trims survive a rebuild that
  keeps the lines.

## A table for each of the six fast clocks (2026-12-23)

- **Each output and edge has six tables**, one for each fast clock (slot) of the pwm clock, in the same
  4 memory blocks an output as before (`fine_edge_output.vhd`; table word = output x 1024 + 512 for
  falls + slot x 64 + word). No added latency, and no step backwards from an offset at a
  slot's limit. Loading takes 34 s over the network. Old files with one table still load.
- **The slots measured** (scope, still pattern, six taps, +-2.3 ps): the fifth 7..18 ps late on all outputs,
  the second 10..17 ps early on rises only. It hardly depends on the tap.
- **They depend on what the outputs do.** While modulating the fifth is 8..14 ps late, the second 4..12 early
  on rises, and otherwise on falls than in the pattern. Tested on independent runs, the
  modulator's own errors take what the taps leave from 8.5 to 6.2 ps rms, the pattern's to 7.6. So:
  `measure_inside.py tables ... --phase` (phase runs with --codes=-41:41), not `--slots`.
- **The gain is small:** fresh runs at other phases, the secondary's four edges, less the noise: 12.8 ps rms
  with one table, 11.8 with six (`results/2026-12-23_slots_phase.png`; the pattern's: 13.4 and
  12.2). Steps of 98 ps came out 48..146 ps, no better than without (59..149), noise of about
  9 ps an edge included. The nearest of the uneven taps leaves 9..10 ps by itself: that is the limit now,
  not the slots.
- Calibrate again after a build: the taps moved by 5..9 ps rms (about 4.5 is the meter's noise).
- The image, 05a89680, was rejected at its first load and accepted after a power cycle, the same file: one
  more of the loading failures.
- **One table a line and edge is the default** (the user, 2026-12-23): `calibrate_phase_shift.sh` measures the
  taps inside the FPGA, makes and loads single tables and trims (4 minutes; `results/2026-12-23_single_*`,
  edges within 19 ps). The guide for other projects is `hrpwm_results.md`.
- **Next:** the loading failures; the meter against temperature; then the PSU's modulators.

## Risks

- The scope may not reach the 10 ps range even with averaging: the ADP3450's interpolation
  error and probe noise set a floor, found in phase 0. Below that floor only the mean value
  method resolves steps, and it says nothing about jitter.
- SoC and Ethernet switching in the application image add jitter and supply noise to the PWM
  pins. The standalone harness shows how much, if it matters.
- A hand-placed line is sensitive to routing: the router can take different paths between
  builds. The post-route hook has to catch that, not the scope.
- Running above the timing-closed clock (only as a test of the margin) gives results that
  do not hold over temperature or across boards.
