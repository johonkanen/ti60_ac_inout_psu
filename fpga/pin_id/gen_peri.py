#!/usr/bin/env python3
# Pin identification design: every GPIO that is safe to drive toggles at its own rate, so a
# scope probe on any pin of the board names the pin. Pin i (0, 1, ...) is a square wave with
# a period of 2 * (i + 1) us (high (i + 1) us, low (i + 1) us), from the 125 MHz PLL clock.
#
# Generates pin_id.peri.xml (Efinity Interface Designer API), pin_id_top.vhd and pin_map.csv
# (index, period, pad, ball, name in the PSU design). Run with Efinity's python after
# sourcing setup.sh (build.sh does this).
#
# Not driven:
#   - inputs that another chip drives (ADC and sigma-delta data, UART RX, the reference clock)
#   - the Ethernet PHY pins and the SPI flash pins (configuration)
#   - the HyperRAM: CS# held high, RESET# low, CK low, so its DQ and RWDS stay off
# Pins the PSU design drives as outputs are driven at its strength (4); pins that no design
# uses are driven at the weakest strength (2 mA at 3.3 V, 4 mA at 1.8 V), in case something else on the board drives
# them as well.
import csv
import gzip
import os
import pickle
import re
import sys
import xml.etree.ElementTree as ET

sys.path.append(os.environ['EFXPT_HOME'] + "/bin")
from api_service.design import DesignAPI

project = "pin_id"
# seconds pin_id runs before it reloads the golden image (as remote_update.vhd's fallback
# timer does in tsemac_soc's application image): the board comes back on the network by itself
fallback_seconds = 60
here    = os.path.dirname(os.path.abspath(__file__))
psu_peri = os.path.join(here, "../tsemac_soc/tsemac_soc_application.peri.xml")

# --- every GPIO pad of the package: base name (as gpio_def spells it) -> ball
device = pickle.load(gzip.open(os.environ['EFXPT_HOME'] + "/db/resource/Ti60F225.db"))
pad_map = device._PeripheryDevice__device_package._DevicePackage__package_pad_map
pads = {}
for ball, entry in pad_map.items():
    m = re.match(r"(GPIO[LRTB]_(?:[PN]_)?\d\d)", entry._PadPackagePinMap__pad)
    if m:
        pads[m.group(1)] = ball

# --- the PSU design's pins
psu = {}   # pad -> (name, mode)
ns = {"efxpt": "http://www.efinixinc.com/peri_design_db"}
for g in ET.parse(psu_peri).getroot().iter():
    if g.tag.endswith("comp_gpio") or g.tag.endswith("}gpio"):
        if g.get("gpio_def"):
            psu[g.get("gpio_def")] = (g.get("name"), g.get("mode"))

hyperram = {pad for pad, (name, _) in psu.items() if name.startswith("hbc_")}
ethernet = {pad for pad, (name, _) in psu.items() if name.startswith(("rgmii_", "phy_"))}
inputs   = {pad for pad, (_, mode) in psu.items() if mode in ("input", "inout", "clkout")}
flash    = {"GPIOL_N_01", "GPIOL_P_01", "GPIOL_P_03", "GPIOL_N_03", "GPIOL_P_04", "GPIOL_N_04"}
fixed    = {"GPIOR_P_19": "ref_clock", "GPIOL_02": "uart_rx"}
known_outputs = {pad: name for pad, (name, mode) in psu.items()
                 if mode == "output" and pad not in hyperram | ethernet}
known_outputs.setdefault("GPIOL_01", "uart_tx")
# outputs of the older PSU design (ac_in_ac_out_lab_power_supply) not in this one
known_outputs.setdefault("GPIOL_P_09", "old_design_output")
known_outputs.setdefault("GPIOB_P_08", "old_design_output")

skip = hyperram | ethernet | inputs | flash | set(fixed)
missing = (set(psu) | set(known_outputs)) - set(pads)
if missing:
    raise SystemExit(f"pads not in the package: {sorted(missing)}")

def pad_key(pad):
    side, *rest = pad[4:].split("_")
    return (side, rest[0] if len(rest) == 2 else "", int(rest[-1]))

# the known outputs first: they are the likely header pins, and get the shortest periods
driven = sorted(known_outputs, key=pad_key) + \
         sorted((p for p in pads if p not in skip and p not in known_outputs), key=pad_key)

def io_standard(pad):
    return "1.8_V_LVCMOS" if re.match(r"GPIO[LRTB]_[PN]_", pad) else "3.3_V_LVCMOS"

def drive(pad):
    # the PSU design's strength for its outputs, else the weakest the IO standard has
    if pad in known_outputs:
        return 4
    return 4 if io_standard(pad).startswith("1.8") else 2

def port(pad):
    return "p_" + pad.lower()

# --- interface
design = DesignAPI(is_verbose=False)
design.create(project, "Ti60F225", here, overwrite=True)

for bank in ("1A", "1B", "2A", "2B", "3A", "3B", "4A", "4B"):
    design.set_iobank_voltage(bank, "1.8")
for bank in ("BL", "BR", "TL", "TR"):
    design.set_iobank_voltage(bank, "3.3")
design.set_gpio_unused_state("INPUT_WEAK_PULLUP")

# 50 MHz reference -> PLL_TR0 at 2000 MHz -> main_clock 125 MHz (as in board_test)
design.create_pll_input_clock_gpio("ref_clock")
design.assign_pkg_pin("ref_clock", "C14")
design.create_block("main_pll", "PLL")
design.assign_resource("main_pll", "PLL_TR0", "PLL")
design.set_property("main_pll", {
    "REFCLK_SOURCE"     : "EXTERNAL",
    "EXT_CLK"           : "EXT_CLK0",
    "REFCLK_FREQ"       : "50.0",
    "M"                 : "4",
    "N"                 : "1",
    "O"                 : "2",
    "FEEDBACK_MODE"     : "LOCAL",
    "FEEDBACK_CLK"      : "CLK0",
    "LOCKED_PIN"        : "pll_locked",
    # PLL at 2000 MHz; CLKOUT0 (200 MHz) is only the feedback
    "CLKOUT0_EN"        : "1",
    "CLKOUT0_DIV"       : "10",
    "CLKOUT0_PIN"       : "feedback_clock",
    "CLKOUT0_CONN_TYPE" : "GCLK",
    "CLKOUT1_EN"        : "1",
    "CLKOUT1_DIV"       : "16",
    "CLKOUT1_PIN"       : "main_clock",
}, block_type="PLL")
print(design.calc_pll_clock("main_pll"))

# remote update, as in tsemac_soc (the FPGA rejects an application image without these
# settings); used only to reload the golden image after fallback_seconds
design.create_block("osc", block_type="OSC")
design.assign_resource("osc", "OSC_0", block_type="OSC")
design.set_property("osc", {"FREQ": "10", "CLKOUT_PIN": "cfg_clk"}, block_type="OSC")
design.set_device_property("cfg", "RECONFIG_EN", "1", "RU")
design.set_device_property("cfg", "CLK_PIN", "cfg_clk", "RU")
design.set_device_property("cfg", "CBSEL_PIN", "cfg_CBSEL", "RU")
design.set_device_property("cfg", "ENA_PIN", "cfg_ENA", "RU")
design.set_device_property("cfg", "CONFIG_PIN", "cfg_CONFIG", "RU")
design.set_device_property("cfg", "ERROR_PIN", "cfg_ERROR", "RU")

def output(name, pad, strength):
    design.create_output_gpio(name)
    design.set_property(name, {"IO_STANDARD": io_standard(pad), "DRIVE_STRENGTH": str(strength)})
    design.assign_resource(name, pad)

# HyperRAM held off
hyperram_hold = {"hbc_cs_n": "1", "hbc_rst_n": "0", "hbc_ck_p": "0"}
psu_pad = {name: pad for pad, (name, _) in psu.items()}
for name in hyperram_hold:
    output(name, psu_pad[name], 4)

for pad in driven:
    output(port(pad), pad, drive(pad))

design.save()

# --- top level
lines = []
lines.append("-- Generated by gen_peri.py: do not edit.")
lines.append("-- Pin identification: pin i toggles every (i + 1) us, a period of 2 * (i + 1) us.")
lines.append("-- pin_map.csv lists the pins in order.")
lines.append("library ieee;\n    use ieee.std_logic_1164.all;\n    use ieee.numeric_std.all;\n")
lines.append("entity pin_id_top is\n    port (\n        main_clock  : in std_logic\n        ;pll_locked : in std_logic")
lines.append("        ;cfg_clk    : in std_logic\n        ;cfg_CBSEL  : out std_logic_vector(1 downto 0)\n"
             "        ;cfg_ENA    : out std_logic\n        ;cfg_CONFIG : out std_logic\n"
             "        ;cfg_ERROR  : in std_logic")
for name in hyperram_hold:
    lines.append(f"        ;{name} : out std_logic")
for pad in driven:
    lines.append(f"        ;{port(pad)} : out std_logic")
lines.append("    );\nend entity pin_id_top;\n")
lines.append(f"""architecture rtl of pin_id_top is

    constant pins           : natural := {len(driven)};
    constant clocks_per_us  : natural := 125;

    type count_array is array (0 to pins - 1) of natural range 0 to pins;
    signal counts  : count_array := (others => 0);
    signal outputs : std_logic_vector(0 to pins - 1) := (others => '0');
    signal prescaler : natural range 0 to clocks_per_us - 1 := 0;
    signal tick      : boolean := false;

    -- back to the golden image after fallback_seconds, remote_update.vhd's sequence: image 0
    -- selected, cfg_ENA 0.5 us later, cfg_CONFIG 2 us after that (main_clock clocks)
    constant fallback_us : natural := {fallback_seconds} * 1_000_000;
    signal us_count    : natural range 0 to fallback_us := 0;
    signal step_count  : natural range 0 to 320 := 0;
    signal reload      : boolean := false;

begin

    cfg_CBSEL  <= "00";
    cfg_ENA    <= '1' when reload and step_count >= 64 else '0';
    cfg_CONFIG <= '1' when reload and step_count >= 320 else '0';

    hbc_cs_n  <= '{hyperram_hold["hbc_cs_n"]}';
    hbc_rst_n <= '{hyperram_hold["hbc_rst_n"]}';
    hbc_ck_p  <= '{hyperram_hold["hbc_ck_p"]}';

    process(main_clock)
    begin
        if rising_edge(main_clock) then
            tick <= false;
            if prescaler = clocks_per_us - 1 then
                prescaler <= 0;
                tick <= pll_locked = '1';
            else
                prescaler <= prescaler + 1;
            end if;

            if tick and us_count < fallback_us then
                us_count <= us_count + 1;
            end if;
            if us_count = fallback_us then
                reload <= true;
            end if;
            if reload and step_count < 320 then
                step_count <= step_count + 1;
            end if;

            if tick then
                for i in 0 to pins - 1 loop
                    if counts(i) = i then
                        counts(i)  <= 0;
                        outputs(i) <= not outputs(i);
                    else
                        counts(i) <= counts(i) + 1;
                    end if;
                end loop;
            end if;
        end if;
    end process;
""")
for i, pad in enumerate(driven):
    lines.append(f"    {port(pad)} <= outputs({i});")
lines.append("\nend architecture rtl;")
with open(os.path.join(here, "pin_id_top.vhd"), "w") as f:
    f.write("\n".join(lines) + "\n")

with open(os.path.join(here, "pin_map.csv"), "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["index", "period_us", "pad", "ball", "psu_name", "drive"])
    for i, pad in enumerate(driven):
        w.writerow([i, 2 * (i + 1), pad, pads[pad], known_outputs.get(pad, ""),
                    drive(pad)])

print(f"{len(driven)} pins driven ({len(known_outputs)} known outputs), "
      f"{len(pads) - len(driven) - len(hyperram_hold)} left alone")
