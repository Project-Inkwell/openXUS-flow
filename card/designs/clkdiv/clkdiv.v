// BUFGCE_DIV self-test for the AS02MC04 (xcku3p-ffvb676-2-e): divides the ~50
// MHz CFGMCLK by 4 in CMT_L's BUFGCE_DIV hardware divider to ~12.5 MHz and
// increments a 26-bit counter whose rate is measured over JTAG readback.
module top(output led);
    wire cfgmclk, clk;
    STARTUPE3 startup (
        .CFGMCLK(cfgmclk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0),
        .USRCCLKO(1'b0), .USRCCLKTS(1'b0), .USRDONEO(1'b1), .USRDONETS(1'b1),
        .DO(4'b0000), .DTS(4'b1111), .FCSBO(1'b1), .FCSBTS(1'b1));
    BUFGCE_DIV #(.BUFGCE_DIVIDE(4)) clock_divider (
        .I(cfgmclk), .CE(1'b1), .CLR(1'b0), .O(clk));

    reg [25:0] count = 26'd0;
    always @(posedge clk)
        count <= count + 26'd1;

    assign led = count[25];
endmodule
