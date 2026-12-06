set_property PACKAGE_PIN B11 [get_ports led]
set_property IOSTANDARD LVCMOS33 [get_ports led]
set_property LOC BUFGCE_X0Y3 [get_cells clock_buffer]
create_clock -period 20.0 [get_nets clk]
