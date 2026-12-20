`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Company: 
// Engineer: 
// 
// Create Date: 12/05/2026 04:18:49 PM
// Design Name: 
// Module Name: axis_spectrum_capture_axi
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
// Module : axis_spectrum_capture_axi
// Purpose: AXI4-Lite slave register wrapper for axis_spectrum_capture_ctrl
//
// Register Map (32-bit word aligned):
//   0x00  REG_CTRL         [R/W] [0]=enable, [1]=one_shot, [3:2]=ch_mode,
//                                [4]=clear_drop (write-1 auto-clearing pulse)
//   0x04  REG_BIN_MASK_0   [R/W] cfg_bin_mask[31:0]   (bins 0..31)
//   0x08  REG_BIN_MASK_1   [R/W] cfg_bin_mask[63:32]  (bins 32..63)
//   0x0C  REG_BIN_MASK_2   [R/W] cfg_bin_mask[95:64]  (bins 64..95)
//   0x10  REG_BIN_MASK_3   [R/W] cfg_bin_mask[127:96] (bins 96..127)
//   0x14  REG_PKT_FRAMES   [R/W] [23:0] frames per TLAST packet (P)
//   0x18  REG_BURST_FRAMES [R/W] [23:0] frames per burst (K; 0 = continuous)
//   0x1C  REG_SKIP_FRAMES  [R/W] [23:0] frames skipped between bursts (M)
//   0x20  REG_STATUS       [RO]  [0]=busy, [1]=done, [2]=drop_sticky,
//                                [31:8]=frames_captured[23:0]
//   0x24  REG_ID           [RO]  32'h5350_4301 ("SPC\x01" connectivity check)
//////////////////////////////////////////////////////////////////////////////////

module axis_spectrum_capture_axi #(
    parameter integer DROP_ON_FULL = 0
)(
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 aclk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi:s_axis:m_axis, ASSOCIATED_RESET aresetn, FREQ_HZ 122880000" *)
    input  wire        aclk,

    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 aresetn RST" *)
    (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_LOW" *)
    input  wire        aresetn,

    // -------------------------------------------------------------------------
    // AXI4-Lite Slave Control Interface (4 KB window, 6-bit byte address)
    // -------------------------------------------------------------------------
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi AWADDR" *)
    (* X_INTERFACE_PARAMETER = "PROTOCOL AXI4LITE, DATA_WIDTH 32, ADDR_WIDTH 6" *)
    input  wire [5:0]  s_axi_awaddr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi AWPROT" *)
    input  wire [2:0]  s_axi_awprot,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi AWVALID" *)
    input  wire        s_axi_awvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi AWREADY" *)
    output wire        s_axi_awready,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi WDATA" *)
    input  wire [31:0] s_axi_wdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi WSTRB" *)
    input  wire [3:0]  s_axi_wstrb,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi WVALID" *)
    input  wire        s_axi_wvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi WREADY" *)
    output wire        s_axi_wready,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi BRESP" *)
    output wire [1:0]  s_axi_bresp,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi BVALID" *)
    output reg         s_axi_bvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi BREADY" *)
    input  wire        s_axi_bready,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi ARADDR" *)
    input  wire [5:0]  s_axi_araddr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi ARPROT" *)
    input  wire [2:0]  s_axi_arprot,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi ARVALID" *)
    input  wire        s_axi_arvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi ARREADY" *)
    output wire        s_axi_arready,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi RDATA" *)
    output reg  [31:0] s_axi_rdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi RRESP" *)
    output wire [1:0]  s_axi_rresp,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi RVALID" *)
    output reg         s_axi_rvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 s_axi RREADY" *)
    input  wire        s_axi_rready,

    // -------------------------------------------------------------------------
    // Slave AXI4-Stream Input (64-bit {Ch2_Q, Ch2_I, Ch1_Q, Ch1_I})
    // -------------------------------------------------------------------------
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_axis TDATA" *)
    input  wire [63:0] s_axis_tdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_axis TUSER" *)
    input  wire [7:0]  s_axis_tuser,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_axis TLAST" *)
    input  wire        s_axis_tlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_axis TVALID" *)
    input  wire        s_axis_tvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 s_axis TREADY" *)
    output wire        s_axis_tready,

    // -------------------------------------------------------------------------
    // Master AXI4-Stream Output (64-bit to axis_data_fifo -> axi_dma_0 S2MM)
    // -------------------------------------------------------------------------
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_axis TDATA" *)
    output wire [63:0] m_axis_tdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_axis TKEEP" *)
    output wire [7:0]  m_axis_tkeep,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_axis TLAST" *)
    output wire        m_axis_tlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_axis TVALID" *)
    output wire        m_axis_tvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:axis:1.0 m_axis TREADY" *)
    input  wire        m_axis_tready
);

    localparam [31:0] CORE_ID = 32'h5350_4301; // "SPC\x01"

    // -------------------------------------------------------------------------
    // Control & Configuration Registers
    // -------------------------------------------------------------------------
    reg         reg_enable;
    reg         reg_one_shot;
    reg [1:0]   reg_ch_mode;
    reg         reg_clear_drop;

    reg [31:0]  reg_bin_mask_0;
    reg [31:0]  reg_bin_mask_1;
    reg [31:0]  reg_bin_mask_2;
    reg [31:0]  reg_bin_mask_3;

    reg [23:0]  reg_pkt_frames;
    reg [23:0]  reg_burst_frames;
    reg [23:0]  reg_skip_frames;

    // Status wires from core
    wire        status_busy;
    wire        status_done;
    wire        status_drop_sticky;
    wire [23:0] status_frames_captured;

    // -------------------------------------------------------------------------
    // Decoupled AXI4-Lite Write Channel (handles AW & W in any order)
    // -------------------------------------------------------------------------
    reg        aw_captured;
    reg [5:0]  aw_addr_r;
    reg        w_captured;
    reg [31:0] w_data_r;
    reg [3:0]  w_strb_r;

    assign s_axi_awready = !aw_captured && !s_axi_bvalid;
    assign s_axi_wready  = !w_captured  && !s_axi_bvalid;
    assign s_axi_bresp   = 2'b00; // OKAY

    wire        aw_fire  = s_axi_awvalid && s_axi_awready;
    wire        w_fire   = s_axi_wvalid  && s_axi_wready;
    wire        do_write = (aw_captured || aw_fire) && (w_captured || w_fire);

    wire [3:0]  wr_word  = aw_captured ? aw_addr_r[5:2] : s_axi_awaddr[5:2];
    wire [31:0] wr_data  = w_captured  ? w_data_r       : s_axi_wdata;
    wire [3:0]  wr_strb  = w_captured  ? w_strb_r       : s_axi_wstrb;

    always @(posedge aclk) begin
        if (!aresetn) begin
            aw_captured      <= 1'b0;
            aw_addr_r        <= 6'd0;
            w_captured       <= 1'b0;
            w_data_r         <= 32'd0;
            w_strb_r         <= 4'd0;
            s_axi_bvalid     <= 1'b0;

            reg_enable       <= 1'b0;
            reg_one_shot     <= 1'b0;
            reg_ch_mode      <= 2'b00;
            reg_clear_drop   <= 1'b0;
            reg_bin_mask_0   <= 32'd0;
            reg_bin_mask_1   <= 32'd0;
            reg_bin_mask_2   <= 32'd0;
            reg_bin_mask_3   <= 32'd0;
            reg_pkt_frames   <= 24'd1;
            reg_burst_frames <= 24'd0;
            reg_skip_frames  <= 24'd0;
        end else begin
            // Auto-clear 1-cycle drop clear pulse
            reg_clear_drop <= 1'b0;

            if (do_write) begin
                aw_captured  <= 1'b0;
                w_captured   <= 1'b0;
                s_axi_bvalid <= 1'b1;

                case (wr_word)
                    4'h0: begin // 0x00 REG_CTRL
                        if (wr_strb[0]) begin
                            reg_enable     <= wr_data[0];
                            reg_one_shot   <= wr_data[1];
                            reg_ch_mode    <= wr_data[3:2];
                            reg_clear_drop <= wr_data[4];
                        end
                    end
                    4'h1: begin // 0x04 REG_BIN_MASK_0
                        if (wr_strb[0]) reg_bin_mask_0[7:0]   <= wr_data[7:0];
                        if (wr_strb[1]) reg_bin_mask_0[15:8]  <= wr_data[15:8];
                        if (wr_strb[2]) reg_bin_mask_0[23:16] <= wr_data[23:16];
                        if (wr_strb[3]) reg_bin_mask_0[31:24] <= wr_data[31:24];
                    end
                    4'h2: begin // 0x08 REG_BIN_MASK_1
                        if (wr_strb[0]) reg_bin_mask_1[7:0]   <= wr_data[7:0];
                        if (wr_strb[1]) reg_bin_mask_1[15:8]  <= wr_data[15:8];
                        if (wr_strb[2]) reg_bin_mask_1[23:16] <= wr_data[23:16];
                        if (wr_strb[3]) reg_bin_mask_1[31:24] <= wr_data[31:24];
                    end
                    4'h3: begin // 0x0C REG_BIN_MASK_2
                        if (wr_strb[0]) reg_bin_mask_2[7:0]   <= wr_data[7:0];
                        if (wr_strb[1]) reg_bin_mask_2[15:8]  <= wr_data[15:8];
                        if (wr_strb[2]) reg_bin_mask_2[23:16] <= wr_data[23:16];
                        if (wr_strb[3]) reg_bin_mask_2[31:24] <= wr_data[31:24];
                    end
                    4'h4: begin // 0x10 REG_BIN_MASK_3
                        if (wr_strb[0]) reg_bin_mask_3[7:0]   <= wr_data[7:0];
                        if (wr_strb[1]) reg_bin_mask_3[15:8]  <= wr_data[15:8];
                        if (wr_strb[2]) reg_bin_mask_3[23:16] <= wr_data[23:16];
                        if (wr_strb[3]) reg_bin_mask_3[31:24] <= wr_data[31:24];
                    end
                    4'h5: begin // 0x14 REG_PKT_FRAMES
                        if (wr_strb[0]) reg_pkt_frames[7:0]   <= wr_data[7:0];
                        if (wr_strb[1]) reg_pkt_frames[15:8]  <= wr_data[15:8];
                        if (wr_strb[2]) reg_pkt_frames[23:16] <= wr_data[23:16];
                    end
                    4'h6: begin // 0x18 REG_BURST_FRAMES
                        if (wr_strb[0]) reg_burst_frames[7:0]   <= wr_data[7:0];
                        if (wr_strb[1]) reg_burst_frames[15:8]  <= wr_data[15:8];
                        if (wr_strb[2]) reg_burst_frames[23:16] <= wr_data[23:16];
                    end
                    4'h7: begin // 0x1C REG_SKIP_FRAMES
                        if (wr_strb[0]) reg_skip_frames[7:0]   <= wr_data[7:0];
                        if (wr_strb[1]) reg_skip_frames[15:8]  <= wr_data[15:8];
                        if (wr_strb[2]) reg_skip_frames[23:16] <= wr_data[23:16];
                    end
                    default: begin
                        // Read-only or unmapped addresses safely ignored
                    end
                endcase
            end else begin
                if (aw_fire) begin
                    aw_captured <= 1'b1;
                    aw_addr_r   <= s_axi_awaddr;
                end
                if (w_fire) begin
                    w_captured  <= 1'b1;
                    w_data_r    <= s_axi_wdata;
                    w_strb_r    <= s_axi_wstrb;
                end
                if (s_axi_bvalid && s_axi_bready) begin
                    s_axi_bvalid <= 1'b0;
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // AXI4-Lite Read Channel
    // -------------------------------------------------------------------------
    assign s_axi_arready = !s_axi_rvalid;
    assign s_axi_rresp   = 2'b00; // OKAY

    always @(posedge aclk) begin
        if (!aresetn) begin
            s_axi_rvalid <= 1'b0;
            s_axi_rdata  <= 32'd0;
        end else if (s_axi_arvalid && s_axi_arready) begin
            s_axi_rvalid <= 1'b1;
            case (s_axi_araddr[5:2])
                4'h0:    s_axi_rdata <= {28'd0, reg_ch_mode, reg_one_shot, reg_enable};
                4'h1:    s_axi_rdata <= reg_bin_mask_0;
                4'h2:    s_axi_rdata <= reg_bin_mask_1;
                4'h3:    s_axi_rdata <= reg_bin_mask_2;
                4'h4:    s_axi_rdata <= reg_bin_mask_3;
                4'h5:    s_axi_rdata <= {8'd0, reg_pkt_frames};
                4'h6:    s_axi_rdata <= {8'd0, reg_burst_frames};
                4'h7:    s_axi_rdata <= {8'd0, reg_skip_frames};
                4'h8:    s_axi_rdata <= {status_frames_captured, 5'd0, status_drop_sticky, status_done, status_busy};
                4'h9:    s_axi_rdata <= CORE_ID;
                default: s_axi_rdata <= 32'd0;
            endcase
        end else if (s_axi_rvalid && s_axi_rready) begin
            s_axi_rvalid <= 1'b0;
        end
    end

    // -------------------------------------------------------------------------
    // Core Spectrum Capture Controller Instantiation
    // -------------------------------------------------------------------------
    axis_spectrum_capture_ctrl #(
        .DROP_ON_FULL (DROP_ON_FULL)
    ) u_capture_ctrl (
        .aclk                   (aclk),
        .aresetn                (aresetn),
        .cfg_enable             (reg_enable),
        .cfg_one_shot           (reg_one_shot),
        .cfg_ch_mode            (reg_ch_mode),
        .cfg_bin_mask           ({reg_bin_mask_3, reg_bin_mask_2, reg_bin_mask_1, reg_bin_mask_0}),
        .cfg_pkt_frames         (reg_pkt_frames),
        .cfg_burst_frames       (reg_burst_frames),
        .cfg_skip_frames        (reg_skip_frames),
        .cfg_clear_drop         (reg_clear_drop),
        .status_busy            (status_busy),
        .status_done            (status_done),
        .status_drop_sticky     (status_drop_sticky),
        .status_frames_captured (status_frames_captured),
        .s_axis_tdata           (s_axis_tdata),
        .s_axis_tuser           (s_axis_tuser),
        .s_axis_tlast           (s_axis_tlast),
        .s_axis_tvalid          (s_axis_tvalid),
        .s_axis_tready          (s_axis_tready),
        .m_axis_tdata           (m_axis_tdata),
        .m_axis_tkeep           (m_axis_tkeep),
        .m_axis_tlast           (m_axis_tlast),
        .m_axis_tvalid          (m_axis_tvalid),
        .m_axis_tready          (m_axis_tready)
    );

endmodule
