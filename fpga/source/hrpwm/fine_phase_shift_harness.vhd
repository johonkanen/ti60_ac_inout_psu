library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

    use work.fpga_interconnect_pkg.all;
    use work.fine_edge_pkg.all;

-- A phase shift modulator with four fine_edge_outputs on the four scope probes, set from the
-- register bus (docs/hrpwm_plan.md): outputs 1 .. 4 primary high, primary low, secondary high,
-- secondary low on CH1 .. CH4. The modulator runs on pwm_clock, the outputs' lines on fast_clock,
-- six times it from the same PLL; the bus clock is another PLL's, the settings cross as a
-- whole by a request and its acknowledge and count from the next period but one.
--
-- register map, offsets from g_base_address (times in 1/2048 pwm clock, 3.90625 ps)
--   0  RW period in pwm clocks, 64 .. 8191 (626: 5.008 us); from 10 with the manual pattern
--   1  RW phase, signed, > 0 the primary leads; limited to a quarter period less the dead time
--         and 8 clocks
--   2  RW dead time (100 ns: 25600)
--   3  RW bit 0 run (1): 0 all four outputs low; bit 1 the manual pattern (registers 16 .. 23)
--         in place of the modulation; bits 4 .. 7 outputs 1 .. 4: every edge by register 4's tap
--   4  RW the manual tap
--   8  R  build: 0x4850 ("HP") << 16
--   9  R  periods since power-up
--   10 R  the fast clock in kHz
--   11 R  the scheme: 2, phase shift with four carry delay lines
--   12 R  settings applied
--   15 R  the lines' taps
--   16 .. 23 RW the manual pattern: output 1's rise and fall, output 2's, ...
--   24 .. 31 RW trims, 0 .. 2047: output 1's rises and falls delayed by, output 2's, ... (write them
--         while bit 0 of register 3 is 0: they go to the outputs as they are)
--   32 RW the table word to write next: output (0 .. 3) x 1024 + 512 for the falls
--         + fast clock (0 .. 5) x 64 + word (0 .. 63)
--   33 W  four taps into it, a byte each; the word moves on
--   34 R  the sum of the taps written since register 32 was
--   36 RW the lines' delays measured inside (fine_edge_meter): writing the number of samples starts
--   37 RW bit 0: against register 39's reference in place of each line's marker
--   38 R  bit 0 measuring
--   39 RW the reference: the pwm clocks of the period it goes high at and low at (bits 28..16)
--   40 .. 47 R samples between the marker's and the line's rise, output 1; the same for the fall;
--         output 2's, ... Of the period, the part of all samples is the delay.
entity fine_phase_shift_harness is
    generic(
        g_base_address : natural := 1400;
        g_fast_khz     : natural := 750_000;
        g_taps         : positive := 96;
        g_taps_per_clock_256 : positive := 15770
    );
    port(
        clock      : in std_logic;
        pwm_clock  : in std_logic;
        fast_clock : in std_logic;
        sample_clock : in std_logic;                     -- the meter's, in no relation to pwm_clock
        bus_in     : in fpga_interconnect_record;
        bus_out    : out fpga_interconnect_record;
        outputs    : out std_logic_vector(1 to 4)
    );
end entity fine_phase_shift_harness;

architecture rtl of fine_phase_shift_harness is

    subtype reg is std_logic_vector(31 downto 0);
    function to_slv(n : integer) return reg is
    begin
        return std_logic_vector(to_signed(n, 32));
    end function;

    signal period_r   : reg := to_slv(626);
    signal phase_r    : reg := to_slv(0);
    signal deadtime_r : reg := to_slv(25600);
    signal mode_r     : reg := to_slv(1);
    signal tap_r      : reg := to_slv(0);
    -- the default pattern: each output's edges 1/8 period or so from the others'
    type reg_array is array (0 to 7) of reg;
    signal pattern_r  : reg_array := (to_slv(60 * 2048), to_slv(373 * 2048), to_slv(100 * 2048), to_slv(413 * 2048),
                                      to_slv(140 * 2048), to_slv(453 * 2048), to_slv(180 * 2048), to_slv(493 * 2048));

    signal trim_r : reg_array := (others => (others => '0'));

    type settings_record is record
        period   : unsigned(12 downto 0);
        phase    : signed(23 downto 0);
        deadtime : unsigned(17 downto 0);
        run      : std_logic;
        pattern  : std_logic;
        manual   : std_logic_vector(0 to 3);
        tap      : natural range 0 to g_taps - 1;
        pulses   : fine_pulse_array(0 to 3);
    end record;
    constant off : settings_record := (to_unsigned(626, 13), (others => '0'), to_unsigned(25600, 18), '0', '0', "0000", 0,
                                       (others => ((others => '0'), (others => '0'))));
    signal staged, used : settings_record := off;

    signal settle  : natural range 0 to 3 := 3;
    signal pending : boolean := true;
    signal staged_now : boolean := false;
    signal request, request_meta, request_sync : std_logic := '0';
    signal ack, ack_meta, ack_sync, ack_seen   : std_logic := '0';
    signal toggle, toggle_meta, toggle_sync, toggle_seen : std_logic := '0';
    signal applied, periods : unsigned(31 downto 0) := (others => '0');

    signal table_word  : unsigned(11 downto 0) := (others => '0');
    signal write_word  : unsigned(11 downto 0) := (others => '0');
    signal table_sum   : unsigned(31 downto 0) := (others => '0');
    signal table_data  : reg := (others => '0');
    signal table_write : std_logic_vector(0 to 3) := "0000";

    signal period_start : std_logic;
    signal edges : fine_edge_array(0 to 3);
    signal enable : std_logic := '0';

    signal samples_r   : reg := (others => '0');
    signal meter_r     : reg := (others => '0');
    signal reference_r : reg := to_slv(5 * 65536);
    signal meter_start_next : std_logic := '0';
    signal meter_start, meter_done, meter_done_1, meter_done_2 : std_logic := '0';
    signal line_ends, markers : std_logic_vector(0 to 3);
    signal late_rises, late_falls : std_logic_vector(127 downto 0);
    signal ref_count : unsigned(12 downto 0) := (others => '0');
    signal reference : std_logic := '0';

begin

    process(clock)
        variable written : boolean;
        variable taps : reg;
    begin
        if rising_edge(clock) then
            init_bus(bus_out);
            connect_data_to_address(bus_in, bus_out, g_base_address + 0, period_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 1, phase_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 2, deadtime_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 3, mode_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 4, tap_r);
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 8, reg'(x"48500000"));
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 9, std_logic_vector(periods));
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 10, to_slv(g_fast_khz));
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 11, to_slv(2));
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 12, std_logic_vector(applied));
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 15, to_slv(g_taps));
            for i in 0 to 7 loop
                connect_data_to_address(bus_in, bus_out, g_base_address + 16 + i, pattern_r(i));
                connect_data_to_address(bus_in, bus_out, g_base_address + 24 + i, trim_r(i));
                trim_r(i)(31 downto fine_bits) <= (others => '0');
            end loop;
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 32, to_slv(to_integer(table_word)));
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 34, std_logic_vector(table_sum));

            connect_data_to_address(bus_in, bus_out, g_base_address + 36, samples_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 37, meter_r);
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 38,
                (31 downto 1 => '0') & (meter_start xor meter_done_2));
            connect_data_to_address(bus_in, bus_out, g_base_address + 39, reference_r);
            for i in 0 to 3 loop
                connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 40 + 2 * i, late_rises(32 * i + 31 downto 32 * i));
                connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 41 + 2 * i, late_falls(32 * i + 31 downto 32 * i));
            end loop;
            meter_done_1 <= meter_done;
            meter_done_2 <= meter_done_1;
            meter_start_next <= '0';
            if write_to_address_is_requested(bus_in, g_base_address + 36) and meter_start = meter_done_2 then
                meter_start_next <= '1';                 -- after samples_r has the number
            end if;
            if meter_start_next = '1' then
                meter_start <= not meter_start;
            end if;

            table_write <= "0000";
            if write_to_address_is_requested(bus_in, g_base_address + 32) then
                table_word <= unsigned(get_slv_data(bus_in)(11 downto 0));
                table_sum  <= (others => '0');
            end if;
            if write_to_address_is_requested(bus_in, g_base_address + 33) then
                taps := get_slv_data(bus_in)(31 downto 0);
                table_data <= taps;
                write_word <= table_word;
                for i in 0 to 3 loop
                    if table_word(11 downto 10) = i then table_write(i) <= '1'; end if;
                end loop;
                table_word <= table_word + 1;
                table_sum  <= table_sum + unsigned(taps(7 downto 0)) + unsigned(taps(15 downto 8))
                              + unsigned(taps(23 downto 16)) + unsigned(taps(31 downto 24));
            end if;

            written := false;
            for r in 0 to 23 loop
                if (r <= 4 or r >= 16) and write_to_address_is_requested(bus_in, g_base_address + r) then
                    written := true;
                end if;
            end loop;
            staged_now <= false;
            if written then
                settle  <= 3;
                pending <= true;
            elsif settle > 0 then
                settle <= settle - 1;
            elsif pending and request = ack_sync and not staged_now then
                staged.period <= unsigned(period_r(12 downto 0));
                if unsigned(period_r) < 64 and mode_r(1) = '0' then
                    staged.period <= to_unsigned(64, 13);
                elsif unsigned(period_r) < 10 then
                    staged.period <= to_unsigned(10, 13);
                elsif unsigned(period_r) > 8191 then
                    staged.period <= to_unsigned(8191, 13);
                end if;
                staged.phase    <= signed(phase_r(23 downto 0));
                staged.deadtime <= unsigned(deadtime_r(17 downto 0));
                staged.run      <= mode_r(0);
                staged.pattern  <= mode_r(1);
                for i in 0 to 3 loop
                    staged.manual(i) <= mode_r(4 + i);
                    staged.pulses(i) <= (rise => unsigned(pattern_r(2 * i)(23 downto 0)),
                                         fall => unsigned(pattern_r(2 * i + 1)(23 downto 0)));
                end loop;
                staged.tap <= g_taps - 1;
                if unsigned(tap_r) < g_taps then
                    staged.tap <= to_integer(unsigned(tap_r(6 downto 0)));
                end if;
                pending    <= false;
                staged_now <= true;
            end if;
            -- the request a clock after staged, which is then still until the acknowledge
            if staged_now then
                request <= not request;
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

    process(pwm_clock)
    begin
        if rising_edge(pwm_clock) then
            request_meta <= request;
            request_sync <= request_meta;
            -- right after a period's start, or at once while nothing runs
            if request_sync /= ack and (period_start = '1' or used.run = '0') then
                used <= staged;
                ack  <= not ack;
            end if;
            enable <= used.run;
            if period_start = '1' then
                toggle <= not toggle;
            end if;
            -- the meter's reference, some clocks after the pattern it is set in
            if period_start = '1' then
                ref_count <= (others => '0');
            else
                ref_count <= ref_count + 1;
            end if;
            if ref_count = unsigned(reference_r(12 downto 0)) then
                reference <= '1';
            elsif ref_count = unsigned(reference_r(28 downto 16)) then
                reference <= '0';
            end if;
        end if;
    end process;

    u_modulator : entity work.fine_phase_shift_modulator
    port map(
        clock         => pwm_clock
        ,run          => used.run
        ,period       => used.period
        ,phase        => used.phase
        ,deadtime     => used.deadtime
        ,manual       => used.pattern
        ,pulses       => used.pulses
        ,period_start => period_start
        ,edges        => edges
    );

    lines : for i in 0 to 3 generate
        u_output : entity work.fine_edge_output
        generic map(g_taps => g_taps, g_taps_per_clock_256 => g_taps_per_clock_256)
        port map(
            pwm_clock    => pwm_clock
            ,fast_clock  => fast_clock
            ,enable      => enable
            ,edge        => edges(i)
            ,rise_trim   => unsigned(trim_r(2 * i)(fine_bits - 1 downto 0))
            ,fall_trim   => unsigned(trim_r(2 * i + 1)(fine_bits - 1 downto 0))
            ,manual      => used.manual(i)
            ,manual_tap  => used.tap
            ,table_clock => clock
            ,table_write => table_write(i)
            ,table_word  => write_word(9 downto 0)
            ,table_data  => table_data
            ,output      => outputs(i + 1)
            ,line_end    => line_ends(i)
            ,marker      => markers(i)
        );
    end generate;

    u_meter : entity work.fine_edge_meter
    generic map(g_lines => 4)
    port map(
        sample_clock   => sample_clock
        ,line_ends     => line_ends
        ,markers       => markers
        ,reference     => reference
        ,use_reference => meter_r(0)
        ,samples       => unsigned(samples_r)
        ,start         => meter_start
        ,done          => meter_done
        ,late_rises    => late_rises
        ,late_falls    => late_falls
    );

end architecture rtl;
