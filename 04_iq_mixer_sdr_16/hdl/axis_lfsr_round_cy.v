`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/29/2026 08:23:49 AM
// Design Name: 
// Module Name: axis_lfsr_round_cy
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


module axis_lfsr_round_cy #(
    // Must be non-zero; use different seeds for Ch1 and Ch2
    parameter [30:0] SEED = 31'h5A5A_A5A5
)(
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF M_AXIS, ASSOCIATED_RESET aresetn" *)
    input  wire        aclk,

    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 aresetn RST" *)
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *)
    input  wire        aresetn,

    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 M_AXIS TDATA" *)
    output wire [7:0]  m_axis_tdata,

    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 M_AXIS TVALID" *)
    output reg         m_axis_tvalid,

    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 M_AXIS TREADY" *)
    input  wire        m_axis_tready
);

    // Guard against an accidental all-zero seed (LFSR lockup state)
    localparam [30:0] SAFE_SEED = (SEED == 31'd0) ? 31'h0000_0001 : SEED;

    reg [30:0] lfsr;

    // Primitive polynomial: x^31 + x^28 + 1 (0-based taps: bits 30 and 27)
    wire feedback = lfsr[30] ^ lfsr[27];

    // PG104 S_AXIS_CTRL: bit 0 = ROUND_CY, bits [7:1] = 0
    assign m_axis_tdata = {7'b0, lfsr[0]};

    always @(posedge aclk) begin
        if (!aresetn) begin
            lfsr          <= SAFE_SEED;
            m_axis_tvalid <= 1'b0;
        end else begin
            m_axis_tvalid <= 1'b1;

            // Advance only on a completed AXI4-Stream handshake so TDATA
            // remains stable whenever TVALID=1 and TREADY=0
            if (m_axis_tvalid && m_axis_tready) begin
                lfsr <= {lfsr[29:0], feedback};
            end
        end
    end

endmodule