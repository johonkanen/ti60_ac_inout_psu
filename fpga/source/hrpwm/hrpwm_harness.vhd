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
--   b        the PWM of scheme C: each edge at a whole fast clock, delayed by a tap of the carry
--            delay line (carry_inject_line), with no output register (CH4). Modes 1 and 2, the
--            PWM: symmetric around its center, center and duty in 1/256 of a fast clock. The
--            fraction of each edge becomes a tap in mode 1 through the taps per clock (register
--            18), in mode 2 through a table with a tap for each of the 256 fractions, one for the
--            rise and one for the fall (registers 20 .. 22), which the software makes from the
--            taps' measured delays. Mode 0, to measure the line: b's rise and fall (registers 5, 6,
--            whole clocks: the half is dropped), both delayed by register 13's tap. The pulse
--            is kept between fast clock 64 and period - 8; under 6 fast clocks there is none.
--            b_hi / b_lo, b through DDIO bits as a, are for the testbench.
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
--   16 RW b's center, 1/256 fast clock   (3/4 of the period)
--   17 RW b's duty, 1/256 fast clock     (1/10 of the period)
--   18 RW the line's taps in a fast clock, times 256 (for 21.7 ps a tap)
--   19 RW b's mode: 0 manual (registers 5, 6, 13), 1 PWM by the taps per clock, 2 PWM by the table
--   20 RW the table's word to write next: 0 .. 63 the rise's, 64 .. 127 the fall's
--   21 W  four taps into that word, fractions 4 w .. 4 w + 3 in bytes 0 .. 3; the word moves on
--   22 R  the sum of the taps written since register 20 was (to check a load)
--         (at power-up the table holds the taps register 18's default gives; a table takes
--         effect with the next settings, so load it, then write the mode)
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

    function wide(v : std_logic_vector) return natural is
    begin
        return to_integer(unsigned(v(21 downto 0)));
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
    signal center_r   : std_logic_vector(31 downto 0) := to_slv(192 * g_default_period);
    signal duty_r     : std_logic_vector(31 downto 0) := to_slv(256 * g_default_period / 10);
    signal per_clock_r : std_logic_vector(31 downto 0) := to_slv(1_000_000_000 / g_fast_khz * 25600 / 2170);
    signal mode_r     : std_logic_vector(31 downto 0) := to_slv(0);

    -- b's edges worked out in steps, a clock each: in 1/256 fast clock, kept in the pulse's
    -- range, the fraction times the taps per clock, the whole clock and the tap
    -- the table: 64 words of four taps for each edge
    type tap_table is array (0 to 63) of std_logic_vector(31 downto 0);
    function default_table return tap_table is
        constant per_clock : natural := 1_000_000_000 / g_fast_khz * 25600 / 2170;
        variable table : tap_table;
        variable tap   : natural;
    begin
        for w in 0 to 63 loop
            for b in 0 to 3 loop
                tap := ((4 * w + b) * per_clock + 2**15) / 2**16;
                if tap > g_taps - 1 then tap := g_taps - 1; end if;
                table(w)(8 * b + 7 downto 8 * b) := std_logic_vector(to_unsigned(tap, 8));
            end loop;
        end loop;
        return table;
    end function;
    signal rise_table, fall_table : tap_table := default_table;
    signal rise_word, fall_word   : std_logic_vector(31 downto 0) := (others => '0');
    signal rise_byte, fall_byte   : natural range 0 to 3 := 0;
    signal table_word : unsigned(6 downto 0) := (others => '0');
    signal table_sum  : unsigned(31 downto 0) := (others => '0');

    subtype position is natural range 0 to 2**22 - 1;
    signal rise_256, fall_256, rise_kept, fall_kept : position := 0;
    signal rise_product, fall_product : natural range 0 to 2**24 - 1 := 0;
    signal rise_clock, fall_clock, rise_k, fall_k : natural range 0 to 2**14 - 1 := 0;
    subtype line_tap is natural range 0 to g_taps - 1;
    signal rise_tap, fall_tap, staged_rise_tap, staged_fall_tap : line_tap := 0;
    signal load_taps : std_logic := '0';
    signal line_rise_tap, line_fall_tap : line_tap := 0;
    signal lead, hold, lead_on, hold_on : std_logic;

    function to_tap(product : natural) return line_tap is
        constant tap : natural := (product + 2**15) / 2**16;
    begin
        if tap > g_taps - 1 then
            return g_taps - 1;
        end if;
        return tap;
    end function;

    function table_tap(word : std_logic_vector; byte : natural) return line_tap is
        variable tap : natural range 0 to 255 := 0;
    begin
        for b in 0 to 3 loop    -- slices of fixed bounds: Efinity takes no other
            if byte = b then
                tap := to_integer(unsigned(word(8 * b + 7 downto 8 * b)));
            end if;
        end loop;
        if tap > g_taps - 1 then
            return g_taps - 1;
        end if;
        return tap;
    end function;

    constant build_word : std_logic_vector(31 downto 0) :=
        x"4850" & std_logic_vector(to_unsigned(g_outdelay_a, 8)) & std_logic_vector(to_unsigned(g_outdelay_b, 8));

    signal settings : hrpwm_settings := defaults;
    signal computed : hrpwm_edges := hrpwm_default_edges(g_default_period);
    signal staging  : hrpwm_edges := hrpwm_default_edges(g_default_period);
    -- a write starts settle: the edges are worked out a clock after the registers and staged
    -- once settle has run out with no other write, so a burst of writes crosses as one
    signal settle   : natural range 0 to 7 := 7;
    signal pending  : boolean := true;       -- the defaults cross once at power-up
    signal staged   : boolean := false;
    signal request  : std_logic := '0';
    signal ack, ack_meta, ack_sync, ack_seen : std_logic := '0';
    signal toggle, toggle_meta, toggle_sync, toggle_seen : std_logic := '0';
    signal periods  : unsigned(31 downto 0) := (others => '0');
    signal applied  : unsigned(31 downto 0) := (others => '0');

begin

    process(clock)
        variable written : boolean;
        variable period, first, last : position;
        variable center, duty        : position;
        variable levels  : hrpwm_line_levels;
        variable crossed : hrpwm_edges;
        variable word    : std_logic_vector(31 downto 0);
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
            connect_data_to_address(bus_in, bus_out, g_base_address + 16, center_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 17, duty_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 18, per_clock_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 19, mode_r);
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 20, to_slv(to_integer(table_word)));
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 22, std_logic_vector(table_sum));
            if write_to_address_is_requested(bus_in, g_base_address + 20) then
                table_word <= unsigned(get_slv_data(bus_in)(6 downto 0));
                table_sum  <= (others => '0');
            end if;
            if write_to_address_is_requested(bus_in, g_base_address + 21) then
                word := get_slv_data(bus_in)(31 downto 0);
                if table_word(6) = '0' then
                    rise_table(to_integer(table_word(5 downto 0))) <= word;
                else
                    fall_table(to_integer(table_word(5 downto 0))) <= word;
                end if;
                table_word <= table_word + 1;
                table_sum  <= table_sum + unsigned(word(7 downto 0)) + unsigned(word(15 downto 8))
                              + unsigned(word(23 downto 16)) + unsigned(word(31 downto 24));
            end if;

            written := false;
            for r in 0 to 19 loop
                if (r <= 7 or r = 13 or r >= 16) and write_to_address_is_requested(bus_in, g_base_address + r) then
                    written := true;
                end if;
            end loop;

            settings <= (period => value(period_r), ref_rise => value(ref_rise_r),
                         ref_fall => value(ref_fall_r), a_center => value(a_center_r),
                         a_duty => value(a_duty_r), b_rise => value(b_rise_r),
                         b_fall => value(b_fall_r), trigger => value(trigger_r));
            computed <= hrpwm_edges_of(settings);

            -- b, 1: its edges in 1/256 fast clock, the duty symmetric around the center (an edge
            -- before the period's start is at 0; the range below moves it anyway)
            if mode_r(1 downto 0) /= "00" then
                center := wide(center_r);
                duty   := wide(duty_r);
                if center >= duty / 2 then
                    rise_256 <= center - duty / 2;
                else
                    rise_256 <= 0;
                end if;
                if center + (duty + 1) / 2 <= position'high then
                    fall_256 <= center + (duty + 1) / 2;
                else
                    fall_256 <= position'high;
                end if;
            else
                rise_256 <= value(b_rise_r) / 2 * 256;
                fall_256 <= value(b_fall_r) / 2 * 256;
            end if;
            -- 2: kept in the range a pulse may have
            period := to_integer(computed.period_less_4) + 4;
            first  := line_first_clock * 256;
            last   := 0;
            if period > line_last_clocks then
                last := (period - line_last_clocks) * 256;
            end if;
            rise_kept <= rise_256;
            if rise_256 < first then
                rise_kept <= first;
            end if;
            fall_kept <= fall_256;
            if fall_256 > last then
                fall_kept <= last;
            end if;
            -- 3: the whole clocks and the fractions' taps
            rise_clock   <= rise_kept / 256;
            fall_clock   <= fall_kept / 256;
            rise_product <= (rise_kept mod 256) * to_integer(unsigned(per_clock_r(14 downto 0)));
            fall_product <= (fall_kept mod 256) * to_integer(unsigned(per_clock_r(14 downto 0)));
            rise_word <= rise_table(rise_kept / 4 mod 64);
            fall_word <= fall_table(fall_kept / 4 mod 64);
            rise_byte <= rise_kept mod 4;
            fall_byte <= fall_kept mod 4;
            -- 4
            rise_k <= rise_clock;
            fall_k <= fall_clock;
            if mode_r(1) = '1' then
                rise_tap <= table_tap(rise_word, rise_byte);
                fall_tap <= table_tap(fall_word, fall_byte);
            elsif mode_r(0) = '1' then
                rise_tap <= to_tap(rise_product);
                fall_tap <= to_tap(fall_product);
            elsif to_integer(unsigned(tap_r(15 downto 0))) < g_taps then
                rise_tap <= to_integer(unsigned(tap_r(6 downto 0)));
                fall_tap <= to_integer(unsigned(tap_r(6 downto 0)));
            else
                rise_tap <= g_taps - 1;
                fall_tap <= g_taps - 1;
            end if;

            if written then
                settle  <= 7;
                pending <= true;
            elsif settle > 0 then
                settle <= settle - 1;
            elsif pending and request = ack_sync and not staged then
                levels  := line_levels(rise_k, fall_k);
                crossed := computed;
                crossed.lead := levels.lead;
                crossed.hold := levels.hold;
                staging <= crossed;
                staged_rise_tap <= rise_tap;
                staged_fall_tap <= fall_tap;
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
            -- taken at a period start, a few bus clocks ago: b's line is low until fast clock 64, so
            -- its taps change now
            load_taps <= '0';
            if ack_sync /= ack_seen then
                applied   <= applied + 1;
                load_taps <= '1';
                line_rise_tap <= staged_rise_tap;
                line_fall_tap <= staged_fall_tap;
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
        ,b_hi          => b_hi
        ,b_lo          => b_lo
        ,lead          => lead
        ,hold          => hold
    );

    -- scheme C on b's pin
    lead_on <= lead and line_on_r(0);
    hold_on <= hold and line_on_r(0);
    u_line : entity work.carry_inject_line
    generic map(g_taps => g_taps)
    port map(
        clock       => clock
        ,fast_clock => fast_clock
        ,load       => load_taps
        ,rise_tap   => line_rise_tap
        ,fall_tap   => line_fall_tap
        ,lead       => lead_on
        ,hold       => hold_on
        ,edge_out   => b_delayed
    );

end architecture rtl;
