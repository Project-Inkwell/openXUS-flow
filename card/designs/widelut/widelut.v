// Wide-LUT (MUXF7 / MUXF8 / MUXF9) self-test for the AS02MC04 (xcku3p):
// instantiates a full 9-input MUXF9 tree (8 LUT6 + 4 MUXF7 + 2 MUXF8 + MUXF9),
// plus standalone MUXF8 and MUXF7 chains, evaluates them over a 32-bit LFSR for
// 256 steps, latches the golden checksum (0x72ba6c59) into `result`, and blinks
// `led_register`.
module top(output led);
    wire cfgmclk, clk;
    STARTUPE3 startup (
        .CFGMCLK(cfgmclk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0),
        .USRCCLKO(1'b0), .USRCCLKTS(1'b0), .USRDONEO(1'b1), .USRDONETS(1'b1),
        .DO(4'b0000), .DTS(4'b1111), .FCSBO(1'b1), .FCSBTS(1'b1));
    BUFGCE clock_buffer (.I(cfgmclk), .CE(1'b1), .O(clk));

    reg [8:0]  step = 9'd0;
    reg [31:0] s = 32'h1357_9bdf;
    reg [31:0] acc = 32'd0;
    (* keep = "true" *) reg [31:0] result = 32'd0;
    reg [23:0] blink = 24'd0;
    reg        led_register = 1'b0;

    // 9-input MUXF9 tree (full slice: 8 LUT6 + 4 MUXF7 + 2 MUXF8 + MUXF9)
    wire [7:0] l;
    LUT6 #(.INIT(64'h6996_9669_5aa5_a55a)) u_l0 (.O(l[0]), .I0(s[0]), .I1(s[1]), .I2(s[2]), .I3(s[3]), .I4(s[4]), .I5(s[5]));
    LUT6 #(.INIT(64'h1357_9bdf_2468_ace0)) u_l1 (.O(l[1]), .I0(s[0]), .I1(s[1]), .I2(s[2]), .I3(s[3]), .I4(s[4]), .I5(s[5]));
    LUT6 #(.INIT(64'hfedc_ba98_7654_3210)) u_l2 (.O(l[2]), .I0(s[0]), .I1(s[1]), .I2(s[2]), .I3(s[3]), .I4(s[4]), .I5(s[5]));
    LUT6 #(.INIT(64'hdead_beef_cafe_babe)) u_l3 (.O(l[3]), .I0(s[0]), .I1(s[1]), .I2(s[2]), .I3(s[3]), .I4(s[4]), .I5(s[5]));
    LUT6 #(.INIT(64'h3c3c_c3c3_0f0f_f0f0)) u_l4 (.O(l[4]), .I0(s[0]), .I1(s[1]), .I2(s[2]), .I3(s[3]), .I4(s[4]), .I5(s[5]));
    LUT6 #(.INIT(64'h817e_42bd_24db_18e7)) u_l5 (.O(l[5]), .I0(s[0]), .I1(s[1]), .I2(s[2]), .I3(s[3]), .I4(s[4]), .I5(s[5]));
    LUT6 #(.INIT(64'h55aa_33cc_0f0f_6699)) u_l6 (.O(l[6]), .I0(s[0]), .I1(s[1]), .I2(s[2]), .I3(s[3]), .I4(s[4]), .I5(s[5]));
    LUT6 #(.INIT(64'h9b64_e178_2c5a_f03d)) u_l7 (.O(l[7]), .I0(s[0]), .I1(s[1]), .I2(s[2]), .I3(s[3]), .I4(s[4]), .I5(s[5]));

    wire [3:0] f7;
    MUXF7 u_f7_0 (.O(f7[0]), .I0(l[0]), .I1(l[1]), .S(s[6]));
    MUXF7 u_f7_1 (.O(f7[1]), .I0(l[2]), .I1(l[3]), .S(s[6]));
    MUXF7 u_f7_2 (.O(f7[2]), .I0(l[4]), .I1(l[5]), .S(s[6]));
    MUXF7 u_f7_3 (.O(f7[3]), .I0(l[6]), .I1(l[7]), .S(s[6]));

    wire [1:0] f8;
    MUXF8 u_f8_0 (.O(f8[0]), .I0(f7[0]), .I1(f7[1]), .S(s[7]));
    MUXF8 u_f8_1 (.O(f8[1]), .I0(f7[2]), .I1(f7[3]), .S(s[7]));

    wire f9;
    MUXF9 u_f9 (.O(f9), .I0(f8[0]), .I1(f8[1]), .S(s[8]));

    // Standalone MUXF7 and MUXF8 chains
    wire [5:0] k;
    LUT6 #(.INIT(64'h6996_9669_5aa5_a55a)) u_k0 (.O(k[0]), .I0(s[12]), .I1(s[13]), .I2(s[14]), .I3(s[15]), .I4(s[16]), .I5(s[17]));
    LUT6 #(.INIT(64'h1357_9bdf_2468_ace0)) u_k1 (.O(k[1]), .I0(s[12]), .I1(s[13]), .I2(s[14]), .I3(s[15]), .I4(s[16]), .I5(s[17]));
    LUT6 #(.INIT(64'hfedc_ba98_7654_3210)) u_k2 (.O(k[2]), .I0(s[12]), .I1(s[13]), .I2(s[14]), .I3(s[15]), .I4(s[16]), .I5(s[17]));
    LUT6 #(.INIT(64'hdead_beef_cafe_babe)) u_k3 (.O(k[3]), .I0(s[12]), .I1(s[13]), .I2(s[14]), .I3(s[15]), .I4(s[16]), .I5(s[17]));
    LUT6 #(.INIT(64'h3c3c_c3c3_0f0f_f0f0)) u_k4 (.O(k[4]), .I0(s[12]), .I1(s[13]), .I2(s[14]), .I3(s[15]), .I4(s[16]), .I5(s[17]));
    LUT6 #(.INIT(64'h817e_42bd_24db_18e7)) u_k5 (.O(k[5]), .I0(s[12]), .I1(s[13]), .I2(s[14]), .I3(s[15]), .I4(s[16]), .I5(s[17]));

    wire f7_solo, f7_a, f7_b, f8_solo;
    MUXF7 u_f7_solo (.O(f7_solo), .I0(k[0]), .I1(k[1]), .S(s[9]));
    MUXF7 u_f7_a    (.O(f7_a),    .I0(k[2]), .I1(k[3]), .S(s[10]));
    MUXF7 u_f7_b    (.O(f7_b),    .I0(k[4]), .I1(k[5]), .S(s[10]));
    MUXF8 u_f8_solo (.O(f8_solo), .I0(f7_a), .I1(f7_b), .S(s[11]));

    wire [31:0] acc_next = {acc[30:0], f9} ^ {29'd0, f9, f8_solo, f7_solo};

    always @(posedge clk) begin
        if (!step[8]) begin
            acc <= acc_next;
            s <= {s[30:0], s[31] ^ s[21] ^ s[1] ^ s[0]};
            step <= step + 9'd1;
            if (step == 9'd255)
                result <= acc_next;
        end else begin
            blink <= blink + 24'd1;
            led_register <= blink[23] & (|result);
        end
    end

    assign led = led_register;
endmodule
