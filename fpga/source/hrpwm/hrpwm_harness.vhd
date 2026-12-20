library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

    use work.fpga_interconnect_pkg.all;

-- The high-resolution PWM test harness (docs/hrpwm_plan.md): outputs on the four scope probes
-- whose edges the software places from the register bus, for measuring how finely an edge
-- can be placed. Phase 0, the measurement's calibration: one carrier of period clocks and
-- three DDIO channels (ddio_edge_channel) in half clock steps, 4 ns at 125 MHz:
--   ref  the reference edge, unmodulated (CH2)
--   a    the channel under test (CH3)
--   b    a second one, with a build-time output delay (OUTDELAY, g_outdelay_b) (CH4)
-- and a trigger high for the first trigger clocks of each period (CH1). Settings written
-- take effect at the next period start.
--
-- register map, offsets from g_base_address
--   0  RW period in clocks, 4..65535 (626: 5.008 us at 125 MHz, 199.68 kHz: not a whole
--         number of the scope's 10 ns samples, so its edges move across them)
--   1  RW ref rise, half clocks (200)
--   2  RW ref fall, half clocks (826)
--   3  RW a rise (200)
--   4  RW a fall (826)
--   5  RW b rise (200)
--   6  RW b fall (826)
--   7  RW trigger clocks (16)
--   8  R  build: 0x4850 ("HP") << 16 | OUTDELAY of a << 8 | OUTDELAY of b
--   9  R  periods since power-up, the low 32 bits (to see a setting has taken effect)
entity hrpwm_harness is
    generic(
        g_base_address : natural := 1400;
        g_outdelay_a   : natural range 0 to 255 := 0;
        g_outdelay_b   : natural range 0 to 255 := 0
    );
    port(
        clock   : in std_logic;
        bus_in  : in fpga_interconnect_record;
        bus_out : out fpga_interconnect_record;
        trigger : out std_logic;
        ref_hi, ref_lo : out std_logic;
        a_hi, a_lo     : out std_logic;
        b_hi, b_lo     : out std_logic
    );
end entity hrpwm_harness;

architecture rtl of hrpwm_harness is

    function to_slv(n : natural) return std_logic_vector is
    begin
        return std_logic_vector(to_unsigned(n, 32));
    end function;

    function low17(v : std_logic_vector) return natural is
    begin
        return to_integer(unsigned(v(16 downto 0)));
    end function;

    signal period_r   : std_logic_vector(31 downto 0) := to_slv(626);
    signal ref_rise_r : std_logic_vector(31 downto 0) := to_slv(200);
    signal ref_fall_r : std_logic_vector(31 downto 0) := to_slv(826);
    signal a_rise_r   : std_logic_vector(31 downto 0) := to_slv(200);
    signal a_fall_r   : std_logic_vector(31 downto 0) := to_slv(826);
    signal b_rise_r   : std_logic_vector(31 downto 0) := to_slv(200);
    signal b_fall_r   : std_logic_vector(31 downto 0) := to_slv(826);
    signal trigger_r  : std_logic_vector(31 downto 0) := to_slv(16);

    constant build_word : std_logic_vector(31 downto 0) :=
        x"4850" & std_logic_vector(to_unsigned(g_outdelay_a, 8)) & std_logic_vector(to_unsigned(g_outdelay_b, 8));

    signal count       : natural range 0 to 2**16 - 1 := 0;
    signal period      : natural range 4 to 2**16 - 1 := 626;
    signal trigger_len : natural range 0 to 2**16 - 1 := 16;
    signal periods     : unsigned(31 downto 0) := (others => '0');
    signal trigger_out : std_logic := '0';
    signal ref_rise, ref_fall, a_rise, a_fall, b_rise, b_fall : natural range 0 to 2**17 - 1;

begin

    trigger <= trigger_out;

    process(clock)
        variable p : natural range 0 to 2**16 - 1;
    begin
        if rising_edge(clock) then
            init_bus(bus_out);
            connect_data_to_address(bus_in, bus_out, g_base_address + 0, period_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 1, ref_rise_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 2, ref_fall_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 3, a_rise_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 4, a_fall_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 5, b_rise_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 6, b_fall_r);
            connect_data_to_address(bus_in, bus_out, g_base_address + 7, trigger_r);
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 8, build_word);
            connect_read_only_data_to_address(bus_in, bus_out, g_base_address + 9, std_logic_vector(periods));

            -- the carrier: the period and the trigger's length taken at its end
            if count < period - 1 then
                count <= count + 1;
            else
                count   <= 0;
                periods <= periods + 1;
                p := to_integer(unsigned(period_r(15 downto 0)));
                if p >= 4 then
                    period <= p;
                end if;
                trigger_len <= to_integer(unsigned(trigger_r(15 downto 0)));
            end if;

            if count < trigger_len then
                trigger_out <= '1';
            else
                trigger_out <= '0';
            end if;
        end if;
    end process;

    ref_rise <= low17(ref_rise_r);
    ref_fall <= low17(ref_fall_r);
    a_rise   <= low17(a_rise_r);
    a_fall   <= low17(a_fall_r);
    b_rise   <= low17(b_rise_r);
    b_fall   <= low17(b_fall_r);

    -- the trigger above is one clock behind count, as the channels' HI/LO bits are
    u_ref : entity work.ddio_edge_channel
    port map(clock, count, ref_rise, ref_fall, ref_hi, ref_lo);

    u_a : entity work.ddio_edge_channel
    port map(clock, count, a_rise, a_fall, a_hi, a_lo);

    u_b : entity work.ddio_edge_channel
    port map(clock, count, b_rise, b_fall, b_hi, b_lo);

end architecture rtl;
