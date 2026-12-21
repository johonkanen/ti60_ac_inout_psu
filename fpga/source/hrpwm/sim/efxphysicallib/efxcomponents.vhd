library ieee;
    use ieee.std_logic_1164.all;

-- Simulation only: Efinix's EFX_ADD (a full adder, the carry cell) and EFX_LUT4 for VUnit, as
-- Efinity's Verilog models (sim_models/verilog/efx_add.v, efx_lut4.v): {CO, O} = I0 + I1 + CI,
-- each data input inverted when its polarity is 0; O = LUTMASK(I3 I2 I1 I0). Efinity ships the VHDL package efxphysicallib.efxcomponents
-- only as a compiled database, so vunit_run.py compiles this into a library of that name.
package efxcomponents is
    component EFX_ADD is
        generic(
            I0_POLARITY : integer := 1;
            I1_POLARITY : integer := 1
        );
        port(
            I0 : in std_logic;
            I1 : in std_logic;
            CI : in std_logic;
            O  : out std_logic;
            CO : out std_logic
        );
    end component;
    component EFX_LUT4 is
        generic(
            LUTMASK : std_logic_vector(15 downto 0) := x"0000"
        );
        port(
            I0, I1, I2, I3 : in std_logic := '0';
            O : out std_logic
        );
    end component;
end package efxcomponents;

library ieee;
    use ieee.std_logic_1164.all;

entity EFX_ADD is
    generic(
        I0_POLARITY : integer := 1;
        I1_POLARITY : integer := 1
    );
    port(
        I0 : in std_logic;
        I1 : in std_logic;
        CI : in std_logic := '0';
        O  : out std_logic;
        CO : out std_logic
    );
end entity EFX_ADD;

architecture behavioral of EFX_ADD is
    signal a, b : std_logic;
begin
    a  <= I0 when I0_POLARITY = 1 else not I0;
    b  <= I1 when I1_POLARITY = 1 else not I1;
    O  <= a xor b xor CI;
    -- 20 ps a cell, so a testbench can see which tap it gets (about the timing model's 14..22)
    CO <= (a and b) or (CI and (a xor b)) after 20 ps;
end architecture behavioral;

library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

entity EFX_LUT4 is
    generic(
        LUTMASK : std_logic_vector(15 downto 0) := x"0000"
    );
    port(
        I0, I1, I2, I3 : in std_logic := '0';
        O : out std_logic
    );
end entity EFX_LUT4;

architecture behavioral of EFX_LUT4 is
begin
    O <= LUTMASK(to_integer(unsigned'(I3 & I2 & I1 & I0)));
end architecture behavioral;
