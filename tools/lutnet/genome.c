/* A LUT network's mux genome: local search for use, and the freedom it leaves.
 *
 * The routing graph holds only the switches the network may use, which form a
 * DAG, so every node has one chosen input and carries the signal of the one
 * neuron at the root of its chain. A neuron is used when a pin of another LUT
 * carries it; a LUT's inputs are used when its pins carry distinct signals. The
 * score is (used neurons) * k + (distinct inputs, summed over LUTs).
 *
 * Changing a mux's input moves its whole subtree (the nodes whose chains run
 * through it) from one neuron to another, so a move touches two neurons and
 * the LUTs of the pins in that subtree, and its score change is exact.
 *
 * Built by sweep.py and called through ctypes.
 */
#include <stdint.h>
#include <stdlib.h>

typedef struct {
    int32_t nodes, luts, neurons, k;
    const int32_t *ioff, *iu;     /* live inputs of each node (CSR) */
    const int32_t *ooff, *ov;     /* live outputs of each node (CSR) */
    const int32_t *pin;           /* pin of each node, or -1 */
    const int32_t *pin_lut;       /* LUT of each pin */
    const int32_t *pin_node;      /* node of each pin */
    const int32_t *lut_pins;      /* k pins per LUT, -1 where there is none */
    const int32_t *noff, *nnodes; /* source nodes of each neuron (CSR); neuron = 2 * LUT + j */
    int32_t *choice;              /* chosen input node, -1 for sources */
    int32_t *src;                 /* neuron each node carries */
    int32_t *cnt;                 /* pins of other LUTs that carry each neuron */
    uint64_t rng;
} Net;

typedef struct {
    Net *g;
    int32_t *stack, *tree, *mark, *lutmark;
    int32_t stamp;
} Work;

static uint64_t rnd(Net *g) {
    g->rng ^= g->rng >> 12;
    g->rng ^= g->rng << 25;
    g->rng ^= g->rng >> 27;
    return g->rng * 2685821657736338717ULL;
}

static int below(Net *g, int n) { return (int)(rnd(g) % (uint64_t)n); }

/* Distinct signals on a LUT's pins; with hyp, the nodes marked in the current
 * subtree carry s_new instead. */
static int distinct(Work *w, int L, int hyp, int s_new) {
    Net *g = w->g;
    int seen[8], n = 0;
    for (int i = 0; i < g->k; i++) {
        int p = g->lut_pins[L * g->k + i];
        if (p < 0) continue;
        int v = g->pin_node[p];
        int s = (hyp && w->mark[v] == w->stamp) ? s_new : g->src[v];
        if (s < 0) continue;
        int j = 0;
        while (j < n && seen[j] != s) j++;
        if (j == n) seen[n++] = s;
    }
    return n;
}

/* Collect the subtree of m into tree and mark it; returns its size. */
static int subtree(Work *w, int m) {
    Net *g = w->g;
    int n = 0, sp = 0;
    w->stamp++;
    w->stack[sp++] = m;
    while (sp) {
        int v = w->stack[--sp];
        w->tree[n++] = v;
        w->mark[v] = w->stamp;
        for (int e = g->ooff[v]; e < g->ooff[v + 1]; e++)
            if (g->choice[g->ov[e]] == v) w->stack[sp++] = g->ov[e];
    }
    return n;
}

static void recount(Work *w, int n, int s_from, int s_to) {
    Net *g = w->g;
    for (int i = 0; i < n; i++) {
        int p = g->pin[w->tree[i]];
        if (p < 0) continue;
        int L = g->pin_lut[p];
        if ((s_from >> 1) != L) g->cnt[s_from]--;
        if ((s_to >> 1) != L) g->cnt[s_to]++;
    }
}

/* Score change of switching mux m to input u. Commits the switch when the
 * change is at least accept, and sets *kept. *pins gets the number of pins
 * whose signal changes. */
static int64_t move(Work *w, int m, int u, int64_t accept, int *pins, int *kept) {
    Net *g = w->g;
    int s_old = g->src[m], s_new = g->src[u];
    *pins = 0;
    *kept = 0;
    if (s_old == s_new) {
        if (0 >= accept) {
            g->choice[m] = u;
            *kept = 1;
        }
        return 0;
    }
    int n = subtree(w, m);
    int64_t d = 0;
    for (int i = 0; i < n; i++) {
        int p = g->pin[w->tree[i]];
        if (p < 0) continue;
        (*pins)++;
        int L = g->pin_lut[p];
        if (w->lutmark[L] != w->stamp) {
            w->lutmark[L] = w->stamp;
            d += distinct(w, L, 1, s_new) - distinct(w, L, 0, 0);
        }
    }
    int a0 = (g->cnt[s_old] > 0) + (g->cnt[s_new] > 0);
    recount(w, n, s_old, s_new);
    int a1 = (g->cnt[s_old] > 0) + (g->cnt[s_new] > 0);
    d += (int64_t)(a1 - a0) * g->k;
    if (d >= accept) {
        g->choice[m] = u;
        for (int i = 0; i < n; i++) g->src[w->tree[i]] = s_new;
        *kept = 1;
    } else {
        recount(w, n, s_new, s_old);
    }
    return d;
}

static void start(Work *w, Net *g) {
    w->g = g;
    w->stack = malloc(sizeof(int32_t) * g->nodes);
    w->tree = malloc(sizeof(int32_t) * g->nodes);
    w->mark = calloc(g->nodes, sizeof(int32_t));
    w->lutmark = calloc(g->luts, sizeof(int32_t));
    w->stamp = 0;
    for (int s = 0; s < g->neurons; s++) g->cnt[s] = 0;
    for (int L = 0; L < g->luts; L++)
        for (int i = 0; i < g->k; i++) {
            int p = g->lut_pins[L * g->k + i];
            if (p < 0) continue;
            int s = g->src[g->pin_node[p]];
            if (s >= 0 && (s >> 1) != L) g->cnt[s]++;
        }
}

static void stop(Work *w) {
    free(w->stack);
    free(w->tree);
    free(w->mark);
    free(w->lutmark);
}

static int64_t total(Work *w) {
    Net *g = w->g;
    int64_t f = 0;
    for (int s = 0; s < g->neurons; s++)
        if (g->noff[s + 1] > g->noff[s] && g->cnt[s] > 0) f += g->k;
    for (int L = 0; L < g->luts; L++) f += distinct(w, L, 0, 0);
    return f;
}

/* The score of the current genome; also fills cnt. */
int64_t score(Net *g) {
    Work w;
    start(&w, g);
    int64_t f = total(&w);
    stop(&w);
    return f;
}

/* Local search. Each step tries one move and keeps it if the score does not
 * drop: bring an unused neuron's signal one mux further (45%), change a mux on
 * the path of a pin that repeats another pin of its LUT (45%), or change a
 * random mux (10%). trace gets the score after each of n_trace equal parts.
 * Returns the final score. */
int64_t optimize(Net *g, int64_t iters, const int32_t *muxes, int32_t n_muxes,
                 const int32_t *neurons, int32_t n_neurons, const int32_t *luts, int32_t n_luts,
                 int64_t *trace, int32_t n_trace) {
    Work w;
    start(&w, g);
    int64_t f = total(&w);
    int32_t *carriers = malloc(sizeof(int32_t) * 4096);
    int pins, kept;
    int64_t step = n_trace ? iters / n_trace : 0;
    for (int64_t it = 0; it < iters; it++) {
        if (step && it % step == 0 && it / step < n_trace) trace[it / step] = f;
        int r = below(g, 100);
        int m = -1, u = -1;
        if (r < 45) {
            int s = neurons[below(g, n_neurons)];
            if (g->cnt[s] > 0) continue;
            int n = 0, sp = 0;
            for (int i = g->noff[s]; i < g->noff[s + 1]; i++) w.stack[sp++] = g->nnodes[i];
            while (sp && n < 4096) {
                int v = w.stack[--sp];
                carriers[n++] = v;
                for (int e = g->ooff[v]; e < g->ooff[v + 1]; e++)
                    if (g->choice[g->ov[e]] == v) w.stack[sp++] = g->ov[e];
            }
            if (!n) continue;
            u = carriers[below(g, n)];
            int deg = g->ooff[u + 1] - g->ooff[u];
            if (!deg) continue;
            m = g->ov[g->ooff[u] + below(g, deg)];
        } else if (r < 90) {
            int L = luts[below(g, n_luts)];
            int dup[8], nd = 0;
            for (int i = 0; i < g->k; i++) {
                int p = g->lut_pins[L * g->k + i];
                if (p < 0) continue;
                int s = g->src[g->pin_node[p]];
                for (int j = 0; j < i; j++) {
                    int q = g->lut_pins[L * g->k + j];
                    if (q >= 0 && g->src[g->pin_node[q]] == s) {
                        dup[nd++] = p;
                        break;
                    }
                }
            }
            if (!nd) continue;
            m = g->pin_node[dup[below(g, nd)]];
            for (int depth = below(g, 4); depth > 0; depth--) {
                int c = g->choice[m];
                if (c < 0 || g->ioff[c + 1] - g->ioff[c] < 1 || g->choice[c] < 0) break;
                m = c;
            }
            int deg = g->ioff[m + 1] - g->ioff[m];
            if (deg < 2) continue;
            u = g->iu[g->ioff[m] + below(g, deg)];
        } else {
            m = muxes[below(g, n_muxes)];
            int deg = g->ioff[m + 1] - g->ioff[m];
            u = g->iu[g->ioff[m] + below(g, deg)];
        }
        if (m < 0 || u == g->choice[m]) continue;
        int64_t d = move(&w, m, u, 0, &pins, &kept);
        if (kept) f += d;
    }
    free(carriers);
    stop(&w);
    return f;
}

/* What single-mux changes the current genome allows, over the given muxes and
 * pins. out: [0] alternatives (inputs not chosen), [1] silent (same signal),
 * [2] idle (no pin changes), [3] effective (some pin changes), [4] effective
 * and the score holds, [5] of those, change exactly one pin, [6] effective and
 * the score rises; over pins: [7] inputs of the pin's own mux that change its
 * signal and hold the score, [8] distinct signals among them; [9] pins changed,
 * summed over the effective changes. */
void freedom(Net *g, const int32_t *muxes, int32_t n_muxes, const int32_t *pins_, int32_t n_pins,
             int64_t *out) {
    Work w;
    start(&w, g);
    int pins, kept;
    for (int i = 0; i < 10; i++) out[i] = 0;
    for (int i = 0; i < n_muxes; i++) {
        int m = muxes[i];
        for (int e = g->ioff[m]; e < g->ioff[m + 1]; e++) {
            int u = g->iu[e];
            if (u == g->choice[m]) continue;
            out[0]++;
            if (g->src[u] == g->src[m]) {
                out[1]++;
                continue;
            }
            int64_t d = move(&w, m, u, INT64_MAX, &pins, &kept);
            if (!pins) {
                out[2]++;
                continue;
            }
            out[3]++;
            out[9] += pins;
            if (d >= 0) {
                out[4]++;
                if (pins == 1) out[5]++;
            }
            if (d > 0) out[6]++;
        }
    }
    for (int i = 0; i < n_pins; i++) {
        int m = g->pin_node[pins_[i]];
        int seen[64], n = 0;
        for (int e = g->ioff[m]; e < g->ioff[m + 1]; e++) {
            int u = g->iu[e];
            if (u == g->choice[m] || g->src[u] == g->src[m]) continue;
            int64_t d = move(&w, m, u, INT64_MAX, &pins, &kept);
            if (d < 0) continue;
            out[7]++;
            int j = 0;
            while (j < n && seen[j] != g->src[u]) j++;
            if (j == n && n < 64) seen[n++] = g->src[u];
        }
        out[8] += n;
    }
    stop(&w);
}
