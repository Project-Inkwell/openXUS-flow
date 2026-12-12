"""The KU3P's local routing as the LUT network tools see it, read from the device database.

A window is a rectangle of switchboxes (`INT` tiles). Its routing graph is one
table: for each wire of the `INT` tile type and each tile of the window, the
entry `wire * tiles + tile` holds the entry of its node's driver, so entries
with the same driver are one node. Wires that stay inside one switchbox are
nodes of their own: the database's node list leaves them out.

The switches kept follow the electrical rules for a network whose switches may
be set in any combination:

- no switch from `VCC_WIRE` (a mux with no bit set already outputs it),
- none of the 4 two-way `BYPASS` switches of each tile (every other wire has a
  single driver, so one input per mux can never make two drivers meet),
- no clock, global or control wires (`GCLK_*`, `INT_NODE_GLOBAL_*`, `CTRL_*`):
  the network's clock and resets stay with the fixed design.
"""
import json
import os
import re
import subprocess
import sys

import numpy

SKIP_WIRE = re.compile(r"^(GCLK_|INT_NODE_GLOBAL_|CTRL_)")
CLB_PIN = re.compile(r"^CLE\w*_X\d+Y\d+/CLE_CLE_[LM]_SITE_0_(([A-H])(_O|MUX|Q2|Q|[1-6]|X|_I))$")


def kept_pips(database):
    """The `INT` tile's switches a network may use, as (source, destination) wire names."""
    pips = json.load(open(os.path.join(database, "tile_type_INT.json")))["pips"].values()
    return sorted(
        (p["src_wire"], p["dst_wire"])
        for p in pips
        if p["src_wire"] != "VCC_WIRE"
        and str(p["is_directional"]) == "1"
        and not SKIP_WIRE.match(p["src_wire"])
        and not SKIP_WIRE.match(p["dst_wire"])
    )


def pip_bits(database):
    """Each `INT` switch's configuration bits, as `<frame>_<bit>` words, by (source, destination)."""
    bits = {}
    for line in open(os.path.join(database, "segbits_int.db")):
        words = line.split()
        _, dst, src = words[0].split(".", 2)
        bits[(src, dst)] = " ".join(words[1:])
    return bits


def slice_muxes(database):
    """The inputs of a slice's flip-flop and output muxes, from the A row of `SLICEL`."""
    bels = json.load(open(os.path.join(database, "site_type_SLICEL.json")))["SLICEL"]["bels"]
    return {
        name: {pin: info["wire"] for pin, info in sorted(bels[bel]["pins"].items()) if info["dir"] == "INPUT"}
        for name, bel in (("ffmux1", "FFMUXA1"), ("ffmux2", "FFMUXA2"), ("outmux", "OUTMUXA"))
    }


def window_nodes(database, xs, ys):
    """Each node with a member in the window's tiles, as its list of `<tile>/<wire>`."""
    pattern = "INT_X(%s)Y(%s)/" % ("|".join(map(str, xs)), "|".join(map(str, ys)))
    text = os.path.join(database, "xcku3p", "nodes.txt")
    if os.path.exists(text):
        source = subprocess.Popen(["grep", "-E", pattern, text], stdout=subprocess.PIPE, text=True)
    else:
        cat = subprocess.Popen(["zstdcat", text + ".zst"], stdout=subprocess.PIPE)
        source = subprocess.Popen(["grep", "-E", pattern], stdin=cat.stdout, stdout=subprocess.PIPE, text=True)
    for line in source.stdout:
        yield line.split()
    source.wait()


class Timing:
    """Worst-case (slow corner, maximum) delays in ns of one speed grade, from the database's timing models."""

    def __init__(self, database, grade="2-e"):
        self.path = os.path.join(database, "timing", grade)
        if not os.path.isdir(self.path):
            sys.exit(f"{self.path} is missing: unpack it with "
                     f"zstd -d -c {database}/timing.tar.zst | tar -C {database} -xf -")
        self.types = {}

    def _type(self, tile_type):
        if tile_type not in self.types:
            path = os.path.join(self.path, f"tile_type_{tile_type}.json")
            model = json.load(open(path)) if os.path.exists(path) else {"wires": {}, "pips": {}}
            wires = {w: float(v["delay"][3]) for w, v in model["wires"].items() if v}
            pips = {(v["src_wire"], v["dst_wire"]): float(v["src_to_dst"]["delay"][3])
                    for v in model["pips"].values() if v.get("src_to_dst")}
            self.types[tile_type] = (wires, pips)
        return self.types[tile_type]

    def wire(self, tile_type, wire):
        return self._type(tile_type)[0].get(wire, 0.0)

    def pip(self, tile_type, src, dst):
        return self._type(tile_type)[1].get((src, dst), 0.0)

    def slice(self):
        """A LUT6's slowest input to O6, a flip-flop's clock to Q, and its D setup, from `SLICEL.sdf`."""
        sdf = open(os.path.join(self.path, "timings", "SLICEL.sdf")).read()
        cells = re.split(r"\(CELL\b", sdf)
        def most(text):
            return max(float(v) for v in re.findall(r"-?\d+\.\d+", text))
        lut = max(most(" ".join(re.findall(r"\(IOPATH A\d O6 [^\n]*", c)))
                  for c in cells if 'CELLTYPE "LUT6"' in c)
        ff = next(c for c in cells if "INSTANCE SLICEL/AFF)" in c)
        clk_q = most(" ".join(re.findall(r"\(IOPATH \(posedge CLK\) Q [^\n]*", ff)))
        setup = re.search(r"\(SETUPHOLD D \(posedge CLK\) \(([-\d.]+)::([-\d.]+)\)", ff)
        return {"lut6": lut, "clk_q": clk_q, "setup": max(0.0, float(setup.group(2)))}


class Window:
    """A rectangle of switchboxes, `xs` by `ys`, and the routing graph between them."""

    def __init__(self, database, xs, ys, timing=None):
        self.xs, self.ys = list(xs), list(ys)
        self.count = len(self.xs) * len(self.ys)
        tile_index = {f"INT_X{x}Y{y}": i for i, (y, x) in enumerate((y, x) for y in self.ys for x in self.xs)}
        self.pips = kept_pips(database)
        self.wires = sorted({w for p in self.pips for w in p})
        self.wire_index = {w: i for i, w in enumerate(self.wires)}
        driven = {d for _, d in self.pips}

        grid = json.load(open(os.path.join(database, "xcku3p", "tilegrid.json")))
        self.sides = self._sides(grid)
        tile_type = {name: v["type"] for name, v in grid.items()} if timing else {}

        n = self.count
        self.driver = numpy.arange(len(self.wires) * n, dtype=numpy.int64)
        self.delay = None
        if timing:
            per_wire = numpy.array([timing.wire("INT", w) for w in self.wires], dtype=numpy.float32)
            self.delay = numpy.repeat(per_wire, n)
        self.pin_of = {}
        for members in window_nodes(database, self.xs, self.ys):
            entries, pin = [], None
            for member in members:
                tile, wire = member.split("/", 1)
                if tile in tile_index and wire in self.wire_index:
                    entries.append((wire in driven, self.wire_index[wire] * n + tile_index[tile], wire))
                match = CLB_PIN.match(member)
                if match:
                    pin = match.group(1)
            if not entries:
                continue
            entries.sort(key=lambda e: (not e[0], e[1]))
            for _, entry, _ in entries:
                self.driver[entry] = entries[0][1]
            if timing:
                self.delay[entries[0][1]] = sum(
                    timing.wire(tile_type.get(m.split("/", 1)[0], ""), m.split("/", 1)[1]) for m in members)
            if pin:
                for _, _, wire in entries:
                    if wire.startswith(("LOGIC_OUTS_", "IMUX_", "BYPASS_")):
                        if self.pin_of.setdefault(wire, pin) != pin:
                            sys.exit(f"{wire} reaches {self.pin_of[wire]} in one tile and {pin} in another")

    def _sides(self, grid):
        """For each tile of the window, the types of the tiles west and east of it."""
        at = {(v["grid_x"], v["grid_y"]): v["type"] for v in grid.values()}
        sides = []
        for y in self.ys:
            for x in self.xs:
                tile = grid.get(f"INT_X{x}Y{y}")
                if not tile or tile["type"] != "INT":
                    sys.exit(f"INT_X{x}Y{y} is not an INT tile: pick a window of switchboxes only")
                gx, gy = tile["grid_x"], tile["grid_y"]
                sides.append((at.get((gx - 1, gy), "?"), at.get((gx + 1, gy), "?")))
        return sides
