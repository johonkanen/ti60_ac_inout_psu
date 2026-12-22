library ieee;
    use ieee.std_logic_1164.all;

library efxphysicallib;
    use efxphysicallib.efxcomponents.all;

-- A delay line on the carry chain with no tap multiplexer (scheme C, docs/hrpwm_plan.md): the
-- edge is launched into the chain at the cell tap_select picks and always leaves at the chain's
-- end, so every tap has the same way to the pin and differs only in the carries it passes:
-- tap t is launched at cell g_taps - 1 - t and is delayed by t carries more than tap 0.
--
-- Every cell has a launch register of its own on the fast clock (launch(k), placed beside the
-- cell): one edge net to every cell would reach each of them at its own time, while the clock
-- network reaches the registers evenly. Only the selected register passes the level. A cell
-- is CO = launch(k) or CI (I0 = launch(k), I1 = 1): the chain is the OR of the launch
-- registers, both edges run through it alike, and one more cell brings the last carry out on
-- its sum. Each launch register has its own select register, so every carry is a different
-- function of the design's state and synthesis keeps the chain (see fpga/hrpwm/delay_lab; the
-- project's insert-carry-skip must be 0). It replaces the two end cells, which simplify, by
-- equivalents of its own: chain[1].u_add__AUX_ADD_CI and chain[<last>].u_add__AUX_ADD_CO.
--
-- level_in is registered in g_groups copies, each feeding g_taps / g_groups launch registers:
-- the edge comes out two fast clocks after level_in, plus the line. tap_select is on the bus
-- clock and static while the line is used: changing it moves the level from one launch
-- register to another, which may glitch the output.
entity carry_inject_line is
    generic(
        g_taps   : positive := 96;
        g_groups : positive := 8
    );
    port(
        clock      : in std_logic;
        fast_clock : in std_logic;
        tap_select : in natural range 0 to g_taps - 1;
        level_in   : in std_logic;
        edge_out   : out std_logic
    );
end entity carry_inject_line;

architecture rtl of carry_inject_line is

    constant group_size : positive := g_taps / g_groups;

    signal selected : std_logic_vector(0 to g_taps - 1) := (others => '0');
    signal fanout   : std_logic_vector(0 to g_groups - 1) := (others => '0');
    signal launch   : std_logic_vector(0 to g_taps - 1) := (others => '0');
    signal carry    : std_logic_vector(0 to g_taps) := (others => '0');

    -- not on carry: that would send it through general routing
    attribute syn_keep : boolean;
    attribute syn_keep of selected, fanout, launch : signal is true;

begin

    assert g_taps mod g_groups = 0 report "g_taps must be a multiple of g_groups" severity failure;

    process(clock)
    begin
        if rising_edge(clock) then
            for k in 0 to g_taps - 1 loop
                if tap_select = g_taps - 1 - k then
                    selected(k) <= '1';
                else
                    selected(k) <= '0';
                end if;
            end loop;
        end if;
    end process;

    process(fast_clock)
    begin
        if rising_edge(fast_clock) then
            fanout <= (others => level_in);
            for k in 0 to g_taps - 1 loop
                launch(k) <= fanout(k / group_size) and selected(k);
            end loop;
        end if;
    end process;

    carry(0) <= '0';    -- a chain's first carry in must be ground

    chain : for k in 0 to g_taps - 1 generate
        u_add : EFX_ADD
        generic map(I0_POLARITY => 1, I1_POLARITY => 1)
        port map(I0 => launch(k), I1 => '1', CI => carry(k), O => open, CO => carry(k + 1));
    end generate;

    -- the last carry onto general routing
    last : EFX_ADD
    generic map(I0_POLARITY => 1, I1_POLARITY => 1)
    port map(I0 => '0', I1 => '0', CI => carry(g_taps), O => edge_out, CO => open);

end architecture rtl;
