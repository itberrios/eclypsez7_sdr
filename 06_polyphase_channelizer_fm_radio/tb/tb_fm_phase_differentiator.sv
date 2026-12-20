`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/04/2026 10:18:00 PM
// Design Name: 
// Module Name: tb_fm_phase_differentiator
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


`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Testbench: tb_fm_phase_differentiator
// Target   : fm_phase_differentiator (CORDIC Scaled_Radians fix16_13 -> fix16_15)
// Simulator: Vivado XSim (SystemVerilog)
//////////////////////////////////////////////////////////////////////////////////

module tb_fm_phase_differentiator;

    // -------------------------------------------------------------------------
    // Parameters (match Vivado Block Design defaults)
    // -------------------------------------------------------------------------
    localparam int  DATA_WIDTH   = 16;
    localparam int  NUM_CHANNELS = 128;
    localparam int  TUSER_WIDTH  = 8;
    localparam real CLK_PERIOD   = 8.138; // 122.88 MHz PL clock (ns)

    // CORDIC Scaled_Radians (fix16_13): +/-1.0 = +/-pi -> +/-8192 (0x2000 / 0xE000)
    localparam real Q13_SCALE = 8192.0;
    localparam real Q15_SCALE = 32768.0;
    localparam real PI        = 3.14159265358979323846;

    // -------------------------------------------------------------------------
    // DUT Signals
    // -------------------------------------------------------------------------
    logic                   clk;
    logic                   resetn;

    logic [DATA_WIDTH-1:0]  s_axis_phase_tdata;
    logic [TUSER_WIDTH-1:0] s_axis_phase_tuser;
    logic                   s_axis_phase_tlast;
    logic                   s_axis_phase_tvalid;
    logic                   s_axis_phase_tready;

    logic [DATA_WIDTH-1:0]  m_axis_diff_tdata;
    logic [TUSER_WIDTH-1:0] m_axis_diff_tuser;
    logic                   m_axis_diff_tlast;
    logic                   m_axis_diff_tvalid;
    logic                   m_axis_diff_tready;

    // -------------------------------------------------------------------------
    // Scoreboard & Protocol Monitor State
    // -------------------------------------------------------------------------
    typedef struct packed {
        logic signed [DATA_WIDTH-1:0] tdata;
        logic [TUSER_WIDTH-1:0]       tuser;
        logic                         tlast;
    } axis_beat_t;

    axis_beat_t exp_q[$];
    logic signed [DATA_WIDTH-1:0] ref_hist [0:NUM_CHANNELS-1];
    int ref_ptr;

    int total_beats_checked;
    int error_count;
    int proto_error_count;

    // Backpressure randomization controls
    bit  rand_tready_en;
    int  tready_pct; // 0..100 probability of m_axis_diff_tready = 1

    // FM analytics capture (Test 4)
    bit  fm_check_en;
    int  fm_target_bin;
    int  fm_wrap_count;
    int  fm_sample_count;
    real fm_max_err_lsb;
    real fm_expected_q15_q[$];

    // -------------------------------------------------------------------------
    // DUT Instantiation
    // -------------------------------------------------------------------------
    fm_phase_differentiator #(
        .DATA_WIDTH   (DATA_WIDTH),
        .NUM_CHANNELS (NUM_CHANNELS),
        .TUSER_WIDTH  (TUSER_WIDTH)
    ) dut (
        .clk                 (clk),
        .resetn              (resetn),
        .s_axis_phase_tdata  (s_axis_phase_tdata),
        .s_axis_phase_tuser  (s_axis_phase_tuser),
        .s_axis_phase_tlast  (s_axis_phase_tlast),
        .s_axis_phase_tvalid (s_axis_phase_tvalid),
        .s_axis_phase_tready (s_axis_phase_tready),
        .m_axis_diff_tdata   (m_axis_diff_tdata),
        .m_axis_diff_tuser   (m_axis_diff_tuser),
        .m_axis_diff_tlast   (m_axis_diff_tlast),
        .m_axis_diff_tvalid  (m_axis_diff_tvalid),
        .m_axis_diff_tready  (m_axis_diff_tready)
    );

    // -------------------------------------------------------------------------
    // Clock Generator (122.88 MHz)
    // -------------------------------------------------------------------------
    initial clk = 1'b0;
    always #(CLK_PERIOD / 2.0) clk = ~clk;

    // -------------------------------------------------------------------------
    // Helper Functions
    // -------------------------------------------------------------------------
    // Wrap real phase in scaled radians into [-1.0, +1.0)
    function automatic real wrap_scaled_rad(input real phi);
        real r;
        r = phi;
        while (r >= 1.0)  r -= 2.0;
        while (r < -1.0)  r += 2.0;
        return r;
    endfunction

    // Quantize wrapped scaled radians [-1.0, +1.0) to CORDIC fix16_13 signed int16
    function automatic logic signed [DATA_WIDTH-1:0] real_to_q13(input real phi_scaled);
        int q;
        real w;
        w = wrap_scaled_rad(phi_scaled);
        q = $rtoi($floor(w * Q13_SCALE + 0.5));
        if (q >= 8192)  q = -8192; // +pi wraps identically to -pi
        if (q < -8192)  q = -8192;
        return q[DATA_WIDTH-1:0];
    endfunction

    // Reference alignment matching DUT ({tdata[13:0], 2'b00})
    function automatic logic signed [DATA_WIDTH-1:0] align_q13_to_q15(
        input logic [DATA_WIDTH-1:0] raw_q13
    );
        return $signed({raw_q13[DATA_WIDTH-3:0], 2'b00});
    endfunction

    // Reset reference model state
    task automatic clear_scoreboard();
        exp_q.delete();
        fm_expected_q15_q.delete();
        for (int k = 0; k < NUM_CHANNELS; k++) begin
            ref_hist[k] = '0;
        end
        ref_ptr = 0;
    endtask

    // -------------------------------------------------------------------------
    // Downstream TREADY Driver (Deterministic or Randomized Backpressure)
    // -------------------------------------------------------------------------
    always @(posedge clk or negedge resetn) begin
        if (!resetn) begin
            m_axis_diff_tready <= 1'b1;
        end else if (rand_tready_en) begin
            m_axis_diff_tready <= ($urandom_range(0, 99) < tready_pct);
        end
    end

    // -------------------------------------------------------------------------
    // Input Monitor -> Golden Reference Model
    // -------------------------------------------------------------------------
    always @(posedge clk or negedge resetn) begin
        if (!resetn) begin
            // Cleared explicitly by reset tasks so async resets mid-beat stay clean
        end else if (s_axis_phase_tvalid && s_axis_phase_tready) begin
            logic signed [DATA_WIDTH-1:0] now_q15;
            axis_beat_t exp_beat;

            now_q15        = align_q13_to_q15(s_axis_phase_tdata);
            exp_beat.tdata = now_q15 - ref_hist[ref_ptr];
            exp_beat.tuser = s_axis_phase_tuser;
            exp_beat.tlast = s_axis_phase_tlast;

            exp_q.push_back(exp_beat);
            ref_hist[ref_ptr] = now_q15;
            ref_ptr           = (ref_ptr + 1) % NUM_CHANNELS;
        end
    end

    // -------------------------------------------------------------------------
    // Output Monitor -> Scoreboard & AXI4-Stream Stability Checker
    // -------------------------------------------------------------------------
    logic                  prev_stall;
    logic [DATA_WIDTH-1:0] hold_tdata;
    logic [TUSER_WIDTH-1:0] hold_tuser;
    logic                  hold_tlast;

    always @(posedge clk or negedge resetn) begin
        if (!resetn) begin
            prev_stall <= 1'b0;
            hold_tdata <= '0;
            hold_tuser <= '0;
            hold_tlast <= 1'b0;
        end else begin
            // 1. AXI4-Stream stability check during backpressure
            if (prev_stall) begin
                if (!m_axis_diff_tvalid) begin
                    $error("[%0t] AXI-S VIOLATION: m_axis_diff_tvalid dropped while tready=0", $time);
                    proto_error_count++;
                end
                if (m_axis_diff_tdata !== hold_tdata ||
                    m_axis_diff_tuser !== hold_tuser ||
                    m_axis_diff_tlast !== hold_tlast) begin
                    $error("[%0t] AXI-S VIOLATION: payload changed while stalled! Got data=%h user=%h last=%b, expected data=%h user=%h last=%b",
                           $time, m_axis_diff_tdata, m_axis_diff_tuser, m_axis_diff_tlast,
                           hold_tdata, hold_tuser, hold_tlast);
                    proto_error_count++;
                end
            end

            prev_stall <= (m_axis_diff_tvalid && !m_axis_diff_tready);
            hold_tdata <= m_axis_diff_tdata;
            hold_tuser <= m_axis_diff_tuser;
            hold_tlast <= m_axis_diff_tlast;

            // 2. Scoreboard check on accepted output beat
            if (m_axis_diff_tvalid && m_axis_diff_tready) begin
                if (exp_q.size() == 0) begin
                    $error("[%0t] SCOREBOARD UNDERFLOW: unexpected output beat data=%h user=%0d last=%b",
                           $time, m_axis_diff_tdata, m_axis_diff_tuser, m_axis_diff_tlast);
                    error_count++;
                end else begin
                    axis_beat_t exp_beat;
                    exp_beat = exp_q.pop_front();
                    total_beats_checked++;

                    if ($signed(m_axis_diff_tdata) !== exp_beat.tdata ||
                        m_axis_diff_tuser !== exp_beat.tuser ||
                        m_axis_diff_tlast !== exp_beat.tlast) begin
                        $error("[%0t] MISMATCH (beat #%0d): got data=%0d (0x%04h) user=%0d last=%b | exp data=%0d (0x%04h) user=%0d last=%b",
                               $time, total_beats_checked,
                               $signed(m_axis_diff_tdata), m_axis_diff_tdata, m_axis_diff_tuser, m_axis_diff_tlast,
                               exp_beat.tdata, exp_beat.tdata, exp_beat.tuser, exp_beat.tlast);
                        error_count++;
                    end

                    // 3. Optional analog FM accuracy check on target bin
                    if (fm_check_en && (m_axis_diff_tuser == fm_target_bin)) begin
                        if (fm_expected_q15_q.size() > 0) begin
                            real ideal_q15;
                            real err_lsb;
                            ideal_q15 = fm_expected_q15_q.pop_front();
                            err_lsb   = ($signed(m_axis_diff_tdata) - ideal_q15);
                            if (err_lsb < 0.0) err_lsb = -err_lsb;
                            if (err_lsb > fm_max_err_lsb) fm_max_err_lsb = err_lsb;
                            fm_sample_count++;
                            // Max quantization diff of two Q13 values = 1 Q13 LSB = 4 Q15 LSBs (+ margin)
                            if (err_lsb > 8.0) begin
                                $error("[%0t] FM WRAP/DEMOD GLITCH on bin %0d: got=%0d, ideal=%.1f (err=%.1f LSBs)",
                                       $time, fm_target_bin, $signed(m_axis_diff_tdata), ideal_q15, err_lsb);
                                error_count++;
                            end
                        end
                    end
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // Stimulus Tasks
    // -------------------------------------------------------------------------
    task automatic apply_reset(input int hold_cycles = 4);
        rand_tready_en      = 1'b0;
        s_axis_phase_tvalid <= 1'b0;
        s_axis_phase_tdata  <= '0;
        s_axis_phase_tuser  <= '0;
        s_axis_phase_tlast  <= 1'b0;
        m_axis_diff_tready  <= 1'b1;

        @(negedge clk);
        resetn = 1'b0;
        clear_scoreboard();
        repeat (hold_cycles) @(posedge clk);

        // Verify reset outputs while resetn is asserted
        if (m_axis_diff_tvalid !== 1'b0 || m_axis_diff_tdata !== '0 ||
            m_axis_diff_tuser !== '0 || m_axis_diff_tlast !== 1'b0) begin
            $error("[%0t] RESET ERROR: outputs not cleared during resetn=0", $time);
            error_count++;
        end

        @(posedge clk);
        resetn <= 1'b1;
        @(posedge clk);
    endtask

    // Send a single beat with optional random upstream bubble cycles
    task automatic send_beat(
        input logic [DATA_WIDTH-1:0]  tdata,
        input logic [TUSER_WIDTH-1:0] tuser,
        input logic                   tlast,
        input int                     idle_cycles = 0
    );
        // Optional upstream bubbles (s_axis_phase_tvalid = 0)
        repeat (idle_cycles) begin
            s_axis_phase_tvalid <= 1'b0;
            @(posedge clk);
        end

        s_axis_phase_tdata  <= tdata;
        s_axis_phase_tuser  <= tuser;
        s_axis_phase_tlast  <= tlast;
        s_axis_phase_tvalid <= 1'b1;

        // Wait until accepted by DUT on a rising clock edge
        do begin
            @(posedge clk);
        end while (!s_axis_phase_tready);
    endtask

    task automatic idle_input(input int cycles = 1);
        s_axis_phase_tvalid <= 1'b0;
        repeat (cycles) @(posedge clk);
    endtask

    task automatic drain_pipeline(input int timeout_cycles = 500);
        int waited = 0;
        s_axis_phase_tvalid <= 1'b0;
        rand_tready_en       = 1'b0;
        m_axis_diff_tready  <= 1'b1;
        while ((exp_q.size() > 0 || m_axis_diff_tvalid) && waited < timeout_cycles) begin
            @(posedge clk);
            waited++;
        end
        if (exp_q.size() > 0) begin
            $error("[%0t] DRAIN TIMEOUT: %0d beats never exited DUT", $time, exp_q.size());
            error_count++;
        end
    endtask

    // -------------------------------------------------------------------------
    // Main Test Suite
    // -------------------------------------------------------------------------
    initial begin
        // Defaults
        resetn              = 1'b0;
        s_axis_phase_tdata  = '0;
        s_axis_phase_tuser  = '0;
        s_axis_phase_tlast  = 1'b0;
        s_axis_phase_tvalid = 1'b0;
        m_axis_diff_tready  = 1'b1;
        rand_tready_en      = 1'b0;
        tready_pct          = 100;
        total_beats_checked = 0;
        error_count         = 0;
        proto_error_count   = 0;
        fm_check_en         = 1'b0;
        fm_target_bin       = 81;
        fm_wrap_count       = 0;
        fm_sample_count     = 0;
        fm_max_err_lsb      = 0.0;

        $display("======================================================================");
        $display(" Starting tb_fm_phase_differentiator (NUM_CHANNELS=%0d, WIDTH=%0d)",
                 NUM_CHANNELS, DATA_WIDTH);
        $display("======================================================================");

        // =====================================================================
        // TEST 1: Reset, Startup Transient, and Explicit +/-pi Wrap-Around Edges
        // =====================================================================
        $display("[TEST 1] Explicit +/-pi Scaled_Radians wrap-around edge cases...");
        apply_reset(4);

        begin
            // Build 4 frames targeting tricky Q13 boundary values on specific bins:
            //   Bin 0: +8191 (0x1FFF) -> -8191 (0xE001)  [+pi -> -pi wrap, exp +8 in Q15]
            //   Bin 1: -8191 (0xE001) -> +8191 (0x1FFF)  [-pi -> +pi wrap, exp -8 in Q15]
            //   Bin 2: +8192 (0x2000) -> -8192 (0xE000)  [+pi == -pi, exp 0 in Q15]
            //   Bin 3: +4096 (+pi/2)  -> -4096 (-pi/2)   [exact +/-pi jump, exp -32768]
            //   Bin 4: +6144 (+3pi/4) -> -6144 (-3pi/4)  [+pi/2 step across +pi, exp +16384]
            //   Bin 5: -6144 (-3pi/4) -> +6144 (+3pi/4)  [-pi/2 step across -pi, exp -16384]
            logic [DATA_WIDTH-1:0] frame0 [0:NUM_CHANNELS-1];
            logic [DATA_WIDTH-1:0] frame1 [0:NUM_CHANNELS-1];

            for (int b = 0; b < NUM_CHANNELS; b++) begin
                frame0[b] = real_to_q13((b * 2.0 / NUM_CHANNELS) - 1.0);
                frame1[b] = real_to_q13(((b + 17) * 2.0 / NUM_CHANNELS) - 1.0);
            end

            frame0[0] = 16'sh1FFF; frame1[0] = 16'shE001; // +8191 -> -8191 (+8)
            frame0[1] = 16'shE001; frame1[1] = 16'sh1FFF; // -8191 -> +8191 (-8)
            frame0[2] = 16'sh2000; frame1[2] = 16'shE000; // +8192 -> -8192 (0)
            frame0[3] = 16'sh1000; frame1[3] = 16'shF000; // +4096 -> -4096 (-32768)
            frame0[4] = 16'sh1800; frame1[4] = 16'shE800; // +6144 -> -6144 (+16384)
            frame0[5] = 16'shE800; frame1[5] = 16'sh1800; // -6144 -> +6144 (-16384)

            // Frame 0 (startup: compares against 0)
            for (int b = 0; b < NUM_CHANNELS; b++) begin
                send_beat(frame0[b], b[TUSER_WIDTH-1:0], (b == NUM_CHANNELS - 1), 0);
            end

            // Frame 1 (explicit boundary wraps)
            for (int b = 0; b < NUM_CHANNELS; b++) begin
                send_beat(frame1[b], b[TUSER_WIDTH-1:0], (b == NUM_CHANNELS - 1), 0);
            end

            drain_pipeline();
        end

        // =====================================================================
        // TEST 2: 128-Bin Isolation (Distinct Constant Frequency Slopes)
        // =====================================================================
        $display("[TEST 2] 128-channel isolation with independent phase slopes across +/-pi...");
        apply_reset(4);

        begin
            // Every bin k gets a unique constant phase step in Q13 (exact integer steps)
            // spanning negative to positive frequencies so every bin wraps repeatedly.
            int step_q13 [0:NUM_CHANNELS-1];
            int acc_q13  [0:NUM_CHANNELS-1];

            for (int b = 0; b < NUM_CHANNELS; b++) begin
                // Steps from -6000 to +6000 in Q13 (~ +/-73 kHz at 200 kSPS)
                step_q13[b] = -6000 + (b * 94);
                acc_q13[b]  = -8192 + (b * 127);
            end

            // Run 12 consecutive frames (1,536 beats)
            for (int f = 0; f < 12; f++) begin
                for (int b = 0; b < NUM_CHANNELS; b++) begin
                    logic [DATA_WIDTH-1:0] ph_q13;
                    int wrapped;

                    // Wrap acc_q13[b] into [-8192, +8191] to emulate CORDIC Scaled_Radians
                    wrapped = acc_q13[b];
                    while (wrapped >= 8192)  wrapped -= 16384;
                    while (wrapped < -8192)  wrapped += 16384;
                    acc_q13[b] = wrapped;

                    ph_q13 = wrapped[DATA_WIDTH-1:0];
                    send_beat(ph_q13, b[TUSER_WIDTH-1:0], (b == NUM_CHANNELS - 1), 0);

                    // Advance phase for next frame
                    acc_q13[b] = wrapped + step_q13[b];
                end
            end

            drain_pipeline();
        end

        // =====================================================================
        // TEST 3: Realistic 1 kHz FM Carrier (+/-75 kHz Dev) + Carrier Offset
        // =====================================================================
        $display("[TEST 3] Realistic FM tone (1 kHz, +/-75 kHz dev, +23 kHz offset) on Bin %0d...",
                 fm_target_bin);
        apply_reset(4);

        begin
            real fs_bin   = 200000.0; // 200 kSPS per PFB channel
            real f_mod    = 1000.0;   // 1 kHz audio tone
            real f_dev    = 75000.0;  // Standard broadcast FM deviation
            real f_offset = 23000.0;  // Non-zero carrier offset to force frequent +/-pi wraps
            int  n_frames = 200;      // 1.0 ms (1 full 1 kHz audio cycle)

            real phi_target    = 0.0;
            real prev_wrapped  = 0.0;
            real bg_phase [0:NUM_CHANNELS-1];

            for (int b = 0; b < NUM_CHANNELS; b++) begin
                bg_phase[b] = -0.9 + (1.8 * b / NUM_CHANNELS);
            end

            fm_check_en     = 1'b1;
            fm_wrap_count   = 0;
            fm_sample_count = 0;
            fm_max_err_lsb  = 0.0;

            for (int f = 0; f < n_frames; f++) begin
                real f_inst;
                real dphi_scaled;
                real wrapped_now;

                f_inst      = f_offset + f_dev * $sin(2.0 * PI * f_mod * f / fs_bin);
                dphi_scaled = 2.0 * f_inst / fs_bin; // Scaled radians per sample (1.0 == pi)

                if (f == 0) begin
                    phi_target   = 0.15; // Arbitrary non-zero initial carrier phase
                    wrapped_now  = wrap_scaled_rad(phi_target);
                    prev_wrapped = wrapped_now;
                    // Frame 0 compares against reset 0, push startup expectation
                    fm_expected_q15_q.push_back(wrapped_now * Q15_SCALE);
                end else begin
                    phi_target  = phi_target + dphi_scaled;
                    wrapped_now = wrap_scaled_rad(phi_target);
                    // Detect actual +/-pi wrap crossing
                    if ((wrapped_now - prev_wrapped) > 1.0 || (wrapped_now - prev_wrapped) < -1.0) begin
                        fm_wrap_count++;
                    end
                    prev_wrapped = wrapped_now;
                    fm_expected_q15_q.push_back(dphi_scaled * Q15_SCALE);
                end

                for (int b = 0; b < NUM_CHANNELS; b++) begin
                    logic [DATA_WIDTH-1:0] beat_q13;
                    if (b == fm_target_bin) begin
                        beat_q13 = real_to_q13(wrapped_now);
                    end else begin
                        // Distinct background signals on all other 127 bins
                        bg_phase[b] = wrap_scaled_rad(bg_phase[b] + 0.011 * (b - 64));
                        beat_q13    = real_to_q13(bg_phase[b]);
                    end
                    send_beat(beat_q13, b[TUSER_WIDTH-1:0], (b == NUM_CHANNELS - 1), 0);
                end
            end

            drain_pipeline();
            fm_check_en = 1'b0;
            $display("         FM check complete: %0d samples, %0d +/-pi wraps, max error = %.2f Q15 LSBs",
                     fm_sample_count, fm_wrap_count, fm_max_err_lsb);
            if (fm_wrap_count < 20) begin
                $error("TEST 3 WARNING: expected >= 20 phase wraps, observed %0d", fm_wrap_count);
                error_count++;
            end
        end

        // =====================================================================
        // TEST 4: Randomized Upstream Bubbles + Heavy Downstream Backpressure
        // =====================================================================
        $display("[TEST 4] Heavy AXI4-Stream backpressure & upstream bubble stress test...");
        apply_reset(4);

        rand_tready_en = 1'b1;
        tready_pct     = 45; // Aggressive downstream stalling (55% stall probability)

        for (int f = 0; f < 10; f++) begin
            for (int b = 0; b < NUM_CHANNELS; b++) begin
                int idle_n;
                logic signed [DATA_WIDTH-1:0] rand_q13;

                // Mix continuous bursts and 1..6 cycle gaps (like 25.6 MSPS on 122.88 MHz)
                idle_n   = ($urandom_range(0, 3) == 0) ? $urandom_range(1, 6) : 0;
                rand_q13 = $urandom_range(0, 16383) - 8192; // Uniform [-8192, +8191]

                send_beat(rand_q13, b[TUSER_WIDTH-1:0], (b == NUM_CHANNELS - 1), idle_n);
            end
        end

        drain_pipeline(2000);

        // =====================================================================
        // TEST 5: Mid-Frame Asynchronous Reset Recovery While Backpressured
        // =====================================================================
        $display("[TEST 5] Mid-frame asynchronous reset while stalled (tvalid=1, tready=0)...");
        apply_reset(4);

        // Send half a frame (64 beats), then stall downstream so DUT holds an active output
        for (int b = 0; b < 64; b++) begin
            send_beat(real_to_q13(0.5), b[TUSER_WIDTH-1:0], 1'b0, 0);
        end
        m_axis_diff_tready <= 1'b0;
        send_beat(real_to_q13(-0.75), 8'd64, 1'b0, 0);
        // Attempt one more beat while stalled (s_axis_phase_tready should be 0)
        s_axis_phase_tdata  <= real_to_q13(0.25);
        s_axis_phase_tuser  <= 8'd65;
        s_axis_phase_tvalid <= 1'b1;
        @(posedge clk);
        if (s_axis_phase_tready !== 1'b0) begin
            $error("[%0t] BACKPRESSURE ERROR: expected s_axis_phase_tready=0 while output is stalled", $time);
            error_count++;
        end

        // Assert asynchronous reset between clock edges while stalled
        apply_reset(4);

        // Stream 2 fresh frames to confirm phase_prev history was fully cleared to 0
        for (int f = 0; f < 2; f++) begin
            for (int b = 0; b < NUM_CHANNELS; b++) begin
                logic signed [DATA_WIDTH-1:0] ph;
                ph = (f == 0) ? 16'sh1234 : 16'shE100;
                send_beat(ph, b[TUSER_WIDTH-1:0], (b == NUM_CHANNELS - 1), 0);
            end
        end

        drain_pipeline();
        idle_input(5);

        // =====================================================================
        // Final Summary
        // =====================================================================
        $display("======================================================================");
        $display(" TB SUMMARY: Beats Checked = %0d | Data/Check Errors = %0d | AXI-S Errors = %0d",
                 total_beats_checked, error_count, proto_error_count);
        if (error_count == 0 && proto_error_count == 0) begin
            $display(" RESULT: PASS");
        end else begin
            $display(" RESULT: FAIL");
        end
        $display("======================================================================");
        $finish;
    end

endmodule