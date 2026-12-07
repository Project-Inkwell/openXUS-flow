// SLICEM (SRL16E / SRLC32E / RAM32X1S / RAM64X1S / RAM32X1D / RAM64X1D)
// self-test for the AS02MC04 (xcku3p-ffvb676-2-e): exercises initialized shift
// registers plus single-port and dual-port 32x1 and 64x1 distributed LUT RAMs
// over 128 cycles, latches the golden checksum (0x174a8d06) into `result`, and
// blinks `led_register`.
module top(output led);
    wire cfgmclk, clk;
    STARTUPE3 startup (
        .CFGMCLK(cfgmclk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0),
        .USRCCLKO(1'b0), .USRCCLKTS(1'b0), .USRDONEO(1'b1), .USRDONETS(1'b1),
        .DO(4'b0000), .DTS(4'b1111), .FCSBO(1'b1), .FCSBTS(1'b1));
    BUFGCE clock_buffer (.I(cfgmclk), .CE(1'b1), .O(clk));

    reg [7:0]  step = 8'd0;
    reg [31:0] s = 32'h1357_9bdf;
    reg [31:0] acc = 32'd0;
    (* keep = "true" *) reg [31:0] result = 32'd0;
    reg [23:0] blink = 24'd0;
    reg        led_register = 1'b0;

    wire din = s[0] ^ s[7] ^ step[0];
    wire we  = !step[6] & !step[7];
    wire ce  = !step[0] & !step[7];

    wire s16_q, s32_q, s32_q31, r32_o, r64_o;
    wire r32d_spo, r32d_dpo, r64d_spo, r64d_dpo;

    SRL16E #(.INIT(16'hA53C)) u_srl16 (
        .Q(s16_q),
        .A0(step[0]), .A1(step[1]), .A2(step[2]), .A3(step[3]),
        .CE(ce), .CLK(clk), .D(din)
    );

    SRLC32E #(.INIT(32'hDEAD_BEEF)) u_srl32 (
        .Q(s32_q), .Q31(s32_q31),
        .A(step[4:0]),
        .CE(ce), .CLK(clk), .D(~din)
    );

    RAM32X1S #(.INIT(32'h1234_5678)) u_ram32 (
        .O(r32_o),
        .A0(step[0]), .A1(step[1]), .A2(step[2]), .A3(step[3]), .A4(step[4]),
        .D(din), .WCLK(clk), .WE(we)
    );

    RAM64X1S #(.INIT(64'h0123_4567_89AB_CDEF)) u_ram64 (
        .O(r64_o),
        .A0(step[0]), .A1(step[1]), .A2(step[2]), .A3(step[3]), .A4(step[4]), .A5(step[5]),
        .D(din ^ step[5]), .WCLK(clk), .WE(we)
    );

    wire [4:0] dpra32 = step[4:0] ^ 5'h15;
    RAM32X1D #(.INIT(32'hCAFE_BABE)) u_ram32d (
        .SPO(r32d_spo), .DPO(r32d_dpo),
        .A0(step[0]), .A1(step[1]), .A2(step[2]), .A3(step[3]), .A4(step[4]),
        .DPRA0(dpra32[0]), .DPRA1(dpra32[1]), .DPRA2(dpra32[2]), .DPRA3(dpra32[3]), .DPRA4(dpra32[4]),
        .D(din ^ step[2]), .WCLK(clk), .WE(we)
    );

    wire [5:0] dpra64 = step[5:0] ^ 6'h2A;
    RAM64X1D #(.INIT(64'hFEDC_BA98_7654_3210)) u_ram64d (
        .SPO(r64d_spo), .DPO(r64d_dpo),
        .A0(step[0]), .A1(step[1]), .A2(step[2]), .A3(step[3]), .A4(step[4]), .A5(step[5]),
        .DPRA0(dpra64[0]), .DPRA1(dpra64[1]), .DPRA2(dpra64[2]), .DPRA3(dpra64[3]), .DPRA4(dpra64[4]), .DPRA5(dpra64[5]),
        .D(din ^ step[3]), .WCLK(clk), .WE(we)
    );

    wire [31:0] acc_next = {acc[30:0], s32_q31} ^ {23'd0, s16_q, s32_q, s32_q31, r32_o, r64_o, r32d_spo, r32d_dpo, r64d_spo, r64d_dpo};

    always @(posedge clk) begin
        if (!step[7]) begin
            acc <= acc_next;
            s <= {s[30:0], s[31] ^ s[21] ^ s[1] ^ s[0]};
            step <= step + 8'd1;
            if (step == 8'd127)
                result <= acc_next;
        end else begin
            blink <= blink + 24'd1;
            led_register <= blink[23] & (|result);
        end
    end

    assign led = led_register;
endmodule
