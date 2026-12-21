LIBRARY ieee  ;
    USE ieee.NUMERIC_STD.all  ;
    USE ieee.std_logic_1164.all  ;

library vunit_lib;
context vunit_lib.vunit_context;

-- carry_delay_line with the simulation EFX_ADD (20 ps a carry): with the enables on, the output
-- follows the input, both edges, k carries late for tap k, for every tap.
entity carry_delay_line_tb is
  generic (runner_cfg : string);
end;

architecture vunit_simulation of carry_delay_line_tb is

    constant taps : natural := 96;
    signal clock     : std_logic := '0';
    signal enable_in : std_logic := '0';
    signal tap_select : natural range 0 to taps - 1 := 0;
    signal edge_in, edge_out : std_logic := '0';

begin

    clock <= not clock after 4 ns;

    dut : entity work.carry_delay_line
    generic map(g_taps => taps)
    port map(clock, enable_in, tap_select, edge_in, edge_out);

    main : process
        variable t_in : time;
    begin
        test_runner_setup(runner, runner_cfg);
        while test_suite loop
            if run("every_tap_delays_both_edges_by_its_carries") then
                enable_in <= '1';
                wait for 8 ns * (taps + 2);
                for k in 0 to taps - 1 loop
                    tap_select <= k;
                    wait for 20 ns;
                    for edge in 0 to 1 loop
                        t_in := now;
                        edge_in <= not edge_in;
                        wait on edge_out for 5 ns;
                        check_equal(edge_out, edge_in, "tap " & integer'image(k) & " follows");
                        check_equal(now - t_in, k * 20 ps, "tap " & integer'image(k) & " delay");
                        wait for 10 ns;
                    end loop;
                end loop;
            end if;
        end loop;
        test_runner_cleanup(runner);
    end process;

    test_runner_watchdog(runner, 1 ms);

end architecture vunit_simulation;
