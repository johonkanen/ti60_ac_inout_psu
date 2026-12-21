library ieee;
    use ieee.std_logic_1164.all;

library efxphysicallib;
    use efxphysicallib.efxcomponents.all;

-- Delay line lab (docs/hrpwm_plan.md, phase 3): a toggling register drives a chain of
-- g_taps EFX_ADD carry cells; tap k is cell k's sum output, and each tap is sampled by its own
-- register so the timing analysis covers every tap (taps.py reads the delays).
--
-- Every cell has its own enable: CO = CI and enable(k) (I0 = enable(k), I1 = 0; the first
-- cell, whose carry in must be ground, CO = source and enable(0)). The enables are a shift
-- register fed from an input pin, so every carry is a different function of the design's
-- state: with the same propagate input on every cell (a constant or one register) synthesis
-- proves the carries equal to the source and replaces the chain (each cell's carry in fed from
-- general routing through an auxiliary adder, or the chain removed altogether), whatever the
-- syn_keep attributes say. The pin is pulled low: every enable is 1 after g_taps clocks.
-- The project also needs insert-carry-skip = 0 (delay_lab.xml): with it on, synthesis rebuilds
-- a long chain as carry-select logic in EFX_COMB4 cells, the chain gone.
-- g_other_bits of unrelated logic (a counter) let a rebuild change the rest of the design.
entity delay_lab_top is
    generic(
        g_taps       : positive := 64;
        g_other_bits : natural := 8
    );
    port(
        main_clock : in std_logic;
        jam        : in std_logic;
        lab_out    : out std_logic
    );
end entity delay_lab_top;

architecture rtl of delay_lab_top is

    signal source  : std_logic := '0';
    signal enable  : std_logic_vector(0 to g_taps - 1) := (others => '0');
    signal carry   : std_logic_vector(0 to g_taps) := (others => '0');
    signal tap     : std_logic_vector(0 to g_taps - 1);
    signal sampled : std_logic_vector(0 to g_taps - 1) := (others => '0');
    signal other   : natural range 0 to 2**(g_other_bits + 1) - 1 := 0;
    signal out_r   : std_logic := '0';

    attribute syn_keep : boolean;
    attribute syn_keep of source, tap, sampled : signal is true;

begin

    lab_out <= out_r;

    chain : for k in 0 to g_taps - 1 generate
        first : if k = 0 generate
            u_add : EFX_ADD
            generic map(I0_POLARITY => 1, I1_POLARITY => 1)
            port map(I0 => source, I1 => enable(k), CI => '0', O => tap(k), CO => carry(k + 1));
        end generate;
        rest : if k > 0 generate
            u_add : EFX_ADD
            generic map(I0_POLARITY => 1, I1_POLARITY => 1)
            port map(I0 => enable(k), I1 => '0', CI => carry(k), O => tap(k), CO => carry(k + 1));
        end generate;
    end generate;

    process(main_clock)
        variable x : std_logic;
    begin
        if rising_edge(main_clock) then
            source  <= not source;
            enable  <= (not jam) & enable(0 to g_taps - 2);
            sampled <= tap;
            other   <= (other + 1) mod 2**(g_other_bits + 1);
            x := '0';
            for k in 0 to g_taps - 1 loop
                x := x xor sampled(k);
            end loop;
            if other = 0 then
                x := not x;
            end if;
            out_r <= x;
        end if;
    end process;

end architecture rtl;
