# High-resolution PWM on a Titanium FPGA: how to build it, and what it does

A PWM edge placed in steps of about 21 ps on an ordinary Titanium output pin, from a 125 MHz modulator:
a carry chain is the fine delay, a 750 MHz clock the coarse one. This is the guide for using it in
another project. The history, the failed attempts and the open questions are in `hrpwm_plan.md`.

Tried on one Ti60F225 (C4) board at room temperature, with Efinity 2026.2. "Not tested" below means that.

## What you get

| | Result |
|---|---|
| Edge step | 21.3 ps a tap on average (model, slow corner: 21) |
| Phase steps of 98 ps, measured on the scope | 46..149 ps, never backwards (includes about 9 ps rms of scope noise an edge) |
| Edge error, calibrated, less the scope's noise | 13 ps rms; at most about +-60 ps with the noise |
| Fixed offsets between four pins after trimming | within about 25 ps (up to 2.5 ns before) |
| Calibration | inside the FPGA, 47 s a sweep for four outputs, no scope |
| Cost an output | about 810 logic cells and 4 block RAMs, one column of 97 cells |
| Limits | edges of one output at least 4 pwm clocks (32 ns) apart |

What sets the error is the taps' own unevenness: single steps are -34..+80 ps, so the nearest tap is
9..10 ps rms off. More calibration does not help; finer or more even taps would.

### The simpler ways, for comparison

| Scheme | Step | Needs |
|---|---|---|
| DDIO at 500 MHz | 1 ns, within +-0.03 steps | a fast counter, nothing by hand |
| DDIO at 800 MHz | 625 ps, width error -23..+24 ps | the same, tight timing |
| DDIO at 1000 MHz | 500 ps, but some rising edges 100..334 ps off | do not use: 65 ps of slack |
| Carry line, this guide | about 21 ps | hand placement and a calibration table |

If 625 ps is enough, use DDIO and stop here.

## How it works

```
 any PWM, 125 MHz          fine_edge_output (one an output)
 edge: level, position --> trim --> spacing check --> x 6 --> slot 0..5 --> which 750 MHz clock
 (1/2048 clock, 3.9 ps)                                 \--> fraction --> table --> tap 0..95
                                                                                      |
   launch registers, 750 MHz, one beside each carry cell:   . . . . X . . . .  <------+
   carry chain, 96 EFX_ADD cells:                      0 -> - - - - * - - - - --> pin
```

- **The edge enters the chain at a selected cell and leaves at its fixed end.** Tap t passes t carries.
  The other way round (one entry, a multiplexer choosing among the taps) was tried: the
  multiplexer's routes differ by hundreds of ps, so the taps are out of order with gaps of 137..178 ps.
- **Every cell has its own launch register** on the fast clock. The clock network reaches them all at nearly
  the same time; one data net fanned out to 96 cells would not.
- **One line makes both edges.** `lead` launches the rise at its tap; `hold` joins at the fall's tap two
  clocks earlier and ends the pulse.
- **No register after the line.** The end of the chain drives the pin.
- **The table** turns 256 fractions of a fast clock into taps, for rises and falls apart, because the
  taps are uneven and differ between the two.
- **The line must be longer than one fast clock**: 96 x 21.3 = 2045 ps against 1333. At the model's fast corner
  (13 ps a carry) it would be 1235 ps, too short. The one chip measured follows the slow corner;
  for a product check cold, fast parts or use a longer line. Not tested.

## Building it into a project

### 1. Files

From `fpga/source/hrpwm/`:

| File | Use |
|---|---|
| `fine_edge_pkg.vhd` | the types: `fine_edge` (valid, level, position), `fine_time` |
| `fine_edge_output.vhd` | the output: put one behind each PWM signal |
| `fine_edge_meter.vhd` | measures the lines for the calibration |
| `fine_phase_shift_modulator.vhd` | an example modulator: two half bridge legs |
| `fine_phase_shift_harness.vhd` | an example of all of it on a register bus |

`sim/` has their VUnit testbenches. From `fpga/hrpwm/scripts/`: `make_fine_edge_constraints.py`,
`check_fine_edge_lines.py` (and `.sh`), `measure_inside.py`, `measure_phase_shift.py`.

### 2. Clocks

One PLL makes both clocks: 750 MHz (fast) and 125 MHz (pwm), exactly 6 : 1, so the paths between them are timed.
In the SDC give periods that are **exact multiples in whole picoseconds**, or the analysis finds clock
edges 1 ps apart and fails every path:

```
create_clock -period 1.333 -name hrpwm_fast_clk [get_ports {hrpwm_fast_clk}]
create_clock -period 7.998 -name hrpwm_pwm_clk  [get_ports {hrpwm_pwm_clk}]
create_clock -period 100.000 -name cfg_clk      [get_ports {cfg_clk}]
set_clock_groups -asynchronous -group {hrpwm_fast_clk hrpwm_pwm_clk} -group {<your clocks>} -group {cfg_clk}
```

- `cfg_clk` is the internal oscillator at 10 MHz, for the meter. It must come from no PLL of the PWM's.
- A PLL output clock may not drive logic. To feed this PLL from another one's clock, use a register that
  toggles on it (62.5 MHz here) as the reference, and take the feedback through the core
  (`gen_peri.py`, `hrpwm_pll`).
- Another fast clock: the global network stops at 1000 MHz. Change `ratio` in `fine_edge_output.vhd` and
  `g_taps_per_clock_256` (256 x fast period / 21.3 ps). Only 6 : 1 was tested with this block.

### 3. Drive it

Give `edge.valid` for one pwm clock with the level and the position in that clock (0..2047). The edge comes out a
fixed time later. Rules:

- At least 4 clocks between an output's edges. A rise too soon after a fall is **left out**; a fall too soon after
  a rise **waits**. Both are chosen so that a gate never stays on by mistake.
- `enable = '0'` takes the output low, and it stays low until the next rise. This passes through registers on
  the pwm clock: a protection trip that must not depend on a clock needs its own path.
- Hold `rise_trim` and `fall_trim` still while the output is used.
- Take new settings all together at a period's start, and order the edges so that no setting can skip or
  repeat one: `fine_phase_shift_modulator` starts its count a quarter period early for this.

### 4. Synthesis settings

- `insert-carry-skip = 0` in the project XML. With 1, synthesis rebuilds the chain as other logic.
- Do not put `syn_keep` on the carry nets. It belongs on the launch registers and the tap selects.

### 5. Placement and timing of the line

1. In `make_fine_edge_constraints.py` edit `LINES`: for each output its instance path, chain column, first row,
   launch register column (the next one) and port. Use logic columns only (its docstring lists
   the RAM and DSP columns of the Ti60), rows up to 321, the end near the pad. Also set the fast clock's name
   if yours is not `hrpwm_fast_clk`.
2. Run it with the output directory only: it writes `lines.placeloc` and a first `lines.sdc`.
3. Put `loc_assignment = <dir>/lines.placeloc` in `efx_pnr_settings.ini` in the project directory, and add
   `lines.sdc` to the project's constraints.
4. Build, then run `check_fine_edge_lines.py`. A few registers of each line will be on detours of 150..350 ps:
   nothing has asked the router for less.
5. Run `make_fine_edge_constraints.py <dir> <that json>`: this adds a maximum delay for every tap. Build again.
6. Check again: **every step must be 21 ps**. Keep this json as the reference, and check every build against it.

Do step 2 to 6 again when a line or its pad moves. Do not lock the routing with an .rcf: the one image
built that way was rejected by the FPGA both times it was loaded, and the limits give the same steps.

### 6. Calibrate

Needed after every build, and each line needs its own table: another place on the chip has another unevenness.

1. **Taps, inside the FPGA.** All outputs repeat a short pattern while the oscillator samples each line's end and a marker
   ahead of it. The share of samples between the two is the delay. About 3 ps rms in 0.2 s a tap.
   Use patterns of 10, 12 and 13 pwm clocks and average them; 11 and 19 are four times as noisy, being close to
   a simple ratio with 10 MHz.
2. **One table for each output and edge** from the nearest taps, all with the same start on the line.
3. **Trims**, with a scope: each pin's fixed delay, taken out by `rise_trim` and `fall_trim`. The scope's skew between channels
   goes into them, so measure that first if absolute alignment matters. A probe with its ground clip off reads 0.4..0.6 ns late; the
   script refuses a channel that overshoots like one. With clip leads the
   alignment between outputs is good to about 0.4 ns only: where a clip sits moved a probe's reading by up to that, and a
   second probe on a pin seemed to delay it as much. Use ground springs or soldered coaxial leads for better.

`calibrate_phase_shift.sh PREFIX` does all three in about 4 minutes and stores the result. **The outputs switch at 9.6..12.5 MHz in step 1: never with a
power stage connected.** 

The FPGA loses tables and trims with every reload and power cycle. The script's last step (`measure_phase_shift.py
store TABLES.json TRIMS.json`) puts both into a file in the board's flash, with the CRC-32 and build of the image they were
measured on, and the firmware (`firmware/apps/scope/src/hrpwm_calibration.c`) loads it at every start before anything
else uses the modulator: outputs low, write, read back, run. For another image, or with a damaged file, it loads nothing (even
tables); if the FPGA does not take it the outputs stay low. `GET /hrpwm_calibration` tells. In a power supply, start
the gates only once it says loaded.

The block can hold a table for each of the six fast clocks (`measure_inside.py tables --phase`). It is not
worth it: 12.8 to 11.8 ps rms, and it holds only for what the outputs were doing when measured.

### 7. Check it on a scope

An ordinary 100 MS/s scope is enough, by folding thousands of periods on one another:

- Make the PWM period not a whole number of samples (5.008 us here), and measure against an edge of the same FPGA.
- Keep edges on different channels hundreds of ns apart. Switching together moved them by 0.23..0.29 ns.
- Move an edge by a known amount first (a whole clock), and see that it reads back right.
- Give errors with the measurement's own noise taken out, found from repeated runs.

## What went wrong, so that you need not repeat it

| Symptom | Cause |
|---|---|
| The chain is gone or rewired after synthesis | the same input on every cell, carry skip, or syn_keep on carries |
| Place and route: "no such cell" after a small change | synthesis-made names in the .placeloc: place only instances you named |
| Every pwm to fast path fails timing | the two periods are not exact multiples in whole ps |
| The tap limits fail by 1.8 ns | they must include the clock's arrival at the launch register (1844 ps) |
| The tap limits are ignored | the port has no `set_output_delay` |
| Calibrating gained nothing | the tap measurement was too noisy (10 ps from the scope): use the meter |
| Edges in the fifth of the six fast clocks 8..14 ps late | disturbance in step with 125 MHz; small, left alone |
| A design cut down to the PWM and the SoC never came up | most likely the firmware used a block that synthesis had removed |

## Results in detail

Taps, measured inside the FPGA (image 05a89680, the mean of three patterns):

| Output | Edge | ps a tap | Unevenness, rms | Single steps |
|---|---|---|---|---|
| 1 | rise | 21.13 | 13.4 ps | -10..+52 ps |
| 1 | fall | 21.08 | 18.4 ps | -24..+69 ps |
| 2 | rise | 21.86 | 18.3 ps | -30..+61 ps |
| 2 | fall | 21.65 | 20.2 ps | -23..+80 ps |
| 3 | rise | 21.56 | 11.9 ps | -9..+55 ps |
| 3 | fall | 21.58 | 16.2 ps | -29..+71 ps |
| 4 | rise | 21.33 | 13.5 ps | -9..+67 ps |
| 4 | fall | 21.34 | 18.7 ps | -34..+77 ps |

Phase shift modulator, the four edges of the secondary while the phase is stepped by 98 ps, less the scope's noise:

| Tables | Edge error, rms | Steps |
|---|---|---|
| Even, no calibration (previous build) | 20.1 ps | 37..165 ps |
| One a line and edge, from the meter (two pairs of runs) | 13.4 and 12.8 ps | 46..148 and 59..149 ps |
| One for each fast clock as well | 11.8 ps | 48..146 ps |

Trims with one table a line and edge, 2026-12-23. "Before" is with the trims found earlier the same day with
other tables, so they carry over; with no trims at all the offsets were 0..2477 ps:

| Output | Edge | Offset before | Trim (3.9 ps) | Offset after |
|---|---|---|---|---|
| 1 | rise | 0 ps | 630 | +0 ps |
| 1 | fall | 13 ps | 544 | +4 ps |
| 2 | rise | -3 ps | 306 | -19 ps |
| 2 | fall | -9 ps | 153 | -2 ps |
| 3 | rise | 1 ps | 191 | -16 ps |
| 3 | fall | -12 ps | 29 | -9 ps |
| 4 | rise | -10 ps | 157 | -14 ps |
| 4 | fall | 2 ps | 0 | -5 ps |

- The meter's scale, checked by moving edges by whole fast clocks: right to 0.13 %.
- The meter against the scope: correlation 0.68..0.86, which is what the scope's noise allows.
- The same line in two builds: the taps differ by 5..9 ps rms, of which about 4.5 is the meter's noise.
- Trims after 12 power cycles: still within -33..+17 ps.

Plots in `fpga/hrpwm/results/`: `2026-12-23_slots_phase.png` (phase steps), `2026-12-23_inside_phase.png` (even
against calibrated tables), `2026-12-23_phase_shift_waves.png` (the four gate signals).

## Not tested yet

- Temperature and supply voltage. The delay a tap moved by 1.0..1.3 % between two days, 13..17 ps over a
  clock, for an unknown reason. The meter can measure this while the outputs are idle.
- Other chips, speed grades and Titanium sizes.
- Changes from period to period on the board: the scope folds equal periods. Simulation covers them.
- Jitter of single edges: this scope cannot show it.
- A real power stage.
- On this board the FPGA now and then rejected an image at loading. The cause was most likely the reload circuit, not the PWM: cfg_CONFIG was decoded from two state bits and could give a short false pulse, depending on the routing. Drive it straight from a register (`docs/hrpwm_plan.md`, "Images that do not load").
