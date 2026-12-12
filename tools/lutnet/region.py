"""Small LUT networks around one switchbox, as bitstreams to run on the card and check against a model.

A region is a square of switchboxes (`INT` tiles) around a center, plus the
slices beside them. There are three steps:

- `harness`: a fixed design that gives the region its clock. nextpnr places
  and routes it once per region. The startup self-test's burst clock issues
  exactly `left` edges; the initial value of `left` is set per bitstream, and
  `edges` counts the updates. One placeholder per enable group makes nextpnr
  route both the clock and the synchronized startup enable there.
- `make`: puts one network into the harness. A network is a genome, the LUT
  tables and the flip-flops' initial values. It writes the bitstream, the
  readback places of the network's flip-flops and of the harness counters, and
  the model's states for every step count the card may show.
- `check`: requires the requested number of edges and the corresponding state.

The network can only be written in ways that are legal. That follows from how
it is written, not from checks afterwards:

- A genome holds one index per mux into that mux's allowed inputs: the
  switches of a setting from sweep.py, which have no loops and no two-way,
  clock, global or control switches. So a mux has at most one input, and two
  drivers never meet.
- The writer only knows the region's switchboxes and slices. In a slice it
  writes only LUT tables, initial values, and one fixed template of flip-flop
  modes: D from the LUT, startup enable, reset unused. So it cannot write a
  bit outside the region or set any other mode.
- A genome changes on a running card in two phases (`phases`): first the
  changed muxes are cleared, then set. At no point during the frame writes
  does a mux have two inputs. A cleared mux outputs high.

The network excludes muxes used by the harness. `merge` checks that the
region's slices contain only placeholders and that the muxes are disjoint.

    region.py harness <database> [--center INT_X12Y100] [--radius 0]
    region.py make <database> [--center INT_X12Y100] [--radius 0] [--scheme local]
                   [--mode "recurrent, Q+Q2"] [--tables random|copy|parity] [--steps 5] [--seed 1]
    region.py check <test directory>
"""
import argparse
import collections
import json
import os
import re
import shutil
import subprocess
import sys

import numpy

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
REPO = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

from bitstream import image  # noqa: E402
from fabric import kept_pips  # noqa: E402
from fasm2bit import assemble  # noqa: E402
from locations import frame_places, init_cells  # noqa: E402
from sweep import MODES, OTHER, SCHEMES, Fabric, Setting  # noqa: E402

WORK = os.environ.get("WORK", os.path.expanduser("~/.cache/openxus-flow"))
PART = "xcku3p-ffvb676-2-e"
IDCODE = 0x04A63093
LETTERS = "ABCDEFGH"
COUNTER = 16
PLACEHOLDERS = ("AFF", "BFF2", "EFF", "FFF2")
FF_MODES = ("FFORLATCH.FF", "FFSR.SRLOW", "SYNC_ATTR.SYNC", "CE_ACTIVE.TRUE", "CE_GND.FALSE",
            "SR_ACTIVE.FALSE", "SR_VCC.FALSE")
TABLES = {
    # The output copies input 1 (and in two-neuron mode, the 5-input half copies input 2).
    "copy": (0xAAAAAAAAAAAAAAAA, 0xAAAAAAAACCCCCCCC),
    # The parity of all inputs.
    "parity": (0x6996966996696996, 0x6996966996696996),
}

Slice = collections.namedtuple("Slice", "lut tile tile_type site site_type")


class Genome:
    """A network: for each mux an index into its allowed inputs, or -1 for none; each LUT's table; each flip-flop's initial value.

    The constructor is the only place the indices are checked, and they can
    only name one of the mux's own allowed inputs.
    """

    def __init__(self, region, pick, tables, init):
        deg = numpy.diff(region.s.ioff)
        self.pick = numpy.asarray(pick, dtype=numpy.int32)
        if self.pick.shape != deg.shape or not ((self.pick == -1) | ((self.pick >= 0) & (self.pick < deg))).all():
            raise ValueError("a pick is not one of its mux's allowed inputs")
        self.tables = [int(t) & (2**64 - 1) for t in tables]
        self.init = numpy.asarray(init, dtype=numpy.uint8) & 1
        if len(self.tables) != 8 * len(region.slices) or len(self.init) != len(region.ffs):
            raise ValueError("a table or initial value for each of the region's LUTs and flip-flops")

    def save(self, path):
        json.dump({"pick": self.pick.tolist(), "tables": ["%016x" % t for t in self.tables],
                   "init": "".join(map(str, self.init))}, open(path, "w"))


class Region:
    """The switchboxes within radius of the center, the slices beside them, and the one writer for networks in them."""

    def __init__(self, database, center, radius, scheme, mode):
        match = re.match(r"INT_X(\d+)Y(\d+)$", center)
        if not match:
            sys.exit(f"{center}: name a switchbox, INT_X<x>Y<y>")
        cx, cy = map(int, match.groups())
        self.database, self.center, self.radius, self.scheme, self.mode = database, center, radius, scheme, mode
        self.xs = list(range(cx - radius, cx + radius + 1))
        self.ys = list(range(cy - radius, cy + radius + 1))
        _, outputs, k, registered = MODES[mode]
        if not registered:
            sys.exit(f"{mode}: only registered networks run on the harness's clock")
        self.outputs, self.k = outputs, k
        self.f = Fabric(database, self.xs, self.ys)
        self.f.describe()
        # Fabric's edge e is switch e % len(pips) of switchbox e // len(pips).
        self.pips = kept_pips(database)

        grid = json.load(open(os.path.join(database, "xcku3p", "tilegrid.json")))
        self.grid = grid
        at = {(t["grid_x"], t["grid_y"]): name for name, t in grid.items()}
        self.ints = [f"INT_X{x}Y{y}" for y in self.ys for x in self.xs]
        path = os.path.join(harness_dir(center, radius), "harness", "design.fasm")
        # A harness route owns its destination mux, even if it just crosses the region.
        if os.path.exists(path):
            with open(path) as design:
                reserved = {tuple(line.split(".")[:2]) for line in design
                            if line.startswith("INT_X") and not line.rstrip().endswith(".VCC_WIRE")}
            for index, (tile, wire) in enumerate(zip(self.f.tile, self.f.wire)):
                if (self.ints[tile], self.f.wires[wire]) in reserved:
                    self.f.kind[index] = OTHER
        self.s = Setting(self.f, scheme, mode, (self.xs, self.ys))
        self.slices = []
        for t, name in enumerate(self.ints):
            gx, gy = grid[name]["grid_x"], grid[name]["grid_y"]
            for side, dx in enumerate((-1, 1)):
                tile = at.get((gx + dx, gy))
                if tile and grid[tile]["type"].startswith("CLE"):
                    (site, site_type), = grid[tile]["sites"].items()
                    self.slices.append(Slice(t * 16 + side * 8, tile, grid[tile]["type"], site, site_type))
        if not self.slices:
            sys.exit(f"{center}: no slices beside the region's switchboxes")
        # The flip-flops, in readback order: per slice, per LUT, Q then Q2.
        self.ffs = [(i, letter, out) for i in range(len(self.slices)) for letter in range(8) for out in sorted(outputs)]
        self.ff_of = {(self.slices[i].lut + letter, out): n for n, (i, letter, out) in enumerate(self.ffs)}

    def name(self, n):
        i, letter, out = self.ffs[n]
        return f"{self.slices[i].site}/{LETTERS[letter]}{'FF' if out == 'Q' else 'FF2'}"

    def random(self, rng, tables="random"):
        """A genome whose every mux picks one of its inputs at random, with random initial values."""
        deg = numpy.diff(self.s.ioff)
        pick = numpy.where(deg > 0, (rng.random(len(deg)) * numpy.maximum(deg, 1)).astype(numpy.int32), -1)
        n = 8 * len(self.slices)
        if tables == "random":
            table = [int(rng.integers(0, 2**63)) * 2 + int(rng.integers(0, 2)) for _ in range(n)]
        else:
            two = any(j == 1 for j in self.outputs.values())
            table = [TABLES[tables][two]] * n
        return Genome(self, pick, table, rng.integers(0, 2, len(self.ffs)))

    def features(self, g):
        """The genome as FASM: the switches it picks, and each slice's tables, flip-flop modes and initial values."""
        s = self.s
        lines = []
        on = numpy.flatnonzero(g.pick >= 0)
        for e in s.iedge[s.ioff[on] + g.pick[on]]:
            t, p = divmod(int(e), len(self.pips))
            src, dst = self.pips[p]
            lines.append(f"{self.ints[t]}.{dst}.{src}")
        for i, sl in enumerate(self.slices):
            for letter, name in enumerate(LETTERS):
                lines.append(f"{sl.tile}.{sl.site_type}_X0.{name}6LUT.EQN[63:0] = 64'b{g.tables[8 * i + letter]:064b}")
        for n, (i, letter, out) in enumerate(self.ffs):
            sl, name = self.slices[i], LETTERS[letter]
            two = out == "Q2"
            site = f"{sl.tile}.{sl.site_type}_X0"
            lines.append(f"{site}.FFMUX{name}{2 if two else 1}.{'D5' if self.outputs[out] else 'D6'}")
            element = f"{site}.{name}FF{'2' if two else ''}"
            lines += [f"{element}.{mode}" for mode in FF_MODES]
            lines.append(f"{element}.FFINIT.INIT{g.init[n]}")
        return lines

    def phases(self, old, new):
        """The two genomes to write, in order, to go from old to new on a running card: the changed muxes cleared, then set."""
        cleared = numpy.where(old.pick != new.pick, -1, old.pick)
        return [Genome(self, cleared, old.tables, old.init), new]

    def wiring(self, g):
        """For each LUT input of the region, the flip-flop whose output reaches it, or -1: none, so it reads high."""
        s, f = self.s, self.f
        choice = numpy.full(s.M, -1, dtype=numpy.int32)
        on = g.pick >= 0
        choice[on] = s.iu[s.ioff[:-1][on] + g.pick[on]]
        source = s.source[s.nodes]
        root = numpy.where(source, numpy.arange(s.M), -1)
        for level in numpy.unique(s.level):
            at = numpy.flatnonzero((s.level == level) & (choice >= 0))
            root[at] = root[choice[at]]
        ff_of_node = numpy.full(s.M, -1, dtype=numpy.int64)
        for v in numpy.flatnonzero(source):
            node = s.nodes[v]
            ff_of_node[v] = self.ff_of[(int(f.lut[node]), str(f.what[node]))]
        drive = numpy.full((8 * len(self.slices), 6), -1, dtype=numpy.int64)
        for i, sl in enumerate(self.slices):
            for letter in range(8):
                for pin in range(self.k):
                    p = s.lut_pins[(sl.lut + letter) * self.k + pin]
                    if p >= 0 and root[s.pin_node[p]] >= 0:
                        drive[8 * i + letter, pin] = ff_of_node[root[s.pin_node[p]]]
        return drive

    def run(self, g, steps):
        """The flip-flops' states after 0..steps clock edges, as the model computes them."""
        drive = self.wiring(g)
        tables = numpy.array(g.tables, dtype=numpy.uint64)
        lut = numpy.array([8 * i + letter for i, letter, _ in self.ffs])
        five = numpy.array([self.outputs[out] == 1 for _, _, out in self.ffs])
        weight = numpy.uint64(1) << numpy.arange(6, dtype=numpy.uint64)
        state = g.init.copy()
        states = [state]
        for _ in range(steps):
            bits = numpy.where(drive >= 0, state[numpy.maximum(drive, 0)], 1).astype(numpy.uint64)
            address = (bits * weight).sum(1)
            o6 = (tables >> address) & numpy.uint64(1)
            o5 = (tables >> (address & numpy.uint64(31))) & numpy.uint64(1)
            state = numpy.where(five, o5[lut], o6[lut]).astype(numpy.uint8)
            states.append(state)
        return states

    def readback(self):
        """The .ll lines of the network's flip-flops, in the order of `ffs`."""
        where = Places(self.database, self.grid)
        lines = ["Revision 4", f"; the flip-flops of the LUT network around {self.center}, radius {self.radius}"]
        for n, (i, letter, out) in enumerate(self.ffs):
            sl = self.slices[i]
            lines.append(where.line(sl.site, f"{LETTERS[letter]}FF{'2' if out == 'Q2' else ''}", f"n{n}"))
        return lines


class Places:
    """Where a flip-flop's state is in a readback, as `locations.py` finds it."""

    def __init__(self, database, grid):
        self.grid = grid
        self.cells = init_cells(database)
        self.places, self.frame_bits = frame_places(database, PART)
        self.tile_of_site = {site: name for name, t in grid.items() for site in t["sites"]}

    def element(self, site, bel):
        """`<tile>.<site type>_X<index>.<bel>`, the prefix of the flip-flop's features."""
        tile = self.tile_of_site[site]
        sites = self.grid[tile]["sites"]
        return f"{tile}.{sites[site]}_X{list(sites).index(site)}.{bel}"

    def line(self, site, bel, net):
        tile = self.tile_of_site[site]
        kind = self.grid[tile]["type"] + "." + self.element(site, bel).split(".", 1)[1]
        row, bit = (int(v) for v in self.cells[kind].split("_"))
        share = self.grid[tile]["bits"]["0"]
        frame = int(share["baseaddr"], 16) + row
        offset = share["offset_bit"] + bit
        return "Bit %d 0x%08x %d SLR0 0 Block=%s Latch=%s Net=%s" % (
            self.places[frame] * self.frame_bits + offset, frame, offset, site, bel, net)


def harness_dir(center, radius):
    return os.path.join(WORK, "lutnet", f"{center}-r{radius}")


def podman(command):
    image = os.environ.get("IMAGE", "localhost/openxus-flow")
    nextpnr = os.environ.get("NEXTPNR", os.path.join(REPO, "nextpnr"))
    return subprocess.call(["podman", "run", "--rm", "--userns=keep-id", "-v", f"{nextpnr}:/src", "-v", f"{WORK}:/work",
                            "-w", "/work", image, "sh", "-c", command])


def harness(region):
    """The harness's Verilog for the region's slices, placed and routed by nextpnr."""
    d = os.path.join(harness_dir(region.center, region.radius), "harness")
    os.makedirs(d, exist_ok=True)
    holds = []
    placement = []
    for n, sl in enumerate(region.slices):
        for bel in PLACEHOLDERS:
            name = f"hold_{n}_{bel}"
            placement.append(f"{name}\t{sl.site}/{bel}\n")
            holds.append(f"    (* keep *) FDRE #(.INIT(1'b0)) {name} "
                         "(.C(clk), .CE(armed), .R(1'b0), .D(1'b1), .Q());")
    with open(os.path.join(d, "region.bels"), "w") as stream:
        stream.writelines(placement)
    verilog = f"""// The harness around a LUT network (made by tools/lutnet/region.py for {region.center}, radius {region.radius}):
module top(output led);
    wire clk, armed;
    burst_clock burst (.clk(clk), .armed(armed), .led(led));
    (* keep = "true" *) reg [{COUNTER - 1}:0] edges = {COUNTER}'d0;
    always @(posedge clk)
        if (armed)
            edges <= edges + 1'b1;
{chr(10).join(holds)}
endmodule
"""
    open(os.path.join(d, "harness.v"), "w").write(verilog)
    for filename in ("burst_clock.v", "design.xdc"):
        shutil.copy(os.path.join(REPO, "card", "designs", "startup", filename), d)
    rel = os.path.relpath(d, WORK)
    up = "/".join([".."] * len(rel.split(os.sep)))
    status = podman(
        f"cd {rel} && yosys -q -l synth.log -p 'read_verilog -sv burst_clock.v harness.v; synth_xilinx -family xcup -top top -flatten "
        f"-nobram -nolutram -nosrl -nodsp -nocarry -nowidelut; write_json design.json' > /dev/null 2>&1 "
        f"&& {up}/nextpnr-build/nextpnr-himbaechel --chipdb {up}/ku3p.bin --device {PART} -o xdc=design.xdc "
        f"--json design.json -o preplaced=region.bels -o fasm=design.fasm -o hold-fix --router router2 --write routed.json > pnr.log 2>&1")
    if status:
        sys.exit(f"the harness did not build: {d}/synth.log, {d}/pnr.log")
    where = Places(region.database, region.grid)
    found = counters(d)
    want = [(name, b) for name in ("edges", "left") for b in range(COUNTER)]
    if set(want) - set(found):
        sys.exit(f"the harness lost counter bits {sorted(set(want) - set(found))}: {d}/routed.json")
    open(os.path.join(d, "harness.ll"), "w").write(
        f"Revision 4\n; the harness's edges[0..{COUNTER - 1}] and left[0..{COUNTER - 1}]\n"
        + "".join(where.line(*found[w], "%s[%d]" % w) + "\n" for w in want))
    print(f"harness: {d}")


def counters(d):
    """The site and bel of each bit of the harness's counters, by (name, bit), from nextpnr's placement."""
    routed = json.load(open(os.path.join(d, "routed.json")))["modules"]["top"]
    names = {}
    for name, net in routed["netnames"].items():
        for k, bit in enumerate(net["bits"]):
            names.setdefault(bit, f"{name}[{k}]" if len(net["bits"]) > 1 else name)
    found = {}
    for cell in routed["cells"].values():
        q = cell["connections"].get("Q")
        match = re.fullmatch(r"(?:burst\.)?(edges|left)\[(\d+)\]", names.get(q[0], "")) if cell["type"] == "SLICE_FFX" and q else None
        if match:
            found[(match.group(1), int(match.group(2)))] = tuple(cell["attributes"]["NEXTPNR_BEL"].split("/"))
    return found


def merge(region, genome, steps):
    """The harness's FASM with the network in the region and `left` starting at steps."""
    d = os.path.join(harness_dir(region.center, region.radius), "harness")
    if not os.path.exists(os.path.join(d, "routed.json")):
        sys.exit(f"no harness for {region.center}, radius {region.radius}: run region.py harness first")
    ints = set(region.ints)
    cles = {sl.tile for sl in region.slices}
    sites = {sl.site for sl in region.slices}
    routed = json.load(open(os.path.join(d, "routed.json")))["modules"]["top"]
    where = Places(region.database, region.grid)
    locations = counters(d)
    left = {b: where.element(*locations[("left", b)]) + ".FFINIT." for b in range(COUNTER)}
    for name, cell in routed["cells"].items():
        site = cell["attributes"].get("NEXTPNR_BEL", "").split("/")[0]
        if site in sites and not name.startswith("hold_"):
            sys.exit(f"nextpnr placed the harness's {name} in the region ({site}): move the region")
    if not 0 <= steps < 2**COUNTER:
        sys.exit(f"expected 0 to {2**COUNTER - 1} steps")
    init = {left[b]: (steps >> b) & 1 for b in range(COUNTER)}
    lines = []
    network = region.features(genome)
    muxes = {line.rsplit(".", 1)[0] for line in network if line.startswith("INT_X")}
    enables = set()
    for line in open(os.path.join(d, "design.fasm")):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        name = line.split()[0]
        tile, rest = name.split(".", 1)
        if tile in cles:
            if rest.endswith(".CE_ACTIVE.TRUE"):
                enables.add((tile, rest.split(".")[1]))
            continue
        if tile in ints:
            if rest.endswith(".VCC_WIRE"):
                continue
            if name.rsplit(".", 1)[0] in muxes:
                sys.exit(f"the harness and network share a mux ({line})")
        stem = name[: -len("INIT0")] if name.endswith((".FFINIT.INIT0", ".FFINIT.INIT1")) else None
        if stem in init:
            line = f"{stem}INIT{init.pop(stem)}"
        lines.append(line)
    if init:
        sys.exit(f"the harness's FASM sets no initial value for {sorted(init)}")
    if any((tile, bel) not in enables for tile in cles for bel in PLACEHOLDERS):
        sys.exit("missing startup enables: rebuild the harness")
    return lines + network


def make(region, args):
    rng = numpy.random.default_rng(args.seed)
    genome = region.random(rng, args.tables)
    mode = {"recurrent, Q": "q", "recurrent, Q+Q2": "q2", "recurrent, 2x5": "2x5", "north, pipelined": "north"}[region.mode]
    name = args.name or f"{region.scheme.replace('>', '-').replace(',', '')}-{mode}-{args.tables}-s{args.seed}-n{args.steps}"
    d = os.path.join(harness_dir(region.center, region.radius), name)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "design.fasm"), "w").write("\n".join(merge(region, genome, args.steps)) + "\n")
    genome.save(os.path.join(d, "genome.json"))
    open(os.path.join(d, "region.ll"), "w").write("\n".join(region.readback()) + "\n")
    src = os.path.join(harness_dir(region.center, region.radius), "harness", "harness.ll")
    open(os.path.join(d, "harness.ll"), "w").write(open(src).read())
    states = region.run(genome, args.steps)
    drive = region.wiring(genome)
    used = len({int(x) for x in drive.ravel() if x >= 0})
    json.dump({"center": region.center, "radius": region.radius, "scheme": region.scheme, "mode": region.mode,
               "tables": args.tables, "seed": args.seed, "steps": args.steps,
               "ffs": [region.name(n) for n in range(len(region.ffs))],
               "states": ["".join(map(str, s)) for s in states]}, open(os.path.join(d, "expect.json"), "w"))
    frames, unknown = assemble(region.database, "xcku3p", PART, os.path.join(d, "design.fasm"))
    if unknown:
        sys.exit(f"unencoded features: {sorted(set(unknown))}")
    with open(os.path.join(d, "design.bit"), "wb") as stream:
        stream.write(image(frames.words(), IDCODE, PART))
    switches = int((genome.pick >= 0).sum())
    pins = int((drive >= 0).sum())
    print(f"{d}: {len(region.slices)} slices, {len(region.ffs)} flip-flops ({used} feed a LUT input), "
          f"{switches} switches, {pins} of {drive.size} LUT inputs wired")


def check(d):
    """The card's readback against the model: PASS if the network's flip-flops hold the model's state after the edges given."""
    expect = json.load(open(os.path.join(d, "expect.json")))
    name = os.path.basename(d.rstrip("/"))

    def readback(filename, width):
        path = os.path.join(d, filename)
        if not os.path.isfile(path):
            sys.exit(f"{name}: FAIL, missing {path}")
        with open(path) as log:
            reads = [line.split() for line in log if line.startswith("read ")]
        if len(reads) != 2 or any(len(row) < 5 or len(row[4]) != width or set(row[4]) - set("01") for row in reads):
            sys.exit(f"{name}: FAIL, expected two {width}-bit reads in {path}")
        if reads[0][4] != reads[1][4]:
            sys.exit(f"{name}: FAIL, unstable readback in {path}")
        return reads[0][4]

    bits = readback("region.log", len(expect["ffs"]))
    counters = readback("harness.log", 2 * COUNTER)
    edges = int(counters[:COUNTER][::-1], 2)
    left = int(counters[COUNTER:2 * COUNTER][::-1], 2)
    if left:
        print(f"{name}: FAIL, the clock has not stopped ({left} edges left, {edges} given)")
        return False
    states = expect["states"]
    if edges != expect["steps"]:
        print(f"{name}: FAIL, {edges} edges given, {expect['steps']} requested")
        return False
    want = states[edges]
    wrong = [i for i, (a, b) in enumerate(zip(bits, want)) if a != b]
    if not wrong:
        print(f"{name}: PASS, {len(bits)} flip-flops match at step {edges}")
        return True
    near = [n for n, s in enumerate(states) if s == bits]
    print(f"{name}: FAIL, {len(wrong)} of {len(bits)} flip-flops differ from the model after {edges} edges"
          + (f"; the readback is the model's state after {near} edges" if near else ""))
    for i in wrong[:16]:
        print(f"  {expect['ffs'][i]}: card {bits[i]}, model {want[i]}")
    return False


def main():
    args = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    args.add_argument("command", choices=("harness", "make", "check"))
    args.add_argument("path", help="the device's database (harness, make), or a test directory (check)")
    args.add_argument("--center", default="INT_X12Y100")
    args.add_argument("--radius", type=int, default=0, help="switchboxes each side of the center")
    args.add_argument("--scheme", default="local", choices=sorted(SCHEMES))
    args.add_argument("--mode", default="recurrent, Q+Q2", choices=[m for m, v in MODES.items() if v[3]])
    args.add_argument("--tables", default="random", choices=("random",) + tuple(TABLES))
    args.add_argument("--steps", type=int, default=5, help="clock edges the harness gives")
    args.add_argument("--seed", type=int, default=1)
    args.add_argument("--name", help="the test's directory name (default from its settings)")
    args = args.parse_args()
    if args.command == "check":
        sys.exit(0 if check(args.path) else 1)
    region = Region(args.path, args.center, args.radius, args.scheme, args.mode)
    if args.command == "harness":
        harness(region)
    else:
        make(region, args)


if __name__ == "__main__":
    main()
