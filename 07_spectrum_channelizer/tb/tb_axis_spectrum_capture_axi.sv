`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/05/2026 04:39:09 PM
// Design Name: 
// Module Name: tb_axis_spectrum_capture_axi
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


//////////////////////////////////////////////////////////////////////////////////
// Testbench: tb_axis_spectrum_capture_axi
// DUT      : axis_spectrum_capture_axi (AXI4-Lite Wrapper + capture_ctrl core)
// Tests    :
//   1. Reset defaults, REG_ID (0x53504301), full R/W sweep, partial WSTRB, RO immunity
//   2. AXI4-Lite handshake ordering: simultaneous AW+W, AW-before-W, W-before-AW,
//      stalled BREADY, stalled RREADY
//   3. Option 1 (Deep DDR3 One-Shot) via AXI-Lite + status polling (busy/done/count)
//   4. Option 3A (64-Bin Dual-Ch wrapped 96..127 & 0..31, P=2 -> 1024 B/pkt) +
//      mid-capture register rewrite isolation + clean mid-packet AXI-Lite stop
//   5. Option 3B (128-Bin Single-Ch Ch1 & Ch2, P=2 -> 1024 B/pkt) under 35% TREADY
//      backpressure + concurrent AXI-Lite REG_STATUS polling
//   6. Option 2 (Periodic K=2 / M=2 bursts) via AXI-Lite
//////////////////////////////////////////////////////////////////////////////////

module tb_axis_spectrum_capture_axi;

    localparam real CLK_PERIOD = 8.138; // 122.88 MHz
    localparam int  NUM_BINS   = 128;

    // Register Offsets (matching spectrum_capture_ctrl.h & axis_spectrum_capture_axi.v)
    localparam logic [5:0] REG_CTRL         = 6'h00;
    localparam logic [5:0] REG_BIN_MASK_0   = 6'h04;
    localparam logic [5:0] REG_BIN_MASK_1   = 6'h08;
    localparam logic [5:0] REG_BIN_MASK_2   = 6'h0C;
    localparam logic [5:0] REG_BIN_MASK_3   = 6'h10;
    localparam logic [5:0] REG_PKT_FRAMES   = 6'h14;
    localparam logic [5:0] REG_BURST_FRAMES = 6'h18;
    localparam logic [5:0] REG_SKIP_FRAMES  = 6'h1C;
    localparam logic [5:0] REG_STATUS       = 6'h20;
    localparam logic [5:0] REG_ID           = 6'h24;

    localparam logic [31:0] EXPECTED_ID     = 32'h5350_4301;

    // -------------------------------------------------------------------------
    // DUT Signals
    // -------------------------------------------------------------------------
    logic        aclk;
    logic        aresetn;

    // AXI4-Lite Slave
    logic [5:0]  s_axi_awaddr;
    logic [2:0]  s_axi_awprot;
    logic        s_axi_awvalid;
    logic        s_axi_awready;
    logic [31:0] s_axi_wdata;
    logic [3:0]  s_axi_wstrb;
    logic        s_axi_wvalid;
    logic        s_axi_wready;
    logic [1:0]  s_axi_bresp;
    logic        s_axi_bvalid;
    logic        s_axi_bready;
    logic [5:0]  s_axi_araddr;
    logic [2:0]  s_axi_arprot;
    logic        s_axi_arvalid;
    logic        s_axi_arready;
    logic [31:0] s_axi_rdata;
    logic [1:0]  s_axi_rresp;
    logic        s_axi_rvalid;
    logic        s_axi_rready;

    // AXI4-Stream Input & Output
    logic [63:0] s_axis_tdata;
    logic [7:0]  s_axis_tuser;
    logic        s_axis_tlast;
    logic        s_axis_tvalid;
    logic        s_axis_tready;

    logic [63:0] m_axis_tdata;
    logic [7:0]  m_axis_tkeep;
    logic        m_axis_tlast;
    logic        m_axis_tvalid;
    logic        m_axis_tready;

    // -------------------------------------------------------------------------
    // Scoreboard & Protocol Monitor State
    // -------------------------------------------------------------------------
    typedef struct packed {
        logic [63:0] tdata;
        logic [7:0]  tkeep;
        logic        tlast;
    } out_beat_t;

    out_beat_t exp_q[$];

    int total_beats_checked;
    int total_pkts_checked;
    int axi_errors;
    int data_errors;
    int axis_proto_errors;

    bit rand_tready_en;
    int tready_pct;

    // -------------------------------------------------------------------------
    // DUT Instantiation
    // -------------------------------------------------------------------------
    axis_spectrum_capture_axi #(
        .DROP_ON_FULL(0)
    ) dut (
        .aclk          (aclk),
        .aresetn       (aresetn),
        .s_axi_awaddr  (s_axi_awaddr),
        .s_axi_awprot  (s_axi_awprot),
        .s_axi_awvalid (s_axi_awvalid),
        .s_axi_awready (s_axi_awready),
        .s_axi_wdata   (s_axi_wdata),
        .s_axi_wstrb   (s_axi_wstrb),
        .s_axi_wvalid  (s_axi_wvalid),
        .s_axi_wready  (s_axi_wready),
        .s_axi_bresp   (s_axi_bresp),
        .s_axi_bvalid  (s_axi_bvalid),
        .s_axi_bready  (s_axi_bready),
        .s_axi_araddr  (s_axi_araddr),
        .s_axi_arprot  (s_axi_arprot),
        .s_axi_arvalid (s_axi_arvalid),
        .s_axi_arready (s_axi_arready),
        .s_axi_rdata   (s_axi_rdata),
        .s_axi_rresp   (s_axi_rresp),
        .s_axi_rvalid  (s_axi_rvalid),
        .s_axi_rready  (s_axi_rready),
        .s_axis_tdata  (s_axis_tdata),
        .s_axis_tuser  (s_axis_tuser),
        .s_axis_tlast  (s_axis_tlast),
        .s_axis_tvalid (s_axis_tvalid),
        .s_axis_tready (s_axis_tready),
        .m_axis_tdata  (m_axis_tdata),
        .m_axis_tkeep  (m_axis_tkeep),
        .m_axis_tlast  (m_axis_tlast),
        .m_axis_tvalid (m_axis_tvalid),
        .m_axis_tready (m_axis_tready)
    );

    // -------------------------------------------------------------------------
    // Clock Generator (122.88 MHz)
    // -------------------------------------------------------------------------
    initial aclk = 1'b0;
    always #(CLK_PERIOD / 2.0) aclk = ~aclk;

    // -------------------------------------------------------------------------
    // Downstream M_AXIS TREADY Driver
    // -------------------------------------------------------------------------
    always @(posedge aclk) begin
        if (!aresetn) begin
            m_axis_tready <= 1'b1;
        end else if (rand_tready_en) begin
            m_axis_tready <= ($urandom_range(0, 99) < tready_pct);
        end else begin
            m_axis_tready <= 1'b1;
        end
    end

    // -------------------------------------------------------------------------
    // AXI4-Stream Output Scoreboard & Hold-Rule Protocol Monitor
    // -------------------------------------------------------------------------
    logic        prev_stalled;
    logic [63:0] held_tdata;
    logic [7:0]  held_tkeep;
    logic        held_tlast;

    always @(posedge aclk) begin
        if (!aresetn) begin
            prev_stalled <= 1'b0;
            held_tdata   <= 64'd0;
            held_tkeep   <= 8'd0;
            held_tlast   <= 1'b0;
        end else begin
            if (prev_stalled) begin
                if (!m_axis_tvalid ||
                    m_axis_tdata !== held_tdata ||
                    m_axis_tkeep !== held_tkeep ||
                    m_axis_tlast !== held_tlast) begin
                    $error("[%0t] AXI-S VIOLATION: m_axis changed while m_axis_tready=0!", $time);
                    axis_proto_errors++;
                end
            end

            prev_stalled <= (m_axis_tvalid && !m_axis_tready);
            held_tdata   <= m_axis_tdata;
            held_tkeep   <= m_axis_tkeep;
            held_tlast   <= m_axis_tlast;

            if (m_axis_tvalid && m_axis_tready) begin
                if (exp_q.size() == 0) begin
                    $error("[%0t] UNEXPECTED M_AXIS BEAT: data=%016h keep=%02h last=%b",
                           $time, m_axis_tdata, m_axis_tkeep, m_axis_tlast);
                    data_errors++;
                end else begin
                    out_beat_t exp_b;
                    exp_b = exp_q.pop_front();
                    total_beats_checked++;
                    if (m_axis_tlast) total_pkts_checked++;

                    if (m_axis_tdata !== exp_b.tdata ||
                        m_axis_tkeep !== exp_b.tkeep ||
                        m_axis_tlast !== exp_b.tlast) begin
                        $error("[%0t] M_AXIS MISMATCH (beat #%0d): got (%016h, keep=%02h, last=%b) | exp (%016h, keep=%02h, last=%b)",
                               $time, total_beats_checked,
                               m_axis_tdata, m_axis_tkeep, m_axis_tlast,
                               exp_b.tdata, exp_b.tkeep, exp_b.tlast);
                        data_errors++;
                    end
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // AXI4-Lite Master BFMs (supports arbitrary AW/W skew & BREADY/RREADY stalls)
    // -------------------------------------------------------------------------
    task automatic axi_write(
        input logic [5:0]  addr,
        input logic [31:0] data,
        input logic [3:0]  strb         = 4'hF,
        input int          aw_delay     = 0,
        input int          w_delay      = 0,
        input int          bready_delay = 0
    );
        fork
            begin : aw_ch
                repeat (aw_delay) @(posedge aclk);
                s_axi_awaddr  <= addr;
                s_axi_awprot  <= 3'b000;
                s_axi_awvalid <= 1'b1;
                do @(posedge aclk); while (!s_axi_awready);
                s_axi_awvalid <= 1'b0;
            end
            begin : w_ch
                repeat (w_delay) @(posedge aclk);
                s_axi_wdata  <= data;
                s_axi_wstrb  <= strb;
                s_axi_wvalid <= 1'b1;
                do @(posedge aclk); while (!s_axi_wready);
                s_axi_wvalid <= 1'b0;
            end
        join

        s_axi_bready <= (bready_delay == 0) ? 1'b1 : 1'b0;
        while (!s_axi_bvalid) @(posedge aclk);
        if (bready_delay > 0) begin
            repeat (bready_delay) begin
                @(posedge aclk);
                if (!s_axi_bvalid) begin
                    $error("[%0t] AXI-LITE VIOLATION: bvalid dropped before bready!", $time);
                    axi_errors++;
                end
            end
            s_axi_bready <= 1'b1;
            @(posedge aclk);
        end
        if (s_axi_bresp !== 2'b00) begin
            $error("[%0t] AXI-LITE BRESP ERROR @ 0x%02h: got %b", $time, addr, s_axi_bresp);
            axi_errors++;
        end
        s_axi_bready <= 1'b0;
    endtask

    task automatic axi_read(
        input  logic [5:0]  addr,
        output logic [31:0] data,
        input  int          rready_delay = 0
    );
        logic [31:0] held_rdata;

        s_axi_araddr  <= addr;
        s_axi_arprot  <= 3'b000;
        s_axi_arvalid <= 1'b1;
        do @(posedge aclk); while (!s_axi_arready);
        s_axi_arvalid <= 1'b0;

        s_axi_rready <= (rready_delay == 0) ? 1'b1 : 1'b0;
        while (!s_axi_rvalid) @(posedge aclk);
        if (rready_delay > 0) begin
            held_rdata = s_axi_rdata;
            repeat (rready_delay) begin
                @(posedge aclk);
                if (!s_axi_rvalid || s_axi_rdata !== held_rdata) begin
                    $error("[%0t] AXI-LITE VIOLATION: rvalid/rdata changed while rready=0!", $time);
                    axi_errors++;
                end
            end
            s_axi_rready <= 1'b1;
            @(posedge aclk);
        end
        data = s_axi_rdata;
        if (s_axi_rresp !== 2'b00) begin
            $error("[%0t] AXI-LITE RRESP ERROR @ 0x%02h: got %b", $time, addr, s_axi_rresp);
            axi_errors++;
        end
        s_axi_rready <= 1'b0;
    endtask

    task automatic axi_expect(
        input logic [5:0]  addr,
        input logic [31:0] expected,
        input string       label,
        input int          rready_delay = 0
    );
        logic [31:0] got;
        axi_read(addr, got, rready_delay);
        if (got !== expected) begin
            $error("[%0t] REG MISMATCH (%s @ 0x%02h): got 0x%08h, exp 0x%08h",
                   $time, label, addr, got, expected);
            axi_errors++;
        end
    endtask

    // Program all config registers over AXI-Lite, then arm REG_CTRL (matches spec_cap_arm())
    task automatic axi_arm_capture(
        input bit           one_shot,
        input logic [1:0]   ch_mode,
        input logic [127:0] mask,
        input logic [23:0]  pkt_frames,
        input logic [23:0]  burst_frames,
        input logic [23:0]  skip_frames
    );
        logic [31:0] ctrl_word;
        axi_write(REG_BIN_MASK_0,   mask[31:0]);
        axi_write(REG_BIN_MASK_1,   mask[63:32]);
        axi_write(REG_BIN_MASK_2,   mask[95:64]);
        axi_write(REG_BIN_MASK_3,   mask[127:96]);
        axi_write(REG_PKT_FRAMES,   {8'd0, pkt_frames});
        axi_write(REG_BURST_FRAMES, {8'd0, burst_frames});
        axi_write(REG_SKIP_FRAMES,  {8'd0, skip_frames});

        ctrl_word = 32'h0000_0011 | ({30'd0, one_shot, 1'b0}) | ({28'd0, ch_mode, 2'b00});
        axi_write(REG_CTRL, ctrl_word);
    endtask

    // -------------------------------------------------------------------------
    // Stream Data Generators & Behavioral Predictor
    // -------------------------------------------------------------------------
    function automatic logic [31:0] make_ch1_iq(input int frame_id, input int b);
        return {8'h10, b[7:0], frame_id[15:0]};
    endfunction

    function automatic logic [31:0] make_ch2_iq(input int frame_id, input int b);
        return {8'h20, b[7:0], ~frame_id[15:0]};
    endfunction

    task automatic predict_frame(
        input int           frame_id,
        input logic [127:0] mask,
        input logic [1:0]   ch_mode,
        input bit           tlast_on_frame
    );
        int          b;
        int          last_b;
        bit          have_lo;
        logic [31:0] lo_word;
        out_beat_t   beat;

        last_b = -1;
        for (b = 0; b < NUM_BINS; b++) begin
            if (mask[b]) last_b = b;
        end
        if (last_b < 0) return;

        have_lo = 1'b0;
        lo_word = 32'd0;

        for (b = 0; b < NUM_BINS; b++) begin
            if (mask[b]) begin
                bit is_last_b;
                is_last_b = (b == last_b);
                if (ch_mode == 2'b00 || ch_mode == 2'b11) begin
                    beat.tdata = {make_ch2_iq(frame_id, b), make_ch1_iq(frame_id, b)};
                    beat.tkeep = 8'hFF;
                    beat.tlast = tlast_on_frame && is_last_b;
                    exp_q.push_back(beat);
                end else begin
                    logic [31:0] iq_w;
                    iq_w = (ch_mode == 2'b10) ? make_ch2_iq(frame_id, b) : make_ch1_iq(frame_id, b);
                    if (!have_lo) begin
                        if (is_last_b) begin
                            beat.tdata = {32'd0, iq_w};
                            beat.tkeep = 8'h0F;
                            beat.tlast = tlast_on_frame;
                            exp_q.push_back(beat);
                        end else begin
                            lo_word = iq_w;
                            have_lo = 1'b1;
                        end
                    end else begin
                        beat.tdata = {iq_w, lo_word};
                        beat.tkeep = 8'hFF;
                        beat.tlast = tlast_on_frame && is_last_b;
                        exp_q.push_back(beat);
                        have_lo = 1'b0;
                    end
                end
            end
        end
    endtask

    task automatic send_bin_range(
        input int frame_id,
        input int b_start,
        input int b_end,
        input int max_idle_gaps = 0
    );
        int b;
        int gap;
        for (b = b_start; b <= b_end; b++) begin
            if (max_idle_gaps > 0 && ($urandom_range(0, 2) == 0)) begin
                gap = $urandom_range(1, max_idle_gaps);
                s_axis_tvalid <= 1'b0;
                repeat (gap) @(posedge aclk);
            end
            s_axis_tdata  <= {make_ch2_iq(frame_id, b), make_ch1_iq(frame_id, b)};
            s_axis_tuser  <= b[7:0];
            s_axis_tlast  <= (b == (NUM_BINS - 1));
            s_axis_tvalid <= 1'b1;
            do @(posedge aclk); while (!s_axis_tready);
        end
        s_axis_tvalid <= 1'b0;
    endtask

    task automatic apply_reset();
        rand_tready_en = 1'b0;
        s_axi_awaddr   = 6'd0;
        s_axi_awprot   = 3'd0;
        s_axi_awvalid  = 1'b0;
        s_axi_wdata    = 32'd0;
        s_axi_wstrb    = 4'd0;
        s_axi_wvalid   = 1'b0;
        s_axi_bready   = 1'b0;
        s_axi_araddr   = 6'd0;
        s_axi_arprot   = 3'd0;
        s_axi_arvalid  = 1'b0;
        s_axi_rready   = 1'b0;
        s_axis_tdata   = 64'd0;
        s_axis_tuser   = 8'd0;
        s_axis_tlast   = 1'b0;
        s_axis_tvalid  = 1'b0;
        exp_q.delete();

        aresetn = 1'b0;
        repeat (6) @(posedge aclk);
        aresetn = 1'b1;
        repeat (2) @(posedge aclk);
    endtask

    task automatic wait_drain(input int max_cycles = 2000);
        int w;
        w = 0;
        rand_tready_en = 1'b0;
        while ((exp_q.size() > 0 || m_axis_tvalid) && w < max_cycles) begin
            @(posedge aclk);
            w++;
        end
        if (exp_q.size() > 0) begin
            $error("[%0t] DRAIN TIMEOUT: %0d beats still pending!", $time, exp_q.size());
            data_errors++;
        end
    endtask

    // -------------------------------------------------------------------------
    // Main Test Suite
    // -------------------------------------------------------------------------
    initial begin
        logic [127:0] mask_all;
        logic [127:0] mask_wrap64;
        logic [31:0]  rdata;
        int           f;
        int           poll_cnt;

        mask_all    = {128{1'b1}};
        mask_wrap64 = {32'hFFFF_FFFF, 64'd0, 32'hFFFF_FFFF}; // bins 96..127 and 0..31

        total_beats_checked = 0;
        total_pkts_checked  = 0;
        axi_errors          = 0;
        data_errors         = 0;
        axis_proto_errors   = 0;
        rand_tready_en      = 1'b0;
        tready_pct          = 100;

        $display("======================================================================");
        $display(" Starting tb_axis_spectrum_capture_axi");
        $display("======================================================================");

        // =====================================================================
        // TEST 1: Reset Defaults, REG_ID, R/W Sweep, Partial WSTRB, RO Immunity
        // =====================================================================
        $display("[TEST 1] Reset defaults, REG_ID, R/W registers, WSTRB, and RO protection...");
        apply_reset();

        axi_expect(REG_ID,           EXPECTED_ID, "REG_ID reset");
        axi_expect(REG_CTRL,         32'h0000_0000, "REG_CTRL reset");
        axi_expect(REG_PKT_FRAMES,   32'h0000_0001, "REG_PKT_FRAMES reset");
        axi_expect(REG_BURST_FRAMES, 32'h0000_0000, "REG_BURST_FRAMES reset");
        axi_expect(REG_SKIP_FRAMES,  32'h0000_0000, "REG_SKIP_FRAMES reset");
        axi_expect(REG_STATUS,       32'h0000_0000, "REG_STATUS reset");

        // Full R/W test on mask & frame count registers
        axi_write(REG_BIN_MASK_0,   32'hA5A5_1234);
        axi_write(REG_BIN_MASK_1,   32'hDEAD_BEEF);
        axi_write(REG_BIN_MASK_2,   32'hCAFE_BABE);
        axi_write(REG_BIN_MASK_3,   32'h0123_4567);
        axi_write(REG_PKT_FRAMES,   32'hFF12_3456); // Upper 8 bits must read back 0
        axi_write(REG_BURST_FRAMES, 32'hAA65_4321);
        axi_write(REG_SKIP_FRAMES,  32'h5500_0789);

        axi_expect(REG_BIN_MASK_0,   32'hA5A5_1234, "MASK_0 rw");
        axi_expect(REG_BIN_MASK_1,   32'hDEAD_BEEF, "MASK_1 rw");
        axi_expect(REG_BIN_MASK_2,   32'hCAFE_BABE, "MASK_2 rw");
        axi_expect(REG_BIN_MASK_3,   32'h0123_4567, "MASK_3 rw");
        axi_expect(REG_PKT_FRAMES,   32'h0012_3456, "PKT_FRAMES 24b mask");
        axi_expect(REG_BURST_FRAMES, 32'h0065_4321, "BURST_FRAMES 24b mask");
        axi_expect(REG_SKIP_FRAMES,  32'h0000_0789, "SKIP_FRAMES 24b mask");

        // Partial WSTRB test: overwrite only bytes 1 and 2 of REG_BIN_MASK_0
        axi_write(REG_BIN_MASK_0, 32'hFFFF_9988, 4'b0110);
        axi_expect(REG_BIN_MASK_0, 32'hA5FF_9934, "MASK_0 partial WSTRB=0110");

        // RO protection & unmapped address check
        axi_write(REG_ID,     32'h0000_0000);
        axi_write(REG_STATUS, 32'hFFFF_FFFF);
        axi_write(6'h3C,      32'h1234_5678);
        axi_expect(REG_ID,     EXPECTED_ID,   "REG_ID RO immunity");
        axi_expect(REG_STATUS, 32'h0000_0000, "REG_STATUS RO immunity");
        axi_expect(6'h3C,      32'h0000_0000, "Unmapped read returns 0");

        // =====================================================================
        // TEST 2: AXI4-Lite Handshake Skew (AW-before-W, W-before-AW, Stalls)
        // =====================================================================
        $display("[TEST 2] AXI4-Lite ordering (AW-first, W-first) & stalled BREADY/RREADY...");
        // AW arrives 3 cycles before W, BREADY stalled 3 cycles
        axi_write(REG_BIN_MASK_0, 32'h1122_3344, 4'hF, 0, 3, 3);
        axi_expect(REG_BIN_MASK_0, 32'h1122_3344, "AW-before-W + BREADY stall", 3);

        // W arrives 4 cycles before AW, BREADY stalled 2 cycles
        axi_write(REG_BIN_MASK_1, 32'h5566_7788, 4'hF, 4, 0, 2);
        axi_expect(REG_BIN_MASK_1, 32'h5566_7788, "W-before-AW + RREADY stall", 4);

        // =====================================================================
        // TEST 3: Option 1 (Deep DDR3 One-Shot Snapshot) Controlled via AXI-Lite
        // =====================================================================
        $display("[TEST 3] Option 1: One-Shot Dual-Ch 128-bin (K=4, P=2) via AXI-Lite...");
        apply_reset();

        // Send partial frame 0 before arming -> verifies SOF alignment after AXI-Lite enable
        send_bin_range(0, 0, 19, 0);
        axi_arm_capture(1'b1, 2'b00, mask_all, 24'd2, 24'd4, 24'd0);
        // Verify clear_drop bit [4] auto-cleared on readback (ctrl should read 0x03)
        axi_expect(REG_CTRL, 32'h0000_0003, "REG_CTRL auto-clear bit 4");

        // Finish frame 0 (discarded by S_WAIT_SOF), then send 4 captured frames + 2 extra
        send_bin_range(0, 20, 127, 0);
        for (f = 1; f <= 4; f++) begin
            predict_frame(f, mask_all, 2'b00, (f == 2) || (f == 4));
            send_bin_range(f, 0, 127, 0);
        end
        send_bin_range(5, 0, 127, 0);
        wait_drain();

        // Poll REG_STATUS over AXI-Lite: expect done=1, busy=0, drop=0, frames=4
        axi_read(REG_STATUS, rdata);
        if (rdata[0] !== 1'b0 || rdata[1] !== 1'b1 || rdata[2] !== 1'b0 || rdata[31:8] !== 24'd4) begin
            $error("TEST 3 STATUS ERROR: got 0x%08h (busy=%b done=%b drop=%b frames=%0d)",
                   rdata, rdata[0], rdata[1], rdata[2], rdata[31:8]);
            axi_errors++;
        end

        // Clear enable over AXI-Lite and verify clean return to IDLE
        axi_write(REG_CTRL, 32'h0000_0000);
        repeat (2) @(posedge aclk);
        axi_read(REG_STATUS, rdata);
        if (rdata[1:0] !== 2'b00) begin
            $error("TEST 3 IDLE ERROR: expected busy=0 done=0, got status=0x%08h", rdata);
            axi_errors++;
        end

        // =====================================================================
        // TEST 4: Option 3A (64-Bin Dual-Ch Wrapped) + Mid-Run Rewrite Isolation
        // =====================================================================
        $display("[TEST 4] Option 3A: 64-Bin Dual-Ch (P=2, 1024 B) + mid-run AXI rewrite check...");
        apply_reset();

        axi_arm_capture(1'b0, 2'b00, mask_wrap64, 24'd2, 24'd0, 24'd0);

        for (f = 10; f < 14; f++) begin
            predict_frame(f, mask_wrap64, 2'b00, ((f - 10) % 2) == 1);
            send_bin_range(f, 0, 127, 0);

            // Mid-run rewrite test: change mask & pkt_frames while S_CAPTURE is active!
            // Active run MUST stay locked to originally latched mask_wrap64 and P=2.
            if (f == 11) begin
                axi_write(REG_BIN_MASK_0, 32'h0000_0001);
                axi_write(REG_PKT_FRAMES, 32'd99);
            end
        end

        // Mid-packet clean stop via AXI-Lite: disable during frame 14 -> must finish 14 & 15
        predict_frame(14, mask_wrap64, 2'b00, 1'b0);
        predict_frame(15, mask_wrap64, 2'b00, 1'b1);
        send_bin_range(14, 0, 15, 0);
        axi_write(REG_CTRL, 32'h0000_0000);
        send_bin_range(14, 16, 127, 0);
        send_bin_range(15, 0, 127, 0);
        send_bin_range(16, 0, 127, 0); // Must be ignored
        wait_drain();

        // Confirm shadow writes from frame 11 persisted for readback
        axi_expect(REG_BIN_MASK_0, 32'h0000_0001, "Mid-run shadow MASK_0");
        axi_expect(REG_PKT_FRAMES, 32'd99,        "Mid-run shadow PKT_FRAMES");

        // =====================================================================
        // TEST 5: Option 3B (128-Bin Single-Ch) + Backpressure + Live AXI Polling
        // =====================================================================
        $display("[TEST 5] Option 3B: 128-Bin Single-Ch (Ch1 & Ch2) + 35%% TREADY + live AXI poll...");
        apply_reset();

        rand_tready_en = 1'b1;
        tready_pct     = 35;

        // 5a: Ch1-only, all 128 bins, P=2 -> 128 beats (1024 B/pkt)
        axi_arm_capture(1'b0, 2'b01, mask_all, 24'd2, 24'd0, 24'd0);

        fork
            begin : stream_ch1
                for (int k = 30; k < 36; k++) begin
                    predict_frame(k, mask_all, 2'b01, ((k - 30) % 2) == 1);
                    send_bin_range(k, 0, 127, 2);
                end
            end
            begin : poll_status_live
                logic [31:0] st;
                poll_cnt = 0;
                repeat (12) begin
                    repeat (45) @(posedge aclk);
                    axi_read(REG_STATUS, st, 1);
                    poll_cnt++;
                end
            end
        join

        axi_write(REG_CTRL, 32'h0000_0000);
        wait_drain(4000);

        // 5b: Ch2-only, all 128 bins, P=2 -> 128 beats (1024 B/pkt)
        rand_tready_en = 1'b1;
        tready_pct     = 35;
        axi_arm_capture(1'b0, 2'b10, mask_all, 24'd2, 24'd0, 24'd0);

        for (f = 40; f < 44; f++) begin
            predict_frame(f, mask_all, 2'b10, ((f - 40) % 2) == 1);
            send_bin_range(f, 0, 127, 2);
        end
        axi_write(REG_CTRL, 32'h0000_0000);
        wait_drain(4000);

        // =====================================================================
        // TEST 6: Option 2 (Periodic K=2 / M=2 Bursts) via AXI-Lite
        // =====================================================================
        $display("[TEST 6] Option 2: Periodic K=2 / M=2 Dual-Ch bursts via AXI-Lite...");
        apply_reset();

        axi_arm_capture(1'b0, 2'b00, mask_all, 24'd1, 24'd2, 24'd2);

        // Frames [0,1] keep, [2,3] skip, [4,5] keep, [6,7] skip
        for (f = 0; f < 8; f++) begin
            if ((f % 4) < 2) begin
                predict_frame(f, mask_all, 2'b00, 1'b1);
            end
            send_bin_range(f, 0, 127, 0);
        end
        axi_write(REG_CTRL, 32'h0000_0000);
        wait_drain();

        axi_read(REG_STATUS, rdata);
        if (rdata[31:8] !== 24'd4 || rdata[0] !== 1'b0) begin
            $error("TEST 6 STATUS ERROR: exp 4 captured frames & busy=0, got status=0x%08h", rdata);
            axi_errors++;
        end

        // =====================================================================
        // Final Summary
        // =====================================================================
        $display("======================================================================");
        $display(" TB SUMMARY: Beats=%0d | Packets=%0d | AXI-Lite Err=%0d | Data Err=%0d | AXI-S Err=%0d",
                 total_beats_checked, total_pkts_checked, axi_errors, data_errors, axis_proto_errors);
        if (axi_errors == 0 && data_errors == 0 && axis_proto_errors == 0) begin
            $display(" RESULT: PASS");
        end else begin
            $display(" RESULT: FAIL");
        end
        $display("======================================================================");
        $finish;
    end

endmodule
