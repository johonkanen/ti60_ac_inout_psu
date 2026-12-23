library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

library efxphysicallib;
    use efxphysicallib.efxcomponents.all;

    use work.fine_edge_pkg.all;

-- One output whose edges any PWM on the pwm clock places to a tap of a carry delay line, about
-- 21 ps: a block of its own, registers at its inputs, the line behind registers, its placement and
-- the line's delays fixed by constraints (make_fine_edge_constraints.py), so that a line
-- calibrated once keeps its delays whatever PWM drives it.
--
-- fast_clock is 6 x pwm_clock from the same PLL (750 and 125 MHz): the paths between them are timed.
--
-- An edge's position in its clock becomes one of the 6 fast clocks and a 1/256 of a fast clock,
-- which the output's tables turn into a tap: one of 256 entries for each of the 6 fast clocks, as
-- these are not quite even, for rising edges and for falling. They are written on table_clock four
-- entries at a time, a byte each: table_word is 512 for the falls + 64 x fast clock + 0 .. 63.
-- A table for each fast clock takes no more memory blocks than one for all. manual makes every edge take manual_tap, for measuring the line.
--
-- The line is carry_inject_line's: a launch register to every carry cell, the chain their OR, the
-- way out at its end the same for all. lead launches a pulse at the rise's tap and carries it; for
-- the fall, hold joins in at the fall's tap two pwm clocks before, lead lets go one clock
-- before, and hold ends at the fall. Every edge comes out the same time after it was given.
--
-- rise_trim and fall_trim delay every rise and every fall, by up to a pwm clock in the position's
-- 1/2048: to line outputs up whose ways to their pins differ. Hold them still while the output
-- is used. They come first, so what is said below of the edges' spacing is of the trimmed ones.
--
-- marker is the output's level by whole fast clocks, before the line: fine_edge_meter measures the
-- line's delay from it.
--
-- An output's edges must be fine_edge_spacing pwm clocks apart. To be safe with gates a rise too
-- soon after a fall is left out (the output stays low) and a fall too soon after a rise waits;
-- a rise while high and a fall while low are nothing. enable '0' takes the output low at once;
-- it stays low until the next rise given with enable '1'.
entity fine_edge_output is
    generic(
        g_taps   : positive := 96;
        g_groups : positive := 8;
        g_taps_per_clock_256 : positive := 15770    -- the table at power-up: taps in a fast clock x 256
    );
    port(
        pwm_clock   : in std_logic;
        fast_clock  : in std_logic;
        enable      : in std_logic;
        edge        : in fine_edge;
        rise_trim   : in unsigned(fine_bits - 1 downto 0) := (others => '0');
        fall_trim   : in unsigned(fine_bits - 1 downto 0) := (others => '0');
        manual      : in std_logic;
        manual_tap  : in natural range 0 to g_taps - 1;
        table_clock : in std_logic;
        table_write : in std_logic;
        table_word  : in unsigned(9 downto 0);
        table_data  : in std_logic_vector(31 downto 0);
        output      : out std_logic;
        line_end    : out std_logic;                     -- the output, for fine_edge_meter
        marker      : out std_logic                      -- its level a fast clock before the line's launch
    );
end entity fine_edge_output;

architecture rtl of fine_edge_output is

    constant ratio : positive := 6;
    subtype word is std_logic_vector(0 to ratio - 1);    -- a pwm clock's fast clocks, 0 the first
    subtype line_tap is natural range 0 to g_taps - 1;

    type tap_table is array (0 to 511) of std_logic_vector(31 downto 0);
    function default_table return tap_table is
        variable table : tap_table;
        variable tap   : natural;
    begin
        for w in tap_table'range loop
            for b in 0 to 3 loop
                tap := ((4 * (w mod 64) + b) * g_taps_per_clock_256 + 2**15) / 2**16;
                if tap > g_taps - 1 then tap := g_taps - 1; end if;
                table(w)(8 * b + 7 downto 8 * b) := std_logic_vector(to_unsigned(tap, 8));
            end loop;
        end loop;
        return table;
    end function;
    signal rise_table, fall_table : tap_table := default_table;
    signal rise_word, fall_word   : std_logic_vector(31 downto 0) := (others => '0');

    function table_tap(entries : std_logic_vector(31 downto 0); byte : unsigned(1 downto 0)) return line_tap is
        variable tap : natural range 0 to 255 := 0;
    begin
        for b in 0 to 3 loop
            if byte = b then
                tap := to_integer(unsigned(entries(8 * b + 7 downto 8 * b)));
            end if;
        end loop;
        if tap > g_taps - 1 then
            return g_taps - 1;
        end if;
        return tap;
    end function;

    -- the edge with its trim, and one that the trim has moved into the next clock
    signal trimmed, held : fine_edge := no_fine_edge;

    -- what is let through, 0
    signal is_high : std_logic := '0';
    signal since   : natural range 0 to fine_edge_spacing := fine_edge_spacing;
    signal waiting : std_logic := '0';                   -- a fall that came too soon
    signal taken   : fine_edge := no_fine_edge;

    -- the pipeline: 1 the position x 6, 2 the table, 3 the tap, 4 its one-hot registers, then
    -- the edge on its way: two clocks ahead, one, now
    signal times_six : unsigned(fine_bits + 2 downto 0) := (others => '0');
    signal byte_2    : unsigned(1 downto 0) := "00";
    signal tap_3     : line_tap := 0;
    type stage is record
        valid : std_logic;
        level : std_logic;
        slot  : natural range 0 to ratio - 1;            -- the fast clock in the pwm clock
    end record;
    type stage_array is array (natural range <>) of stage;
    signal on_way : stage_array(1 to 7) := (others => ('0', '0', 0));
    constant two_ahead : natural := 5;
    constant one_ahead : natural := 6;
    constant this      : natural := 7;

    signal rise_at, fall_at : std_logic_vector(0 to g_taps - 1) := (others => '0');
    signal lead_on, hold_on : std_logic := '0';
    signal lead_word, hold_word : word := (others => '0');
    signal tick : std_logic := '0';

    -- the fast domain
    signal tick_1, tick_2, start : std_logic := '0';
    signal lead_shift, hold_shift : word := (others => '0');
    signal leads, holds : std_logic_vector(0 to g_groups - 1) := (others => '0');
    signal launch : std_logic_vector(0 to g_taps - 1) := (others => '0');
    signal carry  : std_logic_vector(0 to g_taps) := (others => '0');
    signal marker_r : std_logic := '0';
    signal end_of_line : std_logic;
    constant group_size : positive := g_taps / g_groups;

    attribute syn_keep : boolean;
    attribute syn_keep of tick, tick_1, tick_2, start, rise_at, fall_at, leads, holds, launch, marker_r : signal is true;

begin

    assert g_taps mod g_groups = 0 report "g_taps must be a multiple of g_groups" severity failure;

    process(table_clock)
    begin
        if rising_edge(table_clock) then
            if table_write = '1' and table_word(9) = '0' then
                rise_table(to_integer(table_word(8 downto 0))) <= table_data;
            end if;
            if table_write = '1' and table_word(9) = '1' then
                fall_table(to_integer(table_word(8 downto 0))) <= table_data;
            end if;
        end if;
    end process;

    process(pwm_clock)
        variable entry : natural range 0 to 511;
        variable later : unsigned(fine_bits downto 0);
        variable lead_now, hold_now : word;
    begin
        if rising_edge(pwm_clock) then
            tick <= not tick;

            -- the trims
            if edge.level = '1' then
                later := resize(edge.position, fine_bits + 1) + rise_trim;
            else
                later := resize(edge.position, fine_bits + 1) + fall_trim;
            end if;
            trimmed    <= held;
            held.valid <= '0';
            if edge.valid = '1' then
                if held.valid = '1' or later(fine_bits) = '1' then
                    held <= ('1', edge.level, later(fine_bits - 1 downto 0));
                else
                    trimmed <= ('1', edge.level, later(fine_bits - 1 downto 0));
                end if;
            end if;
            if enable = '0' then
                trimmed.valid <= '0';
                held.valid    <= '0';
            end if;

            -- 0: only edges that change the level, far enough apart
            taken.valid <= '0';
            if since < fine_edge_spacing then
                since <= since + 1;
            end if;
            if enable = '0' then
                is_high <= '0';
                waiting <= '0';
                since   <= 0;
            elsif is_high = '0' then
                if trimmed.valid = '1' and trimmed.level = '1' and since >= fine_edge_spacing - 1 then
                    taken   <= trimmed;
                    is_high <= '1';
                    since   <= 0;
                end if;
            elsif (trimmed.valid = '1' and trimmed.level = '0') or waiting = '1' then
                if since >= fine_edge_spacing - 1 then
                    taken <= ('1', '0', trimmed.position);
                    if waiting = '1' then
                        taken.position <= (others => '0');
                    end if;
                    is_high <= '0';
                    waiting <= '0';
                    since   <= 0;
                else
                    waiting <= '1';
                end if;
            end if;

            -- 1: in sixths of a clock
            times_six <= resize(taken.position * to_unsigned(ratio, 3), fine_bits + 3);
            on_way(1) <= (taken.valid, taken.level, 0);
            -- 2: the fast clock, and its table at the fraction of it
            on_way(2)      <= on_way(1);
            on_way(2).slot <= to_integer(times_six(fine_bits + 2 downto fine_bits)) mod 8;
            entry     := to_integer(times_six(fine_bits + 2 downto fine_bits - 6));
            rise_word <= rise_table(entry);
            fall_word <= fall_table(entry);
            byte_2    <= times_six(fine_bits - 7 downto fine_bits - 8);
            -- 3: the tap
            on_way(3) <= on_way(2);
            if manual = '1' then
                tap_3 <= manual_tap;
            elsif on_way(2).level = '1' then
                tap_3 <= table_tap(rise_word, byte_2);
            else
                tap_3 <= table_tap(fall_word, byte_2);
            end if;
            -- 4: at the launch registers' selects: the rise's while lead is low, the fall's while
            -- hold is, with a pwm clock and more to get there before the level does
            on_way(4) <= on_way(3);
            if on_way(3).valid = '1' then
                for k in 0 to g_taps - 1 loop
                    if on_way(3).level = '1' then
                        if tap_3 = g_taps - 1 - k then rise_at(k) <= '1'; else rise_at(k) <= '0'; end if;
                    else
                        if tap_3 = g_taps - 1 - k then fall_at(k) <= '1'; else fall_at(k) <= '0'; end if;
                    end if;
                end loop;
            end if;
            on_way(two_ahead) <= on_way(4);
            on_way(one_ahead) <= on_way(two_ahead);
            on_way(this)      <= on_way(one_ahead);

            -- the levels in this pwm clock's fast clocks
            lead_now := (others => lead_on);
            hold_now := (others => hold_on);
            if on_way(two_ahead).valid = '1' and on_way(two_ahead).level = '0' then
                hold_now := (others => '1');
                hold_on  <= '1';
            end if;
            if on_way(one_ahead).valid = '1' and on_way(one_ahead).level = '0' then
                lead_now := (others => '0');
                lead_on  <= '0';
            end if;
            if on_way(this).valid = '1' then
                for i in word'range loop
                    if on_way(this).level = '1' then
                        if i >= on_way(this).slot then lead_now(i) := '1'; else lead_now(i) := '0'; end if;
                    else
                        if i < on_way(this).slot then hold_now(i) := '1'; else hold_now(i) := '0'; end if;
                    end if;
                end loop;
                if on_way(this).level = '1' then
                    lead_on <= '1';
                else
                    hold_on <= '0';
                end if;
            end if;
            if enable = '0' then
                lead_now := (others => '0');
                hold_now := (others => '0');
                lead_on  <= '0';
                hold_on  <= '0';
                for i in on_way'range loop
                    on_way(i).valid <= '0';
                end loop;
            end if;
            lead_word <= lead_now;
            hold_word <= hold_now;
        end if;
    end process;

    process(fast_clock)
    begin
        if rising_edge(fast_clock) then
            -- a pwm clock's words are taken where tick, which changed with them, is seen to
            tick_1 <= tick;
            tick_2 <= tick_1;
            start  <= tick_1 xor tick_2;
            if start = '1' then
                lead_shift <= lead_word;
                hold_shift <= hold_word;
            else
                lead_shift <= lead_shift(1 to ratio - 1) & '0';
                hold_shift <= hold_shift(1 to ratio - 1) & '0';
            end if;
            leads <= (others => lead_shift(0));
            holds <= (others => hold_shift(0));
            marker_r <= lead_shift(0) or hold_shift(0);  -- with leads, a clock before launch
            for k in 0 to g_taps - 1 loop
                launch(k) <= (leads(k / group_size) and rise_at(k)) or (holds(k / group_size) and fall_at(k));
            end loop;
        end if;
    end process;

    carry(0) <= '0';
    chain : for k in 0 to g_taps - 1 generate
        u_add : EFX_ADD
        generic map(I0_POLARITY => 1, I1_POLARITY => 1)
        port map(I0 => launch(k), I1 => '1', CI => carry(k), O => open, CO => carry(k + 1));
    end generate;

    last : EFX_ADD
    generic map(I0_POLARITY => 1, I1_POLARITY => 1)
    port map(I0 => '0', I1 => '0', CI => carry(g_taps), O => end_of_line, CO => open);
    output   <= end_of_line;
    line_end <= end_of_line;
    marker   <= marker_r;

end architecture rtl;
