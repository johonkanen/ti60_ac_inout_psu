#!/usr/bin/env python3
# The injection line lab's interface (Efinity Interface Designer API): the 50 MHz reference into
# PLL_TR0 for a 125 MHz core clock (as pin_id), and one output. The lab is only compiled and
# analysed (efx_py taps.py), not loaded. Run with Efinity's python (build.sh does).
import os
import sys

sys.path.append(os.environ['EFXPT_HOME'] + "/bin")
from api_service.design import DesignAPI

here = os.path.dirname(os.path.abspath(__file__))
design = DesignAPI(is_verbose=False)
design.create("inject_lab", "Ti60F225", here, overwrite=True)
for bank in ("1A", "1B", "2A", "2B", "3A", "3B", "4A", "4B"):
    design.set_iobank_voltage(bank, "1.8")
for bank in ("BL", "BR", "TL", "TR"):
    design.set_iobank_voltage(bank, "3.3")

design.create_pll_input_clock_gpio("ref_clock")
design.assign_pkg_pin("ref_clock", "C14")
design.create_block("main_pll", "PLL")
design.assign_resource("main_pll", "PLL_TR0", "PLL")
design.set_property("main_pll", {
    "REFCLK_SOURCE": "EXTERNAL", "EXT_CLK": "EXT_CLK0", "REFCLK_FREQ": "50.0",
    "M": "4", "N": "1", "O": "2", "FEEDBACK_MODE": "LOCAL", "FEEDBACK_CLK": "CLK0",
    "CLKOUT0_EN": "1", "CLKOUT0_DIV": "10", "CLKOUT0_PIN": "feedback_clock", "CLKOUT0_CONN_TYPE": "GCLK",
    "CLKOUT1_EN": "1", "CLKOUT1_DIV": "16", "CLKOUT1_PIN": "main_clock",
}, block_type="PLL")

# an input synthesis cannot know: the source of each chain cell's own enable (inject_lab_top.vhd)
design.create_input_gpio("jam")
design.set_property("jam", {"IO_STANDARD": "3.3_V_LVCMOS", "PULL_OPTION": "WEAK_PULLDOWN"})
design.assign_resource("jam", "GPIOR_25")   # bonded (GPIOR_23, _26 are not on the F225); the lab is never loaded

design.create_output_gpio("lab_out")
design.set_property("lab_out", "IO_STANDARD", "3.3_V_LVCMOS")
design.assign_resource("lab_out", "GPIOR_24")
design.save()
