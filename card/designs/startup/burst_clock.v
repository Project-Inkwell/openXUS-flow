module burst_clock #(parameter [15:0] STEPS = 16'd1) (output clk, output armed, output led);
    wire cfgmclk, eos, control;
    STARTUPE3 startup (
        .CFGMCLK(cfgmclk), .EOS(eos), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0),
        .USRCCLKO(1'b0), .USRCCLKTS(1'b0), .USRDONEO(1'b1), .USRDONETS(1'b1),
        .DO(4'b0000), .DTS(4'b1111), .FCSBO(1'b1), .FCSBTS(1'b1));
    BUFGCE control_buffer (.I(cfgmclk), .CE(1'b1), .O(control));

    (* ASYNC_REG = "TRUE" *) reg [4:0] ready = 0;
    (* keep = "true" *) reg [15:0] left = STEPS;
    reg enable = 0;
    wire issue = ready[4] && |left;
    always @(posedge control) begin
        ready <= {ready[3:0], eos};
        enable <= issue;
        if (issue)
            left <= left - 1'b1;
    end

    BUFGCE gate (.I(cfgmclk), .CE(enable), .O(clk));
    assign armed = ready[2];
    assign led = enable;
endmodule
