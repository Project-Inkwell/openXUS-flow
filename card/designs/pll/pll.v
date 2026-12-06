// PLLE4_BASE self-test for the AS02MC04 (xcku3p-ffvb676-2-e): multiplies the
// ~50 MHz CFGMCLK by 15/10 (~75 MHz) in CMT_L's PLLE4_BASE and measures the
// exact clk_pll / clk_in frequency ratio over 2^20 cycles of clk_in after LOCKED.
module top(output led);
    wire cfgmclk, clk_in, clkfb, clk_pll_raw, clk_pll, locked;
    STARTUPE3 startup (
        .CFGMCLK(cfgmclk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0),
        .USRCCLKO(1'b0), .USRCCLKTS(1'b0), .USRDONEO(1'b1), .USRDONETS(1'b1),
        .DO(4'b0000), .DTS(4'b1111), .FCSBO(1'b1), .FCSBTS(1'b1));
    BUFGCE clk_in_buf (.I(cfgmclk), .CE(1'b1), .O(clk_in));

    PLLE4_BASE #(
        .CLKFBOUT_MULT(15),
        .DIVCLK_DIVIDE(1),
        .CLKOUT0_DIVIDE(10),
        .CLKIN_PERIOD(20.0)
    ) pll_inst (
        .CLKIN(clk_in),
        .CLKFBIN(clkfb),
        .CLKFBOUT(clkfb),
        .CLKOUT0(clk_pll_raw),
        .LOCKED(locked),
        .RST(1'b0),
        .PWRDWN(1'b0),
        .CLKOUTPHYEN(1'b0)
    );

    BUFGCE clk_out_buf (.I(clk_pll_raw), .CE(1'b1), .O(clk_pll));

    // Gate generator in clk_in domain: wait for LOCKED, settle 2^14 cycles,
    // then assert gate_en for exactly 2^20 (1,048,576) cycles of clk_in.
    reg locked_s1 = 1'b0, locked_s2 = 1'b0;
    reg [1:0] state = 2'd0;
    reg [19:0] ref_cnt = 20'd0;
    reg gate_en = 1'b0;
    always @(posedge clk_in) begin
        locked_s1 <= locked;
        locked_s2 <= locked_s1;
        case (state)
            2'd0: begin
                if (locked_s2) begin
                    ref_cnt <= ref_cnt + 20'd1;
                    if (ref_cnt[14]) begin
                        ref_cnt <= 20'd0;
                        gate_en <= 1'b1;
                        state <= 2'd1;
                    end
                end else begin
                    ref_cnt <= 20'd0;
                end
            end
            2'd1: begin
                if (ref_cnt == 20'hfffff) begin
                    gate_en <= 1'b0;
                    state <= 2'd2;
                end else begin
                    ref_cnt <= ref_cnt + 20'd1;
                end
            end
            default: gate_en <= 1'b0;
        endcase
    end

    // Measurement counter and LED heartbeat in clk_pll domain.
    reg gate_s1 = 1'b0, gate_s2 = 1'b0, gate_prev = 1'b0;
    reg [31:0] pll_cnt = 32'd0;
    (* keep = "true" *) reg [31:0] result = 32'd0;
    reg [24:0] hb = 25'd0;
    (* keep = "true" *) reg led_register = 1'b0;
    always @(posedge clk_pll) begin
        gate_s1 <= gate_en;
        gate_s2 <= gate_s1;
        gate_prev <= gate_s2;
        if (gate_s2)
            pll_cnt <= pll_cnt + 32'd1;
        if (gate_prev && !gate_s2)
            result <= pll_cnt;
        hb <= hb + 25'd1;
        led_register <= hb[24];
    end

    assign led = led_register;
endmodule
