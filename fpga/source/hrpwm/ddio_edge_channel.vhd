library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

-- One PWM output through an HSIO DDIO output register (OUT_REG = DDIO_RESYNC): a period of
-- period clocks in half clock steps, high from half step rise to half step fall. Half step
-- 2k is the first half of clock k of the period (the register's HI bit, driven first), 2k + 1
-- its second half (LO). rise > fall wraps: high from rise to the period's end and from its
-- start to fall; rise = fall is low throughout.
--
-- count is the carrier's clock in the period (0 .. period - 1); rise and fall are taken when
-- it is 0, so an edge never moves in the middle of a period. The HI and LO bits are
-- registered here and go straight to the IO register's inputs.
entity ddio_edge_channel is
    port(
        clock : in std_logic;
        count : in natural range 0 to 2**16 - 1;
        rise  : in natural range 0 to 2**17 - 1;
        fall  : in natural range 0 to 2**17 - 1;
        hi    : out std_logic;
        lo    : out std_logic
    );
end entity ddio_edge_channel;

architecture rtl of ddio_edge_channel is

    signal rise_r, fall_r : natural range 0 to 2**17 - 1 := 0;
    signal hi_r, lo_r     : std_logic := '0';

    function level(h : natural; r : natural; f : natural) return std_logic is
    begin
        if r <= f then
            if h >= r and h < f then
                return '1';
            end if;
        elsif h >= r or h < f then
            return '1';
        end if;
        return '0';
    end function;

begin

    hi <= hi_r;
    lo <= lo_r;

    process(clock)
        variable r, f : natural range 0 to 2**17 - 1;
    begin
        if rising_edge(clock) then
            r := rise_r;
            f := fall_r;
            if count = 0 then
                r := rise;
                f := fall;
                rise_r <= rise;
                fall_r <= fall;
            end if;
            hi_r <= level(2 * count, r, f);
            lo_r <= level(2 * count + 1, r, f);
        end if;
    end process;

end architecture rtl;
