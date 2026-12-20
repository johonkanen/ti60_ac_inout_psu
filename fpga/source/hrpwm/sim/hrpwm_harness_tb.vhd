LIBRARY ieee  ;
    USE ieee.NUMERIC_STD.all  ;
    USE ieee.std_logic_1164.all  ;

library vunit_lib;
context vunit_lib.vunit_context;

    use work.fpga_interconnect_pkg.all;

-- hrpwm_harness: each channel's output, rebuilt half clock by half clock from its DDIO HI and
-- LO bits, is high exactly from its rise to its fall for every pair of codes in a short period
-- (wrapping when rise > fall), settings change only at a period start, the trigger marks the
-- period start, and the build word and period counter read back.
entity hrpwm_harness_tb is
  generic (runner_cfg : string);
end;

architecture vunit_simulation of hrpwm_harness_tb is

    constant base : natural := 1400;

    signal clock : std_logic := '0';
    signal bus_in, bus_out : fpga_interconnect_record := init_fpga_interconnect;
    signal trigger, ref_hi, ref_lo, a_hi, a_lo, b_hi, b_lo : std_logic;

    -- the outputs of the last whole period, by half clock; written by the recorder
    constant max_halves : natural := 64;
    type halves_array is array (0 to max_halves - 1) of std_logic;
    signal ref_wave, a_wave, b_wave : halves_array := (others => '0');
    signal periods_seen : natural := 0;
    -- a trigger rise not at a period's first clock, by the recorder's own count
    signal trigger_misplaced : natural := 0;

    signal period_now : natural := 8;
    signal bus_read_data : std_logic_vector(31 downto 0);
    signal bus_read_done : boolean := false;

begin

    clock <= not clock after 4 ns;    -- 125 MHz

    dut : entity work.hrpwm_harness
    generic map(g_base_address => base, g_outdelay_a => 3, g_outdelay_b => 15)
    port map(clock, bus_in, bus_out, trigger, ref_hi, ref_lo, a_hi, a_lo, b_hi, b_lo);

    -- a register read's answer: a write to address 0 from the harness
    answers : process(clock)
    begin
        if rising_edge(clock) then
            bus_read_done <= false;
            if write_to_address_is_requested(bus_out, 0) then
                bus_read_data <= get_slv_data(bus_out);
                bus_read_done <= true;
            end if;
        end if;
    end process;

    -- the waveforms: a period starts where the trigger rises (the trigger is as many clocks
    -- behind the carrier as the HI/LO bits)
    recorder : process(clock)
        variable building_ref, building_a, building_b : halves_array := (others => '0');
        variable c : natural := 0;
        variable previous_trigger : std_logic := '0';
        variable started : boolean := false;
    begin
        if rising_edge(clock) then
            if trigger = '1' and previous_trigger = '0' then
                if started and c /= period_now then
                    trigger_misplaced <= trigger_misplaced + 1;
                end if;
                if started then
                    ref_wave <= building_ref;
                    a_wave   <= building_a;
                    b_wave   <= building_b;
                    periods_seen <= periods_seen + 1;
                end if;
                started := true;
                c := 0;
                building_ref := (others => '0');
                building_a   := (others => '0');
                building_b   := (others => '0');
            end if;
            previous_trigger := trigger;
            if started and 2 * c + 1 < max_halves then
                building_ref(2 * c) := ref_hi; building_ref(2 * c + 1) := ref_lo;
                building_a(2 * c)   := a_hi;   building_a(2 * c + 1)   := a_lo;
                building_b(2 * c)   := b_hi;   building_b(2 * c + 1)   := b_lo;
            end if;
            c := c + 1;
        end if;
    end process;

    main : process
        procedure bus_write(address : natural; data : natural) is
        begin
            wait until rising_edge(clock);
            write_data_to_address(bus_in, address, std_logic_vector(to_unsigned(data, 32)));
            wait until rising_edge(clock);
            init_bus(bus_in);
        end procedure;

        procedure bus_read(address : natural; data : out natural) is
        begin
            wait until rising_edge(clock);
            request_data_from_address(bus_in, address);
            wait until rising_edge(clock);
            init_bus(bus_in);
            wait until rising_edge(clock) and bus_read_done for 1 us;
            check(bus_read_done, "no response from " & integer'image(address));
            data := to_integer(unsigned(bus_read_data(30 downto 0)));
        end procedure;

        -- n more whole periods recorded
        procedure wait_periods(n : natural) is
            variable start : natural;
        begin
            start := periods_seen;
            while periods_seen < start + n loop
                wait until rising_edge(clock);
            end loop;
        end procedure;

        function expected(h, r, f : natural) return std_logic is
        begin
            if r <= f then
                if h >= r and h < f then return '1'; end if;
            elsif h >= r or h < f then
                return '1';
            end if;
            return '0';
        end function;

        procedure check_wave(name : string; wave : halves_array; period, r, f : natural) is
            variable mismatches : natural := 0;
        begin
            for h in 0 to 2 * period - 1 loop
                if wave(h) /= expected(h, r, f) then
                    mismatches := mismatches + 1;
                end if;
            end loop;
            check_equal(mismatches, 0, name & " rise " & integer'image(r) & " fall " & integer'image(f));
        end procedure;

        variable value, misplaced_before : natural;
    begin
        test_runner_setup(runner, runner_cfg);
        while test_suite loop
            if run("every_rise_and_fall_of_a_short_period") then
                period_now <= 8;
                bus_write(base + 0, 8);
                bus_write(base + 1, 3);   -- ref fixed at 3..11
                bus_write(base + 2, 11);
                bus_write(base + 7, 1);
                wait_periods(2);
                misplaced_before := trigger_misplaced;   -- the period that ran before the new one
                for r in 0 to 15 loop
                    for f in 0 to 15 loop
                        bus_write(base + 3, r);
                        bus_write(base + 4, f);
                        bus_write(base + 5, f);   -- b the other way round
                        bus_write(base + 6, r);
                        wait_periods(2);
                        check_wave("a", a_wave, 8, r, f);
                        check_wave("b", b_wave, 8, f, r);
                        check_wave("ref", ref_wave, 8, 3, 11);
                    end loop;
                end loop;
                check_equal(trigger_misplaced, misplaced_before, "trigger at the period start");

            elsif run("the_defaults_are_a_200_khz_square_wave_on_every_channel") then
                -- the default period, 626 clocks, is longer than the recorder's window:
                -- the registers' defaults, and the trigger's spacing
                bus_read(base + 0, value);  check_equal(value, 626);
                bus_read(base + 1, value);  check_equal(value, 200);
                bus_read(base + 2, value);  check_equal(value, 826);
                bus_read(base + 3, value);  check_equal(value, 200);
                bus_read(base + 4, value);  check_equal(value, 826);
                bus_read(base + 7, value);  check_equal(value, 16);
                period_now <= 626;
                wait_periods(3);
                check_equal(trigger_misplaced, 0, "trigger every 626 clocks");

            elsif run("a_setting_takes_effect_only_at_a_period_start") then
                period_now <= 16;
                bus_write(base + 0, 16);
                bus_write(base + 7, 1);
                bus_write(base + 3, 4);
                bus_write(base + 4, 20);
                wait_periods(2);
                -- a write in the middle of a period: that period still has the old edges
                wait until trigger = '1';
                for i in 1 to 8 loop
                    wait until rising_edge(clock);
                end loop;
                bus_write(base + 3, 10);
                bus_write(base + 4, 12);
                wait_periods(1);
                check_wave("a, the period written in", a_wave, 16, 4, 20);
                wait_periods(1);
                check_wave("a, the next period", a_wave, 16, 10, 12);

            elsif run("build_word_and_period_counter_read_back") then
                bus_read(base + 8, value);
                check_equal(value, 16#4850_030F#, "build word");
                period_now <= 4;
                bus_write(base + 0, 4);
                bus_write(base + 7, 1);
                wait_periods(2);
                misplaced_before := trigger_misplaced;
                bus_read(base + 9, value);
                wait_periods(5);
                bus_read(base + 9, value);
                check(value > 5, "periods counted");
                bus_write(base + 0, 3);   -- too short: the period stays at 4
                wait_periods(3);
                check_equal(trigger_misplaced, misplaced_before, "period kept at 4");
            end if;
        end loop;
        test_runner_cleanup(runner);
    end process;

    test_runner_watchdog(runner, 20 ms);

end architecture vunit_simulation;
