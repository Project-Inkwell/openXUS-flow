// DSP48E2 self-test for the AS02MC04 (xcku3p-ffvb676-2-e): exercises an
// explicit pipelined DSP48E2 MAC (AREG=1, BREG=1, MREG=1, PREG=1, P <= P + A*B)
// alongside a Yosys-inferred 18x18 multiplier (synthesised without -nodsp).
// Latches the 32-bit XOR-folded golden checksum into `result` and blinks `led`.
module top(output led);
    wire cfgmclk, clk;
    STARTUPE3 startup (
        .CFGMCLK(cfgmclk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0),
        .USRCCLKO(1'b0), .USRCCLKTS(1'b0), .USRDONEO(1'b1), .USRDONETS(1'b1),
        .DO(4'b0000), .DTS(4'b1111), .FCSBO(1'b1), .FCSBTS(1'b1));
    BUFGCE clock_buffer (.I(cfgmclk), .CE(1'b1), .O(clk));

    reg [7:0] step = 8'd0;
    (* keep = "true" *) reg [31:0] inf_acc = 32'h1357_2468;
    (* keep = "true" *) reg [31:0] result = 32'd0;
    reg [23:0] blink = 24'd0;
    reg led_register = 1'b0;

    wire active = (step >= 8'd1) && (step <= 8'd64);
    wire [29:0] a_in = active ? ({22'd0, step} * 30'd3 + 30'd7) : 30'd0;
    wire [17:0] b_in = active ? ({10'd0, step} * 18'd5 + 18'd11) : 18'd0;
    wire [47:0] p_out;

    DSP48E2 #(
        .ACASCREG(1), .ADREG(0), .ALUMODEREG(0), .AMULTSEL("A"), .AREG(1),
        .AUTORESET_PATDET("NO_RESET"), .AUTORESET_PRIORITY("RESET"),
        .A_INPUT("DIRECT"), .BCASCREG(1), .BMULTSEL("B"), .BREG(1),
        .B_INPUT("DIRECT"), .CARRYINREG(0), .CARRYINSELREG(0), .CREG(0),
        .DREG(0), .INMODEREG(0), .MREG(1), .OPMODEREG(0), .PREG(1),
        .PREADDINSEL("A"), .USE_MULT("MULTIPLY"), .USE_PATTERN_DETECT("NO_PATDET"),
        .USE_SIMD("ONE48"), .USE_WIDEXOR("FALSE")
    ) u_mac (
        .CLK(clk),
        .A(a_in), .B(b_in), .C(48'd0), .D(27'd0),
        .ALUMODE(4'b0000), .OPMODE(9'b00_010_01_01), .INMODE(5'b00000),
        .CARRYIN(1'b0), .CARRYINSEL(3'b000),
        .CEA1(1'b0), .CEA2(1'b1), .CEB1(1'b0), .CEB2(1'b1),
        .CEAD(1'b0), .CEALUMODE(1'b1), .CEC(1'b0), .CECARRYIN(1'b1),
        .CECTRL(1'b1), .CED(1'b0), .CEINMODE(1'b1), .CEM(1'b1), .CEP(1'b1),
        .RSTA(step == 8'd0), .RSTB(step == 8'd0), .RSTC(1'b0), .RSTD(1'b0),
        .RSTM(step == 8'd0), .RSTP(step == 8'd0), .RSTALLCARRYIN(1'b0),
        .RSTALUMODE(1'b0), .RSTCTRL(1'b0), .RSTINMODE(1'b0),
        .P(p_out)
    );

    // Yosys-inferred 16x16 unsigned multiply (maps to a second DSP48E2)
    wire [15:0] x16 = {8'd0, step} + 16'h0123;
    wire [15:0] y16 = {8'd0, step} + 16'h0456;
    wire [31:0] prod32 = x16 * y16;

    always @(posedge clk) begin
        if (step < 8'd70) begin
            step <= step + 8'd1;
            if (active)
                inf_acc <= inf_acc ^ prod32;
            if (step == 8'd69)
                result <= p_out[31:0] ^ {16'd0, p_out[47:32]} ^ inf_acc;
        end else begin
            blink <= blink + 24'd1;
            led_register <= blink[23] & (|result);
        end
    end

    assign led = led_register;
endmodule
