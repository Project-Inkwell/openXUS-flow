// SYSMONE4 self-test for the AS02MC04 (xcku3p-ffvb676-2-e): waits for SYSMONE4
// startup after GSR release, sets the ADC clock divider (0x42 = 0x1000) over
// DRP, waits for conversions in default mode, reads on-die temperature (0x00)
// and VCCINT (0x01) into `result = {temp_raw[15:0], vccint_raw[15:0]}`, and
// blinks `led`.
module top(output led);
    wire cfgmclk, clk;
    STARTUPE3 startup (
        .CFGMCLK(cfgmclk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0),
        .USRCCLKO(1'b0), .USRCCLKTS(1'b0), .USRDONEO(1'b1), .USRDONETS(1'b1),
        .DO(4'b0000), .DTS(4'b1111), .FCSBO(1'b1), .FCSBTS(1'b1));
    BUFGCE clock_buffer (.I(cfgmclk), .CE(1'b1), .O(clk));

    reg [2:0]  st = 3'd0;
    reg [15:0] wait_cnt = 16'd0;
    reg [7:0]  daddr = 8'h00;
    reg [15:0] di = 16'h0000;
    reg        den = 1'b0;
    reg        dwe = 1'b0;
    reg [15:0] temp_raw = 16'h0000;
    reg [15:0] vcc_raw = 16'h0000;
    (* keep = "true" *) reg [31:0] result = 32'd0;
    reg [23:0] blink = 24'd0;
    reg        led_register = 1'b0;

    wire [15:0] do_bus;
    wire        drdy;

    SYSMONE4 #(
        .SIM_DEVICE("ULTRASCALE_PLUS"),
        .IS_DCLK_INVERTED(1'b0),
        .IS_CONVSTCLK_INVERTED(1'b0)
    ) u_sysmon (
        .DCLK(clk),
        .DADDR(daddr),
        .DEN(den),
        .DI(di),
        .DWE(dwe),
        .DO(do_bus),
        .DRDY(drdy),
        .RESET(1'b0),
        .CONVST(1'b0),
        .CONVSTCLK(1'b0)
    );

    always @(posedge clk) begin
        den <= 1'b0;
        dwe <= 1'b0;
        case (st)
            3'd0: begin
                // Wait ~1.3 ms after GSR release before first DRP transaction.
                wait_cnt <= wait_cnt + 16'd1;
                if (wait_cnt == 16'hffff) begin
                    // Write Config Reg 2 (0x42): CD = 16 (ADCCLK = ~50 MHz / 16 = 3.125 MHz)
                    daddr <= 8'h42;
                    di <= 16'h1000;
                    den <= 1'b1;
                    dwe <= 1'b1;
                    st <= 3'd1;
                end
            end
            3'd1: begin
                if (drdy) begin
                    wait_cnt <= 16'd0;
                    st <= 3'd2;
                end
            end
            3'd2: begin
                wait_cnt <= wait_cnt + 16'd1;
                if (wait_cnt == 16'hffff) begin
                    daddr <= 8'h00; // On-chip temperature
                    den <= 1'b1;
                    st <= 3'd3;
                end
            end
            3'd3: begin
                if (drdy) begin
                    temp_raw <= do_bus;
                    daddr <= 8'h01; // VCCINT
                    den <= 1'b1;
                    st <= 3'd4;
                end
            end
            3'd4: begin
                if (drdy) begin
                    vcc_raw <= do_bus;
                    result <= {temp_raw, do_bus};
                    st <= 3'd5;
                end
            end
            default: begin
                blink <= blink + 24'd1;
                led_register <= blink[23] & (|result);
            end
        endcase
    end

    assign led = led_register;
endmodule
