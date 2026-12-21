LIBRARY ieee  ;
    USE ieee.NUMERIC_STD.all  ;
    USE ieee.std_logic_1164.all  ;

library vunit_lib;
context vunit_lib.vunit_context;

    use work.fpga_interconnect_pkg.all;

-- hrpwm_harness, scheme A (fast domain at 500 MHz here, the bus at 125 MHz): each channel's
-- output, rebuilt half clock by half clock from its DDIO HI and LO bits and timed from the
-- trigger's rise, is high exactly from its rise to its fall for every pair of fine steps of a
-- short period; channel a, symmetric, for every center and duty; settings written together
-- cross together; the defaults; the read-only registers.
entity hrpwm_harness_tb is
  generic (runner_cfg : string);
end;

architecture vunit_simulation of hrpwm_harness_tb is

    constant base : natural := 1400;
    constant default_period : natural := 20;

    signal clock, fast_clock : std_logic := '0';
    signal bus_in, bus_out : fpga_interconnect_record := init_fpga_interconnect;
    signal trigger, ref_hi, ref_lo, a_hi, a_lo, b_hi, b_lo, b_delayed : std_logic;

    -- the outputs of the last whole period, by half clock; written by the recorder
    constant max_halves : natural := 64;
    type halves_array is array (0 to max_halves - 1) of std_logic;
    signal ref_wave, a_wave, b_wave : halves_array := (others => '0');
    signal periods_seen : natural := 0;
    signal last_length  : natural := 0;    -- the last period's length in fast clocks

    signal bus_read_data : std_logic_vector(31 downto 0);
    signal bus_read_done : boolean := false;

    -- the high halves of [r, f) in a period, wrapping when r > f
    function expected(h, r, f : natural) return std_logic is
    begin
        if r <= f then
            if h >= r and h < f then return '1'; end if;
        elsif h >= r or h < f then
            return '1';
        end if;
        return '0';
    end function;

begin

    clock      <= not clock after 4 ns;        -- 125 MHz
    fast_clock <= not fast_clock after 1 ns;   -- 500 MHz

    dut : entity work.hrpwm_harness
    generic map(g_base_address => base, g_outdelay_a => 3, g_outdelay_b => 15, g_fast_khz => 500_000,
                g_default_period => default_period)
    port map(clock, fast_clock, bus_in, bus_out, trigger, ref_hi, ref_lo, a_hi, a_lo, b_hi, b_lo, b_delayed);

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

    recorder : process(fast_clock)
        variable building_ref, building_a, building_b : halves_array := (others => '0');
        variable c : natural := 0;
        variable previous_trigger : std_logic := '0';
        variable started : boolean := false;
    begin
        if rising_edge(fast_clock) then
            if trigger = '1' and previous_trigger = '0' then
                if started then
                    ref_wave <= building_ref;
                    a_wave   <= building_a;
                    b_wave   <= building_b;
                    last_length  <= c;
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

        procedure wait_periods(n : natural) is
            variable start : natural;
        begin
            start := periods_seen;
            while periods_seen < start + n loop
                wait until rising_edge(fast_clock);
            end loop;
        end procedure;

        -- settings take a few bus clocks (about 50 ns), the crossing and the next period start,
        -- then a whole period with them
        procedure settle is
        begin
            wait for 200 ns;
            wait_periods(2);
        end procedure;

        function matches(wave : halves_array; period, r, f : natural) return boolean is
        begin
            for h in 0 to 2 * period - 1 loop
                if wave(h) /= expected(h, r, f) then
                    return false;
                end if;
            end loop;
            return true;
        end function;

        procedure check_wave(name : string; wave : halves_array; period, r, f : natural) is
        begin
            check(matches(wave, period, r, f), name & " rise " & integer'image(r) & " fall " & integer'image(f));
        end procedure;

        variable value, r, f, before : natural;
        variable old_a, old_b, new_a, new_b : boolean;
    begin
        test_runner_setup(runner, runner_cfg);
        while test_suite loop
            if run("every_rise_and_fall_of_a_short_period") then
                bus_write(base + 0, 8);
                bus_write(base + 1, 3);
                bus_write(base + 2, 11);
                bus_write(base + 7, 1);
                settle;
                check_equal(last_length, 8, "period");
                for r in 0 to 15 loop
                    for f in 0 to 15 loop
                        bus_write(base + 5, r);
                        bus_write(base + 6, f);
                        settle;
                        check_wave("b", b_wave, 8, r, f);
                        check_wave("ref", ref_wave, 8, 3, 11);
                    end loop;
                end loop;

            elsif run("channel_a_is_symmetric_for_every_center_and_duty") then
                bus_write(base + 0, 8);
                bus_write(base + 7, 1);
                for c in 0 to 15 loop
                    for d in 0 to 15 loop
                        bus_write(base + 3, c);
                        bus_write(base + 4, d);
                        settle;
                        -- rise = c - floor(d / 2), fall = rise + d, both in 0 .. 15
                        r := (c + 16 - d / 2) mod 16;
                        f := (r + d) mod 16;
                        check_wave("a, center " & integer'image(c) & " duty " & integer'image(d),
                                   a_wave, 8, r, f);
                    end loop;
                end loop;

            elsif run("settings_written_together_cross_together") then
                bus_write(base + 0, 16);
                bus_write(base + 7, 1);
                bus_write(base + 3, 8);  bus_write(base + 4, 4);    -- a 6..10
                bus_write(base + 5, 20); bus_write(base + 6, 24);   -- b 20..24
                settle;
                for attempt in 0 to 7 loop
                    -- a burst at a different point of the period each time
                    for i in 0 to 3 * attempt loop
                        wait until rising_edge(clock);
                    end loop;
                    bus_write(base + 3, 16); bus_write(base + 4, 8);    -- a 12..20
                    bus_write(base + 5, 2);  bus_write(base + 6, 4);    -- b 2..4
                    for p in 0 to 4 loop
                        wait_periods(1);
                        old_a := matches(a_wave, 16, 6, 10);   new_a := matches(a_wave, 16, 12, 20);
                        old_b := matches(b_wave, 16, 20, 24);  new_b := matches(b_wave, 16, 2, 4);
                        check((old_a and old_b) or (new_a and new_b),
                              "a period with a and b from different settings");
                    end loop;
                    check(new_a and new_b, "the new settings taken");
                    bus_write(base + 3, 8);  bus_write(base + 4, 4);
                    bus_write(base + 5, 20); bus_write(base + 6, 24);
                    settle;
                end loop;

            elsif run("the_defaults") then
                -- period 20, 40 halves: ref 5..25, a centered at 15 with duty 10: 10..20, b 28..32
                wait_periods(2);
                check_equal(last_length, 20, "period");
                check_wave("ref", ref_wave, 20, 5, 25);
                check_wave("a", a_wave, 20, 10, 20);
                check_wave("b", b_wave, 20, 28, 32);

            elsif run("read_only_registers") then
                bus_read(base + 8, value);  check_equal(value, 16#4850_030F#, "build word");
                bus_read(base + 10, value); check_equal(value, 500_000, "fast clock kHz");
                bus_read(base + 11, value); check_equal(value, 1, "scheme");
                wait_periods(2);
                bus_read(base + 12, before);
                bus_write(base + 3, 9);
                settle;
                bus_read(base + 12, value); check_equal(value, before + 1, "one set of settings applied");
                bus_read(base + 9, before);
                wait_periods(5);
                bus_read(base + 9, value);
                check(value >= before + 4 and value <= before + 6, "periods counted");
            end if;
        end loop;
        test_runner_cleanup(runner);
    end process;

    test_runner_watchdog(runner, 50 ms);

end architecture vunit_simulation;
