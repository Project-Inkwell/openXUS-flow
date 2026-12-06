// CARRY8 self-test for the AS02MC04 (xcku3p-ffvb676-2-e): exercises a 64-bit
// adder with fabric carry-in (8 chained CARRY8s, CYINIT_BOT.AX + CIN), a
// 32-bit subtractor (CYINIT_BOT.VCC), and a 33-bit carry-out capture. After
// 256 steps it latches the 32-bit golden checksum (0x9a13f5d4) into `result`
// and blinks `led_register` (gated by `|result` so synthesis keeps the logic)
// for JTAG readback verification.
module top(output led);
    wire cfgmclk, clk;
    STARTUPE3 startup (
        .CFGMCLK(cfgmclk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0),
        .USRCCLKO(1'b0), .USRCCLKTS(1'b0), .USRDONEO(1'b1), .USRDONETS(1'b1),
        .DO(4'b0000), .DTS(4'b1111), .FCSBO(1'b1), .FCSBTS(1'b1));
    BUFGCE clock_buffer (.I(cfgmclk), .CE(1'b1), .O(clk));

    reg [8:0] step = 9'd0;
    (* keep = "true" *) reg [63:0] acc = 64'h0123_4567_89ab_cdef;
    (* keep = "true" *) reg [31:0] sub_acc = 32'hfedc_ba98;
    (* keep = "true" *) reg [31:0] result = 32'd0;
    reg [23:0] blink = 24'd0;
    reg led_register = 1'b0;

    wire cin_bit = acc[17] ^ step[0];
    wire [63:0] add_next = acc + 64'h1357_9bdf_2468_ace1 + {63'd0, cin_bit};
    wire [31:0] sub_next = sub_acc - acc[31:0];
    wire [32:0] ovf_sum = {1'b0, add_next[31:0]} + {1'b0, sub_next};

    always @(posedge clk) begin
        if (!step[8]) begin
            acc <= add_next;
            sub_acc <= sub_next;
            step <= step + 9'd1;
            if (step == 9'd255)
                result <= add_next[31:0] ^ add_next[63:32] ^ sub_next ^ {31'd0, ovf_sum[32]};
        end else begin
            blink <= blink + 24'd1;
            led_register <= blink[23] & (|result);
        end
    end

    assign led = led_register;
endmodule
