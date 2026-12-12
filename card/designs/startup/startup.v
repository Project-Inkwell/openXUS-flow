module top(output led);
    wire clk, armed;
    burst_clock #(.STEPS(37)) burst (.clk(clk), .armed(armed), .led(led));
    (* keep = "true" *) reg [7:0] edges = 0;
    always @(posedge clk)
        if (armed)
            edges <= edges + 1'b1;

    (* keep = "true" *) wire lower, upper;
    (* BEL = "SLICE_X18Y100/AFF2", keep = "true" *)
    FDRE #(.INIT(1'b0)) sample_lower (.C(clk), .CE(armed), .R(1'b0), .D(!lower), .Q(lower));
    (* BEL = "SLICE_X18Y160/AFF2", keep = "true" *)
    FDRE #(.INIT(1'b0)) sample_upper (.C(clk), .CE(armed), .R(1'b0), .D(!upper), .Q(upper));
endmodule
