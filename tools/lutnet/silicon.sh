#!/bin/sh
# silicon.sh <test directory>...: region.py's tests on the card, each checked
# against its model. Each test's bitstream goes into the AS02MC04's volatile
# configuration memory over JTAG on the rig, never the flash. The harness
# gives the network its edges and stops the clock. Then the network's
# flip-flops and the harness counters are read back twice, and
# `region.py check` compares them with the model. Says PASS or FAIL for each,
# and exits non-zero if any failed.
#
#   RIG  the rig's ssh address; `cfg` (tools/ch347) built in ~/opt/src there
set -u
RIG=${RIG:?set RIG to the rig ssh address}
HERE=$(cd "$(dirname "$0")" && pwd)
r=$(ssh "$RIG" 'mktemp -d /tmp/lutnet.XXXXXXXX') || exit 1
failed=0
for d in "$@"; do
    n=$(basename "$d")
    scp -q "$d/design.bit" "$d/region.ll" "$d/harness.ll" "$RIG:$r/" || exit 1
    (cd "$d" && sha256sum design.bit region.ll harness.ll) |
        ssh "$RIG" "cd $r && sha256sum -c - &&
                    timeout 15 ~/opt/src/cfg 4 regs | grep -iq 'IDCODE.*04a63093' &&
                    timeout 120 ~/opt/src/cfg 4 load design.bit" > "$d/load.log" 2>&1 ||
        { echo "$n: the load failed ($d/load.log)"; exit 1; }
    ssh "$RIG" "timeout 60 ~/opt/src/cfg 4 bits $r/region.ll 2 200" > "$d/region.log" 2>&1 &&
        ssh "$RIG" "timeout 60 ~/opt/src/cfg 4 bits $r/harness.ll 2 200" > "$d/harness.log" 2>&1 ||
        { echo "$n: readback failed"; failed=1; continue; }
    python3 "$HERE/region.py" check "$d" || failed=1
done
exit $failed
