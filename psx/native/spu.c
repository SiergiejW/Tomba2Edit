/* The sound chip's reverb unit at 22050 Hz, for formats/audio/spu.py.
 * `low` and `wet` hold n left/right pairs; `reg` is the 32 reverb registers. */
#include <stdint.h>
#include <stdlib.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

static int clamp(int v) { return v < -32768 ? -32768 : v > 32767 ? 32767 : v; }

EXPORT int spu_version(void) { return 1; }

EXPORT int spu_reverb(const int32_t *low, int n, const uint16_t *reg, int size, int32_t *wet)
{
    int16_t *buf = calloc((size_t)size, sizeof *buf);
    int s[32], at[32], tick, side, i;
    if (!buf)
        return 0;
    for (i = 0; i < 32; i++) {
        s[i] = (int16_t)reg[i];
        at[i] = reg[i] * 4;     /* addresses are in 8-byte units: 4 samples */
    }
#define B(x) buf[(tick + (x)) % size]
    for (tick = 0; tick < n; tick++) {
        for (side = 0; side < 2; side++) {
            int in = low[tick * 2 + side] * s[30 + side] >> 15;
            int target[2] = { at[10 + side], at[18 + side] };
            int source[2] = { at[16 + side], at[25 - side] };
            int comb[4] = { at[12 + side], at[14 + side], at[20 + side], at[22 + side] };
            int out = 0, k;
            for (k = 0; k < 2; k++) {
                int last = B(target[k] - 1 + size);
                int v = clamp(in + (B(source[k]) * s[7] >> 15) - last);
                B(target[k]) = (int16_t)clamp((v * s[2] >> 15) + last);
            }
            for (k = 0; k < 4; k++)
                out += s[3 + k] * B(comb[k]) >> 15;
            out = clamp(out);
            for (k = 0; k < 2; k++) {
                int m = at[26 + 2 * k + side], gain = s[8 + k];
                int delayed = B(m - at[k] + size);
                out = clamp(out - (gain * delayed >> 15));
                B(m) = (int16_t)out;
                out = clamp((out * gain >> 15) + delayed);
            }
            wet[tick * 2 + side] = out;
        }
    }
    free(buf);
    return 1;
}
