/* The inner loop of psx/cpu.py in C. cpu.py is the reference: behaviour here
 * must match it exactly (tests/test_native_cpu.py). Anything needing Python -
 * a hook, a captured RTPS - returns to the caller, which resumes afterwards. */
#include <stdint.h>
#include <string.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

#define VERSION 1
#define RAM_SIZE 0x800000u
#define SCRATCH 0x1F800000u
#define SCRATCH_SIZE 0x400u
#define STOP 0xFFFFFFF0u
#define GPU_STATUS 0x1F801814u
#define GPU_READY 0x1C000000u
#define CAPTURE_DEPTH 1000
#define CAPTURE_NCLIP 0x10000

enum { DONE, BUDGET, HOOK, BADJUMP, BREAK, SPECIAL, OPCODE, GTE_PYTHON };

typedef struct {
    uint32_t r[32], hi, lo, cop0[32], d[32], c[32];
    uint32_t pc, npc, word, cur;
    int64_t steps, budget;
    uint32_t unmapped, skip_hook, capture, watch, watch_hit, pad;
    uint8_t *ram, *scratch, *hooked;   /* hooked: a byte per RAM word */
} State;

EXPORT int r3000_version(void) { return VERSION; }
EXPORT int r3000_state_size(void) { return (int)sizeof(State); }

static uint8_t *where(State *s, uint32_t address, uint32_t size)
{
    uint32_t a = address & 0x1FFFFFFF;
    if (a < RAM_SIZE)
        return a + size <= RAM_SIZE ? s->ram + a : 0;
    if (a - SCRATCH < SCRATCH_SIZE)
        return a - SCRATCH + size <= SCRATCH_SIZE ? s->scratch + (a - SCRATCH) : 0;
    s->unmapped++;
    return 0;
}

static uint32_t rd_mem(State *s, uint32_t address, uint32_t size)
{
    uint32_t a = address & 0x1FFFFFFF, v = 0;
    uint8_t *p;
    if (a + size <= RAM_SIZE) {
        memcpy(&v, s->ram + a, size);
        return v;
    }
    if (s->watch && a - (s->watch & 0x1FFFFFFF) < 2)
        s->watch_hit = 1;
    p = where(s, address, size);
    if (!p)
        return a == GPU_STATUS ? GPU_READY : 0;
    memcpy(&v, p, size);
    return v;
}

static void wr_mem(State *s, uint32_t address, uint32_t size, uint32_t value)
{
    uint32_t a = address & 0x1FFFFFFF;
    uint8_t *p = a + size <= RAM_SIZE ? s->ram + a : where(s, address, size);
    if (p)
        memcpy(p, &value, size);
}

/* ---- GTE ---------------------------------------------------------------- */

#define S16(v) ((int64_t)(int16_t)(v))
#define S32(v) ((int64_t)(int32_t)(v))

static int64_t clamp(int64_t v, int64_t lo, int64_t hi)
{
    return v < lo ? lo : v > hi ? hi : v;
}

static uint32_t gte_read(State *s, uint32_t n)
{
    uint32_t *d = s->d;
    switch (n) {
    case 1: case 3: case 5: case 8: case 9: case 10: case 11:
        return (uint32_t)S16(d[n]);
    case 7: case 16: case 17: case 18: case 19:
        return d[n] & 0xFFFF;
    case 15:
        return d[14];
    case 28: case 29: {
        uint32_t out = 0;
        for (int k = 0; k < 3; k++)
            out |= (uint32_t)clamp(S16(d[9 + k]) >> 7, 0, 0x1F) << (5 * k);
        return out;
    }
    }
    return d[n];
}

static void gte_write(State *s, uint32_t n, uint32_t v)
{
    uint32_t *d = s->d;
    if (n == 15) {
        d[12] = d[13]; d[13] = d[14]; d[14] = v;
    } else if (n == 30) {
        uint32_t value = v & 0x80000000u ? ~v : v, bits = 0;
        d[30] = v;
        while (value) { value >>= 1; bits++; }
        d[31] = 32 - bits;
    } else if (n == 28) {
        d[9] = (v & 0x1F) << 7;
        d[10] = ((v >> 5) & 0x1F) << 7;
        d[11] = ((v >> 10) & 0x1F) << 7;
    } else if (n != 29 && n != 31) {
        d[n] = v;
    }
}

static uint32_t gte_read_ctrl(State *s, uint32_t n)
{
    switch (n) {
    case 4: case 12: case 20: case 26: case 27: case 29: case 30:
        return (uint32_t)S16(s->c[n]);
    }
    return s->c[n];
}

static void matrix(State *s, int which, int64_t m[3][3])
{
    uint32_t *w = s->c + (which == 1 ? 8 : which == 2 ? 16 : 0);
    m[0][0] = S16(w[0]); m[0][1] = S16(w[0] >> 16); m[0][2] = S16(w[1]);
    m[1][0] = S16(w[1] >> 16); m[1][1] = S16(w[2]); m[1][2] = S16(w[2] >> 16);
    m[2][0] = S16(w[3]); m[2][1] = S16(w[3] >> 16); m[2][2] = S16(w[4]);
}

static void vector(State *s, int which, int64_t v[3])
{
    uint32_t *d = s->d;
    if (which == 3) {
        v[0] = S16(d[9]); v[1] = S16(d[10]); v[2] = S16(d[11]);
        return;
    }
    v[0] = S16(d[which * 2]); v[1] = S16(d[which * 2] >> 16);
    v[2] = S16(d[which * 2 + 1]);
}

static void translation(State *s, int which, int64_t t[3])
{
    int base = which == 0 ? 5 : which == 1 ? 13 : 21;
    for (int k = 0; k < 3; k++)
        t[k] = which < 3 ? S32(s->c[base + k]) : 0;
}

static void set_mac_ir(State *s, const int64_t mac[3], int lm)
{
    for (int k = 0; k < 3; k++) {
        s->d[25 + k] = (uint32_t)mac[k];
        s->d[9 + k] = (uint32_t)clamp(mac[k], lm ? 0 : -0x8000, 0x7FFF);
    }
}

static void push_rgb(State *s)
{
    s->d[20] = s->d[21]; s->d[21] = s->d[22]; s->d[22] = s->d[6];
}

/* Fade `base` (4.12 colour) toward the far colour by IR0, and push it. */
static void depth_cue(State *s, const int64_t base[3], int sf, int lm)
{
    uint32_t *d = s->d, *c = s->c, rgb = d[6] & 0xFF000000u;
    int64_t ir0 = S16(d[8]), mac[3];
    for (int k = 0; k < 3; k++) {
        int64_t ir = ((int64_t)S32(c[21 + k]) * 0x1000 - base[k]) >> sf;
        if (ir < -0x8000) ir = -0x8000;
        if (ir > 0x7FFF) ir = 0x7FFF;
        mac[k] = (ir * ir0 + base[k]) >> sf;
        int64_t v = mac[k] >> 4;
        rgb |= (uint32_t)(v < 0 ? 0 : v > 255 ? 255 : v) << (8 * k);
    }
    set_mac_ir(s, mac, lm);
    d[20] = d[21]; d[21] = d[22]; d[22] = rgb;
}

static void rtp(State *s, int v, int sf, int lm, int64_t m[3][3], const int64_t tr[3])
{
    uint32_t *d = s->d, *c = s->c;
    int64_t vec[3], mac[3], z, h, q, mac0;
    vector(s, v, vec);
    for (int k = 0; k < 3; k++)
        mac[k] = (tr[k] * 0x1000 + m[k][0] * vec[0] + m[k][1] * vec[1]
                  + m[k][2] * vec[2]) >> sf;
    set_mac_ir(s, mac, lm);
    z = clamp(sf == 0 ? mac[2] >> 12 : mac[2], 0, 0xFFFF);
    d[16] = d[17]; d[17] = d[18]; d[18] = d[19];
    d[19] = (uint32_t)z;
    h = c[26] & 0xFFFF;
    q = z > h / 2 ? h * 0x10000 / z : 0x1FFFF;
    if (q > 0x1FFFF) q = 0x1FFFF;
    d[12] = d[13]; d[13] = d[14];
    d[14] = (uint32_t)(clamp((S32(c[24]) + S16(d[9]) * q) >> 16, -0x400, 0x3FF) & 0xFFFF)
          | (uint32_t)(clamp((S32(c[25]) + S16(d[10]) * q) >> 16, -0x400, 0x3FF) & 0xFFFF) << 16;
    mac0 = S16(c[27]) * q + S32(c[28]);
    d[24] = (uint32_t)mac0;
    d[8] = (uint32_t)clamp(mac0 >> 12, 0, 0x1000);
}

/* 0 when the command is left for Python (a captured RTPS / RTPT). */
static int gte_command(State *s, uint32_t word)
{
    uint32_t cmd = word & 0x3F, *d = s->d, *c = s->c;
    int sf = word & (1u << 19) ? 12 : 0, lm = (word >> 10) & 1;
    int64_t m[3][3], vec[3], tr[3], mac[3], mac0, ir0;
    if (s->capture && (cmd == 0x01 || cmd == 0x30))
        return 0;
    c[31] = 0;
    switch (cmd) {
    case 0x12:                                              /* MVMVA */
        matrix(s, (word >> 17) & 3, m);
        vector(s, (word >> 15) & 3, vec);
        translation(s, (word >> 13) & 3, tr);
        for (int k = 0; k < 3; k++)
            mac[k] = (tr[k] * 0x1000 + m[k][0] * vec[0] + m[k][1] * vec[1]
                      + m[k][2] * vec[2]) >> sf;
        set_mac_ir(s, mac, lm);
        break;
    case 0x3D:                                              /* GPF */
        ir0 = S16(d[8]);
        for (int k = 0; k < 3; k++) mac[k] = (ir0 * S16(d[9 + k])) >> sf;
        set_mac_ir(s, mac, lm);
        push_rgb(s);
        break;
    case 0x3E:                                              /* GPL */
        ir0 = S16(d[8]);
        for (int k = 0; k < 3; k++)
            mac[k] = (S32(d[25 + k]) * ((int64_t)1 << sf) + ir0 * S16(d[9 + k])) >> sf;
        set_mac_ir(s, mac, lm);
        push_rgb(s);
        break;
    case 0x28:                                              /* SQR */
        for (int k = 0; k < 3; k++) mac[k] = (S16(d[9 + k]) * S16(d[9 + k])) >> sf;
        set_mac_ir(s, mac, lm);
        break;
    case 0x0C:                                              /* OP */
        matrix(s, 0, m);
        vector(s, 3, vec);
        mac[0] = (m[1][1] * vec[2] - m[2][2] * vec[1]) >> sf;
        mac[1] = (m[2][2] * vec[0] - m[0][0] * vec[2]) >> sf;
        mac[2] = (m[0][0] * vec[1] - m[1][1] * vec[0]) >> sf;
        set_mac_ir(s, mac, lm);
        break;
    case 0x01: case 0x30:                                   /* RTPS / RTPT */
        matrix(s, 0, m);
        translation(s, 0, tr);
        for (int v = 0; v < (cmd == 0x01 ? 1 : 3); v++)
            rtp(s, v, sf, lm, m, tr);
        break;
    case 0x06: {                                            /* NCLIP */
        int64_t x[3], y[3];
        if (s->capture) { d[24] = CAPTURE_NCLIP; break; }
        for (int k = 0; k < 3; k++) { x[k] = S16(d[12 + k]); y[k] = S16(d[12 + k] >> 16); }
        d[24] = (uint32_t)(x[0] * y[1] + x[1] * y[2] + x[2] * y[0]
                           - x[0] * y[2] - x[1] * y[0] - x[2] * y[1]);
        break;
    }
    case 0x2D: case 0x2E:                                   /* AVSZ3 / AVSZ4 */
        if (s->capture) {
            d[7] = CAPTURE_DEPTH >> 2;
            d[24] = d[7] << 12;
            break;
        }
        if (cmd == 0x2D)
            mac0 = S16(c[29]) * (int64_t)((d[17] & 0xFFFF) + (d[18] & 0xFFFF) + (d[19] & 0xFFFF));
        else
            mac0 = S16(c[30]) * (int64_t)((d[16] & 0xFFFF) + (d[17] & 0xFFFF)
                                          + (d[18] & 0xFFFF) + (d[19] & 0xFFFF));
        d[24] = (uint32_t)mac0;
        d[7] = (uint32_t)clamp(mac0 >> 12, 0, 0xFFFF);
        break;
    case 0x10: case 0x2A:                                   /* DPCS / DPCT */
        for (int n = 0; n < (cmd == 0x10 ? 1 : 3); n++) {
            uint32_t rgb = cmd == 0x10 ? d[6] : d[20];
            for (int k = 0; k < 3; k++) vec[k] = (int64_t)((rgb >> (8 * k)) & 0xFF) << 16;
            depth_cue(s, vec, sf, lm);
        }
        break;
    case 0x11:                                              /* INTPL */
        for (int k = 0; k < 3; k++) vec[k] = (int64_t)S16(d[9 + k]) * 0x1000;
        depth_cue(s, vec, sf, lm);
        break;
    default:                                                /* lit colour ops */
        push_rgb(s);
    }
    return 1;
}

/* ---- CPU ---------------------------------------------------------------- */

EXPORT int r3000_run(State *s)
{
    uint32_t *r = s->r, pc = s->pc, npc = s->npc, word = 0, cur = s->cur;
    int64_t steps = s->steps;
    int why = DONE;
    for (;;) {
        uint32_t op, rs, rt, rd, sh, fn, imm, a, v, shift, w;
        int32_t simm;

        if (pc == STOP) break;
        if (steps >= s->budget) { why = BUDGET; break; }
        if (s->skip_hook) s->skip_hook = 0;
        else if (s->hooked[(pc & (RAM_SIZE - 1)) >> 2]) { why = HOOK; break; }
        if ((pc & 0x1FFFFFFF) >= RAM_SIZE || (pc & 3)) { why = BADJUMP; break; }

        memcpy(&word, s->ram + (pc & 0x1FFFFFFF), 4);
        op = word >> 26; rs = (word >> 21) & 31; rt = (word >> 16) & 31;
        rd = (word >> 11) & 31; sh = (word >> 6) & 31; fn = word & 63;
        imm = word & 0xFFFF; simm = (int16_t)imm;
        cur = pc;
        pc = npc;
        npc = pc + 4;
        steps++;

        if (op == 0) {
            switch (fn) {
            case 32: case 33: v = r[rs] + r[rt]; break;
            case 34: case 35: v = r[rs] - r[rt]; break;
            case 36: v = r[rs] & r[rt]; break;
            case 37: v = r[rs] | r[rt]; break;
            case 38: v = r[rs] ^ r[rt]; break;
            case 39: v = ~(r[rs] | r[rt]); break;
            case 0: v = r[rt] << sh; break;
            case 2: v = r[rt] >> sh; break;
            case 3: v = (uint32_t)((int32_t)r[rt] >> sh); break;
            case 4: v = r[rt] << (r[rs] & 31); break;
            case 6: v = r[rt] >> (r[rs] & 31); break;
            case 7: v = (uint32_t)((int32_t)r[rt] >> (r[rs] & 31)); break;
            case 42: v = (int32_t)r[rs] < (int32_t)r[rt]; break;
            case 43: v = r[rs] < r[rt]; break;
            case 8: npc = r[rs]; continue;
            case 9:
                a = r[rs];
                if (rd) r[rd] = cur + 8;
                npc = a;
                continue;
            case 24: {
                uint64_t p = (uint64_t)(S32(r[rs]) * S32(r[rt]));
                s->lo = (uint32_t)p; s->hi = (uint32_t)(p >> 32);
                continue;
            }
            case 25: {
                uint64_t p = (uint64_t)r[rs] * r[rt];
                s->lo = (uint32_t)p; s->hi = (uint32_t)(p >> 32);
                continue;
            }
            case 26: {
                int64_t x = S32(r[rs]), y = S32(r[rt]);
                if (y == 0) { s->lo = x >= 0 ? 0xFFFFFFFFu : 1; s->hi = (uint32_t)x; }
                else { s->lo = (uint32_t)(x / y); s->hi = (uint32_t)(x % y); }
                continue;
            }
            case 27: {
                uint32_t x = r[rs], y = r[rt];
                if (y == 0) { s->lo = 0xFFFFFFFFu; s->hi = x; }
                else { s->lo = x / y; s->hi = x % y; }
                continue;
            }
            case 16: v = s->hi; break;
            case 18: v = s->lo; break;
            case 17: s->hi = r[rs]; continue;
            case 19: s->lo = r[rs]; continue;
            case 12: continue;
            case 13: why = BREAK; goto out;
            default: why = SPECIAL; goto out;
            }
            if (rd) r[rd] = v;
            continue;
        }

        a = r[rs] + (uint32_t)simm;
        switch (op) {
        case 9: case 8: if (rt) r[rt] = a; break;
        case 35: if (rt) r[rt] = rd_mem(s, a, 4); break;
        case 43: wr_mem(s, a, 4, r[rt]); break;
        case 15: if (rt) r[rt] = imm << 16; break;
        case 5: if (r[rs] != r[rt]) npc = pc + ((uint32_t)simm << 2); break;
        case 4: if (r[rs] == r[rt]) npc = pc + ((uint32_t)simm << 2); break;
        case 3: r[31] = cur + 8; npc = (pc & 0xF0000000u) | ((word & 0x3FFFFFF) << 2); break;
        case 2: npc = (pc & 0xF0000000u) | ((word & 0x3FFFFFF) << 2); break;
        case 36: if (rt) r[rt] = rd_mem(s, a, 1); break;
        case 32: if (rt) r[rt] = (uint32_t)(int32_t)(int8_t)rd_mem(s, a, 1); break;
        case 37: if (rt) r[rt] = rd_mem(s, a, 2); break;
        case 33: if (rt) r[rt] = (uint32_t)(int32_t)(int16_t)rd_mem(s, a, 2); break;
        case 41: wr_mem(s, a, 2, r[rt]); break;
        case 40: wr_mem(s, a, 1, r[rt]); break;
        case 12: if (rt) r[rt] = r[rs] & imm; break;
        case 13: if (rt) r[rt] = r[rs] | imm; break;
        case 14: if (rt) r[rt] = r[rs] ^ imm; break;
        case 10: if (rt) r[rt] = (int32_t)r[rs] < simm; break;
        case 11: if (rt) r[rt] = r[rs] < (uint32_t)simm; break;
        case 6: if ((int32_t)r[rs] <= 0) npc = pc + ((uint32_t)simm << 2); break;
        case 7: if ((int32_t)r[rs] > 0) npc = pc + ((uint32_t)simm << 2); break;
        case 1: {
            int32_t value = (int32_t)r[rs];
            int taken = rt == 0 || rt == 16 ? value < 0 : value >= 0;
            if (rt == 16 || rt == 17) r[31] = cur + 8;
            if (taken) npc = pc + ((uint32_t)simm << 2);
            break;
        }
        case 18:
            if (word & (1u << 25)) {
                if (!gte_command(s, word)) { why = GTE_PYTHON; goto out; }
            } else if (rs == 0) { if (rt) r[rt] = gte_read(s, rd); }
            else if (rs == 2) { if (rt) r[rt] = gte_read_ctrl(s, rd); }
            else if (rs == 4) gte_write(s, rd, r[rt]);
            else if (rs == 6) s->c[rd] = r[rt];
            break;
        case 50: gte_write(s, rt, rd_mem(s, a, 4)); break;
        case 58: wr_mem(s, a, 4, gte_read(s, rt)); break;
        case 16:
            if (rs == 0) { if (rt) r[rt] = s->cop0[rd]; }
            else if (rs == 4) s->cop0[rd] = r[rt];
            break;
        case 34:                                            /* lwl */
            shift = (3 - (a & 3)) * 8;
            w = rd_mem(s, a & ~3u, 4);
            r[rt] = rt ? (r[rt] & ((1u << shift) - 1)) | (w << shift) : 0;
            break;
        case 38:                                            /* lwr */
            shift = (a & 3) * 8;
            w = rd_mem(s, a & ~3u, 4);
            if (rt) r[rt] = (r[rt] & ~(0xFFFFFFFFu >> shift)) | (w >> shift);
            break;
        case 42:                                            /* swl */
            shift = (3 - (a & 3)) * 8;
            w = rd_mem(s, a & ~3u, 4);
            wr_mem(s, a & ~3u, 4, (w & ~(0xFFFFFFFFu >> shift)) | (r[rt] >> shift));
            break;
        case 46:                                            /* swr */
            shift = (a & 3) * 8;
            w = rd_mem(s, a & ~3u, 4);
            wr_mem(s, a & ~3u, 4, (w & ((1u << shift) - 1)) | (r[rt] << shift));
            break;
        default: why = OPCODE; goto out;
        }
    }
out:
    s->pc = pc; s->npc = npc; s->word = word; s->cur = cur; s->steps = steps;
    return why;
}
