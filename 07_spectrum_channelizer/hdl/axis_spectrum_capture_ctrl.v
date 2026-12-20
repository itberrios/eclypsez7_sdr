`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/05/2026 04:14:51 PM
// Design Name: 
// Module Name: axis_spectrum_capture_ctrl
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
// Module : axis_spectrum_capture_ctrl
// Target : 64-bit Dual-Channel 128-Bin PFB/XFFT Spectrum Capture Controller
// Modes  :
//   Option 1 (Deep DDR3 One-Shot)   : cfg_one_shot=1, cfg_burst_frames=K, cfg_skip_frames=0
//   Option 2 (Periodic K-Frame)     : cfg_one_shot=0, cfg_burst_frames=K, cfg_skip_frames=M
//   Option 3 (Continuous Bin-Masked): cfg_one_shot=0, cfg_burst_frames=0, cfg_skip_frames=0
//
// Input Beat Format  (64-bit): {Ch2_Q[15:0], Ch2_I[15:0], Ch1_Q[15:0], Ch1_I[15:0]}
// Output Beat Format (64-bit):
//   ch_mode == 2'b00 (Dual)  : {Ch2_IQ[31:0], Ch1_IQ[31:0]}         (1 beat/bin)
//   ch_mode == 2'b01 (Ch1)   : {Bin_Hi_Ch1[31:0], Bin_Lo_Ch1[31:0]} (1 beat / 2 bins)
//   ch_mode == 2'b10 (Ch2)   : {Bin_Hi_Ch2[31:0], Bin_Lo_Ch2[31:0]} (1 beat / 2 bins)
//////////////////////////////////////////////////////////////////////////////////

module axis_spectrum_capture_ctrl #(
    parameter integer DROP_ON_FULL = 0  // 0: AXI-S flow-controlled (lossless); 1: non-blocking real-time sink
)(
    input  wire         aclk,
    input  wire         aresetn,

    // Control Configuration (latched cleanly on S_IDLE -> S_WAIT_SOF)
    input  wire         cfg_enable,
    input  wire         cfg_one_shot,
    input  wire [1:0]   cfg_ch_mode,       // 00: Dual, 01: Ch1-only, 10: Ch2-only
    input  wire [127:0] cfg_bin_mask,      // Bit k=1 enables FFT bin k (0..127)
    input  wire [23:0]  cfg_pkt_frames,    // Frames per TLAST packet (0 -> 1)
    input  wire [23:0]  cfg_burst_frames,  // K frames per burst (0 -> continuous when one_shot=0)
    input  wire [23:0]  cfg_skip_frames,   // M frames skipped between bursts (Option 2)
    input  wire         cfg_clear_drop,    // Pulse high to clear status_drop_sticky

    // Status Outputs
    output wire         status_busy,
    output wire         status_done,       // High in S_DONE once output FIFO has fully drained
    output reg          status_drop_sticky,
    output reg  [23:0]  status_frames_captured,

    // Slave AXI4-Stream Input (from axis_iq_combiner / ch1+ch2 xfft)
    input  wire [63:0]  s_axis_tdata,
    input  wire [7:0]   s_axis_tuser,      // [6:0] = FFT XK_INDEX (0..127)
    input  wire         s_axis_tlast,      // Asserted on bin 127
    input  wire         s_axis_tvalid,
    output wire         s_axis_tready,

    // Master AXI4-Stream Output (to 64-bit axis_data_fifo -> axi_dma_0 S2MM)
    output wire [63:0]  m_axis_tdata,
    output wire [7:0]   m_axis_tkeep,
    output wire         m_axis_tlast,
    output wire         m_axis_tvalid,
    input  wire         m_axis_tready
);

    // -------------------------------------------------------------------------
    // FSM States
    // -------------------------------------------------------------------------
    localparam [2:0] S_IDLE     = 3'd0;
    localparam [2:0] S_WAIT_SOF = 3'd1;
    localparam [2:0] S_CAPTURE  = 3'd2;
    localparam [2:0] S_SKIP     = 3'd3;
    localparam [2:0] S_DONE     = 3'd4;

    reg [2:0] state;

    // -------------------------------------------------------------------------
    // Latched Configuration Registers (immune to mid-run register writes)
    // -------------------------------------------------------------------------
    reg         eff_one_shot;
    reg [1:0]   eff_ch_mode;
    reg [127:0] eff_bin_mask;
    reg [6:0]   last_en_bin;
    reg [23:0]  eff_pkt_frames;
    reg [23:0]  eff_burst_frames;
    reg [23:0]  eff_skip_frames;

    // Frame Counters
    reg [23:0]  pkt_frame_cnt;
    reg [23:0]  burst_frame_cnt;
    reg [23:0]  skip_frame_cnt;
    reg         in_packet;

    // 2:1 Single-Channel Packer State
    reg         pack_half;
    reg [31:0]  pack_lo_iq;

    // -------------------------------------------------------------------------
    // 4-Entry Registered Output FWFT FIFO (73 bits: {tlast, tkeep[7:0], tdata[63:0]})
    // Guarantees strict AXI4-Stream hold rules under arbitrary m_axis_tready stalls.
    // -------------------------------------------------------------------------
    localparam integer FIFO_AW    = 2;
    localparam integer FIFO_DEPTH = 4;

    reg [72:0]        fifo_mem [0:FIFO_DEPTH-1];
    reg [FIFO_AW:0]   wr_ptr;
    reg [FIFO_AW:0]   rd_ptr;

    wire fifo_empty = (wr_ptr == rd_ptr);
    wire fifo_full  = (wr_ptr[FIFO_AW] != rd_ptr[FIFO_AW]) &&
                      (wr_ptr[FIFO_AW-1:0] == rd_ptr[FIFO_AW-1:0]);

    assign m_axis_tvalid = !fifo_empty;
    assign {m_axis_tlast, m_axis_tkeep, m_axis_tdata} = fifo_mem[rd_ptr[FIFO_AW-1:0]];

    wire fifo_pop = m_axis_tvalid && m_axis_tready;

    // -------------------------------------------------------------------------
    // Highest-Set-Bit Priority Encoder for cfg_bin_mask (evaluated in S_IDLE)
    // -------------------------------------------------------------------------
    reg [6:0] calc_last_en_bin;
    reg       calc_mask_nonempty;
    integer   k;

    always @(*) begin
        calc_last_en_bin   = 7'd0;
        calc_mask_nonempty = 1'b0;
        for (k = 0; k < 128; k = k + 1) begin
            if (cfg_bin_mask[k]) begin
                calc_last_en_bin   = k[6:0];
                calc_mask_nonempty = 1'b1;
            end
        end
    end

    // -------------------------------------------------------------------------
    // Handshake & Framing Signals (no combinational path from s_axis_tvalid/m_axis_tready)
    // -------------------------------------------------------------------------
    assign s_axis_tready = (DROP_ON_FULL != 0) ? 1'b1 :
                           (!fifo_full || (state == S_IDLE) || (state == S_DONE) || (state == S_SKIP));

    wire       s_axis_fire  = s_axis_tvalid && s_axis_tready;
    wire [6:0] bin_idx      = s_axis_tuser[6:0];
    wire       is_frame_end = (bin_idx == 7'd127) || s_axis_tlast;

    // Capture begins seamlessly on bin 0 while in S_WAIT_SOF
//    wire capturing_beat = (state == S_CAPTURE) ||
//                          ((state == S_WAIT_SOF) && cfg_enable && (bin_idx == 7'd0));
                          
    wire capturing_beat = ((state == S_CAPTURE) && (in_packet || cfg_enable)) ||
                          ((state == S_WAIT_SOF) && cfg_enable && (bin_idx == 7'd0));

    wire bin_enabled    = eff_bin_mask[bin_idx];
    wire is_last_en_bin = bin_enabled && (bin_idx == last_en_bin);

    wire is_last_pkt_frame = (pkt_frame_cnt == (eff_pkt_frames - 24'd1));
    wire burst_limited     = eff_one_shot ||
                             ((eff_burst_frames != 24'd0) && (eff_skip_frames != 24'd0));
    wire is_last_burst_frame = burst_limited && (burst_frame_cnt == (eff_burst_frames - 24'd1));

    // Assert TLAST on the final enabled bin of every P-frame packet or end of burst
    wire emit_tlast = is_last_en_bin && (is_last_pkt_frame || is_last_burst_frame);

    wire        single_ch_mode = (eff_ch_mode == 2'b01) || (eff_ch_mode == 2'b10);
    wire [31:0] sel_ch_iq      = (eff_ch_mode == 2'b10) ? s_axis_tdata[63:32] : s_axis_tdata[31:0];

    // -------------------------------------------------------------------------
    // Combinational Packer -> Output FIFO Push Qualification
    // -------------------------------------------------------------------------
    reg        push_req;
    reg [63:0] push_data;
    reg [7:0]  push_keep;
    reg        push_last;

    always @(*) begin
        push_req  = 1'b0;
        push_data = 64'd0;
        push_keep = 8'hFF;
        push_last = 1'b0;

        if (s_axis_fire && capturing_beat && bin_enabled) begin
            if (!single_ch_mode) begin
                // Dual-channel: 1 full 64-bit beat per enabled bin
                push_req  = 1'b1;
                push_data = s_axis_tdata;
                push_keep = 8'hFF;
                push_last = emit_tlast;
            end else begin
                // Single-channel: pack 2 enabled bins per 64-bit beat
                if (!pack_half) begin
                    if (is_last_en_bin) begin
                        // Odd enabled-bin count safety flush (lower 4 bytes valid)
                        push_req  = 1'b1;
                        push_data = {32'd0, sel_ch_iq};
                        push_keep = 8'h0F;
                        push_last = emit_tlast;
                    end
                end else begin
                    push_req  = 1'b1;
                    push_data = {sel_ch_iq, pack_lo_iq};
                    push_keep = 8'hFF;
                    push_last = emit_tlast;
                end
            end
        end
    end

    wire fifo_push = push_req && !fifo_full;

    // -------------------------------------------------------------------------
    // Status Outputs
    // -------------------------------------------------------------------------
    assign status_busy = (state == S_WAIT_SOF) || (state == S_CAPTURE) ||
                         (state == S_SKIP)     || !fifo_empty;
    assign status_done = (state == S_DONE) && fifo_empty;

    // -------------------------------------------------------------------------
    // Main Sequential Logic (FIFO, Packer, Counters, FSM)
    // -------------------------------------------------------------------------
    always @(posedge aclk) begin
        if (!aresetn) begin
            state                  <= S_IDLE;
            eff_one_shot           <= 1'b0;
            eff_ch_mode            <= 2'b00;
            eff_bin_mask           <= 128'd0;
            last_en_bin            <= 7'd0;
            eff_pkt_frames         <= 24'd1;
            eff_burst_frames       <= 24'd0;
            eff_skip_frames        <= 24'd0;
            pkt_frame_cnt          <= 24'd0;
            burst_frame_cnt        <= 24'd0;
            skip_frame_cnt         <= 24'd0;
            pkt_frame_cnt          <= 24'd0;
            burst_frame_cnt        <= 24'd0;
            skip_frame_cnt         <= 24'd0;
            in_packet              <= 1'b0;
            pack_half              <= 1'b0;
            pack_lo_iq             <= 32'd0;
            wr_ptr                 <= {(FIFO_AW+1){1'b0}};
            rd_ptr                 <= {(FIFO_AW+1){1'b0}};
            status_drop_sticky     <= 1'b0;
            status_frames_captured <= 24'd0;
        end else begin
            // 1. Output FIFO Push / Pop
            if (fifo_push) begin
                fifo_mem[wr_ptr[FIFO_AW-1:0]] <= {push_last, push_keep, push_data};
                wr_ptr <= wr_ptr + 1'b1;
            end
            if (fifo_pop) begin
                rd_ptr <= rd_ptr + 1'b1;
            end

            // 2. Overflow / Drop Sticky Flag (only fires in DROP_ON_FULL=1 if FIFO overflows)
            if (cfg_clear_drop) begin
                status_drop_sticky <= 1'b0;
            end else if (push_req && fifo_full) begin
                status_drop_sticky <= 1'b1;
            end

            // 3. 2:1 Single-Channel Packer Update
            if (state == S_IDLE || state == S_SKIP || state == S_DONE) begin
                pack_half <= 1'b0;
            end else if (s_axis_fire && capturing_beat) begin
                if (is_frame_end) begin
                    pack_half <= 1'b0;
                end else if (bin_enabled && single_ch_mode) begin
                    if (!pack_half && !is_last_en_bin) begin
                        pack_lo_iq <= sel_ch_iq;
                        pack_half  <= 1'b1;
                    end else begin
                        pack_half  <= 1'b0;
                    end
                end
            end

            // 4. Control FSM
//            case (state)
//                S_IDLE: begin
//                    pkt_frame_cnt   <= 24'd0;
//                    burst_frame_cnt <= 24'd0;
//                    skip_frame_cnt  <= 24'd0;

//                    if (cfg_enable && calc_mask_nonempty) begin
//                        eff_one_shot           <= cfg_one_shot;
//                        eff_ch_mode            <= cfg_ch_mode;
//                        eff_bin_mask           <= cfg_bin_mask;
//                        last_en_bin            <= calc_last_en_bin;
//                        eff_pkt_frames         <= (cfg_pkt_frames == 24'd0) ? 24'd1 : cfg_pkt_frames;
//                        eff_burst_frames       <= (cfg_one_shot && (cfg_burst_frames == 24'd0))
//                                                  ? 24'd1 : cfg_burst_frames;
//                        eff_skip_frames        <= cfg_skip_frames;
//                        status_frames_captured <= 24'd0;
//                        state                  <= S_WAIT_SOF;
//                    end
//                end

//                S_WAIT_SOF: begin
//                    if (!cfg_enable) begin
//                        state <= S_IDLE;
//                    end else if (s_axis_fire && (bin_idx == 7'd0)) begin
//                        // Bin 0 is captured on this cycle; continue remaining bins in S_CAPTURE
//                        state <= S_CAPTURE;
//                    end
//                end

//                S_CAPTURE: begin
//                    if (s_axis_fire && is_frame_end) begin
//                        status_frames_captured <= status_frames_captured + 24'd1;

//                        if (is_last_burst_frame) begin
//                            pkt_frame_cnt   <= 24'd0;
//                            burst_frame_cnt <= 24'd0;
//                            skip_frame_cnt  <= 24'd0;
//                            if (eff_one_shot) begin
//                                state <= S_DONE;
//                            end else if (!cfg_enable) begin
//                                state <= S_IDLE;
//                            end else begin
//                                state <= S_SKIP;
//                            end
//                        end else if (is_last_pkt_frame) begin
//                            pkt_frame_cnt   <= 24'd0;
//                            burst_frame_cnt <= burst_frame_cnt + 24'd1;
//                            if (!cfg_enable) begin
//                                state <= S_IDLE;
//                            end
//                        end else begin
//                            pkt_frame_cnt   <= pkt_frame_cnt + 24'd1;
//                            burst_frame_cnt <= burst_frame_cnt + 24'd1;
//                        end
//                    end
//                end

//                S_SKIP: begin
//                    if (!cfg_enable) begin
//                        skip_frame_cnt <= 24'd0;
//                        state          <= S_IDLE;
//                    end else if (s_axis_fire && is_frame_end) begin
//                        if (skip_frame_cnt == (eff_skip_frames - 24'd1)) begin
//                            skip_frame_cnt <= 24'd0;
//                            state          <= S_CAPTURE;
//                        end else begin
//                            skip_frame_cnt <= skip_frame_cnt + 24'd1;
//                        end
//                    end
//                end

//                S_DONE: begin
//                    // Stay halted until software deasserts cfg_enable
//                    if (!cfg_enable) begin
//                        state <= S_IDLE;
//                    end
//                end

//                default: begin
//                    state <= S_IDLE;
//                end
//            endcase
            // 4. Control FSM
            case (state)
                S_IDLE: begin
                    pkt_frame_cnt   <= 24'd0;
                    burst_frame_cnt <= 24'd0;
                    skip_frame_cnt  <= 24'd0;
                    in_packet       <= 1'b0;

                    if (cfg_enable && calc_mask_nonempty) begin
                        eff_one_shot           <= cfg_one_shot;
                        eff_ch_mode            <= cfg_ch_mode;
                        eff_bin_mask           <= cfg_bin_mask;
                        last_en_bin            <= calc_last_en_bin;
                        eff_pkt_frames         <= (cfg_pkt_frames == 24'd0) ? 24'd1 : cfg_pkt_frames;
                        eff_burst_frames       <= (cfg_one_shot && (cfg_burst_frames == 24'd0))
                                                  ? 24'd1 : cfg_burst_frames;
                        eff_skip_frames        <= cfg_skip_frames;
                        status_frames_captured <= 24'd0;
                        state                  <= S_WAIT_SOF;
                    end
                end

                S_WAIT_SOF: begin
                    if (!cfg_enable) begin
                        in_packet <= 1'b0;
                        state     <= S_IDLE;
                    end else if (s_axis_fire && (bin_idx == 7'd0)) begin
                        // Bin 0 is captured on this cycle; active packet has begun
                        in_packet <= 1'b1;
                        state     <= S_CAPTURE;
                    end
                end

                S_CAPTURE: begin
                    if (!in_packet && !cfg_enable) begin
                        // Between packets and software disabled capture: exit immediately
                        state <= S_IDLE;
                    end else if (s_axis_fire) begin
                        if (is_frame_end) begin
                            status_frames_captured <= status_frames_captured + 24'd1;

                            if (is_last_burst_frame) begin
                                pkt_frame_cnt   <= 24'd0;
                                burst_frame_cnt <= 24'd0;
                                skip_frame_cnt  <= 24'd0;
                                in_packet       <= 1'b0;
                                if (eff_one_shot) begin
                                    state <= S_DONE;
                                end else if (!cfg_enable) begin
                                    state <= S_IDLE;
                                end else begin
                                    state <= S_SKIP;
                                end
                            end else if (is_last_pkt_frame) begin
                                pkt_frame_cnt   <= 24'd0;
                                burst_frame_cnt <= burst_frame_cnt + 24'd1;
                                in_packet       <= 1'b0;
                                if (!cfg_enable) begin
                                    state <= S_IDLE;
                                end
                            end else begin
                                pkt_frame_cnt   <= pkt_frame_cnt + 24'd1;
                                burst_frame_cnt <= burst_frame_cnt + 24'd1;
                                in_packet       <= 1'b1;
                            end
                        end else begin
                            in_packet <= 1'b1;
                        end
                    end
                end

                S_SKIP: begin
                    in_packet <= 1'b0;
                    if (!cfg_enable) begin
                        skip_frame_cnt <= 24'd0;
                        state          <= S_IDLE;
                    end else if (s_axis_fire && is_frame_end) begin
                        if (skip_frame_cnt == (eff_skip_frames - 24'd1)) begin
                            skip_frame_cnt <= 24'd0;
                            state          <= S_CAPTURE;
                        end else begin
                            skip_frame_cnt <= skip_frame_cnt + 24'd1;
                        end
                    end
                end

                S_DONE: begin
                    in_packet <= 1'b0;
                    // Stay halted until software deasserts cfg_enable
                    if (!cfg_enable) begin
                        state <= S_IDLE;
                    end
                end

                default: begin
                    in_packet <= 1'b0;
                    state     <= S_IDLE;
                end
            endcase
        end
    end

endmodule