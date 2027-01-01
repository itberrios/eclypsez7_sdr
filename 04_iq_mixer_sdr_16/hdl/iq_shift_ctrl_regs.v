`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/31/2026 09:00:47 PM
// Design Name: 
// Module Name: iq_shift_ctrl_regs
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
// iq_shift_ctrl_regs.v
// Modular AXI4-Lite control & clip-telemetry block for dual-channel
// axis_iq_shift_sat instances in Vivado Block Design (Module Reference).
//
// Clocking:
//   Clock s_axi_aclk on the same 122.88 MHz clock domain as axis_iq_shift_sat
//   and connect s_axi to AXI SmartConnect (SmartConnect inserts the PS->PL
//   AXI clock-domain converter automatically).
//
// Register Map (32-bit word aligned):
//   0x00 : REG_SHIFT_CH1   [R/W]   [3:0]  cfg_shift_ch1 (clamped to MAX_SHIFT)
//   0x04 : REG_SHIFT_CH2   [R/W]   [3:0]  cfg_shift_ch2 (clamped to MAX_SHIFT)
//   0x08 : REG_CLIP_STATUS [R/W1C] [0]    ch1 sticky clip flag
//                                  [1]    ch2 sticky clip flag
//   0x0C : REG_CLIP_COUNT  [R/W1C] [15:0] ch1 saturating clip count (max 0xFFFF)
//                                  [31:16] ch2 saturating clip count (max 0xFFFF)
// ============================================================================
module iq_shift_ctrl_regs #(
    parameter integer SHIFT_WIDTH        = 4,
    parameter integer MAX_SHIFT          = 12,
    parameter integer DEFAULT_SHIFT_CH1  = 4,
    parameter integer DEFAULT_SHIFT_CH2  = 4,
    parameter integer LED_HOLD_CYCLES    = 12288000, // 100 ms @ 122.88 MHz
    parameter integer C_S_AXI_ADDR_WIDTH = 4,
    parameter integer C_S_AXI_DATA_WIDTH = 32
)(
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 s_axi_aclk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn" *)
    input  wire                              s_axi_aclk,

    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 s_axi_aresetn RST" *)
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *)
    input  wire                              s_axi_aresetn,

    // AXI4-Lite Slave Interface
    input  wire [C_S_AXI_ADDR_WIDTH-1:0]     s_axi_awaddr,
    input  wire [2:0]                        s_axi_awprot,
    input  wire                              s_axi_awvalid,
    output wire                              s_axi_awready,

    input  wire [C_S_AXI_DATA_WIDTH-1:0]     s_axi_wdata,
    input  wire [(C_S_AXI_DATA_WIDTH/8)-1:0] s_axi_wstrb,
    input  wire                              s_axi_wvalid,
    output wire                              s_axi_wready,

    output wire [1:0]                        s_axi_bresp,
    output reg                               s_axi_bvalid,
    input  wire                              s_axi_bready,

    input  wire [C_S_AXI_ADDR_WIDTH-1:0]     s_axi_araddr,
    input  wire [2:0]                        s_axi_arprot,
    input  wire                              s_axi_arvalid,
    output wire                              s_axi_arready,

    output reg  [C_S_AXI_DATA_WIDTH-1:0]     s_axi_rdata,
    output wire [1:0]                        s_axi_rresp,
    output reg                               s_axi_rvalid,
    input  wire                              s_axi_rready,

    // Control Outputs to axis_iq_shift_sat_ch1 / ch2
    output reg  [SHIFT_WIDTH-1:0]            cfg_shift_ch1,
    output reg  [SHIFT_WIDTH-1:0]            cfg_shift_ch2,

    // 1-Cycle Clip Strobes from axis_iq_shift_sat_ch1 / ch2
    input  wire                              ch1_clip_pulse,
    input  wire                              ch2_clip_pulse,

    // Optional Pulse-Stretched LED Indicators (leave unconnected if unused)
    output wire                              ch1_clip_led,
    output wire                              ch2_clip_led
);

    localparam integer LED_CNT_W = (LED_HOLD_CYCLES > 0) ? $clog2(LED_HOLD_CYCLES + 1) : 1;

    // ------------------------------------------------------------------------
    // AXI4-Lite Write Channel (supports AW-first, W-first, or simultaneous)
    // ------------------------------------------------------------------------
    reg                              aw_captured;
    reg                              w_captured;
    reg [C_S_AXI_ADDR_WIDTH-1:0]     awaddr_reg;
    reg [C_S_AXI_DATA_WIDTH-1:0]     wdata_reg;
    reg [(C_S_AXI_DATA_WIDTH/8)-1:0] wstrb_reg;

    assign s_axi_awready = !aw_captured && !s_axi_bvalid;
    assign s_axi_wready  = !w_captured  && !s_axi_bvalid;
    assign s_axi_bresp   = 2'b00; // OKAY

    wire aw_fire = s_axi_awvalid && s_axi_awready;
    wire w_fire  = s_axi_wvalid  && s_axi_wready;

    wire wr_do   = (aw_captured || aw_fire) && (w_captured || w_fire) && !s_axi_bvalid;

    wire [C_S_AXI_ADDR_WIDTH-1:0]     wr_addr = aw_captured ? awaddr_reg : s_axi_awaddr;
    wire [C_S_AXI_DATA_WIDTH-1:0]     wr_data = w_captured  ? wdata_reg  : s_axi_wdata;
    wire [(C_S_AXI_DATA_WIDTH/8)-1:0] wr_strb = w_captured  ? wstrb_reg  : s_axi_wstrb;

    wire [SHIFT_WIDTH-1:0] wr_shift_clamped =
        (wr_data > MAX_SHIFT) ? MAX_SHIFT[SHIFT_WIDTH-1:0] : wr_data[SHIFT_WIDTH-1:0];

    wire clr_ch1_flag = wr_do && (wr_addr[3:2] == 2'h2) && wr_strb[0] && wr_data[0];
    wire clr_ch2_flag = wr_do && (wr_addr[3:2] == 2'h2) && wr_strb[0] && wr_data[1];

    wire clr_ch1_cnt  = wr_do && (wr_addr[3:2] == 2'h3) && (|wr_strb[1:0]) && (|wr_data[15:0]);
    wire clr_ch2_cnt  = wr_do && (wr_addr[3:2] == 2'h3) && (|wr_strb[3:2]) && (|wr_data[31:16]);

    // ------------------------------------------------------------------------
    // Internal Clip Telemetry & LED Stretcher Registers
    // ------------------------------------------------------------------------
    reg                 ch1_clip_sticky;
    reg                 ch2_clip_sticky;
    reg [15:0]          ch1_clip_cnt;
    reg [15:0]          ch2_clip_cnt;
    reg [LED_CNT_W-1:0] ch1_led_cnt;
    reg [LED_CNT_W-1:0] ch2_led_cnt;

    assign ch1_clip_led = (ch1_led_cnt != {LED_CNT_W{1'b0}});
    assign ch2_clip_led = (ch2_led_cnt != {LED_CNT_W{1'b0}});

    always @(posedge s_axi_aclk) begin
        if (!s_axi_aresetn) begin
            aw_captured     <= 1'b0;
            w_captured      <= 1'b0;
            awaddr_reg      <= {C_S_AXI_ADDR_WIDTH{1'b0}};
            wdata_reg       <= {C_S_AXI_DATA_WIDTH{1'b0}};
            wstrb_reg       <= {(C_S_AXI_DATA_WIDTH/8){1'b0}};
            s_axi_bvalid    <= 1'b0;

            cfg_shift_ch1   <= DEFAULT_SHIFT_CH1[SHIFT_WIDTH-1:0];
            cfg_shift_ch2   <= DEFAULT_SHIFT_CH2[SHIFT_WIDTH-1:0];

            ch1_clip_sticky <= 1'b0;
            ch2_clip_sticky <= 1'b0;
            ch1_clip_cnt    <= 16'd0;
            ch2_clip_cnt    <= 16'd0;
            ch1_led_cnt     <= {LED_CNT_W{1'b0}};
            ch2_led_cnt     <= {LED_CNT_W{1'b0}};
        end else begin
            // Write channel handshake tracking
            if (wr_do) begin
                aw_captured  <= 1'b0;
                w_captured   <= 1'b0;
                s_axi_bvalid <= 1'b1;

                case (wr_addr[3:2])
                    2'h0: begin
                        if (wr_strb[0]) begin
                            cfg_shift_ch1 <= wr_shift_clamped;
                        end
                    end
                    2'h1: begin
                        if (wr_strb[0]) begin
                            cfg_shift_ch2 <= wr_shift_clamped;
                        end
                    end
                    default: ; // 2'h2 and 2'h3 W1C handled below with clip priority
                endcase
            end else begin
                if (aw_fire) begin
                    aw_captured <= 1'b1;
                    awaddr_reg  <= s_axi_awaddr;
                end
                if (w_fire) begin
                    w_captured <= 1'b1;
                    wdata_reg  <= s_axi_wdata;
                    wstrb_reg  <= s_axi_wstrb;
                end
                if (s_axi_bvalid && s_axi_bready) begin
                    s_axi_bvalid <= 1'b0;
                end
            end

            // Sticky clip flags (live clip takes priority over simultaneous W1C)
            if (ch1_clip_pulse) begin
                ch1_clip_sticky <= 1'b1;
            end else if (clr_ch1_flag) begin
                ch1_clip_sticky <= 1'b0;
            end

            if (ch2_clip_pulse) begin
                ch2_clip_sticky <= 1'b1;
            end else if (clr_ch2_flag) begin
                ch2_clip_sticky <= 1'b0;
            end

            // 16-bit saturating clip counters
            if (clr_ch1_cnt) begin
                ch1_clip_cnt <= ch1_clip_pulse ? 16'd1 : 16'd0;
            end else if (ch1_clip_pulse && (ch1_clip_cnt != 16'hFFFF)) begin
                ch1_clip_cnt <= ch1_clip_cnt + 16'd1;
            end

            if (clr_ch2_cnt) begin
                ch2_clip_cnt <= ch2_clip_pulse ? 16'd1 : 16'd0;
            end else if (ch2_clip_pulse && (ch2_clip_cnt != 16'hFFFF)) begin
                ch2_clip_cnt <= ch2_clip_cnt + 16'd1;
            end

            // Optional LED pulse stretchers
            if (ch1_clip_pulse) begin
                ch1_led_cnt <= LED_HOLD_CYCLES[LED_CNT_W-1:0];
            end else if (ch1_led_cnt != {LED_CNT_W{1'b0}}) begin
                ch1_led_cnt <= ch1_led_cnt - 1'b1;
            end

            if (ch2_clip_pulse) begin
                ch2_led_cnt <= LED_HOLD_CYCLES[LED_CNT_W-1:0];
            end else if (ch2_led_cnt != {LED_CNT_W{1'b0}}) begin
                ch2_led_cnt <= ch2_led_cnt - 1'b1;
            end
        end
    end

    // ------------------------------------------------------------------------
    // AXI4-Lite Read Channel
    // ------------------------------------------------------------------------
    assign s_axi_arready = !s_axi_rvalid;
    assign s_axi_rresp   = 2'b00; // OKAY

    always @(posedge s_axi_aclk) begin
        if (!s_axi_aresetn) begin
            s_axi_rvalid <= 1'b0;
            s_axi_rdata  <= {C_S_AXI_DATA_WIDTH{1'b0}};
        end else if (s_axi_arvalid && s_axi_arready) begin
            s_axi_rvalid <= 1'b1;
            case (s_axi_araddr[3:2])
                2'h0:    s_axi_rdata <= {{(C_S_AXI_DATA_WIDTH-SHIFT_WIDTH){1'b0}}, cfg_shift_ch1};
                2'h1:    s_axi_rdata <= {{(C_S_AXI_DATA_WIDTH-SHIFT_WIDTH){1'b0}}, cfg_shift_ch2};
                2'h2:    s_axi_rdata <= {30'd0, ch2_clip_sticky, ch1_clip_sticky};
                2'h3:    s_axi_rdata <= {ch2_clip_cnt, ch1_clip_cnt};
                default: s_axi_rdata <= {C_S_AXI_DATA_WIDTH{1'b0}};
            endcase
        end else if (s_axi_rvalid && s_axi_rready) begin
            s_axi_rvalid <= 1'b0;
        end
    end

endmodule
