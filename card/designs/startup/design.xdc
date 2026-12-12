set_property PACKAGE_PIN B11 [get_ports led]
set_property IOSTANDARD LVCMOS33 [get_ports led]
create_clock -period 20.0 [get_nets burst.cfgmclk]
