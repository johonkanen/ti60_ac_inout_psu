library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

-- Edges placed finer than a clock (docs/hrpwm_plan.md): what a PWM on the 125 MHz pwm clock gives
-- fine_edge_output. An edge says to go high or low, at a position within the clock it is given
-- in, in 1/2048 of it (3.9 ps). A time in these units is clocks * 2048 + position.
package fine_edge_pkg is

    constant fine_bits : positive := 11;
    constant fine_per_clock : positive := 2 ** fine_bits;

    type fine_edge is record
        valid    : std_logic;
        level    : std_logic;                            -- '1' go high, '0' go low
        position : unsigned(fine_bits - 1 downto 0);
    end record;
    type fine_edge_array is array (natural range <>) of fine_edge;
    constant no_fine_edge : fine_edge := ('0', '0', (others => '0'));

    subtype fine_time is unsigned(23 downto 0);          -- up to 8191 clocks
    type fine_time_array is array (natural range <>) of fine_time;

    -- when each output goes high and low in a period
    type fine_pulse is record
        rise : fine_time;
        fall : fine_time;
    end record;
    type fine_pulse_array is array (natural range <>) of fine_pulse;

    -- fine_edge_output's rule: an output's edges are at least this many clocks apart
    constant fine_edge_spacing : positive := 4;

end package fine_edge_pkg;
