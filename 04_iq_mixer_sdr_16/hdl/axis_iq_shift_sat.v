`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/29/2026 05:54:39 PM
// Design Name: 
// Module Name: axis_iq_shift_sat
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
// axis_iq_shift_sat.v
// 4-lane parallel signed fixed-point barrel shifter with convergent rounding
// (round-half-to-even) and symmetric saturation for Vivado Block Design.
//
// Default configuration:
//   Input  : 4 x 24-bit signed (96-bit AXI4-Stream from frac_fir_5_6)
//   Output : 4 x 16-bit signed (64-bit AXI4-Stream to ch_1_2_interleaver)
//   Shift  : cfg_shift = 0..12 (0 dB to +72.2 dB in 6.02 dB steps)
//            cfg_shift = 0 -> takes top 16 bits [23:8] (same as FIR Out=16)
//            cfg_shift = 8 -> takes bottom 16 bits [15:0] (+48.2 dB, zero-loss)
//            cfg_shift > 8 -> shifts left further, zero-filling LSBs (+54..+72 dB)
// ============================================================================
module axis_iq_shift_sat #(
    parameter integer NUM_LANES   = 4,
    parameter integer IN_WIDTH    = 24,  // Must be > OUT_WIDTH (e.g., 24 or 32)
    parameter integer OUT_WIDTH   = 16,
    parameter integer SHIFT_WIDTH = 4,
    parameter integer MAX_SHIFT   = 12   // Max allowed left shift (<= 2^SHIFT_WIDTH - 1)
)(
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axis:m_axis, ASSOCIATED_RESET aresetn" *)
    input  wire                              aclk,

    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 aresetn RST" *)
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *)
    input  wire                              aresetn,

    // Runtime digital gain: 6.02 dB per step (tie to xlconstant or sdr_ctrl_regs)
    input  wire [SHIFT_WIDTH-1:0]            cfg_shift,

    // AXI4-Stream Slave (from frac_fir_5_6 M_AXIS_DATA)
    input  wire [NUM_LANES*IN_WIDTH-1:0]     s_axis_tdata,
    input  wire                              s_axis_tvalid,
    output wire                              s_axis_tready,

    // AXI4-Stream Master (to ch_1_2_interleaver S_AXIS)
    output reg  [NUM_LANES*OUT_WIDTH-1:0]    m_axis_tdata,
    output reg                               m_axis_tvalid,
    input  wire                              m_axis_tready,

    // High for 1 cycle whenever any lane saturates on a valid output beat
    output reg                               clip_detect
);

    localparam integer RSHIFT = IN_WIDTH - OUT_WIDTH;         // 8 for 24->16
    localparam integer EXT_W  = IN_WIDTH + MAX_SHIFT + 1;     // 37 bits signed
    localparam integer BASE_W = EXT_W - RSHIFT;               // 29 bits signed

    localparam [RSHIFT-1:0] HALF_LSB = {1'b1, {(RSHIFT-1){1'b0}}};

    localparam signed [OUT_WIDTH-1:0] OUT_MAX = {1'b0, {(OUT_WIDTH-1){1'b1}}};
    localparam signed [OUT_WIDTH-1:0] OUT_MIN = {1'b1, {(OUT_WIDTH-1){1'b0}}};

    localparam signed [BASE_W-1:0] MAX_LIMIT = {{(BASE_W-OUT_WIDTH){1'b0}}, OUT_MAX};
    localparam signed [BASE_W-1:0] MIN_LIMIT = {{(BASE_W-OUT_WIDTH){1'b1}}, OUT_MIN};

    // Clamp cfg_shift to MAX_SHIFT to guard against out-of-range register writes
    wire [SHIFT_WIDTH-1:0] shift_clamped =
        (cfg_shift > MAX_SHIFT[SHIFT_WIDTH-1:0]) ? MAX_SHIFT[SHIFT_WIDTH-1:0] : cfg_shift;

    // Single-stage AXI4-Stream backpressure handshake
    assign s_axis_tready = !m_axis_tvalid || m_axis_tready;

    wire [NUM_LANES*OUT_WIDTH-1:0] next_tdata;
    wire [NUM_LANES-1:0]           lane_clipped;

    genvar i;
    generate
        for (i = 0; i < NUM_LANES; i = i + 1) begin : gen_lane
            wire signed [IN_WIDTH-1:0] lane_in =
                s_axis_tdata[(i+1)*IN_WIDTH-1 : i*IN_WIDTH];

            // Sign-extend before left-shifting so no bits are lost prior to rounding
            wire signed [EXT_W-1:0] lane_ext =
                {{(EXT_W-IN_WIDTH){lane_in[IN_WIDTH-1]}}, lane_in};

            wire signed [EXT_W-1:0] shifted = lane_ext <<< shift_clamped;

            // Arithmetic right shift (floor) + convergent rounding (half-to-even)
            wire signed [BASE_W-1:0] base_val = shifted >>> RSHIFT;
            wire        [RSHIFT-1:0] frac_val = shifted[RSHIFT-1:0];
            wire                     lsb_bit  = shifted[RSHIFT];
            wire                     round_up = (frac_val > HALF_LSB) ||
                                                ((frac_val == HALF_LSB) && lsb_bit);

            wire signed [BASE_W-1:0] rounded =
                base_val + $signed({{(BASE_W-1){1'b0}}, round_up});

            // Symmetric saturation check
            wire ovf_pos = (rounded > MAX_LIMIT);
            wire ovf_neg = (rounded < MIN_LIMIT);

            assign lane_clipped[i] = ovf_pos || ovf_neg;
            assign next_tdata[(i+1)*OUT_WIDTH-1 : i*OUT_WIDTH] =
                ovf_pos ? OUT_MAX :
                ovf_neg ? OUT_MIN :
                          rounded[OUT_WIDTH-1:0];
        end
    endgenerate

    always @(posedge aclk) begin
        if (!aresetn) begin
            m_axis_tvalid <= 1'b0;
            m_axis_tdata  <= {(NUM_LANES*OUT_WIDTH){1'b0}};
            clip_detect   <= 1'b0;
        end else if (s_axis_tready) begin
            m_axis_tvalid <= s_axis_tvalid;
            if (s_axis_tvalid) begin
                m_axis_tdata <= next_tdata;
                clip_detect  <= |lane_clipped;
            end else begin
                clip_detect  <= 1'b0;
            end
        end else begin
            // Downstream stall: hold m_axis_tvalid/tdata, but clear clip_detect
            // so each clipped beat produces strictly a 1-cycle event strobe.
            clip_detect <= 1'b0;
        end
    end

endmodule
