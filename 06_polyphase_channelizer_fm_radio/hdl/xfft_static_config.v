`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 11/29/2026 09:16:23 PM
// Design Name: 
// Module Name: xfft_static_config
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


/*
 * Sets a static config for the 128-point Pipelined, Streaming I/O XFFT Block.
 * Reference: https://docs.amd.com/r/en-US/pg109-xfft/Configuration-Channel
 *
 * 128-point XFFT S_AXIS_CONFIG TDATA bit layout (16-bit, zero-padded):
 *   [15:9] : 7'b0            (Zero padding)
 *   [8:1]  : SCALE_SCH[7:0]  (4 stage pairs: [8:7]=01, [6:5]=10, [4:3]=10, [2:1]=10 -> 1/128 total)
 *   [0]    : FWD_INV         (1'b1 = Forward FFT, 1'b0 = Inverse FFT)
 *
 * Default CFG_VALUE = {7'b0, 8'b01_10_10_10, 1'b1} = 16'h00D5
 */

module xfft_static_config #(
    parameter integer         CFG_WIDTH = 16,
    parameter [CFG_WIDTH-1:0] CFG_VALUE = 16'h0001 //  16'h00D5  // Forward FFT + 0x6A scale_sch (1/128)
) (
    input  wire                 aclk,
    input  wire                 aresetn,

    // AXI4-Stream Master -> connect directly to xfft S_AXIS_CONFIG
    output wire [CFG_WIDTH-1:0] m_axis_config_tdata,
    output reg                  m_axis_config_tvalid,
    input  wire                 m_axis_config_tready
);

    reg cfg_done;
    assign m_axis_config_tdata = CFG_VALUE;

    always @(posedge aclk) begin
        if (!aresetn) begin
            cfg_done             <= 1'b0;
            m_axis_config_tvalid <= 1'b0;
        end else if (!cfg_done) begin
            m_axis_config_tvalid <= 1'b1;
            if (m_axis_config_tvalid && m_axis_config_tready) begin
                cfg_done             <= 1'b1;
                m_axis_config_tvalid <= 1'b0;
            end
        end
    end

endmodule