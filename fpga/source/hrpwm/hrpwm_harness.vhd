library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

    use work.fpga_interconnect_pkg.all;
    use work.hrpwm_pkg.all;

-- The high-resolution PWM test harness (docs/hrpwm_plan.md): outputs on the four scope probes
-- whose edges the software places from the register bus, for measuring how finely an edge can
-- be placed. Scheme A: everything that switches runs in a fast clock domain (hrpwm_fast_core)
-- through DDIO output registers, so an edge is placed in fine steps of half a fast clock:
--   trigger  high for the first trigger fast clocks of each period (CH1)
--   ref      the reference edge, unmodulated (CH2)
--   a        the PWM under test: symmetric around its center (hrpwm_pkg) (CH3)
--   b        a second channel; its pin is driven by the carry delay line (scheme C,
--            carry_inject_line): b's edges at whole fast clocks (its HI bit, a level), two fast
--            clocks later, delayed by the tap register 13 picks, with no output register (CH4). b_hi / b_lo stay as
--            outputs for the testbench.
-- The registers are on the bus clock; their edges are worked out here and cross to the fast
-- domain whole, taken there at a period start (applied counts them).
--
-- register map, offsets from g_base_address (fine steps: half fast clocks)
--   0  RW period in fast clocks, 8 .. 8191 (g_default_period)
--   1  RW ref rise, fine steps        (period / 4: 1/8 of the period)
--   2  RW ref fall                    (5/8)
--   3  RW a center                    (3/8)
--   4  RW a duty, fine steps          (a quarter of the period)
--   5  RW b rise                      (7/10)
--   6  RW b fall                      (8/10)
--   7  RW trigger fast clocks         (16)
--   8  R  build: 0x4850 ("HP") << 16 | OUTDELAY of a << 8 | OUTDELAY of b
--   9  R  periods since power-up, the low 32 bits
--   10 R  the fast clock in kHz (g_fast_khz)
--   11 R  the scheme: 1, DDIO at the fast clock
--   12 R  settings applied: counts each set of settings the fast domain took
--   13 RW the delay line's tap, 0 .. g_taps - 1 (0)
--   14 RW the delay line's enable, bit 0 (1): b's pin is low without it
--   15 R  the delay line's taps (g_taps)
entity hrpwm_harness is
    generic(
        g_base_address   : natural := 1400;
        g_outdelay_a     : natural range 0 to 255 := 0;
        g_outdelay_b     : natural range 0 to 255 := 0;
        g_fast_khz       : natural := 125_000;
        g_default_period : natural := 626;
        g_taps           : positive := 96
    );
    port(
        clock      : in std_logic;
        fast_clock : in std_logic;
        bus_in     : in fpga_interconnect_record;
        bus_out    : out fpga_interconnect_record;
        trigger    : out std_logic;
        ref_hi, ref_lo : out std_logic;
        a_hi, a_lo     : out std_logic;
        b_hi, b_lo     : out std_logic;
        b_delayed      : out std_logic
    );
end entity hrpwm_harness;

architecture rtl of hrpwm_harness is

    function to_slv(n : natural) return std_logic_vector is
    begin
        return std_logic_vector(to_unsigned(n, 32));
    end function;

    function value(v : std_logic_vector) return natural is
    begin
        return to_integer(unsigned(v(16 downto 0)));
    end function;

    constant defaults : hrpwm_settings := hrpwm_default_settings(g_default_period);

    signal period_r   : std_logic_vector(31 downto 0) := to_slv(defaults.period);
    signal ref_rise_r : std_logic_vector(31 downto 0) := to_slv(defaults.ref_rise);
    signal ref_fall_r : std_logic_vector(31 downto 0) := to_slv(defaults.ref_fall);
    signal a_center_r : std_logic_vector(31 downto 0) := to_slv(defaults.a_center);
    signal a_duty_r   : std_logic_vector(31 downto 0) := to_slv(defaults.a_duty);
    signal b_rise_r   : std_logic_vector(31 downto 0) := to_slv(defaults.b_rise);
    signal b_fall_r   : std_logic_vector(31 downto 0) := to_slv(defaults.b_fall);
    signal trigger_r  : std_logic_vector(31 downto 0) := to_slv(defaults.trigger);
    signal tap_r      : std_logic_vector(31 downto 0) := to_slv(0);
    signal line_on_r  : std_logic_vector(31 downto 0) := to_slv(1);
    signal tap_select : natural range 0 to g_taps - 1 := 0;
    signal b_level, line_level : std_logic;

    constant build_word : std_logic_vector(31 downto 0) :=
        x"4850" & std_logic_vector(to_unsigned(g_outdelay_a, 8)) & std_logic_vector(to_unsigned(g_outdelay_b, 8));

    signal settings : hrpwm_settings := defaults;
    signal computed : hrpwm_edges := hrpwm_default_edges(g_default_period);
    signal staging  : hrpwm_edges := hrpwm_default_edges(g_default_period);
    -- a write starts settle: the edges are worked out a clock after the registers and staged
    -- once settle has run out with no other write, so a burst of writes crosses as one
    signal settle   : natural range 0 to 3 := 0;
    signal pending  : boolean := false;
    signal staged   : boolean := false;
    signal request  : std_logic := '0';
    signal ack, ack_meta, ack_sync, ack_seen : std_logic := '0';
    signal toggle, toggle_meta, toggle_sync, toggle_seen : std_logic := '0';
    signal periods  : unsigned(31 downto 0) := (others => '0');
    signal applied  : unsigned(31 downto 0) := (others => '0');

begin

    process(clock)
        variable written : boolean;
    begin
        if rising_edge(clock) then
            init_bus(bus_out);
            connect_data_to_address(bus_in, bus_out, g_base_address + 0, period_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 1, ref_rise_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 2, ref_fall_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 3, a_center_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 4, a_duty_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 5, b_rise_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 6, b_fall_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 7, trigger_r);
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 8, build_word);
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 9, std_logic_vector(periods));
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 10, to_slv(g_fast_khz));
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 11, to_slv(1));
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 12, std_logic_vector(applied));
            connect_data_to_address(bus_in, bus_out, g_base_address + 13, tap_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 14, line_on_r);
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 15, to_slv(g_taps));
            if to_integer(unsigned(tap_r(15 downto 0))) < g_taps then
                tap_select <= to_integer(unsigned(tap_r(15 downto 0)));
            else
                tap_select <= g_taps - 1;
            end if;

            written := false;
            for r in 0 to 7 loop
                if write_to_address_is_requested(bus_in, g_base_address + r) then
                    written := true;
                end if;
            end loop;

            settings <= (period => value(period_r), ref_rise => value(ref_rise_r),
                         ref_fall => value(ref_fall_r), a_center => value(a_center_r),
                         a_duty => value(a_duty_r), b_rise => value(b_rise_r),
                         b_fall => value(b_fall_r), trigger => value(trigger_r));
            computed <= hrpwm_edges_of(settings);

            if written then
                settle  <= 3;
                pending <= true;
            elsif settle > 0 then
                settle <= settle - 1;
            elsif pending and request = ack_sync and not staged then
                staging <= computed;
                staged  <= true;
                pending <= false;
            end if;
            -- the request a bus clock after staging: staging has settled before the fast domain
            -- can see the request
            if staged then
                request <= not request;
                staged  <= false;
            end if;

            ack_meta <= ack;
            ack_sync <= ack_meta;
            ack_seen <= ack_sync;
            if ack_sync /= ack_seen then
                applied <= applied + 1;
            end if;
            toggle_meta <= toggle;
            toggle_sync <= toggle_meta;
            toggle_seen <= toggle_sync;
            if toggle_sync /= toggle_seen then
                periods <= periods + 1;
            end if;
        end if;
    end process;

    u_fast : entity work.hrpwm_fast_core
    generic map(g_default => hrpwm_default_edges(g_default_period))
    port map(
        clock          => fast_clock
        ,staging       => staging
        ,request       => request
        ,acknowledge   => ack
        ,period_toggle => toggle
        ,trigger       => trigger
        ,ref_hi        => ref_hi
        ,ref_lo        => ref_lo
        ,a_hi          => a_hi
        ,a_lo          => a_lo
        ,b_hi          => b_level
        ,b_lo          => b_lo
    );
    b_hi <= b_level;

    -- scheme C on b's pin: b's level (whole fast clocks) through the injection delay line
    line_level <= b_level and line_on_r(0);
    u_line : entity work.carry_inject_line
    generic map(g_taps => g_taps)
    port map(
        clock       => clock
        ,fast_clock => fast_clock
        ,tap_select => tap_select
        ,level_in   => line_level
        ,edge_out   => b_delayed
    );

end architecture rtl;
