library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

-- The injection line lab: carry_inject_line alone, its tap from an input pin through a shift
-- register (so synthesis cannot know it), its output straight to a pin.
entity inject_lab_top is
    port(
        main_clock : in std_logic;
        jam        : in std_logic;
        lab_out    : out std_logic
    );
end entity inject_lab_top;

architecture rtl of inject_lab_top is
    signal shift   : std_logic_vector(6 downto 0) := (others => '0');
    signal tap     : natural range 0 to 95 := 0;
    signal b_level : std_logic := '0';
begin
    process(main_clock)
    begin
        if rising_edge(main_clock) then
            shift   <= shift(5 downto 0) & jam;
            if unsigned(shift) < 96 then
                tap <= to_integer(unsigned(shift));
            end if;
            b_level <= not b_level;
        end if;
    end process;

    u_line : entity work.carry_inject_line
    port map(main_clock, main_clock, tap, b_level, lab_out);
end architecture rtl;
