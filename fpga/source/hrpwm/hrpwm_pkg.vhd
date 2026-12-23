library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

-- The high-resolution PWM harness's settings (docs/hrpwm_plan.md, hrpwm_harness.vhd):
-- hrpwm_settings as the registers hold them, in fine steps (half fast clocks), and hrpwm_edges
-- as the fast domain uses them, each edge split into its clock and its half.
--
-- Channel a is the scheme's PWM: symmetric around its center, rise = center - floor(duty / 2),
-- fall = rise + duty, both wrapped into the period, so an odd duty moves the fall alone and the
-- center stays within half a step. The others are given by their rise and fall.
package hrpwm_pkg is

    constant hrpwm_bits : positive := 13;    -- periods up to 8191 fast clocks
    subtype hrpwm_count is unsigned(hrpwm_bits - 1 downto 0);

    type hrpwm_edge is record
        rise_k : hrpwm_count;
        rise_p : std_logic;
        fall_k : hrpwm_count;
        fall_p : std_logic;
    end record;

    type hrpwm_edges is record
        period_less_4 : hrpwm_count;
        trigger : hrpwm_edge;
        ref     : hrpwm_edge;
        a       : hrpwm_edge;
        b       : hrpwm_edge;
        lead    : hrpwm_edge;    -- the delay line's two levels, see line_levels
        hold    : hrpwm_edge;
    end record;

    type hrpwm_settings is record
        period   : natural;    -- fast clocks, 8 .. 2**hrpwm_bits - 1
        ref_rise : natural;    -- fine steps, 0 .. 2 * period - 1
        ref_fall : natural;
        a_center : natural;
        a_duty   : natural;    -- 0 .. 2 * period - 1
        b_rise   : natural;
        b_fall   : natural;
        trigger  : natural;    -- fast clocks high at the period start
    end record;

    -- the defaults for a period: each channel's edges an eighth of a period or more from the
    -- others' (switching together they move each other's), the reference high from 1/8 to 5/8
    -- (measure.py folds on it), a 25 % centered at 3/8, b from 7/10 to 8/10
    function hrpwm_default_settings(period : natural) return hrpwm_settings;
    -- the edges of settings; out of range values are brought into range (a fine step of 2 * period
    -- or more wraps once, of 4 * period or more is taken as the period's last)
    function hrpwm_edges_of(s : hrpwm_settings) return hrpwm_edges;
    function hrpwm_default_edges(period : natural) return hrpwm_edges;
    -- channel a's rise and fall in fine steps
    function symmetric_rise(period, center, duty : natural) return natural;
    function symmetric_fall(period, center, duty : natural) return natural;

    -- A pulse through the carry delay line (carry_inject_line), from clock rise_k to clock fall_k,
    -- each edge delayed by its own tap: lead launches it at the rise's tap and lets go after
    -- line_lead clocks, hold launches the same level at the fall's tap from line_overlap clocks
    -- on, while lead still holds the line high (the line is up to about 2 ns long: under
    -- line_overlap clocks), and ends it.
    constant line_overlap : positive := 2;
    constant line_lead    : positive := 4;
    type hrpwm_line_levels is record
        lead : hrpwm_edge;
        hold : hrpwm_edge;
    end record;
    -- The taps change on the bus clock after the period start, while the line is low, so the pulse
    -- is kept to line_first_clock .. period - line_last_clocks. A pulse ends line_overlap clocks
    -- after lead at the earliest, or lead's own end, on its way from a long tap, would stretch it:
    -- a pulse under line_lead + line_overlap clocks is left out (low all period).
    constant line_first_clock : positive := 64;
    constant line_last_clocks : positive := 8;
    function line_levels(rise_k, fall_k : natural) return hrpwm_line_levels;

end package hrpwm_pkg;

package body hrpwm_pkg is

    function hrpwm_default_settings(period : natural) return hrpwm_settings is
        constant f : natural := 2 * period;
    begin
        return (period => period, ref_rise => f / 8, ref_fall => 5 * f / 8, a_center => 3 * f / 8,
                a_duty => f / 4, b_rise => 7 * f / 10, b_fall => 8 * f / 10, trigger => 16);
    end function;

    function half(n : natural) return std_logic is
    begin
        if n mod 2 = 1 then return '1'; end if;
        return '0';
    end function;

    function edge(rise, fall : natural) return hrpwm_edge is
    begin
        return (rise_k => to_unsigned(rise / 2, hrpwm_bits), rise_p => half(rise),
                fall_k => to_unsigned(fall / 2, hrpwm_bits), fall_p => half(fall));
    end function;

    -- n into 0 .. f - 1 for n below 2 * f (registers hold what the software wrote; no divider)
    function wrap(n, f : natural) return natural is
    begin
        if n >= 2 * f then return f - 1; end if;
        if n >= f then return n - f; end if;
        return n;
    end function;

    function limit_period(period : natural) return natural is
    begin
        if period < 8 then return 8; end if;
        if period > 2**hrpwm_bits - 1 then return 2**hrpwm_bits - 1; end if;
        return period;
    end function;

    function symmetric_rise(period, center, duty : natural) return natural is
        constant f : natural := 2 * period;
        variable d : natural := duty;
        variable c : natural := wrap(center, f);
    begin
        if d > f - 1 then d := f - 1; end if;
        if c >= d / 2 then
            return c - d / 2;
        end if;
        return c + f - d / 2;
    end function;

    function symmetric_fall(period, center, duty : natural) return natural is
        constant f : natural := 2 * period;
        variable d : natural := duty;
    begin
        if d > f - 1 then d := f - 1; end if;
        return wrap(symmetric_rise(period, center, d) + d, f);
    end function;

    function hrpwm_edges_of(s : hrpwm_settings) return hrpwm_edges is
        constant p : natural := limit_period(s.period);
        constant f : natural := 2 * p;
        variable t : natural := s.trigger;
    begin
        if t > p - 1 then t := p - 1; end if;
        return (period_less_4 => to_unsigned(p - 4, hrpwm_bits),
                trigger => edge(0, 2 * t),
                ref     => edge(wrap(s.ref_rise, f), wrap(s.ref_fall, f)),
                a       => edge(symmetric_rise(p, s.a_center, s.a_duty), symmetric_fall(p, s.a_center, s.a_duty)),
                b       => edge(wrap(s.b_rise, f), wrap(s.b_fall, f)),
                lead    => edge(0, 0), hold => edge(0, 0));    -- low: the harness fills them in
    end function;

    function hrpwm_default_edges(period : natural) return hrpwm_edges is
    begin
        return hrpwm_edges_of(hrpwm_default_settings(period));
    end function;

    function line_levels(rise_k, fall_k : natural) return hrpwm_line_levels is
    begin
        if fall_k < rise_k + line_lead + line_overlap then
            return (lead => edge(0, 0), hold => edge(0, 0));
        end if;
        return (lead => edge(2 * rise_k, 2 * (rise_k + line_lead)),
                hold => edge(2 * (rise_k + line_overlap), 2 * fall_k));
    end function;

end package body hrpwm_pkg;
