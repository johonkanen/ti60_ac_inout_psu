library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

-- Measures the delay of fine_edge_outputs' lines inside the FPGA (docs/hrpwm_plan.md): while the
-- outputs repeat a pattern, sample_clock, a clock in no relation to theirs (the internal
-- oscillator), looks at each line's end and at its marker, which goes high and low a fixed time
-- before the line does. The part of the samples that find the marker high and the line still low,
-- times the pattern's period, is the rise's delay after the marker; marker low and line still
-- high, the fall's. The samples' number sets the accuracy, about sqrt(period x delay / samples)
-- at worst. The registers' own skew is in every delay the same, so taps compare exactly.
--
-- use_reference takes reference, one still pulse for all lines, for the marker, which moves with
-- its line's fast clock: that shows where in the pwm clock an edge falls.
--
-- A change of start (any clock) starts a measurement of samples samples, which must stand still
-- from then on, use_reference too; done follows start when the counts are there and still.
entity fine_edge_meter is
    generic(
        g_lines : positive := 4
    );
    port(
        sample_clock  : in std_logic;
        line_ends     : in std_logic_vector(0 to g_lines - 1);
        markers       : in std_logic_vector(0 to g_lines - 1);
        reference     : in std_logic;
        use_reference : in std_logic;
        samples       : in unsigned(31 downto 0);
        start         : in std_logic;
        done          : out std_logic;
        late_rises    : out std_logic_vector(32 * g_lines - 1 downto 0);    -- line 0 lowest
        late_falls    : out std_logic_vector(32 * g_lines - 1 downto 0)
    );
end entity fine_edge_meter;

architecture rtl of fine_edge_meter is

    subtype bits is std_logic_vector(0 to g_lines - 1);
    -- two registers against metastability, the first is what samples; a reference register a line,
    -- so that each can sit by its line's
    signal line_1, line_2, marker_1, marker_2, reference_1, reference_2 : bits := (others => '0');
    signal start_1, start_2 : std_logic := '0';
    signal is_late_rise, is_late_fall : bits := (others => '0');

    type counts is array (0 to g_lines - 1) of unsigned(31 downto 0);
    signal rise_count, fall_count : counts := (others => (others => '0'));
    signal left     : unsigned(31 downto 0) := (others => '0');
    signal counting : std_logic := '0';
    signal finished : std_logic := '0';

    attribute async_reg : boolean;
    attribute async_reg of line_1, line_2, marker_1, marker_2, reference_1, reference_2, start_1, start_2 : signal is true;
    attribute syn_keep : boolean;
    attribute syn_keep of line_1, marker_1, reference_1 : signal is true;
    attribute syn_preserve : boolean;
    attribute syn_preserve of reference_1 : signal is true;

begin

    done <= finished;

    process(sample_clock)
        variable before : std_logic;
    begin
        if rising_edge(sample_clock) then
            line_1      <= line_ends;
            line_2      <= line_1;
            marker_1    <= markers;
            marker_2    <= marker_1;
            reference_1 <= (others => reference);
            reference_2 <= reference_1;
            start_1     <= start;
            start_2     <= start_1;

            for i in 0 to g_lines - 1 loop
                if use_reference = '1' then
                    before := reference_2(i);
                else
                    before := marker_2(i);
                end if;
                is_late_rise(i) <= before and not line_2(i);
                is_late_fall(i) <= line_2(i) and not before;
            end loop;

            if counting = '0' then
                if start_2 /= finished then
                    counting   <= '1';
                    left       <= samples;
                    rise_count <= (others => (others => '0'));
                    fall_count <= (others => (others => '0'));
                end if;
            elsif left = 0 then
                counting <= '0';
                finished <= start_2;
            else
                left <= left - 1;
                for i in 0 to g_lines - 1 loop
                    if is_late_rise(i) = '1' then rise_count(i) <= rise_count(i) + 1; end if;
                    if is_late_fall(i) = '1' then fall_count(i) <= fall_count(i) + 1; end if;
                end loop;
            end if;
        end if;
    end process;

    results : for i in 0 to g_lines - 1 generate
        late_rises(32 * i + 31 downto 32 * i) <= std_logic_vector(rise_count(i));
        late_falls(32 * i + 31 downto 32 * i) <= std_logic_vector(fall_count(i));
    end generate;

end architecture rtl;
