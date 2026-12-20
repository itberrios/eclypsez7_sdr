`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/05/2026 07:55:46 AM
// Design Name: 
// Module Name: tb_post_fir_channelizer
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
// Testbench: tb_post_fir_channelizer
// Scope    : ch1_2_post_fir_splitter -> PFB -> XFFT -> CORDIC ->
//            fm_phase_differentiator -> axis_channel_combiner ->
//            audio_fir -> channelized_packetizer
//////////////////////////////////////////////////////////////////////////////////

module tb_post_fir_channelizer;

    localparam real CLK_PERIOD_NS = 8.138;   // 122.88 MHz
    localparam int  MAX_STIM_LEN  = 38400; // 64000;   // 2.5 ms @ 25.6 MSPS
    localparam int  NUM_BINS      = 128;
    localparam int  FRAMES_PER_PKT = 2;      // Matches cfg_packet_len = 2 (1024 B/pkt)
    localparam int  BEATS_PER_PKT = NUM_BINS * FRAMES_PER_PKT; // 256 beats

    // Adjust to absolute path if XSim runs from *.sim/sim_1/behav/xsim
    localparam string STIM_FILE = "/home/iberrios/Documents/learning/fpga/eclypsez7_sdr/eclypsez7_sdr0/06_polyphase_channelizer_fm_radio/tb/post_fir_stim.hex";
    localparam string OUT_FILE  = "/home/iberrios/Documents/learning/fpga/eclypsez7_sdr/eclypsez7_sdr0/06_polyphase_channelizer_fm_radio/tb/sim_pkt_out.hex";
    
//    int fd_chk;
//    fd_chk = $fopen(STIM_FILE, "r");
//    if (fd_chk == 0) $fatal(1, "Cannot open stimulus file: %s", STIM_FILE);
//    $fclose(fd_chk);
//    $readmemh(STIM_FILE, stim_mem);

    // Clock, Reset, Control
    logic        aclk;
    logic        aresetn;
    logic        pkt_enable;
    logic [15:0] cfg_packet_len;
    logic        mid_frame_drop;

    // Slave AXI4-Stream (post fir_downsampler: {Ch2_Q, Ch2_I, Ch1_Q, Ch1_I})
    logic [63:0] S_AXIS_POST_FIR_tdata;
    logic        S_AXIS_POST_FIR_tvalid;
    logic        S_AXIS_POST_FIR_tready;

    // Master AXI4-Stream (channelized_packetizer output: {Ch2_s16, Ch1_s16})
    logic [31:0] M_AXIS_PKT_tdata;
    logic [3:0]  M_AXIS_PKT_tkeep;
    logic        M_AXIS_PKT_tlast;
    logic        M_AXIS_PKT_tvalid;
    logic        M_AXIS_PKT_tready;

    // Stimulus memory & counters
    logic [63:0] stim_mem [0:MAX_STIM_LEN-1];
    int          fd_out;
    int          total_out_beats;
    int          total_pkts;
    int          beat_in_pkt;
    int          pkt_errors;
    int          proto_errors;

    // Backpressure test knob (enabled during second half of capture)
    bit          inject_backpressure;

    // -------------------------------------------------------------------------
    // DUT: Post-Downsampler Block Design Wrapper
    // -------------------------------------------------------------------------
    sim_dsp_chain_wrapper dut (
        .aclk                   (aclk),
        .aresetn                (aresetn),
        .pkt_enable             (pkt_enable),
        .cfg_packet_len         (cfg_packet_len),
        .mid_frame_drop         (mid_frame_drop),
        .S_AXIS_POST_FIR_tdata  (S_AXIS_POST_FIR_tdata),
        .S_AXIS_POST_FIR_tvalid (S_AXIS_POST_FIR_tvalid),
        .S_AXIS_POST_FIR_tready (S_AXIS_POST_FIR_tready),
        .M_AXIS_PKT_tdata       (M_AXIS_PKT_tdata),
        .M_AXIS_PKT_tkeep       (M_AXIS_PKT_tkeep),
        .M_AXIS_PKT_tlast       (M_AXIS_PKT_tlast),
        .M_AXIS_PKT_tvalid      (M_AXIS_PKT_tvalid),
        .M_AXIS_PKT_tready      (M_AXIS_PKT_tready)
    );

    // -------------------------------------------------------------------------
    // 122.88 MHz Clock
    // -------------------------------------------------------------------------
    initial aclk = 1'b0;
    always #(CLK_PERIOD_NS / 2.0) aclk = ~aclk;

    // -------------------------------------------------------------------------
    // Downstream TREADY Driver (Full speed, then light FIFO backpressure)
    // -------------------------------------------------------------------------
    always @(posedge aclk) begin
        if (!aresetn) begin
            M_AXIS_PKT_tready <= 1'b1;
        end else if (inject_backpressure) begin
            // 90% ready: simulates occasional DMA/FIFO backpressure
            M_AXIS_PKT_tready <= ($urandom_range(0, 99) < 90);
        end else begin
            M_AXIS_PKT_tready <= 1'b1;
        end
    end

    // -------------------------------------------------------------------------
    // Packetizer Protocol Checker & Output Logger
    // -------------------------------------------------------------------------
    logic        prev_stalled;
    logic [31:0] held_tdata;
    logic [3:0]  held_tkeep;
    logic        held_tlast;

    always @(posedge aclk) begin
        if (!aresetn) begin
            prev_stalled    <= 1'b0;
            held_tdata      <= 32'd0;
            held_tkeep      <= 4'd0;
            held_tlast      <= 1'b0;
            beat_in_pkt     <= 0;
            total_out_beats <= 0;
            total_pkts      <= 0;
            pkt_errors      <= 0;
            proto_errors    <= 0;
        end else begin
            // 1. Check AXI4-Stream hold rules if downstream stalled
            if (prev_stalled) begin
                if (!M_AXIS_PKT_tvalid ||
                    M_AXIS_PKT_tdata !== held_tdata ||
                    M_AXIS_PKT_tkeep !== held_tkeep ||
                    M_AXIS_PKT_tlast !== held_tlast) begin
                    $error("[%0t] PACKETIZER AXI-S VIOLATION during backpressure!", $time);
                    proto_errors <= proto_errors + 1;
                end
            end

            prev_stalled <= (M_AXIS_PKT_tvalid && !M_AXIS_PKT_tready);
            held_tdata   <= M_AXIS_PKT_tdata;
            held_tkeep   <= M_AXIS_PKT_tkeep;
            held_tlast   <= M_AXIS_PKT_tlast;

            // 2. Check accepted packetizer beats
            if (M_AXIS_PKT_tvalid && M_AXIS_PKT_tready) begin
                if (M_AXIS_PKT_tkeep !== 4'hF) begin
                    $error("[%0t] TKEEP ERROR: expected 4'hF, got %h on beat %0d",
                           $time, M_AXIS_PKT_tkeep, beat_in_pkt);
                    pkt_errors <= pkt_errors + 1;
                end

                // Check exact TLAST cadence (strictly on beat 255 of every 256-beat packet)
                if (beat_in_pkt == (BEATS_PER_PKT - 1)) begin
                    if (!M_AXIS_PKT_tlast) begin
                        $error("[%0t] TLAST MISSING on beat %0d of pkt %0d!",
                               $time, beat_in_pkt, total_pkts);
                        pkt_errors <= pkt_errors + 1;
                    end
                    beat_in_pkt <= 0;
                    total_pkts  <= total_pkts + 1;
                end else begin
                    if (M_AXIS_PKT_tlast) begin
                        $error("[%0t] EARLY TLAST on beat %0d of pkt %0d!",
                               $time, beat_in_pkt, total_pkts);
                        pkt_errors <= pkt_errors + 1;
                    end
                    beat_in_pkt <= beat_in_pkt + 1;
                end

                total_out_beats <= total_out_beats + 1;
                $fdisplay(fd_out, "%08x", M_AXIS_PKT_tdata);
            end
        end
    end

    // -------------------------------------------------------------------------
    // Main Stimulus Driver (Exact 5/24 Cadence: 25.6 MSPS on 122.88 MHz)
    // -------------------------------------------------------------------------
    initial begin
        int idx;
        int phase_acc;
        int stall_cycles;

        $readmemh(STIM_FILE, stim_mem);
        fd_out = $fopen(OUT_FILE, "w");
        if (fd_out == 0) begin
            $fatal(1, "Failed to open %s for writing.", OUT_FILE);
        end

        // Initial reset (32 cycles, matching proc_sys_reset_122_88M)
        aresetn                = 1'b0;
        pkt_enable             = 1'b0;
        cfg_packet_len         = FRAMES_PER_PKT;
        S_AXIS_POST_FIR_tdata  = 64'd0;
        S_AXIS_POST_FIR_tvalid = 1'b0;
        inject_backpressure    = 1'b0;

        repeat (32) @(posedge aclk);
        aresetn = 1'b1;

        // Wait 256 clocks so pfb_axis_config_init_0 finishes loading 128 filter sets
        repeat (256) @(posedge aclk);
        pkt_enable = 1'b1;

        $display("[TB] Streaming %0d post-FIR samples at 25.6 MSPS (5/24 cadence)...", MAX_STIM_LEN);

        idx          = 0;
        phase_acc    = 0;
        stall_cycles = 0;

        while (idx < MAX_STIM_LEN) begin
            // Bresenham 5/24 pulse generator -> exact 25.6 MSPS average rate
            phase_acc += 5;
            if (phase_acc >= 24) begin
                phase_acc -= 24;
                S_AXIS_POST_FIR_tdata  <= stim_mem[idx];
                S_AXIS_POST_FIR_tvalid <= 1'b1;

                // Wait for upstream handshake
                @(posedge aclk);
                while (!S_AXIS_POST_FIR_tready) begin
                    stall_cycles++;
                    @(posedge aclk);
                end
                idx++;
            end else begin
                S_AXIS_POST_FIR_tvalid <= 1'b0;
                @(posedge aclk);
            end

//            // Enable mild backpressure on the final 20% to stress packetizer framing
//            if (idx == (MAX_STIM_LEN * 4) / 5) begin
//                inject_backpressure = 1'b1;
//            end
        end

        S_AXIS_POST_FIR_tvalid <= 1'b0;
        inject_backpressure     = 1'b0;

        // Flush pipeline (PFB + XFFT + CORDIC + Audio FIR latency)
        repeat (4096) @(posedge aclk);

        $fclose(fd_out);

        $display("======================================================================");
        $display(" POST-FIR CHANNELIZER SIM SUMMARY");
        $display("======================================================================");
        $display(" Input Beats Sent    : %0d (upstream stalls: %0d cycles)", idx, stall_cycles);
        $display(" Output Beats Logged : %0d (%0d full 1024-byte packets)", total_out_beats, total_pkts);
        $display(" Packetizer Errors   : %0d | AXI-S Errors: %0d | mid_frame_drop: %0b",
                 pkt_errors, proto_errors, mid_frame_drop);
        $display("======================================================================");

        if (total_pkts == 0 || pkt_errors > 0 || proto_errors > 0) begin
            $display(" RESULT: FAIL");
        end else begin
            $display(" RESULT: PASS (Run verify_post_fir_sim.py on %s)", OUT_FILE);
        end
        $finish;
    end

endmodule