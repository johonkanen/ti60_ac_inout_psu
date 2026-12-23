LIBRARY ieee  ;
    USE ieee.NUMERIC_STD.all  ;
    USE ieee.std_logic_1164.all  ;

library vunit_lib;
context vunit_lib.vunit_context;

    use work.fpga_interconnect_pkg.all;

-- fine_phase_shift_harness, from the bus to the four pins (20 ps a carry): the legs' pulses where
-- period, phase and dead time put them; while the phase jumps from period to period no output
-- skips or repeats a pulse and a leg's two switches are never on together, nor closer than
-- the dead time; the phase's limit; stop and start; the manual pattern; tables one by one.
entity fine_phase_shift_harness_tb is
  generic (runner_cfg : string);
end;

architecture vunit_simulation of fine_phase_shift_harness_tb is

    constant base   : natural := 1400;
    constant t_fast : time := 1334 ps;
    constant t_pwm  : time := 6 * t_fast;
    constant period : natural := 160;                    -- pwm clocks
    signal clock, fast_clock : std_logic := '0';
    signal pwm_clock : std_logic := '1';
    signal sample_clock : std_logic := '0';
    signal bus_in, bus_out : fpga_interconnect_record := init_fpga_interconnect;
    signal bus_read_data : std_logic_vector(31 downto 0);
    signal bus_read_done : boolean := false;
    signal outputs : std_logic_vector(1 to 4);

    type time_array is array (1 to 4) of time;
    type count_array is array (1 to 4) of natural;
    signal rose, fell, high, cycle : time_array := (others => 0 ns);
    signal rises : count_array := (others => 0);
    -- a leg's switches: the shortest time from one's turn off to the other's turn on
    type leg_time is array (0 to 1) of time;
    signal closest  : leg_time := (others => 1 ms);
    signal together : natural := 0;
    signal restart  : boolean := false;
    -- the shortest and longest time between rises, all outputs
    signal shortest, longest : time := 0 ns;

begin

    clock      <= not clock after 4 ns;
    fast_clock <= not fast_clock after t_fast / 2;
    pwm_clock  <= not pwm_clock after t_pwm / 2;
    sample_clock <= not sample_clock after 6577 ps;       -- walks over the pattern in small steps

    dut : entity work.fine_phase_shift_harness
    generic map(g_base_address => base, g_taps_per_clock_256 => 17075)
    port map(clock, pwm_clock, fast_clock, sample_clock, bus_in, bus_out, outputs);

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

    watch : process(outputs, restart)
        variable last_rise, last_fall : time_array := (others => 0 ns);
        variable seen : boolean_vector(1 to 4) := (others => false);
        variable other : natural;
    begin
        if restart'event and restart then
            closest  <= (others => 1 ms);
            shortest <= 1 ms;
            longest  <= 0 ns;
            seen     := (others => false);
        end if;
        for i in 1 to 4 loop
            if outputs(i)'event and outputs(i) = '0' then
                fell(i) <= now;
                high(i) <= now - last_rise(i);
                last_fall(i) := now;
            end if;
        end loop;
        for i in 1 to 4 loop
            if outputs(i)'event and outputs(i) = '1' then
                if i mod 2 = 1 then other := i + 1; else other := i - 1; end if;
                if outputs(other) = '1' then
                    together <= together + 1;
                end if;
                if now - last_fall(other) < closest((i - 1) / 2) then
                    closest((i - 1) / 2) <= now - last_fall(other);
                end if;
                cycle(i) <= now - last_rise(i);
                if seen(i) then
                    if now - last_rise(i) < shortest then shortest <= now - last_rise(i); end if;
                    if now - last_rise(i) > longest then longest <= now - last_rise(i); end if;
                end if;
                seen(i) := true;
                last_rise(i) := now;
                rose(i)  <= now;
                rises(i) <= rises(i) + 1;
            end if;
        end loop;
    end process;

    main : process
        procedure bus_write(address : natural; data : integer) is
        begin
            wait until rising_edge(clock);
            write_data_to_address(bus_in, address, std_logic_vector(to_signed(data, 32)));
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
        -- n / 2048 of a pwm clock (8.004 ns): 3908.2 fs each
        function span(n : integer) return time is
        begin
            return n * 3908 fs + (n / 5) * 1 fs;
        end function;
        procedure near(got, want, tolerance : time; name : string) is
        begin
            check(abs(got - want) <= tolerance, name & ": " & time'image(got) & " for " & time'image(want));
        end procedure;
        procedure settle is
        begin
            wait for 4 * period * t_pwm;
        end procedure;
        constant tolerance : time := 32 ps;               -- two edges, each to 16 ps
        variable value, before : natural;
        variable phase, dead, kept, limit : integer;
        variable late : time;
        type naturals is array (0 to 7) of natural;
        variable first, second : naturals;
        constant samples : positive := 6000;
        -- a measurement; the results in ps of a 10 clock period
        procedure measure(result : out naturals) is
            variable busy, n : natural;
        begin
            bus_write(base + 36, samples);
            busy := 1;
            while busy = 1 loop
                wait for 1 us;
                bus_read(base + 38, busy);
            end loop;
            for i in 0 to 7 loop
                bus_read(base + 40 + i, n);
                result(i) := (n * (10 * t_pwm / 1 ps / 100)) / (samples / 100);
            end loop;
        end procedure;
    begin
        test_runner_setup(runner, runner_cfg);
        bus_write(base + 0, period);
        wait for 1300 * t_pwm;                           -- the power-up period, 626 clocks, first
        while test_suite loop
            if run("phase_and_dead_time") then
                for i in 0 to 40 loop
                    dead  := 5 * 2048 + (i * 773) mod 8192;
                    phase := ((i * 2311) mod 40000) - 20000;
                    bus_write(base + 1, phase);
                    bus_write(base + 2, dead);
                    settle;
                    for o in 1 to 4 loop
                        near(cycle(o), period * t_pwm, tolerance, "period");
                        near(high(o), (period / 2) * t_pwm - span(dead), tolerance, "on time of " & integer'image(o));
                    end loop;
                    -- the secondary's rise from the primary's, into +-half a period
                    late := (rose(3) - rose(1) + period * t_pwm + (period / 2) * t_pwm) mod (period * t_pwm) - (period / 2) * t_pwm;
                    near(late, span(phase), tolerance, "phase " & integer'image(phase));
                    late := (rose(2) - fell(1) + 2 * period * t_pwm) mod (period * t_pwm);
                    near(late, span(dead), tolerance, "dead time, primary");
                    late := (rose(3) - fell(4) + 2 * period * t_pwm) mod (period * t_pwm);
                    near(late, span(dead), tolerance, "dead time, secondary");
                end loop;

            elsif run("a_jumping_phase_skips_nothing") then
                dead  := 6 * 2048 + 777;
                limit := period * 512 - dead - 8 * 2048;
                bus_write(base + 2, dead);
                settle;
                restart <= true;
                for i in 0 to 199 loop
                    -- from limit to limit, at any point of the period
                    bus_write(base + 1, ((i * 104729) mod (2 * limit + 1)) - limit);
                    wait for 977 ns;
                end loop;
                bus_write(base + 1, limit);
                settle;
                bus_write(base + 1, -limit);
                settle;
                check_equal(together, 0, "a leg's switches together");
                check(closest(0) >= span(dead) - tolerance, "closest, primary " & time'image(closest(0)));
                check(closest(1) >= span(dead) - tolerance, "closest, secondary " & time'image(closest(1)));
                -- a period and the change of phase
                check(shortest >= period * t_pwm - span(2 * limit) - tolerance, "shortest cycle " & time'image(shortest));
                check(longest <= period * t_pwm + span(2 * limit) + tolerance, "longest cycle " & time'image(longest));

            elsif run("the_phase_is_limited") then
                dead := 10 * 2048;
                bus_write(base + 2, dead);
                for s in 0 to 1 loop
                    if s = 0 then bus_write(base + 1, 4000000); else bus_write(base + 1, -4000000); end if;
                    settle;
                    kept := (period / 4 - 10 - 8) * 2048;
                    if s = 1 then kept := -kept; end if;
                    late := (rose(3) - rose(1) + period * t_pwm + (period / 2) * t_pwm) mod (period * t_pwm) - (period / 2) * t_pwm;
                    near(late, span(kept), tolerance, "limited phase");
                end loop;

            elsif run("stop_and_start") then
                settle;
                for i in 0 to 20 loop
                    bus_write(base + 3, 0);
                    wait for 2 * period * t_pwm + i * 61 ns;
                    check_equal(outputs, std_logic_vector'("0000"), "stopped");
                    before := rises(1) + rises(2) + rises(3) + rises(4);
                    wait for 2 * period * t_pwm;
                    check_equal(rises(1) + rises(2) + rises(3) + rises(4), before, "quiet while stopped");
                    bus_write(base + 3, 1);
                    wait for 3 * period * t_pwm + i * 37 ns;
                    check(rises(1) + rises(2) + rises(3) + rises(4) >= before + 8, "running again");
                end loop;
                check_equal(together, 0, "a leg's switches together");

            elsif run("the_manual_pattern_and_taps") then
                for o in 0 to 3 loop
                    bus_write(base + 16 + 2 * o, (10 + 11 * o) * 2048 + 100 * o);
                    bus_write(base + 17 + 2 * o, (90 + 13 * o) * 2048 + 300);
                end loop;
                bus_write(base + 3, 3);
                settle;
                for o in 0 to 3 loop
                    near(high(o + 1), span((80 + 2 * o) * 2048 + 300 - 100 * o), tolerance, "pattern, width");
                    near((rose(o + 1) - rose(1) + period * t_pwm) mod (period * t_pwm), span(11 * o * 2048 + 100 * o), tolerance, "pattern, rise");
                end loop;
                -- output 3 alone by the manual tap
                bus_write(base + 4, 77);
                bus_write(base + 3, 3 + 64);
                settle;
                -- its rise and fall in the same fast clock's start: 200 and 300 of 2048 are in clock 0
                check_equal(high(3), 84 * t_pwm, "output 3 by one tap");
                near(high(2), span(82 * 2048 + 200), tolerance, "output 2 still by its table");

            elsif run("trims_move_each_edge") then
                dead := 10 * 2048;
                bus_write(base + 2, dead);
                bus_write(base + 3, 0);
                for i in 0 to 7 loop
                    bus_write(base + 24 + i, 100 + 211 * i);
                end loop;
                bus_write(base + 3, 1);
                settle;
                -- output o's rise 100 + 422 (o - 1) later, its fall 211 more
                for o in 1 to 4 loop
                    near(high(o), (period / 2 - 10) * t_pwm + span(211), tolerance, "on time");
                end loop;
                near((rose(2) - fell(1) + 2 * period * t_pwm) mod (period * t_pwm), span(dead + 211), tolerance, "dead time after output 1");
                near((rose(1) - fell(2) + 2 * period * t_pwm) mod (period * t_pwm), span(dead - 633), tolerance, "dead time after output 2");
                near((rose(3) - rose(1) + period * t_pwm) mod (period * t_pwm), span(844), tolerance, "phase");

            elsif run("the_meter_measures_the_lines") then
                bus_write(base + 0, 10);
                for i in 0 to 3 loop
                    bus_write(base + 16 + 2 * i, 0);
                    bus_write(base + 17 + 2 * i, 5 * 2048);
                end loop;
                bus_write(base + 3, 16#f3#);              -- the pattern, all outputs by the manual tap
                settle;
                near(cycle(1), 10 * t_pwm, 1 ps, "the short period");
                measure(first);
                bus_write(base + 4, 90);
                settle;
                measure(second);
                for i in 0 to 7 loop
                    check(first(i) > 1000 and first(i) < 2000, "tap 0: " & integer'image(first(i)));
                    check(abs(second(i) - first(i) - 90 * 20) <= 60, "90 taps: " & integer'image(second(i) - first(i)));
                end loop;
                -- against the reference: a rise three fast clocks later in its clock
                bus_write(base + 4, 0);
                bus_write(base + 37, 1);
                -- high from before the rises to before the falls: the line's edges are some clocks late
                bus_write(base + 39, 7 + 2 * 65536);
                settle;
                measure(first);
                for i in 0 to 3 loop
                    bus_write(base + 16 + 2 * i, 1024 + 8);
                end loop;
                settle;
                measure(second);
                for i in 0 to 3 loop
                    check(abs(second(2 * i) - first(2 * i) - 3 * 1334) <= 60, "three fast clocks: "
                          & integer'image(first(2 * i)) & " " & integer'image(second(2 * i)));
                    check(abs(second(2 * i + 1) - first(2 * i + 1)) <= 60, "the fall stays: "
                          & integer'image(first(2 * i + 1)) & " " & integer'image(second(2 * i + 1)));
                end loop;

            elsif run("tables_and_registers") then
                -- output 2's falls all to tap 50, the rest as they were
                bus_write(base + 32, 1024 + 512);
                for w in 0 to 511 loop
                    bus_write(base + 33, 16#32323232#);
                end loop;
                bus_read(base + 34, value); check_equal(value, 2048 * 50, "sum");
                bus_read(base + 32, value); check_equal(value, 2048, "the next output's table");
                bus_write(base + 2, 10 * 2048);
                settle;
                near(high(1), (period / 2 - 10) * t_pwm, tolerance, "output 1");
                check_equal(high(2), (period / 2 - 10) * t_pwm + 50 * 20 ps, "output 2, its falls at tap 50");
                bus_read(base + 10, value); check_equal(value, 750_000);
                bus_read(base + 11, value); check_equal(value, 2);
                bus_read(base + 15, value); check_equal(value, 96);
                bus_read(base + 12, before);
                bus_write(base + 1, 5);
                settle;
                bus_read(base + 12, value); check_equal(value, before + 1, "applied once");
                bus_read(base + 9, before);
                wait for 10 * period * t_pwm;
                bus_read(base + 9, value);
                check(value >= before + 9 and value <= before + 11, "periods");
            end if;
        end loop;
        test_runner_cleanup(runner);
    end process;

    test_runner_watchdog(runner, 5 ms);

end architecture vunit_simulation;
