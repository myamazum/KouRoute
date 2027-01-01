/* kpl - simulated-annealing placer for printed circuit boards
 *
 * Part of KouRoute.  SPDX-License-Identifier: MIT
 *
 * Knows nothing about KiCad.  Parts are rectangles with pins; they move alone or as mirrored groups that keep their
 * symmetry in every step, and a large part can take the small ones around it along.  What must not move is a mask.
 * Input is written by kouroute/place.py, see read_problem().
 *
 * Usage: kpl PROBLEM FIXED_BIN POSES_OUT [--moves N] [--seed N] [--start scatter|given] [--t0 T] [--w name=value ...]
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* rot in quarter turns; gap: courtyard to courtyard; esc: room its pins would like to have; b*: what it blocks on the other side */
typedef struct { int side, np, grp, pin0, rot, rot0, big; double x, y, w, h, x0, y0, gap, esc, bx, by, bw, bh; } Part;
typedef struct { int part, net, supply, side; double lx, ly, x, y, w, h; } Pin;        /* part -1: fixed; w, h: size of the pad */
typedef struct { int kind, n, *pin, ne; int *ea, *eb; double wire, weight, x1, y1, x2, y2; } Net;      /* kind 0 signal, 1 supply, 2 plane */
typedef struct { int n, m[4], sx[4], sy[4], d[4]; } Group;                             /* d: extra half turn of a member */
typedef struct { int pin, n, *to, mark; double goal, weight; } Near;                           /* pin wants to be within goal of one of the others */
typedef struct { int a, b, mark; double x, y, w, h, goal; } Apart;                     /* part a stays away from part b, or from a box */
typedef struct { double x1, y1, x2, y2; } Box;
typedef struct { int n, *pin, net, side; double w; } Wide;                             /* a strip of copper of width w joins these pins */
typedef struct { int side, net; Box b; } Block;                                        /* copper that stays; side 2: both */

static int *loose;                                  /* groups that no net pulls towards others (a plane pulls nowhere): they must not leave the board */
static int NP, NQ, NN, NG, NR, NA, NW, NB, NX, NY, CGX, CGY;
static double X0, Y0, GR, CX, CY, HARD, SOFT;
static Part *P; static Pin *Q; static Net *N; static Group *G; static Near *R; static Apart *A; static Wide *W; static Block *B;
static int *rl0, *rl, *al0, *al;                    /* per part: its Near and Apart entries */
static int *sat[2], *sat2[2];                       /* blocked cells (hard), and cells where a part is unwelcome (soft); summed up */
static double *dem, *sup; static const double CG = 1.0;
static double Wo = 60, Ws = 4, Wx = 1.0, Wd = 1.5, Wc = 4, Wr = 0.25, Wa = 0.35, We = 2.5, WV = 0.8, PITCH = 0.25, Wq = 2, REACH = 1.6, VD = 1.2, FILL = 0.5, Wn = 4, Wb = 6, Ww = 8;

static unsigned long long rs = 88172645463325252ULL;
static double rnd(void) { rs ^= rs << 13; rs ^= rs >> 7; rs ^= rs << 17; return (double)(rs >> 11) / 9007199254740992.0; }
static int ri(int n) { return (int)(rnd() * n) % n; }
static void die(const char *m) { fprintf(stderr, "kpl: %s\n", m); exit(1); }
static void *xc(size_t n, size_t s) { void *p = calloc(n ? n : 1, s); if (!p) die("out of memory"); return p; }

/* ---------- poses ---------- */
static const int C4[4] = {1, 0, -1, 0}, S4[4] = {0, 1, 0, -1};
static void setpose(int i, double x, double y, int r) {
  Part *p = &P[i]; p->x = x; p->y = y; p->rot = r & 3; int c = C4[p->rot], s = S4[p->rot];
  for (int k = p->pin0; k < p->pin0 + p->np; k++) {          /* KiCad: y down, positive angle = counter-clockwise */
    Q[k].x = x + Q[k].lx * c + Q[k].ly * s;
    Q[k].y = y + Q[k].ly * c - Q[k].lx * s;
  }
}
static void setgroup(Group *g, double x, double y, int r) {  /* pose of member 0; the others follow mirrored */
  for (int k = 0; k < g->n; k++) {
    int q = r; double mx = x, my = y;
    if (g->sx[k] < 0) { mx = 2 * CX - x; q = 2 - q; }
    if (g->sy[k] < 0) { my = 2 * CY - y; q = -q; }
    setpose(g->m[k], mx, my, (q + 2 * g->d[k] + 8) & 3);
  }
}
static double hw(const Part *p) { return (p->rot & 1 ? p->h : p->w) / 2; }
static double hh(const Part *p) { return (p->rot & 1 ? p->w : p->h) / 2; }
static Box front(const Part *p) { double a = hw(p), b = hh(p); return (Box){p->x - a, p->y - b, p->x + a, p->y + b}; }
static Box back(const Part *p) {
  int c = C4[p->rot], s = S4[p->rot]; double x = p->x + p->bx * c + p->by * s, y = p->y + p->by * c - p->bx * s;
  double a = (p->rot & 1 ? p->bh : p->bw) / 2, b = (p->rot & 1 ? p->bw : p->bh) / 2;
  return (Box){x - a, y - b, x + a, y + b};
}

/* ---------- cost terms that belong to parts ---------- */
static double ov(double d, double r) { return r > d ? r - d : 0; }
static double boxsum(const int *s, Box b, double grow) {
  int i0 = (int)floor((b.x1 - grow - X0) / GR), i1 = (int)ceil((b.x2 + grow - X0) / GR);
  int j0 = (int)floor((b.y1 - grow - Y0) / GR), j1 = (int)ceil((b.y2 + grow - Y0) / GR), full = (i1 - i0) * (j1 - j0);
  if (i0 < 0) i0 = 0;
  if (j0 < 0) j0 = 0;
  if (i1 > NX) i1 = NX;
  if (j1 > NY) j1 = NY;
  if (i1 <= i0 || j1 <= j0) return full * GR * GR;
  int in = (i1 - i0) * (j1 - j0), w = NX + 1;
  return (full - in + s[j1 * w + i1] - s[j0 * w + i1] - s[j1 * w + i0] + s[j0 * w + i0]) * GR * GR;
}
static double part_fixed(int i, double *hard) {              /* against everything that does not move */
  Part *p = &P[i]; Box b = front(p);
  double f = boxsum(sat[p->side], b, p->gap - HARD) + (p->bw > 0 ? boxsum(sat[1 - p->side], back(p), 0) : 0);
  if (f > 1e-9) *hard += f + 0.1;                            /* a little is too much as well */
  return We * boxsum(sat2[p->side], b, 0);
}
static double overlap(Box a, Box b, double gap) {
  double x = fmin(a.x2, b.x2) - fmax(a.x1, b.x1) + gap - 1e-6, y = fmin(a.y2, b.y2) - fmax(a.y1, b.y1) + gap - 1e-6;
  return x > 0 && y > 0 ? x * y + 0.05 * (x < y ? x : y) : 0;
}
static double pair(int i, int j, double *hard) {
  Part *p = &P[i], *q = &P[j];
  double dx = fabs(p->x - q->x), dy = fabs(p->y - q->y);
  if (p->side != q->side) {                                  /* only what goes through the board matters */
    if (p->bw > 0) *hard += overlap(back(p), front(q), HARD);
    if (q->bw > 0) *hard += overlap(back(q), front(p), HARD);
    return 0;
  }
  double rx = hw(p) + hw(q), ry = hh(p) + hh(q), c = 0, far = REACH + p->esc + q->esc;
  if (dx > rx + far || dy > ry + far) return 0;
  double gap = p->big && q->big ? HARD : fmax(p->gap, q->gap);
  double hx = ov(dx, rx + gap - 1e-6), hy = ov(dy, ry + gap - 1e-6);
  if (hx > 0 && hy > 0) *hard += hx * hy + 0.05 * (hx < hy ? hx : hy);
  double sx = ov(dx, rx + SOFT), sy = ov(dy, ry + SOFT);
  if (sx > 0 && sy > 0) c += Ws * sx * sy;
  for (int k = 0; k < 2; k++) {                              /* the pins of one need room, the other one stands in it */
    const Part *a = k ? q : p, *b = k ? p : q; if (a->esc <= 0) continue;
    double ex = fmin(ov(dx, rx + a->gap + a->esc), 2 * hw(b)), ey = fmin(ov(dy, ry + a->gap + a->esc), 2 * hh(b));
    if (ex > 0 && ey > 0) c += We * ex * ey;
  }
  double gx = dx - rx, gy = dy - ry, gp = gx > 0 && gy > 0 ? sqrt(gx * gx + gy * gy) : gx > gy ? gx : gy;
  if (gp < REACH) { double v = 1 - (gp > 0 ? gp : 0) / REACH; c += Wq * v * v; }        /* spread out, even gaps */
  if (gp < 1.6 && p->big == q->big && (dx < 1e-4 || dy < 1e-4) && !((p->rot + q->rot) & 1)) c -= p->big ? Wb : Wa;
  return c;
}

/* ---------- cost terms that belong to nets ---------- */
static double dist(const Pin *a, const Pin *b) {
  double dx = fabs(a->x - b->x), dy = fabs(a->y - b->y);
  return (dx > dy ? dx + 0.4142 * dy : dy + 0.4142 * dx) + (a->side != b->side && a->side < 2 && b->side < 2 ? WV : 0);
}
static void tree(Net *n) {                                   /* Prim */
  static double *d; static int *f, *in, cap;
  if (n->n > cap) {
    cap = n->n * 2; free(d); free(f); free(in);
    d = xc(cap, sizeof *d); f = xc(cap, sizeof *f); in = xc(cap, sizeof *in);
  }
  n->ne = 0; n->wire = 0;
  if (n->kind == 2 || n->n < 2) return;
  for (int i = 0; i < n->n; i++) { d[i] = 1e9; in[i] = 0; f[i] = 0; }
  int cur = 0; in[0] = 1;
  n->x1 = n->y1 = 1e9; n->x2 = n->y2 = -1e9;
  for (int i = 0; i < n->n; i++) { const Pin *p = &Q[n->pin[i]]; n->x1 = fmin(n->x1, p->x); n->x2 = fmax(n->x2, p->x); n->y1 = fmin(n->y1, p->y); n->y2 = fmax(n->y2, p->y); }
  for (int k = 1; k < n->n; k++) {
    int b = -1;
    for (int i = 0; i < n->n; i++) if (!in[i]) {
      double v = dist(&Q[n->pin[cur]], &Q[n->pin[i]]);
      if (v < d[i]) { d[i] = v; f[i] = cur; }
      if (b < 0 || d[i] < d[b]) b = i;
    }
    n->ea[n->ne] = n->pin[f[b]]; n->eb[n->ne++] = n->pin[b]; n->wire += d[b]; in[b] = 1; cur = b;
  }
}
static void load(double xa, double ya, double xb, double yb, double v, double *acc) {   /* v per mm2 on the congestion map */
  int i0 = (int)((xa - X0) / CG), i1 = (int)((xb - X0) / CG), j0 = (int)((ya - Y0) / CG), j1 = (int)((yb - Y0) / CG);
  for (int j = j0 < 0 ? 0 : j0; j <= j1 && j < CGY; j++) for (int i = i0 < 0 ? 0 : i0; i <= i1 && i < CGX; i++) {
    double ox = fmin(xb, X0 + (i + 1) * CG) - fmax(xa, X0 + i * CG), oy = fmin(yb, Y0 + (j + 1) * CG) - fmax(ya, Y0 + j * CG);
    if (ox <= 0 || oy <= 0) continue;
    double *q = &dem[j * CGX + i], s = FILL * sup[j * CGX + i], u = ov(s, *q), w;
    *q += v * ox * oy; w = ov(s, *q); *acc += w * w - u * u;
  }
}
static void demand(const Net *n, double sign, double *acc) { /* spread every edge over its box; acc: change of the congestion cost */
  if (n->kind == 2) return;
  for (int e = 0; e < n->ne; e++) {
    Pin *a = &Q[n->ea[e]], *b = &Q[n->eb[e]];
    double xa = fmin(a->x, b->x) - 0.25, xb = fmax(a->x, b->x) + 0.25, ya = fmin(a->y, b->y) - 0.25, yb = fmax(a->y, b->y) + 0.25;
    load(xa, ya, xb, yb, sign * (dist(a, b) + 0.5) * PITCH / ((xb - xa) * (yb - ya)), acc);
  }
}
static void room(int i, double sign, double *acc) {          /* a via for every pad takes room on every layer, the pad on one */
  if (P[i].np > 8) {                                         /* many pads: spread evenly over the part, that is much faster */
    Box b = front(&P[i]); double v = 0;
    for (int k = P[i].pin0; k < P[i].pin0 + P[i].np; k++) v += (Q[k].net >= 0) * VD + (Q[k].w + 0.2) * (Q[k].h + 0.2);
    load(b.x1, b.y1, b.x2, b.y2, sign * v / ((b.x2 - b.x1) * (b.y2 - b.y1)), acc); return;
  }
  for (int k = P[i].pin0; k < P[i].pin0 + P[i].np; k++) {
    if (Q[k].net >= 0) load(Q[k].x - 0.5, Q[k].y - 0.5, Q[k].x + 0.5, Q[k].y + 0.5, sign * VD, acc);
    double a = (P[i].rot & 1 ? Q[k].h : Q[k].w) / 2 + 0.1, b = (P[i].rot & 1 ? Q[k].w : Q[k].h) / 2 + 0.1;
    if (P[i].big) load(Q[k].x - a, Q[k].y - b, Q[k].x + a, Q[k].y + b, sign, acc);
  }
}
static int crosses(const Pin *a, const Pin *b, const Pin *c, const Pin *d) {
  if (fmax(a->x, b->x) < fmin(c->x, d->x) || fmax(c->x, d->x) < fmin(a->x, b->x) || fmax(a->y, b->y) < fmin(c->y, d->y) || fmax(c->y, d->y) < fmin(a->y, b->y)) return 0;
#define O(p, q, r) ((q->x - p->x) * (r->y - p->y) - (q->y - p->y) * (r->x - p->x))
  return O(a, b, c) * O(a, b, d) < 0 && O(c, d, a) * O(c, d, b) < 0;
}
static int crossings(const Net *n, const Net *m) {
  if (!n->ne || !m->ne || n->x2 < m->x1 || m->x2 < n->x1 || n->y2 < m->y1 || m->y2 < n->y1) return 0;
  int c = 0;
  for (int e = 0; e < n->ne; e++) {
    const Pin *a = &Q[n->ea[e]], *b = &Q[n->eb[e]];
    if (fmax(a->x, b->x) < m->x1 || fmin(a->x, b->x) > m->x2 || fmax(a->y, b->y) < m->y1 || fmin(a->y, b->y) > m->y2) continue;
    for (int f = 0; f < m->ne; f++) c += crosses(a, b, &Q[m->ea[f]], &Q[m->eb[f]]);
  }
  return c;
}
static double decap(const Net *n) {                          /* capacitors near supply pins, and no supply pin without one */
  if (n->kind != 1) return 0;
  double t = 0;
  for (int i = 0; i < n->n; i++) {
    Pin *a = &Q[n->pin[i]]; double m = 1e9;
    if (!a->supply) continue;
    for (int j = 0; j < n->n; j++) { Pin *b = &Q[n->pin[j]]; if (b->supply == 3 - a->supply) { double v = dist(a, b); if (v < m) m = v; } }
    if (m < 1e8) t += m > 12 ? 12 : m;
  }
  return t;
}

/* ---------- wishes between parts ---------- */
static double near(const Near *r) {
  double m = 1e9; for (int t = 0; t < r->n; t++) m = fmin(m, hypot(Q[r->pin].x - Q[r->to[t]].x, Q[r->pin].y - Q[r->to[t]].y));
  return ov(r->goal, m);
}
static double apart(const Apart *a) {                        /* how much closer than wanted, edge to edge */
  Box p = front(&P[a->a]), q = a->b >= 0 ? front(&P[a->b]) : (Box){a->x, a->y, a->x + a->w, a->y + a->h};
  double x = fmax(p.x1, q.x1) - fmin(p.x2, q.x2), y = fmax(p.y1, q.y1) - fmin(p.y2, q.y2);
  return ov(x > 0 && y > 0 ? hypot(x, y) : fmax(x, y), a->goal);
}

/* ---------- wide copper: straight strips from pin to pin, and what stands in their way ---------- */
#define STRIPS 7
typedef struct { double x1, y1, x2, y2; } Seg;
static int strips(const Wide *w, Seg *s) {                   /* shortest tree over the pins */
  int in[STRIPS + 1] = {1}, ns = 0;
  for (int k = 1; k < w->n; k++) {
    double bd = 1e18; int f = 0, t = 0;
    for (int i = 0; i < w->n; i++) if (in[i]) for (int j = 0; j < w->n; j++) if (!in[j]) {
      const Pin *a = &Q[w->pin[i]], *b = &Q[w->pin[j]]; double d = hypot(a->x - b->x, a->y - b->y);
      if (d < bd) { bd = d; f = i; t = j; }
    }
    in[t] = 1; s[ns++] = (Seg){Q[w->pin[f]].x, Q[w->pin[f]].y, Q[w->pin[t]].x, Q[w->pin[t]].y};
  }
  return ns;
}
static double under(const Seg *s, Box b, double r) {         /* how much of the segment lies within r of the box, in mm */
  double t0 = 0, t1 = 1, d[2] = {s->x2 - s->x1, s->y2 - s->y1}, o[2] = {s->x1, s->y1}, lo[2] = {b.x1 - r, b.y1 - r}, hi[2] = {b.x2 + r, b.y2 + r};
  for (int k = 0; k < 2; k++) {
    if (fabs(d[k]) < 1e-9) { if (o[k] < lo[k] || o[k] > hi[k]) return 0; continue; }
    double a = (lo[k] - o[k]) / d[k], c = (hi[k] - o[k]) / d[k]; if (a > c) { double t = a; a = c; c = t; }
    t0 = fmax(t0, a); t1 = fmin(t1, c); if (t0 >= t1) return 0;
  }
  return (t1 - t0) * hypot(d[0], d[1]) + 0.3;
}
static double blocks(const Wide *w, const Seg *s, int ns, int j) {      /* part j in the way of the strips of w */
  const Part *p = &P[j]; int mine = 0; double c = 0, r = w->w / 2;
  if (p->side != w->side && p->bw <= 0) return 0;
  if (p->side != w->side) { for (int k = 0; k < ns; k++) c += under(&s[k], back(p), r); return c; }
  for (int q = p->pin0; q < p->pin0 + p->np; q++) mine |= Q[q].net == w->net;
  if (!mine) { for (int k = 0; k < ns; k++) c += under(&s[k], front(p), r); return c; }
  for (int q = p->pin0; q < p->pin0 + p->np; q++) if (Q[q].net != w->net) {      /* its other pads */
    double a = (p->rot & 1 ? Q[q].h : Q[q].w) / 2, b = (p->rot & 1 ? Q[q].w : Q[q].h) / 2;
    for (int k = 0; k < ns; k++) c += under(&s[k], (Box){Q[q].x - a, Q[q].y - b, Q[q].x + a, Q[q].y + b}, r * 0.6);
  }
  return c;
}
static double point_seg(double x, double y, const Seg *s) {
  double dx = s->x2 - s->x1, dy = s->y2 - s->y1, l = dx * dx + dy * dy, t = l > 0 ? fmax(0, fmin(1, ((x - s->x1) * dx + (y - s->y1) * dy) / l)) : 0;
  return hypot(x - s->x1 - t * dx, y - s->y1 - t * dy);
}
static double clash(const Seg *a, const Seg *b, double gap) { /* two strips that touch or cross */
#define T(p, q, x, y) (((q)->x2 - (q)->x1) * ((y) - (q)->y1) - ((q)->y2 - (q)->y1) * ((x) - (q)->x1))
  if (T(0, b, a->x1, a->y1) * T(0, b, a->x2, a->y2) < 0 && T(0, a, b->x1, b->y1) * T(0, a, b->x2, b->y2) < 0) return 4 + gap;
  double d = fmin(fmin(point_seg(a->x1, a->y1, b), point_seg(a->x2, a->y2, b)), fmin(point_seg(b->x1, b->y1, a), point_seg(b->x2, b->y2, a)));
  return ov(d, gap);
#undef T
}
static double wide(const int *mp, int tok, int all) {        /* everything about strips that has to do with the marked parts */
  static Seg *sg; static int *ns, *hit; double c = 0;
  if (!NW) return 0;
  if (!sg) { sg = xc((size_t)NW * STRIPS, sizeof *sg); ns = xc(NW, sizeof *ns); hit = xc(NW, sizeof *hit); }
  for (int i = 0; i < NW; i++) {
    hit[i] = all; for (int k = 0; k < W[i].n; k++) { int p = Q[W[i].pin[k]].part; if (p >= 0 && mp[p] == tok) hit[i] = 1; }
    ns[i] = strips(&W[i], &sg[i * STRIPS]);
  }
  for (int i = 0; i < NW; i++) {
    const Seg *s = &sg[i * STRIPS];
    for (int j = 0; j < NP; j++) if (hit[i] || mp[j] == tok) c += blocks(&W[i], s, ns[i], j);
    if (!hit[i]) continue;
    for (int j = 0; j < NB; j++) if (B[j].net != W[i].net && (B[j].side == 2 || B[j].side == W[i].side)) for (int k = 0; k < ns[i]; k++) c += under(&s[k], B[j].b, W[i].w / 2 + 0.2);
    for (int m = 0; m < NW; m++) if (m != i && !(hit[m] && m < i) && W[m].side == W[i].side && W[m].net != W[i].net)
      for (int k = 0; k < ns[i]; k++) for (int l = 0; l < ns[m]; l++) c += 1.5 * clash(&s[k], &sg[m * STRIPS + l], (W[i].w + W[m].w) / 2 + 0.2);
  }
  return Ww * c;
}

/* ---------- incremental evaluation of a change that touches some parts ---------- */
static int *mp, *mn, tok, *lp, nlp, *ln, nln;                 /* marks and lists of touched parts and nets */
static void touch(const Group *g) {
  for (int k = 0; k < g->n; k++) {
    int i = g->m[k]; if (mp[i] == tok) continue;
    mp[i] = tok; lp[nlp++] = i;
    for (int q = P[i].pin0; q < P[i].pin0 + P[i].np; q++) if (Q[q].net >= 0 && mn[Q[q].net] != tok) { mn[Q[q].net] = tok; ln[nln++] = Q[q].net; }
  }
}
static int stamp;
static double local_parts(double *hard) {
  double c = 0; *hard = 0; stamp++;
  for (int a = 0; a < nlp; a++) {
    int i = lp[a]; c += part_fixed(i, hard);
    for (int j = 0; j < NP; j++) if (j != i && (mp[j] != tok || j > i)) c += pair(i, j, hard);
    for (int k = rl0[i]; k < rl0[i + 1]; k++) if (R[rl[k]].mark != stamp) { R[rl[k]].mark = stamp; c += Wn * R[rl[k]].weight * near(&R[rl[k]]); }
    for (int k = al0[i]; k < al0[i + 1]; k++) if (A[al[k]].mark != stamp) { A[al[k]].mark = stamp; c += Wn * apart(&A[al[k]]); }
  }
  return c + wide(mp, tok, 0);
}
static double local_nets(void) {                             /* with trees that are up to date */
  double c = 0;
  for (int a = 0; a < nln; a++) {
    Net *n = &N[ln[a]];
    c += n->wire * n->weight + Wd * decap(n);
    if (n->kind) continue;
    for (int m = 0; m < NN; m++) {
      if (N[m].kind || m == ln[a] || (mn[m] == tok && m < ln[a])) continue;
      c += Wx * crossings(n, &N[m]);
    }
  }
  return c;
}
static double lift(double sign) {                            /* take the touched things off the congestion map, or put them back */
  double acc = 0;
  for (int a = 0; a < nln; a++) demand(&N[ln[a]], sign, &acc);
  for (int a = 0; a < nlp; a++) room(lp[a], sign, &acc);
  return acc;
}
static void fresh(void) { for (int a = 0; a < nln; a++) tree(&N[ln[a]]); }        /* the trees of all touched nets */
static void remap(void) {                                    /* everything anew, also against rounding */
  double acc = 0; memset(dem, 0, sizeof(double) * CGX * CGY);
  for (int i = 0; i < NN; i++) { tree(&N[i]); demand(&N[i], 1, &acc); }
  for (int i = 0; i < NP; i++) room(i, 1, &acc);
}

static void report(FILE *f, const char *tag) {
  double hard = 0, wire = 0, rail = 0, sum = 0, dc = 0, soft = 0, cong = 0, nr = 0, ap = 0, sh = 0, wd = Ww > 0 ? wide(mp, -1, 1) / Ww : 0; int cr = 0, al2 = 0;
  for (int i = 0; i < NP; i++) { soft += part_fixed(i, &hard); for (int j = 0; j < i; j++) soft += pair(i, j, &hard); }
  for (int i = 0; i < NP; i++) for (int j = 0; j < NP; j++) if (j != i && P[i].side == P[j].side) {
    double dx = fabs(P[i].x - P[j].x), dy = fabs(P[i].y - P[j].y), g = fmax(dx - hw(&P[i]) - hw(&P[j]), dy - hh(&P[i]) - hh(&P[j]));
    if (g < 1.6 && (dx < 1e-4 || dy < 1e-4) && P[i].big == P[j].big) { al2++; break; }
  }
  remap();
  for (int i = 0; i < NN; i++) { if (N[i].kind) rail += N[i].wire; else { wire += N[i].wire; if (N[i].weight > 1) sh += N[i].wire * (N[i].weight - 1); } sum += N[i].wire * N[i].weight; dc += decap(&N[i]); }
  for (int i = 0; i < NN; i++) if (!N[i].kind) for (int j = 0; j < i; j++) if (!N[j].kind) cr += crossings(&N[i], &N[j]);
  for (int i = 0; i < CGX * CGY; i++) { double u = ov(FILL * sup[i], dem[i]); cong += u * u; }
  for (int i = 0; i < NR; i++) nr += R[i].weight * near(&R[i]);
  for (int i = 0; i < NA; i++) ap += apart(&A[i]);
  fprintf(f, "{\"tag\": \"%s\", \"cost\": %.1f, \"wire\": %.1f, \"rail\": %.1f, \"short\": %.1f, \"crossings\": %d, \"decap\": %.1f, \"congestion\": %.2f, \"soft\": %.1f, \"near\": %.1f, \"wide\": %.1f, \"apart\": %.1f, \"aligned\": %d, \"parts\": %d, \"hard\": %.4f}\n",
          tag, sum + Wx * cr + Wd * dc + Wc * cong + soft + Wn * (nr + ap) + Ww * wd, wire, rail, sh, cr, dc, cong, soft, nr, wd, ap, al2, NP, hard);
}

/* ---------- reading ---------- */
#define RD(n, ...) do { if (fscanf(f, __VA_ARGS__) != (n)) die("cannot read the problem"); } while (0)
static void lists(int **first, int **list, int n, int (*uses)(int, int)) {     /* which entries belong to which part */
  *first = xc(NP + 1, sizeof(int)); int m = 0;
  for (int pass = 0; pass < 2; pass++) { m = 0; for (int i = 0; i < NP; i++) { (*first)[i] = m; for (int k = 0; k < n; k++) if (uses(k, i)) { if (pass) (*list)[m] = k; m++; } } (*first)[NP] = m; if (!pass) *list = xc(m, sizeof(int)); }
}
static int near_uses(int k, int i) { if (Q[R[k].pin].part == i) return 1; for (int t = 0; t < R[k].n; t++) if (Q[R[k].to[t]].part == i) return 1; return 0; }
static int apart_uses(int k, int i) { return A[k].a == i || A[k].b == i; }

static void read_problem(const char *path, const char *bin) {
  FILE *f = fopen(path, "r"); char s[64]; if (!f) die("cannot open the problem");
  RD(18, "%63s %d %d %lf %lf %lf %lf %lf %lf %lf %d %d %d %d %d %d %d %d", s, &NX, &NY, &GR, &X0, &Y0, &CX, &CY, &HARD, &SOFT, &NP, &NQ, &NN, &NG, &NR, &NA, &NW, &NB);
  if (strcmp(s, "KPL4")) die("not a file for this version of kpl");
  P = xc(NP, sizeof *P); Q = xc(NQ, sizeof *Q); N = xc(NN, sizeof *N); G = xc(NG, sizeof *G); R = xc(NR, sizeof *R); A = xc(NA, sizeof *A);
  for (int i = 0; i < NP; i++) {                             /* side x y rot  w h  big gap esc  back: x y w h */
    Part *p = &P[i];
    RD(13, "%d %lf %lf %d %lf %lf %d %lf %lf %lf %lf %lf %lf", &p->side, &p->x0, &p->y0, &p->rot0, &p->w, &p->h, &p->big, &p->gap, &p->esc, &p->bx, &p->by, &p->bw, &p->bh);
  }
  for (int i = 0; i < NN; i++) RD(2, "%d %lf", &N[i].kind, &N[i].weight);
  int last = -1;
  for (int i = 0; i < NQ; i++) {                             /* part net supply side  x y  w h; pins of one part stand together */
    Pin *q = &Q[i]; RD(8, "%d %d %d %d %lf %lf %lf %lf", &q->part, &q->net, &q->supply, &q->side, &q->lx, &q->ly, &q->w, &q->h);
    if (q->part >= NP || q->net >= NN) die("a pin of nothing");
    q->x = q->lx; q->y = q->ly;
    if (q->part >= 0) { if (q->part != last) P[q->part].pin0 = i; last = q->part; P[last].np++; }
    if (q->net >= 0) N[q->net].n++;
  }
  for (int i = 0; i < NN; i++) {
    N[i].pin = xc(N[i].n, sizeof(int)); N[i].ea = xc(N[i].n, sizeof(int)); N[i].eb = xc(N[i].n, sizeof(int)); N[i].n = 0;
    if (N[i].kind == 1) N[i].weight *= Wr;
  }
  for (int i = 0; i < NQ; i++) if (Q[i].net >= 0) { Net *n = &N[Q[i].net]; n->pin[n->n++] = i; }
  for (int i = 0; i < NG; i++) {
    RD(1, "%d", &G[i].n); if (G[i].n < 1 || G[i].n > 4) die("bad group");
    for (int k = 0; k < G[i].n; k++) { RD(4, "%d %d %d %d", &G[i].m[k], &G[i].sx[k], &G[i].sy[k], &G[i].d[k]); P[G[i].m[k]].grp = i; }
  }
  CGX = (int)ceil(NX * GR / CG); CGY = (int)ceil(NY * GR / CG); dem = xc(CGX * CGY, sizeof(double)); sup = xc(CGX * CGY, sizeof(double));
  for (int i = 0; i < CGX * CGY; i++) RD(1, "%lf", &sup[i]);
  for (int i = 0; i < NR; i++) {
    RD(4, "%d %lf %lf %d", &R[i].pin, &R[i].goal, &R[i].weight, &R[i].n); if (R[i].pin >= NQ || Q[R[i].pin].part < 0) die("bad near");
    R[i].to = xc(R[i].n, sizeof(int)); for (int t = 0; t < R[i].n; t++) { RD(1, "%d", &R[i].to[t]); if (R[i].to[t] >= NQ) die("bad near"); }
  }
  for (int i = 0; i < NA; i++) RD(7, "%d %d %lf %lf %lf %lf %lf", &A[i].a, &A[i].b, &A[i].goal, &A[i].x, &A[i].y, &A[i].w, &A[i].h);
  W = xc(NW, sizeof *W); B = xc(NB, sizeof *B);
  for (int i = 0; i < NW; i++) {                             /* width side n pins */
    RD(3, "%lf %d %d", &W[i].w, &W[i].side, &W[i].n); if (W[i].n < 2 || W[i].n > STRIPS + 1) die("bad wide net");
    W[i].pin = xc(W[i].n, sizeof(int)); for (int k = 0; k < W[i].n; k++) { RD(1, "%d", &W[i].pin[k]); if (W[i].pin[k] >= NQ) die("bad wide net"); }
    W[i].net = Q[W[i].pin[0]].net;
  }
  for (int i = 0; i < NB; i++) RD(6, "%d %d %lf %lf %lf %lf", &B[i].side, &B[i].net, &B[i].b.x1, &B[i].b.y1, &B[i].b.x2, &B[i].b.y2);
  fclose(f);
  lists(&rl0, &rl, NR, near_uses); lists(&al0, &al, NA, apart_uses);
  f = fopen(bin, "rb"); if (!f) die("cannot read the masks");
  unsigned char *b = xc((size_t)NX * NY, 1);
  for (int m = 0; m < 4; m++) {
    int *s2 = xc((size_t)(NX + 1) * (NY + 1), sizeof(int)), w = NX + 1;
    if (fread(b, 1, (size_t)NX * NY, f) != (size_t)NX * NY) die("short mask");
    for (int j = 0; j < NY; j++) for (int i = 0; i < NX; i++) s2[(j + 1) * w + i + 1] = b[j * NX + i] + s2[j * w + i + 1] + s2[(j + 1) * w + i] - s2[j * w + i];
    if (m < 2) sat[m] = s2; else sat2[m - 2] = s2;
  }
  free(b); fclose(f);
}

/* ---------- moves ---------- */
typedef struct { int g, r, d[4]; double x, y; } Saved;        /* a group before the move */
static Saved *old, *neu; static int nold, *mg, gtok;
static void keep(int g) {
  if (mg[g] == gtok) return;
  mg[g] = gtok; Saved *s = &old[nold++]; Part *p = &P[G[g].m[0]];
  s->g = g; s->x = p->x; s->y = p->y; s->r = p->rot; memcpy(s->d, G[g].d, sizeof s->d); touch(&G[g]);
}
static void restore(const Saved *s) { for (int i = 0; i < nold; i++) { Group *g = &G[s[i].g]; memcpy(g->d, s[i].d, sizeof g->d); setgroup(g, s[i].x, s[i].y, s[i].r); } }
static double hard_of(const Group *g, int all) {             /* all: also against the small parts */
  double h = 0; for (int k = 0; k < g->n; k++) { part_fixed(g->m[k], &h); for (int j = 0; j < NP; j++) if (j != g->m[k] && (all || P[j].big)) pair(g->m[k], j, &h); }
  return h;
}
static int tidy(void) {                                      /* what still touches something goes to the nearest free place, large parts first */
  int stuck = 0, all = 0;
  for (int big = 1; big >= 0; big--, all += stuck) for (int pass = 0; pass < 3; pass++) {
    stuck = 0;
    for (int i = 0; i < NG; i++) {
      if (P[G[i].m[0]].big != big || hard_of(&G[i], !big) <= 1e-9) continue;
      Part *p = &P[G[i].m[0]]; double ox = p->x, oy = p->y, step = big ? 0.1 : 0.05; int or = p->rot, ok = 0;
      for (double rad = step; rad < 15 && !ok; rad += step) {
        int n = (int)(6.3 * rad / (2 * step)) + 4;
        for (int t = 0; t < n * 2 && !ok; t++) { setgroup(&G[i], ox + rad * cos(6.2832 * (t / 2) / n), oy + rad * sin(6.2832 * (t / 2) / n), or + (t & 1)); ok = hard_of(&G[i], !big) <= 1e-9; }
      }
      if (!ok) { setgroup(&G[i], ox, oy, or); stuck++; }
    }
  }
  return all;
}
static int attached(int g, int big, double reach) {          /* the member of g that stands next to this large part, or -1 */
  const Part *b = &P[big];
  for (int k = 0; k < G[g].n; k++) {
    const Part *p = &P[G[g].m[k]];
    double gx = fabs(p->x - b->x) - hw(b) - hw(p), gy = fabs(p->y - b->y) - hh(b) - hh(p);
    if (gx < reach && gy < reach && G[g].m[k] != big) return k;
  }
  return -1;
}
static int tied(int i, int j) {                              /* do they share a net that has to be short? */
  for (int a = P[i].pin0; a < P[i].pin0 + P[i].np; a++) if (Q[a].net >= 0 && N[Q[a].net].kind == 0 && N[Q[a].net].weight > 1.5)
    for (int b = P[j].pin0; b < P[j].pin0 + P[j].np; b++) if (Q[b].net == Q[a].net) return 1;
  return 0;
}
static int astray(void) {                                    /* has one of the groups that just moved left the board, with nothing to pull it back? */
  for (int i = 0; i < nold; i++) if (loose[old[i].g]) { const Part *p = &P[G[old[i].g].m[0]]; if (p->x < X0 || p->y < Y0 || p->x > X0 + NX * GR || p->y > Y0 + NY * GR) return 1; }
  return 0;
}
typedef struct { int g, k; double dx, dy; } Mate;            /* a group that comes along: which member, and where it stands */
static Mate *mate; static int nmate;
static void enlist(int leader, int big) {                    /* small parts next to a large one, and large ones tied to it, with theirs */
  nmate = 0;
  int q[3] = {big, -1, -1}, nq = 1;
  for (int c = 0; c < nq; c++) for (int j = 0; j < NG; j++) {
    int k, large = P[G[j].m[0]].big; if (j == leader || mg[j] == gtok || (k = attached(j, q[c], large ? 2.5 : 1.5)) < 0) continue;
    int m = G[j].m[k];
    if (large && !(tied(q[c], m) && rnd() < 0.8)) continue;
    if (!large && rnd() < 0.1) continue;
    keep(j); mate[nmate++] = (Mate){j, k, P[m].x - P[big].x, P[m].y - P[big].y};
    if (large && nq < 3) q[nq++] = m;
  }
}
static void follow(int big, int turn) {                      /* the mates take their old place next to the large part, turned with it */
  int c = C4[turn & 3], s = S4[turn & 3];
  for (int i = 0; i < nmate; i++) {
    Group *g = &G[mate[i].g]; int k = mate[i].k, sx = g->sx[k], sy = g->sy[k];
    double x = P[big].x + mate[i].dx * c + mate[i].dy * s, y = P[big].y + mate[i].dy * c - mate[i].dx * s;
    setgroup(g, sx < 0 ? 2 * CX - x : x, sy < 0 ? 2 * CY - y : y, P[g->m[0]].rot + turn * sx * sy + 8);
  }
}

int main(int argc, char **argv) {
  static const struct { const char *name; double *v; } W[] = {{"cross", &Wx}, {"decap", &Wd}, {"cong", &Wc}, {"rail", &Wr}, {"align", &Wa}, {"row", &Wb}, {"soft", &Ws}, {"near", &Wn}, {"wide", &Ww},
    {"escape", &We}, {"via", &WV}, {"spread", &Wq}, {"room", &VD}, {"fill", &FILL}, {"pitch", &PITCH}, {"reach", &REACH}, {"overlap", &Wo}};
  if (argc < 4) die("usage: kpl PROBLEM FIXED_BIN POSES_OUT [options]");
  long moves = 200000; int given = 0; const char *first = NULL; double t1 = 0.02, t0 = 0;
  for (int i = 4; i < argc; i += 2) {
    char *v = i + 1 < argc ? argv[i + 1] : ""; double x = 0; char k[32];
    if (!strcmp(argv[i], "--moves")) moves = atol(v);
    else if (!strcmp(argv[i], "--seed")) { rs ^= (unsigned long long)atol(v) * 0x9E3779B97F4A7C15ULL; for (int j = 0; j < 20; j++) rnd(); }
    else if (!strcmp(argv[i], "--start")) given = !strcmp(v, "given");
    else if (!strcmp(argv[i], "--large")) first = v;           /* places of the large parts, from a run without the small ones */
    else if (!strcmp(argv[i], "--t0")) t0 = atof(v);
    else if (!strcmp(argv[i], "--w")) {
      if (sscanf(v, "%31[a-z]=%lf", k, &x) != 2) die("bad --w");
      size_t n = sizeof W / sizeof *W, j = 0; while (j < n && strcmp(k, W[j].name)) j++;
      if (j == n) die("unknown weight");
      *W[j].v = x;
    } else die("unknown option");
  }
  read_problem(argv[1], argv[2]);
  mp = xc(NP, sizeof(int)); mn = xc(NN, sizeof(int)); ln = xc(NN, sizeof(int)); lp = xc(NP, sizeof(int)); mg = xc(NG, sizeof(int)); old = xc(NG, sizeof *old); neu = xc(NG, sizeof *neu); mate = xc(NG, sizeof *mate);
  int *bigs = xc(NG, sizeof(int)), nbig = 0; loose = xc(NG, sizeof(int));
  for (int i = 0; i < NG; i++) {
    loose[i] = 1;
    for (int k = 0; k < G[i].n; k++) { const Part *p = &P[G[i].m[k]]; for (int q = p->pin0; q < p->pin0 + p->np; q++) if (Q[q].net >= 0 && N[Q[q].net].n > 1 && N[Q[q].net].kind != 2) loose[i] = 0; }
  }
  for (int i = 0; i < NG; i++) if (P[G[i].m[0]].big) bigs[nbig++] = i;
  for (int i = 0; i < NP; i++) setpose(i, P[i].x0, P[i].y0, P[i].rot0);
  report(stdout, "input");
  if (first) {
    FILE *f = fopen(first, "r"); double x, y; int r; if (!f) die("cannot open the places of the large parts");
    for (int i = 0; i < NP; i++) if (P[i].big) { RD(3, "%lf %lf %d", &x, &y, &r); setpose(i, x, y, r); }
    fclose(f);
    for (int i = 0; i < nbig; i++) {                          /* which members stand half a turn from the mirror image */
      Group *g = &G[bigs[i]]; Part *p = &P[g->m[0]]; int want[4]; for (int k = 0; k < g->n; k++) { want[k] = P[g->m[k]].rot; g->d[k] = 0; }
      setgroup(g, p->x, p->y, p->rot); for (int k = 0; k < g->n; k++) g->d[k] = P[g->m[k]].rot != want[k];
      setgroup(g, p->x, p->y, p->rot);
    }
  }
  double wid = NX * GR, hei = NY * GR;
  if (moves > 0 && !given) for (int i = 0; i < NG; i++) {     /* anywhere in the quadrant of the group's first member, not blocked */
    Part *p = &P[G[i].m[0]]; int mx = 0, my = 0; if (first && p->big) continue;
    for (int k = 0; k < G[i].n; k++) { mx |= G[i].sx[k] < 0; my |= G[i].sy[k] < 0; }
    for (int t = 0; t < 4000; t++) {
      double x = X0 + rnd() * wid, y = Y0 + rnd() * hei, h = 0;
      if (mx && (x > CX) != (p->x0 > CX)) x = 2 * CX - x;
      if (my && (y > CY) != (p->y0 > CY)) y = 2 * CY - y;
      for (int k = 0; k < G[i].n; k++) G[i].d[k] = k ? ri(2) : 0;
      setgroup(&G[i], x, y, ri(4));
      for (int k = 0; k < G[i].n; k++) part_fixed(G[i].m[k], &h);
      if (h == 0) break;
    }
  }
  if (moves > 0) report(stdout, "start");
  if (t0 <= 0) t0 = given ? 1.5 : first ? 4 : 12;
  long took = 0, tookbig = 0, trybig = 0, main_ = moves * 6 / 7; int stuck = 0;
  for (long it = 0; it < moves; it++) {
    if (it == main_) { tidy(); remap(); }                    /* the last part only polishes a placement without overlaps */
    double u = it < main_ ? (double)it / main_ : 0.8 + 0.2 * (it - main_) / (moves - main_), T = t0 * pow(t1 / t0, u), lam = 3 * pow(Wo / 3 * 20, u), range = fmax(0.15, (given ? 4 : 18) * pow(1 - u, 1.6));
    int wantbig = nbig && rnd() < 0.35, a = wantbig ? bigs[ri(nbig)] : ri(NG), b = -1; Group *g = &G[a]; Part *p = &P[g->m[0]];
    if (first && p->big) range = fmin(range, 2);              /* those are about right */
    double ox = p->x, oy = p->y, x = ox, y = oy, h0, h1, cg = 0; int r = p->rot, or = r, fl = 0, crowd = 0;
    double k = rnd();
    if (k < 0.42) {
      x += (rnd() * 2 - 1) * range; y += (rnd() * 2 - 1) * range;
      if (p->big) crowd = rnd() < 0.6;
      if (rnd() < 0.2) r = ri(4);
    } else if (k < 0.54) { r = (r + 1 + ri(3)) & 3; if (p->big) crowd = rnd() < 0.5; }
    else if (k < 0.62 && g->n > 1) fl = 1 + ri(g->n - 1);
    else if (k < 0.78) {                                    /* next to a pin of the same net */
      int f = rl0[g->m[0]], e = rl0[g->m[0] + 1]; const Pin *q, *t; double reach = 2;
      if (f < e && rnd() < 0.6) {                           /* one it has to be near to */
        Near *w = &R[rl[f + ri(e - f)]]; q = &Q[w->pin]; t = &Q[w->to[ri(w->n)]]; reach = w->goal;
        if (q->part != g->m[0]) { const Pin *z = q; q = t; t = z; }
        if (q->part != g->m[0]) continue;
      } else {
        q = &Q[p->pin0 + ri(p->np)]; if (q->net < 0 || N[q->net].kind == 2) q = &Q[p->pin0 + ri(p->np)];
        if (q->net < 0 || N[q->net].n < 2) continue;
        Net *n = &N[q->net]; t = &Q[n->pin[ri(n->n)]]; if (t->part == g->m[0] || (n->kind == 1 && t->supply != 1)) continue;
      }
      if (p->big) reach += fmax(hw(p), hh(p));
      x = ox + t->x - q->x + (rnd() * 2 - 1) * reach; y = oy + t->y - q->y + (rnd() * 2 - 1) * reach; if (rnd() < 0.5) r = ri(4);
    } else if (k < 0.90) {                                  /* line up with, or stand beside, a neighbour of the same kind */
      int best = -1; double bd = p->big ? 200 : 25;
      for (int j = 0; j < NP; j++) if (P[j].side == p->side && P[j].grp != a && P[j].big == p->big) {
        double d = (P[j].x - ox) * (P[j].x - ox) + (P[j].y - oy) * (P[j].y - oy); if (d < bd && rnd() < 0.6) { bd = d; best = j; }
      }
      if (best < 0) continue;
      Part *q = &P[best]; double off = p->big ? HARD + rnd() * SOFT : SOFT;
      if (!p->big) r = q->rot + 2 * ri(2);
      double pw = r & 1 ? p->h : p->w, ph = r & 1 ? p->w : p->h;
      if (rnd() < 0.5) { x = q->x; if (rnd() < 0.5) y = q->y + (oy > q->y ? 1 : -1) * (hh(q) + ph / 2 + off); }
      else { y = q->y; if (rnd() < 0.5) x = q->x + (ox > q->x ? 1 : -1) * (hw(q) + pw / 2 + off); }
    } else {                                                /* change places with a group of the same shape, or nearly so if large */
      b = wantbig ? bigs[ri(nbig)] : ri(NG); Part *q = &P[G[b].m[0]]; double tol = p->big ? 2.5 : 0.01;
      if (b == a || G[b].n != g->n || q->side != p->side || q->big != p->big || fabs(q->w - p->w) > tol || fabs(q->h - p->h) > tol) continue;
    }
    tok++; gtok++; nlp = nln = nold = 0; keep(a); if (b >= 0) keep(b);
    nmate = 0; if (crowd) enlist(a, g->m[0]);
    double p0 = local_parts(&h0), n0 = local_nets(), limit = -T * log(rnd() + 1e-300);
    if (b >= 0) { Part *q = &P[G[b].m[0]]; double hx = q->x, hy = q->y; int hr = q->rot; setgroup(g, hx, hy, hr); setgroup(&G[b], ox, oy, or); }
    else { if (fl > 0) g->d[fl] ^= 1; setgroup(g, x, y, r); follow(g->m[0], (r - or) & 3); }
    if (p->big) trybig++;
    if (astray()) { restore(old); continue; }
    double d = local_parts(&h1) - p0 + lam * (h1 - h0);
    if (d - 0.6 * n0 > limit || (it >= main_ && h1 > h0 + 1e-9)) { restore(old); continue; }     /* overlaps: no wire can make up for that */
    for (int q = 0; q < nold; q++) { Saved *w = &neu[q]; *w = old[q]; Part *z = &P[G[w->g].m[0]]; w->x = z->x; w->y = z->y; w->r = z->rot; memcpy(w->d, G[w->g].d, sizeof w->d); }
    restore(old); cg += lift(-1);
    restore(neu); fresh(); cg += lift(1);
    d += local_nets() - n0 + Wc * cg;
    if (d <= limit) { took++; if (p->big) tookbig++; if (took % 5000 == 0) remap(); continue; }
    lift(-1); restore(old); fresh(); lift(1);
  }
  if (moves > 0) stuck = tidy();
  if (moves > 0) { report(stdout, "placed"); fprintf(stderr, "accepted %ld of %ld (large %ld of %ld), stuck %d\n", took, moves, tookbig, trybig, stuck); }
  FILE *f = fopen(argv[3], "w"); if (!f) die("cannot write");
  for (int i = 0; i < NP; i++) fprintf(f, "%.6f %.6f %d\n", P[i].x, P[i].y, P[i].rot);
  fclose(f); return 0;
}
