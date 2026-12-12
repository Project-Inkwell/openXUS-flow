"""How many of the KU3P's LUTs a network can use, and how much rewiring freedom that leaves.

For each setting, sweep.py keeps those switches of a block's routing that let
every choice of mux inputs be legal:

- the routing has no loops: each switch climbs a fixed order of stages
  (output, relay, wire of hop 1, relay, wire of hop 2, ..., local nodes, pin),
  which also bounds the length, and so the delay, of every connection;
- for a combinational network there are no loops through LUTs either: signals
  only flow north, so each row of LUTs is a layer.

Then it measures, over the block's core:

- choice: the outputs each LUT input can pick from, and the genome's size;
- use: in a random genome, and after a local search for use (genome.c), the
  neurons whose output feeds another LUT and the LUT inputs whose signals differ;
- freedom: the single-mux changes the searched genome allows that keep its use;
- speed: the slowest connection the stages allow, worst-case corner, with the LUT.

    sweep.py <database> [--xs 4:19] [--ys 60:119] [--margin 4,16] [--only NAME] [--out sweep.json]
"""
import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import time

import numpy

from fabric import Timing, Window

HERE = os.path.dirname(os.path.abspath(__file__))

# Stage kinds of the INT tile's wires.
OUT, RELAY, WIRE, ISDQ, INODE, BOUNCE, NIMUX, IMUX, OTHER = range(9)
KINDS = (("LOGIC_OUTS_", OUT), ("INT_NODE_SDQ_", RELAY), ("SDQNODE_", RELAY), ("INT_INT_SDQ_", ISDQ),
         ("INODE_", INODE), ("BOUNCE_", BOUNCE), ("INT_NODE_IMUX_", NIMUX), ("IMUX_", IMUX))
WIRE_NAME = re.compile(r"^(NN|SS|EE|WW)(\d+)_")

# Hops: the wire lengths each hop may use, in order.
SCHEMES = {
    "local": [],
    "1": [(1,)],
    "1,2": [(1, 2)],
    "4>1,2": [(4,), (1, 2)],
    "4>12>1,2": [(4,), (12,), (1, 2)],
}
# Modes: flow ("any": registered, loops through LUTs allowed; "north": each row
# a layer), the outputs that carry each neuron (j = 0 for O6, 1 for O5),
# inputs per LUT, and whether the outputs are registered.
MODES = {
    "recurrent, Q": ("any", {"Q": 0}, 6, True),
    "recurrent, Q+Q2": ("any", {"Q": 0, "Q2": 0}, 6, True),
    "recurrent, 2x5": ("any", {"Q": 0, "Q2": 1}, 5, True),
    "north, comb": ("north", {"_O": 0, "MUX": 0}, 6, False),
    "north, pipelined": ("north", {"Q": 0, "Q2": 0}, 6, True),
    "north, comb 2x5": ("north", {"_O": 0, "MUX": 1}, 5, False),
}


class Fabric:
    """A block's routing graph, one entry per node, with delays and pins."""

    def __init__(self, database, xs, ys):
        timing = Timing(database)
        self.slice = timing.slice()
        win = Window(database, xs, ys, timing)
        n = win.count
        uniq, node_of = numpy.unique(win.driver, return_inverse=True)
        pairs = numpy.array([(win.wire_index[s], win.wire_index[d]) for s, d in win.pips], dtype=numpy.int64)
        tiles = numpy.arange(n)
        src = (pairs[:, 0][None, :] * n + tiles[:, None]).ravel()
        dst = (pairs[:, 1][None, :] * n + tiles[:, None]).ravel()
        if (win.driver[dst] != dst).any():
            sys.exit("a switch drives a wire that is not its node's driver")
        self.u = node_of[src].astype(numpy.int32)
        self.v = node_of[dst].astype(numpy.int32)
        self.edelay = numpy.tile(numpy.array([timing.pip("INT", s, d) for s, d in win.pips], dtype=numpy.float32), n)
        self.wire = (uniq // n).astype(numpy.int32)
        self.tile = (uniq % n).astype(numpy.int32)
        self.ndelay = win.delay[uniq].astype(numpy.float32)
        self.xs, self.ys = numpy.array(xs), numpy.array(ys)
        self.wires = win.wires
        self.pin_of = win.pin_of
        self.sides = win.sides

    def save(self, path):
        numpy.savez(path, u=self.u, v=self.v, edelay=self.edelay, wire=self.wire, tile=self.tile,
                    ndelay=self.ndelay, xs=self.xs, ys=self.ys,
                    meta=json.dumps({"wires": self.wires, "pin_of": self.pin_of, "sides": self.sides,
                                     "slice": self.slice}))

    @classmethod
    def load(cls, path):
        self = cls.__new__(cls)
        data = numpy.load(path)
        for name in ("u", "v", "edelay", "wire", "tile", "ndelay", "xs", "ys"):
            setattr(self, name, data[name])
        meta = json.loads(str(data["meta"]))
        self.wires, self.pin_of, self.slice = meta["wires"], meta["pin_of"], meta["slice"]
        self.sides = [tuple(s) for s in meta["sides"]]
        return self

    def describe(self):
        """Per-node arrays: stage kind, wire direction and length, x, y, and for pins and outputs the LUT and pin."""
        nx = len(self.xs)
        kind, direction, length, lut, what = [], [], [], [], []
        for name in self.wires:
            k = next((k for prefix, k in KINDS if name.startswith(prefix)), OTHER)
            match = WIRE_NAME.match(name)
            if match:
                k = WIRE
            kind.append(k)
            direction.append("NSEW".index(match.group(1)[0]) if match else -1)
            length.append(int(match.group(2)) if match else 0)
            pin = self.pin_of.get(name)
            side = 1 if re.match(r"^(LOGIC_OUTS|IMUX)_E", name) else 0
            lut.append(side * 8 + "ABCDEFGH".index(pin[0]) if pin and k in (OUT, IMUX) else -1)
            what.append(pin[1:] if pin and k in (OUT, IMUX) else "")
        w = self.wire
        self.t_kind = numpy.array(kind, dtype=numpy.int8)
        self.t_dir = numpy.array(direction, dtype=numpy.int8)
        self.t_length = numpy.array(length, dtype=numpy.int16)
        self.t_what = numpy.array(what)
        self.kind, self.dir, self.length = self.t_kind[w], self.t_dir[w], self.t_length[w]
        # The switches between wire types (a wire's BEG and END are one type).
        nw = len(self.wires)
        pairs = numpy.unique(self.wire[self.u].astype(numpy.int64) * nw + self.wire[self.v])
        self.t_u, self.t_v = (pairs // nw).astype(numpy.int32), (pairs % nw).astype(numpy.int32)
        self.x = self.xs[self.tile % nx]
        self.y = self.ys[self.tile // nx]
        slot = numpy.array(lut, dtype=numpy.int32)[w]
        clb = numpy.array([[a.startswith("CLE"), b.startswith("CLE")] for a, b in self.sides])
        on_clb = (slot >= 0) & clb[self.tile, numpy.maximum(slot, 0) // 8]
        self.lut = numpy.where(on_clb, self.tile * 16 + slot, -1)
        self.what = numpy.array(what)[w]


def by_level(lvl, keys, edges):
    """The edges, grouped by the level of their key node, as a list of index arrays in ascending level."""
    order = edges[numpy.argsort(lvl[keys[edges]], kind="stable")]
    levels = lvl[keys[order]]
    cuts = numpy.flatnonzero(numpy.diff(levels)) + 1
    return numpy.split(order, cuts)


def reach(start, f, lvl, edges, forward):
    """Nodes reachable from start along the edges (forward) or reaching it (backward)."""
    r = start.copy()
    groups = by_level(lvl, f.v if forward else f.u, edges)
    for group in (groups if forward else groups[::-1]):
        a, b = (f.u, f.v) if forward else (f.v, f.u)
        hit = group[r[a[group]]]
        r[b[hit]] = True
    return r


class Setting:
    """The allowed switches of one setting on a Fabric, and its genomes."""

    def __init__(self, f, scheme, mode, core):
        self.f, self.scheme, self.mode, self.core = f, scheme, mode, core
        flow, outputs, k, registered = MODES[mode]
        hops = SCHEMES[scheme]
        self.flow, self.k, self.registered = flow, k, registered
        north = flow == "north"
        N = len(f.kind)
        u, v = f.u, f.v

        hop_of = numpy.zeros(32, dtype=numpy.int8)
        for h, lengths in enumerate(hops, 1):
            for length in lengths:
                hop_of[length] = h
        hop = numpy.where(f.kind == WIRE, hop_of[numpy.minimum(f.length, 31)], 0)
        usable = (f.kind == WIRE) & (hop > 0)
        if north:
            usable &= f.dir != 1                    # no south
            usable &= (hop > 1) | (f.dir == 0)      # the first hop goes north
        H = max(len(hops), 1)
        post = 2 * H + 1
        lvl = numpy.full(N, -1, dtype=numpy.int16)
        lvl[f.kind == OUT] = 0
        lvl[usable] = 2 * hop[usable]
        for i, kind in enumerate((ISDQ, INODE, BOUNCE, NIMUX, IMUX)):
            lvl[f.kind == kind] = post + i

        relay = f.kind == RELAY
        serves = self.relay_hops(hop_of, outputs, north, H)
        lvl[relay] = numpy.where(serves[f.wire[relay]] > 0, 2 * serves[f.wire[relay]] - 1, -1)

        keep = (lvl[u] >= 0) & (lvl[v] >= 0) & (lvl[u] < lvl[v])
        if north:
            keep &= (f.kind[u] != OUT) | (relay[v] & (lvl[v] == 1))
            keep &= ~(relay[u] & (lvl[u] == 1)) | (usable[v] & (hop[v] == 1))

        # Sources and sinks.
        j = numpy.full(N, -1, dtype=numpy.int32)
        for name, neuron in outputs.items():
            j[(f.kind == OUT) & (f.what == name)] = neuron
        source = (j >= 0) & (f.lut >= 0)
        sink = (f.kind == IMUX) & (f.lut >= 0) & numpy.isin(f.what, [str(i) for i in range(1, k + 1)])
        self.neuron_of = numpy.where(source, 2 * f.lut + numpy.maximum(j, 0), -1)

        edges = numpy.flatnonzero(keep)
        fwd = reach(source, f, lvl, edges, True)
        bwd = reach(sink, f, lvl, edges, False)
        self.dropped = 0
        if north:
            # The row of the northmost output each node can carry must lie below the pin's row.
            top = numpy.where(source & fwd, f.y, -1)
            live = edges[fwd[u[edges]] & bwd[v[edges]]]
            for group in by_level(lvl, v, live):
                numpy.maximum.at(top, v[group], top[u[group]])
            bad = (f.kind[v[edges]] == IMUX) & (top[u[edges]] >= f.y[v[edges]])
            self.dropped = int((bad & fwd[u[edges]] & bwd[v[edges]]).sum())
            edges = edges[~bad]
            fwd = reach(source, f, lvl, edges, True)
            bwd = reach(sink, f, lvl, edges, False)
        live = edges[fwd[u[edges]] & bwd[v[edges]]]
        self.lvl, self.live = lvl, live
        self.nodes = numpy.flatnonzero(fwd & bwd)
        self.all_sources, self.all_sinks = source, sink
        self.source, self.sink = source & fwd & bwd, sink & fwd & bwd
        self.wired = {}
        if north:
            top = numpy.where(self.source, f.y, -1)
            for group in by_level(lvl, v, live):
                numpy.maximum.at(top, v[group], top[u[group]])
            if (top[self.sink] >= f.y[self.sink]).any():
                sys.exit(f"{scheme} {mode}: a pin can still pick an output of its own row or above")
        self.compact()

    def hard_wire(self, rng):
        """Give every neuron a pin of another LUT that carries it in every genome.

        A neuron is used in every genome only if some pin of another LUT can
        reach no other neuron. So each neuron, in random order, gets the free
        pin nearest in switches over nodes no other such route uses, and every
        node of the route, the pin included, keeps only its input on the route.
        A LUT takes as many such pins as it has neurons; neurons left over then
        take a second pin of a LUT, and so on. Fills self.wired: neuron ->
        nodes of its route, pin first, as block node ids.
        """
        from collections import deque
        ooff, ov = self.ooff.tolist(), self.ov.tolist()
        pin, pin_lut = self.pin.tolist(), self.pin_lut.tolist()
        noff, nnodes = self.noff.tolist(), self.nnodes.tolist()
        used = bytearray(self.M)
        taken = bytearray(len(self.pin_node))
        per_lut = numpy.zeros(self.luts, dtype=numpy.int64)
        per_lut_neurons = numpy.bincount(self.all_neurons // 2, minlength=self.luts)
        cap = per_lut_neurons.max()
        routes = {}
        order = rng.permutation(self.all_neurons).tolist()
        for extra in range(self.k):
            for n in order:
                if n in routes:
                    continue
                starts = nnodes[noff[n]:noff[n + 1]]
                came = {v: -1 for v in starts}
                todo = deque(starts)
                found = -1
                while todo and found < 0:
                    v = todo.popleft()
                    for e in range(ooff[v], ooff[v + 1]):
                        w = ov[e]
                        if w in came or used[w]:
                            continue
                        came[w] = v
                        p = pin[w]
                        if p >= 0:
                            if not taken[p] and pin_lut[p] != n >> 1 and per_lut[pin_lut[p]] < cap + extra:
                                found = w
                                break
                            continue
                        todo.append(w)
                if found < 0:
                    continue
                route, v = [], found
                while v >= 0:
                    route.append(v)
                    v = came[v]
                for v in route[:-1]:
                    used[v] = 1
                taken[pin[found]] = 1
                per_lut[pin_lut[pin[found]]] += 1
                routes[n] = route
            if len(routes) == len(self.all_neurons):
                break
        # Each node of a route keeps only its input on the route.
        drop = []
        for route in routes.values():
            for node, before in zip(route[:-1], route[1:]):
                entries = numpy.arange(self.ioff[node], self.ioff[node + 1])
                drop.append(self.iedge[entries[self.iu[entries] != before]])
        f = self.f
        edges = numpy.setdiff1d(self.live, numpy.concatenate(drop) if drop else [])
        fwd = reach(self.all_sources, f, self.lvl, edges, True)
        bwd = reach(self.all_sinks, f, self.lvl, edges, False)
        self.live = edges[fwd[f.u[edges]] & bwd[f.v[edges]]]
        self.wired = {n: self.nodes[route] for n, route in routes.items()}
        self.nodes = numpy.flatnonzero(fwd & bwd)
        self.source, self.sink = self.all_sources & fwd & bwd, self.all_sinks & fwd & bwd
        self.compact()

    def check_wired(self):
        """Confirm each hard-wired pin reaches its neuron and nothing else; returns the wired core neurons."""
        new = numpy.full(len(self.f.kind), -1, dtype=numpy.int64)
        new[self.nodes] = numpy.arange(self.M)
        neuron = self.neuron_of[self.nodes]
        for n, route in self.wired.items():
            v = new[route[0]]
            while self.ioff[v + 1] - self.ioff[v] == 1:
                v = self.iu[self.ioff[v]]
            if self.ioff[v + 1] != self.ioff[v] or neuron[v] != n:
                sys.exit(f"the hard-wired pin of neuron {n} can reach another neuron")
        return numpy.isin(self.core_neurons, list(self.wired))

    def relay_hops(self, hop_of, outputs, north, H):
        """The hop each relay wire type serves (0: none), so that relays take part as stage 2h-1.

        A relay takes LUT outputs or wire ENDs of earlier hops and drives wires
        of its hop or later. First every wire type of every hop keeps one relay
        that can drive it (from outputs for hop 1, from earlier wires after),
        so no wire goes unused; the other relays serve the hop where (inputs it
        can take) * (wires it can drive) is largest.
        """
        f = self.f
        nw = len(f.wires)
        t_hop = numpy.where(f.t_kind == WIRE, hop_of[numpy.minimum(f.t_length, 31)], 0)
        t_usable = (f.t_kind == WIRE) & (t_hop > 0)
        if north:
            t_usable &= (f.t_dir != 1) & ((t_hop > 1) | (f.t_dir == 0))
        is_relay = f.t_kind == RELAY
        is_out = (f.t_kind == OUT) & numpy.isin(f.t_what, list(outputs))
        tu, tv = f.t_u, f.t_v
        outs_in = numpy.bincount(tv[is_relay[tv] & is_out[tu]], minlength=nw)
        wire_in = [numpy.bincount(tv[is_relay[tv] & t_usable[tu] & (t_hop[tu] < h)], minlength=nw)
                   for h in range(H + 1)]
        drive = is_relay[tu] & t_usable[tv]
        isdq_out = numpy.bincount(tu[is_relay[tu] & (f.t_kind[tv] == ISDQ)], minlength=nw)

        def ins(h):
            return (outs_in if h == 1 or not north else 0) + wire_in[h]

        def outs(h):
            ok = t_hop[tv] >= h
            if north and h == 1:
                ok = t_hop[tv] == 1
            n = numpy.bincount(tu[drive & ok], minlength=nw)
            return n + (isdq_out if not north or h > 1 else 0)

        score = {h: ins(h) * outs(h) for h in range(1, H + 1)}
        serves = numpy.zeros(nw, dtype=numpy.int16)
        for h in range(1, H + 1):
            need = (outs_in if h == 1 else wire_in[h]) > 0
            for w in numpy.flatnonzero(t_usable & (t_hop == h)):
                drivers = tu[drive & (tv == w)]
                drivers = drivers[need[drivers]]
                if not len(drivers) or (serves[drivers] == h).any():
                    continue
                free = drivers[serves[drivers] == 0]
                if len(free):
                    serves[free[numpy.argmax(score[h][free])]] = h
        for r in numpy.flatnonzero(is_relay & (serves == 0)):
            best = max(range(1, H + 1), key=lambda h: score[h][r])
            if score[best][r] > 0:
                serves[r] = best
        return serves

    def compact(self):
        """Renumber the live nodes 0..M-1 and build the arrays genome.c takes."""
        f = self.f
        M = len(self.nodes)
        new = numpy.full(len(f.kind), -1, dtype=numpy.int32)
        new[self.nodes] = numpy.arange(M, dtype=numpy.int32)
        u, v = new[f.u[self.live]], new[f.v[self.live]]
        d = f.edelay[self.live]
        order = numpy.argsort(v, kind="stable")
        self.iu, self.iv, self.idelay = u[order], v[order], d[order]
        self.iedge = self.live[order]
        self.ioff = numpy.concatenate([[0], numpy.cumsum(numpy.bincount(v, minlength=M))]).astype(numpy.int32)
        order = numpy.argsort(u, kind="stable")
        self.ov = v[order]
        self.ooff = numpy.concatenate([[0], numpy.cumsum(numpy.bincount(u, minlength=M))]).astype(numpy.int32)
        self.M = M
        self.level = self.lvl[self.nodes]
        self.delay = f.ndelay[self.nodes]
        self.x, self.y = f.x[self.nodes], f.y[self.nodes]

        luts = len(f.sides) * 16
        self.luts = luts
        neuron = self.neuron_of[self.nodes]
        is_source = self.source[self.nodes]
        order = numpy.argsort(numpy.where(is_source, neuron, 2 * luts), kind="stable")
        counts = numpy.bincount(neuron[is_source], minlength=2 * luts)
        self.noff = numpy.concatenate([[0], numpy.cumsum(counts)]).astype(numpy.int32)
        self.nnodes = order[: counts.sum()].astype(numpy.int32)

        is_sink = self.sink[self.nodes]
        self.pin_node = numpy.flatnonzero(is_sink).astype(numpy.int32)
        self.pin = numpy.full(M, -1, dtype=numpy.int32)
        self.pin[self.pin_node] = numpy.arange(len(self.pin_node), dtype=numpy.int32)
        lut_of = f.lut[self.nodes]
        self.pin_lut = lut_of[self.pin_node].astype(numpy.int32)
        slot = numpy.array([int(w) - 1 for w in f.what[self.nodes][self.pin_node]], dtype=numpy.int64)
        self.lut_pins = numpy.full(luts * self.k, -1, dtype=numpy.int32)
        self.lut_pins[self.pin_lut * self.k + slot] = numpy.arange(len(self.pin_node), dtype=numpy.int32)

        # The core: every LUT of a slice whose switchbox lies in it, and every
        # neuron of those LUTs, whether the allowed switches reach them or not.
        # The search works on those that have live pins or outputs.
        core_x, core_y = self.core
        tile = numpy.arange(luts) // 16
        nx = len(f.xs)
        in_core = numpy.isin(f.xs[tile % nx], core_x) & numpy.isin(f.ys[tile // nx], core_y)
        exists = numpy.zeros(luts, dtype=bool)
        exists[f.lut[f.lut >= 0]] = True
        neurons = numpy.zeros(2 * luts, dtype=bool)
        neurons[self.neuron_of[self.all_sources]] = True
        has = (self.lut_pins.reshape(luts, self.k) >= 0).any(1) | (counts.reshape(luts, 2) > 0).any(1)
        self.core_luts = numpy.flatnonzero(in_core & exists).astype(numpy.int32)
        self.all_luts = numpy.flatnonzero(has).astype(numpy.int32)
        self.core_neurons = numpy.flatnonzero(neurons & numpy.repeat(in_core, 2)).astype(numpy.int32)
        self.all_neurons = numpy.flatnonzero(counts > 0).astype(numpy.int32)
        deg = numpy.diff(self.ioff)
        node_core = numpy.isin(self.x, core_x) & numpy.isin(self.y, core_y)
        self.muxes = numpy.flatnonzero(deg >= 2).astype(numpy.int32)
        self.core_muxes = numpy.flatnonzero((deg >= 2) & node_core).astype(numpy.int32)
        self.core_pins = numpy.flatnonzero(numpy.isin(self.pin_lut, self.core_luts)).astype(numpy.int32)

    def random_genome(self, rng):
        """Each mux picks one of its inputs at random; returns (choice, src)."""
        deg = numpy.diff(self.ioff)
        choice = numpy.full(self.M, -1, dtype=numpy.int32)
        has = deg > 0
        pick = self.ioff[:-1][has] + (rng.random(has.sum()) * deg[has]).astype(numpy.int32)
        choice[has] = self.iu[pick]
        return choice, self.carry(choice)

    def carry(self, choice):
        src = numpy.full(self.M, -1, dtype=numpy.int32)
        neuron = self.neuron_of[self.nodes]
        src[self.source[self.nodes]] = neuron[self.source[self.nodes]]
        for level in numpy.unique(self.level):
            at = numpy.flatnonzero((self.level == level) & (choice >= 0))
            src[at] = src[choice[at]]
        return src


class Kernel:
    """genome.c through ctypes."""

    P32 = ctypes.POINTER(ctypes.c_int32)

    class Net(ctypes.Structure):
        pass

    def __init__(self):
        so = os.path.join(HERE, "__pycache__", "genome.so")
        c = os.path.join(HERE, "genome.c")
        if not os.path.exists(so) or os.path.getmtime(so) < os.path.getmtime(c):
            os.makedirs(os.path.dirname(so), exist_ok=True)
            subprocess.check_call(["cc", "-O2", "-shared", "-fPIC", "-o", so, c])
        self.lib = ctypes.CDLL(so)
        P32 = self.P32
        self.Net._fields_ = [(n, ctypes.c_int32) for n in ("nodes", "luts", "neurons", "k")] + \
            [(n, P32) for n in ("ioff", "iu", "ooff", "ov", "pin", "pin_lut", "pin_node", "lut_pins",
                                "noff", "nnodes", "choice", "src", "cnt")] + [("rng", ctypes.c_uint64)]
        self.lib.optimize.restype = ctypes.c_int64
        self.lib.score.restype = ctypes.c_int64

    def net(self, s, choice, src, seed):
        cnt = numpy.zeros(2 * s.luts, dtype=numpy.int32)
        keep = [s.ioff, s.iu, s.ooff, s.ov, s.pin, s.pin_lut, s.pin_node, s.lut_pins, s.noff, s.nnodes,
                choice, src, cnt]
        net = self.Net(s.M, s.luts, 2 * s.luts, s.k, *[a.ctypes.data_as(self.P32) for a in keep], seed)
        net._keep = keep
        return net, cnt

    @staticmethod
    def ptr(a):
        return a.ctypes.data_as(Kernel.P32)


def lut_inputs(s, src):
    """Distinct signals on each core LUT's pins."""
    pins = s.lut_pins.reshape(s.luts, s.k)[s.core_luts]
    sig = numpy.where(pins >= 0, src[s.pin_node[numpy.maximum(pins, 0)]], -1).astype(numpy.int64)
    sig.sort(axis=1)
    first = numpy.ones_like(sig, dtype=bool)
    first[:, 1:] = sig[:, 1:] != sig[:, :-1]
    return (first & (sig >= 0)).sum(1)


def use(s, src, cnt):
    """Share of core neurons used, mean share of distinct inputs, share of core LUTs with all inputs distinct."""
    distinct = lut_inputs(s, src)
    return {
        "used": float((cnt[s.core_neurons] > 0).mean()),
        "inputs": float(distinct.mean() / s.k),
        "full": float((distinct == s.k).mean()),
    }


def paths(s, choice):
    """Switches and delay of each core pin's chosen path."""
    hit = s.iu == choice[s.iv]
    via = numpy.full(s.M, 0.0, dtype=numpy.float32)
    via[s.iv[hit]] = s.idelay[hit]
    depth = numpy.zeros(s.M, dtype=numpy.int32)
    delay = s.delay.copy()
    for level in numpy.unique(s.level):
        at = numpy.flatnonzero((s.level == level) & (choice >= 0))
        depth[at] = depth[choice[at]] + 1
        delay[at] = delay[choice[at]] + via[at] + s.delay[at]
    pins = s.pin_node[s.core_pins]
    return depth[pins], delay[pins]


def occupancy(s, choice):
    """Share of each stage's nodes in the core (all of them, not only the allowed ones) on some pin's path."""
    f = s.f
    on = numpy.zeros(s.M, dtype=bool)
    on[s.pin_node] = True
    for level in numpy.unique(s.level)[::-1]:
        at = numpy.flatnonzero(on & (s.level == level) & (choice >= 0))
        on[choice[at]] = True
    core_x, core_y = s.core
    core = numpy.isin(f.x, core_x) & numpy.isin(f.y, core_y)
    used = numpy.zeros(len(f.kind), dtype=bool)
    used[s.nodes[on]] = True
    share = {}
    for name, mask in (("relay", f.kind == RELAY), ("local", numpy.isin(f.kind, (ISDQ, INODE, BOUNCE))),
                       ("node_imux", f.kind == NIMUX), ("pin", f.kind == IMUX)):
        share[name] = float(used[core & mask].mean())
    for length in (1, 2, 4, 12):
        mask = (f.kind == WIRE) & (f.length == length)
        share[f"wire{length}"] = float(used[core & mask].mean())
    return share


def worst_route(s):
    """The slowest connection the allowed switches permit, to a core pin, in ns, and its switches."""
    delay = s.delay.copy()
    hops = numpy.zeros(s.M, dtype=numpy.int32)
    for level in numpy.unique(s.level)[1:]:
        e = numpy.flatnonzero(s.level[s.iv] == level)
        arrive = numpy.full(s.M, -numpy.inf, dtype=numpy.float32)
        numpy.maximum.at(arrive, s.iv[e], delay[s.iu[e]] + s.idelay[e])
        at = numpy.unique(s.iv[e])
        delay[at] = arrive[at] + s.delay[at]
        numpy.maximum.at(hops, s.iv[e], hops[s.iu[e]] + 1)
    pins = s.pin_node[s.core_pins]
    return float(delay[pins].max()), int(hops[pins].max())


def choice_sizes(s, rng, among, sample=150):
    """For a sample of the given pins: distinct neurons and LUTs they can pick from, and how far those lie."""
    f = s.f
    neuron = s.neuron_of[s.nodes]
    pins = rng.choice(among, size=min(sample, len(among)), replace=False)
    neurons, luts, far = [], [], []
    for p in pins:
        node = s.pin_node[p]
        seen = {node}
        todo = [node]
        found = set()
        while todo:
            w = todo.pop()
            if s.source[s.nodes[w]]:
                found.add(int(neuron[w]))
            for e in range(s.ioff[w], s.ioff[w + 1]):
                a = int(s.iu[e])
                if a not in seen:
                    seen.add(a)
                    todo.append(a)
        neurons.append(len(found))
        lut = {n // 2 for n in found}
        luts.append(len(lut))
        nx = len(f.xs)
        xs = f.xs[numpy.array([L // 16 for L in lut]) % nx] if lut else numpy.array([0])
        ys = f.ys[numpy.array([L // 16 for L in lut]) // nx] if lut else numpy.array([0])
        far.append(float(numpy.mean(numpy.abs(xs - s.x[node]) + numpy.abs(ys - s.y[node]))))
    return {"neurons": float(numpy.mean(neurons)), "luts": float(numpy.mean(luts)),
            "neurons_min": int(numpy.min(neurons)), "far": float(numpy.mean(far))}


def run(f, scheme, mode, core, kernel, iters, seed, wire=False):
    t0 = time.time()
    s = Setting(f, scheme, mode, core)
    if not len(s.core_pins):
        return None
    rng = numpy.random.default_rng(seed)
    free = s.core_pins
    wired = None
    if wire:
        s.hard_wire(rng)
        wired = s.check_wired()
        new = numpy.full(len(f.kind), -1, dtype=numpy.int64)
        new[s.nodes] = numpy.arange(s.M)
        is_wired = numpy.isin(s.pin_node[s.core_pins], new[[r[0] for r in s.wired.values()]])
        free = s.core_pins[~is_wired]
    deg = numpy.diff(s.ioff)[s.core_muxes].astype(numpy.float64)
    n_core = len(s.core_luts)
    result = {
        "scheme": scheme, "mode": mode, "k": s.k, "dropped": s.dropped,
        "luts": n_core, "neurons": len(s.core_neurons),
        "choice": choice_sizes(s, rng, free),
        "genome": {"muxes_per_lut": len(s.core_muxes) / n_core,
                   "config_bits_per_lut": float(deg.sum() / n_core),
                   "bits_per_lut": float(numpy.log2(deg).sum() / n_core)},
    }
    route, switches = worst_route(s)
    sl = f.slice
    result["speed"] = {"route_ns": route, "switches": switches,
                       "layer_ns": route + sl["lut6"] + (sl["clk_q"] + sl["setup"] if s.registered else 0)}

    choice, src = s.random_genome(rng)
    net, cnt = kernel.net(s, choice, src, seed * 2654435761 + 1)
    kernel.lib.score(ctypes.byref(net))
    result["random"] = use(s, src, cnt)
    if wire:
        worst = []
        for extra in range(5):
            c2, s2 = s.random_genome(rng)
            n2, cnt2 = kernel.net(s, c2, s2, seed + extra)
            kernel.lib.score(ctypes.byref(n2))
            worst.append(use(s, s2, cnt2)["used"])
        result["wired"] = {"neurons": float(wired.mean()), "pins": 1 - len(free) / len(s.core_pins),
                           "random_used_min": min(worst + [result["random"]["used"]])}

    n_trace = 20
    trace = numpy.zeros(n_trace, dtype=numpy.int64)
    total = iters * len(s.all_neurons)
    final = kernel.lib.optimize(ctypes.byref(net), ctypes.c_int64(total),
                                Kernel.ptr(s.muxes), len(s.muxes),
                                Kernel.ptr(s.all_neurons), len(s.all_neurons),
                                Kernel.ptr(s.all_luts), len(s.all_luts),
                                trace.ctypes.data_as(ctypes.POINTER(ctypes.c_int64)), n_trace)
    check = kernel.lib.score(ctypes.byref(net))
    if check != final or (s.carry(choice) != src).any():
        sys.exit(f"{scheme} {mode}: the search's bookkeeping drifted ({final} != {check})")
    result["searched"] = use(s, src, cnt)
    result["trace"] = [int(t) for t in trace] + [int(final)]

    out = numpy.zeros(10, dtype=numpy.int64)
    kernel.lib.freedom(ctypes.byref(net), Kernel.ptr(s.core_muxes), len(s.core_muxes),
                       Kernel.ptr(s.core_pins), len(s.core_pins),
                       out.ctypes.data_as(ctypes.POINTER(ctypes.c_int64)))
    result["freedom"] = {
        "alternatives_per_lut": out[0] / n_core,
        "effective_per_lut": out[3] / n_core,
        "neutral_per_lut": out[4] / n_core,
        "neutral_share": out[4] / max(out[3], 1),
        "private_neutral_per_pin": out[7] / len(s.core_pins),
        "private_signals_per_pin": out[8] / len(s.core_pins),
        "improving": int(out[6]),
        "pins_per_change": out[9] / max(out[3], 1),
    }
    result["occupancy"] = occupancy(s, choice)
    depth, delay = paths(s, choice)
    result["paths"] = {"switches": float(depth.mean()), "ns": float(delay.mean()), "ns_max": float(delay.max())}
    result["seconds"] = time.time() - t0
    return result


def table(results):
    head = ("scheme", "mode", "picks/pin", "away", "bits/LUT", "rand used", "rand in", "used", "in", "full",
            "neutral/LUT", "kept", "pins/change", "route ns", "layer ns")
    rows = [head]
    for r in results:
        rows.append((r["scheme"], r["mode"], f'{r["choice"]["neurons"]:.0f}', f'{r["choice"]["far"]:.1f}',
                     f'{r["genome"]["bits_per_lut"]:.0f}',
                     f'{r["random"]["used"]:.0%}', f'{r["random"]["inputs"]:.0%}',
                     f'{r["searched"]["used"]:.1%}', f'{r["searched"]["inputs"]:.1%}', f'{r["searched"]["full"]:.0%}',
                     f'{r["freedom"]["neutral_per_lut"]:.0f}', f'{r["freedom"]["neutral_share"]:.0%}',
                     f'{r["freedom"]["pins_per_change"]:.1f}',
                     f'{r["speed"]["route_ns"]:.2f}', f'{r["speed"]["layer_ns"]:.2f}'))
    widths = [max(len(row[i]) for row in rows) for i in range(len(head))]
    return "\n".join("  ".join(c.ljust(w) if i < 2 else c.rjust(w) for i, (c, w) in enumerate(zip(row, widths)))
                     for row in rows)


def span(text):
    a, b = map(int, text.split(":"))
    return list(range(a, b + 1))


def main():
    args = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    args.add_argument("database", help="the device's database, e.g. db/xcku3p")
    args.add_argument("--xs", default="4:19", help="core switchbox columns, first:last")
    args.add_argument("--ys", default="60:119", help="core switchbox rows, first:last (one clock region)")
    args.add_argument("--margin", default="4,16", help="switchboxes around the core, in x and y")
    args.add_argument("--scheme", action="append", help="only these schemes: " + ", ".join(SCHEMES))
    args.add_argument("--mode", action="append", help="only these modes: " + ", ".join(MODES))
    args.add_argument("--iters", type=int, default=60, help="search steps per neuron")
    args.add_argument("--seed", type=int, default=1)
    args.add_argument("--wire", action="store_true", help="hard-wire one pin per neuron, so every genome uses all")
    args.add_argument("--cache", help="keep the block's graph in this .npz")
    args.add_argument("--out", default="sweep.json")
    args = args.parse_args()

    core_x, core_y = span(args.xs), span(args.ys)
    mx, my = map(int, args.margin.split(","))
    xs = list(range(max(0, core_x[0] - mx), core_x[-1] + mx + 1))
    ys = list(range(core_y[0] - my, core_y[-1] + my + 1))
    t0 = time.time()
    if args.cache and os.path.exists(args.cache):
        f = Fabric.load(args.cache)
        if list(f.xs) != xs or list(f.ys) != ys:
            sys.exit(f"{args.cache} holds another block")
    else:
        f = Fabric(args.database, xs, ys)
        if args.cache:
            f.save(args.cache)
    f.describe()
    print(f"block X{xs[0]}..X{xs[-1]} Y{ys[0]}..Y{ys[-1]}: {len(f.kind)} nodes, {len(f.u)} switches "
          f"({time.time() - t0:.0f} s)", file=sys.stderr)

    kernel = Kernel()
    results = []
    for mode in args.mode or MODES:
        for scheme in args.scheme or SCHEMES:
            if mode not in MODES or scheme not in SCHEMES:
                sys.exit(f"unknown scheme or mode: {scheme}, {mode}")
            r = run(f, scheme, mode, (core_x, core_y), kernel, args.iters, args.seed, args.wire)
            if r is None:
                print(f"{scheme:9s} {mode:18s} no connections", file=sys.stderr)
                continue
            results.append(r)
            print(f'{scheme:9s} {mode:18s} picks {r["choice"]["neurons"]:5.0f}  used {r["random"]["used"]:.0%} -> '
                  f'{r["searched"]["used"]:.1%}  inputs {r["random"]["inputs"]:.0%} -> {r["searched"]["inputs"]:.1%}  '
                  f'neutral/LUT {r["freedom"]["neutral_per_lut"]:.0f}  route {r["speed"]["route_ns"]:.2f} ns  '
                  f'({r["seconds"]:.0f} s)', file=sys.stderr)
            if "wired" in r:
                w = r["wired"]
                print(f'{"":28s} hard-wired: {w["neurons"]:.2%} of neurons, {w["pins"]:.1%} of pins; '
                      f'worst random genome uses {w["random_used_min"]:.2%}', file=sys.stderr)
    json.dump({"core": {"xs": core_x, "ys": core_y}, "slice": f.slice, "results": results},
              open(args.out, "w"), indent=1, default=float)
    print(table(results))


if __name__ == "__main__":
    main()
