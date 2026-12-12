#!/bin/sh
# card.sh [<design>...]: each design (all by default) synthesised by yosys,
# placed and routed by openXUS (the `nextpnr` submodule: Project-Inkwell/
# nextpnr's `ultrascale` branch) on a chipdb made
# from openXUS-db (the `db` submodule), assembled by tools/fasm2bit.py,
# loaded into the AS02MC04's volatile configuration memory over JTAG on the
# rig, and checked by reading its registers back:
#
#   blinky    the counter counts at CFGMCLK's rate (45 to 55 MHz)
#   serv      SERV's LED register toggles, and its registers t1 and a0 read
#             0x00100000 and 0x40000000, as Vivado's own SERV's do
#   picorv32  PicoRV32 runs its program from block RAM: the count of the
#             primes below 2048 (309) in its result register, its LED toggling
#   carry8    a 64-bit adder and a 32-bit subtractor on CARRY8 chains, 256
#             steps: its checksum 0x9a13f5d4, its LED toggling
#   uram      a URAM288 written on port A, partly overwritten on port B, read
#             back on both: its checksum 0x4779d889, its LED toggling
#   dsp       a pipelined DSP48E2 MAC and a multiplier yosys maps to one: its
#             checksum 0x13405848, its LED toggling
#   sysmon    SYSMONE4 over DRP: live on-die temperature (15..95 C) and VCCINT
#             (0.75..0.95 V), its LED toggling
#   clkdiv    BUFGCE_DIV dividing CFGMCLK by 4: counts at 11.25 to 13.75 MHz
#   startup   a synchronized 37-edge burst, sampled in two clock regions
#   widelut   MUXF7/MUXF8/MUXF9 wide-LUT muxes: checksum 0x72ba6c59, LED toggling
#   slicem    SRL16E/SRLC32E shift registers and RAM32X1S/RAM64X1S LUTRAM:
#             checksum 0xd42fdbd9, LED toggling
#
# Says PASS or FAIL for each and exits non-zero if any failed. Only the
# volatile configuration memory is written: never the flash.
#
#   RIG      the rig's ssh address (required unless OFFLINE=1); `cfg`
#            (tools/ch347) built in ~/opt/src there
#   OFFLINE  if 1, build, check FASM, assemble bitstream and stop before loading
#   WORK     where builds go (default ~/.cache/openxus-flow)
#   NEXTPNR  the nextpnr checkout (default the `nextpnr` submodule)
#   DB       the database (default the `db` submodule's xcku3p)
#   TIMING   timing directory for speed-grade delays (default auto-detected
#            under ~/.cache/kraken-ultrascale; set to `none` for untimed)
#   KRAKEN   path to `kraken` binary for `check-fasm` (auto-detected if present;
#            set to `none` to skip)
#   IMAGE    the image yosys and nextpnr build and run in (default
#            localhost/openxus-flow, built from the Containerfile)
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(dirname "$HERE")
OFFLINE=${OFFLINE:-0}
if [ "$OFFLINE" != 1 ]; then
    RIG=${RIG:?set RIG to the rig ssh address (or OFFLINE=1)}
fi
WORK=${WORK:-$HOME/.cache/openxus-flow}
NEXTPNR=${NEXTPNR:-$REPO/nextpnr}
DB=${DB:-$REPO/db/xcku3p}
# Timing data is kept compressed in the database; extract on demand.
if [ -f "$DB/timing.tar.zst" ] && { [ ! -f "$DB/timing/.stamp" ] || [ "$DB/timing.tar.zst" -nt "$DB/timing/.stamp" ]; }; then
    zstd -q -d -c "$DB/timing.tar.zst" | tar -C "$DB" -xf - || exit 1
    touch "$DB/timing/.stamp"
fi
if [ "${TIMING:-auto}" = auto ]; then
    [ -d "$DB/timing" ] && TIMING=$DB/timing || TIMING=none
fi
DEFAULT_KRAKEN=$HOME/code/kraken/kraken-2/target/release/kraken
if [ "${KRAKEN:-auto}" = auto ]; then
    [ -x "$DEFAULT_KRAKEN" ] && KRAKEN=$DEFAULT_KRAKEN || KRAKEN=none
fi
IMAGE=${IMAGE:-localhost/openxus-flow}
TOOLS=$REPO/tools
PART=xcku3p-ffvb676-2-e
SERV_COMMIT=f200eb2
PICORV32_COMMIT=ef203c2
# The seed SERV is placed with: see the README (Timing).
SERV_SEED=4
mkdir -p "$WORK"
run() { podman run --rm --userns=keep-id -v "$NEXTPNR":/src -v "$WORK":/work -w /work "$IMAGE" sh -c "$1"; }

# The image, and nextpnr built in it into the work directory (ninja: only
# what changed). The xilinx uarch builds no chipdb of its own here.
[ "$IMAGE" != localhost/openxus-flow ] || podman build -q -t "$IMAGE" "$REPO" > /dev/null || exit 1
run 'mkdir -p nextpnr-build && cd nextpnr-build && { [ -f build.ninja ] || cmake -G Ninja /src -DARCH=himbaechel -DHIMBAECHEL_UARCH=xilinx \
        -DHIMBAECHEL_XILINX_DEVICES= -DHIMBAECHEL_PRJXRAY_DB=none -DCMAKE_BUILD_TYPE=Release -DBUILD_PYTHON=OFF -DBUILD_GUI=OFF > cmake.log; } \
     && ninja nextpnr-himbaechel bbasm > ninja.log' || { echo "nextpnr did not build: $WORK/nextpnr-build"; exit 1; }
# The node list is kept compressed; the generator reads it whole.
if [ ! -f "$DB/xcku3p/nodes.txt" ] || [ "$DB/xcku3p/nodes.txt.zst" -nt "$DB/xcku3p/nodes.txt" ]; then
    zstd -q -d -f "$DB/xcku3p/nodes.txt.zst" -o "$DB/xcku3p/nodes.txt" || exit 1
fi
# The chipdb, made again when the database, generator, or timing dir changed.
timing_stamp=$(cat "$WORK/ku3p.timing" 2>/dev/null || true)
watch="$DB $NEXTPNR/himbaechel/uarch/xilinx/gen"
[ "$TIMING" != none ] && watch="$watch $TIMING"
newest=$(find $watch -newer "$WORK/ku3p.bin" -type f 2>/dev/null | head -1)
if [ ! -f "$WORK/ku3p.bin" ] || [ -n "$newest" ] || [ "$timing_stamp" != "$TIMING" ]; then
    echo "chipdb from $DB (timing: $TIMING)"
    timing_arg=""
    [ "$TIMING" != none ] && timing_arg="--timing $TIMING"
    PYTHONPATH=$NEXTPNR/himbaechel python3 "$NEXTPNR/himbaechel/uarch/xilinx/gen/xilinx_gen.py" --xray "$DB" --metadata "$DB" \
        --device xcku3p $timing_arg --bba "$WORK/ku3p.bba" > "$WORK/ku3p-gen.log" 2>&1 || { echo "the generator failed: $WORK/ku3p-gen.log"; exit 1; }
    rm -f "$WORK/ku3p.bin"
    run 'nextpnr-build/bba/bbasm --l ku3p.bba ku3p.bin' || exit 1
    printf '%s\n' "$TIMING" > "$WORK/ku3p.timing"
fi

# One design: synthesised, placed and routed, assembled, its registers'
# places in a readback written, and (unless OFFLINE=1) loaded. $1 the design,
# $2 yosys's sources, $3 what synthesis may not use (the design's memories as
# registers by default), $4 nextpnr's seed (none by default: nextpnr's own
# first state).
build() {
    leave_out=${3:--nobram -nolutram -nosrl -nodsp -nocarry -nowidelut}
    hold_arg=""
    [ "$TIMING" != none ] && hold_arg="-o hold-fix"
    d=$WORK/$1
    mkdir -p "$d"
    cp "$HERE/designs/$1"/* "$d/"
    run "cd $1 && yosys -q -l synth.log -p 'read_verilog -sv $2; synth_xilinx -family xcup -top top -flatten $leave_out; write_json design.json' > /dev/null 2>&1 \
        && ../nextpnr-build/nextpnr-himbaechel --chipdb ../ku3p.bin --device $PART -o xdc=design.xdc --json design.json \
           -o fasm=design.fasm $hold_arg --router router2 ${4:+--seed $4} --write routed.json > pnr.log 2>&1" || { echo "$1: synthesis or place and route failed ($d)"; return 1; }
    python3 "$TOOLS/fasm2bit.py" "$DB" xcku3p $PART 0x04A63093 "$d/design.fasm" "$d/design.bit" 2> "$d/fasm2bit.log" || { echo "$1: assembly failed"; return 1; }
    python3 "$TOOLS/locations.py" "$DB" xcku3p "$d/routed.json" > "$d/design.ll" || return 1
    if [ "$KRAKEN" != none ]; then
        if "$KRAKEN" check-fasm "$DB" "$d/design.fasm" > "$d/check-fasm.log" 2>&1; then
            fasm_note="check-fasm=0"
        else
            fasm_note="check-fasm=$(wc -l < "$d/check-fasm.log") issues ($d/check-fasm.log)"
        fi
    else
        fasm_note="check-fasm=skipped"
    fi
    hold_line=$(grep -E "hold_fix:|Hold:" "$d/pnr.log" | tail -1 | sed 's/^Info: *//')
    fmax_line=$(grep "Max frequency for clock" "$d/pnr.log" | tail -1 | sed 's/^Info: *//')
    echo "$1: built ($(stat -c %s "$d/design.bit") B, $fasm_note)${fmax_line:+ | $fmax_line}${hold_line:+ | $hold_line}"
    [ "$OFFLINE" = 1 ] && return 0
    scp -q "$d/design.bit" "$RIG:/tmp/card-$1.bit" && ssh "$RIG" "cd ~/opt/src && timeout 120 ./cfg 4 load /tmp/card-$1.bit" > "$d/load.log" 2>&1 \
        || { echo "$1: the load failed ($d/load.log)"; return 1; }
}

blinky() {
    build blinky blinky.v || return 1
    [ "$OFFLINE" = 1 ] && return 0
    d=$WORK/blinky
    scp -q "$d/design.ll" "$RIG:/tmp/card-blinky.ll" && ssh "$RIG" "cd ~/opt/src && timeout 60 ./cfg 4 count /tmp/card-blinky.ll 2 500" > "$d/count.log" 2>&1
    mhz=$(grep -o -- '-> [0-9.]* MHz' "$d/count.log" | head -1 | cut -d' ' -f2)
    echo "blinky: counts at ${mhz:-?} MHz"
    awk -v m="${mhz:-0}" 'BEGIN { exit !(m >= 45 && m <= 55) }'
}

serv() {
    [ -d "$WORK/serv-source" ] || git clone -q https://github.com/olofk/serv.git "$WORK/serv-source" || return 1
    git -C "$WORK/serv-source" checkout -q $SERV_COMMIT || return 1
    rm -rf "$WORK/serv/serv" && mkdir -p "$WORK/serv" && cp -r "$WORK/serv-source" "$WORK/serv/serv"
    # yosys elaborates servant's default program as well as the one given.
    cp "$WORK/serv-source/sw/zephyr_hello.hex" "$WORK/serv/"
    s=serv/servant
    build serv "serv_card.v $s/servant.v $s/servant_gpio.v $s/servant_mux.v $s/servant_ram.v $s/servant_timer.v serv/servile/*.v serv/rtl/*.v" "" "$SERV_SEED" || return 1
    [ "$OFFLINE" = 1 ] && return 0
    d=$WORK/serv
    # SERV's register file is registers: register r's bit 2k+j is memory[r*16+k][j].
    { head -2 "$d/design.ll"
      for r in 6 10; do for k in $(seq 0 15); do for j in 0 1; do
          grep "Net=soc.rf_ram.memory\[$((r*16+k))\]\[$j\]$" "$d/design.ll"; done; done; done
      grep "Net=soc.q$" "$d/design.ll"; } > "$d/watched.ll"
    scp -q "$d/watched.ll" "$RIG:/tmp/card-serv.ll" && ssh "$RIG" "cd ~/opt/src && timeout 60 ./cfg 4 bits /tmp/card-serv.ll 16 500" > "$d/bits.log" 2>&1
    python3 - "$d/bits.log" <<'EOF'
import sys
reads = [line.split()[4] for line in open(sys.argv[1]) if line.startswith("read") and len(line.split()) > 4]
reads = [bits for bits in reads if len(bits) == 65]
value = lambda bits: int(bits[::-1], 2)
t1 = {value(bits[0:32]) for bits in reads}
a0 = {value(bits[32:64]) for bits in reads}
led = {bits[64] for bits in reads}
print("serv: %d reads, t1 %s, a0 %s, LED %s" % (len(reads), sorted("%08x" % v for v in t1), sorted("%08x" % v for v in a0), sorted(led)))
sys.exit(0 if reads and t1 == {0x00100000} and a0 == {0x40000000} and led == {"0", "1"} else 1)
EOF
}

picorv32() {
    [ -d "$WORK/picorv32-source" ] || git clone -q https://github.com/YosysHQ/picorv32.git "$WORK/picorv32-source" || return 1
    git -C "$WORK/picorv32-source" checkout -q $PICORV32_COMMIT || return 1
    d=$WORK/picorv32
    rm -rf "$d" && mkdir -p "$d" && cp "$HERE/designs/picorv32"/* "$d/" && cp "$WORK/picorv32-source/picorv32.v" "$d/"
    # The program, compiled for rv32i, as the memory's 2048 words.
    podman build -q -t localhost/openxus-firmware "$HERE/designs/picorv32" > /dev/null || return 1
    podman run --rm --userns=keep-id -v "$d":/w -w /w localhost/openxus-firmware sh -c \
        'riscv64-unknown-elf-gcc -march=rv32i -mabi=ilp32 -Os -ffreestanding -nostdlib -T link.ld -o firmware.elf start.S firmware.c 2> /dev/null \
         && riscv64-unknown-elf-objcopy -O binary firmware.elf firmware.bin \
         && { od -An -v -tx4 -w4 firmware.bin | tr -d " "; n=$(( $(stat -c %s firmware.bin) / 4 )); while [ $n -lt 2048 ]; do echo 00000000; n=$((n+1)); done; } > firmware.hex' \
        || { echo "picorv32: the program did not compile"; return 1; }
    build picorv32 "top.v picorv32.v" "-nolutram -nosrl -nodsp -nocarry -nowidelut" || return 1
    [ "$OFFLINE" = 1 ] && return 0
    result picorv32 309
}

# The self-tests: each latches a checksum into `result` and then toggles its
# LED. The checksums are xsim's over the designs with Vivado 2025.2's unisim
# models (DSP48E2, URAM288), the clock held until GSR released.
carry8() {
    build carry8 carry8.v "-nobram -nolutram -nosrl -nodsp -nowidelut" || return 1
    [ "$OFFLINE" = 1 ] || result carry8 0x9a13f5d4
}

uram() {
    build uram uram.v || return 1
    [ "$OFFLINE" = 1 ] || result uram 0x4779d889
}

dsp() {
    build dsp dsp.v "-nobram -nolutram -nosrl -nocarry -nowidelut" || return 1
    [ "$OFFLINE" = 1 ] || result dsp 0x13405848
}

sysmon() {
    build sysmon sysmon.v || return 1
    [ "$OFFLINE" = 1 ] && return 0
    d=$WORK/sysmon
    { head -2 "$d/design.ll"
      for k in $(seq 0 31); do grep "Net=result\[$k\]$" "$d/design.ll"; done
      grep "Net=led_register$" "$d/design.ll"; } > "$d/watched.ll"
    scp -q "$d/watched.ll" "$RIG:/tmp/card-sysmon.ll" && ssh "$RIG" "cd ~/opt/src && timeout 60 ./cfg 4 bits /tmp/card-sysmon.ll 12 400" > "$d/bits.log" 2>&1
    python3 - "$d/bits.log" <<'EOF3'
import sys
reads = [line.split()[4] for line in open(sys.argv[1]) if line.startswith("read") and len(line.split()) > 4]
reads = [bits for bits in reads if len(bits) == 33]
vals = {int(bits[0:32][::-1], 2) for bits in reads}
led = {bits[32] for bits in reads}
ok = len(reads) > 0 and len(vals) == 1 and led == {"0", "1"}
if vals:
    v = next(iter(vals))
    temp_c = (((v >> 16) & 0xffff) * 509.3140064 / 65536.0) - 280.2308787
    vcc_v = ((v & 0xffff) * 3.0) / 65536.0
    print("sysmon: %d reads, result 0x%08x (%.2f C, %.4f V), LED %s" % (len(reads), v, temp_c, vcc_v, sorted(led)))
    ok = ok and (15.0 <= temp_c <= 95.0) and (0.75 <= vcc_v <= 0.95)
else:
    print("sysmon: 0 valid reads")
sys.exit(0 if ok else 1)
EOF3
}

startup() {
    build startup "burst_clock.v startup.v" || return 1
    if [ "$TIMING" != none ] && ! grep -Fq 'Sink burst.gate.CE' "$d/pnr.log"; then
        echo "startup: missing timing path to burst.gate.CE"
        return 1
    fi
    [ "$OFFLINE" = 1 ] && return 0
    {
        for bit in $(seq 0 7); do grep -F "Net=edges[$bit]" "$d/design.ll"; done
        grep -E 'Net=(lower|upper)$' "$d/design.ll"
    } > "$d/watched.ll"
    [ "$(wc -l < "$d/watched.ll")" -eq 10 ] || return 1
    scp -q "$d/watched.ll" "$RIG:/tmp/card-startup.ll" &&
        ssh "$RIG" "cd ~/opt/src && timeout 60 ./cfg 4 bits /tmp/card-startup.ll 2 200" > "$d/bits.log" 2>&1 || return 1
    # Bits 9 and 8 are the toggles, bits 7..0 count 37 updates.
    awk '/^read / { print "startup: " $6; reads++; if ($6 != "0x325") bad=1 }
         END { exit (reads != 2 || bad) }' "$d/bits.log"
}

clkdiv() {
    build clkdiv clkdiv.v || return 1
    [ "$OFFLINE" = 1 ] && return 0
    d=$WORK/clkdiv
    scp -q "$d/design.ll" "$RIG:/tmp/card-clkdiv.ll" && ssh "$RIG" "cd ~/opt/src && timeout 60 ./cfg 4 count /tmp/card-clkdiv.ll 2 500" > "$d/count.log" 2>&1
    mhz=$(grep -o -- '-> [0-9.]* MHz' "$d/count.log" | head -1 | cut -d' ' -f2)
    echo "clkdiv: counts at ${mhz:-?} MHz"
    awk -v m="${mhz:-0}" 'BEGIN { exit !(m >= 11.25 && m <= 13.75) }'
}

widelut() {
    build widelut widelut.v "-nobram -nolutram -nosrl -nodsp -nocarry" || return 1
    [ "$OFFLINE" = 1 ] || result widelut 0x72ba6c59
}

slicem() {
    build slicem slicem.v "-nobram -nodsp -nocarry -nowidelut" || return 1
    [ "$OFFLINE" = 1 ] || result slicem 0x174a8d06
}

pll() {
    build pll pll.v || return 1
    [ "$OFFLINE" = 1 ] && return 0
    d=$WORK/pll
    { head -2 "$d/design.ll"
      for k in $(seq 0 31); do grep "Net=result\[$k\]$" "$d/design.ll"; done
      grep "Net=led_register$" "$d/design.ll"; } > "$d/watched.ll"
    scp -q "$d/watched.ll" "$RIG:/tmp/card-pll.ll" && ssh "$RIG" "cd ~/opt/src && timeout 60 ./cfg 4 bits /tmp/card-pll.ll 12 400" > "$d/bits.log" 2>&1
    python3 - "$d/bits.log" <<'EOF4'
import sys
reads = [line.split()[4] for line in open(sys.argv[1]) if line.startswith("read") and len(line.split()) > 4]
reads = [bits for bits in reads if len(bits) == 33]
vals = {int(bits[0:32][::-1], 2) for bits in reads}
led = {bits[32] for bits in reads}
want = 1048576 * 15 // 10
ok = len(reads) > 0 and len(vals) == 1 and led == {"0", "1"}
if vals:
    v = next(iter(vals))
    ratio = v / 1048576.0
    print("pll: %d reads, result %d (ratio %.6f, expected 1.500000), LED %s" % (len(reads), v, ratio, sorted(led)))
    ok = ok and abs(v - want) <= 16
else:
    print("pll: 0 valid reads")
sys.exit(0 if ok else 1)
EOF4
}

# $1's 32-bit `result` and its LED register, read back: it passes when every
# read gives $2 and the LED was seen both off and on.
result() {
    d=$WORK/$1
    { head -2 "$d/design.ll"
      for k in $(seq 0 31); do grep "Net=result\[$k\]$" "$d/design.ll"; done
      grep "Net=led_register$" "$d/design.ll"; } > "$d/watched.ll"
    scp -q "$d/watched.ll" "$RIG:/tmp/card-$1.ll" && ssh "$RIG" "cd ~/opt/src && timeout 60 ./cfg 4 bits /tmp/card-$1.ll 12 400" > "$d/bits.log" 2>&1
    python3 - "$d/bits.log" "$1" "$2" <<'EOF2'
import sys
log, name, want = sys.argv[1], sys.argv[2], int(sys.argv[3], 0)
reads = [line.split()[4] for line in open(log) if line.startswith("read") and len(line.split()) > 4]
reads = [bits for bits in reads if len(bits) == 33]
result = {int(bits[0:32][::-1], 2) for bits in reads}
led = {bits[32] for bits in reads}
print("%s: %d reads, result %s, LED %s" % (name, len(reads), sorted("0x%08x (%d)" % (v, v) for v in result), sorted(led)))
sys.exit(0 if reads and result == {want} and led == {"0", "1"} else 1)
EOF2
}

failed=0
for design in ${*:-blinky serv picorv32 carry8 uram dsp sysmon clkdiv startup widelut slicem pll}; do
    if $design; then echo "PASS $design"; else echo "FAIL $design"; failed=1; fi
done
exit $failed
