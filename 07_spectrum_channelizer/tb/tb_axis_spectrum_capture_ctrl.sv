`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/05/2026 04:16:01 PM
// Design Name: 
// Module Name: tb_axis_spectrum_capture_ctrl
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
// Testbench: tb_axis_spectrum_capture_ctrl
// Tests    :
//   1. Option 1 (Deep DDR3 One-Shot): mid-frame enable SOF alignment, non-divisible
//      K=5 / P=2 packets (2+2+1), status_done drain check, post-DONE quiet check
//   2. Option 3A (64-Bin Dual-Ch): both wrapped (0..31 + 96..127) and low-half
//      (0..63, testing TLAST on bin 63 != 127) + clean mid-packet stop
//   3. Option 3B (128-Bin Single-Ch): Ch1-only & Ch2-only 2:1 packing (1024 B/pkt)
//   4. Odd Bin-Count TKEEP Check: 5 bins Single-Ch -> TKEEP = 8'hFF, 8'hFF, 8'h0F
//   5. Option 2 (Periodic K=2 / M=3 Bursts): verifies exact kept vs skipped frames
//   6. Heavy Backpressure Stress: 35% m_axis_tready + random s_axis bubbles
//////////////////////////////////////////////////////////////////////////////////

module tb_axis_spectrum_capture_ctrl;

    localparam real CLK_PERIOD = 8.138; // 122.88 MHz
    localparam int  NUM_BINS   = 128;

    // -------------------------------------------------------------------------
    // DUT Signals
    // -------------------------------------------------------------------------
    logic         aclk;
    logic         aresetn;

    logic         cfg_enable;
    logic         cfg_one_shot;
    logic [1:0]   cfg_ch_mode;
    logic [127:0] cfg_bin_mask;
    logic [23:0]  cfg_pkt_frames;
    logic [23:0]  cfg_burst_frames;
    logic [23:0]  cfg_skip_frames;
    logic         cfg_clear_drop;

    logic         status_busy;
    logic         status_done;
    logic         status_drop_sticky;
    logic [23:0]  status_frames_captured;

    logic [63:0]  s_axis_tdata;
    logic [7:0]   s_axis_tuser;
    logic         s_axis_tlast;
    logic         s_axis_tvalid;
    logic         s_axis_tready;

    logic [63:0]  m_axis_tdata;
    logic [7:0]   m_axis_tkeep;
    logic         m_axis_tlast;
    logic         m_axis_tvalid;
    logic         m_axis_tready;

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
    int data_errors;
    int proto_errors;

    bit rand_tready_en;
    int tready_pct;

    // -------------------------------------------------------------------------
    // DUT Instantiation
    // -------------------------------------------------------------------------
    axis_spectrum_capture_ctrl #(
        .DROP_ON_FULL(0)
    ) dut (
        .aclk                   (aclk),
        .aresetn                (aresetn),
        .cfg_enable             (cfg_enable),
        .cfg_one_shot           (cfg_one_shot),
        .cfg_ch_mode            (cfg_ch_mode),
        .cfg_bin_mask           (cfg_bin_mask),
        .cfg_pkt_frames         (cfg_pkt_frames),
        .cfg_burst_frames       (cfg_burst_frames),
        .cfg_skip_frames        (cfg_skip_frames),
        .cfg_clear_drop         (cfg_clear_drop),
        .status_busy            (status_busy),
        .status_done            (status_done),
        .status_drop_sticky     (status_drop_sticky),
        .status_frames_captured (status_frames_captured),
        .s_axis_tdata           (s_axis_tdata),
        .s_axis_tuser           (s_axis_tuser),
        .s_axis_tlast           (s_axis_tlast),
        .s_axis_tvalid          (s_axis_tvalid),
        .s_axis_tready          (s_axis_tready),
        .m_axis_tdata           (m_axis_tdata),
        .m_axis_tkeep           (m_axis_tkeep),
        .m_axis_tlast           (m_axis_tlast),
        .m_axis_tvalid          (m_axis_tvalid),
        .m_axis_tready          (m_axis_tready)
    );

    // -------------------------------------------------------------------------
    // Clock Generator
    // -------------------------------------------------------------------------
    initial aclk = 1'b0;
    always #(CLK_PERIOD / 2.0) aclk = ~aclk;

    // -------------------------------------------------------------------------
    // Downstream TREADY Driver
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
    // Output Scoreboard & Strict AXI4-Stream Hold-Rule Monitor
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
            // 1. AXI4-Stream stability rule: while stalled, valid/data/keep/last MUST NOT change
            if (prev_stalled) begin
                if (!m_axis_tvalid) begin
                    $error("[%0t] AXI-S VIOLATION: m_axis_tvalid dropped while stalled!", $time);
                    proto_errors++;
                end
                if (m_axis_tdata !== held_tdata ||
                    m_axis_tkeep !== held_tkeep ||
                    m_axis_tlast !== held_tlast) begin
                    $error("[%0t] AXI-S VIOLATION: payload changed while stalled! Got (%h,%h,%b) exp (%h,%h,%b)",
                           $time, m_axis_tdata, m_axis_tkeep, m_axis_tlast,
                           held_tdata, held_tkeep, held_tlast);
                    proto_errors++;
                end
            end

            prev_stalled <= (m_axis_tvalid && !m_axis_tready);
            held_tdata   <= m_axis_tdata;
            held_tkeep   <= m_axis_tkeep;
            held_tlast   <= m_axis_tlast;

            // 2. Scoreboard verification on accepted output beat
            if (m_axis_tvalid && m_axis_tready) begin
                if (exp_q.size() == 0) begin
                    $error("[%0t] UNEXPECTED OUTPUT BEAT: data=%016h keep=%02h last=%b",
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
                        $error("[%0t] DATA MISMATCH (beat #%0d): got (%016h, keep=%02h, last=%b) | exp (%016h, keep=%02h, last=%b)",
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
    // Helper Functions: Deterministic Tagged I/Q Words & Independent Predictor
    // -------------------------------------------------------------------------
    function automatic logic [31:0] make_ch1_iq(input int frame_id, input int b);
        logic [15:0] i_val;
        logic [15:0] q_val;
        i_val = frame_id[15:0];
        q_val = {8'h10, b[7:0]};
        return {q_val, i_val};
    endfunction

    function automatic logic [31:0] make_ch2_iq(input int frame_id, input int b);
        logic [15:0] i_val;
        logic [15:0] q_val;
        i_val = ~frame_id[15:0];
        q_val = {8'h20, b[7:0]};
        return {q_val, i_val};
    endfunction

    // Independent behavioral predictor for one captured frame
    task automatic predict_frame(
        input int           frame_id,
        input logic [127:0] mask,
        input logic [1:0]   ch_mode,
        input bit           tlast_on_frame
    );
        int        last_b;
        bit        have_lo;
        logic [31:0] lo_word;
        out_beat_t beat;
        int        b;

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

    // -------------------------------------------------------------------------
    // Stimulus Tasks
    // -------------------------------------------------------------------------
    task automatic apply_reset();
        rand_tready_en   = 1'b0;
        cfg_enable       = 1'b0;
        cfg_one_shot     = 1'b0;
        cfg_ch_mode      = 2'b00;
        cfg_bin_mask     = 128'd0;
        cfg_pkt_frames   = 24'd1;
        cfg_burst_frames = 24'd0;
        cfg_skip_frames  = 24'd0;
        cfg_clear_drop   = 1'b0;
        s_axis_tdata     = 64'd0;
        s_axis_tuser     = 8'd0;
        s_axis_tlast     = 1'b0;
        s_axis_tvalid    = 1'b0;
        exp_q.delete();

        aresetn = 1'b0;
        repeat (6) @(posedge aclk);
        aresetn = 1'b1;
        repeat (2) @(posedge aclk);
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

            do begin
                @(posedge aclk);
            end while (!s_axis_tready);
        end
        s_axis_tvalid <= 1'b0;
    endtask

    task automatic wait_drain(input int max_cycles = 500);
        int w;
        w = 0;
        rand_tready_en = 1'b0;
        while ((exp_q.size() > 0 || m_axis_tvalid) && w < max_cycles) begin
            @(posedge aclk);
            w++;
        end
        if (exp_q.size() > 0) begin
            $error("[%0t] DRAIN TIMEOUT: %0d expected beats still pending!", $time, exp_q.size());
            data_errors++;
        end
    endtask

    // -------------------------------------------------------------------------
    // Main Test Suite
    // -------------------------------------------------------------------------
    initial begin
        logic [127:0] mask_wrap64;
        logic [127:0] mask_low64;
        logic [127:0] mask_odd5;
        int f;

        total_beats_checked = 0;
        total_pkts_checked  = 0;
        data_errors         = 0;
        proto_errors        = 0;
        rand_tready_en      = 1'b0;
        tready_pct          = 100;

        // 64 bins wrapped across DC: bins 0..31 and bins 96..127
        mask_wrap64 = {32'hFFFF_FFFF, 64'd0, 32'hFFFF_FFFF};
        // 64 bins on lower half only: bins 0..63 (tests TLAST on bin 63 != 127)
        mask_low64  = {64'd0, 64'hFFFF_FFFF_FFFF_FFFF};
        // 5 bins: bins 10..14 (tests odd bin count TKEEP = 8'h0F)
        mask_odd5   = (128'h1F << 10);

        $display("======================================================================");
        $display(" Starting tb_axis_spectrum_capture_ctrl");
        $display("======================================================================");

        // =====================================================================
        // TEST 1: Option 1 (Deep DDR3 One-Shot) + Mid-Frame Enable SOF Align
        // =====================================================================
        $display("[TEST 1] Option 1: One-Shot Dual-Ch 128-bin (K=5, P=2 -> 2+2+1 pkts)...");
        apply_reset();

        cfg_one_shot     = 1'b1;
        cfg_ch_mode      = 2'b00;
        cfg_bin_mask     = {128{1'b1}};
        cfg_pkt_frames   = 24'd2;
        cfg_burst_frames = 24'd5;
        cfg_skip_frames  = 24'd0;

        // Send partial frame 0 (bins 0..36) while disabled, then assert cfg_enable mid-frame!
        send_bin_range(0, 0, 36, 0);
        cfg_enable = 1'b1;
        // Remaining bins 37..127 of frame 0 must be discarded by S_WAIT_SOF
        send_bin_range(0, 37, 127, 0);

        // Frames 1..5 are captured (TLAST on frame 2, frame 4, and final frame 5)
        for (f = 1; f <= 5; f++) begin
            predict_frame(f, cfg_bin_mask, cfg_ch_mode, (f == 2) || (f == 4) || (f == 5));
            send_bin_range(f, 0, 127, 0);
        end

        // Send 2 extra frames after K=5; DUT must be in S_DONE and emit nothing
        send_bin_range(6, 0, 127, 0);
        send_bin_range(7, 0, 127, 0);
        wait_drain();

        if (!status_done || status_frames_captured != 24'd5) begin
            $error("TEST 1 ERROR: status_done=%b (exp 1), frames_captured=%0d (exp 5)",
                   status_done, status_frames_captured);
            data_errors++;
        end
        cfg_enable = 1'b0;
        repeat (3) @(posedge aclk);
        if (status_done || status_busy) begin
            $error("TEST 1 ERROR: DUT did not return to IDLE after cfg_enable=0");
            data_errors++;
        end

        // =====================================================================
        // TEST 2: Option 3A (Continuous 64-Bin Dual-Ch, Wrapped & Low-Half)
        // =====================================================================
        $display("[TEST 2] Option 3A: Continuous 64-Bin Dual-Ch (wrapped & bins 0..63)...");
        apply_reset();

        // 2a: Wrapped 64 bins (0..31 and 96..127), P=2 frames/pkt (1024 B)
        cfg_one_shot     = 1'b0;
        cfg_ch_mode      = 2'b00;
        cfg_bin_mask     = mask_wrap64;
        cfg_pkt_frames   = 24'd2;
        cfg_burst_frames = 24'd0;
        cfg_skip_frames  = 24'd0;
        cfg_enable       = 1'b1;
        repeat (2) @(posedge aclk);

        for (f = 10; f < 14; f++) begin
            predict_frame(f, mask_wrap64, 2'b00, ((f - 10) % 2) == 1);
            send_bin_range(f, 0, 127, 0);
        end
        // Drop cfg_enable mid-packet (during frame 14) -> must finish frame 14 AND 15 cleanly!
        predict_frame(14, mask_wrap64, 2'b00, 1'b0);
        predict_frame(15, mask_wrap64, 2'b00, 1'b1);
        send_bin_range(14, 0, 20, 0);
        cfg_enable = 1'b0;
        send_bin_range(14, 21, 127, 0);
        send_bin_range(15, 0, 127, 0);
        // Frame 16 must be ignored
        send_bin_range(16, 0, 127, 0);
        wait_drain();

        // 2b: Low-half 64 bins (0..63) -> TLAST MUST fire on bin 63, not bin 127!
        cfg_bin_mask = mask_low64;
        cfg_enable   = 1'b1;
        repeat (2) @(posedge aclk);

        for (f = 20; f < 24; f++) begin
            predict_frame(f, mask_low64, 2'b00, ((f - 20) % 2) == 1);
            send_bin_range(f, 0, 127, 0);
        end
        cfg_enable = 1'b0;
        // Wait for clean return to IDLE (already ended on pkt boundary)
        repeat (2) @(posedge aclk);
        wait_drain();

        // =====================================================================
        // TEST 3: Option 3B (Continuous 128-Bin Single-Ch, Ch1 & Ch2 2:1 Pack)
        // =====================================================================
        $display("[TEST 3] Option 3B: Continuous 128-Bin Single-Ch (Ch1 & Ch2 2:1 packing)...");
        apply_reset();

        // 3a: Ch1-only, all 128 bins, P=2 -> 128 beats (1024 B) per packet
        cfg_one_shot   = 1'b0;
        cfg_ch_mode    = 2'b01;
        cfg_bin_mask   = {128{1'b1}};
        cfg_pkt_frames = 24'd2;
        cfg_enable     = 1'b1;
        repeat (2) @(posedge aclk);

        for (f = 30; f < 34; f++) begin
            predict_frame(f, cfg_bin_mask, 2'b01, ((f - 30) % 2) == 1);
            send_bin_range(f, 0, 127, 0);
        end
        cfg_enable = 1'b0;
        wait_drain();

        // 3b: Ch2-only, all 128 bins, P=2
        cfg_ch_mode = 2'b10;
        cfg_enable  = 1'b1;
        repeat (2) @(posedge aclk);

        for (f = 40; f < 44; f++) begin
            predict_frame(f, cfg_bin_mask, 2'b10, ((f - 40) % 2) == 1);
            send_bin_range(f, 0, 127, 0);
        end
        cfg_enable = 1'b0;
        wait_drain();

        // =====================================================================
        // TEST 4: Odd Enabled Bin Count (5 bins Single-Ch -> TKEEP = 8'h0F)
        // =====================================================================
        $display("[TEST 4] Single-Ch odd bin count (5 bins -> TKEEP=8'hFF, 8'hFF, 8'h0F)...");
        apply_reset();

        cfg_ch_mode    = 2'b01;
        cfg_bin_mask   = mask_odd5;
        cfg_pkt_frames = 24'd1;
        cfg_enable     = 1'b1;
        repeat (2) @(posedge aclk);

        for (f = 50; f < 53; f++) begin
            predict_frame(f, mask_odd5, 2'b01, 1'b1);
            send_bin_range(f, 0, 127, 0);
        end
        cfg_enable = 1'b0;
        wait_drain();

        // =====================================================================
        // TEST 5: Option 2 (Periodic K=2 Active / M=3 Skipped Bursts)
        // =====================================================================
        $display("[TEST 5] Option 2: Periodic K=2 / M=3 Dual-Ch 128-bin bursts...");
        apply_reset();

        cfg_one_shot     = 1'b0;
        cfg_ch_mode      = 2'b00;
        cfg_bin_mask     = {128{1'b1}};
        cfg_pkt_frames   = 24'd1;
        cfg_burst_frames = 24'd2;
        cfg_skip_frames  = 24'd3;
        cfg_enable       = 1'b1;
        repeat (2) @(posedge aclk);

        // Stream 12 frames: keep [0,1], skip [2,3,4], keep [5,6], skip [7,8,9], keep [10,11]
        for (f = 0; f < 12; f++) begin
            if ((f % 5) < 2) begin
                predict_frame(f, cfg_bin_mask, 2'b00, 1'b1);
            end
            send_bin_range(f, 0, 127, 0);
        end
        cfg_enable = 1'b0;
        wait_drain();

        // =====================================================================
        // TEST 6: Heavy Randomized Backpressure (35% TREADY) + Upstream Bubbles
        // =====================================================================
        $display("[TEST 6] Heavy backpressure stress (35%% m_axis_tready + s_axis bubbles)...");
        apply_reset();

        rand_tready_en   = 1'b1;
        tready_pct       = 35;

        // 6a: Option 3B Single-Ch 128-bin
        cfg_one_shot     = 1'b0;
        cfg_ch_mode      = 2'b01;
        cfg_bin_mask     = {128{1'b1}};
        cfg_pkt_frames   = 24'd2;
        cfg_burst_frames = 24'd0;
        cfg_skip_frames  = 24'd0;
        cfg_enable       = 1'b1;
        repeat (2) @(posedge aclk);

        for (f = 100; f < 108; f++) begin
            predict_frame(f, cfg_bin_mask, 2'b01, ((f - 100) % 2) == 1);
            send_bin_range(f, 0, 127, 3);
        end
        cfg_enable = 1'b0;
        wait_drain(4000);

        // 6b: Option 3A Dual-Ch 64-bin wrapped
        rand_tready_en = 1'b1;
        tready_pct     = 35;
        cfg_ch_mode    = 2'b00;
        cfg_bin_mask   = mask_wrap64;
        cfg_pkt_frames = 24'd2;
        cfg_enable     = 1'b1;
        repeat (2) @(posedge aclk);

        for (f = 200; f < 208; f++) begin
            predict_frame(f, mask_wrap64, 2'b00, ((f - 200) % 2) == 1);
            send_bin_range(f, 0, 127, 3);
        end
        cfg_enable = 1'b0;
        wait_drain(4000);

        // =====================================================================
        // Summary
        // =====================================================================
        $display("======================================================================");
        $display(" TB SUMMARY: Beats=%0d | Packets=%0d | Data Errors=%0d | AXI-S Errors=%0d",
                 total_beats_checked, total_pkts_checked, data_errors, proto_errors);
        if (data_errors == 0 && proto_errors == 0 && !status_drop_sticky) begin
            $display(" RESULT: PASS");
        end else begin
            $display(" RESULT: FAIL (drop_sticky=%b)", status_drop_sticky);
        end
        $display("======================================================================");
        $finish;
    end

endmodule