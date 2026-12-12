set_property PACKAGE_PIN B11 [get_ports led]
set_property IOSTANDARD LVCMOS33 [get_ports led]
set_property LOC BUFGCE_DIV_X0Y4 [get_cells clock_divider]
create_clock -period 20.0 [get_nets cfgmclk]
