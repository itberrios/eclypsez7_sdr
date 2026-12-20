`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Module Name: axis_dual_channel_combiner
// Description: Synchronizes two 16-bit 128-bin AXI4-Stream channels on bin 0
//              (tuser == 0), then continuously packs them in lock-step into a
//              32-bit stream ({Ch2, Ch1}) ordered from bin 0 to 127 with TLAST
//              asserted on bin 127. Monitors xfft event_frame_started skew.
//////////////////////////////////////////////////////////////////////////////////

module axis_dual_channel_combiner #(
    parameter integer NUM_BINS    = 128,
    parameter integer DATA_WIDTH  = 16,
    parameter integer TUSER_WIDTH = 8
) (
    input  wire                       aclk,
    input  wire                       aresetn,

    // Channel 1 Input (from Ch1 FM Phase Differentiator)
    input  wire [DATA_WIDTH-1:0]      s_axis_ch1_tdata,
    input  wire [TUSER_WIDTH-1:0]     s_axis_ch1_tuser,
    input  wire                       s_axis_ch1_tlast,
    input  wire                       s_axis_ch1_tvalid,
    output wire                       s_axis_ch1_tready,

    // Channel 2 Input (from Ch2 FM Phase Differentiator)
    input  wire [DATA_WIDTH-1:0]      s_axis_ch2_tdata,
    input  wire [TUSER_WIDTH-1:0]     s_axis_ch2_tuser,
    input  wire                       s_axis_ch2_tlast,
    input  wire                       s_axis_ch2_tvalid,
    output wire                       s_axis_ch2_tready,

    // Optional diagnostic pulses from ch1_xfft / ch2_xfft
    input  wire                       ch1_event_frame_started,
    input  wire                       ch2_event_frame_started,

    // Combined Output ({Ch2[15:0], Ch1[15:0]}) -> Audio FIR / Packetizer
    output reg  [(2*DATA_WIDTH)-1:0]  m_axis_tdata,
    output reg  [TUSER_WIDTH-1:0]     m_axis_tuser,
    output reg                        m_axis_tlast,
    output reg                        m_axis_tvalid,
    input  wire                       m_axis_tready,

    // Status flags (for ILA / debug; never stall data flow)
    output reg                        locked,
    output reg                        sync_error,
    output reg                        frame_start_skew
);

    localparam integer BIN_WIDTH = (NUM_BINS > 1) ? $clog2(NUM_BINS) : 1;

    localparam [BIN_WIDTH-1:0] ZERO_BIN = {BIN_WIDTH{1'b0}};
    localparam [BIN_WIDTH-1:0] LAST_BIN = NUM_BINS - 1;

    wire [BIN_WIDTH-1:0] ch1_bin = s_axis_ch1_tuser[BIN_WIDTH-1:0];
    wire [BIN_WIDTH-1:0] ch2_bin = s_axis_ch2_tuser[BIN_WIDTH-1:0];

    wire ch1_at_zero = s_axis_ch1_tvalid && (ch1_bin == ZERO_BIN);
    wire ch2_at_zero = s_axis_ch2_tvalid && (ch2_bin == ZERO_BIN);
    wire out_ready   = !m_axis_tvalid || m_axis_tready;

    // Barrier sync condition: both channels valid at bin 0 and output register ready
    wire sync_fire   = !locked && ch1_at_zero && ch2_at_zero && out_ready;

    // Lock-step transfer once running
    wire locked_fire = locked && s_axis_ch1_tvalid && s_axis_ch2_tvalid && out_ready;

    // Handshake control:
    // - Before lock: flush any bin != 0; hold at bin == 0 until both channels align.
    // - After lock:  strict lock-step so Ch1 and Ch2 never advance independently.
    assign s_axis_ch1_tready = locked ? (s_axis_ch2_tvalid && out_ready)
                                      : (sync_fire || (s_axis_ch1_tvalid && (ch1_bin != ZERO_BIN)));

    assign s_axis_ch2_tready = locked ? (s_axis_ch1_tvalid && out_ready)
                                      : (sync_fire || (s_axis_ch2_tvalid && (ch2_bin != ZERO_BIN)));

    reg [BIN_WIDTH-1:0] expected_bin;

    always @(posedge aclk) begin
        if (!aresetn) begin
            locked           <= 1'b0;
            sync_error       <= 1'b0;
            frame_start_skew <= 1'b0;
            expected_bin     <= ZERO_BIN;
            m_axis_tdata     <= {(2*DATA_WIDTH){1'b0}};
            m_axis_tuser     <= {TUSER_WIDTH{1'b0}};
            m_axis_tlast     <= 1'b0;
            m_axis_tvalid    <= 1'b0;
        end else begin
            // Sticky flag if the two xfft blocks start ingesting a frame on different cycles
            if (ch1_event_frame_started ^ ch2_event_frame_started) begin
                frame_start_skew <= 1'b1;
            end

            if (sync_fire || locked_fire) begin
                locked        <= 1'b1;
                m_axis_tdata  <= {s_axis_ch2_tdata, s_axis_ch1_tdata};
                m_axis_tuser  <= {{(TUSER_WIDTH-BIN_WIDTH){1'b0}}, ch1_bin};
                m_axis_tlast  <= (ch1_bin == LAST_BIN);
                m_axis_tvalid <= 1'b1;

                // Flag any unexpected bin mismatch without halting the stream
                if (locked_fire && ((ch1_bin != ch2_bin) || (ch1_bin != expected_bin))) begin
                    sync_error <= 1'b1;
                end

                // Advance expected bin tracker (0 -> 1 -> ... -> 127 -> 0)
                if (sync_fire) begin
                    expected_bin <= {{(BIN_WIDTH-1){1'b0}}, 1'b1};
                end else if (expected_bin == LAST_BIN) begin
                    expected_bin <= ZERO_BIN;
                end else begin
                    expected_bin <= expected_bin + 1'b1;
                end
            end else if (m_axis_tready) begin
                m_axis_tvalid <= 1'b0;
            end
        end
    end

endmodule