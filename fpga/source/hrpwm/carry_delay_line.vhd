library ieee;
    use ieee.std_logic_1164.all;

library efxphysicallib;
    use efxphysicallib.efxcomponents.all;

-- A tapped delay line on the carry chain (scheme C, docs/hrpwm_plan.md): edge_in runs through
-- g_taps EFX_ADD cells; tap k is the edge after k carry cells (cell k's sum output, inverted),
-- and edge_out is the tap tap_select picks, through a one-hot AND-OR tree, with no register:
-- it goes to a pin as it is. The cells' placement and the routes from edge_in to the chain and
-- from the taps to the pin are meant to be fixed with a .placeloc and a .rcf (see the plan).
--
-- The tree is instantiated EFX_LUT4s with names of their own (l1(i), l2(j), l3(m), l4), so a
-- .placeloc can name them across rebuilds: synthesis-made LUT names (LUT__169407) change with
-- any change to the design. Level 1: 48 AND-ORs, taps 2i and 2i + 1 with their selects; level
-- 2: 12 ORs of four; level 3: 3 ORs of four; level 4: the NOR of the three (the taps are
-- inverted, so the NOR is the edge again). g_taps must be 96 for this tree.
--
-- What keeps the chain a chain (found in fpga/hrpwm/delay_lab, Efinity 2026.2):
--   - every cell has its own propagate input, enable(k) (CO = CI and enable(k)); the enables are
--     a shift register fed from enable_in (a register the software writes, 1 to run), so each
--     carry is a different function of the design's state. With a constant or shared propagate
--     input synthesis proves every carry equal to edge_in and replaces the chain.
--   - the project's insert-carry-skip must be 0 (tsemac_soc.xml), or synthesis rebuilds a long
--     chain as carry-select logic.
--   - no syn_keep on the carries: it sends them through general routing.
-- tap_select is decoded into one register per tap for the AND-OR tree (distinct registers, so
-- the tree is not simplified across taps). Both registers sets are on clock (the bus side):
-- they are static while the line is used, and their paths to the pin are not timed.
entity carry_delay_line is
    generic(
        g_taps : positive := 96
    );
    port(
        clock      : in std_logic;
        enable_in  : in std_logic;
        tap_select : in natural range 0 to g_taps - 1;
        edge_in    : in std_logic;
        edge_out   : out std_logic
    );
end entity carry_delay_line;

architecture rtl of carry_delay_line is

    signal enable : std_logic_vector(0 to g_taps - 1) := (others => '0');
    signal onehot : std_logic_vector(0 to g_taps - 1) := (others => '0');
    signal carry  : std_logic_vector(0 to g_taps) := (others => '0');
    signal tap    : std_logic_vector(0 to g_taps - 1);
    signal level1 : std_logic_vector(0 to 47);
    signal level2 : std_logic_vector(0 to 11);
    signal level3 : std_logic_vector(0 to 2);

    attribute syn_keep : boolean;
    attribute syn_keep of tap, onehot, level1, level2, level3 : signal is true;

begin

    process(clock)
    begin
        if rising_edge(clock) then
            enable <= enable_in & enable(0 to g_taps - 2);
            for k in 0 to g_taps - 1 loop
                if tap_select = k then
                    onehot(k) <= '1';
                else
                    onehot(k) <= '0';
                end if;
            end loop;
        end if;
    end process;

    chain : for k in 0 to g_taps - 1 generate
        first : if k = 0 generate
            u_add : EFX_ADD
            generic map(I0_POLARITY => 1, I1_POLARITY => 1)
            port map(I0 => edge_in, I1 => enable(k), CI => '0', O => tap(k), CO => carry(k + 1));
        end generate;
        rest : if k > 0 generate
            u_add : EFX_ADD
            generic map(I0_POLARITY => 1, I1_POLARITY => 1)
            port map(I0 => enable(k), I1 => '0', CI => carry(k), O => tap(k), CO => carry(k + 1));
        end generate;
    end generate;

    assert g_taps = 96 report "carry_delay_line: the LUT tree is built for 96 taps" severity failure;

    l1 : for i in 0 to 47 generate
        u_lut : EFX_LUT4
        generic map(LUTMASK => x"F888")      -- I0 I1 + I2 I3
        port map(I0 => tap(2 * i), I1 => onehot(2 * i), I2 => tap(2 * i + 1), I3 => onehot(2 * i + 1),
                 O => level1(i));
    end generate;

    l2 : for j in 0 to 11 generate
        u_lut : EFX_LUT4
        generic map(LUTMASK => x"FFFE")      -- OR of four
        port map(I0 => level1(4 * j), I1 => level1(4 * j + 1), I2 => level1(4 * j + 2),
                 I3 => level1(4 * j + 3), O => level2(j));
    end generate;

    l3 : for m in 0 to 2 generate
        u_lut : EFX_LUT4
        generic map(LUTMASK => x"FFFE")
        port map(I0 => level2(4 * m), I1 => level2(4 * m + 1), I2 => level2(4 * m + 2),
                 I3 => level2(4 * m + 3), O => level3(m));
    end generate;

    l4 : EFX_LUT4
    generic map(LUTMASK => x"0101")          -- NOR of three: the edge, the taps being inverted
    port map(I0 => level3(0), I1 => level3(1), I2 => level3(2), I3 => '0', O => edge_out);

end architecture rtl;
