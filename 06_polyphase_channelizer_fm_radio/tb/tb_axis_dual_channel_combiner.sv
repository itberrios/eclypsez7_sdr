`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/01/2026 08:01:34 AM
// Design Name: 
// Module Name: tb_axis_dual_channel_combiner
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


module tb_axis_dual_channel_combiner;

    // -------------------------------------------------------------------------
    // Parameters & Clock
    // -------------------------------------------------------------------------
    localparam integer NUM_BINS    = 128;
    localparam integer DATA_WIDTH  = 16;
    localparam integer TUSER_WIDTH = 8;
    localparam real    CLK_PERIOD  = 8.138; // ~122.88 MHz

    logic                       aclk;
    logic                       aresetn;

    // Channel 1 AXI4-Stream
    logic [DATA_WIDTH-1:0]      s_axis_ch1_tdata;
    logic [TUSER_WIDTH-1:0]     s_axis_ch1_tuser;
    logic                       s_axis_ch1_tlast;
    logic                       s_axis_ch1_tvalid;
    wire                        s_axis_ch1_tready;

    // Channel 2 AXI4-Stream
    logic [DATA_WIDTH-1:0]      s_axis_ch2_tdata;
    logic [TUSER_WIDTH-1:0]     s_axis_ch2_tuser;
    logic                       s_axis_ch2_tlast;
    logic                       s_axis_ch2_tvalid;
    wire                        s_axis_ch2_tready;

    // XFFT Frame Start Pulses
    logic                       ch1_event_frame_started;
    logic                       ch2_event_frame_started;

    // Combined Output AXI4-Stream
    wire  [(2*DATA_WIDTH)-1:0]  m_axis_tdata;
    wire  [TUSER_WIDTH-1:0]     m_axis_tuser;
    wire                        m_axis_tlast;
    wire                        m_axis_tvalid;
    logic                       m_axis_tready;

    // Status Outputs
    wire                        locked;
    wire                        sync_error;
    wire                        frame_start_skew;

    // -------------------------------------------------------------------------
    // DUT Instantiation
    // -------------------------------------------------------------------------
    axis_dual_channel_combiner #(
        .NUM_BINS    (NUM_BINS),
        .DATA_WIDTH  (DATA_WIDTH),
        .TUSER_WIDTH (TUSER_WIDTH)
    ) dut (
        .aclk                    (aclk),
        .aresetn                 (aresetn),
        .s_axis_ch1_tdata        (s_axis_ch1_tdata),
        .s_axis_ch1_tuser        (s_axis_ch1_tuser),
        .s_axis_ch1_tlast        (s_axis_ch1_tlast),
        .s_axis_ch1_tvalid       (s_axis_ch1_tvalid),
        .s_axis_ch1_tready       (s_axis_ch1_tready),
        .s_axis_ch2_tdata        (s_axis_ch2_tdata),
        .s_axis_ch2_tuser        (s_axis_ch2_tuser),
        .s_axis_ch2_tlast        (s_axis_ch2_tlast),
        .s_axis_ch2_tvalid       (s_axis_ch2_tvalid),
        .s_axis_ch2_tready       (s_axis_ch2_tready),
        .ch1_event_frame_started (ch1_event_frame_started),
        .ch2_event_frame_started (ch2_event_frame_started),
        .m_axis_tdata            (m_axis_tdata),
        .m_axis_tuser            (m_axis_tuser),
        .m_axis_tlast            (m_axis_tlast),
        .m_axis_tvalid           (m_axis_tvalid),
        .m_axis_tready           (m_axis_tready),
        .locked                  (locked),
        .sync_error              (sync_error),
        .frame_start_skew        (frame_start_skew)
    );

    // -------------------------------------------------------------------------
    // Clock Generation (122.88 MHz)
    // -------------------------------------------------------------------------
    initial aclk = 1'b0;
    always #(CLK_PERIOD / 2.0) aclk = ~aclk;

    // -------------------------------------------------------------------------
    // Helper Functions for Deterministic Payload Encoding
    // -------------------------------------------------------------------------
    function automatic [15:0] make_payload(
        input [3:0] ch_tag,
        input int   frame_num,
        input int   bin_num
    );
        make_payload = {ch_tag, frame_num[3:0], bin_num[7:0]};
    endfunction

    // -------------------------------------------------------------------------
    // Driver State & Control Knobs
    // -------------------------------------------------------------------------
    bit        drv_enable;
    bit        inject_ch2_bin_glitch;
    int        ch1_valid_pct;
    int        ch2_valid_pct;
    int        out_ready_pct;

    int        ch1_frame, ch1_bin;
    int        ch2_frame, ch2_bin;

    // Channel 1 AXI4-Stream Source Driver
    always_ff @(posedge aclk) begin
        if (!aresetn || !drv_enable) begin
            s_axis_ch1_tvalid <= 1'b0;
            s_axis_ch1_tdata  <= '0;
            s_axis_ch1_tuser  <= '0;
            s_axis_ch1_tlast  <= 1'b0;
        end else begin
            // Advance only if previous beat was accepted or bus was idle
            if (!s_axis_ch1_tvalid || s_axis_ch1_tready) begin
                if ($urandom_range(0, 99) < ch1_valid_pct) begin
                    s_axis_ch1_tvalid <= 1'b1;
                    s_axis_ch1_tdata  <= make_payload(4'h1, ch1_frame, ch1_bin);
                    // Include random bit[7] noise to verify DUT masks [6:0] cleanly
                    s_axis_ch1_tuser  <= {1'($urandom_range(0, 1)), ch1_bin[6:0]};
                    s_axis_ch1_tlast  <= (ch1_bin == NUM_BINS - 1);

                    if (ch1_bin == NUM_BINS - 1) begin
                        ch1_bin   <= 0;
                        ch1_frame <= ch1_frame + 1;
                    end else begin
                        ch1_bin   <= ch1_bin + 1;
                    end
                end else begin
                    s_axis_ch1_tvalid <= 1'b0;
                    s_axis_ch1_tlast  <= 1'b0;
                end
            end
        end
    end

    // Channel 2 AXI4-Stream Source Driver
    always_ff @(posedge aclk) begin
        if (!aresetn || !drv_enable) begin
            s_axis_ch2_tvalid <= 1'b0;
            s_axis_ch2_tdata  <= '0;
            s_axis_ch2_tuser  <= '0;
            s_axis_ch2_tlast  <= 1'b0;
        end else begin
            if (!s_axis_ch2_tvalid || s_axis_ch2_tready) begin
                if ($urandom_range(0, 99) < ch2_valid_pct) begin
                    int driven_bin;
                    driven_bin = inject_ch2_bin_glitch ? ((ch2_bin + 3) % NUM_BINS) : ch2_bin;

                    s_axis_ch2_tvalid <= 1'b1;
                    s_axis_ch2_tdata  <= make_payload(4'h2, ch2_frame, driven_bin);
                    s_axis_ch2_tuser  <= {1'($urandom_range(0, 1)), driven_bin[6:0]};
                    s_axis_ch2_tlast  <= (driven_bin == NUM_BINS - 1);

                    if (ch2_bin == NUM_BINS - 1) begin
                        ch2_bin   <= 0;
                        ch2_frame <= ch2_frame + 1;
                    end else begin
                        ch2_bin   <= ch2_bin + 1;
                    end
                end else begin
                    s_axis_ch2_tvalid <= 1'b0;
                    s_axis_ch2_tlast  <= 1'b0;
                end
            end
        end
    end

    // Downstream Ready (Backpressure) Generator
    always_ff @(posedge aclk) begin
        if (!aresetn) begin
            m_axis_tready <= 1'b0;
        end else begin
            m_axis_tready <= ($urandom_range(0, 99) < out_ready_pct);
        end
    end

    // -------------------------------------------------------------------------
    // Self-Checking Scoreboard & AXI4-Stream Protocol Checker
    // -------------------------------------------------------------------------
    bit                  sb_enable;
    int                  exp_frame;
    int                  exp_bin;
    int                  beats_checked;
    int                  frames_checked;
    int                  error_count;

    // Previous-cycle registers for AXI4-Stream stability check
    logic                prev_valid;
    logic                prev_ready;
    logic [31:0]         prev_tdata;
    logic [7:0]          prev_tuser;
    logic                prev_tlast;

    always_ff @(posedge aclk) begin
        if (!aresetn || !sb_enable) begin
            prev_valid     <= 1'b0;
            prev_ready     <= 1'b0;
            prev_tdata     <= '0;
            prev_tuser     <= '0;
            prev_tlast     <= 1'b0;
            beats_checked  <= 0;
            frames_checked <= 0;
        end else begin
            // 1. AXI4-Stream Stability Rule: stalled master must hold signals constant
            if (prev_valid && !prev_ready) begin
                if (!m_axis_tvalid ||
                    (m_axis_tdata !== prev_tdata) ||
                    (m_axis_tuser !== prev_tuser) ||
                    (m_axis_tlast !== prev_tlast)) begin
                    $error("[%0t] AXI4-Stream stability violation during backpressure!", $time);
                    error_count++;
                end
            end

            // 2. Output Beat Verification
            if (m_axis_tvalid && m_axis_tready) begin
                logic [15:0] exp_ch1, exp_ch2;
                logic        exp_last;

                exp_ch1  = make_payload(4'h1, exp_frame, exp_bin);
                exp_ch2  = make_payload(4'h2, exp_frame, exp_bin);
                exp_last = (exp_bin == NUM_BINS - 1);

                if (!locked) begin
                    $error("[%0t] Output emitted while locked == 0!", $time);
                    error_count++;
                end

                if (m_axis_tdata !== {exp_ch2, exp_ch1}) begin
                    $error("[%0t] DATA MISMATCH (Frame %0d, Bin %0d): got 0x%08h, expected 0x%08h",
                           $time, exp_frame, exp_bin, m_axis_tdata, {exp_ch2, exp_ch1});
                    error_count++;
                end

                if (m_axis_tuser !== exp_bin[7:0]) begin
                    $error("[%0t] TUSER MISMATCH (Frame %0d, Bin %0d): got %0d, expected %0d",
                           $time, exp_frame, exp_bin, m_axis_tuser, exp_bin);
                    error_count++;
                end

                if (m_axis_tlast !== exp_last) begin
                    $error("[%0t] TLAST MISMATCH (Frame %0d, Bin %0d): got %0b, expected %0b",
                           $time, exp_frame, exp_bin, m_axis_tlast, exp_last);
                    error_count++;
                end

                beats_checked++;
                if (exp_bin == NUM_BINS - 1) begin
                    exp_bin <= 0;
                    exp_frame <= exp_frame + 1;
                    frames_checked <= frames_checked + 1;
                end else begin
                    exp_bin <= exp_bin + 1;
                end
            end

            prev_valid <= m_axis_tvalid;
            prev_ready <= m_axis_tready;
            prev_tdata <= m_axis_tdata;
            prev_tuser <= m_axis_tuser;
            prev_tlast <= m_axis_tlast;
        end
    end

    // -------------------------------------------------------------------------
    // Reset Task
    // -------------------------------------------------------------------------
    task automatic apply_reset();
        aresetn                 <= 1'b0;
        drv_enable              <= 1'b0;
        sb_enable               <= 1'b0;
        inject_ch2_bin_glitch   <= 1'b0;
        ch1_event_frame_started <= 1'b0;
        ch2_event_frame_started <= 1'b0;
        repeat (5) @(posedge aclk);
        aresetn                 <= 1'b1;
        repeat (2) @(posedge aclk);
    endtask

    // -------------------------------------------------------------------------
    // Main Test Sequence
    // -------------------------------------------------------------------------
    initial begin
        // Waveform dump for EDA Playground EPWave
        $dumpfile("dump.vcd");
        $dumpvars(0, tb_axis_dual_channel_combiner);

        error_count = 0;

        // =====================================================================
        // TEST 1: Reset State Check
        // =====================================================================
        $display("=== TEST 1: Verifying Reset State ===");
        apply_reset();
        if (locked !== 1'b0 || sync_error !== 1'b0 || frame_start_skew !== 1'b0 || m_axis_tvalid !== 1'b0) begin
            $error("Reset state check failed!");
            error_count++;
        end else begin
            $display("[PASS] Reset outputs clean.");
        end

        // =====================================================================
        // TEST 2: Mid-Frame Startup Flush, Barrier Sync & 6-Frame Lock-Step
        // =====================================================================
        // Ch1 starts mid-frame at Frame 0, Bin 45 (83 beats until Frame 1, Bin 0)
        // Ch2 starts mid-frame at Frame 0, Bin 90 (38 beats until Frame 1, Bin 0)
        // Ch2 arrives at Bin 0 early and must pause until Ch1 finishes flushing.
        // Both must lock cleanly on Frame 1, Bin 0!
        $display("=== TEST 2: Mid-Frame Alignment & Multi-Frame Streaming ===");
        ch1_frame     = 0;
        ch1_bin       = 45;
        ch2_frame     = 0;
        ch2_bin       = 90;

        exp_frame     = 1;
        exp_bin       = 0;

        ch1_valid_pct = 75;
        ch2_valid_pct = 70;
        out_ready_pct = 65;

        sb_enable     <= 1'b1;
        drv_enable    <= 1'b1;

        // Wait until locked asserts
        wait (locked === 1'b1);
        $display("[INFO] Combiner locked at time %0t ns", $time);

        // Stream 6 complete 128-bin frames (768 beats) under random bubbles & backpressure
        wait (frames_checked >= 6);
        @(posedge aclk);

        if (sync_error !== 1'b0) begin
            $error("Unexpected sync_error asserted during normal streaming!");
            error_count++;
        end else begin
            $display("[PASS] %0d frames (%0d beats) verified with zero errors.", frames_checked, beats_checked);
        end

        // =====================================================================
        // TEST 3: event_frame_started Skew Detection
        // =====================================================================
        $display("=== TEST 3: event_frame_started Skew Detection ===");
        // Simultaneous pulse -> should NOT trigger skew
        @(posedge aclk);
        ch1_event_frame_started <= 1'b1;
        ch2_event_frame_started <= 1'b1;
        @(posedge aclk);
        ch1_event_frame_started <= 1'b0;
        ch2_event_frame_started <= 1'b0;
        @(posedge aclk);

        if (frame_start_skew !== 1'b0) begin
            $error("frame_start_skew asserted on aligned pulses!");
            error_count++;
        end

        // 1-cycle skewed pulse -> MUST latch frame_start_skew = 1
        ch1_event_frame_started <= 1'b1;
        @(posedge aclk);
        ch1_event_frame_started <= 1'b0;
        ch2_event_frame_started <= 1'b1;
        @(posedge aclk);
        ch2_event_frame_started <= 1'b0;
        @(posedge aclk);

        if (frame_start_skew !== 1'b1) begin
            $error("frame_start_skew failed to latch on 1-cycle skew!");
            error_count++;
        end else begin
            $display("[PASS] frame_start_skew latched accurately on 1-cycle offset.");
        end

        // =====================================================================
        // TEST 4: Mid-Stream Bin Mismatch Error Flag (Non-Blocking)
        // =====================================================================
        $display("=== TEST 4: Non-Blocking sync_error Detection ===");
        apply_reset();
        ch1_frame     = 0;
        ch1_bin       = 0;
        ch2_frame     = 0;
        ch2_bin       = 0;
        ch1_valid_pct = 100;
        ch2_valid_pct = 100;
        out_ready_pct = 100;
        drv_enable    <= 1'b1;

        wait (locked === 1'b1);
        repeat (10) @(posedge aclk);

        // Inject a bin offset on Ch2 and confirm sync_error latches while stream continues
        inject_ch2_bin_glitch <= 1'b1;
        repeat (5) @(posedge aclk);
        inject_ch2_bin_glitch <= 1'b0;
        repeat (5) @(posedge aclk);

        if (sync_error !== 1'b1 || m_axis_tvalid !== 1'b1) begin
            $error("sync_error failed to latch or stream stalled on mismatch!");
            error_count++;
        end else begin
            $display("[PASS] sync_error latched without halting downstream data flow.");
        end

        // =====================================================================
        // Final Summary
        // =====================================================================
        $display("=============================================================");
        if (error_count == 0) begin
            $display("ALL TESTS PASSED! (0 errors)");
        end else begin
            $display("TESTBENCH FAILED with %0d error(s).", error_count);
        end
        $display("=============================================================");
        $finish;
    end

    // Watchdog timeout so simulation never hangs in EDA Playground
    initial begin
        #200_000; // 200 us
        $fatal(1, "WATCHDOG TIMEOUT: Simulation did not complete within 200 us.");
    end

endmodule
