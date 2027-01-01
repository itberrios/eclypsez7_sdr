`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/31/2026 09:26:10 PM
// Design Name: 
// Module Name: tb_iq_shift_system
// Project Name: 
// Target Devices: 
// Tool Versions: 
// Description: 
// 
// Dependencies: 
// 
// Revision:
// Revision 0.01 - File Created
// Additional Comments:
// 
//////////////////////////////////////////////////////////////////////////////////


// ============================================================================
// tb_iq_shift_system.sv
// Comprehensive self-checking SystemVerilog testbench for:
//   - iq_shift_ctrl_regs (AXI4-Lite control + sticky clip flags/counters + LEDs)
//   - 2x axis_iq_shift_sat (NUM_LANES=2, 24->16 convergent rounding + saturation)
//
// Add axis_iq_shift_sat.v, iq_shift_ctrl_regs.v, and this file to Vivado
// Simulation Sources, set tb_iq_shift_system as Top, and Run All.
// ============================================================================
module tb_iq_shift_system;

    localparam int NUM_LANES         = 2;
    localparam int IN_WIDTH          = 24;
    localparam int OUT_WIDTH         = 16;
    localparam int SHIFT_WIDTH       = 4;
    localparam int MAX_SHIFT         = 12;
    localparam int DEFAULT_SHIFT_CH1 = 4;
    localparam int DEFAULT_SHIFT_CH2 = 4;
    localparam int LED_HOLD_CYCLES   = 20; // Shortened for fast simulation

    localparam logic [3:0] REG_SHIFT_CH1   = 4'h0;
    localparam logic [3:0] REG_SHIFT_CH2   = 4'h4;
    localparam logic [3:0] REG_CLIP_STATUS = 4'h8;
    localparam logic [3:0] REG_CLIP_COUNT  = 4'hC;

    // ------------------------------------------------------------------------
    // Clock & Reset (~125 MHz, 8 ns period)
    // ------------------------------------------------------------------------
    logic aclk    = 1'b0;
    logic aresetn = 1'b0;
    always #4 aclk = ~aclk;

    // ------------------------------------------------------------------------
    // AXI4-Lite Signals
    // ------------------------------------------------------------------------
    logic [3:0]  s_axi_awaddr  = 4'h0;
    logic [2:0]  s_axi_awprot  = 3'b000;
    logic        s_axi_awvalid = 1'b0;
    logic        s_axi_awready;

    logic [31:0] s_axi_wdata   = 32'h0;
    logic [3:0]  s_axi_wstrb   = 4'hF;
    logic        s_axi_wvalid  = 1'b0;
    logic        s_axi_wready;

    logic [1:0]  s_axi_bresp;
    logic        s_axi_bvalid;
    logic        s_axi_bready  = 1'b0;

    logic [3:0]  s_axi_araddr  = 4'h0;
    logic [2:0]  s_axi_arprot  = 3'b000;
    logic        s_axi_arvalid = 1'b0;
    logic        s_axi_arready;

    logic [31:0] s_axi_rdata;
    logic [1:0]  s_axi_rresp;
    logic        s_axi_rvalid;
    logic        s_axi_rready  = 1'b0;

    // ------------------------------------------------------------------------
    // Control / Telemetry & Dual-Channel AXI4-Stream Signals
    // ------------------------------------------------------------------------
    logic [SHIFT_WIDTH-1:0] cfg_shift_ch1, cfg_shift_ch2;
    logic                   ch1_clip_pulse, ch2_clip_pulse;
    logic                   ch1_clip_led, ch2_clip_led;

    logic [47:0] ch1_s_tdata  = 48'd0;
    logic        ch1_s_tvalid = 1'b0;
    logic        ch1_s_tready;
    logic [31:0] ch1_m_tdata;
    logic        ch1_m_tvalid;
    logic        ch1_m_tready = 1'b1;

    logic [47:0] ch2_s_tdata  = 48'd0;
    logic        ch2_s_tvalid = 1'b0;
    logic        ch2_s_tready;
    logic [31:0] ch2_m_tdata;
    logic        ch2_m_tvalid;
    logic        ch2_m_tready = 1'b1;

    // 64-bit parallel combined view: [Ch2_Q16, Ch2_I16, Ch1_Q16, Ch1_I16]
    wire [63:0] parallel_64b_tdata = {ch2_m_tdata, ch1_m_tdata};

    // ------------------------------------------------------------------------
    // DUT Instantiations
    // ------------------------------------------------------------------------
    iq_shift_ctrl_regs #(
        .SHIFT_WIDTH       (SHIFT_WIDTH),
        .MAX_SHIFT         (MAX_SHIFT),
        .DEFAULT_SHIFT_CH1 (DEFAULT_SHIFT_CH1),
        .DEFAULT_SHIFT_CH2 (DEFAULT_SHIFT_CH2),
        .LED_HOLD_CYCLES   (LED_HOLD_CYCLES)
    ) dut_ctrl (
        .s_axi_aclk     (aclk),
        .s_axi_aresetn  (aresetn),
        .s_axi_awaddr   (s_axi_awaddr),
        .s_axi_awprot   (s_axi_awprot),
        .s_axi_awvalid  (s_axi_awvalid),
        .s_axi_awready  (s_axi_awready),
        .s_axi_wdata    (s_axi_wdata),
        .s_axi_wstrb    (s_axi_wstrb),
        .s_axi_wvalid   (s_axi_wvalid),
        .s_axi_wready   (s_axi_wready),
        .s_axi_bresp    (s_axi_bresp),
        .s_axi_bvalid   (s_axi_bvalid),
        .s_axi_bready   (s_axi_bready),
        .s_axi_araddr   (s_axi_araddr),
        .s_axi_arprot   (s_axi_arprot),
        .s_axi_arvalid  (s_axi_arvalid),
        .s_axi_arready  (s_axi_arready),
        .s_axi_rdata    (s_axi_rdata),
        .s_axi_rresp    (s_axi_rresp),
        .s_axi_rvalid   (s_axi_rvalid),
        .s_axi_rready   (s_axi_rready),
        .cfg_shift_ch1  (cfg_shift_ch1),
        .cfg_shift_ch2  (cfg_shift_ch2),
        .ch1_clip_pulse (ch1_clip_pulse),
        .ch2_clip_pulse (ch2_clip_pulse),
        .ch1_clip_led   (ch1_clip_led),
        .ch2_clip_led   (ch2_clip_led)
    );

    axis_iq_shift_sat #(
        .NUM_LANES   (NUM_LANES),
        .IN_WIDTH    (IN_WIDTH),
        .OUT_WIDTH   (OUT_WIDTH),
        .SHIFT_WIDTH (SHIFT_WIDTH),
        .MAX_SHIFT   (MAX_SHIFT)
    ) dut_shift_ch1 (
        .aclk          (aclk),
        .aresetn       (aresetn),
        .cfg_shift     (cfg_shift_ch1),
        .s_axis_tdata  (ch1_s_tdata),
        .s_axis_tvalid (ch1_s_tvalid),
        .s_axis_tready (ch1_s_tready),
        .m_axis_tdata  (ch1_m_tdata),
        .m_axis_tvalid (ch1_m_tvalid),
        .m_axis_tready (ch1_m_tready),
        .clip_detect   (ch1_clip_pulse)
    );

    axis_iq_shift_sat #(
        .NUM_LANES   (NUM_LANES),
        .IN_WIDTH    (IN_WIDTH),
        .OUT_WIDTH   (OUT_WIDTH),
        .SHIFT_WIDTH (SHIFT_WIDTH),
        .MAX_SHIFT   (MAX_SHIFT)
    ) dut_shift_ch2 (
        .aclk          (aclk),
        .aresetn       (aresetn),
        .cfg_shift     (cfg_shift_ch2),
        .s_axis_tdata  (ch2_s_tdata),
        .s_axis_tvalid (ch2_s_tvalid),
        .s_axis_tready (ch2_s_tready),
        .m_axis_tdata  (ch2_m_tdata),
        .m_axis_tvalid (ch2_m_tvalid),
        .m_axis_tready (ch2_m_tready),
        .clip_detect   (ch2_clip_pulse)
    );

    // ------------------------------------------------------------------------
    // Test Accounting & Golden Behavioral Model
    // ------------------------------------------------------------------------
    int error_count = 0;
    int check_count = 0;

    task automatic check_eq(
        input logic [63:0] actual,
        input logic [63:0] expected,
        input string       msg
    );
        check_count++;
        if (actual !== expected) begin
            $error("[FAIL] %s | got=0x%0h (%0d), exp=0x%0h (%0d) @ %0t ns",
                   msg, actual, $signed(actual), expected, $signed(expected), $time);
            error_count++;
        end
    endtask

    function automatic void golden_lane(
        input  logic signed [23:0] din,
        input  logic [3:0]         sh,
        output logic signed [15:0] dout,
        output logic               clipped
    );
        int            sh_clamped;
        longint signed val_ext;
        longint signed shifted;
        longint signed base_val;
        int            frac_val;
        logic          lsb_bit;
        logic          round_up;
        longint signed rounded;

        sh_clamped = (sh > MAX_SHIFT) ? MAX_SHIFT : int'(sh);
        val_ext    = longint'(din);
        shifted    = val_ext <<< sh_clamped;
        base_val   = shifted >>> 8;
        frac_val   = int'(shifted & 64'hFF);
        lsb_bit    = shifted[8];
        round_up   = (frac_val > 128) || ((frac_val == 128) && lsb_bit);
        rounded    = base_val + (round_up ? 64'sd1 : 64'sd0);

        if (rounded > 64'sd32767) begin
            dout    = 16'sd32767;
            clipped = 1'b1;
        end else if (rounded < -64'sd32768) begin
            dout    = -16'sd32768;
            clipped = 1'b1;
        end else begin
            dout    = rounded[15:0];
            clipped = 1'b0;
        end
    endfunction

    function automatic logic [47:0] pack_iq24(
        input logic signed [23:0] i_val,
        input logic signed [23:0] q_val
    );
        return {q_val, i_val};
    endfunction

    // ------------------------------------------------------------------------
    // AXI4-Lite Master Helper Tasks (mode: 0=simul, 1=AW-first, 2=W-first)
    // ------------------------------------------------------------------------
    task automatic axi_write(
        input logic [3:0]  addr,
        input logic [31:0] data,
        input logic [3:0]  strb = 4'hF,
        input int          mode = 0
    );
        @(negedge aclk);
        s_axi_bready = 1'b1;

        if (mode == 0) begin
            s_axi_awaddr  = addr;
            s_axi_awvalid = 1'b1;
            s_axi_wdata   = data;
            s_axi_wstrb   = strb;
            s_axi_wvalid  = 1'b1;
            do @(posedge aclk); while (!(s_axi_awready && s_axi_wready));
            @(negedge aclk);
            s_axi_awvalid = 1'b0;
            s_axi_wvalid  = 1'b0;
        end else if (mode == 1) begin
            // AW arrives 2 cycles before W
            s_axi_awaddr  = addr;
            s_axi_awvalid = 1'b1;
            do @(posedge aclk); while (!s_axi_awready);
            @(negedge aclk);
            s_axi_awvalid = 1'b0;
            repeat (2) @(negedge aclk);
            s_axi_wdata   = data;
            s_axi_wstrb   = strb;
            s_axi_wvalid  = 1'b1;
            do @(posedge aclk); while (!s_axi_wready);
            @(negedge aclk);
            s_axi_wvalid  = 1'b0;
        end else begin
            // W arrives 2 cycles before AW
            s_axi_wdata   = data;
            s_axi_wstrb   = strb;
            s_axi_wvalid  = 1'b1;
            do @(posedge aclk); while (!s_axi_wready);
            @(negedge aclk);
            s_axi_wvalid  = 1'b0;
            repeat (2) @(negedge aclk);
            s_axi_awaddr  = addr;
            s_axi_awvalid = 1'b1;
            do @(posedge aclk); while (!s_axi_awready);
            @(negedge aclk);
            s_axi_awvalid = 1'b0;
        end

        while (!s_axi_bvalid) @(posedge aclk);
        check_eq(s_axi_bresp, 2'b00, "AXI BRESP OKAY");
        @(negedge aclk);
        s_axi_bready = 1'b0;
    endtask

    task automatic axi_read(
        input  logic [3:0]  addr,
        output logic [31:0] data
    );
        @(negedge aclk);
        s_axi_araddr  = addr;
        s_axi_arvalid = 1'b1;
        s_axi_rready  = 1'b1;
        do @(posedge aclk); while (!s_axi_arready);
        @(negedge aclk);
        s_axi_arvalid = 1'b0;
        while (!s_axi_rvalid) @(posedge aclk);
        data = s_axi_rdata;
        check_eq(s_axi_rresp, 2'b00, "AXI RRESP OKAY");
        @(negedge aclk);
        s_axi_rready = 1'b0;
    endtask

    task automatic clear_all_telemetry();
        axi_write(REG_CLIP_STATUS, 32'h0000_0003);
        axi_write(REG_CLIP_COUNT,  32'hFFFF_FFFF);
    endtask

    // Send 1 beat on Ch1 and verify output + clip strobe against golden model
    task automatic send_check_ch1(
        input logic signed [23:0] i_in,
        input logic signed [23:0] q_in,
        input string              label
    );
        logic signed [15:0] exp_i, exp_q;
        logic               c_i, c_q, exp_clip;

        golden_lane(i_in, cfg_shift_ch1, exp_i, c_i);
        golden_lane(q_in, cfg_shift_ch1, exp_q, c_q);
        exp_clip = c_i | c_q;

        @(negedge aclk);
        ch1_m_tready = 1'b1;
        ch1_s_tdata  = pack_iq24(i_in, q_in);
        ch1_s_tvalid = 1'b1;
        @(posedge aclk);
        #1;
        check_eq(ch1_m_tvalid,       1'b1,              {label, " tvalid"});
        check_eq(ch1_m_tdata[15:0],  $unsigned(exp_i),  {label, " I_out"});
        check_eq(ch1_m_tdata[31:16], $unsigned(exp_q),  {label, " Q_out"});
        check_eq(ch1_clip_pulse,     exp_clip,          {label, " clip_pulse"});
        @(negedge aclk);
        ch1_s_tvalid = 1'b0;
        @(posedge aclk); // Allow telemetry register to capture clip_pulse
    endtask

    // ------------------------------------------------------------------------
    // Scoreboard for Test 10 (Randomized Stress)
    // ------------------------------------------------------------------------
    logic        sb_enable = 1'b0;
    logic [31:0] exp_ch1_q[$];
    logic [31:0] exp_ch2_q[$];
    int          sb_exp_ch1_clips = 0;
    int          sb_exp_ch2_clips = 0;
    int          sb_rx_ch1_beats  = 0;
    int          sb_rx_ch2_beats  = 0;

    always @(posedge aclk) begin
        if (aresetn && sb_enable) begin
            // Input monitors (pre-NBA values match combinational next_tdata)
            if (ch1_s_tvalid && ch1_s_tready) begin
                logic signed [15:0] ei, eq;
                logic               ci, cq;
                golden_lane(ch1_s_tdata[23:0],  cfg_shift_ch1, ei, ci);
                golden_lane(ch1_s_tdata[47:24], cfg_shift_ch1, eq, cq);
                exp_ch1_q.push_back({eq, ei});
                if (ci || cq) sb_exp_ch1_clips++;
            end
            if (ch2_s_tvalid && ch2_s_tready) begin
                logic signed [15:0] ei, eq;
                logic               ci, cq;
                golden_lane(ch2_s_tdata[23:0],  cfg_shift_ch2, ei, ci);
                golden_lane(ch2_s_tdata[47:24], cfg_shift_ch2, eq, cq);
                exp_ch2_q.push_back({eq, ei});
                if (ci || cq) sb_exp_ch2_clips++;
            end

            // Output monitors
            if (ch1_m_tvalid && ch1_m_tready) begin
                if (exp_ch1_q.size() == 0) begin
                    $error("[FAIL] SB Ch1 unexpected output beat @ %0t ns", $time);
                    error_count++;
                end else begin
                    logic [31:0] exp_word = exp_ch1_q.pop_front();
                    check_eq(ch1_m_tdata, exp_word, "SB Ch1 data");
                    sb_rx_ch1_beats++;
                end
            end
            if (ch2_m_tvalid && ch2_m_tready) begin
                if (exp_ch2_q.size() == 0) begin
                    $error("[FAIL] SB Ch2 unexpected output beat @ %0t ns", $time);
                    error_count++;
                end else begin
                    logic [31:0] exp_word = exp_ch2_q.pop_front();
                    check_eq(ch2_m_tdata, exp_word, "SB Ch2 data");
                    sb_rx_ch2_beats++;
                end
            end
        end
    end

    // ------------------------------------------------------------------------
    // Main Test Sequence
    // ------------------------------------------------------------------------
    logic [31:0] rd;

    initial begin
        $display("============================================================");
        $display(" Starting Comprehensive Dual-Channel IQ Shift & Clip TB");
        $display("============================================================");

        // Hold reset for 5 cycles
        aresetn = 1'b0;
        repeat (5) @(posedge aclk);
        @(negedge aclk);
        aresetn = 1'b1;
        repeat (2) @(posedge aclk);

        // --------------------------------------------------------------------
        // TEST 1: Reset & Default Register Values
        // --------------------------------------------------------------------
        $display("[TEST 1] Reset & Default Register Values");
        check_eq(cfg_shift_ch1,  DEFAULT_SHIFT_CH1, "Reset cfg_shift_ch1");
        check_eq(cfg_shift_ch2,  DEFAULT_SHIFT_CH2, "Reset cfg_shift_ch2");
        check_eq(ch1_clip_led,   1'b0,              "Reset ch1_clip_led");
        check_eq(ch2_clip_led,   1'b0,              "Reset ch2_clip_led");
        check_eq(ch1_m_tvalid,   1'b0,              "Reset ch1_m_tvalid");
        check_eq(ch2_m_tvalid,   1'b0,              "Reset ch2_m_tvalid");
        axi_read(REG_SHIFT_CH1,   rd); check_eq(rd, DEFAULT_SHIFT_CH1, "Read default SHIFT_CH1");
        axi_read(REG_SHIFT_CH2,   rd); check_eq(rd, DEFAULT_SHIFT_CH2, "Read default SHIFT_CH2");
        axi_read(REG_CLIP_STATUS, rd); check_eq(rd, 32'h0,             "Read default CLIP_STATUS");
        axi_read(REG_CLIP_COUNT,  rd); check_eq(rd, 32'h0,             "Read default CLIP_COUNT");

        // --------------------------------------------------------------------
        // TEST 2: AXI4-Lite Write Orderings, WSTRB Masking, & 32-bit Clamping
        // --------------------------------------------------------------------
        $display("[TEST 2] AXI4-Lite Orderings, WSTRB, & Clamping");
        axi_write(REG_SHIFT_CH1, 32'd7, 4'hF, 0); // Simultaneous
        axi_write(REG_SHIFT_CH2, 32'd9, 4'hF, 1); // AW-first
        axi_read(REG_SHIFT_CH1, rd); check_eq(rd, 32'd7, "Simul write CH1");
        axi_read(REG_SHIFT_CH2, rd); check_eq(rd, 32'd9, "AW-first write CH2");

        axi_write(REG_SHIFT_CH1, 32'd2, 4'hF, 2); // W-first
        axi_read(REG_SHIFT_CH1, rd); check_eq(rd, 32'd2, "W-first write CH1");

        // WSTRB = 0 must leave register untouched
        axi_write(REG_SHIFT_CH1, 32'd11, 4'h0, 0);
        axi_read(REG_SHIFT_CH1, rd); check_eq(rd, 32'd2, "WSTRB=0 ignored");

        // Out-of-range writes (13, 16, 0xFFFFFFFF) must clamp to MAX_SHIFT (12), not wrap!
        axi_write(REG_SHIFT_CH1, 32'd13,          4'hF, 0);
        axi_read(REG_SHIFT_CH1, rd); check_eq(rd, 32'd12, "Clamp 13 -> 12");
        axi_write(REG_SHIFT_CH1, 32'd16,          4'hF, 0);
        axi_read(REG_SHIFT_CH1, rd); check_eq(rd, 32'd12, "Clamp 16 -> 12 (no mod-16 wrap)");
        axi_write(REG_SHIFT_CH2, 32'hFFFF_FFFF,   4'hF, 0);
        axi_read(REG_SHIFT_CH2, rd); check_eq(rd, 32'd12, "Clamp 0xFFFFFFFF -> 12");

        // --------------------------------------------------------------------
        // TEST 3: Convergent Rounding (Half-to-Even) & Boundary Cases
        // --------------------------------------------------------------------
        $display("[TEST 3] Convergent Rounding (Half-to-Even) Edge Cases");
        axi_write(REG_SHIFT_CH1, 32'd0);
        clear_all_telemetry();

        // Positive halfway cases (even -> down, odd -> up)
        send_check_ch1( 24'sh00007F,  24'sh000080, "Round +0.496 / +0.5(even->0)");
        send_check_ch1( 24'sh000081,  24'sh000180, "Round +0.504 / +1.5(odd->2)");
        send_check_ch1( 24'sh000280,  24'sh000380, "Round +2.5(even->2) / +3.5(odd->4)");

        // Negative halfway cases (even -> toward 0, odd -> away from 0)
        send_check_ch1(-24'sh00007F, -24'sh000080, "Round -0.496 / -0.5(even->0)");
        send_check_ch1(-24'sh000081, -24'sh000180, "Round -0.504 / -1.5(odd->-2)");
        send_check_ch1(-24'sh000280, -24'sh000380, "Round -2.5(even->-2) / -3.5(odd->-4)");

        // Extreme boundaries at shift=0: +32767.496 (ok), +32767.5 (rounds->+32768->CLIPS!), -32768.0 (ok)
        send_check_ch1( 24'sh7FFF7F, -24'sh800000, "Max unclipped +32767.496 / -32768.0");
        axi_read(REG_CLIP_STATUS, rd); check_eq(rd, 32'h0, "No clip on unclipped boundaries");

        send_check_ch1( 24'sh7FFF80,  24'sh000000, "Round-induced clip +32767.5 -> +32767");
        axi_read(REG_CLIP_STATUS, rd); check_eq(rd, 32'h1, "Clip flag set on +32767.5");
        axi_read(REG_CLIP_COUNT,  rd); check_eq(rd, 32'h1, "Clip count == 1");

        // --------------------------------------------------------------------
        // TEST 4: Independent Per-Channel Shift & Zero Cross-Talk (64-bit view)
        // --------------------------------------------------------------------
        $display("[TEST 4] Independent Per-Channel Shifts & 64-bit Parallel Bus");
        axi_write(REG_SHIFT_CH1, 32'd8);  // Ch1 lossless [15:0]
        axi_write(REG_SHIFT_CH2, 32'd12); // Ch2 x16 left-shift
        clear_all_telemetry();

        // Send Ch1 = (+32767, -32768) [NO clip at sh=8], Ch2 = (+2048, -2049) [BOTH clip at sh=12]
        @(negedge aclk);
        ch1_s_tdata  = pack_iq24(24'sd32767, -24'sd32768);
        ch2_s_tdata  = pack_iq24(24'sd2048,  -24'sd2049);
        ch1_s_tvalid = 1'b1;
        ch2_s_tvalid = 1'b1;
        @(posedge aclk);
        #1;
        check_eq(parallel_64b_tdata, {16'(-32768), 16'(32767), 16'(-32768), 16'(32767)},
                 "64-bit parallel {Ch2_Q, Ch2_I, Ch1_Q, Ch1_I}");
        check_eq(ch1_clip_pulse, 1'b0, "Ch1 no clip at sh=8");
        check_eq(ch2_clip_pulse, 1'b1, "Ch2 clips at sh=12");
        @(negedge aclk);
        ch1_s_tvalid = 1'b0;
        ch2_s_tvalid = 1'b0;
        @(posedge aclk);

        // Ch2 clipped BOTH I and Q on 1 beat -> must count as exactly 1; Ch1 must stay 0
        axi_read(REG_CLIP_STATUS, rd); check_eq(rd, 32'h0000_0002, "Only Ch2 flag set");
        axi_read(REG_CLIP_COUNT,  rd); check_eq(rd, 32'h0001_0000, "Ch2 count=1 (dual-lane=1 beat), Ch1=0");

        // Verify Ch2 exact non-clipping boundary at shift=12: (+2047 -> +32752, -2048 -> -32768)
        @(negedge aclk);
        ch2_s_tdata  = pack_iq24(24'sd2047, -24'sd2048);
        ch2_s_tvalid = 1'b1;
        @(posedge aclk);
        #1;
        check_eq(ch2_m_tdata, {16'(-32768), 16'(32752)}, "Ch2 sh=12 exact boundary");
        check_eq(ch2_clip_pulse, 1'b0, "Ch2 sh=12 boundary no clip");
        @(negedge aclk);
        ch2_s_tvalid = 1'b0;
        @(posedge aclk);

        // --------------------------------------------------------------------
        // TEST 5: Single-Lane Clip Detection (I-only, Q-only, Neg/Pos)
        // --------------------------------------------------------------------
        $display("[TEST 5] Single-Lane Saturation (I-only, Q-only, Both)");
        axi_write(REG_SHIFT_CH1, 32'd8);
        clear_all_telemetry();
        send_check_ch1( 24'sd32768,   24'sd0,      "Ch1 I-only +clip");
        send_check_ch1( 24'sd0,      -24'sd32769,  "Ch1 Q-only -clip");
        send_check_ch1(-24'sd32769,   24'sd32768,  "Ch1 Both lanes clip");
        axi_read(REG_CLIP_COUNT, rd); check_eq(rd[15:0], 16'd3, "3 clipped beats counted");

        // --------------------------------------------------------------------
        // TEST 6: Backpressure Stall & Strict 1-Cycle Strobe Fix Verification
        // --------------------------------------------------------------------
        $display("[TEST 6] Backpressure Stall (m_axis_tready=0) & 1-Cycle Strobe");
        axi_write(REG_SHIFT_CH1, 32'd8);
        clear_all_telemetry();

        // Beat A: clips (+40000, -40000) -> (+32767, -32768)
        @(negedge aclk);
        ch1_m_tready = 1'b1;
        ch1_s_tdata  = pack_iq24(24'sd40000, -24'sd40000);
        ch1_s_tvalid = 1'b1;
        @(posedge aclk);
        #1;
        check_eq(ch1_m_tvalid,   1'b1,                        "Stall pre: Beat A valid");
        check_eq(ch1_m_tdata,    {16'(-32768), 16'(32767)},   "Stall pre: Beat A data");
        check_eq(ch1_clip_pulse, 1'b1,                        "Stall pre: Beat A clip high (cycle 1)");

        // Immediately stall downstream while presenting Beat B (non-clipping: +123, -456)
        @(negedge aclk);
        ch1_m_tready = 1'b0;
        ch1_s_tdata  = pack_iq24(24'sd123, -24'sd456);
        ch1_s_tvalid = 1'b1;
        #1;
        check_eq(ch1_s_tready, 1'b0, "Backpressure propagates to s_axis_tready=0");

        // Hold stall for 5 cycles: Beat A must stay frozen, clip_pulse MUST drop to 0
        for (int s = 0; s < 5; s++) begin
            @(posedge aclk);
            #1;
            check_eq(ch1_m_tvalid,   1'b1,                      "During stall: tvalid held");
            check_eq(ch1_m_tdata,    {16'(-32768), 16'(32767)}, "During stall: Beat A held");
            check_eq(ch1_clip_pulse, 1'b0,                      "During stall: clip_pulse cleared to 0");
        end

        // Release stall: Beat A transfers out and Beat B loads without loss
        @(negedge aclk);
        ch1_m_tready = 1'b1;
        @(posedge aclk);
        #1;
        check_eq(ch1_m_tvalid,   1'b1,                  "Post-stall: Beat B valid");
        check_eq(ch1_m_tdata,    {16'(-456), 16'(123)}, "Post-stall: Beat B intact (no drop)");
        check_eq(ch1_clip_pulse, 1'b0,                  "Post-stall: Beat B no clip");
        @(negedge aclk);
        ch1_s_tvalid = 1'b0;
        @(posedge aclk);

        // Critical proof: 5-cycle stall after 1 clip MUST count as strictly 1, never 6!
        axi_read(REG_CLIP_COUNT, rd);
        check_eq(rd[15:0], 16'd1, "Stall did NOT overcount clip_cnt (must be 1)");

        // --------------------------------------------------------------------
        // TEST 7: Independent W1C Clear & Simultaneous Clip+Clear Race Condition
        // --------------------------------------------------------------------
        $display("[TEST 7] Per-Channel W1C Clear & Simultaneous Clip+Clear Race");
        axi_write(REG_SHIFT_CH1, 32'd8);
        axi_write(REG_SHIFT_CH2, 32'd8);
        clear_all_telemetry();

        // Accumulate 3 clips on Ch1 and 5 clips on Ch2
        repeat (3) send_check_ch1(24'sd50000, 24'sd0, "Prep Ch1 clip");
        for (int k = 0; k < 5; k++) begin
            @(negedge aclk);
            ch2_s_tdata  = pack_iq24(24'sd50000, 24'sd0);
            ch2_s_tvalid = 1'b1;
            @(posedge aclk);
            @(negedge aclk);
            ch2_s_tvalid = 1'b0;
            @(posedge aclk);
        end
        axi_read(REG_CLIP_STATUS, rd); check_eq(rd, 32'h0000_0003, "Both flags set");
        axi_read(REG_CLIP_COUNT,  rd); check_eq(rd, {16'd5, 16'd3}, "Counts: Ch2=5, Ch1=3");

        // Clear ONLY Ch1 flag and Ch1 count; Ch2 must stay untouched
        axi_write(REG_CLIP_STATUS, 32'h0000_0001);
        axi_write(REG_CLIP_COUNT,  32'h0000_FFFF);
        axi_read(REG_CLIP_STATUS, rd); check_eq(rd, 32'h0000_0002, "Ch1 flag cleared, Ch2 kept");
        axi_read(REG_CLIP_COUNT,  rd); check_eq(rd, {16'd5, 16'd0}, "Ch1 cnt cleared, Ch2 kept");

        // Race A: Simultaneous ch1_clip_pulse=1 AND W1C clear on REG_CLIP_STATUS
        send_check_ch1(24'sd50000, 24'sd0, "Prime Ch1 sticky for race");
        @(negedge aclk);
        ch1_s_tdata  = pack_iq24(24'sd50000, 24'sd0);
        ch1_s_tvalid = 1'b1;
        @(posedge aclk); // ch1_clip_pulse becomes 1 after this edge
        @(negedge aclk);
        ch1_s_tvalid  = 1'b0;
        s_axi_awaddr  = REG_CLIP_STATUS;
        s_axi_awvalid = 1'b1;
        s_axi_wdata   = 32'h0000_0001;
        s_axi_wstrb   = 4'hF;
        s_axi_wvalid  = 1'b1;
        s_axi_bready  = 1'b1;
        @(posedge aclk); // Exact collision edge: ch1_clip_pulse==1 && clr_ch1_flag==1
        @(negedge aclk);
        s_axi_awvalid = 1'b0;
        s_axi_wvalid  = 1'b0;
        @(posedge aclk);
        @(negedge aclk);
        s_axi_bready  = 1'b0;
        axi_read(REG_CLIP_STATUS, rd);
        check_eq(rd[0], 1'b1, "Race A: Live clip won over simultaneous flag W1C");

        // Race B: Simultaneous ch1_clip_pulse=1 AND W1C clear on REG_CLIP_COUNT
        @(negedge aclk);
        ch1_s_tdata  = pack_iq24(24'sd50000, 24'sd0);
        ch1_s_tvalid = 1'b1;
        @(posedge aclk); // ch1_clip_pulse becomes 1 after this edge
        @(negedge aclk);
        ch1_s_tvalid  = 1'b0;
        s_axi_awaddr  = REG_CLIP_COUNT;
        s_axi_awvalid = 1'b1;
        s_axi_wdata   = 32'h0000_FFFF;
        s_axi_wstrb   = 4'hF;
        s_axi_wvalid  = 1'b1;
        s_axi_bready  = 1'b1;
        @(posedge aclk); // Exact collision edge: ch1_clip_pulse==1 && clr_ch1_cnt==1
        @(negedge aclk);
        s_axi_awvalid = 1'b0;
        s_axi_wvalid  = 1'b0;
        @(posedge aclk);
        @(negedge aclk);
        s_axi_bready  = 1'b0;
        axi_read(REG_CLIP_COUNT, rd);
        check_eq(rd[15:0], 16'd1, "Race B: Live clip set cnt=1 on simultaneous cnt W1C");

        // --------------------------------------------------------------------
        // TEST 8: 16-Bit Counter Saturation at 0xFFFF (No Rollover)
        // --------------------------------------------------------------------
        $display("[TEST 8] 16-Bit Clip Counter Saturation (65,540 clipped beats)");
        axi_write(REG_SHIFT_CH1, 32'd8);
        clear_all_telemetry();

        @(negedge aclk);
        ch1_m_tready = 1'b1;
        ch1_s_tdata  = pack_iq24(24'sd60000, 24'sd0);
        ch1_s_tvalid = 1'b1;
        repeat (65540) @(posedge aclk);
        @(negedge aclk);
        ch1_s_tvalid = 1'b0;
        repeat (2) @(posedge aclk);

        axi_read(REG_CLIP_COUNT, rd);
        check_eq(rd[15:0], 16'hFFFF, "Ch1 clip_cnt saturated at 0xFFFF (no wrap)");
        clear_all_telemetry();
        axi_read(REG_CLIP_COUNT, rd);
        check_eq(rd[15:0], 16'd0, "Ch1 clip_cnt cleared cleanly from 0xFFFF");

        // --------------------------------------------------------------------
        // TEST 9: LED Pulse Stretcher Duration & Re-Trigger Extension
        // --------------------------------------------------------------------
        $display("[TEST 9] LED Pulse Stretcher (LED_HOLD_CYCLES=%0d)", LED_HOLD_CYCLES);
        // Wait for any previous LED hold to expire
        repeat (LED_HOLD_CYCLES + 4) @(posedge aclk);
        check_eq(ch1_clip_led, 1'b0, "LED idle low before trigger");

        // Single clip beat
        @(negedge aclk);
        ch1_s_tdata  = pack_iq24(24'sd60000, 24'sd0);
        ch1_s_tvalid = 1'b1;
        @(posedge aclk);
        @(negedge aclk);
        ch1_s_tvalid = 1'b0;

        // Next posedge latches LED counter = LED_HOLD_CYCLES; LED stays high for exact N cycles
        for (int c = 0; c < LED_HOLD_CYCLES; c++) begin
            @(posedge aclk);
            #1;
            check_eq(ch1_clip_led, 1'b1, "LED stays high during hold window");
        end
        @(posedge aclk);
        #1;
        check_eq(ch1_clip_led, 1'b0, "LED returns low after LED_HOLD_CYCLES");

        // Re-trigger test: clip again halfway through hold window -> must extend cleanly
        @(negedge aclk);
        ch1_s_tdata  = pack_iq24(24'sd60000, 24'sd0);
        ch1_s_tvalid = 1'b1;
        @(posedge aclk);
        @(negedge aclk);
        ch1_s_tvalid = 1'b0;
        repeat (LED_HOLD_CYCLES / 2) @(posedge aclk);
        @(negedge aclk);
        ch1_s_tdata  = pack_iq24(24'sd60000, 24'sd0);
        ch1_s_tvalid = 1'b1;
        @(posedge aclk);
        @(negedge aclk);
        ch1_s_tvalid = 1'b0;
        for (int c = 0; c < LED_HOLD_CYCLES; c++) begin
            @(posedge aclk);
            #1;
            check_eq(ch1_clip_led, 1'b1, "LED extended by re-trigger");
        end
        @(posedge aclk);
        #1;
        check_eq(ch1_clip_led, 1'b0, "LED expires after extended window");

        // --------------------------------------------------------------------
        // TEST 10: Randomized Stress Test (1,000 Beats/Ch + Random Stalls + Shifts)
        // --------------------------------------------------------------------
        $display("[TEST 10] Randomized Stress Test (1,000 beats/ch, bubbles & backpressure)");
        clear_all_telemetry();
        axi_write(REG_SHIFT_CH1, 32'd4);
        axi_write(REG_SHIFT_CH2, 32'd7);

        // Ensure pipelines are empty before enabling scoreboard
        @(negedge aclk);
        ch1_m_tready = 1'b1;
        ch2_m_tready = 1'b1;
        repeat (2) @(posedge aclk);

        sb_exp_ch1_clips = 0;
        sb_exp_ch2_clips = 0;
        sb_rx_ch1_beats  = 0;
        sb_rx_ch2_beats  = 0;
        sb_enable        = 1'b1;

        begin
            int          sent_ch1 = 0;
            int          sent_ch2 = 0;
            int          cyc      = 0;
            int unsigned rng_init;

            // Keep new random input held until accepted by s_axis_tready (AXI-Stream rule)
            logic [47:0] pend_ch1_data = 48'd0;
            logic [47:0] pend_ch2_data = 48'd0;
            logic        pend_ch1_vld  = 1'b0;
            logic        pend_ch2_vld  = 1'b0;
            
            // System Verilog requires all variable declarations insoide of a begin to be made before hte first executable statement
            
            // Seed thread RNG once; subsequent $urandom() calls advance the state
            rng_init = $urandom(32'h2026_1231);

            while ((sent_ch1 < 1000) || (sent_ch2 < 1000)) begin
                @(negedge aclk);
                cyc++;

                if (cyc > 20000) begin
                    $error("[FAIL] Test 10 watchdog timeout (sent_ch1=%0d, sent_ch2=%0d)",
                           sent_ch1, sent_ch2);
                    error_count++;
                    break;
                end

                // Randomize downstream backpressure (~75% ready)
                ch1_m_tready = (($urandom() % 4) != 0);
                ch2_m_tready = (($urandom() % 4) != 0);

                // Drive Ch1 obeying AXI-Stream persistence rule
                if (!pend_ch1_vld && (sent_ch1 < 1000)) begin
                    if (($urandom() % 4) != 0) begin
                        logic signed [23:0] ri, rq;
                        ri = (($urandom() % 3) == 0) ? $urandom() : ($signed($urandom()) >>> 8);
                        rq = (($urandom() % 3) == 0) ? $urandom() : ($signed($urandom()) >>> 8);
                        pend_ch1_data = pack_iq24(ri, rq);
                        pend_ch1_vld  = 1'b1;
                    end
                end
                ch1_s_tdata  = pend_ch1_data;
                ch1_s_tvalid = pend_ch1_vld;

                // Drive Ch2 obeying AXI-Stream persistence rule
                if (!pend_ch2_vld && (sent_ch2 < 1000)) begin
                    if (($urandom() % 4) != 0) begin
                        logic signed [23:0] ri, rq;
                        ri = (($urandom() % 3) == 0) ? $urandom() : ($signed($urandom()) >>> 8);
                        rq = (($urandom() % 3) == 0) ? $urandom() : ($signed($urandom()) >>> 8);
                        pend_ch2_data = pack_iq24(ri, rq);
                        pend_ch2_vld  = 1'b1;
                    end
                end
                ch2_s_tdata  = pend_ch2_data;
                ch2_s_tvalid = pend_ch2_vld;

                // Periodically change cfg_shift mid-stream via single-cycle AXI write
                if ((cyc % 250) == 0) begin
                    s_axi_awaddr  = ((cyc % 500) == 0) ? REG_SHIFT_CH1 : REG_SHIFT_CH2;
                    s_axi_wdata   = $urandom() % 13;
                    s_axi_wstrb   = 4'hF;
                    s_axi_awvalid = 1'b1;
                    s_axi_wvalid  = 1'b1;
                    s_axi_bready  = 1'b1;
                end else begin
                    s_axi_awvalid = 1'b0;
                    s_axi_wvalid  = 1'b0;
                end

                @(posedge aclk);
                if (ch1_s_tvalid && ch1_s_tready) begin
                    pend_ch1_vld = 1'b0;
                    sent_ch1++;
                end
                if (ch2_s_tvalid && ch2_s_tready) begin
                    pend_ch2_vld = 1'b0;
                    sent_ch2++;
                end
            end

            // Drain final beats
            @(negedge aclk);
            ch1_s_tvalid  = 1'b0;
            ch2_s_tvalid  = 1'b0;
            ch1_m_tready  = 1'b1;
            ch2_m_tready  = 1'b1;
            s_axi_awvalid = 1'b0;
            s_axi_wvalid  = 1'b0;
            repeat (5) @(posedge aclk);
            @(negedge aclk);
            s_axi_bready  = 1'b0;
            sb_enable     = 1'b0;
        end
        
        check_eq(sb_rx_ch1_beats,  1000,             "SB received all 1000 Ch1 beats");
        check_eq(sb_rx_ch2_beats,  1000,             "SB received all 1000 Ch2 beats");
        check_eq(exp_ch1_q.size(), 0,                "SB Ch1 queue drained");
        check_eq(exp_ch2_q.size(), 0,                "SB Ch2 queue drained");

        axi_read(REG_CLIP_COUNT, rd);
        check_eq(rd[15:0],  sb_exp_ch1_clips[15:0], "SB Ch1 HW clip_cnt == golden");
        check_eq(rd[31:16], sb_exp_ch2_clips[15:0], "SB Ch2 HW clip_cnt == golden");
        $display("  -> Random stress clips matched: Ch1=%0d, Ch2=%0d",
                 sb_exp_ch1_clips, sb_exp_ch2_clips);

        // --------------------------------------------------------------------
        // Final Summary
        // --------------------------------------------------------------------
        $display("============================================================");
        if (error_count == 0) begin
            $display(" ALL 10 TESTS PASSED! (%0d checks, 0 errors)", check_count);
        end else begin
            $display(" FAILED: %0d errors out of %0d checks", error_count, check_count);
        end
        $display("============================================================");
        $finish;
    end

endmodule