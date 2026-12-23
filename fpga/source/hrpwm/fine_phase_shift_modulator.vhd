library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

    use work.fine_edge_pkg.all;

-- Single phase shift modulation of two half bridge legs (as dhb_modulator_pkg's: both at 50 %,
-- phase > 0 the primary leads) with phase and dead time in 1/2048 clock, for four
-- fine_edge_outputs: 0 primary high, 1 primary low, 2 secondary high, 3 secondary low.
--
-- A leg changes state every half period; the switch that conducts turns off at the change, the
-- other one turns on dead time after it. The period's count starts a quarter period before the
-- primary's rising state, so that with |phase| up to a quarter period (less the dead time and a
-- margin, limited here) every edge of every output comes exactly once a period and always in the
-- same order: a new phase, taken at the count's start, can neither skip nor repeat one.
--
-- manual takes each output's rise and fall from pulses instead (times below period * 2048), to
-- measure the outputs one by one. The settings are read at a period's start; change them just
-- after one (period_start), all together.
entity fine_phase_shift_modulator is
    port(
        clock    : in std_logic;
        run      : in std_logic;
        period   : in unsigned(12 downto 0);             -- clocks, 64 at least
        phase    : in signed(23 downto 0);               -- 1/2048 clock
        deadtime : in unsigned(17 downto 0);
        manual   : in std_logic;
        pulses   : in fine_pulse_array(0 to 3);
        period_start : out std_logic;
        edges    : out fine_edge_array(0 to 3)
    );
end entity fine_phase_shift_modulator;

architecture rtl of fine_phase_shift_modulator is

    subtype s_time is signed(25 downto 0);

    signal quarter, limit     : s_time := (others => '0');
    signal phase_limited      : s_time := (others => '0');
    signal dead               : s_time := (others => '0');
    type s_time_array is array (0 to 1) of s_time;
    signal turn_high, turn_low : s_time_array := (others => (others => '0'));    -- of the legs' states
    signal next_pulses, now_pulses : fine_pulse_array(0 to 3) := (others => ((others => '0'), (others => '0')));
    signal next_period, now_period : unsigned(12 downto 0) := to_unsigned(626, 13);
    signal count   : unsigned(12 downto 0) := (others => '0');
    signal running : std_logic := '0';

    function to_time(t : s_time) return fine_time is
    begin
        return unsigned(t(23 downto 0));
    end function;

begin

    process(clock)
        variable wanted : s_time;
        variable first  : std_logic;
    begin
        if rising_edge(clock) then
            -- the switching times from the settings, a step a clock, five in all: the settings are
            -- to change together, right after a period_start, and count from the next one
            quarter <= shift_left(signed(resize(period, s_time'length)), fine_bits - 2);
            dead    <= signed(resize(deadtime, s_time'length));
            limit   <= quarter - dead - to_signed(8 * fine_per_clock, s_time'length);
            wanted  := resize(phase, s_time'length);
            if wanted > limit then
                phase_limited <= limit;
            elsif wanted < -limit then
                phase_limited <= -limit;
            else
                phase_limited <= wanted;
            end if;
            turn_high(0) <= quarter;
            turn_low(0)  <= quarter + shift_left(quarter, 1);
            turn_high(1) <= quarter + phase_limited;
            turn_low(1)  <= quarter + shift_left(quarter, 1) + phase_limited;
            if manual = '1' then
                next_pulses <= pulses;
            else
                for leg in 0 to 1 loop
                    next_pulses(2 * leg)     <= (rise => to_time(turn_high(leg) + dead), fall => to_time(turn_low(leg)));
                    next_pulses(2 * leg + 1) <= (rise => to_time(turn_low(leg) + dead), fall => to_time(turn_high(leg)));
                end loop;
            end if;
            next_period <= period;

            first := '0';
            running <= run;
            if run = '0' or running = '0' or count >= now_period - 1 then
                count      <= (others => '0');
                now_pulses <= next_pulses;
                now_period <= next_period;
                first      := '1';
            else
                count <= count + 1;
            end if;
            period_start <= first and run;

            for i in 0 to 3 loop
                edges(i) <= no_fine_edge;
                if running = '1' and count = now_pulses(i).rise(23 downto fine_bits) then
                    edges(i) <= ('1', '1', now_pulses(i).rise(fine_bits - 1 downto 0));
                elsif running = '1' and count = now_pulses(i).fall(23 downto fine_bits) then
                    edges(i) <= ('1', '0', now_pulses(i).fall(fine_bits - 1 downto 0));
                end if;
            end loop;
        end if;
    end process;

end architecture rtl;
