// URAM288 self-test for the AS02MC04 (xcku3p-ffvb676-2-e): writes 16 72-bit
// words via Port A, applies a partial byte-enable overwrite via Port B, reads
// all 16 words back on both Port A (OREG_A=TRUE) and Port B (OREG_B=FALSE),
// XOR-folds the readback into `result`, and blinks `led_register`.
module top(output led);
    wire cfgmclk, clk;
    STARTUPE3 startup (
        .CFGMCLK(cfgmclk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0),
        .USRCCLKO(1'b0), .USRCCLKTS(1'b0), .USRDONEO(1'b1), .USRDONETS(1'b1),
        .DO(4'b0000), .DTS(4'b1111), .FCSBO(1'b1), .FCSBTS(1'b1));
    BUFGCE clock_buffer (.I(cfgmclk), .CE(1'b1), .O(clk));

    reg [6:0] state = 7'd0;
    (* keep = "true" *) reg [31:0] acc = 32'h5a5a_a5a5;
    (* keep = "true" *) reg [31:0] result = 32'd0;
    reg [23:0] blink = 24'd0;
    reg led_register = 1'b0;

    // State timeline:
    //  0..15 : Port A write addr=0..15
    //  16    : Port B partial byte write addr=3 (BWE_B = 9'b0_0000_0101)
    //  17..32: Port A & Port B simultaneous read addr=0..15
    //          Port B data arrives at state+1 (18..33)
    //          Port A data arrives at state+2 (19..34)
    //  35    : latch result
    wire in_wr_a = (state < 7'd16);
    wire in_wr_b = (state == 7'd16);
    wire in_rd   = (state >= 7'd17) && (state < 7'd33);
    wire [3:0] idx_wr = state[3:0];
    wire [3:0] idx_rd = state - 7'd17;

    wire [22:0] addr_a = in_wr_a ? {19'd0, idx_wr} : {19'd0, idx_rd};
    wire [22:0] addr_b = in_wr_b ? 23'd3           : {19'd0, idx_rd};
    wire [71:0] din_a  = {8'hA5 ^ {4'd0, idx_wr},
                          32'h1234_0000 + {28'd0, idx_wr},
                          32'hDEAD_0000 ^ {4{4'd0, idx_wr}}};
    wire [71:0] din_b  = 72'h00_00000000_00AA0055;
    wire [8:0]  bwe_a  = 9'h1ff;
    wire [8:0]  bwe_b  = 9'b0_0000_0101;
    wire en_a          = in_wr_a || in_rd;
    wire en_b          = in_wr_b || in_rd;
    wire rdb_wr_a      = in_wr_a;
    wire rdb_wr_b      = in_wr_b;

    wire [71:0] dout_a, dout_b;
    URAM288 #(
        .AUTO_SLEEP_LATENCY(8),
        .BWE_MODE_A("PARITY_INDEPENDENT"),
        .BWE_MODE_B("PARITY_INDEPENDENT"),
        .CASCADE_ORDER_A("NONE"),
        .CASCADE_ORDER_B("NONE"),
        .EN_AUTO_SLEEP_MODE("FALSE"),
        .EN_ECC_RD_A("FALSE"),
        .EN_ECC_RD_B("FALSE"),
        .EN_ECC_WR_A("FALSE"),
        .EN_ECC_WR_B("FALSE"),
        .IREG_PRE_A("FALSE"),
        .IREG_PRE_B("FALSE"),
        .OREG_A("TRUE"),
        .OREG_B("FALSE"),
        .OREG_ECC_A("FALSE"),
        .OREG_ECC_B("FALSE"),
        .REG_CAS_A("FALSE"),
        .REG_CAS_B("FALSE"),
        .RST_MODE_A("SYNC"),
        .RST_MODE_B("SYNC"),
        .USE_EXT_CE_A("FALSE"),
        .USE_EXT_CE_B("FALSE")
    ) u_uram (
        .CLK(clk),
        .ADDR_A(addr_a), .ADDR_B(addr_b),
        .BWE_A(bwe_a),   .BWE_B(bwe_b),
        .DIN_A(din_a),   .DIN_B(din_b),
        .DOUT_A(dout_a), .DOUT_B(dout_b),
        .EN_A(en_a),     .EN_B(en_b),
        .RDB_WR_A(rdb_wr_a), .RDB_WR_B(rdb_wr_b),
        .RST_A(1'b0),    .RST_B(1'b0),
        .OREG_CE_A(1'b1), .OREG_CE_B(1'b1),
        .OREG_ECC_CE_A(1'b1), .OREG_ECC_CE_B(1'b1),
        .INJECT_SBITERR_A(1'b0), .INJECT_DBITERR_A(1'b0),
        .INJECT_SBITERR_B(1'b0), .INJECT_DBITERR_B(1'b0),
        .SLEEP(1'b0)
    );

    wire [31:0] fold_a = dout_a[31:0] ^ dout_a[63:32] ^ {24'd0, dout_a[71:64]};
    wire [31:0] fold_b = dout_b[31:0] ^ dout_b[63:32] ^ {24'd0, dout_b[71:64]};

    always @(posedge clk) begin
        if (state < 7'd36) begin
            state <= state + 7'd1;
            if (state >= 7'd18 && state < 7'd34)
                acc <= {acc[30:0], acc[31]} ^ fold_b;
            if (state >= 7'd19 && state < 7'd35)
                acc <= ({acc[30:0], acc[31]} ^ ((state < 7'd34) ? fold_b : 32'd0)) ^ fold_a;
            if (state == 7'd35)
                result <= acc;
        end else begin
            blink <= blink + 24'd1;
            led_register <= blink[23] & (|result);
        end
    end

    assign led = led_register;
endmodule
