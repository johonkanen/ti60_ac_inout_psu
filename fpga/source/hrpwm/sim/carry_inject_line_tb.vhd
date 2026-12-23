LIBRARY ieee  ;
    USE ieee.NUMERIC_STD.all  ;
    USE ieee.std_logic_1164.all  ;

library vunit_lib;
context vunit_lib.vunit_context;

-- carry_inject_line with the simulation EFX_ADD (20 ps a carry), driven as hrpwm_pkg's
-- line_levels has it (lead 4 clocks, hold from clock 2 on): from the fast clock edges that
-- launch them, the pulse's rise leaves by the rise's tap and its fall by the fall's, for every
-- tap against a near and a far one, and the output changes twice a pulse, no more.
entity carry_inject_line_tb is
  generic (runner_cfg : string);
end;

architecture vunit_simulation of carry_inject_line_tb is

    constant taps : natural := 96;
    constant t_fast : time := 1.25 ns;
    signal clock, fast_clock : std_logic := '0';
    signal load : std_logic := '0';
    signal rise_tap, fall_tap : natural range 0 to taps - 1 := 0;
    signal lead, hold, edge_out : std_logic := '0';
    signal changes : natural := 0;
    signal rose, fell : time := 0 ns;

begin

    clock      <= not clock after 4 ns;
    fast_clock <= not fast_clock after t_fast / 2;

    watch : process(edge_out)
    begin
        if edge_out'event then
            changes <= changes + 1;
            if edge_out = '1' then rose <= now; else fell <= now; end if;
        end if;
    end process;

    dut : entity work.carry_inject_line
    generic map(g_taps => taps, g_groups => 8)
    port map(clock, fast_clock, load, rise_tap, fall_tap, lead, hold, edge_out);

    main : process
        variable before : natural;
        variable t_rise, t_fall : time;
        procedure pulse(r, f : natural) is
        begin
            wait until rising_edge(clock);
            rise_tap <= r;
            fall_tap <= f;
            load <= '1';
            wait until rising_edge(clock);
            load <= '0';
            wait for 16 ns;
            before := changes;
            wait until rising_edge(fast_clock);
            t_rise := now;
            lead <= '1';
            for i in 1 to 2 loop wait until rising_edge(fast_clock); end loop;
            hold <= '1';
            for i in 1 to 2 loop wait until rising_edge(fast_clock); end loop;
            lead <= '0';
            for i in 1 to 2 loop wait until rising_edge(fast_clock); end loop;    -- the shortest pulse
            t_fall := now;
            hold <= '0';
            wait for 10 ns;
            check_equal(changes, before + 2, "one pulse, taps " & integer'image(r) & ", " & integer'image(f));
            -- two clocks (the copies, the launch), then a carry a tap, and the launching cell's own
            check_equal(rose - t_rise, 2 * t_fast + (r + 1) * 20 ps, "rise, tap " & integer'image(r));
            check_equal(fell - t_fall, 2 * t_fast + (f + 1) * 20 ps, "fall, tap " & integer'image(f));
        end procedure;
    begin
        test_runner_setup(runner, runner_cfg);
        while test_suite loop
            if run("each_edge_leaves_by_its_own_tap") then
                wait for 100 ns;
                for t in 0 to taps - 1 loop
                    pulse(t, 0);
                    pulse(t, taps - 1);
                    pulse(0, t);
                    pulse(taps - 1, t);
                    pulse(t, t);
                end loop;
            end if;
        end loop;
        test_runner_cleanup(runner);
    end process;

    test_runner_watchdog(runner, 1 ms);

end architecture vunit_simulation;
