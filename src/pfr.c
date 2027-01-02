/* pfr - PathFinder negotiated-congestion grid router for printed circuit boards
 *
 * Part of KouRoute.  SPDX-License-Identifier: MIT
 *
 * The program knows nothing about KiCad.  It reads a routing problem that has been
 * rasterised onto a grid (written by kouroute/export_grid.py), connects every net with
 * A* search, and lets nets negotiate for contested cells: overlaps are allowed at first,
 * and every iteration makes contested cells more expensive until nobody overlaps.
 *
 * Build:  cc -O2 -o pfr src/pfr.c -lm          (C99, no other dependency)
 * Usage:  pfr PROBLEM_DIR ROUTES_OUT [--iters N] [--time SEC] [--pf X] [--pf-mul X]
 *             [--pf-max X] [--history X] [--via-cost X] [--max-expand N]
 *             [--greedy] [--reroute-all] [--spread-history] [--conflicts FILE]
 *
 * Files in PROBLEM_DIR (little-endian, row-major, one NY*NX plane per routing layer):
 *   nets.txt    text; see read_problem()
 *   padnet.bin  int16 [NL][NY][NX]  who may put a track centre here: 0 anybody, >0 only that net, -1 nobody
 *   vpad.bin    int16 [NL][NY][NX]  the same for a via centre
 *   vblock.bin  uint8 [NY][NX]      1 = no via centre here for any net
 *   planes.bin  uint8 [NY][NX]      bit p-1 = a via here reaches plane number p
 *   cost.bin    float32 [NL][NY][NX]  extra cost of a step onto this cell, on top of the layer cost (this file may be missing)
 *
 * A state is layer*NN + cell, with cell = row*NX + column.
 *
 * A differential pair is one net here: a search for the line in the middle, with both tracks checked at every step.
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define MAXL 32

/* ---------- problem ---------- */
static int L, NX, NY, NN, NNETS;
static double G, MG, RQT, RQV;      /* cell size, margin, reach of a default track / via (radius + half clearance) */
static double VIA_SPACING;          /* minimum centre distance between two vias of one net */
static double LBASE[MAXL];          /* cost of one step on each layer */
static short *padnet, *vpad;
static unsigned char *vblock, *planes;

/* ---------- negotiation state ---------- */
static unsigned short *tocc, *vocc; /* how many nets claim a cell, as seen by a track centre / a via centre */
static float *hist;                 /* history cost: grows every time a cell is contested */
static int *markT, *markV, tokT, tokV;
static double pf = 0.5, pf_mul = 1.5, pf_max = 2000, hf = 0.3, VIAC = 10.0;
static long max_expand = 6000000;
static double NECK = 0;             /* how far from a pad a track may be a neck */
static int greedy = 0;
/* Experimental KouESC profile: weighted A*, additive congestion and local history. */
static int spread_history = 0;
static long long expanded = 0;

typedef struct { int n, necked, dead, lost; int *c; } Term;   /* a terminal: cells of copper that are already joined */
typedef struct Pair Pair;
typedef struct {
  int id, plane, nt, conflict, failed;
  Pair *pair;                                       /* a differential pair, or NULL */
  double rho_t, rho_v, rho_n, hpwl;                 /* reach of this net's track / via / neck */
  unsigned char *neck;                              /* one bit per cell: too narrow for the track, but a neck fits */
  Term *t;
  int *path, np, pcap;                              /* states used by tracks */
  int *vias, nv, vcap;                              /* cells used by vias */
  int *seg, ns, scap;                               /* output polylines, separated by -1 */
} Net;
typedef struct { int n; int *dy, *dx; } Disk;
typedef struct { Disk tt, tv, vt, vv, et, ev, nt, nv, en; } NetDisks;  /* stamps (track/via/neck -> tocc/vocc) and extra-width checks */
static Net *nets;
static NetDisks *nd;

static void die(const char *msg) { fprintf(stderr, "pfr: %s\n", msg); exit(1); }
static void *xcalloc(size_t n, size_t s) { void *p = calloc(n ? n : 1, s); if (!p) die("out of memory"); return p; }
static void push(int **a, int *n, int *cap, int v) {
  if (*n >= *cap) {
    *cap = *cap ? *cap * 2 : 256;
    *a = realloc(*a, sizeof(int) * (size_t)*cap);
    if (!*a) die("out of memory");
  }
  (*a)[(*n)++] = v;
}

static Disk mkdisk(double r) {
  Disk d; int R = (int)ceil(r / G), w = 2 * R + 1;
  d.n = 0; d.dy = xcalloc((size_t)w * w, sizeof(int)); d.dx = xcalloc((size_t)w * w, sizeof(int));
  for (int y = -R; y <= R; y++)
    for (int x = -R; x <= R; x++)
      if (sqrt(x * x + y * y) * G <= r + 1e-9) { d.dy[d.n] = y; d.dx[d.n] = x; d.n++; }
  return d;
}

/* ---------- occupancy ---------- */
static void stamp_disk(unsigned short *grid, int *mark, int tok, int l, int cell, const Disk *d, int delta) {
  int j = cell / NX, i = cell % NX;
  unsigned short *g = grid + (size_t)l * NN; int *m = mark + (size_t)l * NN;
  for (int k = 0; k < d->n; k++) {
    int jj = j + d->dy[k], ii = i + d->dx[k];
    if (jj < 0 || jj >= NY || ii < 0 || ii >= NX) continue;
    int q = jj * NX + ii;
    if (m[q] == tok) continue;                      /* each net counts once per cell */
    m[q] = tok; g[q] = (unsigned short)(g[q] + delta);
  }
}
static inline int is_neck(const Net *n, int s) { return n->neck && n->neck[s >> 3] >> (s & 7) & 1; }
static void stamp_net(Net *n, int delta) {
  NetDisks *D = &nd[n - nets]; tokT++; tokV++;
  for (int k = 0; k < n->np; k++) {
    int l = n->path[k] / NN, cell = n->path[k] % NN, nk = is_neck(n, n->path[k]);
    stamp_disk(tocc, markT, tokT, l, cell, nk ? &D->nt : &D->tt, delta);
    stamp_disk(vocc, markV, tokV, l, cell, nk ? &D->nv : &D->tv, delta);
  }
  for (int k = 0; k < n->nv; k++)
    for (int l = 0; l < L; l++) {
      stamp_disk(tocc, markT, tokT, l, n->vias[k], &D->vt, delta);
      stamp_disk(vocc, markV, tokV, l, n->vias[k], &D->vv, delta);
    }
}
static inline int tblocked(int id, int l, int cell) {
  short p = padnet[(size_t)l * NN + cell]; return p != 0 && p != id;
}
/* number of nets in the way of a track centre of net n (including n itself if it is stamped) */
static inline int track_occ(const Net *n, int l, int cell, int *blk) {
  const NetDisks *D = &nd[n - nets]; const Disk *e = is_neck(n, l * NN + cell) ? &D->en : &D->et;
  if (e->n <= 1) { *blk = tblocked(n->id, l, cell); return tocc[(size_t)l * NN + cell]; }
  int j = cell / NX, i = cell % NX, mx = 0;
  for (int k = 0; k < e->n; k++) {                  /* wider than the default track: look around */
    int jj = j + e->dy[k], ii = i + e->dx[k];
    if (jj < 0 || jj >= NY || ii < 0 || ii >= NX) { *blk = 1; return 0; }
    int q = jj * NX + ii;
    if (tblocked(n->id, l, q)) { *blk = 1; return 0; }
    int o = tocc[(size_t)l * NN + q]; if (o > mx) mx = o;
  }
  *blk = 0; return mx;
}
static inline int via_occ(const Net *n, int cell, int *blk) {
  const NetDisks *D = &nd[n - nets];
  if (vblock[cell]) { *blk = 1; return 0; }
  int j = cell / NX, i = cell % NX, sum = 0;
  for (int l = 0; l < L; l++) {
    int mx = 0;
    for (int k = 0; k < D->ev.n; k++) {
      int jj = j + D->ev.dy[k], ii = i + D->ev.dx[k];
      if (jj < 0 || jj >= NY || ii < 0 || ii >= NX) { *blk = 1; return 0; }
      int q = jj * NX + ii; short p = vpad[(size_t)l * NN + q];
      if (p != 0 && p != n->id) { *blk = 1; return 0; }
      int o = vocc[(size_t)l * NN + q]; if (o > mx) mx = o;
    }
    sum += mx;
  }
  *blk = 0; return sum;
}
static inline float hist_avg(int cell) {
  float h = 0; for (int l = 0; l < L; l++) h += hist[(size_t)l * NN + cell]; return h / L;
}

/* ---------- A* ---------- */
typedef struct { float f; int s; } HeapItem;
static HeapItem *heap; static int hn, hcap;
typedef struct { float g; int par, seen, closed; } State;    /* side by side: the search jumps around in memory */
static State *st; static int *tgt, tokS, tokTg;
static int bj1, bj2, bi1, bi2;                      /* bounding box of the target */
static int *ovmark, *ovexact, tokOV; static Disk ovdisk;  /* spacing between vias of one net */

static void hpush(float f, int s) {
  if (hn >= hcap) {
    hcap = hcap ? hcap * 2 : 1 << 20;
    heap = realloc(heap, sizeof(HeapItem) * (size_t)hcap);
    if (!heap) die("out of memory");
  }
  int k = hn++;
  while (k > 0) { int p = (k - 1) / 2; if (heap[p].f <= f) break; heap[k] = heap[p]; k = p; }
  heap[k].f = f; heap[k].s = s;
}
static HeapItem hpop(void) {
  HeapItem top = heap[0], x = heap[--hn]; int k = 0;
  while (1) {
    int c = 2 * k + 1; if (c >= hn) break;
    if (c + 1 < hn && heap[c + 1].f < heap[c].f) c++;
    if (heap[c].f >= x.f) break;
    heap[k] = heap[c]; k = c;
  }
  if (hn > 0) heap[k] = x;
  return top;
}
/* 8-direction distance to the target box; a lower bound only with default weighting and layer costs >= 1 */
static inline float heur(int cell) {
  int j = cell / NX, i = cell % NX;
  int dy = j < bj1 ? bj1 - j : (j > bj2 ? j - bj2 : 0);
  int dx = i < bi1 ? bi1 - i : (i > bi2 ? i - bi2 : 0);
  int mn = dy < dx ? dy : dx, mx = dy < dx ? dx : dy;
  if (spread_history) return (float)(1.6 * (mx - mn + 1.4142 * mn));
  return (float)(mx - mn + 1.4142 * mn);
}
static void ov_add(int cell) {
  int j = cell / NX, i = cell % NX; ovexact[cell] = tokOV;
  for (int k = 0; k < ovdisk.n; k++) {
    int jj = j + ovdisk.dy[k], ii = i + ovdisk.dx[k];
    if (jj < 0 || jj >= NY || ii < 0 || ii >= NX) continue;
    ovmark[jj * NX + ii] = tokOV;
  }
}
static inline void relax(int ns, float ng, float h, int from) {
  if (st[ns].seen != tokS || ng < st[ns].g) { st[ns].seen = tokS; st[ns].g = ng; st[ns].par = from; hpush(ng + h, ns); }
}
/* Search from the source states to the cells marked in tgt[].  For a plane net the goal is instead
 * "a via anywhere"; that goal is the extra state L*NN + cell. */
static int astar(const Net *n, const int *src, int nsrc, int *found) {
  static const int DJ[8] = {0, 1, 0, -1, 1, 1, -1, -1}, DI[8] = {1, 0, -1, 0, 1, -1, 1, -1};
  static const float DC[8] = {1, 1, 1, 1, 1.41421f, 1.41421f, 1.41421f, 1.41421f};
  long cnt = 0;
  tokS++; hn = 0;
  for (int k = 0; k < nsrc; k++) {
    int s = src[k]; if (st[s].seen == tokS && st[s].g == 0) continue;
    st[s].seen = tokS; st[s].g = 0; st[s].par = -1; hpush(heur(s % NN), s);
  }
  while (hn > 0) {
    int s = hpop().s; if (st[s].closed == tokS) continue;
    st[s].closed = tokS; expanded++;
    if (++cnt > max_expand) return 0;
    if (s >= L * NN || (!n->plane && tgt[s] == tokTg)) { *found = s; return 1; }
    int l = s / NN, cell = s % NN, j = cell / NX, i = cell % NX, blk; float g = st[s].g;
    for (int d = 0; d < 8; d++) {
      int jj = j + DJ[d], ii = i + DI[d];
      if (jj < 0 || jj >= NY || ii < 0 || ii >= NX) continue;
      int q = jj * NX + ii, ns = l * NN + q; if (st[ns].closed == tokS) continue;
      if (d >= 4 && (tblocked(n->id, l, j * NX + ii) || tblocked(n->id, l, jj * NX + i))) continue;
      int o = track_occ(n, l, q, &blk); if (blk || (greedy && o > 0)) continue;
      float c = spread_history ? DC[d] * (LBASE[l] + hist[ns] + pf * o)
                               : DC[d] * (LBASE[l] + hist[ns]) * (1.0f + pf * o);
      relax(ns, g + c, heur(q), s);
    }
    int o = via_occ(n, cell, &blk);
    if (blk || (greedy && o > 0) || (ovmark[cell] == tokOV && ovexact[cell] != tokOV)) continue;
    float c = spread_history ? VIAC + hist_avg(cell) * 3 + pf * 6.f * o
                             : (VIAC + hist_avg(cell)) * (1.0f + pf * o);
    if (n->plane) {
      int ns = L * NN + cell;
      if ((planes[cell] >> (n->plane - 1) & 1) && st[ns].closed != tokS) relax(ns, g + c, 0, s);
      continue;
    }
    for (int nl = 0; nl < L; nl++) {
      int ns = nl * NN + cell; if (nl == l || st[ns].closed == tokS) continue;
      int o2 = track_occ(n, nl, cell, &blk); if (blk || (greedy && o2 > 0)) continue;
      relax(ns, g + c, heur(cell), s);
    }
  }
  return 0;
}

/* ---------- one net ---------- */
static int *tree, ntree, treecap, *tmark, tokTree;
static void tree_add(int s) { if (tmark[s] == tokTree) return; tmark[s] = tokTree; push(&tree, &ntree, &treecap, s); }

/* A pin can be too narrow for the track of its net: then no way leads out of it, whatever the other nets do.
 * Around such a terminal, cells where only a track of the smallest width fits become necks.  -> 1 if there are new ones */
static int allow_neck(Net *n, Term *T) {
  const Disk *e = &nd[n - nets].et; int R = (int)(NECK / G), any = 0, blk;
  if (NECK <= 0 || e->n <= 1 || T->necked) return 0;
  T->necked = 1;
  if (!n->neck) n->neck = xcalloc((size_t)L * NN / 8 + 1, 1);
  char *near = xcalloc((size_t)L * NN, 1);
  for (int k = 0; k < T->n; k++) {
    int l = T->c[k] / NN, q = T->c[k] % NN, j = q / NX, i = q % NX, inner = 1;
    for (int d = 0; d < 4 && inner; d++) {          /* the rim of the pad is enough */
      int jj = j + (d == 0) - (d == 1), ii = i + (d == 2) - (d == 3);
      inner = jj >= 0 && jj < NY && ii >= 0 && ii < NX && near[(size_t)l * NN + jj * NX + ii] == 2;
    }
    near[T->c[k]] = 2;
    if (inner) continue;
    for (int y = -R; y <= R; y++)
      for (int x = -R; x <= R; x++) {
        int jj = j + y, ii = i + x; if (x * x + y * y > R * R || jj < 0 || jj >= NY || ii < 0 || ii >= NX) continue;
        int s = l * NN + jj * NX + ii; if (!near[s]) near[s] = 1;
      }
  }
  for (int s = 0; s < L * NN; s++) {
    if (!near[s] || is_neck(n, s)) continue;
    track_occ(n, s / NN, s % NN, &blk); if (!blk) continue;
    n->neck[s >> 3] |= (unsigned char)(1 << (s & 7));
    track_occ(n, s / NN, s % NN, &blk);             /* now with the reach of a neck */
    if (blk) n->neck[s >> 3] &= (unsigned char)~(1 << (s & 7)); else any = 1;
  }
  free(near); return any;
}
/* Obstacles never move, so a search that ran out of cells will run out of them every time.  -> what astar says */
static int search(Net *n, const int *src, int nsrc, Term *T, int *found) {
  if (T->dead) return 0;
  long long before = expanded;
  if (astar(n, src, nsrc, found)) return 1;
  if (expanded - before > max_expand) return 0;
  int any = allow_neck(n, T);
  if (any && astar(n, src, nsrc, found)) return 1;
  any = 0;
  if (!n->plane) for (int t = 0; t < n->nt; t++) any |= allow_neck(n, &n->t[t]);
  if (any && astar(n, src, nsrc, found)) return 1;
  if (!greedy) T->dead = 1;
  return 0;
}

static int route_plane_net(Net *n) {                /* every terminal gets its own short track and via */
  bj1 = 0; bj2 = NY - 1; bi1 = 0; bi2 = NX - 1;
  for (int t = 0; t < n->nt; t++) {
    int found; tokTg++;
    if (!search(n, n->t[t].c, n->t[t].n, &n->t[t], &found)) { n->failed++; n->t[t].lost = 1; continue; }
    push(&n->vias, &n->nv, &n->vcap, found - L * NN); ov_add(found - L * NN);
    for (int s = st[found].par; s != -1; s = st[s].par) { push(&n->path, &n->np, &n->pcap, s); push(&n->seg, &n->ns, &n->scap, s); }
    push(&n->seg, &n->ns, &n->scap, -1);
  }
  return n->failed;
}
static int route_pair(Net *n);
static int route_net(Net *n) {                      /* grow a tree: join the nearest open terminal each time */
  n->np = n->nv = n->ns = n->failed = 0; tokTree++; ntree = 0; tokOV++;
  if (n->pair) return route_pair(n);
  for (int t = 0; t < n->nt; t++) n->t[t].lost = 0;
  if (n->plane) return route_plane_net(n);
  char *done = xcalloc((size_t)n->nt, 1);
  for (int k = 0; k < n->t[0].n; k++) tree_add(n->t[0].c[k]);
  done[0] = 1;
  for (int step = 1; step < n->nt; step++) {
    int best = -1; double bd = 1e18;
    for (int t = 0; t < n->nt; t++) {
      if (done[t]) continue;
      int c = n->t[t].c[0] % NN, cj = c / NX, ci = c % NX;
      for (int k = 0; k < ntree; k += (ntree > 400 ? ntree / 400 : 1)) {
        int q = tree[k] % NN; double dd = hypot(q / NX - cj, q % NX - ci);
        if (dd < bd) { bd = dd; best = t; }
      }
    }
    Term *T = &n->t[best]; int found;
    tokTg++; bj1 = bi1 = 1 << 30; bj2 = bi2 = -1; done[best] = 1;
    for (int k = 0; k < T->n; k++) {
      int s = T->c[k], q = s % NN, j = q / NX, i = q % NX; tgt[s] = tokTg;
      if (j < bj1) bj1 = j;
      if (j > bj2) bj2 = j;
      if (i < bi1) bi1 = i;
      if (i > bi2) bi2 = i;
    }
    if (!search(n, tree, ntree, T, &found)) { n->failed++; T->lost = n->t[0].lost = 1; }
    else {
      int prev = -1;
      for (int s = found; s != -1; prev = s, s = st[s].par) {
        tree_add(s); push(&n->path, &n->np, &n->pcap, s);
        if (prev != -1 && prev / NN != s / NN) { push(&n->vias, &n->nv, &n->vcap, s % NN); ov_add(s % NN); }
        push(&n->seg, &n->ns, &n->scap, s);
      }
      push(&n->seg, &n->ns, &n->scap, -1);
    }
    for (int k = 0; k < T->n; k++) tree_add(T->c[k]);
  }
  free(done); return n->failed;
}

/* ---------- differential pairs ---------- */
/* Lengths and places are in cells here; the middle of a cell has whole numbers.  The line in the middle of the pair runs
 * on a coarser lattice, so that the inner track still has room between two bends of 45 degrees. */
typedef struct { double x[2], y[2]; int layers[2]; } Port;      /* a pad of each net, side by side */
typedef struct { int n; Port *p; } Part;                        /* the ports of one part: any of them will do */
typedef struct { float cost; int state, port; signed char shape[2]; } Lead;  /* from the pads to where the pair starts; shape -1: left open */
struct Pair {
  int ids[2], layers, nparts, nedges, step, open; double s, sv, ox, oy;  /* distance of the two tracks, of the two vias; corner of the lattice */
  Part *part; int *edge; Disk apart;
  double *out; int no, ocap;                        /* kind, layer, number of points, x, y, ... */
};
#define TURN 2.0f                                   /* cells: cost of a bend, and of leaving an end to the other search (mm) */
#define OPEN_END 7.0
#define PAIR_VIA 3.0
#define OPEN_ROOM 1.5                               /* an open end stays this far from the pads: tracks have to cross there */
static const int PX[8] = {1, 1, 0, -1, -1, -1, 0, 1}, PY[8] = {0, 1, 1, 1, 0, -1, -1, -1};
static State *ps; static int *glead, *gmark, tokP, tokG, LX, LY, *own[2], tokOwn; static long pcap;
static Lead *leads[2]; static int nlead[2], lcap[2];

static double unit(int d) { return d & 1 ? 0.70710678118654752 : 1.0; }
/* from the middle line to track k, for a pair heading to d; side 0: the first net is at +90 degrees */
static void offset(int d, int side, int k, double r, double *x, double *y) {
  double f = (k == side ? r : -r) * unit(d); *x = -PY[d] * f; *y = PX[d] * f;
}
static int spot(Net *n, int k, int l, double x, double y, int *occ, float *h) {   /* may track k have its middle here? */
  int i1 = (int)floor(x + 1e-6), i2 = (int)ceil(x - 1e-6), j1 = (int)floor(y + 1e-6), j2 = (int)ceil(y - 1e-6), ok = 1, blk;
  if (i1 < 0 || j1 < 0 || i2 >= NX || j2 >= NY) return 0;
  n->id = n->pair->ids[k];
  for (int j = j1; j <= j2 && ok; j++)
    for (int i = i1; i <= i2 && ok; i++) {
      int q = j * NX + i, o = track_occ(n, l, q, &blk);
      if (blk || own[1 - k][(size_t)l * NN + q] == tokOwn) ok = 0;
      if (o > *occ) *occ = o;
    }
  n->id = n->pair->ids[0]; *h += hist[(size_t)l * NN + j1 * NX + i1];
  return ok;
}
static int line(Net *n, int k, int l, double x1, double y1, double x2, double y2, int *occ, float *h) {
  int m = (int)ceil(hypot(x2 - x1, y2 - y1)); float sum = 0; if (m < 1) m = 1;
  for (int t = 0; t <= m; t++) if (!spot(n, k, l, x1 + (x2 - x1) * t / m, y1 + (y2 - y1) * t / m, occ, &sum)) return 0;
  *h += sum / (float)(m + 1); return 1;
}
static double pt_seg(const double *p, const double *a, const double *b) {
  double dx = b[0] - a[0], dy = b[1] - a[1], ll = dx * dx + dy * dy, t = ll > 0 ? ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ll : 0;
  t = t < 0 ? 0 : t > 1 ? 1 : t; return hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy);
}
static double turn_of(const double *a, const double *b, const double *c) { return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]); }
static double seg_seg(const double *a, const double *b, const double *c, const double *d) {
  if (turn_of(a, b, c) * turn_of(a, b, d) < 0 && turn_of(c, d, a) * turn_of(c, d, b) < 0) return 0;
  return fmin(fmin(pt_seg(a, c, d), pt_seg(b, c, d)), fmin(pt_seg(c, a, b), pt_seg(d, a, b)));
}
/* from a pad to the start of track k: one piece along an axis and one diagonal, in either order.  q: 3 points */
static void bend(const Port *p, int k, double x, double y, int shape, double q[3][2]) {
  double dx = x - p->x[k], dy = y - p->y[k], m = fmin(fabs(dx), fabs(dy)), ex = copysign(m, dx), ey = copysign(m, dy);
  q[0][0] = p->x[k]; q[0][1] = p->y[k]; q[2][0] = x; q[2][1] = y;
  q[1][0] = shape ? x - ex : p->x[k] + ex; q[1][1] = shape ? y - ey : p->y[k] + ey;
}
static int node(int l, int b, int a, int d, int side) { return (((l * LY + b) * LX + a) * 8 + d) * 2 + side; }

/* All ways to leave the pads of a part as a pair.  With back set, they are ways to arrive there. */
static void find_leads(Net *n, int which, const Part *T, int back) {
  Pair *P = n->pair; double h = P->step; nlead[which] = 0; if (back) tokG++;
  for (int c = 0; c < T->n; c++) {
    const Port *p = &T->p[c];
    double D = hypot(p->x[0] - p->x[1], p->y[0] - p->y[1]), mx = (p->x[0] + p->x[1]) / 2, my = (p->y[0] + p->y[1]) / 2;
    double R = fmax(2.5 / G, D / 2 + 1.5 / G), least = fmin(P->s, D) - 1e-6;
    for (int l = 0; l < L; l++) {
      if (!(P->layers >> l & 1)) continue;
      int reach = p->layers[0] >> l & p->layers[1] >> l & 1;
      if (!reach && p->layers[0] & p->layers[1] & P->layers) continue;      /* stay on the side of the pads, left open or not */
      for (int b = (int)fmax(0, ceil((my - R - P->oy) / h)); b < LY && b * h + P->oy <= my + R; b++)
        for (int a = (int)fmax(0, ceil((mx - R - P->ox) / h)); a < LX && a * h + P->ox <= mx + R; a++) {
          double cx = a * h + P->ox, cy = b * h + P->oy;
          if (hypot(cx - mx, cy - my) > R) continue;
          for (int d = 0; d < 8; d++)
            for (int side = 0; side < 2; side++) {
              double e[2][2], q[2][2][3][2], len[2]; int occ = 0, fine[2][2], o[2][2]; float hh[2][2] = {{0}}, h0 = 0;
              for (int k = 0; k < 2; k++) { offset(d, side, k, P->s / 2, &e[k][0], &e[k][1]); e[k][0] += cx; e[k][1] += cy; }
              if (!spot(n, 0, l, e[0][0], e[0][1], &occ, &h0) || !spot(n, 1, l, e[1][0], e[1][1], &occ, &h0)) continue;
              Lead best = {(float)((OPEN_END / G + 1.5 * hypot(cx - mx, cy - my)) * (1 + pf * occ)), 0, c, {-1, -1}};
              for (int k = 0; k < 2 && reach; k++) {
                double dx = fabs(e[k][0] - p->x[k]), dy = fabs(e[k][1] - p->y[k]); len[k] = fabs(dx - dy) + 1.41421356 * fmin(dx, dy);
                for (int s = 0; s < 2; s++) {
                  bend(p, k, e[k][0], e[k][1], s, q[k][s]); o[k][s] = occ;
                  double *z = q[k][s][1], *w = q[k][s][2]; if (hypot(w[0] - z[0], w[1] - z[1]) < 1e-6) z = q[k][s][0];
                  double vx = w[0] - z[0], vy = w[1] - z[1], m = hypot(vx, vy);
                  fine[k][s] = (m < 1e-6 || (vx * PX[d] + vy * PY[d]) * unit(d) / m > 0.7)          /* no sharp corner */
                    && line(n, k, l, q[k][s][0][0], q[k][s][0][1], q[k][s][1][0], q[k][s][1][1], &o[k][s], &hh[k][s])
                    && line(n, k, l, q[k][s][1][0], q[k][s][1][1], q[k][s][2][0], q[k][s][2][1], &o[k][s], &hh[k][s]);
                }
              }
              for (int s = 0; s < 4 && reach; s++) {
                int s0 = s & 1, s1 = s >> 1; if (!fine[0][s0] || !fine[1][s1]) continue;
                double near = 1e9; int oo = o[0][s0] > o[1][s1] ? o[0][s0] : o[1][s1];
                for (int u = 0; u < 2; u++) for (int v = 0; v < 2; v++) near = fmin(near, seg_seg(q[0][s0][u], q[0][s0][u + 1], q[1][s1][v], q[1][s1][v + 1]));
                if (near < least) continue;
                float cost = (float)((0.75 * (len[0] + len[1]) + 3 * fabs(len[0] - len[1])) * (LBASE[l] + 0.25 * (hh[0][s0] + hh[1][s1])) * (1 + pf * oo));
                if (cost < best.cost) { best.cost = cost; best.shape[0] = (signed char)s0; best.shape[1] = (signed char)s1; }
              }
              if (best.shape[0] < 0 && hypot(cx - mx, cy - my) * G < OPEN_ROOM) continue;
              best.state = back ? node(l, b, a, (d + 4) & 7, 1 - side) : node(l, b, a, d, side);
              if (back && gmark[best.state] == tokG) {
                Lead *old = &leads[which][glead[best.state]]; if (best.cost < old->cost) *old = best;
                continue;
              }
              if (nlead[which] >= lcap[which]) {
                lcap[which] = lcap[which] ? 2 * lcap[which] : 4096;
                leads[which] = realloc(leads[which], sizeof(Lead) * (size_t)lcap[which]); if (!leads[which]) die("out of memory");
              }
              if (back) { gmark[best.state] = tokG; glead[best.state] = nlead[which]; }
              leads[which][nlead[which]++] = best;
            }
        }
    }
  }
}
static inline void prelax(int ns, float ng, float h, int from) {
  if (ps[ns].closed == tokP) return;
  if (ps[ns].seen != tokP || ng < ps[ns].g) { ps[ns].seen = tokP; ps[ns].g = ng; ps[ns].par = from; hpush(ng + h, ns); }
}
/* A change of layers: the tracks spread to the distance of the vias, and close up again behind them.  -> steps on each side */
static int spread(const Pair *P, int d, double *fan) { *fan = (P->sv - P->s) / 2; return (int)ceil((*fan + 1) * unit(d) / P->step); }
static int near_cell(const Pair *P, int s) {
  int q = s / 16 % (LY * LX); return (q / LX * P->step + (int)P->oy) * NX + q % LX * P->step + (int)P->ox;
}
static float pair_base;                             /* least cost of a step for this pair, and a little more: much faster, hardly longer */
static int pair_astar(Net *n, int *found) {
  Pair *P = n->pair; int h = P->step, goal = L * LY * LX * 16; long cnt = 0;
  tokP++; hn = 0; bj1 = bi1 = 1 << 30; bj2 = bi2 = -1; pair_base = 1e9f;
  for (int l = 0; l < L; l++) if (P->layers >> l & 1 && LBASE[l] < pair_base) pair_base = (float)LBASE[l];
  pair_base *= 1.15f;
  for (int k = 0; k < nlead[1]; k++) {
    int c = near_cell(P, leads[1][k].state), j = c / NX, i = c % NX;
    if (j < bj1) bj1 = j;
    if (j > bj2) bj2 = j;
    if (i < bi1) bi1 = i;
    if (i > bi2) bi2 = i;
  }
  for (int k = 0; k < nlead[0]; k++) {
    prelax(leads[0][k].state, leads[0][k].cost, pair_base * heur(near_cell(P, leads[0][k].state)), -2 - k);
  }
  while (hn > 0) {
    int s = hpop().s; if (ps[s].closed == tokP) continue;
    ps[s].closed = tokP; expanded++;
    if (++cnt > max_expand) return 0;
    if (s == goal) { *found = ps[s].par; return 1; }
    int side = s & 1, d = s >> 1 & 7, q = s / 16, l = q / (LY * LX), b = q / LX % LY, a = q % LX, par = ps[s].par; float g = ps[s].g;
    double cx = a * h + P->ox, cy = b * h + P->oy;
    if (gmark[s] == tokG) prelax(goal, g + leads[1][glead[s]].cost, 0, s);
    int straight = par < 0 || par / 16 / (LY * LX) != l;            /* right behind the pads or the vias */
    for (int t = straight ? 0 : -1; t <= (straight ? 0 : 1); t++) {
      int nd = (d + t) & 7, a2 = a + PX[nd], b2 = b + PY[nd]; if (a2 < 0 || b2 < 0 || a2 >= LX || b2 >= LY) continue;
      int ns = node(l, b2, a2, nd, side), occ = 0, ok = 1; if (ps[ns].closed == tokP) continue;
      float hs = 0;
      for (int k = 0; k < 2 && ok; k++) {
        double x, y, u, v; offset(nd, side, k, P->s / 2, &x, &y);
        if (t) {                                    /* the corner of this track */
          offset(d, side, k, P->s / 2, &u, &v); double m = 1.70710678;
          ok = spot(n, k, l, cx + (x + u) / m, cy + (y + v) / m, &occ, &hs); hs = 0;
        }
        ok = ok && line(n, k, l, cx + x, cy + y, cx + h * PX[nd] + x, cy + h * PY[nd] + y, &occ, &hs);
      }
      if (!ok || (greedy && occ > 0)) continue;
      prelax(ns, g + (float)(h / unit(nd) * (LBASE[l] + hs / 2) * (1 + pf * occ)) + (t ? TURN : 0), pair_base * heur(near_cell(P, ns)), s);
    }
    double fan, ux = PX[d] * unit(d), uy = PY[d] * unit(d); int st2 = spread(P, d, &fan), am = a + st2 * PX[d], bm = b + st2 * PY[d];
    int a2 = am + st2 * PX[d], b2 = bm + st2 * PY[d]; if (a2 < 0 || b2 < 0 || a2 >= LX || b2 >= LY) continue;
    for (int nl = -1, ok = 1, occ = 0; nl < L && ok; nl++) {        /* first this side of the vias, then every other layer */
      int lay = nl < 0 ? l : nl, blk, o2 = occ; float hs = 0; if (nl == l || !(P->layers >> lay & 1)) continue;
      int good = 1;
      for (int k = 0; k < 2 && good; k++) {
        double x, y, u, v; offset(d, side, k, P->s / 2, &x, &y); offset(d, side, k, P->sv / 2, &u, &v);
        int sg = nl < 0 ? 1 : -1; double mx = am * h + P->ox, my = bm * h + P->oy;
        double x0 = (nl < 0 ? cx : 2 * mx - cx) + x, y0 = (nl < 0 ? cy : 2 * my - cy) + y, xm = mx + u, ym = my + v;
        double xs = mx + x - sg * fan * ux, ys = my + y - sg * fan * uy;
        if (good && nl < 0)
          for (int e = 0; e < 4 && good; e++) {
            int i = (int)(e & 1 ? ceil(xm - 1e-6) : floor(xm + 1e-6)), j = (int)(e & 2 ? ceil(ym - 1e-6) : floor(ym + 1e-6)), o3;
            if (i < 0 || j < 0 || i >= NX || j >= NY) { good = 0; break; }
            n->id = P->ids[k]; o3 = via_occ(n, j * NX + i, &blk); n->id = P->ids[0]; if (blk) good = 0;
            for (int z = 0; z < L; z++) if (own[1 - k][(size_t)z * NN + j * NX + i] == tokOwn) good = 0;
            if (o3 > o2) o2 = o3;
          }
        good = good && line(n, k, lay, x0, y0, xs, ys, &o2, &hs) && line(n, k, lay, xs, ys, xm, ym, &o2, &hs);
      }
      if (nl < 0) { ok = good; occ = o2; continue; }
      if (!good || (greedy && o2 > 0)) continue;
      prelax(node(nl, b2, a2, d, side), g + (float)((2 * st2 * h / unit(d) * (LBASE[l] + hs / 2) + PAIR_VIA / G) * (1 + pf * o2)), pair_base * heur(near_cell(P, node(nl, b2, a2, d, side))), s);
    }
  }
  return 0;
}
static void put(Pair *P, double v) {
  if (P->no >= P->ocap) { P->ocap = P->ocap ? 2 * P->ocap : 256; P->out = realloc(P->out, sizeof(double) * (size_t)P->ocap); if (!P->out) die("out of memory"); }
  P->out[P->no++] = v;
}
static void paint(Net *n, int k, int l, double x1, double y1, double x2, double y2) {  /* cells that a finished track uses */
  int m = (int)ceil(hypot(x2 - x1, y2 - y1)); if (m < 1) m = 1;
  for (int t = 0; t <= m; t++) {
    int c = (int)floor(y1 + (y2 - y1) * t / m + 0.5) * NX + (int)floor(x1 + (x2 - x1) * t / m + 0.5); const Disk *D = &n->pair->apart;
    push(&n->path, &n->np, &n->pcap, l * NN + c);
    for (int e = 0; e < D->n; e++) {
      int j = c / NX + D->dy[e], i = c % NX + D->dx[e]; if (j >= 0 && j < NY && i >= 0 && i < NX) own[k][(size_t)l * NN + j * NX + i] = tokOwn;
    }
  }
}
static void piece(Net *n, int k, int l, int np, double q[][2]) {    /* a track that belongs to one net only */
  put(n->pair, 'A' + k); put(n->pair, l); put(n->pair, np);
  for (int t = 0; t < np; t++) { put(n->pair, q[t][0]); put(n->pair, q[t][1]); if (t) paint(n, k, l, q[t - 1][0], q[t - 1][1], q[t][0], q[t][1]); }
}
static void lead_out(Net *n, const Part *T, const Lead *e, int d, int side, double x, double y, int l) {
  for (int k = 0; k < 2; k++) {
    double u, v, q[3][2]; if (e->shape[k] < 0) { if (!k) n->pair->open++; continue; }
    offset(d, side, k, n->pair->s / 2, &u, &v); bend(&T->p[e->port], k, x + u, y + v, e->shape[k], q); piece(n, k, l, 3, q);
  }
}
/* out: 'R' port port (a way from one part to the next; -1: that end is open), 'C' middle line, 'A' and 'B' tracks of one net, 'W' two vias */
static int route_pair(Net *n) {
  Pair *P = n->pair; double h = P->step; P->no = P->open = 0; tokOwn++;
  LX = (NX - 1) / P->step; LY = (NY - 1) / P->step;
  if (LX < 1 || LY < 1) die("the board is too small for a pair");
  long need = (long)L * LX * LY * 16 + 1;
  if (need > 2000000000L) die("grid too large for a pair; use a coarser grid_mm");
  if (need > pcap) {
    free(ps); free(glead); free(gmark); pcap = need;
    ps = xcalloc((size_t)need, sizeof *ps); glead = xcalloc((size_t)need, sizeof(int)); gmark = xcalloc((size_t)need, sizeof(int));
  }
  for (int e = 0; e < P->nedges; e++) {
    const Part *A = &P->part[P->edge[2 * e]], *B = &P->part[P->edge[2 * e + 1]]; int s;
    /* the lattice lies so that the pair can leave the first pads on both sides alike */
    P->ox = fmod((A->p[0].x[0] + A->p[0].x[1]) / 2, h); P->oy = fmod((A->p[0].y[0] + A->p[0].y[1]) / 2, h);
    find_leads(n, 0, A, 0); find_leads(n, 1, B, 1);
    if (!pair_astar(n, &s)) { n->failed++; continue; }
    int *way = NULL, nw = 0, cap = 0; const Lead *last = &leads[1][glead[s]];
    for (; s >= 0; s = ps[s].par) push(&way, &nw, &cap, s);
    const Lead *first = &leads[0][-2 - s];
    put(P, 'R'); put(P, 2); put(P, 1); put(P, first->shape[0] < 0 ? -1 : first->port); put(P, last->shape[0] < 0 ? -1 : last->port);
    for (int t = nw - 1, from = nw - 1; t >= 0; t--) {
      int q = way[t] / 16, l = q / (LY * LX), d = way[t] >> 1 & 7, side = way[t] & 1; double x = q % LX * h + P->ox, y = q / LX % LY * h + P->oy;
      if (t == nw - 1) lead_out(n, A, first, d, side, x, y, l);
      if (t < from) {
        double u, v, a = way[t + 1] / 16 % LX * h + P->ox, b = way[t + 1] / 16 / LX % LY * h + P->oy;
        for (int k = 0; k < 2; k++) { offset(d, side, k, P->s / 2, &u, &v); paint(n, k, l, a + u, b + v, x + u, y + v); }
      }
      int via = t && way[t - 1] / 16 / (LY * LX) != l;
      if (t == 0 || via) {                          /* the end of a stretch on one layer */
        put(P, 'C' + 256 * side); put(P, l); put(P, from - t + 1);
        for (int z = from; z >= t; z--) { put(P, way[z] / 16 % LX * h + P->ox); put(P, way[z] / 16 / LX % LY * h + P->oy); }
      }
      if (via) {
        int l2 = way[t - 1] / 16 / (LY * LX); double fan, ux = PX[d] * unit(d), uy = PY[d] * unit(d), w[2][2]; int st2 = spread(P, d, &fan);
        double xm = x + st2 * h * PX[d], ym = y + st2 * h * PY[d];
        for (int k = 0; k < 2; k++) {
          double a, b, u, v; offset(d, side, k, P->s / 2, &a, &b); offset(d, side, k, P->sv / 2, &u, &v); w[k][0] = xm + u; w[k][1] = ym + v;
          double in[3][2] = {{x + a, y + b}, {xm + a - fan * ux, ym + b - fan * uy}, {xm + u, ym + v}};
          double to[3][2] = {{xm + u, ym + v}, {xm + a + fan * ux, ym + b + fan * uy}, {2 * xm - x + a, 2 * ym - y + b}};
          piece(n, k, l, 3, in); piece(n, k, l2, 3, to);
          push(&n->vias, &n->nv, &n->vcap, (int)floor(w[k][1] + 0.5) * NX + (int)floor(w[k][0] + 0.5));
          for (int z = 0; z < L; z++) stamp_disk(tocc, own[k], tokOwn, z, n->vias[n->nv - 1], &nd[n - nets].vt, 0);
        }
        put(P, 'W'); put(P, l); put(P, 2); for (int k = 0; k < 2; k++) { put(P, w[k][0]); put(P, w[k][1]); }
        from = t - 1;
      }
      if (t == 0) lead_out(n, B, last, (d + 4) & 7, 1 - side, x, y, l);
    }
    free(way);
  }
  return n->failed;
}
/* PAIR idP idN rho_t rho_v distance via_distance layers nparts nedges        (distances in mm; layers: one bit for each)
 *   S nports  xP yP layersP xN yN layersN ...                                (nparts lines; mm from the corner of the grid)
 *   E part part ...                                                          (one line: the parts to join, two and two) */
static void read_pair(FILE *f, Net *n) {
  Pair *P = n->pair = xcalloc(1, sizeof *P);
  if (fscanf(f, " PAIR %d %d %lf %lf %lf %lf %d %d %d", &P->ids[0], &P->ids[1], &n->rho_t, &n->rho_v, &P->s, &P->sv, &P->layers, &P->nparts, &P->nedges) != 9
      || P->nparts < 2 || P->nedges < 1 || P->s <= 0) die("nets.txt: bad PAIR line");
  n->id = P->ids[0]; n->rho_n = n->rho_t; P->apart = mkdisk(P->s - G); P->s /= G; P->sv = fmax(P->sv / G, P->s);
  P->step = (int)ceil(0.4143 * P->s); P->part = xcalloc((size_t)P->nparts, sizeof(Part)); P->edge = xcalloc((size_t)P->nedges * 2, sizeof(int));
  double x1 = 1e9, x2 = -1e9, y1 = 1e9, y2 = -1e9;
  for (int t = 0; t < P->nparts; t++) {
    Part *T = &P->part[t]; if (fscanf(f, " S %d", &T->n) != 1 || T->n < 1) die("nets.txt: bad S line");
    T->p = xcalloc((size_t)T->n, sizeof(Port));
    for (int c = 0; c < T->n; c++)
      for (int k = 0; k < 2; k++) {
        double x, y; if (fscanf(f, "%lf %lf %d", &x, &y, &T->p[c].layers[k]) != 3) die("nets.txt: bad port");
        T->p[c].x[k] = x = x / G - 0.5; T->p[c].y[k] = y = y / G - 0.5;
        x1 = fmin(x1, x); x2 = fmax(x2, x); y1 = fmin(y1, y); y2 = fmax(y2, y);
      }
  }
  if (fscanf(f, " E") != 0) die("nets.txt: bad E line");
  for (int e = 0; e < 2 * P->nedges; e++) if (fscanf(f, "%d", &P->edge[e]) != 1 || P->edge[e] < 0 || P->edge[e] >= P->nparts) die("nets.txt: bad E line");
  n->hpwl = (x2 - x1) + (y2 - y1);
}
/* "PAIR idP idN conflicts failed open", then the pieces in the order of route_pair(), in mm */
static void write_pair(FILE *o, const Net *n) {
  const Pair *P = n->pair; fprintf(o, "PAIR %d %d %d %d %d\n", P->ids[0], P->ids[1], n->conflict, n->failed, P->open);
  for (int k = 0; k < P->no;) {
    int kind = (int)P->out[k], l = (int)P->out[k + 1], m = (int)P->out[k + 2]; k += 3;
    if (kind == 'R') { fprintf(o, "R %d %d\n", (int)P->out[k], (int)P->out[k + 1]); k += 2; continue; }
    fprintf(o, "%c %d", kind & 255, l); if ((kind & 255) == 'C') fprintf(o, " %d", kind >> 8);
    for (int t = 0; t < 2 * m; t++) fprintf(o, " %.6f", (P->out[k++] + 0.5) * G);
    fprintf(o, "\n");
  }
}

/* ---------- negotiation ---------- */
/* Call after all nets are stamped: a net then sees itself once per layer, so more than that is a conflict. */
static int count_conflicts(const Net *n) {
  int c = 0, blk;
  for (int k = 0; k < n->np; k++) if (track_occ(n, n->path[k] / NN, n->path[k] % NN, &blk) > 1) c++;
  for (int k = 0; k < n->nv; k++) if (via_occ(n, n->vias[k], &blk) > L) c++;
  return c;
}
/* A one-cell move need not clear a collision. Penalize nearby centres
 * on this layer as well, tapering the increment with squared distance. */
static void record_history(int state, double amount) {
  if (!spread_history) { hist[state] += amount; return; }
  int cell = state % NN, i = cell % NX, j = cell / NX;
  for (int x = -3; x <= 3; x++) for (int y = -3; y <= 3; y++) {
    int d2 = x * x + y * y;
    if (d2 > 10 || i + x < 0 || i + x >= NX || j + y < 0 || j + y >= NY) continue;
    hist[state + y * NX + x] += amount * (1.0 - d2 / 13.0);
  }
}
static void add_history(const Net *n) {
  int blk;
  for (int k = 0; k < n->np; k++) {
    int o = track_occ(n, n->path[k] / NN, n->path[k] % NN, &blk);
    if (o > 1) record_history(n->path[k], hf * (o - 1));
  }
  for (int k = 0; k < n->nv; k++)
    if (via_occ(n, n->vias[k], &blk) > L)
      for (int l = 0; l < L; l++) record_history(l * NN + n->vias[k], spread_history ? hf * 3 : hf);
}
static int n_dead(const Net *n) { int c = n->pair ? n->failed : 0; for (int t = 0; t < n->nt; t++) c += n->t[t].dead; return c; }
static int by_size(const void *a, const void *b) {  /* small nets first; planes have size -1 */
  const Net *x = *(Net *const *)a, *y = *(Net *const *)b;
  if (x->hpwl != y->hpwl) return (x->hpwl > y->hpwl) - (x->hpwl < y->hpwl);
  return (x > y) - (x < y);                         /* as in nets.txt: qsort leaves ties to the system otherwise */
}
static int by_failure(const void *a, const void *b) {
  const Net *x = *(Net *const *)a, *y = *(Net *const *)b;
  if ((x->failed > 0) != (y->failed > 0)) return (y->failed > 0) - (x->failed > 0);
  return by_size(a, b);
}

/* ---------- files ---------- */
static FILE *open_in(const char *dir, const char *name, const char *mode) {
  char p[4096]; snprintf(p, sizeof p, "%s/%s", dir, name);
  FILE *f = fopen(p, mode); if (!f) { fprintf(stderr, "pfr: cannot open %s\n", p); exit(1); }
  return f;
}
static void read_grid(const char *dir, const char *name, void *dst, size_t size, size_t count) {
  FILE *f = open_in(dir, name, "rb"); if (fread(dst, size, count, f) != count) die("grid file is too short"); fclose(f);
}
/* the extra cost of a cell is where its history starts */
static void read_cost(const char *dir, size_t all) {
  char p[4096]; snprintf(p, sizeof p, "%s/cost.bin", dir);
  FILE *f = fopen(p, "rb"); if (!f) return;
  if (fread(hist, sizeof *hist, all, f) != all) die("cost.bin is too short");
  for (size_t k = 0; k < all; k++) if (!(hist[k] >= 0)) die("cost.bin: costs must not be negative");
  fclose(f);
}
static void reaches(Net *n) {
  NetDisks *D = &nd[n - nets]; double et = n->rho_t - RQT, ev = n->rho_v - RQV, en = n->rho_n - RQT;
  D->tt = mkdisk(n->rho_t + RQT + MG); D->tv = mkdisk(n->rho_t + RQV + MG);
  D->vt = mkdisk(n->rho_v + RQT + MG); D->vv = mkdisk(n->rho_v + RQV + MG);
  D->nt = mkdisk(n->rho_n + RQT + MG); D->nv = mkdisk(n->rho_n + RQV + MG); D->en = mkdisk(en > 0.02 ? en + G / 2 : 0);
  D->et = mkdisk(et > 0.02 ? et + G / 2 : 0); D->ev = mkdisk(ev > 0.02 ? ev + G / 2 : 0);
}
/* nets.txt:
 *   KOUROUTE 2
 *   NX NY NL  G MG RQT RQV VIA_SPACING  NNETS
 *   layer cost * NL
 *   NET id plane rho_t rho_v rho_n nterms           (plane: 0, or 1..8 = number in planes.bin; no rho_n in KOUROUTE 1)
 *   T ncells  layer row col  layer row col ...      (nterms lines)
 * KOUROUTE 3 has one more number at the end of the second line: how many pairs follow after the nets, see read_pair() */
static void read_problem(const char *dir) {
  FILE *f = open_in(dir, "nets.txt", "r"); int ver, pairs = 0;
  if (fscanf(f, " KOUROUTE %d", &ver) != 1 || ver < 1 || ver > 3) die("nets.txt: not a KOUROUTE 1, 2 or 3 file");
  if (fscanf(f, "%d %d %d %lf %lf %lf %lf %lf %d", &NX, &NY, &L, &G, &MG, &RQT, &RQV, &VIA_SPACING, &NNETS) != 9) die("nets.txt: bad header");
  if (ver > 2 && (fscanf(f, "%d", &pairs) != 1 || pairs < 0)) die("nets.txt: bad header");
  if (L < 1 || L > MAXL || NX < 1 || NY < 1 || NNETS < 0) die("nets.txt: size out of range");
  if ((double)(L + 1) * NX * NY > 2e9) die("grid too large; use a coarser grid_mm");
  NN = NX * NY;
  for (int l = 0; l < L; l++) if (fscanf(f, "%lf", &LBASE[l]) != 1) die("nets.txt: bad layer cost");
  NNETS += pairs;
  nets = xcalloc((size_t)NNETS, sizeof(Net)); nd = xcalloc((size_t)NNETS, sizeof(NetDisks));
  for (int k = 0; k < NNETS; k++) {
    Net *n = &nets[k];
    if (k >= NNETS - pairs) { read_pair(f, n); reaches(n); continue; }
    double x1 = 1e9, x2 = -1e9, y1 = 1e9, y2 = -1e9;
    int ok = fscanf(f, " NET %d %d %lf %lf", &n->id, &n->plane, &n->rho_t, &n->rho_v) == 4; n->rho_n = n->rho_t;
    if (ok && ver > 1) ok = fscanf(f, "%lf", &n->rho_n) == 1;
    if (!ok || fscanf(f, "%d", &n->nt) != 1 || n->nt < 1 || n->plane < 0 || n->plane > 8) die("nets.txt: bad NET line");
    n->t = xcalloc((size_t)n->nt, sizeof(Term));
    for (int t = 0; t < n->nt; t++) {
      Term *T = &n->t[t]; if (fscanf(f, " T %d", &T->n) != 1 || T->n < 1) die("nets.txt: bad T line");
      T->c = xcalloc((size_t)T->n, sizeof(int));
      for (int c = 0; c < T->n; c++) {
        int l, j, i; if (fscanf(f, "%d %d %d", &l, &j, &i) != 3) die("nets.txt: bad cell");
        if (l < 0 || l >= L || j < 0 || j >= NY || i < 0 || i >= NX) die("nets.txt: cell outside the grid");
        T->c[c] = l * NN + j * NX + i;
        if (i < x1) x1 = i;
        if (i > x2) x2 = i;
        if (j < y1) y1 = j;
        if (j > y2) y2 = j;
      }
    }
    n->hpwl = n->plane ? -1 : (x2 - x1) + (y2 - y1);
    reaches(n);
  }
  fclose(f);
  size_t all = (size_t)L * NN;
  padnet = xcalloc(all, sizeof(short)); vpad = xcalloc(all, sizeof(short)); vblock = xcalloc((size_t)NN, 1); planes = xcalloc((size_t)NN, 1);
  read_grid(dir, "padnet.bin", padnet, sizeof(short), all);
  read_grid(dir, "vpad.bin", vpad, sizeof(short), all);
  read_grid(dir, "vblock.bin", vblock, 1, (size_t)NN);
  read_grid(dir, "planes.bin", planes, 1, (size_t)NN);
}
/* routes: "NET id conflicts failed", then "V row col" (vias of plane nets), "P layer row col ..." (polylines) and "N ..." (necks);
 * "F layer row col" is a cell of a terminal that was not reached, or of the one that the search began from */
static void write_routes(const char *path) {
  FILE *o = fopen(path, "w"); if (!o) die("cannot write the routes file");
  for (int k = 0; k < NNETS; k++) {
    Net *n = &nets[k]; int start = 1, kind = 0; if (n->pair) { write_pair(o, n); continue; }
    fprintf(o, "NET %d %d %d\n", n->id, n->conflict, n->failed);
    for (int t = 0; t < n->nt; t++) if (n->t[t].lost) fprintf(o, "F %d %d %d\n", n->t[t].c[0] / NN, n->t[t].c[0] % NN / NX, n->t[t].c[0] % NN % NX);
    if (n->plane) for (int q = 0; q < n->nv; q++) fprintf(o, "V %d %d\n", n->vias[q] / NX, n->vias[q] % NX);
    for (int q = 0; q < n->ns; q++) {
      int s = n->seg[q]; if (s == -1) { fprintf(o, "\n"); start = 1; continue; }
      if (start) kind = 0;
      else {                                        /* a piece is a neck if one of its ends is */
        int p = n->seg[q - 1], c = p / NN == s / NN ? (is_neck(n, p) || is_neck(n, s) ? 'N' : 'P') : kind;
        if (kind && c != kind) fprintf(o, "\n%c %d %d %d", c, p / NN, (p % NN) / NX, (p % NN) % NX);
        else if (!kind) fprintf(o, "%c %d %d %d", c ? c : 'P', p / NN, (p % NN) / NX, (p % NN) % NX);
        kind = c ? c : 'P';
      }
      if (start) { start = 0; if (q + 1 < n->ns && n->seg[q + 1] != -1) continue; fprintf(o, "P"); }
      fprintf(o, " %d %d %d", s / NN, (s % NN) / NX, (s % NN) % NX);
    }
  }
  fclose(o);
}
static void write_conflicts(const char *path) {     /* "net layer row col nets_here", layer -1 = via */
  FILE *o = fopen(path, "w"); int blk; if (!o) die("cannot write the conflicts file");
  for (int k = 0; k < NNETS; k++) {
    Net *n = &nets[k];
    for (int q = 0; q < n->np; q++) {
      int l = n->path[q] / NN, c = n->path[q] % NN, oc = track_occ(n, l, c, &blk);
      if (oc > 1) fprintf(o, "%d %d %d %d %d\n", n->id, l, c / NX, c % NX, oc);
    }
    for (int q = 0; q < n->nv; q++) {
      int oc = via_occ(n, n->vias[q], &blk);
      if (oc > L) fprintf(o, "%d -1 %d %d %d\n", n->id, n->vias[q] / NX, n->vias[q] % NX, oc - L + 1);
    }
  }
  fclose(o);
}

int main(int argc, char **argv) {
  int iters = 150, reroute_all = 0, patience = 0, since = 0; double limit = 0; const char *conf = NULL;
  if (argc < 3) { fprintf(stderr, "usage: pfr PROBLEM_DIR ROUTES_OUT [options]   (see the top of src/pfr.c)\n"); return 2; }
  for (int a = 3; a < argc; a++) {
    const char *o = argv[a];
    if (!strcmp(o, "--spread-history")) { spread_history = 1; continue; }
    if (!strcmp(o, "--greedy")) { greedy = 1; continue; }
    if (!strcmp(o, "--reroute-all")) { reroute_all = 1; continue; }
    if (a + 1 >= argc) { fprintf(stderr, "pfr: unknown option or missing value: %s\n", o); return 2; }
    const char *v = argv[++a];
    if (!strcmp(o, "--iters")) iters = atoi(v);
    else if (!strcmp(o, "--time")) limit = atof(v);
    else if (!strcmp(o, "--patience")) patience = atoi(v);
    else if (!strcmp(o, "--pf")) pf = atof(v);
    else if (!strcmp(o, "--pf-mul")) pf_mul = atof(v);
    else if (!strcmp(o, "--pf-max")) pf_max = atof(v);
    else if (!strcmp(o, "--history")) hf = atof(v);
    else if (!strcmp(o, "--via-cost")) VIAC = atof(v);
    else if (!strcmp(o, "--neck")) NECK = atof(v);
    else if (!strcmp(o, "--max-expand")) max_expand = atol(v);
    else if (!strcmp(o, "--conflicts")) conf = v;
    else { fprintf(stderr, "pfr: unknown option %s\n", o); return 2; }
  }
  read_problem(argv[1]);
  size_t all = (size_t)L * NN, ext = (size_t)(L + 1) * NN;
  tocc = xcalloc(all, sizeof *tocc); vocc = xcalloc(all, sizeof *vocc); hist = xcalloc(all, sizeof *hist);
  read_cost(argv[1], all);
  markT = xcalloc(all, sizeof(int)); markV = xcalloc(all, sizeof(int)); tgt = xcalloc(all, sizeof(int)); tmark = xcalloc(all, sizeof(int));
  st = xcalloc(ext, sizeof *st);
  for (int k = 0; k < 2 && nets[NNETS ? NNETS - 1 : 0].pair; k++) own[k] = xcalloc(all, sizeof(int));
  ovmark = xcalloc((size_t)NN, sizeof(int)); ovexact = xcalloc((size_t)NN, sizeof(int)); ovdisk = mkdisk(VIA_SPACING);

  /* a terminal whose every cell is blocked (very fine pitch) may at least use cells nobody else owns */
  for (int k = 0; k < NNETS; k++)
    for (int t = 0; t < nets[k].nt; t++) {
      Term *T = &nets[k].t[t]; int fr = 0;
      for (int c = 0; c < T->n; c++) { short p = padnet[T->c[c]]; if (p == 0 || p == nets[k].id) fr++; }
      if (fr == 0) for (int c = 0; c < T->n; c++) if (padnet[T->c[c]] == -1) padnet[T->c[c]] = (short)nets[k].id;
    }

  Net **ord = xcalloc((size_t)NNETS, sizeof(Net *)); for (int k = 0; k < NNETS; k++) ord[k] = &nets[k];
  qsort(ord, (size_t)NNETS, sizeof(Net *), by_size);
  int best = 1 << 30; time_t t0 = time(NULL);
  for (int it = 1; it <= iters; it++) {
    int rer = 0, tot = 0, nc = 0, fl = 0, dead = 0;
    if (greedy && it > 1) {                         /* no overlaps ever: start over with last round's failures first */
      for (int k = 0; k < NNETS; k++) stamp_net(&nets[k], -1);
      for (int k = 0; k < NNETS; k++) nets[k].np = nets[k].nv = 0;
      qsort(ord, (size_t)NNETS, sizeof(Net *), by_failure);
    }
    for (int k = 0; k < NNETS; k++) {
      Net *n = ord[k];
      if (!greedy && it > 1 && !reroute_all && n->conflict == 0 && (n->failed == 0 || n->failed <= n_dead(n))) continue;
      if (!greedy && it > 1) stamp_net(n, -1);
      route_net(n); stamp_net(n, +1); rer++;
    }
    for (int k = 0; k < NNETS; k++) { Net *n = &nets[k]; n->conflict = count_conflicts(n); tot += n->conflict; nc += n->conflict > 0; fl += n->failed; dead += n_dead(n); }
    for (int k = 0; k < NNETS; k++) add_history(&nets[k]);
    fprintf(stderr, "iter %d rerouted %d conflict_cells %d nets_in_conflict %d failed %d pf %.2f expanded %lld sec %ld\n",
            it, rer, tot, nc, fl, pf, expanded, (long)(time(NULL) - t0));
    if (tot + 50 * fl < best || (tot == 0 && fl == 0)) { since = 0; best = tot + 50 * fl; write_routes(argv[2]); if (conf) write_conflicts(conf); }
    if (tot == 0 && fl <= dead) break;              /* what is left cannot be routed */
    if (patience > 0 && ++since > patience) break;  /* going round in circles */
    if (limit > 0 && difftime(time(NULL), t0) >= limit) break;
    pf *= pf_mul; if (pf > pf_max) pf = pf_max;
  }
  return 0;
}
