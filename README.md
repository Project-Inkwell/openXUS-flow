# openXUS-flow

This repository holds the flow we currently use for development of the openXUS+ nextpnr
backend for the AMD Kintex UltraScale+ XCKU3P. The specific board we use is an
"Alibaba Cloud"-branded Alpha Data AS02MC04 network interface card, which are very cheap
when imported used from China.

This flow includes synthesis with yosys, pnr using our openXUS+
(the `ultrascale` branch of [our nextpnr](https://github.com/Project-Inkwell/nextpnr/tree/ultrascale),
and bitstream generation using a proof-of-concept bitstream creator (`tools/fasm2bit.py`).
We also have a little script (`card/card.sh`) that we use to run the bitstream on a
network-connected test rig (an old mainboard) that holds our card.

To run the full flow on hardware:

    git clone --recurse-submodules https://github.com/Project-Inkwell/openXUS-flow.git
    RIG=<user>@<rig> openXUS-flow/card/card.sh

To build all bitstreams offline without a test rig:

    OFFLINE=1 openXUS-flow/card/card.sh

## Testing/Verification

`card/card.sh` builds `nextpnr`, unpacks `nodes.txt.zst` and `timing.tar.zst` from the `db`
submodule, generates the timed KU3P chipdb, synthesizes, places, routes, and assembles bitstreams
for 12 self-tests:

- `blinky` — `STARTUPE3.CFGMCLK` 26-bit counter
- `serv` — SERV RISC-V core executing a register-file test program
- `picorv32` — PicoRV32 RISC-V core running from `RAMB36E2` block RAM
- `carry8` — `CARRY8` carry-chain arithmetic self-test
- `uram` — `URAM288` UltraRAM write/read self-test
- `dsp` — `DSP48E2` multiply-accumulate self-test
- `sysmon` — `SYSMONE4` live die temperature and `VCCINT` DRP readback
- `clkdiv` — `BUFGCE_DIV` hardware clock divider
- `startup` — 37 updates after startup, with independent toggles in two clock regions
- `widelut` — `MUXF7`/`MUXF8` wide-LUT multiplexer self-test
- `slicem` — SLICEM `SRL16E`, `SRLC32E`, `RAM32X1S`, `RAM64X1S`, `RAM32X1D`, and `RAM64X1D` self-test
- `pll` — `PLLE4_BASE` clock multiplier locked at 1.500000x ratio

Unless `OFFLINE=1` is set, the script loads each bitstream into volatile FPGA SRAM over JTAG and
reads back the flip-flops to verify hardware behavior. Pass design names as arguments to run a
subset (for example, `card/card.sh blinky pll`).

The designs and ASM can be found in the `card/designs/` directory.

The hardware testing setup we currently use is just a motherboard from an old PC,
with the FPGA card powered by the PCIe slot. For programming, the card's JTAG connector
connected to a CH347-based JTAG-to-USB adapter, which is itself plugged into one of the
USB ports of the motherboard. For details, see `tools/ch347/README.md`, and Cupiad's
great collection of resources for the card/programmer used in this project:
https://github.com/Cupiad/Alibaba-AS02MC04

### Deterministic startup

The global write enable can reach different registers on different user clock
cycles. An initial value alone cannot guarantee a common first update. Use a
synchronous reset or hold the registers disabled until startup has completed
in each clock domain. See [AMD UG570](https://docs.amd.com/r/en-US/ug570-ultrascale-configuration/Start-up-Sequence-Step-8).

`card/designs/startup/burst_clock.v` synchronizes `STARTUPE3.EOS` on a
free-running clock. It arms the receiving flip-flops before enabling a second
`BUFGCE` for a fixed number of cycles. The register enables protect the
initial state even if the clock pulses during configuration. Run
`RIG=<user>@<rig> card/card.sh startup` to check the count and both toggles.

Constrain the input clock. The flow propagates its period through `BUFGCE`
and scales it by `BUFGCE_DIVIDE` for `BUFGCE_DIV`. With a timed KU3P database,
the clock control checks cover synchronous `BUFGCE.CE`, `BUFGCE_DIV.CE`
and `BUFGCTRL.S0` against `I0`. The shipped timing data has no corresponding
`S1` check. A timing pass cannot verify the startup sequence itself.

## License

The code in this repository is licensed under the ISC license. See [LICENSE](LICENSE).
The submodules (`db`, `nextpnr`) and the third-party designs `card/card.sh` fetches (SERV,
PicoRV32) are under their own licenses.

## Disclaimer

This project is not affiliated with, endorsed by, or sponsored by AMD/Xilinx, Alpha Data or
Alibaba Cloud. AMD, Xilinx, Kintex, UltraScale+ and Vivado are trademarks of Advanced Micro
Devices, Inc.; other names are trademarks of their respective owners. They are used here only
to describe the hardware this flow targets.
