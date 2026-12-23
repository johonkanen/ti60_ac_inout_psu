library ieee;
    use ieee.std_logic_1164.all;
    use ieee.numeric_std.all;

    use work.fpga_interconnect_pkg.all;
    use work.fpga_registers_pkg.all;
    use work.image_role_pkg.all;
    use work.scope_pkg.all;

-- The ti60_ac_psu control board's FPGA design, for Zephyr on the Sapphire SoC:
--   sapphire_subsystem  the Efinix IP cores: the Sapphire SoC with the HyperRAM as its main
--                       memory, the TSEMAC and its DMA on the board's PEF7071, the console
--                       on the board's UART, the configuration flash on SPI0, and a DMA for
--                       the oscilloscope's captures
--   apb_bus_bridge      the SoC's APB slave 3 as a master of board_test's register bus:
--                       register r at byte offset 4*r of the APB window
--   remote_update       the FPGA's internal reconfiguration: golden image at flash 0, the
--                       application image the software replaces at 1 MB, registers at 800..
--   fine_phase_shift_harness  hrpwm branch: a phase shift modulator with edges placed by four
--                       carry delay lines, on the right-hand header's scope probes (1400..),
--                       the LCD's SCK and LED and the touch screen's CLK pins among them
-- hrpwm branch: the power supply's own blocks are out (on main; here up to f3cb1e8), all gate
-- drives, relays and gate driver supplies held low. Do not put a golden image of it on a board.
-- The transmit stream fills in IPv4, TCP, UDP and ICMP checksums on its way to the MAC
-- (ethernet/ethernet_subsystem.vhd, ethernet/tx_checksum_inserter.vhd).
-- Gigabit only: the PHY is set to advertise 1000BASE-T alone, so there is no 10/100 receive
-- clock mux.
--
-- Clocks (gen_peri.py): ram_clk 200 MHz, also the SoC's system and memory clock; io_tseClk
-- 125 MHz, also the SoC's peripheral clock and the scope's; rgmii_rxc from the receive PLL.
entity tsemac_soc_top is
    port (
        pll_locked   : in std_logic
        ;ram_clk     : in std_logic
        ;ram_clk_cal : in std_logic
        ;io_tseClk   : in std_logic
        ;hbc_cal_SHIFT_SEL : out std_logic_vector(4 downto 0)
        ;hbc_cal_SHIFT     : out std_logic_vector(2 downto 0)
        ;hbc_cal_SHIFT_ENA : out std_logic

        -- RGMII and the receive PLL
        ;rgmii_rxc       : in std_logic
        ;rx_pll_locked   : in std_logic
        ;rx_pll_rstn     : out std_logic
        ;rgmii_txd_HI    : out std_logic_vector(3 downto 0)
        ;rgmii_txd_LO    : out std_logic_vector(3 downto 0)
        ;rgmii_tx_ctl_HI : out std_logic
        ;rgmii_tx_ctl_LO : out std_logic
        ;rgmii_txc_HI    : out std_logic
        ;rgmii_txc_LO    : out std_logic
        ;rgmii_rxd_HI    : in std_logic_vector(3 downto 0)
        ;rgmii_rxd_LO    : in std_logic_vector(3 downto 0)
        ;rgmii_rx_ctl_HI : in std_logic
        ;rgmii_rx_ctl_LO : in std_logic
        ;phy_mdi         : in std_logic
        ;phy_mdo         : out std_logic
        ;phy_mdo_en      : out std_logic
        ;phy_mdc         : out std_logic

        -- HyperRAM, x8
        ;hbc_dq_OE       : out std_logic_vector(7 downto 0)
        ;hbc_dq_IN_LO    : in std_logic_vector(7 downto 0)
        ;hbc_dq_IN_HI    : in std_logic_vector(7 downto 0)
        ;hbc_dq_OUT_LO   : out std_logic_vector(7 downto 0)
        ;hbc_dq_OUT_HI   : out std_logic_vector(7 downto 0)
        ;hbc_rwds_OE     : out std_logic_vector(0 downto 0)
        ;hbc_rwds_IN_LO  : in std_logic_vector(0 downto 0)
        ;hbc_rwds_IN_HI  : in std_logic_vector(0 downto 0)
        ;hbc_rwds_OUT_LO : out std_logic_vector(0 downto 0)
        ;hbc_rwds_OUT_HI : out std_logic_vector(0 downto 0)
        ;hbc_ck_p_LO     : out std_logic
        ;hbc_ck_p_HI     : out std_logic
        ;hbc_cs_n        : out std_logic
        ;hbc_rst_n       : out std_logic

        -- the two ADS7056 and their input muxes: sec (board_test's) and pri
        ;adc_sclk   : out std_logic
        ;adc_cs_n   : out std_logic
        ;adc_sdo    : in std_logic
        ;adc_mux0, adc_mux1, adc_mux2 : out std_logic
        ;adc_pri_sclk : out std_logic
        ;adc_pri_cs_n : out std_logic
        ;adc_pri_sdo  : in std_logic
        ;adc_pri_mux0, adc_pri_mux1, adc_pri_mux2 : out std_logic

        -- the power stage, held off
        ;dab_primary_hi, dab_primary_low, dab_secondary_hi, dab_secondary_low : out std_logic
        ;output_inu_leg1_hi, output_inu_leg1_low, output_inu_leg2_hi, output_inu_leg2_low : out std_logic
        ;grid_inu_leg1_hi, grid_inu_leg1_low, grid_inu_leg2_hi, grid_inu_leg2_low : out std_logic
        ;primary_bypass_relay, secondary_bypass_relay : out std_logic
        ;gate_power1_pwm, gate_power2_pwm, gate_power3_pwm : out std_logic
        ;gate_power4_pwm, gate_power5_pwm, gate_power6_pwm : out std_logic
        -- the power stage's isolated sigma-delta current modulators: a common clock, their data
        ;grid_inu_sdm_clock, output_inu_sdm_clock, dab_sdm_clock : out std_logic
        ;grid_inu_sdm_data, output_inu_sdm_data, dab_sdm_data : in std_logic
        -- the face panel's LCD (ILI9488 over SPI, written only); SCK and LED are the HRPWM
        -- harness's here
        ;lcd_cs, lcd_reset, lcd_dc, lcd_mosi : out std_logic
        -- its touch controller (XPT2046 over SPI, polled); CLK is the HRPWM harness's
        ;touch_cs, touch_din : out std_logic
        -- the HRPWM harness: CH1 trigger (GPIOR_24), CH2 reference (lcd_sck's GPIOR_N_13),
        -- CH3 channel a (lcd_led's GPIOR_P_16), CH4 channel b (touch_clk's GPIOR_P_18)
        ;hrpwm_out1, hrpwm_out2, hrpwm_out3, hrpwm_out4 : out std_logic    -- no registers
        -- its clocks: PLL_BR0 on io_tseClk / 2 (hrpwm_pll_ref, a register: a PLL output
        -- clock may not drive logic or a PLL's core reference itself)
        ;hrpwm_fast_clk     : in std_logic   -- 750 MHz
        ;hrpwm_pwm_clk      : in std_logic   -- 125 MHz
        ;hrpwm_pll_locked   : in std_logic
        ;hrpwm_pll_ref      : out std_logic
        ;hrpwm_pll_feedback : in std_logic   -- its CLKOUT1, the PLL's core feedback, unused here
        ;touch_dout : in std_logic

        ;system_uart_0_io_txd : out std_logic
        ;system_uart_0_io_rxd : in std_logic
        ;system_spi_0_io_sclk_write         : out std_logic
        ;system_spi_0_io_ss                 : out std_logic
        ;system_spi_0_io_data_0_writeEnable : out std_logic
        ;system_spi_0_io_data_0_read        : in std_logic
        ;system_spi_0_io_data_0_write       : out std_logic
        ;system_spi_0_io_data_1_writeEnable : out std_logic
        ;system_spi_0_io_data_1_read        : in std_logic
        ;system_spi_0_io_data_1_write       : out std_logic

        -- FPGA JTAG TAP USER1, the SoC's RISC-V debug module
        ;jtag_inst1_TCK     : in std_logic
        ;jtag_inst1_TDI     : in std_logic
        ;jtag_inst1_TDO     : out std_logic
        ;jtag_inst1_SEL     : in std_logic
        ;jtag_inst1_CAPTURE : in std_logic
        ;jtag_inst1_SHIFT   : in std_logic
        ;jtag_inst1_UPDATE  : in std_logic
        ;jtag_inst1_RESET   : in std_logic

        -- internal reconfiguration (remote update), clocked by the internal oscillator
        ;cfg_clk    : in std_logic
        ;cfg_CBSEL  : out std_logic_vector(1 downto 0)
        ;cfg_ENA    : out std_logic
        ;cfg_CONFIG : out std_logic
        ;cfg_ERROR  : in std_logic
    );
end entity tsemac_soc_top;

architecture rtl of tsemac_soc_top is

    signal bus_psel, bus_penable, bus_pwrite, bus_pready, bus_pslverror : std_logic;
    signal bus_paddr   : std_logic_vector(15 downto 0);
    signal bus_pwdata  : std_logic_vector(31 downto 0);
    signal bus_prdata  : std_logic_vector(31 downto 0);
    signal scope_tvalid, scope_tready, scope_tlast : std_logic;
    signal scope_tdata   : std_logic_vector(63 downto 0);
    signal scope_tkeep   : std_logic_vector(7 downto 0);

    -- board_test's register bus, mastered by the SoC
    signal bus_to_slaves   : fpga_interconnect_record := init_fpga_interconnect;
    signal bus_from_slaves : fpga_interconnect_record := init_fpga_interconnect;
    signal bus_from_scope  : fpga_interconnect_record := init_fpga_interconnect;
    constant none_1 : scope_sample := (others => '0');
    constant none_2 : scope_sample_array(0 to 1) := (others => (others => '0'));
    constant none_3 : scope_sample_array(0 to 2) := (others => (others => '0'));
    constant none_4 : scope_sample_array(0 to 3) := (others => (others => '0'));
    constant none_8 : scope_sample_array(0 to 7) := (others => (others => '0'));
    signal bus_from_update : fpga_interconnect_record := init_fpga_interconnect;

    -- the boost's voltage control on the output control's core
    signal bus_from_version     : fpga_interconnect_record := init_fpga_interconnect;
    signal bus_from_hrpwm       : fpga_interconnect_record := init_fpga_interconnect;
    signal hrpwm_ref_toggle     : std_logic := '0';

    signal memory_ready     : std_logic;
    signal hyperram_status   : std_logic_vector(31 downto 0);
    signal hyperram_timeouts : std_logic_vector(15 downto 0);
    signal hyperram_debug    : std_logic_vector(63 downto 0);
    -- the same in io_tseClk, twice registered: for reading, they change slowly or not at all
    type hyperram_words is array (0 to 1) of std_logic_vector(31 + 16 + 64 downto 0);
    signal hyperram_sync    : hyperram_words := (others => (others => '0'));
    attribute async_reg : boolean;
    attribute async_reg of hyperram_sync : signal is true;
    signal ethernet_speed   : std_logic_vector(2 downto 0);
    signal ethernet_dma_interrupts : std_logic_vector(1 downto 0);
    signal phy_reset        : std_logic;

    -- the receive PLL restart, in io_tseClk
    constant relock_timeout : natural := 125_000;   -- 1 ms
    constant relock_length  : natural := 1_000;
    signal rx_locked_sync   : std_logic_vector(1 downto 0) := (others => '0');
    signal unlocked_time    : natural range 0 to relock_timeout := 0;
    signal relock_reset     : natural range 0 to relock_length := 0;

begin

------------------------------------------------------------------------
    -- the application image on our ethernet_mac, the golden one still on Efinix's TSEMAC
    u_sapphire : entity work.sapphire_subsystem
    generic map(g_own_ethernet_mac => image_role = 1)
    port map(
        pll_locked         => pll_locked
        ,ram_clk           => ram_clk
        ,ram_clk_cal       => ram_clk_cal
        ,io_tseClk         => io_tseClk
        ,hbc_cal_SHIFT_SEL => hbc_cal_SHIFT_SEL
        ,hbc_cal_SHIFT     => hbc_cal_SHIFT
        ,hbc_cal_SHIFT_ENA => hbc_cal_SHIFT_ENA

        ,hbc_dq_OE         => hbc_dq_OE
        ,hbc_dq_IN_LO      => hbc_dq_IN_LO
        ,hbc_dq_IN_HI      => hbc_dq_IN_HI
        ,hbc_dq_OUT_LO     => hbc_dq_OUT_LO
        ,hbc_dq_OUT_HI     => hbc_dq_OUT_HI
        ,hbc_rwds_OE       => hbc_rwds_OE
        ,hbc_rwds_IN_LO    => hbc_rwds_IN_LO
        ,hbc_rwds_IN_HI    => hbc_rwds_IN_HI
        ,hbc_rwds_OUT_LO   => hbc_rwds_OUT_LO
        ,hbc_rwds_OUT_HI   => hbc_rwds_OUT_HI
        ,hbc_ck_p_LO       => hbc_ck_p_LO
        ,hbc_ck_p_HI       => hbc_ck_p_HI
        ,hbc_cs_n          => hbc_cs_n
        ,hbc_rst_n         => hbc_rst_n

        ,rgmii_rxc         => rgmii_rxc
        ,rgmii_txd_HI      => rgmii_txd_HI
        ,rgmii_txd_LO      => rgmii_txd_LO
        ,rgmii_tx_ctl_HI   => rgmii_tx_ctl_HI
        ,rgmii_tx_ctl_LO   => rgmii_tx_ctl_LO
        ,rgmii_txc_HI      => rgmii_txc_HI
        ,rgmii_txc_LO      => rgmii_txc_LO
        ,rgmii_rxd_HI      => rgmii_rxd_HI
        ,rgmii_rxd_LO      => rgmii_rxd_LO
        ,rgmii_rx_ctl_HI   => rgmii_rx_ctl_HI
        ,rgmii_rx_ctl_LO   => rgmii_rx_ctl_LO
        ,phy_mdi           => phy_mdi
        ,phy_mdo           => phy_mdo
        ,phy_mdo_en        => phy_mdo_en
        ,phy_mdc           => phy_mdc

        ,system_uart_0_io_txd               => system_uart_0_io_txd
        ,system_uart_0_io_rxd               => system_uart_0_io_rxd
        ,system_spi_0_io_sclk_write         => system_spi_0_io_sclk_write
        ,system_spi_0_io_ss                 => system_spi_0_io_ss
        ,system_spi_0_io_data_0_writeEnable => system_spi_0_io_data_0_writeEnable
        ,system_spi_0_io_data_0_read        => system_spi_0_io_data_0_read
        ,system_spi_0_io_data_0_write       => system_spi_0_io_data_0_write
        ,system_spi_0_io_data_1_writeEnable => system_spi_0_io_data_1_writeEnable
        ,system_spi_0_io_data_1_read        => system_spi_0_io_data_1_read
        ,system_spi_0_io_data_1_write       => system_spi_0_io_data_1_write

        ,jtag_inst1_TCK     => jtag_inst1_TCK
        ,jtag_inst1_TDI     => jtag_inst1_TDI
        ,jtag_inst1_TDO     => jtag_inst1_TDO
        ,jtag_inst1_SEL     => jtag_inst1_SEL
        ,jtag_inst1_CAPTURE => jtag_inst1_CAPTURE
        ,jtag_inst1_SHIFT   => jtag_inst1_SHIFT
        ,jtag_inst1_UPDATE  => jtag_inst1_UPDATE
        ,jtag_inst1_RESET   => jtag_inst1_RESET

        ,bus_apb_psel      => bus_psel
        ,bus_apb_penable   => bus_penable
        ,bus_apb_pwrite    => bus_pwrite
        ,bus_apb_paddr     => bus_paddr
        ,bus_apb_pwdata    => bus_pwdata
        ,bus_apb_prdata    => bus_prdata
        ,bus_apb_pready    => bus_pready
        ,bus_apb_pslverror => bus_pslverror
        ,scope_tvalid        => scope_tvalid
        ,scope_tready        => scope_tready
        ,scope_tdata         => scope_tdata
        ,scope_tkeep         => scope_tkeep
        ,scope_tlast         => scope_tlast

        ,memory_ready            => memory_ready
        ,hyperram_status         => hyperram_status
        ,hyperram_timeouts       => hyperram_timeouts
        ,hyperram_debug          => hyperram_debug
        ,ethernet_speed          => ethernet_speed
        ,ethernet_dma_interrupts => ethernet_dma_interrupts
        ,phy_reset               => phy_reset
    );
------------------------------------------------------------------------
    u_register_bus : entity work.apb_bus_bridge
    port map(
        clock      => io_tseClk
        ,psel      => bus_psel
        ,penable   => bus_penable
        ,pwrite    => bus_pwrite
        ,paddr     => bus_paddr
        ,pwdata    => bus_pwdata
        ,prdata    => bus_prdata
        ,pready    => bus_pready
        ,pslverror => bus_pslverror
        ,bus_out   => bus_to_slaves
        ,bus_in    => bus_from_slaves
    );
    bus_from_slaves <= bus_from_scope and bus_from_update and bus_from_version and bus_from_hrpwm;
------------------------------------------------------------------------
    process(io_tseClk)
    begin
        if rising_edge(io_tseClk) then
            hrpwm_ref_toggle <= not hrpwm_ref_toggle;
        end if;
    end process;
    hrpwm_pll_ref <= hrpwm_ref_toggle;

    u_phase_shift : entity work.fine_phase_shift_harness
    generic map(g_base_address => hrpwm_registers.base, g_fast_khz => 750_000)
    port map(
        clock       => io_tseClk
        ,pwm_clock  => hrpwm_pwm_clk
        ,fast_clock => hrpwm_fast_clk
        ,sample_clock => cfg_clk        -- the internal oscillator, 10 MHz
        ,bus_in     => bus_to_slaves
        ,bus_out    => bus_from_hrpwm
        ,outputs(1) => hrpwm_out1
        ,outputs(2) => hrpwm_out2
        ,outputs(3) => hrpwm_out3
        ,outputs(4) => hrpwm_out4
    );
------------------------------------------------------------------------
    -- the golden or application image (image_role_pkg, written by build.sh), and switching
    -- between them, registers at 800..; the application image goes back to the golden one
    -- unless the firmware stops its fallback timer within 120 s (once the network is up)
    u_remote_update : entity work.remote_update
    generic map(g_base_address => remote_update_registers.base, g_role => image_role
                , g_fallback_seconds => 120 * image_role, g_clock_frequency => 125_000_000)
    port map(
        clock       => io_tseClk
        ,bus_in     => bus_to_slaves
        ,bus_out    => bus_from_update
        ,cfg_CBSEL  => cfg_CBSEL
        ,cfg_ENA    => cfg_ENA
        ,cfg_CONFIG => cfg_CONFIG
        ,cfg_ERROR  => cfg_ERROR
    );
------------------------------------------------------------------------
    -- hrpwm branch: only the SoC and the high-resolution PWM. The power supply's own blocks (
    -- ADCs, scaling, controls, protections, sequencer, panel; on main, here up to f3cb1e8) are out:
    -- their registers read 0, and every pin of the power stage stands still:
    -- all gates off, the relays open, the gate driver supplies off, the ADCs not selected
    -- the scope stays, without probes: with its stream tied off synthesis cut its DMA in the SoC
    -- down and the board never came up (most likely the firmware's writes to it hang)
    u_scope : entity work.scope_subsystem
    port map(
        clock          => io_tseClk
        ,bus_in        => bus_to_slaves
        ,bus_out       => bus_from_scope
        ,tvalid        => scope_tvalid
        ,tready        => scope_tready
        ,tdata         => scope_tdata
        ,tkeep         => scope_tkeep
        ,tlast         => scope_tlast
        ,status        => (others => '0')
        ,sec_positions => none_8
        ,pri_positions => none_8
        ,sdm_results   => none_3
        ,sdm_means     => none_3
        ,sdm_sampled   => none_3
        ,observer_probes => none_4
        ,control_probes  => none_2
        ,sdm_midpoint    => none_1
        ,dhb_probe     => none_1
        ,output_probe  => none_1
        ,input_probe   => none_1
    );
    (dab_primary_hi, dab_primary_low, dab_secondary_hi, dab_secondary_low)             <= std_logic_vector'("0000");
    (output_inu_leg1_hi, output_inu_leg1_low, output_inu_leg2_hi, output_inu_leg2_low) <= std_logic_vector'("0000");
    (grid_inu_leg1_hi, grid_inu_leg1_low, grid_inu_leg2_hi, grid_inu_leg2_low)         <= std_logic_vector'("0000");
    (primary_bypass_relay, secondary_bypass_relay) <= std_logic_vector'("00");
    (gate_power1_pwm, gate_power2_pwm, gate_power3_pwm,
     gate_power4_pwm, gate_power5_pwm, gate_power6_pwm) <= std_logic_vector'("000000");
    (grid_inu_sdm_clock, output_inu_sdm_clock, dab_sdm_clock) <= std_logic_vector'("000");
    (adc_cs_n, adc_pri_cs_n) <= std_logic_vector'("11");
    (adc_sclk, adc_mux0, adc_mux1, adc_mux2)                 <= std_logic_vector'("0000");
    (adc_pri_sclk, adc_pri_mux0, adc_pri_mux1, adc_pri_mux2) <= std_logic_vector'("0000");
    (lcd_cs, touch_cs) <= std_logic_vector'("11");
    (lcd_reset, lcd_dc, lcd_mosi, touch_din) <= std_logic_vector'("0000");
------------------------------------------------------------------------
    -- the commit this image was built from (image_role_pkg, written by build.sh), register 1335:
    -- bits 27..0 its hash's first 7 hex digits, bit 31 the tree had changes
    -- and the HyperRAM controller's (hyperram_axi) calibration status at 1336, read timeouts
    -- at 1337, its debug word at 1338 (low half) and 1339
    process(io_tseClk)
        variable h : std_logic_vector(111 downto 0);
    begin
        if rising_edge(io_tseClk) then
            hyperram_sync <= (hyperram_status & hyperram_timeouts & hyperram_debug, hyperram_sync(0));
            h := hyperram_sync(1);
            init_bus(bus_from_version);
            connect_read_only_data_to_address(bus_to_slaves, bus_from_version, version_register,
                std_logic_vector(to_unsigned(image_git_dirty * 8, 4)) & std_logic_vector(to_unsigned(image_git_hash, 28)));
            connect_read_only_data_to_address(bus_to_slaves, bus_from_version, hyperram_status_register, h(111 downto 80));
            connect_read_only_data_to_address(bus_to_slaves, bus_from_version, hyperram_timeout_register, x"0000" & h(79 downto 64));
            connect_read_only_data_to_address(bus_to_slaves, bus_from_version, hyperram_debug_register, h(31 downto 0));
            connect_read_only_data_to_address(bus_to_slaves, bus_from_version, hyperram_debug_register + 1, h(63 downto 32));
        end if;
    end process;

------------------------------------------------------------------------
    -- Receive PLL: the PHY's RX_CLK stops while the link is down. The PLL is restarted when
    -- it has been out of lock for 1 ms, and while software holds the PHY reset bit of the
    -- TSEMAC control registers, which no pin uses on this board: the driver pulses it when
    -- the link comes up, as board_test restarts the PLL then.
    rx_pll_relock : process(io_tseClk)
    begin
        if rising_edge(io_tseClk) then
            rx_locked_sync <= rx_locked_sync(0) & rx_pll_locked;
            if relock_reset > 0 then
                relock_reset  <= relock_reset - 1;
                unlocked_time <= 0;
            elsif rx_locked_sync(1) = '1' then
                unlocked_time <= 0;
            elsif unlocked_time < relock_timeout then
                unlocked_time <= unlocked_time + 1;
            else
                relock_reset <= relock_length;
            end if;
        end if;
    end process;

    rx_pll_rstn <= '0' when phy_reset = '1' or relock_reset > 0 else '1';
------------------------------------------------------------------------
end rtl;
