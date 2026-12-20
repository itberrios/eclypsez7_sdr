`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Module Name: fm_phase_differentiator
// Description: Multi-channel interleaved AXI4-Stream FM phase differentiator.
//              Uses an N-stage shift register so interleaved bins/channels
//              differentiate against their own previous phase sample, while
//              passing TUSER (XK_INDEX) and TLAST through cycle-aligned.
//////////////////////////////////////////////////////////////////////////////////


/*
    Note: The first NUM_CHANNELS output beats will equal the raw initial phase
    of each channel (since phase_prev resets to 0). The downstream audio FIR
    filter will smooth out this single-sample startup transient.

    CORDIC Scaled_Radians uses 2QN format (3 integer bits: 1 sign + 2 integer),
    placing +/-pi (+/-1.0) at +/-2^(DATA_WIDTH-3). Shifting left by 2 bits
    aligns +/-pi to the full-scale signed wrap boundary (+/-2^(DATA_WIDTH-1)),
    so standard two's-complement subtraction wraps seamlessly across +/-pi.
*/

module fm_phase_differentiator #(
    parameter integer DATA_WIDTH   = 16,   // Match CORDIC PHASE_OUT width (e.g., 16 or 32)
    parameter integer NUM_CHANNELS = 128,  // Number of XFFT bins per channel
    parameter integer TUSER_WIDTH  = 8     // Match XFFT XK_INDEX TUSER width (8-bit padded)
)(
    input  wire                   clk,
    input  wire                   resetn,

    // Input from CORDIC (Interleaved Scaled_Radians Phase θ_bin[n] + XFFT TUSER/TLAST)
    input  wire [DATA_WIDTH-1:0]  s_axis_phase_tdata,
    input  wire [TUSER_WIDTH-1:0] s_axis_phase_tuser,
    input  wire                   s_axis_phase_tlast,
    input  wire                   s_axis_phase_tvalid,
    output wire                   s_axis_phase_tready,

    // Output Differentiated Phase (fix16_15: +/-1.0 = +/-pi rad/sample + aligned TUSER/TLAST)
    output reg  [DATA_WIDTH-1:0]  m_axis_diff_tdata,
    output reg  [TUSER_WIDTH-1:0] m_axis_diff_tuser,
    output reg                    m_axis_diff_tlast,
    output reg                    m_axis_diff_tvalid,
    input  wire                   m_axis_diff_tready
);

    // Store left-shifted phase (bottom 2 bits are constant 2'b00 and trimmed by synthesis)
    reg [DATA_WIDTH-1:0] phase_prev [0:NUM_CHANNELS-1];
    integer i;

    // Align CORDIC Scaled_Radians (2QN) -> full-scale Q(N-1) so +/-pi sits at 0x8000
    wire [DATA_WIDTH-1:0] phase_now_aligned = {s_axis_phase_tdata[DATA_WIDTH-3:0], 2'b00};

    // Ready whenever downstream is ready or our output register is currently empty
    assign s_axis_phase_tready = !m_axis_diff_tvalid || m_axis_diff_tready;

    always @(posedge clk or negedge resetn) begin
        if (!resetn) begin
            for (i = 0; i < NUM_CHANNELS; i = i + 1) begin
                phase_prev[i] <= {DATA_WIDTH{1'b0}};
            end
            m_axis_diff_tdata  <= {DATA_WIDTH{1'b0}};
            m_axis_diff_tuser  <= {TUSER_WIDTH{1'b0}};
            m_axis_diff_tlast  <= 1'b0;
            m_axis_diff_tvalid <= 1'b0;
        end else begin
            if (s_axis_phase_tvalid && s_axis_phase_tready) begin
                // Modular 2*pi subtraction against the sample from NUM_CHANNELS beats ago
                m_axis_diff_tdata  <= $signed(phase_now_aligned) - $signed(phase_prev[NUM_CHANNELS-1]);
                m_axis_diff_tuser  <= s_axis_phase_tuser;
                m_axis_diff_tlast  <= s_axis_phase_tlast;
                m_axis_diff_tvalid <= 1'b1;

                // Shift history pipeline forward by 1 beat
                phase_prev[0] <= phase_now_aligned;
                for (i = 1; i < NUM_CHANNELS; i = i + 1) begin
                    phase_prev[i] <= phase_prev[i-1];
                end
            end else if (m_axis_diff_tready) begin
                m_axis_diff_tvalid <= 1'b0;
            end
        end
    end

endmodule



///*
//    Note: The first NUM_CHANNELS output beats will equal the raw initial phase
//    of each channel (since phase_prev resets to 0). The downstream audio FIR
//    filter will smooth out this single-sample startup transient.
//*/

//module fm_phase_differentiator #(
//    parameter integer DATA_WIDTH   = 16,   // Match CORDIC PHASE_OUT width (e.g., 16 or 32)
//    parameter integer NUM_CHANNELS = 128,  // Number of XFFT bins per channel
//    parameter integer TUSER_WIDTH  = 8     // Match XFFT XK_INDEX TUSER width (8-bit padded)
//)(
//    input  wire                   clk,
//    input  wire                   resetn,

//    // Input from CORDIC (Interleaved Phase θ_bin[n] + XFFT TUSER/TLAST)
//    input  wire [DATA_WIDTH-1:0]  s_axis_phase_tdata,
//    input  wire [TUSER_WIDTH-1:0] s_axis_phase_tuser,
//    input  wire                   s_axis_phase_tlast,
//    input  wire                   s_axis_phase_tvalid,
//    output wire                   s_axis_phase_tready,

//    // Output Differentiated Phase (Instantaneous Frequency / Audio + aligned TUSER/TLAST)
//    output reg  [DATA_WIDTH-1:0]  m_axis_diff_tdata,
//    output reg  [TUSER_WIDTH-1:0] m_axis_diff_tuser,
//    output reg                    m_axis_diff_tlast,
//    output reg                    m_axis_diff_tvalid,
//    input  wire                   m_axis_diff_tready
//);

//    reg [DATA_WIDTH-1:0] phase_prev [0:NUM_CHANNELS-1];
//    integer i;

//    // Ready whenever downstream is ready or our output register is currently empty
//    assign s_axis_phase_tready = !m_axis_diff_tvalid || m_axis_diff_tready;

//    always @(posedge clk or negedge resetn) begin
//        if (!resetn) begin
//            for (i = 0; i < NUM_CHANNELS; i = i + 1) begin
//                phase_prev[i] <= {DATA_WIDTH{1'b0}};
//            end
//            m_axis_diff_tdata  <= {DATA_WIDTH{1'b0}};
//            m_axis_diff_tuser  <= {TUSER_WIDTH{1'b0}};
//            m_axis_diff_tlast  <= 1'b0;
//            m_axis_diff_tvalid <= 1'b0;
//        end else begin
//            if (s_axis_phase_tvalid && s_axis_phase_tready) begin
//                // Subtract the sample from NUM_CHANNELS beats ago (same bin).
//                m_axis_diff_tdata  <= $signed(s_axis_phase_tdata) - $signed(phase_prev[NUM_CHANNELS-1]);
//                m_axis_diff_tuser  <= s_axis_phase_tuser;
//                m_axis_diff_tlast  <= s_axis_phase_tlast;
//                m_axis_diff_tvalid <= 1'b1;

//                // Shift history pipeline forward by 1 beat
//                phase_prev[0] <= s_axis_phase_tdata;
//                for (i = 1; i < NUM_CHANNELS; i = i + 1) begin
//                    phase_prev[i] <= phase_prev[i-1];
//                end
//            end else if (m_axis_diff_tready) begin
//                m_axis_diff_tvalid <= 1'b0;
//            end
//        end
//    end

//endmodule