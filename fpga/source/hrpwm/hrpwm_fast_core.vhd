library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

    use work.hrpwm_pkg.all;

-- The high-resolution PWM harness's fast clock domain (scheme A, docs/hrpwm_plan.md): the
-- carrier and four fast_edge_channels (the trigger, the reference, a and b), nothing else, so
-- that it runs at the highest clock it can. The carrier counts 0 .. period - 1; its wrap comes
-- from the same equality pipeline as the channels' edges (period - 4 compared, three clocks
-- ahead). New edges (settings) come from the bus side through a request / acknowledge pair and
-- are taken at a period start: staging is held still by the bus side from a bus clock before its
-- request until the acknowledge comes back, so it crosses as a whole. Each channel keeps its own
-- copy of the settings and of the wrap (fast_edge_channel), so no enable has a large fan-out.
entity hrpwm_fast_core is
    generic(
        g_default : hrpwm_edges := hrpwm_default_edges(2503)
    );
    port(
        clock    : in std_logic;
        staging  : in hrpwm_edges;
        request  : in std_logic;              -- toggles: staging holds new settings
        acknowledge  : out std_logic;         -- follows request once they are taken
        period_toggle : out std_logic;        -- toggles at every period start
        trigger  : out std_logic;
        ref_hi, ref_lo : out std_logic;
        a_hi, a_lo     : out std_logic;
        b_hi, b_lo     : out std_logic;
        -- the carry delay line's levels, whole clocks (hrpwm_pkg's line_levels)
        lead, hold     : out std_logic
    );
end entity hrpwm_fast_core;

architecture rtl of hrpwm_fast_core is

    signal period_less_4 : hrpwm_count := g_default.period_less_4;
    signal count  : hrpwm_count := (others => '0');
    signal request_meta, request_sync : std_logic := '0';
    signal take   : std_logic := '0';     -- staged settings to take at the next wrap
    signal ack    : std_logic := '0';
    signal toggle : std_logic := '0';

    -- the carrier's wrap: count = period - 4 compared in two-bit pairs, then groups, then the
    -- flag at count = period - 1 (each channel has its own copy of this, see fast_edge_channel)
    constant pairs  : positive := (hrpwm_bits + 1) / 2;
    constant groups : positive := (pairs + 3) / 4;
    signal wrap_pairs  : std_logic_vector(pairs - 1 downto 0) := (others => '0');
    signal wrap_groups : std_logic_vector(groups - 1 downto 0) := (others => '0');
    signal wrap        : std_logic := '0';

    signal trigger_lo, lead_lo, hold_lo : std_logic;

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

    acknowledge   <= ack;
    period_toggle <= toggle;

    process(clock)
    begin
        if rising_edge(clock) then
            request_meta <= request;
            request_sync <= request_meta;
            -- one register for every channel's decision, so they all take the settings at the
            -- same wrap (staging has been still since before the request changed)
            if request_sync /= ack then
                take <= '1';
            else
                take <= '0';
            end if;

            for i in 0 to pairs - 1 loop
                wrap_pairs(i) <= pair_equal(count, period_less_4, i);
            end loop;
            for g in 0 to groups - 1 loop
                wrap_groups(g) <= all_ones(wrap_pairs, 4 * g, 4 * g + 3);
            end loop;
            wrap <= all_ones(wrap_groups, 0, groups - 1);

            if wrap = '1' then
                count  <= (others => '0');
                toggle <= not toggle;
                if take = '1' then
                    period_less_4 <= staging.period_less_4;
                    ack  <= not ack;
                    take <= '0';
                end if;
            else
                count <= count + 1;
            end if;
        end if;
    end process;

    u_trigger : entity work.fast_edge_channel
    generic map(g_default.trigger, g_default.period_less_4)
    port map(clock, count, staging.trigger, staging.period_less_4, take, trigger, trigger_lo);

    u_ref : entity work.fast_edge_channel
    generic map(g_default.ref, g_default.period_less_4)
    port map(clock, count, staging.ref, staging.period_less_4, take, ref_hi, ref_lo);

    u_a : entity work.fast_edge_channel
    generic map(g_default.a, g_default.period_less_4)
    port map(clock, count, staging.a, staging.period_less_4, take, a_hi, a_lo);

    u_b : entity work.fast_edge_channel
    generic map(g_default.b, g_default.period_less_4)
    port map(clock, count, staging.b, staging.period_less_4, take, b_hi, b_lo);

    u_lead : entity work.fast_edge_channel
    generic map(g_default.lead, g_default.period_less_4)
    port map(clock, count, staging.lead, staging.period_less_4, take, lead, lead_lo);

    u_hold : entity work.fast_edge_channel
    generic map(g_default.hold, g_default.period_less_4)
    port map(clock, count, staging.hold, staging.period_less_4, take, hold, hold_lo);

end architecture rtl;
