LIBRARY ieee  ;
    USE ieee.NUMERIC_STD.all  ;
    USE ieee.std_logic_1164.all  ;

library vunit_lib;
context vunit_lib.vunit_context;

-- carry_inject_line with the simulation EFX_ADD (20 ps a carry): from the fast clock edge that
-- launches it, the level leaves one carry later for each tap, for every tap, both edges alike,
-- and changes once per edge.
entity carry_inject_line_tb is
  generic (runner_cfg : string);
end;

architecture vunit_simulation of carry_inject_line_tb is

    constant taps : natural := 48;     -- 48 * 20 ps is under a clock: the launching edge is clear
    signal clock, fast_clock : std_logic := '0';
    signal tap_select : natural range 0 to taps - 1 := 0;
    signal level, edge_out : std_logic := '0';
    signal changes         : natural := 0;

begin

    clock      <= not clock after 4 ns;
    fast_clock <= not fast_clock after 625 ps;
    changes <= changes + 1 when edge_out'event;

    dut : entity work.carry_inject_line
    generic map(g_taps => taps, g_groups => 8)
    port map(clock, fast_clock, tap_select, level, edge_out);

    main : process
        variable t_set : time;
        variable before : natural;
    begin
        test_runner_setup(runner, runner_cfg);
        while test_suite loop
            if run("every_tap_is_one_carry_later_on_both_edges") then
                wait for 100 ns;
                for t in 0 to taps - 1 loop
                    tap_select <= t;
                    wait for 40 ns;
                    for e in 0 to 1 loop
                        before := changes;
                        wait until rising_edge(fast_clock);
                        t_set := now;
                        level <= not level;
                        wait on edge_out for 10 ns;
                        check_equal(edge_out, level, "tap " & integer'image(t) & " follows");
                        -- two clocks (fanout, launch), then t + 1 carries (the launching cell's
                        -- own is the first)
                        check_equal(now - t_set, 2 * 1.25 ns + (t + 1) * 20 ps,
                                    "tap " & integer'image(t) & " delay");
                        wait for 10 ns;
                        check_equal(changes, before + 1, "one change an edge");
                    end loop;
                end loop;
            end if;
        end loop;
        test_runner_cleanup(runner);
    end process;

    test_runner_watchdog(runner, 1 ms);

end architecture vunit_simulation;
