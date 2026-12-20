`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Module Name: axis_channelized_packetizer
// Description: Non-blocking AXI4-Stream packetizer for channelized DSP streams.
//              Uses upstream TUSER (FIR Chan_ID 0..NUM_CHANNELS-1) to start on
//              bin 0, packs cfg_packet_len complete frames per DMA packet, and
//              always terminates cleanly on a full packet boundary with TLAST.
//////////////////////////////////////////////////////////////////////////////////



//////////////////////////////////////////////////////////////////////////////////
// Module Name: axis_channelized_packetizer
// Description: Non-blocking AXI4-Stream packetizer for channelized DSP streams.
//              Pipelines cfg_packet_len/enable locally to close timing at
//              122.88 MHz across long PL routes, starts on bin 0 via TUSER,
//              and terminates cleanly on full packet boundaries with TLAST.
//////////////////////////////////////////////////////////////////////////////////

module axis_channelized_packetizer #(
    parameter integer DATA_WIDTH   = 32,  // 32-bit for {Ch2[15:0], Ch1[15:0]}
    parameter integer NUM_CHANNELS = 128, // 128 polyphase bins per frame (512 bytes)
    parameter integer TUSER_WIDTH  = 8    // FIR Compiler M_AXIS_DATA_TUSER width
) (
    input  wire                    clk,
    input  wire                    rst_n,

    // Runtime control
    input  wire                    enable,         // Enable packetizer framing
    input  wire [15:0]             cfg_packet_len, // Frames per DMA packet (e.g., 2 = 1024 bytes)

    // Slave Interface (from Audio FIR Compiler)
    input  wire [DATA_WIDTH-1:0]   s_axis_tdata,
    input  wire [TUSER_WIDTH-1:0]  s_axis_tuser,
    input  wire                    s_axis_tvalid,
    output wire                    s_axis_tready,

    // Master Interface (to Pre-DMA AXI Data FIFO / AXI DMA)
    output wire [DATA_WIDTH-1:0]   m_axis_tdata,
    output wire                    m_axis_tvalid,
    output wire                    m_axis_tlast,
    output wire [DATA_WIDTH/8-1:0] m_axis_tkeep,
    input  wire                    m_axis_tready,

    // Debug status (high if Pre-DMA FIFO backpressured mid-frame)
    output reg                     mid_frame_drop
);

    localparam integer CHAN_BITS = (NUM_CHANNELS > 1) ? $clog2(NUM_CHANNELS) : 1;

    // Local 2-stage control pipeline:
    // - Stage 1 registers cross-chip inputs with 0 logic levels.
    // - Stage 2 pre-computes (safe_pkt_frames - 1) locally to eliminate
    //   the 16-bit zero-check and subtractor from the frame_cnt/TLAST path.
    reg [15:0] cfg_pkt_len_d1;
    reg [15:0] cfg_len_m1_d2;
    reg        enable_d1;
    reg        enable_d2;

    always @(posedge clk) begin
        if (!rst_n) begin
            cfg_pkt_len_d1 <= 16'd1;
            cfg_len_m1_d2  <= 16'd0;
            enable_d1      <= 1'b0;
            enable_d2      <= 1'b0;
        end else begin
            cfg_pkt_len_d1 <= cfg_packet_len;
            cfg_len_m1_d2  <= (cfg_pkt_len_d1 <= 16'd1) ? 16'd0 : (cfg_pkt_len_d1 - 16'd1);
            enable_d1      <= enable;
            enable_d2      <= enable_d1;
        end
    end

    // Bin index directly from Audio FIR Chan_ID_Field
    wire [CHAN_BITS-1:0] in_chan       = s_axis_tuser[CHAN_BITS-1:0];
    wire                 in_first_chan = (in_chan == {CHAN_BITS{1'b0}});
    wire                 in_last_chan  = (in_chan == (NUM_CHANNELS - 1));

    // Downstream FIFO/DMA packet & frame tracking
    reg [CHAN_BITS-1:0] out_chan_cnt;
    reg [15:0]          frame_cnt;
    reg [15:0]          pkt_len_m1_latched;
    reg                 active_pkt_en;
    reg                 drop_rest_of_frame;

    wire [15:0] eff_pkt_len_m1    = active_pkt_en ? pkt_len_m1_latched : cfg_len_m1_d2;
    wire        out_last_chan     = (out_chan_cnt == (NUM_CHANNELS - 1));
    wire        last_frame_in_pkt = (frame_cnt    >= eff_pkt_len_m1);

    // Packet-aligned enable: turns ON strictly on bin 0, stays ON until full packet finishes
    wire gate_en      = (enable_d2 && in_first_chan) || active_pkt_en;
    wire chan_aligned = (in_chan == out_chan_cnt) && !drop_rest_of_frame;

    // Permanent non-blocking upstream: DSP pipeline never stalls
    assign s_axis_tready = 1'b1;

    assign m_axis_tdata  = s_axis_tdata;
    assign m_axis_tvalid = s_axis_tvalid && gate_en && chan_aligned;
    assign m_axis_tkeep  = {(DATA_WIDTH/8){1'b1}};

    // Assert TLAST strictly on the final bin of the final frame in the packet
    assign m_axis_tlast  = m_axis_tvalid && out_last_chan && last_frame_in_pkt;

    always @(posedge clk) begin
        if (!rst_n) begin
            out_chan_cnt       <= {CHAN_BITS{1'b0}};
            frame_cnt          <= 16'd0;
            pkt_len_m1_latched <= 16'd0;
            active_pkt_en      <= 1'b0;
            drop_rest_of_frame <= 1'b0;
            mid_frame_drop     <= 1'b0;
        end else if (!gate_en) begin
            out_chan_cnt       <= {CHAN_BITS{1'b0}};
            frame_cnt          <= 16'd0;
            active_pkt_en      <= 1'b0;
            drop_rest_of_frame <= 1'b0;
        end else if (s_axis_tvalid) begin
            // Clear frame-drop mask at the end of every incoming upstream frame
            if (in_last_chan) begin
                drop_rest_of_frame <= 1'b0;
            end

            if (chan_aligned && m_axis_tready) begin
                // Latch (packet_len - 1) at the first beat of a new packet
                if (!active_pkt_en) begin
                    pkt_len_m1_latched <= cfg_len_m1_d2;
                end

                if (out_last_chan) begin
                    out_chan_cnt <= {CHAN_BITS{1'b0}};

                    if (last_frame_in_pkt) begin
                        // Complete packet finished (TLAST just transferred)
                        frame_cnt     <= 16'd0;
                        active_pkt_en <= 1'b0;
                    end else begin
                        frame_cnt     <= frame_cnt + 16'd1;
                        active_pkt_en <= 1'b1;
                    end
                end else begin
                    out_chan_cnt  <= out_chan_cnt + 1'b1;
                    active_pkt_en <= 1'b1;
                end
            end else if (chan_aligned && !m_axis_tready) begin
                // Pre-DMA FIFO is full: drop whole frame if stalled at bin 0
                if (out_chan_cnt == {CHAN_BITS{1'b0}}) begin
                    if (!in_last_chan) begin
                        drop_rest_of_frame <= 1'b1;
                    end
                end else begin
                    mid_frame_drop <= 1'b1;
                end
            end
        end
    end

endmodule







//module axis_channelized_packetizer #(
//    parameter integer DATA_WIDTH   = 32,  // 32-bit for {Ch2[15:0], Ch1[15:0]}
//    parameter integer NUM_CHANNELS = 128, // 128 polyphase bins per frame (512 bytes)
//    parameter integer TUSER_WIDTH  = 8    // FIR Compiler M_AXIS_DATA_TUSER width
//) (
//    input  wire                    clk,
//    input  wire                    rst_n,

//    // Runtime control
//    input  wire                    enable,         // Enable packetizer framing
//    input  wire [15:0]             cfg_packet_len, // Frames per DMA packet (e.g., 2 = 1024 bytes)

//    // Slave Interface (from Audio FIR Compiler)
//    input  wire [DATA_WIDTH-1:0]   s_axis_tdata,
//    input  wire [TUSER_WIDTH-1:0]  s_axis_tuser,
//    input  wire                    s_axis_tvalid,
//    output wire                    s_axis_tready,

//    // Master Interface (to Pre-DMA AXI Data FIFO / AXI DMA)
//    output wire [DATA_WIDTH-1:0]   m_axis_tdata,
//    output wire                    m_axis_tvalid,
//    output wire                    m_axis_tlast,
//    output wire [DATA_WIDTH/8-1:0] m_axis_tkeep,
//    input  wire                    m_axis_tready,

//    // Debug status (high if Pre-DMA FIFO backpressured mid-frame)
//    output reg                     mid_frame_drop
//);

//    localparam integer CHAN_BITS = (NUM_CHANNELS > 1) ? $clog2(NUM_CHANNELS) : 1;

//    // Bin index directly from Audio FIR Chan_ID_Field
//    wire [CHAN_BITS-1:0] in_chan       = s_axis_tuser[CHAN_BITS-1:0];
//    wire                 in_first_chan = (in_chan == {CHAN_BITS{1'b0}});
//    wire                 in_last_chan  = (in_chan == (NUM_CHANNELS - 1));

//    // Downstream FIFO/DMA packet & frame tracking
//    reg [CHAN_BITS-1:0] out_chan_cnt;
//    reg [15:0]          frame_cnt;
//    reg [15:0]          pkt_len_latched;
//    reg                 active_pkt_en;
//    reg                 drop_rest_of_frame;

//    // Guard against cfg_packet_len == 0 before PS initializes GPIO
//    wire [15:0] safe_pkt_frames = (cfg_packet_len == 16'd0) ? 16'd1 : cfg_packet_len;
//    wire [15:0] eff_pkt_frames  = active_pkt_en ? pkt_len_latched : safe_pkt_frames;

//    wire out_last_chan     = (out_chan_cnt == (NUM_CHANNELS - 1));
//    wire last_frame_in_pkt = (frame_cnt    >= (eff_pkt_frames - 16'd1));

//    // Packet-aligned enable: turns ON strictly on bin 0, stays ON until full packet finishes
//    wire gate_en      = (enable && in_first_chan) || active_pkt_en;
//    wire chan_aligned = (in_chan == out_chan_cnt) && !drop_rest_of_frame;

//    // Permanent non-blocking upstream: DSP pipeline never stalls
//    assign s_axis_tready = 1'b1;

//    assign m_axis_tdata  = s_axis_tdata;
//    assign m_axis_tvalid = s_axis_tvalid && gate_en && chan_aligned;
//    assign m_axis_tkeep  = {(DATA_WIDTH/8){1'b1}};

//    // Assert TLAST strictly on the final bin of the final frame in the packet
//    assign m_axis_tlast  = m_axis_tvalid && out_last_chan && last_frame_in_pkt;

//    always @(posedge clk) begin
//        if (!rst_n) begin
//            out_chan_cnt       <= {CHAN_BITS{1'b0}};
//            frame_cnt          <= 16'd0;
//            pkt_len_latched    <= 16'd1;
//            active_pkt_en      <= 1'b0;
//            drop_rest_of_frame <= 1'b0;
//            mid_frame_drop     <= 1'b0;
//        end else if (!gate_en) begin
//            out_chan_cnt       <= {CHAN_BITS{1'b0}};
//            frame_cnt          <= 16'd0;
//            active_pkt_en      <= 1'b0;
//            drop_rest_of_frame <= 1'b0;
//        end else if (s_axis_tvalid) begin
//            // Clear frame-drop mask at the end of every incoming upstream frame
//            if (in_last_chan) begin
//                drop_rest_of_frame <= 1'b0;
//            end

//            if (chan_aligned && m_axis_tready) begin
//                // Latch packet length at the first beat of a new packet
//                if (!active_pkt_en) begin
//                    pkt_len_latched <= safe_pkt_frames;
//                end

//                if (out_last_chan) begin
//                    out_chan_cnt <= {CHAN_BITS{1'b0}};

//                    if (last_frame_in_pkt) begin
//                        // Complete packet finished (TLAST just transferred)
//                        frame_cnt     <= 16'd0;
//                        active_pkt_en <= 1'b0;
//                    end else begin
//                        frame_cnt     <= frame_cnt + 16'd1;
//                        active_pkt_en <= 1'b1;
//                    end
//                end else begin
//                    out_chan_cnt  <= out_chan_cnt + 1'b1;
//                    active_pkt_en <= 1'b1;
//                end
//            end else if (chan_aligned && !m_axis_tready) begin
//                // Pre-DMA FIFO is full: drop whole frame if stalled at bin 0
//                if (out_chan_cnt == {CHAN_BITS{1'b0}}) begin
//                    if (!in_last_chan) begin
//                        drop_rest_of_frame <= 1'b1;
//                    end
//                end else begin
//                    mid_frame_drop <= 1'b1;
//                end
//            end
//        end
//    end

//endmodule