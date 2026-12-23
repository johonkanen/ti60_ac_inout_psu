LIBRARY ieee  ;
    USE ieee.NUMERIC_STD.all  ;
    USE ieee.std_logic_1164.all  ;

library vunit_lib;
context vunit_lib.vunit_context;

    use work.fine_edge_pkg.all;

-- fine_edge_output with the simulation EFX_ADD (20 ps a carry): every edge comes out the same time
-- after it was given, to half a tap (10 ps) and the 1/256 fast clock (5 ps), whatever its position; a pulse
-- changes the output twice; the trims delay rises and falls; the table and the manual tap are used; edges too close, repeated or
-- while disabled do what the entity says.
entity fine_edge_output_tb is
  generic (runner_cfg : string);
end;

architecture vunit_simulation of fine_edge_output_tb is

    constant t_fast : time := 1334 ps;       -- 750 MHz, as whole picoseconds
    constant t_pwm  : time := 6 * t_fast;
    signal fast_clock : std_logic := '0';
    signal pwm_clock  : std_logic := '1';
    signal enable, manual, table_write, output : std_logic := '0';
    signal edge : fine_edge := no_fine_edge;
    signal rise_trim, fall_trim : unsigned(fine_bits - 1 downto 0) := (others => '0');
    signal manual_tap : natural range 0 to 95 := 0;
    signal table_word : unsigned(9 downto 0) := (others => '0');
    signal table_data : std_logic_vector(31 downto 0) := (others => '0');
    signal changes : natural := 0;
    signal rose, fell, given_rise, given_fall : time := 0 ns;

begin

    fast_clock <= not fast_clock after t_fast / 2;
    pwm_clock  <= not pwm_clock after t_pwm / 2;

    watch : process(output)
    begin
        if output'event then
            changes <= changes + 1;
            if output = '1' then rose <= now; else fell <= now; end if;
        end if;
    end process;

    dut : entity work.fine_edge_output
    generic map(g_taps_per_clock_256 => 17075)      -- 1334 / 20 taps
    port map(pwm_clock, fast_clock, enable, edge, rise_trim, fall_trim, manual, manual_tap, pwm_clock, table_write, table_word,
             table_data, output);

    main : process
        variable latency, off, worst : time;
        variable before, p, q, w : natural;

        -- an edge in the next pwm clock; returns after it
        procedure give(level : std_logic; position : natural) is
        begin
            edge <= ('1', level, to_unsigned(position, fine_bits));
            wait until rising_edge(pwm_clock);
            if level = '1' then
                given_rise <= now + position * t_pwm / 2048;
            else
                given_fall <= now + position * t_pwm / 2048;
            end if;
            edge <= no_fine_edge;
        end procedure;
        procedure clocks(n : natural) is
        begin
            for i in 1 to n loop wait until rising_edge(pwm_clock); end loop;
        end procedure;
        procedure pulse(rise, fall, width : natural) is
        begin
            before := changes;
            give('1', rise);
            clocks(width - 1);
            give('0', fall);
            clocks(16);
        end procedure;
        procedure check_time(got, given : time; tolerance : time; name : string) is
        begin
            off := (got - given) - latency;
            if abs(off) > worst then worst := abs(off); end if;
            check(abs(off) <= tolerance, name & " off by " & time'image(off));
        end procedure;
    begin
        test_runner_setup(runner, runner_cfg);
        clocks(4);
        enable <= '1';
        clocks(8);
        pulse(0, 0, 10);
        latency := rose - given_rise;
        worst := 0 ns;
        while test_suite loop
            if run("every_position_the_same_time_later") then
                for i in 0 to 2047 loop
                    p := (i * 613) mod 2048;
                    pulse(p, i, 4 + i mod 7);
                    check_time(rose, given_rise, 16 ps, "rise at " & integer'image(p));
                    check_time(fell, given_fall, 16 ps, "fall at " & integer'image(i));
                    check_equal(changes, before + 2, "one pulse");
                end loop;
                info("worst " & time'image(worst) & ", latency " & time'image(latency));

            elsif run("trims_delay_rises_and_falls") then
                for i in 0 to 999 loop
                    p := (i * 613) mod 2048;
                    q := (i * 877) mod 2048;
                    rise_trim <= to_unsigned((i * 331) mod 2048, fine_bits);
                    fall_trim <= to_unsigned((i * 1409) mod 2048, fine_bits);
                    clocks(1);
                    -- from 5 clocks: a trimmed rise and an untrimmed fall come a clock closer
                    pulse(p, q, 5 + i mod 5);
                    check_time(rose, given_rise + ((i * 331) mod 2048) * t_pwm / 2048, 16 ps, "trimmed rise");
                    check_time(fell, given_fall + ((i * 1409) mod 2048) * t_pwm / 2048, 16 ps, "trimmed fall");
                    check_equal(changes, before + 2, "one pulse");
                end loop;

            elsif run("the_table_and_the_manual_tap") then
                -- in fast clock s: rise (5 f + 11 s + 3) mod 96, fall (7 f + 13 s + 40) mod 96
                for i in 0 to 1023 loop
                    for b in 0 to 3 loop
                        q := 4 * (i mod 64) + b;
                        if i < 512 then w := (5 * q + 11 * ((i / 64) mod 8) + 3) mod 96; else w := (7 * q + 13 * ((i / 64) mod 8) + 40) mod 96; end if;
                        table_data(8 * b + 7 downto 8 * b) <= std_logic_vector(to_unsigned(w, 8));
                    end loop;
                    table_word  <= to_unsigned(i, 10);
                    table_write <= '1';
                    clocks(1);
                end loop;
                table_write <= '0';
                clocks(2);
                for i in 0 to 400 loop
                    p := (i * 613) mod 2048;
                    q := (i * 331) mod 2048;
                    pulse(p, q, 9);
                    -- the fast clock, then the table's tap for the 1/256 of it
                    check_equal(rose - (given_rise - p * t_pwm / 2048) - latency,
                                (p * 6 / 2048) * t_fast + ((5 * ((p * 6 mod 2048) / 8) + 11 * (p * 6 / 2048) + 3) mod 96) * 20 ps, "rise by the table");
                    check_equal(fell - (given_fall - q * t_pwm / 2048) - latency,
                                (q * 6 / 2048) * t_fast + ((7 * ((q * 6 mod 2048) / 8) + 13 * (q * 6 / 2048) + 40) mod 96) * 20 ps, "fall by the table");
                end loop;
                manual <= '1';
                for t in 0 to 95 loop
                    manual_tap <= t;
                    pulse(0, 0, 8);
                    check_equal(rose - given_rise - latency, t * 20 ps, "manual tap, rise");
                    check_equal(fell - given_fall - latency, t * 20 ps, "manual tap, fall");
                end loop;

            elsif run("edges_that_make_no_sense") then
                before := changes;
                give('0', 100);
                clocks(16);
                check_equal(changes, before, "a fall while low");
                give('1', 500);
                clocks(6);
                give('1', 900);
                clocks(16);
                check_equal(changes, before + 1, "a rise while high");
                give('0', 2047);
                clocks(2);
                give('1', 0);
                clocks(16);
                check_equal(output, '0', "a rise 3 clocks after a fall is left out");
                check_equal(changes, before + 2);
                give('1', 1000);
                give('0', 1000);
                clocks(16);
                check_equal(changes, before + 4, "a fall a clock after a rise waits");
                check((fell - rose) > 3 * t_pwm and (fell - rose) < 4 * t_pwm, "its pulse " & time'image(fell - rose));

            elsif run("disabled_is_low_at_once") then
                before := changes;
                give('1', 0);
                clocks(16);
                enable <= '0';
                clocks(4);
                check_equal(output, '0', "off");
                give('1', 0);
                clocks(16);
                check_equal(changes, before + 2, "nothing while disabled");
                enable <= '1';
                clocks(16);
                check_equal(changes, before + 2, "nothing until a new rise");
                pulse(700, 1300, 12);
                check_time(rose, given_rise, 16 ps, "rise after enabling");
                check_time(fell, given_fall, 16 ps, "fall after enabling");
            end if;
        end loop;
        test_runner_cleanup(runner);
    end process;

    test_runner_watchdog(runner, 2 ms);

end architecture vunit_simulation;
