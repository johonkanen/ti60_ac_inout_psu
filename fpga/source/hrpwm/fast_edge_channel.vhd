library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

    use work.hrpwm_pkg.all;

-- One output through an HSIO DDIO register (OUT_REG = DDIO_RESYNC) in the fast clock domain:
-- set at its rise, cleared at its fall, each an edge at clock k of the period and half p (0:
-- the HI bit, the clock's first half; 1: LO, its second half). Built for speed: the carrier's
-- count is compared with k for equality only, in a pipeline of two-bit compares and ANDs, and
-- the output is a level register and two bits; the edges come out four clocks after the count
-- passes them, the same for every channel built from this entity, so channels compare.
--
-- Each channel keeps its own copy of its settings and of the period, and its own wrap flag
-- (count = period - 1, from period - 4 through the same pipeline), and takes staged settings at
-- that wrap when take is set: so no one enable reaches every channel's registers (at 800 MHz
-- that fan-out was the fast domain's slowest path). Every channel's wrap comes at the same
-- clock as the carrier's, so they all change settings together.
--
-- Rise and fall at the same half (r = f) give a low output; a rise after the fall in the period
-- (r > f) a high one that wraps around the period's end.
entity fast_edge_channel is
    generic(
        g_default_edge   : hrpwm_edge;
        g_default_period : hrpwm_count
    );
    port(
        clock   : in std_logic;
        count   : in hrpwm_count;
        staged_edge     : in hrpwm_edge;
        staged_period_less_4 : in hrpwm_count;
        take    : in std_logic;
        hi      : out std_logic;
        lo      : out std_logic
    );
end entity fast_edge_channel;

architecture rtl of fast_edge_channel is

    constant pairs  : positive := (hrpwm_bits + 1) / 2;
    constant groups : positive := (pairs + 3) / 4;

    signal edge          : hrpwm_edge := g_default_edge;
    signal period_less_4 : hrpwm_count := g_default_period;

    signal rise_pairs, fall_pairs, wrap_pairs    : std_logic_vector(pairs - 1 downto 0) := (others => '0');
    signal rise_groups, fall_groups, wrap_groups : std_logic_vector(groups - 1 downto 0) := (others => '0');
    signal rise_hit, fall_hit, wrap : std_logic := '0';
    -- the phases travel with the compares (new settings come at a period start, while the
    -- compares of the previous period's last clocks are still in the pipeline)
    signal rise_p1, rise_p2, rise_p3, fall_p1, fall_p2, fall_p3 : std_logic := '0';
    signal level, hi_r, lo_r : std_logic := '0';

    function pair_equal(a, b : unsigned; i : natural) return std_logic is
        variable x, y : unsigned(1 downto 0) := "00";
    begin
        x(0) := a(a'low + 2 * i);
        y(0) := b(b'low + 2 * i);
        if 2 * i + 1 <= a'length - 1 then
            x(1) := a(a'low + 2 * i + 1);
            y(1) := b(b'low + 2 * i + 1);
        end if;
        if x = y then return '1'; else return '0'; end if;
    end function;

    function all_ones(v : std_logic_vector; first, last : natural) return std_logic is
    begin
        for i in first to last loop
            if i <= v'high and v(i) = '0' then
                return '0';
            end if;
        end loop;
        return '1';
    end function;

begin

    hi <= hi_r;
    lo <= lo_r;

    process(clock)
    begin
        if rising_edge(clock) then
            -- the settings: this channel's own copy, taken at its own wrap
            if wrap = '1' and take = '1' then
                edge          <= staged_edge;
                period_less_4 <= staged_period_less_4;
            end if;

            -- 1: two bits at a time
            for i in 0 to pairs - 1 loop
                rise_pairs(i) <= pair_equal(count, edge.rise_k, i);
                fall_pairs(i) <= pair_equal(count, edge.fall_k, i);
                wrap_pairs(i) <= pair_equal(count, period_less_4, i);
            end loop;
            rise_p1 <= edge.rise_p;
            fall_p1 <= edge.fall_p;
            -- 2: four pairs at a time
            for g in 0 to groups - 1 loop
                rise_groups(g) <= all_ones(rise_pairs, 4 * g, 4 * g + 3);
                fall_groups(g) <= all_ones(fall_pairs, 4 * g, 4 * g + 3);
                wrap_groups(g) <= all_ones(wrap_pairs, 4 * g, 4 * g + 3);
            end loop;
            rise_p2 <= rise_p1;
            fall_p2 <= fall_p1;
            -- 3: the hits, and the wrap (count = period - 1 now)
            rise_hit <= all_ones(rise_groups, 0, groups - 1);
            fall_hit <= all_ones(fall_groups, 0, groups - 1);
            wrap     <= all_ones(wrap_groups, 0, groups - 1);
            rise_p3 <= rise_p2;
            fall_p3 <= fall_p2;
            -- 4: the output's two halves
            if rise_hit = '1' and fall_hit = '1' then
                if rise_p3 = fall_p3 then          -- r = f: low
                    hi_r <= '0'; lo_r <= '0'; level <= '0';
                elsif rise_p3 = '0' then           -- high for the first half only
                    hi_r <= '1'; lo_r <= '0'; level <= '0';
                else                               -- low for the first half only (r > f)
                    hi_r <= '0'; lo_r <= '1'; level <= '1';
                end if;
            elsif rise_hit = '1' then
                if rise_p3 = '0' then hi_r <= '1'; else hi_r <= level; end if;
                lo_r  <= '1';
                level <= '1';
            elsif fall_hit = '1' then
                if fall_p3 = '0' then hi_r <= '0'; else hi_r <= level; end if;
                lo_r  <= '0';
                level <= '0';
            else
                hi_r <= level;
                lo_r <= level;
            end if;
        end if;
    end process;

end architecture rtl;
