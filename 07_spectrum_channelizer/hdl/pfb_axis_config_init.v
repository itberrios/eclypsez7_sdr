`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 11/29/2026 08:52:27 PM
// Design Name: 
// Module Name: pfb_axis_config_init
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


// polyphase filter bank FIR config for 128 polyphase filterbank

module pfb_axis_config_init #(
    parameter integer NUM_CHANNELS = 128,
    parameter integer TDATA_WIDTH  = 8
) (
    input  wire                   aclk,
    input  wire                   aresetn,

    // AXI4-Stream Master -> FIR Compiler S_AXIS_CONFIG
    output wire [TDATA_WIDTH-1:0] m_axis_config_tdata,
    output wire                   m_axis_config_tvalid,
    input  wire                   m_axis_config_tready,
    output wire                   m_axis_config_tlast,

    // Optional status flag (goes high once all 128 channels are configured)
    output reg                    cfg_done
);

    localparam integer LAST_IDX = NUM_CHANNELS - 1;

    reg [TDATA_WIDTH-1:0] ch_idx;

    assign m_axis_config_tdata  = ch_idx;
    assign m_axis_config_tvalid = ~cfg_done;
    assign m_axis_config_tlast  = (ch_idx == LAST_IDX[TDATA_WIDTH-1:0]);

    always @(posedge aclk) begin
        if (!aresetn) begin
            ch_idx   <= {TDATA_WIDTH{1'b0}};
            cfg_done <= 1'b0;
        end else if (!cfg_done && m_axis_config_tready) begin
            if (ch_idx == LAST_IDX[TDATA_WIDTH-1:0]) begin
                cfg_done <= 1'b1;
            end else begin
                ch_idx <= ch_idx + 1'b1;
            end
        end
    end

endmodule
