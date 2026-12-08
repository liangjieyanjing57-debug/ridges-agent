// Maximum-clique local search in the style of DLS-MC (Pullan & Hoos 2006), with bitset adjacency.
// Usage: dlsmc <edgefile> <seconds> <seed> <penalty_delay>
// edgefile: "n m" then m lines "u v" (0-based). Prints the best size, when it was first reached,
// and how many distinct cliques of that size were seen (the room for the subnet's uniqueness score).
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define MAXN 1024
#define WORDS ((MAXN + 63) / 64)
static uint64_t adj[MAXN][WORDS];
static int n;
static int inC[MAXN], miss[MAXN], pen[MAXN], posC[MAXN], C[MAXN], csize, tabu[MAXN], phase = 1;
static int best[MAXN], bestsize;
static uint64_t key[MAXN], seen[4096];
static int nseen;
static uint64_t rs = 88172645463325252ULL;

static inline uint64_t rnd(void) { rs ^= rs << 13; rs ^= rs >> 7; rs ^= rs << 17; return rs; }
static inline int isadj(int a, int b) { return (int)((adj[a][b >> 6] >> (b & 63)) & 1ULL); }
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }

static void addv(int v) {
    inC[v] = 1; posC[v] = csize; C[csize++] = v;
    for (int u = 0; u < n; u++) if (u != v && !isadj(u, v)) miss[u]++;
}
static void remv(int v) {
    inC[v] = 0; int p = posC[v]; C[p] = C[--csize]; posC[C[p]] = p;
    for (int u = 0; u < n; u++) if (u != v && !isadj(u, v)) miss[u]--;
}
static void clearC(void) { while (csize) remv(C[csize - 1]); }

// pick a vertex outside C with miss == want and minimum penalty (random ties), excluding `banned`
static int pick(int want, int banned) {
    int bestv = -1, bestp = 1 << 30, ties = 0;
    for (int u = 0; u < n; u++) {
        if (inC[u] || miss[u] != want || u == banned || tabu[u] == phase) continue;
        if (pen[u] < bestp) { bestp = pen[u]; bestv = u; ties = 1; }
        else if (pen[u] == bestp && (rnd() % (++ties)) == 0) bestv = u;
    }
    return bestv;
}

static void record(double t0, double *tbest) {
    if (csize > bestsize) {
        bestsize = csize; memcpy(best, C, sizeof(int) * csize); *tbest = now() - t0; nseen = 0;
    }
    if (csize == bestsize) {
        uint64_t h = 0; for (int i = 0; i < csize; i++) h ^= key[C[i]];
        for (int i = 0; i < nseen; i++) if (seen[i] == h) return;
        if (nseen < 4096) seen[nseen++] = h;
    }
}

int main(int argc, char **argv) {
    if (argc < 5) { fprintf(stderr, "usage: dlsmc edges seconds seed pd\n"); return 2; }
    FILE *f = fopen(argv[1], "r"); int m;
    if (!f || fscanf(f, "%d %d", &n, &m) != 2 || n > MAXN) { fprintf(stderr, "bad input\n"); return 2; }
    for (int i = 0; i < m; i++) { int a, b; if (fscanf(f, "%d %d", &a, &b) != 2) return 2;
        adj[a][b >> 6] |= 1ULL << (b & 63); adj[b][a >> 6] |= 1ULL << (a & 63); }
    fclose(f);
    double limit = atof(argv[2]); rs ^= (uint64_t)atoll(argv[3]) * 0x9E3779B97F4A7C15ULL; int pd = atoi(argv[4]);
    for (int i = 0; i < n; i++) key[i] = rnd();
    double t0 = now(), tbest = 0; long steps = 0; int updates = 0, lastadded = -1;
    addv((int)(rnd() % n)); lastadded = C[0];
    while (now() - t0 < limit) {
        // expand, then walk the plateau by one-for-one swaps
        int startC[MAXN], startN = csize; memcpy(startC, C, sizeof(int) * csize);
        int lastremoved = -1, plateau = 0;
        phase++;  // a vertex removed in this phase may not come back in it (no cycling)
        for (;;) {
            int v = pick(0, -1);
            if (v >= 0) { addv(v); lastadded = v; record(t0, &tbest); steps++; continue; }
            v = pick(1, lastremoved);
            if (v < 0) break;
            int w = -1; for (int i = 0; i < csize; i++) if (!isadj(v, C[i])) { w = C[i]; break; }
            remv(w); tabu[w] = phase; addv(v); lastadded = v; lastremoved = w; steps++;
            if (++plateau > 100) break;
            record(t0, &tbest);
            int overlap = 0; for (int i = 0; i < startN; i++) if (inC[startC[i]]) { overlap = 1; break; }
            if (!overlap) break;
            if ((steps & 1023) == 0 && now() - t0 >= limit) break;
        }
        // penalties: raise those in the clique, decay all every pd updates
        for (int i = 0; i < csize; i++) pen[C[i]]++;
        if (++updates % pd == 0) for (int u = 0; u < n; u++) if (pen[u] > 0) pen[u]--;
        // perturb
        if (pd > 1) { clearC(); addv(lastadded); }
        else { int v = (int)(rnd() % n); if (!inC[v]) { for (int i = csize - 1; i >= 0; i--) if (!isadj(v, C[i])) remv(C[i]); addv(v); lastadded = v; } }
    }
    // verify the best is a clique
    for (int i = 0; i < bestsize; i++) for (int j = i + 1; j < bestsize; j++)
        if (!isadj(best[i], best[j])) { printf("INVALID\n"); return 1; }
    printf("best=%d first_at=%.2fs distinct_best=%d steps=%ld\n", bestsize, tbest, nseen, steps);
    return 0;
}
