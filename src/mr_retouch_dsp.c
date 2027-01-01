#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

#ifdef _WIN32
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0600
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#define MR_EXPORT __declspec(dllexport)
#else
#define MR_EXPORT
#endif

typedef void (*mr_row_range_fn)(int y_start, int y_end, void* ctx);

#ifdef _WIN32
typedef struct {
    mr_row_range_fn fn;
    void* ctx;
    int total_rows;
    int chunk_rows;
    int num_chunks;
    volatile LONG next_chunk;
} mr_tp_job_t;

static VOID CALLBACK mr_tp_work_cb(PTP_CALLBACK_INSTANCE inst, PVOID param, PTP_WORK work) {
    (void)inst; (void)work;
    mr_tp_job_t* job = (mr_tp_job_t*)param;
    for (;;) {
        LONG idx = InterlockedIncrement(&job->next_chunk) - 1;
        if (idx >= job->num_chunks) break;
        int y0 = (int)idx * job->chunk_rows;
        int y1 = y0 + job->chunk_rows;
        if (y1 > job->total_rows) y1 = job->total_rows;
        if (y0 < y1) job->fn(y0, y1, job->ctx);
    }
}

static int mr_query_cpu_count(void) {
    static int cached = 0;
    if (cached <= 0) {
        SYSTEM_INFO si;
        GetSystemInfo(&si);
        int n = (int)si.dwNumberOfProcessors;
        if (n < 1) n = 1;
        if (n > 16) n = 16;
        cached = n;
    }
    return cached;
}

static void mr_parallel_for_rows(int total_rows, int min_chunk, mr_row_range_fn fn, void* ctx) {
    if (total_rows <= 0) return;
    if (min_chunk < 8) min_chunk = 8;
    int ncpu = mr_query_cpu_count();
    if (ncpu <= 1 || total_rows < min_chunk * 2) {
        fn(0, total_rows, ctx);
        return;
    }
    int n_workers = ncpu;
    if (total_rows / min_chunk < n_workers) n_workers = total_rows / min_chunk;
    if (n_workers <= 1) {
        fn(0, total_rows, ctx);
        return;
    }
    int chunk_rows = (total_rows + (n_workers * 2) - 1) / (n_workers * 2);
    if (chunk_rows < min_chunk) chunk_rows = min_chunk;
    int num_chunks = (total_rows + chunk_rows - 1) / chunk_rows;

    mr_tp_job_t job;
    job.fn = fn;
    job.ctx = ctx;
    job.total_rows = total_rows;
    job.chunk_rows = chunk_rows;
    job.num_chunks = num_chunks;
    job.next_chunk = 0;

    PTP_WORK work = CreateThreadpoolWork(mr_tp_work_cb, &job, NULL);
    if (!work) {
        fn(0, total_rows, ctx);
        return;
    }
    for (int i = 0; i < n_workers - 1; i++) {
        SubmitThreadpoolWork(work);
    }
    mr_tp_work_cb(NULL, &job, work);
    WaitForThreadpoolWorkCallbacks(work, FALSE);
    CloseThreadpoolWork(work);
}
#else
static int mr_query_cpu_count(void) { return 1; }
static void mr_parallel_for_rows(int total_rows, int min_chunk, mr_row_range_fn fn, void* ctx) {
    (void)min_chunk;
    if (total_rows > 0) fn(0, total_rows, ctx);
}
#endif

MR_EXPORT int mr_get_parallel_worker_count(void) {
    return mr_query_cpu_count();
}

static inline float clamp01(float v) {
    return v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v);
}

static inline uint8_t clamp_u8(float v) {
    int iv = (int)(v + 0.5f);
    return iv < 0 ? 0 : (iv > 255 ? 255 : (uint8_t)iv);
}

static inline float sample_lut(const uint8_t* lut, float val01) {
    float pos = clamp01(val01) * 255.0f;
    int idx = (int)pos;
    if (idx >= 255) return lut[255] * (1.0f / 255.0f);
    float frac = pos - (float)idx;
    return ((float)lut[idx] * (1.0f - frac) + (float)lut[idx + 1] * frac) * (1.0f / 255.0f);
}

static inline void rgb_to_hsl(float r, float g, float b, float* h_out, float* s_out, float* l_out) {
    float maxv = r > g ? (r > b ? r : b) : (g > b ? g : b);
    float minv = r < g ? (r < b ? r : b) : (g < b ? g : b);
    float l = (maxv + minv) * 0.5f;
    float d = maxv - minv;
    *l_out = l;
    if (d < 1e-5f) {
        *h_out = 0.0f;
        *s_out = 0.0f;
        return;
    }
    *s_out = (l > 0.5f) ? (d / (2.0f - maxv - minv + 1e-5f)) : (d / (maxv + minv + 1e-5f));
    float h;
    if (maxv == r) {
        h = ((g - b) / d) * 60.0f;
        if (h < 0.0f) h += 360.0f;
    } else if (maxv == g) {
        h = (((b - r) / d) + 2.0f) * 60.0f;
    } else {
        h = (((r - g) / d) + 4.0f) * 60.0f;
    }
    if (h >= 360.0f) h -= 360.0f;
    *h_out = h;
}

static inline float hue2rgb(float p, float q, float t) {
    if (t < 0.0f) t += 1.0f;
    if (t > 1.0f) t -= 1.0f;
    if (t < 1.0f / 6.0f) return p + (q - p) * 6.0f * t;
    if (t < 0.5f) return q;
    if (t < 2.0f / 3.0f) return p + (q - p) * (2.0f / 3.0f - t) * 6.0f;
    return p;
}

static inline void hsl_to_rgb(float h, float s, float l, float* r_out, float* g_out, float* b_out) {
    if (s < 1e-5f) {
        *r_out = *g_out = *b_out = l;
        return;
    }
    float q = l < 0.5f ? l * (1.0f + s) : (l + s - l * s);
    float p = 2.0f * l - q;
    float hk = h * (1.0f / 360.0f);
    *r_out = hue2rgb(p, q, hk + 1.0f / 3.0f);
    *g_out = hue2rgb(p, q, hk);
    *b_out = hue2rgb(p, q, hk - 1.0f / 3.0f);
}

typedef struct {
    const uint8_t* src_bits;
    uint8_t* work_base;
    int width, height, stride;
    const uint8_t *lut_b, *lut_g, *lut_r;
    const float* hsl_lut;
    float exposure, contrast, highlights, shadows, whites, blacks;
    float vibrance, saturation, dehaze, exp_mult;
    int do_tone, do_color, has_hsl;
} mr_pipe_p1_ctx_t;

static void mr_pipe_pass1_rows(int y0, int y1, void* p_ctx) {
    const mr_pipe_p1_ctx_t* c = (const mr_pipe_p1_ctx_t*)p_ctx;
    int width = c->width, stride = c->stride;
    int do_tone = c->do_tone, do_color = c->do_color, has_hsl = c->has_hsl;
    float exposure = c->exposure, contrast = c->contrast, highlights = c->highlights;
    float shadows = c->shadows, whites = c->whites, blacks = c->blacks;
    float vibrance = c->vibrance, saturation = c->saturation, dehaze = c->dehaze, exp_mult = c->exp_mult;
    const uint8_t *lut_b = c->lut_b, *lut_g = c->lut_g, *lut_r = c->lut_r;
    const float* hsl_lut = c->hsl_lut;

    for (int y = y0; y < y1; y++) {
        const uint8_t* s_row = c->src_bits + (size_t)y * stride;
        uint8_t* w_row = c->work_base + (size_t)y * stride;
        for (int x = 0; x < width; x++) {
            int off = x * 4;
            float b = s_row[off]     * (1.0f / 255.0f);
            float g = s_row[off + 1] * (1.0f / 255.0f);
            float r = s_row[off + 2] * (1.0f / 255.0f);
            uint8_t a = s_row[off + 3];

            if (do_tone) {
                if (fabsf(dehaze) > 0.005f) {
                    float min_c = r < g ? (r < b ? r : b) : (g < b ? g : b);
                    if (dehaze > 0.0f) {
                        float t = clamp01(1.0f - dehaze * 0.72f * min_c);
                        float inv_t = 1.0f / (t > 0.22f ? t : 0.22f);
                        float veil = (1.0f - t) * 0.85f;
                        r = clamp01((r - veil) * inv_t);
                        g = clamp01((g - veil) * inv_t);
                        b = clamp01((b - veil) * inv_t);
                    } else {
                        float fog = -dehaze * 0.45f;
                        r = r * (1.0f - fog) + 0.88f * fog;
                        g = g * (1.0f - fog) + 0.90f * fog;
                        b = b * (1.0f - fog) + 0.93f * fog;
                    }
                }

                if (fabsf(exposure) > 0.005f) {
                    r *= exp_mult;
                    g *= exp_mult;
                    b *= exp_mult;
                    if (r > 0.85f) r = 0.85f + 0.15f * (1.0f - expf(-(r - 0.85f) * 6.5f));
                    if (g > 0.85f) g = 0.85f + 0.15f * (1.0f - expf(-(g - 0.85f) * 6.5f));
                    if (b > 0.85f) b = 0.85f + 0.15f * (1.0f - expf(-(b - 0.85f) * 6.5f));
                }

                float lum = 0.2126f * r + 0.7152f * g + 0.0722f * b;
                float cl_lum = clamp01(lum);
                float inv_lum = 1.0f - cl_lum;
                float dl = 0.0f;
                if (fabsf(shadows) > 0.005f)    dl += shadows * 0.36f * inv_lum * inv_lum * (0.25f + 1.5f * cl_lum);
                if (fabsf(highlights) > 0.005f) dl += highlights * 0.36f * cl_lum * cl_lum;
                if (fabsf(whites) > 0.005f)     dl += whites * 0.24f * cl_lum * cl_lum * cl_lum;
                if (fabsf(blacks) > 0.005f)     dl += blacks * 0.24f * inv_lum * inv_lum * inv_lum;

                if (fabsf(dl) > 1e-4f) {
                    float target_l = clamp01(lum + dl);
                    if (lum > 0.015f) {
                        float ratio = target_l / lum;
                        float mix = clamp01(lum * 4.0f);
                        r = clamp01((r * ratio) * mix + (r + dl) * (1.0f - mix));
                        g = clamp01((g * ratio) * mix + (g + dl) * (1.0f - mix));
                        b = clamp01((b * ratio) * mix + (b + dl) * (1.0f - mix));
                    } else {
                        r = clamp01(r + dl);
                        g = clamp01(g + dl);
                        b = clamp01(b + dl);
                    }
                }

                if (fabsf(contrast) > 0.005f) {
                    float c_slope = 1.0f + contrast * 0.85f;
                    r = clamp01((r - 0.5f) * c_slope + 0.5f);
                    g = clamp01((g - 0.5f) * c_slope + 0.5f);
                    b = clamp01((b - 0.5f) * c_slope + 0.5f);
                }
            }

            r = sample_lut(lut_r, r);
            g = sample_lut(lut_g, g);
            b = sample_lut(lut_b, b);

            if (do_color) {
                float h, s, l;
                rgb_to_hsl(r, g, b, &h, &s, &l);
                if (has_hsl && s > 0.015f) {
                    int hi = ((int)h) % 360;
                    if (hi < 0) hi += 360;
                    int hb = hi * 3;
                    h += hsl_lut[hb];
                    if (h < 0.0f) h += 360.0f;
                    if (h >= 360.0f) h -= 360.0f;
                    s = clamp01(s * hsl_lut[hb + 1]);
                    float lw = 1.0f - fabsf(2.0f * l - 1.0f) * 0.55f;
                    l = clamp01(l + hsl_lut[hb + 2] * 0.34f * lw);
                }
                if (fabsf(vibrance) > 0.005f) {
                    float skin_guard = 1.0f;
                    if (vibrance > 0.0f && h >= 10.0f && h <= 46.0f) {
                        float dist = fabsf(h - 26.0f) * (1.0f / 20.0f);
                        skin_guard = 0.45f + 0.55f * clamp01(dist);
                    }
                    s = clamp01(s * (1.0f + vibrance * (1.0f - s) * 1.15f * skin_guard));
                }
                if (fabsf(saturation) > 0.005f) {
                    s = clamp01(s * (1.0f + saturation));
                }
                hsl_to_rgb(h, s, l, &r, &g, &b);
            }

            w_row[off]     = clamp_u8(b * 255.0f);
            w_row[off + 1] = clamp_u8(g * 255.0f);
            w_row[off + 2] = clamp_u8(r * 255.0f);
            w_row[off + 3] = a;
        }
    }
}

typedef struct {
    const uint8_t* work_base;
    uint8_t* dst_bits;
    int width, height, stride;
    float skin_smooth, denoise, clarity, sharpen, vignette, grain;
    float smooth_amt, inv_2sigma2, half_w, half_h, inv_diag2;
} mr_pipe_p2_ctx_t;

static void mr_pipe_pass2_rows(int y0, int y1, void* p_ctx) {
    const mr_pipe_p2_ctx_t* c = (const mr_pipe_p2_ctx_t*)p_ctx;
    const uint8_t* work_base = c->work_base;
    uint8_t* dst_bits = c->dst_bits;
    int width = c->width, height = c->height, stride = c->stride;
    float skin_smooth = c->skin_smooth, denoise = c->denoise, clarity = c->clarity;
    float sharpen = c->sharpen, vignette = c->vignette, grain = c->grain;
    float smooth_amt = c->smooth_amt, inv_2sigma2 = c->inv_2sigma2;
    float half_w = c->half_w, half_h = c->half_h, inv_diag2 = c->inv_diag2;
    static const int off_x12[12] = { -2, 2, 0, 0, -4, 4, 0, 0, -3, 3, -3, 3 };
    static const int off_y12[12] = { 0, 0, -2, 2, 0, 0, -4, 4, -3, -3, 3, 3 };

    for (int y = y0; y < y1; y++) {
        const uint8_t* c_row = work_base + (size_t)y * stride;
        uint8_t* d_row = dst_bits + (size_t)y * stride;
        int ym1 = y > 0 ? y - 1 : 0;
        int yp1 = y < height - 1 ? y + 1 : height - 1;
        int ym8 = y > 8 ? y - 8 : 0;
        int yp8 = y < height - 9 ? y + 8 : height - 1;

        for (int x = 0; x < width; x++) {
            int off = x * 4;
            float b = (float)c_row[off];
            float g = (float)c_row[off + 1];
            float r = (float)c_row[off + 2];
            uint8_t a = c_row[off + 3];

            if (smooth_amt > 0.01f) {
                float sum_b = b * 1.5f, sum_g = g * 1.5f, sum_r = r * 1.5f, sum_w = 1.5f;
                for (int k = 0; k < 12; k++) {
                    int nx = x + off_x12[k];
                    int ny = y + off_y12[k];
                    if (nx < 0) nx = 0; else if (nx >= width) nx = width - 1;
                    if (ny < 0) ny = 0; else if (ny >= height) ny = height - 1;
                    const uint8_t* np = work_base + (size_t)ny * stride + nx * 4;
                    float nb = (float)np[0], ng = (float)np[1], nr = (float)np[2];
                    float db = nb - b, dg = ng - g, dr = nr - r;
                    float d2 = db * db + dg * dg + dr * dr;
                    if (d2 < 7500.0f) {
                        float w = expf(-d2 * inv_2sigma2);
                        sum_b += nb * w;
                        sum_g += ng * w;
                        sum_r += nr * w;
                        sum_w += w;
                    }
                }
                float bb = sum_b / sum_w;
                float bg = sum_g / sum_w;
                float br = sum_r / sum_w;

                float blend = smooth_amt * 0.85f;
                if (skin_smooth > denoise) {
                    int warm_skin = (r > g * 0.92f && g > b * 0.82f && r > 45.0f);
                    blend = warm_skin ? (skin_smooth * 0.92f < 0.95f ? skin_smooth * 0.92f : 0.95f) : (skin_smooth * 0.48f);
                }
                b = b * (1.0f - blend) + bb * blend;
                g = g * (1.0f - blend) + bg * blend;
                r = r * (1.0f - blend) + br * blend;
            }

            if (fabsf(clarity) > 0.01f) {
                int xm8 = x > 8 ? x - 8 : 0;
                int xp8 = x < width - 9 ? x + 8 : width - 1;
                const uint8_t* pN  = work_base + (size_t)ym8 * stride + x * 4;
                const uint8_t* pS  = work_base + (size_t)yp8 * stride + x * 4;
                const uint8_t* pW  = c_row + xm8 * 4;
                const uint8_t* pE  = c_row + xp8 * 4;
                const uint8_t* pNW = work_base + (size_t)ym8 * stride + xm8 * 4;
                const uint8_t* pNE = work_base + (size_t)ym8 * stride + xp8 * 4;
                const uint8_t* pSW = work_base + (size_t)yp8 * stride + xm8 * 4;
                const uint8_t* pSE = work_base + (size_t)yp8 * stride + xp8 * 4;

                float wide_b = (pN[0] + pS[0] + pW[0] + pE[0] + pNW[0] + pNE[0] + pSW[0] + pSE[0]) * 0.125f;
                float wide_g = (pN[1] + pS[1] + pW[1] + pE[1] + pNW[1] + pNE[1] + pSW[1] + pSE[1]) * 0.125f;
                float wide_r = (pN[2] + pS[2] + pW[2] + pE[2] + pNW[2] + pNE[2] + pSW[2] + pSE[2]) * 0.125f;

                float lum01 = clamp01((0.2126f * r + 0.7152f * g + 0.0722f * b) * (1.0f / 255.0f));
                float mid_mask = 4.0f * lum01 * (1.0f - lum01);
                float c_amt = clarity * 0.70f * (0.25f + 0.75f * mid_mask);
                b += (b - wide_b) * c_amt;
                g += (g - wide_g) * c_amt;
                r += (r - wide_r) * c_amt;
            }

            if (sharpen > 0.01f) {
                int xm1 = x > 0 ? x - 1 : 0;
                int xp1 = x < width - 1 ? x + 1 : width - 1;
                int xm2 = x > 2 ? x - 2 : 0;
                int xp2 = x < width - 3 ? x + 2 : width - 1;
                int ym2 = y > 2 ? y - 2 : 0;
                int yp2 = y < height - 3 ? y + 2 : height - 1;

                const uint8_t* uN  = work_base + (size_t)ym1 * stride + x * 4;
                const uint8_t* uS  = work_base + (size_t)yp1 * stride + x * 4;
                const uint8_t* uW  = c_row + xm1 * 4;
                const uint8_t* uE  = c_row + xp1 * 4;
                const uint8_t* uNW = work_base + (size_t)ym1 * stride + xm1 * 4;
                const uint8_t* uNE = work_base + (size_t)ym1 * stride + xp1 * 4;
                const uint8_t* uSW = work_base + (size_t)yp1 * stride + xm1 * 4;
                const uint8_t* uSE = work_base + (size_t)yp1 * stride + xp1 * 4;

                float g1_b = ((uN[0] + uS[0] + uW[0] + uE[0]) * 2.0f + (uNW[0] + uNE[0] + uSW[0] + uSE[0])) * (1.0f / 12.0f);
                float g1_g = ((uN[1] + uS[1] + uW[1] + uE[1]) * 2.0f + (uNW[1] + uNE[1] + uSW[1] + uSE[1])) * (1.0f / 12.0f);
                float g1_r = ((uN[2] + uS[2] + uW[2] + uE[2]) * 2.0f + (uNW[2] + uNE[2] + uSW[2] + uSE[2])) * (1.0f / 12.0f);

                const uint8_t* mN  = work_base + (size_t)ym2 * stride + x * 4;
                const uint8_t* mS  = work_base + (size_t)yp2 * stride + x * 4;
                const uint8_t* mW  = c_row + xm2 * 4;
                const uint8_t* mE  = c_row + xp2 * 4;
                const uint8_t* mNW = work_base + (size_t)ym2 * stride + xm2 * 4;
                const uint8_t* mNE = work_base + (size_t)ym2 * stride + xp2 * 4;
                const uint8_t* mSW = work_base + (size_t)yp2 * stride + xm2 * 4;
                const uint8_t* mSE = work_base + (size_t)yp2 * stride + xp2 * 4;

                float g2_b = (mN[0] + mS[0] + mW[0] + mE[0] + mNW[0] + mNE[0] + mSW[0] + mSE[0]) * 0.125f;
                float g2_g = (mN[1] + mS[1] + mW[1] + mE[1] + mNW[1] + mNE[1] + mSW[1] + mSE[1]) * 0.125f;
                float g2_r = (mN[2] + mS[2] + mW[2] + mE[2] + mNW[2] + mNE[2] + mSW[2] + mSE[2]) * 0.125f;

                float lc = 0.2126f * (float)c_row[off + 2] + 0.7152f * (float)c_row[off + 1] + 0.0722f * (float)c_row[off];
                float l1 = 0.2126f * g1_r + 0.7152f * g1_g + 0.0722f * g1_b;
                float l2 = 0.2126f * g2_r + 0.7152f * g2_g + 0.0722f * g2_b;

                float d1 = lc - l1;
                float d2 = lc - l2;
                float emag = fabsf(d2) + 0.6f * fabsf(d1);
                float gate = clamp01((emag - 2.0f) * (1.0f / 5.5f));
                float raw_add = (d1 * 1.15f + d2 * 0.55f) * sharpen * gate;
                float max_h = 18.0f + sharpen * 12.0f;
                float dl = tanhf(raw_add / max_h) * max_h;

                b += dl;
                g += dl;
                r += dl;
            }

            if (fabsf(vignette) > 0.01f) {
                float dx = (float)x - half_w;
                float dy = (float)y - half_h;
                float r2 = (dx * dx + dy * dy) * inv_diag2;
                float fall = r2 * r2;
                if (vignette < 0.0f) {
                    float vm = 1.0f + vignette * 0.92f * fall;
                    if (vm < 0.12f) vm = 0.12f;
                    b *= vm; g *= vm; r *= vm;
                } else {
                    float vl = vignette * 210.0f * fall;
                    b += vl; g += vl; r += vl;
                }
            }

            if (grain > 0.01f) {
                uint32_t hs = (uint32_t)(x * 374761393u + y * 668265263u);
                hs = (hs ^ (hs >> 13)) * 1274126177u;
                float noise = ((int)(hs & 0xFFFFu) * (1.0f / 32768.0f)) - 1.0f;
                float lum01 = clamp01((0.2126f * r + 0.7152f * g + 0.0722f * b) * (1.0f / 255.0f));
                float ga = noise * grain * 34.0f * (0.35f + 0.65f * 4.0f * lum01 * (1.0f - lum01));
                b += ga; g += ga; r += ga;
            }

            d_row[off]     = clamp_u8(b);
            d_row[off + 1] = clamp_u8(g);
            d_row[off + 2] = clamp_u8(r);
            d_row[off + 3] = a;
        }
    }
}

MR_EXPORT int mr_process_photo_pipeline(
    const uint8_t* src_bits,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    const uint8_t* lut_rgb,
    const float* hsl_lut,
    const float* params
) {
    if (!src_bits || !dst_bits || width <= 0 || height <= 0) return 0;

    const uint8_t* lut_b = lut_rgb;
    const uint8_t* lut_g = lut_rgb + 256;
    const uint8_t* lut_r = lut_rgb + 512;

    float exposure   = params[0];
    float contrast   = params[1];
    float highlights = params[2];
    float shadows    = params[3];
    float whites     = params[4];
    float blacks     = params[5];
    float vibrance   = params[6];
    float saturation = params[7];
    float dehaze     = params[8];
    float skin_smooth= params[9];
    float clarity    = params[10];
    float sharpen    = params[11];
    float denoise    = params[12];
    float vignette   = params[13];
    float grain      = params[14];
    int has_hsl      = params[15] > 0.5f;

    float exp_mult = powf(2.0f, exposure);
    int do_tone = fabsf(exposure) > 0.005f || fabsf(contrast) > 0.005f ||
                  fabsf(highlights) > 0.005f || fabsf(shadows) > 0.005f ||
                  fabsf(whites) > 0.005f || fabsf(blacks) > 0.005f ||
                  fabsf(dehaze) > 0.005f;
    int do_color = has_hsl || fabsf(vibrance) > 0.005f || fabsf(saturation) > 0.005f;
    int do_spatial = skin_smooth > 0.01f || denoise > 0.01f || fabsf(clarity) > 0.01f ||
                     sharpen > 0.01f || fabsf(vignette) > 0.01f || grain > 0.01f;

    uint8_t* work_base = dst_bits;
    if (do_spatial) {
        work_base = (uint8_t*)malloc((size_t)height * (size_t)stride);
        if (!work_base) return 0;
    }

    mr_pipe_p1_ctx_t p1 = {
        src_bits, work_base, width, height, stride,
        lut_b, lut_g, lut_r, hsl_lut,
        exposure, contrast, highlights, shadows, whites, blacks,
        vibrance, saturation, dehaze, exp_mult,
        do_tone, do_color, has_hsl
    };
    mr_parallel_for_rows(height, 32, mr_pipe_pass1_rows, &p1);

    if (!do_spatial) return 1;

    float smooth_amt = skin_smooth > denoise * 0.85f ? skin_smooth : denoise * 0.85f;
    float sigma_c = 26.0f + smooth_amt * 44.0f;
    float inv_2sigma2 = 1.0f / (2.0f * sigma_c * sigma_c);
    float half_w = width * 0.5f;
    float half_h = height * 0.5f;
    float inv_diag2 = 1.0f / (half_w * half_w + half_h * half_h + 1.0f);

    mr_pipe_p2_ctx_t p2 = {
        work_base, dst_bits, width, height, stride,
        skin_smooth, denoise, clarity, sharpen, vignette, grain,
        smooth_amt, inv_2sigma2, half_w, half_h, inv_diag2
    };
    mr_parallel_for_rows(height, 24, mr_pipe_pass2_rows, &p2);

    free(work_base);
    return 1;
}

MR_EXPORT int mr_compute_histogram(
    const uint8_t* src_bits,
    int width,
    int height,
    int stride,
    int32_t* hist_out
) {
    if (!src_bits || !hist_out || width <= 0 || height <= 0) return 0;
    memset(hist_out, 0, sizeof(int32_t) * 1024);
    int step_y = height > 900 ? 2 : 1;
    int step_x = width > 900 ? 2 : 1;
    for (int y = 0; y < height; y += step_y) {
        const uint8_t* row = src_bits + (size_t)y * stride;
        for (int x = 0; x < width; x += step_x) {
            int off = x * 4;
            uint8_t b = row[off];
            uint8_t g = row[off + 1];
            uint8_t r = row[off + 2];
            int lum = (r * 54 + g * 183 + b * 19) >> 8;
            hist_out[b]++;
            hist_out[256 + g]++;
            hist_out[512 + r]++;
            hist_out[768 + lum]++;
        }
    }
    return 1;
}

static inline void bilinear_sample(
    const uint8_t* buf, int width, int height, int stride,
    float fx, float fy, float* b_out, float* g_out, float* r_out
) {
    if (fx < 0.0f) fx = 0.0f; else if (fx > (float)width - 1.001f) fx = (float)width - 1.001f;
    if (fy < 0.0f) fy = 0.0f; else if (fy > (float)height - 1.001f) fy = (float)height - 1.001f;
    int x0 = (int)fx;
    int y0 = (int)fy;
    int x1 = (x0 + 1 < width) ? (x0 + 1) : x0;
    int y1 = (y0 + 1 < height) ? (y0 + 1) : y0;
    float tx = fx - (float)x0;
    float ty = fy - (float)y0;

    const uint8_t* p00 = buf + (size_t)y0 * stride + x0 * 4;
    const uint8_t* p10 = buf + (size_t)y0 * stride + x1 * 4;
    const uint8_t* p01 = buf + (size_t)y1 * stride + x0 * 4;
    const uint8_t* p11 = buf + (size_t)y1 * stride + x1 * 4;

    float w00 = (1.0f - tx) * (1.0f - ty);
    float w10 = tx * (1.0f - ty);
    float w01 = (1.0f - tx) * ty;
    float w11 = tx * ty;

    *b_out = p00[0] * w00 + p10[0] * w10 + p01[0] * w01 + p11[0] * w11;
    *g_out = p00[1] * w00 + p10[1] * w10 + p01[1] * w01 + p11[1] * w11;
    *r_out = p00[2] * w00 + p10[2] * w10 + p01[2] * w01 + p11[2] * w11;
}

static inline void bilinear_sample4(
    const uint8_t* buf, int width, int height, int stride,
    float fx, float fy, float* b_out, float* g_out, float* r_out, float* a_out
) {
    if (fx < 0.0f) fx = 0.0f; else if (fx > (float)width - 1.001f) fx = (float)width - 1.001f;
    if (fy < 0.0f) fy = 0.0f; else if (fy > (float)height - 1.001f) fy = (float)height - 1.001f;
    int x0 = (int)fx;
    int y0 = (int)fy;
    int x1 = (x0 + 1 < width) ? (x0 + 1) : x0;
    int y1 = (y0 + 1 < height) ? (y0 + 1) : y0;
    float tx = fx - (float)x0;
    float ty = fy - (float)y0;

    const uint8_t* p00 = buf + (size_t)y0 * stride + x0 * 4;
    const uint8_t* p10 = buf + (size_t)y0 * stride + x1 * 4;
    const uint8_t* p01 = buf + (size_t)y1 * stride + x0 * 4;
    const uint8_t* p11 = buf + (size_t)y1 * stride + x1 * 4;

    float w00 = (1.0f - tx) * (1.0f - ty);
    float w10 = tx * (1.0f - ty);
    float w01 = (1.0f - tx) * ty;
    float w11 = tx * ty;

    *b_out = p00[0] * w00 + p10[0] * w10 + p01[0] * w01 + p11[0] * w11;
    *g_out = p00[1] * w00 + p10[1] * w10 + p01[1] * w01 + p11[1] * w11;
    *r_out = p00[2] * w00 + p10[2] * w10 + p01[2] * w01 + p11[2] * w11;
    *a_out = p00[3] * w00 + p10[3] * w10 + p01[3] * w01 + p11[3] * w11;
}

MR_EXPORT int mr_apply_local_brush(
    uint8_t* dst_base,
    const uint8_t* orig_bits,
    int width,
    int height,
    int stride,
    int mode,
    float x0,
    float y0,
    float x1,
    float y1,
    float radius,
    float strength,
    float src_off_x,
    float src_off_y
) {
    if (!dst_base || radius < 1.5f || width <= 0 || height <= 0) return 0;
    const uint8_t* ref_orig = orig_bits ? orig_bits : dst_base;

    float min_x = x0 < x1 ? x0 : x1;
    float max_x = x0 > x1 ? x0 : x1;
    float min_y = y0 < y1 ? y0 : y1;
    float max_y = y0 > y1 ? y0 : y1;

    int rx0 = (int)floorf(min_x - radius - 3.0f);
    int ry0 = (int)floorf(min_y - radius - 3.0f);
    int rx1 = (int)ceilf(max_x + radius + 3.0f);
    int ry1 = (int)ceilf(max_y + radius + 3.0f);
    if (rx0 < 0) rx0 = 0;
    if (ry0 < 0) ry0 = 0;
    if (rx1 >= width) rx1 = width - 1;
    if (ry1 >= height) ry1 = height - 1;

    int rw = rx1 - rx0 + 1;
    int rh = ry1 - ry0 + 1;
    if (rw <= 0 || rh <= 0) return 0;

    uint8_t* roi_snap = (uint8_t*)malloc((size_t)rw * (size_t)rh * 4);
    if (!roi_snap) return 0;

    for (int yy = 0; yy < rh; yy++) {
        memcpy(roi_snap + (size_t)yy * rw * 4, dst_base + (size_t)(ry0 + yy) * stride + rx0 * 4, (size_t)rw * 4);
    }

    float ring_x[24], ring_y[24], ring_b[24], ring_g[24], ring_r[24];
    if (mode == 5) {
        float sample_r = radius * 1.18f;
        for (int k = 0; k < 24; k++) {
            float ang = (float)(2.0 * 3.14159265358979323846 * k / 24.0);
            float sx = x1 + cosf(ang) * sample_r;
            float sy = y1 + sinf(ang) * sample_r;
            ring_x[k] = sx;
            ring_y[k] = sy;
            bilinear_sample(dst_base, width, height, stride, sx, sy, &ring_b[k], &ring_g[k], &ring_r[k]);
        }
    }

    float r_sq = radius * radius;
    float inv_r_sq = 1.0f / r_sq;
    float dx_vec = x1 - x0;
    float dy_vec = y1 - y0;

    for (int yy = 0; yy < rh; yy++) {
        int py = ry0 + yy;
        uint8_t* out_row = dst_base + (size_t)py * stride;
        const uint8_t* snap_row = roi_snap + (size_t)yy * rw * 4;

        for (int xx = 0; xx < rw; xx++) {
            int px = rx0 + xx;
            float dx = (float)px - x1;
            float dy = (float)py - y1;
            float d2 = dx * dx + dy * dy;
            if (d2 >= r_sq) continue;

            float norm = 1.0f - d2 * inv_r_sq;
            float falloff = norm * norm;
            int out_off = px * 4;
            int s_off = xx * 4;

            if (mode == 1) {
                // Liquify Forward Push (samples 4-channel premultiplied B,G,R,A so transparent drawing layers warp cleanly!)
                float w_amt = falloff * strength * 0.92f;
                float sx = (float)px - dx_vec * w_amt;
                float sy = (float)py - dy_vec * w_amt;
                float sb, sg, sr, sa;
                if (sx >= (float)rx0 && sx < (float)rx1 && sy >= (float)ry0 && sy < (float)ry1) {
                    bilinear_sample4(roi_snap, rw, rh, rw * 4, sx - (float)rx0, sy - (float)ry0, &sb, &sg, &sr, &sa);
                } else {
                    bilinear_sample4(dst_base, width, height, stride, sx, sy, &sb, &sg, &sr, &sa);
                }
                uint8_t ua = clamp_u8(sa);
                uint8_t ub = clamp_u8(sb);
                uint8_t ug = clamp_u8(sg);
                uint8_t ur = clamp_u8(sr);
                out_row[out_off]     = (ub > ua) ? ua : ub;
                out_row[out_off + 1] = (ug > ua) ? ua : ug;
                out_row[out_off + 2] = (ur > ua) ? ua : ur;
                out_row[out_off + 3] = ua;
            } else if (mode == 2 || mode == 3) {
                // Mode 2: Liquify Bloat | Mode 3: Liquify Pucker
                float dir = (mode == 2) ? -1.0f : 1.0f;
                float scale = 1.0f + dir * falloff * strength * 0.24f;
                float sx = x1 + dx * scale;
                float sy = y1 + dy * scale;
                float sb, sg, sr, sa;
                if (sx >= (float)rx0 && sx < (float)rx1 && sy >= (float)ry0 && sy < (float)ry1) {
                    bilinear_sample4(roi_snap, rw, rh, rw * 4, sx - (float)rx0, sy - (float)ry0, &sb, &sg, &sr, &sa);
                } else {
                    bilinear_sample4(dst_base, width, height, stride, sx, sy, &sb, &sg, &sr, &sa);
                }
                uint8_t ua = clamp_u8(sa);
                uint8_t ub = clamp_u8(sb);
                uint8_t ug = clamp_u8(sg);
                uint8_t ur = clamp_u8(sr);
                out_row[out_off]     = (ub > ua) ? ua : ub;
                out_row[out_off + 1] = (ug > ua) ? ua : ug;
                out_row[out_off + 2] = (ur > ua) ? ua : ur;
                out_row[out_off + 3] = ua;
            } else if (mode == 4) {
                // Liquify Reconstruct
                const uint8_t* op = ref_orig + (size_t)py * stride + out_off;
                float mix = clamp01(falloff * strength * 0.65f);
                uint8_t ua = clamp_u8(snap_row[s_off + 3] * (1.0f - mix) + op[3] * mix);
                uint8_t ub = clamp_u8(snap_row[s_off]     * (1.0f - mix) + op[0] * mix);
                uint8_t ug = clamp_u8(snap_row[s_off + 1] * (1.0f - mix) + op[1] * mix);
                uint8_t ur = clamp_u8(snap_row[s_off + 2] * (1.0f - mix) + op[2] * mix);
                out_row[out_off]     = (ub > ua) ? ua : ub;
                out_row[out_off + 1] = (ug > ua) ? ua : ug;
                out_row[out_off + 2] = (ur > ua) ? ua : ur;
                out_row[out_off + 3] = ua;
            } else if (mode == 5) {
                // Spot Healing / Blemish Removal
                float sum_b = 0.0f, sum_g = 0.0f, sum_r = 0.0f, sum_w = 0.0f;
                for (int k = 0; k < 24; k++) {
                    float kx = (float)px - ring_x[k];
                    float ky = (float)py - ring_y[k];
                    float kd2 = kx * kx + ky * ky + 4.0f;
                    float kw = 1.0f / (kd2 * kd2);
                    sum_b += ring_b[k] * kw;
                    sum_g += ring_g[k] * kw;
                    sum_r += ring_r[k] * kw;
                    sum_w += kw;
                }
                float hb = sum_b / sum_w;
                float hg = sum_g / sum_w;
                float hr = sum_r / sum_w;
                uint32_t hs = (uint32_t)(px * 374761393u + py * 668265263u);
                hs = (hs ^ (hs >> 13)) * 1274126177u;
                float micro = (((int)(hs & 0xFFFFu) * (1.0f / 32768.0f)) - 1.0f) * 2.2f;
                float feather = clamp01(norm * 1.45f) * strength;
                feather = feather * feather * (3.0f - 2.0f * feather);
                out_row[out_off]     = clamp_u8(snap_row[s_off]     * (1.0f - feather) + (hb + micro) * feather);
                out_row[out_off + 1] = clamp_u8(snap_row[s_off + 1] * (1.0f - feather) + (hg + micro) * feather);
                out_row[out_off + 2] = clamp_u8(snap_row[s_off + 2] * (1.0f - feather) + (hr + micro) * feather);
            } else if (mode == 6) {
                // Clone Stamp
                float sx = (float)px + src_off_x;
                float sy = (float)py + src_off_y;
                if (sx >= 0.0f && sx < (float)width && sy >= 0.0f && sy < (float)height) {
                    float sb, sg, sr;
                    bilinear_sample(ref_orig, width, height, stride, sx, sy, &sb, &sg, &sr);
                    float mix = clamp01(falloff * strength * 0.85f);
                    out_row[out_off]     = clamp_u8(snap_row[s_off]     * (1.0f - mix) + sb * mix);
                    out_row[out_off + 1] = clamp_u8(snap_row[s_off + 1] * (1.0f - mix) + sg * mix);
                    out_row[out_off + 2] = clamp_u8(snap_row[s_off + 2] * (1.0f - mix) + sr * mix);
                }
            } else if (mode == 7 || mode == 8) {
                // Dodge / Burn
                float amt = falloff * strength * 0.16f;
                float b = snap_row[s_off]     * (1.0f / 255.0f);
                float g = snap_row[s_off + 1] * (1.0f / 255.0f);
                float r = snap_row[s_off + 2] * (1.0f / 255.0f);
                if (mode == 7) {
                    b += (1.0f - b) * amt;
                    g += (1.0f - g) * amt;
                    r += (1.0f - r) * amt;
                } else {
                    b *= (1.0f - amt);
                    g *= (1.0f - amt);
                    r *= (1.0f - amt);
                }
                out_row[out_off]     = clamp_u8(b * 255.0f);
                out_row[out_off + 1] = clamp_u8(g * 255.0f);
                out_row[out_off + 2] = clamp_u8(r * 255.0f);
            } else if (mode == 9) {
                // Local Blur / Bokeh Soften
                float sum_b = 0.0f, sum_g = 0.0f, sum_r = 0.0f;
                int cnt = 0;
                for (int ky = -2; ky <= 2; ky++) {
                    int syy = yy + ky * 2;
                    if (syy < 0) syy = 0; else if (syy >= rh) syy = rh - 1;
                    for (int kx = -2; kx <= 2; kx++) {
                        int sxx = xx + kx * 2;
                        if (sxx < 0) sxx = 0; else if (sxx >= rw) sxx = rw - 1;
                        const uint8_t* kp = roi_snap + ((size_t)syy * rw + sxx) * 4;
                        sum_b += kp[0]; sum_g += kp[1]; sum_r += kp[2];
                        cnt++;
                    }
                }
                float mix = clamp01(falloff * strength * 0.75f);
                out_row[out_off]     = clamp_u8(snap_row[s_off]     * (1.0f - mix) + (sum_b / cnt) * mix);
                out_row[out_off + 1] = clamp_u8(snap_row[s_off + 1] * (1.0f - mix) + (sum_g / cnt) * mix);
                out_row[out_off + 2] = clamp_u8(snap_row[s_off + 2] * (1.0f - mix) + (sum_r / cnt) * mix);
            } else if (mode == 10) {
                // Local Luminance Anti-Halo Detail Sharpen Brush (silky per-dab buildup, zero sky ringing!)
                int xm1 = xx > 0 ? xx - 1 : 0;
                int xp1 = xx < rw - 1 ? xx + 1 : rw - 1;
                int ym1 = yy > 0 ? yy - 1 : 0;
                int yp1 = yy < rh - 1 ? yy + 1 : rh - 1;
                int xm2 = xx > 2 ? xx - 2 : 0;
                int xp2 = xx < rw - 3 ? xx + 2 : rw - 1;
                int ym2 = yy > 2 ? yy - 2 : 0;
                int yp2 = yy < rh - 3 ? yy + 2 : rh - 1;

                const uint8_t* n1 = roi_snap + ((size_t)ym1 * rw + xx) * 4;
                const uint8_t* s1 = roi_snap + ((size_t)yp1 * rw + xx) * 4;
                const uint8_t* w1 = roi_snap + ((size_t)yy  * rw + xm1) * 4;
                const uint8_t* e1 = roi_snap + ((size_t)yy  * rw + xp1) * 4;
                float g1_b = (n1[0] + s1[0] + w1[0] + e1[0]) * 0.25f;
                float g1_g = (n1[1] + s1[1] + w1[1] + e1[1]) * 0.25f;
                float g1_r = (n1[2] + s1[2] + w1[2] + e1[2]) * 0.25f;

                const uint8_t* n2  = roi_snap + ((size_t)ym2 * rw + xx) * 4;
                const uint8_t* s2  = roi_snap + ((size_t)yp2 * rw + xx) * 4;
                const uint8_t* w2  = roi_snap + ((size_t)yy  * rw + xm2) * 4;
                const uint8_t* e2  = roi_snap + ((size_t)yy  * rw + xp2) * 4;
                const uint8_t* nw2 = roi_snap + ((size_t)ym2 * rw + xm2) * 4;
                const uint8_t* ne2 = roi_snap + ((size_t)ym2 * rw + xp2) * 4;
                const uint8_t* sw2 = roi_snap + ((size_t)yp2 * rw + xm2) * 4;
                const uint8_t* se2 = roi_snap + ((size_t)yp2 * rw + xp2) * 4;
                float g2_b = (n2[0] + s2[0] + w2[0] + e2[0] + nw2[0] + ne2[0] + sw2[0] + se2[0]) * 0.125f;
                float g2_g = (n2[1] + s2[1] + w2[1] + e2[1] + nw2[1] + ne2[1] + sw2[1] + se2[1]) * 0.125f;
                float g2_r = (n2[2] + s2[2] + w2[2] + e2[2] + nw2[2] + ne2[2] + sw2[2] + se2[2]) * 0.125f;

                float cb = (float)snap_row[s_off];
                float cg = (float)snap_row[s_off + 1];
                float cr = (float)snap_row[s_off + 2];

                // Protect bright blue sky pixels from being sharpened when brushing across leaf edges
                int is_sky = (cb > cr * 1.25f && cb > 145.0f && cg > 130.0f);
                if (!is_sky) {
                    float lc = 0.2126f * cr + 0.7152f * cg + 0.0722f * cb;
                    float l1 = 0.2126f * g1_r + 0.7152f * g1_g + 0.0722f * g1_b;
                    float l2 = 0.2126f * g2_r + 0.7152f * g2_g + 0.0722f * g2_b;
                    float d1 = lc - l1;
                    float d2 = lc - l2;
                    float emag = fabsf(d2) + 0.6f * fabsf(d1);
                    float gate = clamp01((emag - 2.4f) * (1.0f / 6.0f));
                    // Gentle per-dab luminance push + smooth tanh anti-halo ceiling (10.0 max per dab)
                    float raw_dl = (d1 * 0.24f + d2 * 0.14f) * falloff * strength * gate;
                    float dl = tanhf(raw_dl / 9.5f) * 9.5f;
                    out_row[out_off]     = clamp_u8(cb + dl);
                    out_row[out_off + 1] = clamp_u8(cg + dl);
                    out_row[out_off + 2] = clamp_u8(cr + dl);
                }
            }
        }
    }

    free(roi_snap);
    return 1;
}

MR_EXPORT int mr_extract_lineart_to_alpha(
    const uint8_t* src_bits,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    int white_thresh,
    int black_point,
    int ink_r,
    int ink_g,
    int ink_b,
    int premultiplied_out
) {
    if (!src_bits || !dst_bits || width <= 0 || height <= 0) return 0;
    if (white_thresh <= black_point + 5) white_thresh = black_point + 6;
    float inv_span = 1.0f / (float)(white_thresh - black_point);

    for (int y = 0; y < height; y++) {
        const uint8_t* s_row = src_bits + (size_t)y * stride;
        uint8_t* d_row = dst_bits + (size_t)y * stride;
        for (int x = 0; x < width; x++) {
            int off = x * 4;
            uint8_t b = s_row[off];
            uint8_t g = s_row[off + 1];
            uint8_t r = s_row[off + 2];
            uint8_t a = s_row[off + 3];
            if (a < 5) {
                d_row[off] = d_row[off + 1] = d_row[off + 2] = d_row[off + 3] = 0;
                continue;
            }
            float lum = 0.2126f * r + 0.7152f * g + 0.0722f * b;
            float ink_alpha = clamp01(((float)white_thresh - lum) * inv_span) * (a * (1.0f / 255.0f));
            uint8_t out_a = clamp_u8(ink_alpha * 255.0f);
            if (out_a == 0) {
                d_row[off] = d_row[off + 1] = d_row[off + 2] = d_row[off + 3] = 0;
            } else if (premultiplied_out) {
                float af = out_a * (1.0f / 255.0f);
                d_row[off]     = clamp_u8(ink_b * af);
                d_row[off + 1] = clamp_u8(ink_g * af);
                d_row[off + 2] = clamp_u8(ink_r * af);
                d_row[off + 3] = out_a;
            } else {
                d_row[off]     = (uint8_t)ink_b;
                d_row[off + 1] = (uint8_t)ink_g;
                d_row[off + 2] = (uint8_t)ink_r;
                d_row[off + 3] = out_a;
            }
        }
    }
    return 1;
}

MR_EXPORT int mr_smart_subject_cutout(
    const uint8_t* src_bits,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    int tolerance,
    int sticker_stroke_px,
    int bg_b,
    int bg_g,
    int bg_r,
    int bg_a
) {
    if (!src_bits || !dst_bits || width <= 0 || height <= 0) return 0;
    size_t npix = (size_t)width * (size_t)height;

    // Sample 16 perimeter background anchors around the border of the photo
    float anch_b[16], anch_g[16], anch_r[16];
    int xs[4] = { 2, width / 3, (width * 2) / 3, width - 3 };
    int ys[4] = { 2, height / 3, (height * 2) / 3, height - 3 };
    for (int i = 0; i < 4; i++) {
        if (xs[i] < 0) xs[i] = 0; else if (xs[i] >= width) xs[i] = width - 1;
        if (ys[i] < 0) ys[i] = 0; else if (ys[i] >= height) ys[i] = height - 1;
    }
    int coords[16][2] = {
        {xs[0], ys[0]}, {xs[1], ys[0]}, {xs[2], ys[0]}, {xs[3], ys[0]},
        {xs[0], ys[3]}, {xs[1], ys[3]}, {xs[2], ys[3]}, {xs[3], ys[3]},
        {xs[0], ys[1]}, {xs[0], ys[2]}, {xs[3], ys[1]}, {xs[3], ys[2]},
        {0, 0}, {width - 1, 0}, {0, height - 1}, {width - 1, height - 1}
    };
    for (int k = 0; k < 16; k++) {
        const uint8_t* p = src_bits + (size_t)coords[k][1] * stride + coords[k][0] * 4;
        anch_b[k] = (float)p[0];
        anch_g[k] = (float)p[1];
        anch_r[k] = (float)p[2];
    }

    uint8_t* bg_visited = (uint8_t*)calloc(npix, 1);
    uint8_t* fg_alpha   = (uint8_t*)malloc(npix);
    int32_t* queue      = (int32_t*)malloc(npix * sizeof(int32_t));
    if (!bg_visited || !fg_alpha || !queue) {
        free(bg_visited); free(fg_alpha); free(queue);
        return 0;
    }

    float tol_f = (float)(tolerance < 8 ? 8 : tolerance);
    float hard_sq = tol_f * tol_f * 3.0f;
    float soft_sq = (tol_f + 22.0f) * (tol_f + 22.0f) * 3.0f;
    float step_sq = (tol_f * 0.62f) * (tol_f * 0.62f) * 3.0f;

    size_t q_head = 0, q_tail = 0;
    // Seed BFS from all 4 outer edges so enclosed interior subject colors (eyes, white shirt) are NEVER punched out!
    for (int x = 0; x < width; x++) {
        size_t i_top = (size_t)x;
        size_t i_bot = (size_t)(height - 1) * width + x;
        bg_visited[i_top] = 1; queue[q_tail++] = (int32_t)i_top;
        if (!bg_visited[i_bot]) { bg_visited[i_bot] = 1; queue[q_tail++] = (int32_t)i_bot; }
    }
    for (int y = 1; y < height - 1; y++) {
        size_t i_l = (size_t)y * width;
        size_t i_r = (size_t)y * width + (width - 1);
        if (!bg_visited[i_l]) { bg_visited[i_l] = 1; queue[q_tail++] = (int32_t)i_l; }
        if (!bg_visited[i_r]) { bg_visited[i_r] = 1; queue[q_tail++] = (int32_t)i_r; }
    }

    static const int dx4[4] = { -1, 1, 0, 0 };
    static const int dy4[4] = { 0, 0, -1, 1 };

    while (q_head < q_tail) {
        int32_t cur = queue[q_head++];
        int cy = cur / width;
        int cx = cur - cy * width;
        const uint8_t* cp = src_bits + (size_t)cy * stride + cx * 4;
        float cb = (float)cp[0], cg = (float)cp[1], cr = (float)cp[2];

        for (int d = 0; d < 4; d++) {
            int nx = cx + dx4[d];
            int ny = cy + dy4[d];
            if (nx < 0 || nx >= width || ny < 0 || ny >= height) continue;
            size_t ni = (size_t)ny * width + nx;
            if (bg_visited[ni]) continue;

            const uint8_t* np = src_bits + (size_t)ny * stride + nx * 4;
            if (np[3] < 16) {
                bg_visited[ni] = 1;
                queue[q_tail++] = (int32_t)ni;
                continue;
            }
            float nb = (float)np[0], ng = (float)np[1], nr = (float)np[2];
            // Check local neighbor smoothness AND similarity to nearest border background anchor
            float sdb = nb - cb, sdg = ng - cg, sdr = nr - cr;
            float step_d2 = sdb * sdb + sdg * sdg + sdr * sdr;
            if (step_d2 > step_sq) continue;

            float min_anch_d2 = 1e9f;
            for (int k = 0; k < 16; k++) {
                float db = nb - anch_b[k], dg = ng - anch_g[k], dr = nr - anch_r[k];
                float d2 = db * db + dg * dg + dr * dr;
                if (d2 < min_anch_d2) min_anch_d2 = d2;
            }
            if (min_anch_d2 <= hard_sq) {
                bg_visited[ni] = 1;
                queue[q_tail++] = (int32_t)ni;
            }
        }
    }

    // Build smooth anti-aliased foreground alpha mask
    for (int y = 0; y < height; y++) {
        const uint8_t* s_row = src_bits + (size_t)y * stride;
        size_t row_i = (size_t)y * width;
        for (int x = 0; x < width; x++) {
            size_t idx = row_i + x;
            int off = x * 4;
            if (s_row[off + 3] < 10) {
                fg_alpha[idx] = 0;
            } else if (bg_visited[idx]) {
                fg_alpha[idx] = 0;
            } else {
                // Soft edge feather if touching visited background
                int touches_bg = 0;
                if (x > 0 && bg_visited[idx - 1]) touches_bg++;
                if (x + 1 < width && bg_visited[idx + 1]) touches_bg++;
                if (y > 0 && bg_visited[idx - width]) touches_bg++;
                if (y + 1 < height && bg_visited[idx + width]) touches_bg++;
                if (touches_bg > 0) {
                    float nb = (float)s_row[off], ng = (float)s_row[off + 1], nr = (float)s_row[off + 2];
                    float min_d2 = 1e9f;
                    for (int k = 0; k < 16; k++) {
                        float db = nb - anch_b[k], dg = ng - anch_g[k], dr = nr - anch_r[k];
                        float d2 = db * db + dg * dg + dr * dr;
                        if (d2 < min_d2) min_d2 = d2;
                    }
                    float ramp = clamp01((min_d2 - hard_sq * 0.7f) / (soft_sq - hard_sq * 0.7f + 1.0f));
                    fg_alpha[idx] = clamp_u8((0.35f + 0.65f * ramp) * s_row[off + 3]);
                } else {
                    fg_alpha[idx] = s_row[off + 3];
                }
            }
        }
    }

    // Optional White Sticker Outline dilation (2-pass separable circular approximation!)
    uint8_t* sticker_alpha = NULL;
    if (sticker_stroke_px > 0) {
        int rad = sticker_stroke_px > 24 ? 24 : sticker_stroke_px;
        uint8_t* h_dil = (uint8_t*)calloc(npix, 1);
        sticker_alpha  = (uint8_t*)calloc(npix, 1);
        if (h_dil && sticker_alpha) {
            for (int y = 0; y < height; y++) {
                size_t ri = (size_t)y * width;
                for (int x = 0; x < width; x++) {
                    uint8_t mx = 0;
                    int x0 = x - rad < 0 ? 0 : x - rad;
                    int x1 = x + rad >= width ? width - 1 : x + rad;
                    for (int xx = x0; xx <= x1; xx++) {
                        if (fg_alpha[ri + xx] > mx) mx = fg_alpha[ri + xx];
                    }
                    h_dil[ri + x] = mx;
                }
            }
            for (int y = 0; y < height; y++) {
                int y0 = y - rad < 0 ? 0 : y - rad;
                int y1 = y + rad >= height ? height - 1 : y + rad;
                for (int x = 0; x < width; x++) {
                    uint8_t mx = 0;
                    for (int yy = y0; yy <= y1; yy++) {
                        uint8_t v = h_dil[(size_t)yy * width + x];
                        if (v > mx) mx = v;
                    }
                    sticker_alpha[(size_t)y * width + x] = mx;
                }
            }
        }
        free(h_dil);
    }

    // Composite Background -> Optional White Sticker Border -> Cutout Subject!
    for (int y = 0; y < height; y++) {
        const uint8_t* s_row = src_bits + (size_t)y * stride;
        uint8_t* d_row = dst_bits + (size_t)y * stride;
        size_t ri = (size_t)y * width;
        for (int x = 0; x < width; x++) {
            size_t idx = ri + x;
            int off = x * 4;

            float out_b = (float)bg_b;
            float out_g = (float)bg_g;
            float out_r = (float)bg_r;
            float out_a = bg_a * (1.0f / 255.0f);

            if (sticker_alpha && sticker_alpha[idx] > 0) {
                float sa = sticker_alpha[idx] * (1.0f / 255.0f);
                float na = sa + out_a * (1.0f - sa);
                if (na > 1e-4f) {
                    out_b = (255.0f * sa + out_b * out_a * (1.0f - sa)) / na;
                    out_g = (255.0f * sa + out_g * out_a * (1.0f - sa)) / na;
                    out_r = (255.0f * sa + out_r * out_a * (1.0f - sa)) / na;
                }
                out_a = na;
            }

            float fa = fg_alpha[idx] * (1.0f / 255.0f);
            if (fa > 0.0f) {
                float na = fa + out_a * (1.0f - fa);
                if (na > 1e-4f) {
                    out_b = (s_row[off]     * fa + out_b * out_a * (1.0f - fa)) / na;
                    out_g = (s_row[off + 1] * fa + out_g * out_a * (1.0f - fa)) / na;
                    out_r = (s_row[off + 2] * fa + out_r * out_a * (1.0f - fa)) / na;
                }
                out_a = na;
            }

            if (out_a <= 1e-4f) {
                d_row[off] = d_row[off + 1] = d_row[off + 2] = d_row[off + 3] = 0;
            } else {
                d_row[off]     = clamp_u8(out_b);
                d_row[off + 1] = clamp_u8(out_g);
                d_row[off + 2] = clamp_u8(out_r);
                d_row[off + 3] = clamp_u8(out_a * 255.0f);
            }
        }
    }

    free(sticker_alpha);
    free(bg_visited);
    free(fg_alpha);
    free(queue);
    return 1;
}

MR_EXPORT int mr_apply_local_mask_adjust(
    const uint8_t* src_bits,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    int mask_type,
    float x0,
    float y0,
    float x1,
    float y1,
    float feather,
    int invert,
    float d_exp,
    float d_cont,
    float d_sat,
    float d_temp
) {
    if (!src_bits || !dst_bits || width <= 0 || height <= 0) return 0;
    if (mask_type <= 0) {
        if (src_bits != dst_bits) memcpy(dst_bits, src_bits, (size_t)height * stride);
        return 1;
    }

    float dx = x1 - x0;
    float dy = y1 - y0;
    float len2 = dx * dx + dy * dy + 1.0f;
    float rx = fabsf(dx) > 12.0f ? fabsf(dx) : 12.0f;
    float ry = fabsf(dy) > 12.0f ? fabsf(dy) : 12.0f;
    float feath = clamp01(feather) * 0.85f + 0.10f;
    float exp_m = powf(2.0f, d_exp);

    for (int y = 0; y < height; y++) {
        const uint8_t* s_row = src_bits + (size_t)y * stride;
        uint8_t* d_row = dst_bits + (size_t)y * stride;
        for (int x = 0; x < width; x++) {
            float w = 0.0f;
            if (mask_type == 1) {
                // Linear Graduated Filter: 1.0 at (x0,y0) -> smooth fade -> 0.0 at (x1,y1)
                float proj = (((float)x - x0) * dx + ((float)y - y0) * dy) / len2;
                float t = clamp01(1.0f - proj);
                w = t * t * (3.0f - 2.0f * t);
            } else if (mask_type == 2) {
                // Radial Elliptical Spotlight centered at (x0,y0) with radii (rx, ry)
                float ex = ((float)x - x0) / rx;
                float ey = ((float)y - y0) / ry;
                float dist = sqrtf(ex * ex + ey * ey);
                float inner = 1.0f - feath;
                float t = clamp01((1.0f + feath * 0.35f - dist) / (feath * 1.35f + 1e-4f));
                (void)inner;
                w = t * t * (3.0f - 2.0f * t);
            }
            if (invert) w = 1.0f - w;

            int off = x * 4;
            if (w <= 0.003f) {
                d_row[off]     = s_row[off];
                d_row[off + 1] = s_row[off + 1];
                d_row[off + 2] = s_row[off + 2];
                d_row[off + 3] = s_row[off + 3];
                continue;
            }

            float b = s_row[off]     * (1.0f / 255.0f);
            float g = s_row[off + 1] * (1.0f / 255.0f);
            float r = s_row[off + 2] * (1.0f / 255.0f);

            float mr = r, mg = g, mb = b;
            if (fabsf(d_exp) > 0.005f) {
                mr *= exp_m; mg *= exp_m; mb *= exp_m;
            }
            if (fabsf(d_temp) > 0.005f) {
                mr *= (1.0f + d_temp * 0.22f);
                mb *= (1.0f - d_temp * 0.22f);
            }
            if (fabsf(d_cont) > 0.005f) {
                float cs = 1.0f + d_cont * 0.85f;
                mr = (mr - 0.5f) * cs + 0.5f;
                mg = (mg - 0.5f) * cs + 0.5f;
                mb = (mb - 0.5f) * cs + 0.5f;
            }
            if (fabsf(d_sat) > 0.005f) {
                float lum = 0.2126f * mr + 0.7152f * mg + 0.0722f * mb;
                float ss = 1.0f + d_sat;
                mr = lum + (mr - lum) * ss;
                mg = lum + (mg - lum) * ss;
                mb = lum + (mb - lum) * ss;
            }

            mr = clamp01(mr); mg = clamp01(mg); mb = clamp01(mb);
            d_row[off]     = clamp_u8((b * (1.0f - w) + mb * w) * 255.0f);
            d_row[off + 1] = clamp_u8((g * (1.0f - w) + mg * w) * 255.0f);
            d_row[off + 2] = clamp_u8((r * (1.0f - w) + mr * w) * 255.0f);
            d_row[off + 3] = s_row[off + 3];
        }
    }
    return 1;
}

typedef struct {
    const uint8_t* src_bits;
    uint8_t* dst_bits;
    int width, stride, has_wheels, has_sel_color, do_lut, lut_max_i;
    const float *wheel_16, *sel_36, *lut3d;
    float sh_dr, sh_dg, sh_db, sh_lum;
    float md_dr, md_dg, md_db, md_lum;
    float hi_dr, hi_dg, hi_db, hi_lum;
    float pivot, soft_p, lut_scale, lut_strength;
    size_t lut_n, lut_n2;
} mr_grade_lut_ctx_t;

static void mr_grade_lut_rows(int y0, int y1, void* p_ctx) {
    const mr_grade_lut_ctx_t* c = (const mr_grade_lut_ctx_t*)p_ctx;
    int width = c->width, stride = c->stride;
    int has_wheels = c->has_wheels, has_sel_color = c->has_sel_color, do_lut = c->do_lut;
    const float *wheel_16 = c->wheel_16, *sel_36 = c->sel_36, *lut3d = c->lut3d;
    float sh_dr = c->sh_dr, sh_dg = c->sh_dg, sh_db = c->sh_db, sh_lum = c->sh_lum;
    float md_dr = c->md_dr, md_dg = c->md_dg, md_db = c->md_db, md_lum = c->md_lum;
    float hi_dr = c->hi_dr, hi_dg = c->hi_dg, hi_db = c->hi_db, hi_lum = c->hi_lum;
    float pivot = c->pivot, soft_p = c->soft_p, lut_scale = c->lut_scale, lut_strength = c->lut_strength;
    int lut_max_i = c->lut_max_i;
    size_t lut_n = c->lut_n, lut_n2 = c->lut_n2;

    for (int y = y0; y < y1; y++) {
        const uint8_t* s_row = c->src_bits + (size_t)y * stride;
        uint8_t* d_row = c->dst_bits + (size_t)y * stride;

        for (int x = 0; x < width; x++) {
            int off = x * 4;
            uint8_t alpha = s_row[off + 3];
            if (alpha == 0) {
                d_row[off] = d_row[off + 1] = d_row[off + 2] = d_row[off + 3] = 0;
                continue;
            }

            float b = s_row[off]     * (1.0f / 255.0f);
            float g = s_row[off + 1] * (1.0f / 255.0f);
            float r = s_row[off + 2] * (1.0f / 255.0f);

            if (has_wheels && wheel_16) {
                float lum = 0.2126f * r + 0.7152f * g + 0.0722f * b;
                float u = (lum < pivot)
                    ? (0.5f * (lum / pivot))
                    : (0.5f + 0.5f * ((lum - pivot) / (1.0f - pivot + 1e-4f)));

                float s_raw = clamp01(1.0f - u * 1.32f);
                float h_raw = clamp01((u - 0.24f) * 1.32f);
                float m_raw = clamp01(1.0f - fabsf(u - 0.5f) * 2.0f);

                float w_sh = powf(s_raw, soft_p);
                float w_hi = powf(h_raw, soft_p);
                float w_md = powf(m_raw, soft_p * 0.85f);

                float g_sh = 0.25f + 0.75f * clamp01(lum * 4.0f);
                float g_hi = 0.30f + 0.70f * clamp01((1.0f - lum) * 3.5f);

                float tr = w_sh * g_sh * sh_dr + w_md * md_dr + w_hi * g_hi * hi_dr;
                float tg = w_sh * g_sh * sh_dg + w_md * md_dg + w_hi * g_hi * hi_dg;
                float tb = w_sh * g_sh * sh_db + w_md * md_db + w_hi * g_hi * hi_db;
                float t_lum = 0.2126f * tr + 0.7152f * tg + 0.0722f * tb;
                float dlum  = w_sh * sh_lum + w_md * md_lum + w_hi * hi_lum;

                r = clamp01(r + (tr - t_lum) + dlum);
                g = clamp01(g + (tg - t_lum) + dlum);
                b = clamp01(b + (tb - t_lum) + dlum);
            }

            if (has_sel_color && sel_36) {
                float max_c = r > g ? (r > b ? r : b) : (g > b ? g : b);
                float min_c = r < g ? (r < b ? r : b) : (g < b ? g : b);
                float mid_c = r + g + b - max_c - min_c;

                float bw[9];
                bw[0] = (r >= g && r >= b) ? (max_c - mid_c) : 0.0f;
                bw[1] = (b <= r && b <= g) ? (mid_c - min_c) : 0.0f;
                bw[2] = (g >= r && g >= b) ? (max_c - mid_c) : 0.0f;
                bw[3] = (r <= g && r <= b) ? (mid_c - min_c) : 0.0f;
                bw[4] = (b >= r && b >= g) ? (max_c - mid_c) : 0.0f;
                bw[5] = (g <= r && g <= b) ? (mid_c - min_c) : 0.0f;
                bw[6] = (min_c > 0.5f) ? ((min_c - 0.5f) * 2.0f) : 0.0f;
                bw[7] = clamp01(1.0f - (fabsf(max_c - 0.5f) + fabsf(min_c - 0.5f)));
                bw[8] = (max_c < 0.5f) ? ((0.5f - max_c) * 2.0f) : 0.0f;

                float tot_c = 0.0f, tot_m = 0.0f, tot_y = 0.0f, tot_k = 0.0f;
                for (int k = 0; k < 9; k++) {
                    float wk = bw[k];
                    if (wk > 0.001f) {
                        const float* sp = sel_36 + k * 4;
                        tot_c += wk * sp[0];
                        tot_m += wk * sp[1];
                        tot_y += wk * sp[2];
                        tot_k += wk * sp[3];
                    }
                }

                float sc = tot_c + tot_k;
                float sm = tot_m + tot_k;
                float sy = tot_y + tot_k;
                if (fabsf(sc) > 0.001f) {
                    r += (sc > 0.0f) ? (-sc * (0.28f + 0.72f * r) * 0.72f) : ((-sc) * (0.28f + 0.72f * (1.0f - r)) * 0.72f);
                }
                if (fabsf(sm) > 0.001f) {
                    g += (sm > 0.0f) ? (-sm * (0.28f + 0.72f * g) * 0.72f) : ((-sm) * (0.28f + 0.72f * (1.0f - g)) * 0.72f);
                }
                if (fabsf(sy) > 0.001f) {
                    b += (sy > 0.0f) ? (-sy * (0.28f + 0.72f * b) * 0.72f) : ((-sy) * (0.28f + 0.72f * (1.0f - b)) * 0.72f);
                }
                r = clamp01(r);
                g = clamp01(g);
                b = clamp01(b);
            }

            if (do_lut) {
                float rf = clamp01(r) * lut_scale;
                float gf = clamp01(g) * lut_scale;
                float bf = clamp01(b) * lut_scale;
                int r0 = (int)rf; if (r0 > lut_max_i) r0 = lut_max_i;
                int g0 = (int)gf; if (g0 > lut_max_i) g0 = lut_max_i;
                int b0 = (int)bf; if (b0 > lut_max_i) b0 = lut_max_i;
                float fr = rf - (float)r0;
                float fg = gf - (float)g0;
                float fb = bf - (float)b0;

                const float* c000 = lut3d + ((b0 * lut_n2) + (g0 * lut_n) + r0) * 3;
                const float* c100 = c000 + 3;
                const float* c010 = c000 + lut_n * 3;
                const float* c110 = c010 + 3;
                const float* c001 = c000 + lut_n2 * 3;
                const float* c101 = c001 + 3;
                const float* c011 = c001 + lut_n * 3;
                const float* c111 = c011 + 3;

                float ifr = 1.0f - fr, ifg = 1.0f - fg, ifb = 1.0f - fb;
                float w000 = ifr * ifg * ifb;
                float w100 = fr  * ifg * ifb;
                float w010 = ifr * fg  * ifb;
                float w110 = fr  * fg  * ifb;
                float w001 = ifr * ifg * fb;
                float w101 = fr  * ifg * fb;
                float w011 = ifr * fg  * fb;
                float w111 = fr  * fg  * fb;

                float lr = c000[0]*w000 + c100[0]*w100 + c010[0]*w010 + c110[0]*w110 +
                           c001[0]*w001 + c101[0]*w101 + c011[0]*w011 + c111[0]*w111;
                float lg = c000[1]*w000 + c100[1]*w100 + c010[1]*w010 + c110[1]*w110 +
                           c001[1]*w001 + c101[1]*w101 + c011[1]*w011 + c111[1]*w111;
                float lb = c000[2]*w000 + c100[2]*w100 + c010[2]*w010 + c110[2]*w110 +
                           c001[2]*w001 + c101[2]*w101 + c011[2]*w011 + c111[2]*w111;

                r = clamp01(r + (lr - r) * lut_strength);
                g = clamp01(g + (lg - g) * lut_strength);
                b = clamp01(b + (lb - b) * lut_strength);
            }

            d_row[off]     = clamp_u8(b * 255.0f);
            d_row[off + 1] = clamp_u8(g * 255.0f);
            d_row[off + 2] = clamp_u8(r * 255.0f);
            d_row[off + 3] = alpha;
        }
    }
}

MR_EXPORT int mr_apply_pro_color_grade_and_lut(
    const uint8_t* src_bits,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    const float* wheel_16,
    int has_wheels,
    const float* sel_36,
    int has_sel_color,
    const float* lut3d,
    int lut_size,
    float lut_strength
) {
    if (!src_bits || !dst_bits || width <= 0 || height <= 0) return 0;

    int do_lut = (lut3d != NULL && lut_size >= 2 && fabsf(lut_strength) > 0.002f);
    if (!has_wheels && !has_sel_color && !do_lut) {
        if (src_bits != dst_bits) memcpy(dst_bits, src_bits, (size_t)height * stride);
        return 1;
    }

    float sh_dr = 0, sh_dg = 0, sh_db = 0, sh_lum = 0;
    float md_dr = 0, md_dg = 0, md_db = 0, md_lum = 0;
    float hi_dr = 0, hi_dg = 0, hi_db = 0, hi_lum = 0;
    float pivot = 0.50f, soft_p = 1.25f;

    if (has_wheels && wheel_16) {
        sh_dr = wheel_16[0]; sh_dg = wheel_16[1]; sh_db = wheel_16[2]; sh_lum = wheel_16[3];
        md_dr = wheel_16[4]; md_dg = wheel_16[5]; md_db = wheel_16[6]; md_lum = wheel_16[7];
        hi_dr = wheel_16[8]; hi_dg = wheel_16[9]; hi_db = wheel_16[10]; hi_lum = wheel_16[11];
        float balance  = wheel_16[12];
        float blending = clamp01(wheel_16[13]);
        pivot = 0.50f - balance * 0.28f;
        if (pivot < 0.14f) pivot = 0.14f;
        if (pivot > 0.86f) pivot = 0.86f;
        soft_p = 1.90f - blending * 1.20f;
    }

    float lut_scale = do_lut ? (float)(lut_size - 1) : 0.0f;
    int lut_max_i   = do_lut ? (lut_size - 2) : 0;
    size_t lut_n    = do_lut ? (size_t)lut_size : 0;
    size_t lut_n2   = lut_n * lut_n;

    mr_grade_lut_ctx_t ctx = {
        src_bits, dst_bits, width, stride, has_wheels, has_sel_color, do_lut, lut_max_i,
        wheel_16, sel_36, lut3d,
        sh_dr, sh_dg, sh_db, sh_lum,
        md_dr, md_dg, md_db, md_lum,
        hi_dr, hi_dg, hi_db, hi_lum,
        pivot, soft_p, lut_scale, lut_strength,
        lut_n, lut_n2
    };
    mr_parallel_for_rows(height, 32, mr_grade_lut_rows, &ctx);
    return 1;
}

MR_EXPORT int mr_apply_local_mask_v2(
    const uint8_t* src_bits,
    const uint8_t* ref_bits,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    int mask_type,
    const float* mask_cfg,
    const float* adj_cfg
) {
    if (!src_bits || !dst_bits || !mask_cfg || !adj_cfg || width <= 0 || height <= 0) return 0;
    if (mask_type <= 0) {
        if (src_bits != dst_bits) memcpy(dst_bits, src_bits, (size_t)height * stride);
        return 1;
    }
    const uint8_t* sample_bits = ref_bits ? ref_bits : src_bits;

    float x0      = mask_cfg[0];
    float y0      = mask_cfg[1];
    float x1      = mask_cfg[2];
    float y1      = mask_cfg[3];
    float feather = clamp01(mask_cfg[4]);
    int invert    = mask_cfg[5] > 0.5f;
    float lum_min = clamp01(mask_cfg[6]);
    float lum_max = clamp01(mask_cfg[7]);
    float tr_c    = mask_cfg[8];
    float tg_c    = mask_cfg[9];
    float tb_c    = mask_cfg[10];
    float col_tol = clamp01(mask_cfg[11]);
    int show_tint = mask_cfg[12] > 0.5f;

    if (lum_max < lum_min) {
        float tmp = lum_min; lum_min = lum_max; lum_max = tmp;
    }

    float d_exp  = adj_cfg[0];
    float d_cont = adj_cfg[1];
    float d_sat  = adj_cfg[2];
    float d_temp = adj_cfg[3];
    float d_hue  = adj_cfg[4];

    float dx = x1 - x0;
    float dy = y1 - y0;
    float len2 = dx * dx + dy * dy + 1.0f;
    float rx = fabsf(dx) > 12.0f ? fabsf(dx) : 12.0f;
    float ry = fabsf(dy) > 12.0f ? fabsf(dy) : 12.0f;
    float feath_g = feather * 0.85f + 0.10f;
    float lum_soft = 0.03f + feather * 0.30f;
    float col_inner = col_tol * 0.44f;
    float col_outer = col_inner + 0.035f + feather * 0.28f;
    float exp_m = powf(2.0f, d_exp);

    for (int y = 0; y < height; y++) {
        const uint8_t* s_row = src_bits + (size_t)y * stride;
        const uint8_t* r_row = sample_bits + (size_t)y * stride;
        uint8_t* d_row = dst_bits + (size_t)y * stride;

        for (int x = 0; x < width; x++) {
            int off = x * 4;
            float w = 0.0f;

            if (mask_type == 1) {
                float proj = (((float)x - x0) * dx + ((float)y - y0) * dy) / len2;
                float t = clamp01(1.0f - proj);
                w = t * t * (3.0f - 2.0f * t);
            } else if (mask_type == 2) {
                float ex = ((float)x - x0) / rx;
                float ey = ((float)y - y0) / ry;
                float dist = sqrtf(ex * ex + ey * ey);
                float t = clamp01((1.0f + feath_g * 0.35f - dist) / (feath_g * 1.35f + 1e-4f));
                w = t * t * (3.0f - 2.0f * t);
            } else if (mask_type == 3) {
                // Luminosity Range Mask
                float rb = r_row[off]     * (1.0f / 255.0f);
                float rg = r_row[off + 1] * (1.0f / 255.0f);
                float rr = r_row[off + 2] * (1.0f / 255.0f);
                float lum = 0.2126f * rr + 0.7152f * rg + 0.0722f * rb;
                float w_lo = (lum_min <= 0.002f) ? 1.0f : clamp01((lum - (lum_min - lum_soft)) / (lum_soft + 1e-4f));
                float w_hi = (lum_max >= 0.998f) ? 1.0f : clamp01(((lum_max + lum_soft) - lum) / (lum_soft + 1e-4f));
                float t = w_lo * w_hi;
                w = t * t * (3.0f - 2.0f * t);
            } else if (mask_type == 4) {
                // Smart Eyedropper Perceptual Color Range Mask
                float rb = r_row[off]     * (1.0f / 255.0f);
                float rg = r_row[off + 1] * (1.0f / 255.0f);
                float rr = r_row[off + 2] * (1.0f / 255.0f);
                float dr = rr - tr_c;
                float dg = rg - tg_c;
                float db = rb - tb_c;
                float rmean = (rr + tr_c) * 0.5f;
                float dist = sqrtf(((2.0f + rmean) * dr * dr + 4.0f * dg * dg + (3.0f - rmean) * db * db) * (1.0f / 9.0f));
                float t = clamp01((col_outer - dist) / (col_outer - col_inner + 1e-4f));
                w = t * t * (3.0f - 2.0f * t);
            }

            if (invert) w = 1.0f - w;

            if (w <= 0.003f) {
                d_row[off]     = s_row[off];
                d_row[off + 1] = s_row[off + 1];
                d_row[off + 2] = s_row[off + 2];
                d_row[off + 3] = s_row[off + 3];
                continue;
            }

            float b = s_row[off]     * (1.0f / 255.0f);
            float g = s_row[off + 1] * (1.0f / 255.0f);
            float r = s_row[off + 2] * (1.0f / 255.0f);

            float mr = r, mg = g, mb = b;
            if (fabsf(d_exp) > 0.005f) {
                mr *= exp_m; mg *= exp_m; mb *= exp_m;
            }
            if (fabsf(d_temp) > 0.005f) {
                mr *= (1.0f + d_temp * 0.24f);
                mb *= (1.0f - d_temp * 0.24f);
            }
            if (fabsf(d_cont) > 0.005f) {
                float cs = 1.0f + d_cont * 0.85f;
                mr = (mr - 0.5f) * cs + 0.5f;
                mg = (mg - 0.5f) * cs + 0.5f;
                mb = (mb - 0.5f) * cs + 0.5f;
            }
            if (fabsf(d_hue) > 0.25f) {
                float h_v, s_v, l_v;
                rgb_to_hsl(clamp01(mr), clamp01(mg), clamp01(mb), &h_v, &s_v, &l_v);
                h_v += d_hue;
                while (h_v < 0.0f) h_v += 360.0f;
                while (h_v >= 360.0f) h_v -= 360.0f;
                hsl_to_rgb(h_v, s_v, l_v, &mr, &mg, &mb);
            }
            if (fabsf(d_sat) > 0.005f) {
                float lum = 0.2126f * mr + 0.7152f * mg + 0.0722f * mb;
                float ss = 1.0f + d_sat;
                mr = lum + (mr - lum) * ss;
                mg = lum + (mg - lum) * ss;
                mb = lum + (mb - lum) * ss;
            }

            mr = clamp01(mr); mg = clamp01(mg); mb = clamp01(mb);
            float ob = b * (1.0f - w) + mb * w;
            float og = g * (1.0f - w) + mg * w;
            float or_c = r * (1.0f - w) + mr * w;

            // Optional Lightroom-style Ruby-Red Selection Mask Preview
            if (show_tint) {
                float ov = w * 0.58f;
                or_c = or_c * (1.0f - ov) + 1.0f * ov;
                og   = og   * (1.0f - ov) + 0.14f * ov;
                ob   = ob   * (1.0f - ov) + 0.30f * ov;
            }

            d_row[off]     = clamp_u8(ob * 255.0f);
            d_row[off + 1] = clamp_u8(og * 255.0f);
            d_row[off + 2] = clamp_u8(or_c * 255.0f);
            d_row[off + 3] = s_row[off + 3];
        }
    }
    return 1;
}

MR_EXPORT int mr_apply_local_mask_v3(
    const uint8_t* src_bits,
    const uint8_t* ref_bits,
    const uint8_t* brush_mask_bits,
    int brush_mask_stride,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    int mask_type,
    const float* mask_cfg,
    const float* adj_cfg
) {
    if (!src_bits || !dst_bits || !mask_cfg || !adj_cfg || width <= 0 || height <= 0) return 0;
    if (mask_type <= 0) {
        if (src_bits != dst_bits) memcpy(dst_bits, src_bits, (size_t)height * stride);
        return 1;
    }

    float d_exp     = adj_cfg[0];
    float d_cont    = adj_cfg[1];
    float d_sat     = adj_cfg[2];
    float d_temp    = adj_cfg[3];
    float d_hue     = adj_cfg[4];
    float d_clarity = adj_cfg[5];
    float d_sharpen = adj_cfg[6];
    float d_blur    = adj_cfg[7];

    int need_spatial = (fabsf(d_clarity) > 0.008f || d_sharpen > 0.008f || d_blur > 0.008f);
    uint8_t* snap = NULL;
    const uint8_t* read_src = src_bits;
    if (need_spatial && src_bits == dst_bits) {
        snap = (uint8_t*)malloc((size_t)height * (size_t)stride);
        if (!snap) return 0;
        memcpy(snap, src_bits, (size_t)height * (size_t)stride);
        read_src = snap;
    }
    const uint8_t* sample_bits = (ref_bits && ref_bits != dst_bits) ? ref_bits : read_src;

    float x0      = mask_cfg[0];
    float y0      = mask_cfg[1];
    float x1      = mask_cfg[2];
    float y1      = mask_cfg[3];
    float feather = clamp01(mask_cfg[4]);
    int invert    = mask_cfg[5] > 0.5f;
    float lum_min = clamp01(mask_cfg[6]);
    float lum_max = clamp01(mask_cfg[7]);
    float tr_c    = mask_cfg[8];
    float tg_c    = mask_cfg[9];
    float tb_c    = mask_cfg[10];
    float col_tol = clamp01(mask_cfg[11]);
    int show_tint = mask_cfg[12] > 0.5f;

    if (lum_max < lum_min) {
        float tmp = lum_min; lum_min = lum_max; lum_max = tmp;
    }

    float dx = x1 - x0;
    float dy = y1 - y0;
    float len2 = dx * dx + dy * dy + 1.0f;
    float rx = fabsf(dx) > 12.0f ? fabsf(dx) : 12.0f;
    float ry = fabsf(dy) > 12.0f ? fabsf(dy) : 12.0f;
    float feath_g = feather * 0.85f + 0.10f;
    float lum_soft = 0.03f + feather * 0.30f;
    float col_inner = col_tol * 0.44f;
    float col_outer = col_inner + 0.035f + feather * 0.28f;
    float exp_m = powf(2.0f, d_exp);

    static const int bk_x[12] = { -1, 1, 0, 0, -2, 2, -2, 2, -3, 3, 0, 0 };
    static const int bk_y[12] = { 0, 0, -1, 1, -2, -2, 2, 2, 0, 0, -3, 3 };
    int blur_step = (int)(1.0f + d_blur * 2.5f);

    for (int y = 0; y < height; y++) {
        const uint8_t* s_row = read_src + (size_t)y * stride;
        const uint8_t* r_row = sample_bits + (size_t)y * stride;
        const uint8_t* m_row = (brush_mask_bits != NULL) ? (brush_mask_bits + (size_t)y * brush_mask_stride) : NULL;
        uint8_t* d_row = dst_bits + (size_t)y * stride;

        int ym1 = y > 0 ? y - 1 : 0;
        int yp1 = y < height - 1 ? y + 1 : height - 1;
        int ym2 = y > 2 ? y - 2 : 0;
        int yp2 = y < height - 3 ? y + 2 : height - 1;
        int ym7 = y > 7 ? y - 7 : 0;
        int yp7 = y < height - 8 ? y + 7 : height - 1;

        for (int x = 0; x < width; x++) {
            int off = x * 4;
            float w = 0.0f;

            if (mask_type == 1) {
                float proj = (((float)x - x0) * dx + ((float)y - y0) * dy) / len2;
                float t = clamp01(1.0f - proj);
                w = t * t * (3.0f - 2.0f * t);
            } else if (mask_type == 2) {
                float ex = ((float)x - x0) / rx;
                float ey = ((float)y - y0) / ry;
                float dist = sqrtf(ex * ex + ey * ey);
                float t = clamp01((1.0f + feath_g * 0.35f - dist) / (feath_g * 1.35f + 1e-4f));
                w = t * t * (3.0f - 2.0f * t);
            } else if (mask_type == 3) {
                float rb = r_row[off]     * (1.0f / 255.0f);
                float rg = r_row[off + 1] * (1.0f / 255.0f);
                float rr = r_row[off + 2] * (1.0f / 255.0f);
                float lum = 0.2126f * rr + 0.7152f * rg + 0.0722f * rb;
                float w_lo = (lum_min <= 0.002f) ? 1.0f : clamp01((lum - (lum_min - lum_soft)) / (lum_soft + 1e-4f));
                float w_hi = (lum_max >= 0.998f) ? 1.0f : clamp01(((lum_max + lum_soft) - lum) / (lum_soft + 1e-4f));
                float t = w_lo * w_hi;
                w = t * t * (3.0f - 2.0f * t);
            } else if (mask_type == 4) {
                float rb = r_row[off]     * (1.0f / 255.0f);
                float rg = r_row[off + 1] * (1.0f / 255.0f);
                float rr = r_row[off + 2] * (1.0f / 255.0f);
                float dr = rr - tr_c;
                float dg = rg - tg_c;
                float db = rb - tb_c;
                float rmean = (rr + tr_c) * 0.5f;
                float dist = sqrtf(((2.0f + rmean) * dr * dr + 4.0f * dg * dg + (3.0f - rmean) * db * db) * (1.0f / 9.0f));
                float t = clamp01((col_outer - dist) / (col_outer - col_inner + 1e-4f));
                w = t * t * (3.0f - 2.0f * t);
            } else if (mask_type == 5 && m_row != NULL) {
                w = m_row[x] * (1.0f / 255.0f);
            }

            if (invert) w = 1.0f - w;

            if (w <= 0.003f) {
                d_row[off]     = s_row[off];
                d_row[off + 1] = s_row[off + 1];
                d_row[off + 2] = s_row[off + 2];
                d_row[off + 3] = s_row[off + 3];
                continue;
            }

            float b = s_row[off]     * (1.0f / 255.0f);
            float g = s_row[off + 1] * (1.0f / 255.0f);
            float r = s_row[off + 2] * (1.0f / 255.0f);

            float mr = r, mg = g, mb = b;

            // Optional Local Bokeh Softening (background blur)
            if (d_blur > 0.008f) {
                float sb = (float)s_row[off], sg = (float)s_row[off + 1], sr = (float)s_row[off + 2];
                for (int k = 0; k < 12; k++) {
                    int nx = x + bk_x[k] * blur_step;
                    int ny = y + bk_y[k] * blur_step;
                    if (nx < 0) nx = 0; else if (nx >= width) nx = width - 1;
                    if (ny < 0) ny = 0; else if (ny >= height) ny = height - 1;
                    const uint8_t* np = read_src + (size_t)ny * stride + nx * 4;
                    sb += np[0]; sg += np[1]; sr += np[2];
                }
                float bm = clamp01(d_blur * 0.92f);
                mb = mb * (1.0f - bm) + (sb * (1.0f / (13.0f * 255.0f))) * bm;
                mg = mg * (1.0f - bm) + (sg * (1.0f / (13.0f * 255.0f))) * bm;
                mr = mr * (1.0f - bm) + (sr * (1.0f / (13.0f * 255.0f))) * bm;
            }

            // Optional Local Midtone Clarity
            if (fabsf(d_clarity) > 0.008f) {
                int xm7 = x > 7 ? x - 7 : 0;
                int xp7 = x < width - 8 ? x + 7 : width - 1;
                const uint8_t* pN  = read_src + (size_t)ym7 * stride + x * 4;
                const uint8_t* pS  = read_src + (size_t)yp7 * stride + x * 4;
                const uint8_t* pW  = s_row + xm7 * 4;
                const uint8_t* pE  = s_row + xp7 * 4;
                const uint8_t* pNW = read_src + (size_t)ym7 * stride + xm7 * 4;
                const uint8_t* pNE = read_src + (size_t)ym7 * stride + xp7 * 4;
                const uint8_t* pSW = read_src + (size_t)yp7 * stride + xm7 * 4;
                const uint8_t* pSE = read_src + (size_t)yp7 * stride + xp7 * 4;
                float wb = (pN[0] + pS[0] + pW[0] + pE[0] + pNW[0] + pNE[0] + pSW[0] + pSE[0]) * (1.0f / (8.0f * 255.0f));
                float wg = (pN[1] + pS[1] + pW[1] + pE[1] + pNW[1] + pNE[1] + pSW[1] + pSE[1]) * (1.0f / (8.0f * 255.0f));
                float wr = (pN[2] + pS[2] + pW[2] + pE[2] + pNW[2] + pNE[2] + pSW[2] + pSE[2]) * (1.0f / (8.0f * 255.0f));
                float lum01 = clamp01(0.2126f * mr + 0.7152f * mg + 0.0722f * mb);
                float c_amt = d_clarity * 0.72f * (0.28f + 0.72f * 4.0f * lum01 * (1.0f - lum01));
                mb += (mb - wb) * c_amt;
                mg += (mg - wg) * c_amt;
                mr += (mr - wr) * c_amt;
            }

            // Optional Local Luminance Anti-Halo Multi-Scale Smart Sharpen
            if (d_sharpen > 0.008f) {
                int xm1 = x > 0 ? x - 1 : 0;
                int xp1 = x < width - 1 ? x + 1 : width - 1;
                int xm2 = x > 2 ? x - 2 : 0;
                int xp2 = x < width - 3 ? x + 2 : width - 1;

                const uint8_t* uN = read_src + (size_t)ym1 * stride + x * 4;
                const uint8_t* uS = read_src + (size_t)yp1 * stride + x * 4;
                const uint8_t* uW = s_row + xm1 * 4;
                const uint8_t* uE = s_row + xp1 * 4;
                float l1 = (
                    0.2126f * (uN[2] + uS[2] + uW[2] + uE[2]) +
                    0.7152f * (uN[1] + uS[1] + uW[1] + uE[1]) +
                    0.0722f * (uN[0] + uS[0] + uW[0] + uE[0])
                ) * (1.0f / (4.0f * 255.0f));

                const uint8_t* mN  = read_src + (size_t)ym2 * stride + x * 4;
                const uint8_t* mS  = read_src + (size_t)yp2 * stride + x * 4;
                const uint8_t* mW  = s_row + xm2 * 4;
                const uint8_t* mE  = s_row + xp2 * 4;
                const uint8_t* mNW = read_src + (size_t)ym2 * stride + xm2 * 4;
                const uint8_t* mNE = read_src + (size_t)ym2 * stride + xp2 * 4;
                const uint8_t* mSW = read_src + (size_t)yp2 * stride + xm2 * 4;
                const uint8_t* mSE = read_src + (size_t)yp2 * stride + xp2 * 4;
                float l2 = (
                    0.2126f * (mN[2] + mS[2] + mW[2] + mE[2] + mNW[2] + mNE[2] + mSW[2] + mSE[2]) +
                    0.7152f * (mN[1] + mS[1] + mW[1] + mE[1] + mNW[1] + mNE[1] + mSW[1] + mSE[1]) +
                    0.0722f * (mN[0] + mS[0] + mW[0] + mE[0] + mNW[0] + mNE[0] + mSW[0] + mSE[0])
                ) * (1.0f / (8.0f * 255.0f));

                float lc = 0.2126f * r + 0.7152f * g + 0.0722f * b;
                float d1 = lc - l1;
                float d2 = lc - l2;
                float emag = fabsf(d2) + 0.6f * fabsf(d1);
                float gate = clamp01((emag - 0.008f) * 45.0f);
                float raw_dl = (d1 * 1.45f + d2 * 0.72f) * d_sharpen * gate;
                float max_h = 0.08f + d_sharpen * 0.06f;
                float dl = tanhf(raw_dl / max_h) * max_h;
                mr += dl; mg += dl; mb += dl;
            }

            if (fabsf(d_exp) > 0.005f) {
                mr *= exp_m; mg *= exp_m; mb *= exp_m;
            }
            if (fabsf(d_temp) > 0.005f) {
                mr *= (1.0f + d_temp * 0.24f);
                mb *= (1.0f - d_temp * 0.24f);
            }
            if (fabsf(d_cont) > 0.005f) {
                float cs = 1.0f + d_cont * 0.85f;
                mr = (mr - 0.5f) * cs + 0.5f;
                mg = (mg - 0.5f) * cs + 0.5f;
                mb = (mb - 0.5f) * cs + 0.5f;
            }
            if (fabsf(d_hue) > 0.25f) {
                float h_v, s_v, l_v;
                rgb_to_hsl(clamp01(mr), clamp01(mg), clamp01(mb), &h_v, &s_v, &l_v);
                h_v += d_hue;
                while (h_v < 0.0f) h_v += 360.0f;
                while (h_v >= 360.0f) h_v -= 360.0f;
                hsl_to_rgb(h_v, s_v, l_v, &mr, &mg, &mb);
            }
            if (fabsf(d_sat) > 0.005f) {
                float lum = 0.2126f * mr + 0.7152f * mg + 0.0722f * mb;
                float ss = 1.0f + d_sat;
                mr = lum + (mr - lum) * ss;
                mg = lum + (mg - lum) * ss;
                mb = lum + (mb - lum) * ss;
            }

            mr = clamp01(mr); mg = clamp01(mg); mb = clamp01(mb);
            float ob   = b * (1.0f - w) + mb * w;
            float og   = g * (1.0f - w) + mg * w;
            float or_c = r * (1.0f - w) + mr * w;

            if (show_tint) {
                float ov = w * 0.56f;
                or_c = or_c * (1.0f - ov) + 1.0f * ov;
                og   = og   * (1.0f - ov) + 0.14f * ov;
                ob   = ob   * (1.0f - ov) + 0.30f * ov;
            }

            d_row[off]     = clamp_u8(ob * 255.0f);
            d_row[off + 1] = clamp_u8(og * 255.0f);
            d_row[off + 2] = clamp_u8(or_c * 255.0f);
            d_row[off + 3] = s_row[off + 3];
        }
    }

    free(snap);
    return 1;
}

MR_EXPORT int mr_apply_clipping_warning(
    uint8_t* bits,
    int width,
    int height,
    int stride,
    int hi_thresh,
    int lo_thresh
) {
    if (!bits || width <= 0 || height <= 0) return 0;
    for (int y = 0; y < height; y++) {
        uint8_t* row = bits + (size_t)y * stride;
        for (int x = 0; x < width; x++) {
            int off = x * 4;
            if (row[off + 3] < 16) continue;
            int b = row[off], g = row[off + 1], r = row[off + 2];
            int stripe = (((x + y) >> 2) & 1);
            if (r >= hi_thresh || g >= hi_thresh || b >= hi_thresh) {
                if (stripe) {
                    row[off]     = 42;
                    row[off + 1] = 28;
                    row[off + 2] = 255;
                } else {
                    row[off]     = (uint8_t)(b * 0.35f + 25.0f);
                    row[off + 1] = (uint8_t)(g * 0.30f + 18.0f);
                    row[off + 2] = 255;
                }
            } else if (r <= lo_thresh && g <= lo_thresh && b <= lo_thresh) {
                if (stripe) {
                    row[off]     = 255;
                    row[off + 1] = 132;
                    row[off + 2] = 28;
                } else {
                    row[off]     = 235;
                    row[off + 1] = 88;
                    row[off + 2] = 20;
                }
            }
        }
    }
    return 1;
}

static inline float lanczos3_w(float x) {
    float ax = fabsf(x);
    if (ax < 1e-5f) return 1.0f;
    if (ax >= 3.0f) return 0.0f;
    float pix = 3.14159265f * ax;
    return (sinf(pix) / pix) * (sinf(pix * (1.0f / 3.0f)) / (pix * (1.0f / 3.0f)));
}

typedef struct {
    const uint8_t* src_bits;
    float* tmp_h;
    uint8_t* dst_bits;
    const uint8_t* snap;
    int src_w, src_h, dst_w, dst_h, src_stride, dst_stride;
    float hw[2][6];
    float gain;
} mr_up2x_ctx_t;

static void mr_up2x_horiz_rows(int y0, int y1, void* p_ctx) {
    const mr_up2x_ctx_t* c = (const mr_up2x_ctx_t*)p_ctx;
    int src_w = c->src_w, dst_w = c->dst_w, src_stride = c->src_stride;
    for (int y = y0; y < y1; y++) {
        const uint8_t* srow = c->src_bits + (size_t)y * src_stride;
        float* trow = c->tmp_h + (size_t)y * dst_w * 4;
        for (int x = 0; x < src_w; x++) {
            for (int phase = 0; phase < 2; phase++) {
                float acc[4] = {0, 0, 0, 0};
                float mn[4] = {255, 255, 255, 255};
                float mx[4] = {0, 0, 0, 0};
                for (int k = 0; k < 6; k++) {
                    int sx = x + (k - 2);
                    if (sx < 0) sx = 0; else if (sx >= src_w) sx = src_w - 1;
                    const uint8_t* sp = srow + sx * 4;
                    float wk = c->hw[phase][k];
                    for (int ch = 0; ch < 4; ch++) {
                        float v = (float)sp[ch];
                        acc[ch] += v * wk;
                        if (k >= 1 && k <= 4) {
                            if (v < mn[ch]) mn[ch] = v;
                            if (v > mx[ch]) mx[ch] = v;
                        }
                    }
                }
                float* dp = trow + (x * 2 + phase) * 4;
                for (int ch = 0; ch < 4; ch++) {
                    float v = acc[ch];
                    if (v < mn[ch]) v = mn[ch];
                    if (v > mx[ch]) v = mx[ch];
                    dp[ch] = v;
                }
            }
        }
    }
}

static void mr_up2x_vert_rows(int y0, int y1, void* p_ctx) {
    const mr_up2x_ctx_t* c = (const mr_up2x_ctx_t*)p_ctx;
    int src_h = c->src_h, dst_w = c->dst_w, dst_stride = c->dst_stride;
    for (int y = y0; y < y1; y++) {
        for (int phase = 0; phase < 2; phase++) {
            uint8_t* drow = c->dst_bits + (size_t)(y * 2 + phase) * dst_stride;
            for (int dx = 0; dx < dst_w; dx++) {
                float acc[4] = {0, 0, 0, 0};
                float mn[4] = {255, 255, 255, 255};
                float mx[4] = {0, 0, 0, 0};
                for (int k = 0; k < 6; k++) {
                    int sy = y + (k - 2);
                    if (sy < 0) sy = 0; else if (sy >= src_h) sy = src_h - 1;
                    const float* tp = c->tmp_h + ((size_t)sy * dst_w + dx) * 4;
                    float wk = c->hw[phase][k];
                    for (int ch = 0; ch < 4; ch++) {
                        float v = tp[ch];
                        acc[ch] += v * wk;
                        if (k >= 1 && k <= 4) {
                            if (v < mn[ch]) mn[ch] = v;
                            if (v > mx[ch]) mx[ch] = v;
                        }
                    }
                }
                int off = dx * 4;
                for (int ch = 0; ch < 4; ch++) {
                    float v = acc[ch];
                    if (v < mn[ch]) v = mn[ch];
                    if (v > mx[ch]) v = mx[ch];
                    drow[off + ch] = clamp_u8(v);
                }
            }
        }
    }
}

static void mr_up2x_detail_rows(int y0, int y1, void* p_ctx) {
    const mr_up2x_ctx_t* c = (const mr_up2x_ctx_t*)p_ctx;
    int dst_w = c->dst_w, dst_h = c->dst_h, dst_stride = c->dst_stride;
    float gain = c->gain;
    int ys = y0 < 1 ? 1 : y0;
    int ye = y1 > dst_h - 1 ? dst_h - 1 : y1;
    for (int y = ys; y < ye; y++) {
        const uint8_t* s_prev = c->snap + (size_t)(y - 1) * dst_stride;
        const uint8_t* s_cur  = c->snap + (size_t)y * dst_stride;
        const uint8_t* s_next = c->snap + (size_t)(y + 1) * dst_stride;
        uint8_t* drow = c->dst_bits + (size_t)y * dst_stride;
        for (int x = 1; x < dst_w - 1; x++) {
            int o = x * 4;
            float lc = 0.2126f * s_cur[o + 2] + 0.7152f * s_cur[o + 1] + 0.0722f * s_cur[o];
            float lavg = (
                0.2126f * (s_prev[o + 2] + s_next[o + 2] + s_cur[o - 2] + s_cur[o + 6]) +
                0.7152f * (s_prev[o + 1] + s_next[o + 1] + s_cur[o - 3] + s_cur[o + 5]) +
                0.0722f * (s_prev[o]     + s_next[o]     + s_cur[o - 4] + s_cur[o + 4])
            ) * 0.25f;
            float diff = lc - lavg;
            float gate = clamp01((fabsf(diff) - 1.5f) * 0.25f);
            float dl = tanhf((diff * gain * gate) / 14.0f) * 14.0f;
            drow[o]     = clamp_u8((float)s_cur[o]     + dl);
            drow[o + 1] = clamp_u8((float)s_cur[o + 1] + dl);
            drow[o + 2] = clamp_u8((float)s_cur[o + 2] + dl);
        }
    }
}

MR_EXPORT int mr_upscale_2x_edge_hd(
    const uint8_t* src_bits,
    uint8_t* dst_bits,
    int src_w,
    int src_h,
    int src_stride,
    int dst_stride,
    float detail_boost
) {
    if (!src_bits || !dst_bits || src_w <= 1 || src_h <= 1) return 0;
    int dst_w = src_w * 2;
    int dst_h = src_h * 2;

    float* tmp_h = (float*)malloc((size_t)dst_w * (size_t)src_h * 4 * sizeof(float));
    if (!tmp_h) return 0;

    mr_up2x_ctx_t ctx;
    ctx.src_bits = src_bits;
    ctx.tmp_h = tmp_h;
    ctx.dst_bits = dst_bits;
    ctx.snap = NULL;
    ctx.src_w = src_w; ctx.src_h = src_h;
    ctx.dst_w = dst_w; ctx.dst_h = dst_h;
    ctx.src_stride = src_stride; ctx.dst_stride = dst_stride;
    ctx.gain = clamp01(detail_boost) * 0.85f;

    for (int phase = 0; phase < 2; phase++) {
        float off_f = (phase == 0) ? -0.25f : 0.25f;
        float wsum = 0.0f;
        for (int k = 0; k < 6; k++) {
            ctx.hw[phase][k] = lanczos3_w((float)(k - 2) - off_f);
            wsum += ctx.hw[phase][k];
        }
        for (int k = 0; k < 6; k++) ctx.hw[phase][k] /= wsum;
    }

    mr_parallel_for_rows(src_h, 24, mr_up2x_horiz_rows, &ctx);
    mr_parallel_for_rows(src_h, 24, mr_up2x_vert_rows, &ctx);
    free(tmp_h);

    if (detail_boost > 0.01f) {
        uint8_t* snap = (uint8_t*)malloc((size_t)dst_h * (size_t)dst_stride);
        if (snap) {
            memcpy(snap, dst_bits, (size_t)dst_h * (size_t)dst_stride);
            ctx.snap = snap;
            mr_parallel_for_rows(dst_h, 32, mr_up2x_detail_rows, &ctx);
            free(snap);
        }
    }
    return 1;
}

static inline void sample_bilinear_argb(
    const uint8_t* src, int w, int h, int stride, float fx, float fy, uint8_t out_bgra[4]
) {
    if (fx < 0.0f) fx = 0.0f; else if (fx > (float)(w - 1)) fx = (float)(w - 1);
    if (fy < 0.0f) fy = 0.0f; else if (fy > (float)(h - 1)) fy = (float)(h - 1);
    int x0 = (int)fx;
    int y0 = (int)fy;
    int x1 = x0 + 1 < w ? x0 + 1 : w - 1;
    int y1 = y0 + 1 < h ? y0 + 1 : h - 1;
    float tx = fx - (float)x0;
    float ty = fy - (float)y0;
    float w00 = (1.0f - tx) * (1.0f - ty);
    float w10 = tx * (1.0f - ty);
    float w01 = (1.0f - tx) * ty;
    float w11 = tx * ty;
    const uint8_t* p00 = src + (size_t)y0 * stride + x0 * 4;
    const uint8_t* p10 = src + (size_t)y0 * stride + x1 * 4;
    const uint8_t* p01 = src + (size_t)y1 * stride + x0 * 4;
    const uint8_t* p11 = src + (size_t)y1 * stride + x1 * 4;
    for (int c = 0; c < 4; c++) {
        float v = p00[c] * w00 + p10[c] * w10 + p01[c] * w01 + p11[c] * w11;
        out_bgra[c] = clamp_u8(v);
    }
}

static inline void geom_map_point(
    float u, float v, float cx, float cy, float cos_a, float sin_a,
    float kh, float kv, float zoom_inv, float* out_sx, float* out_sy
) {
    float uz = u * zoom_inv;
    float vz = v * zoom_inv;
    float denom = 1.0f + kh * uz + kv * vz;
    if (denom < 0.22f) denom = 0.22f;
    float px = (uz / denom) * cx;
    float py = (vz / denom) * cy;
    float rx = px * cos_a + py * sin_a;
    float ry = -px * sin_a + py * cos_a;
    *out_sx = rx + cx;
    *out_sy = ry + cy;
}

MR_EXPORT int mr_apply_straighten_and_perspective(
    const uint8_t* src_bits,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    float angle_deg,
    float persp_h,
    float persp_v,
    int auto_crop
) {
    if (!src_bits || !dst_bits || width <= 2 || height <= 2) return 0;
    if (fabsf(angle_deg) < 0.02f && fabsf(persp_h) < 0.1f && fabsf(persp_v) < 0.1f) {
        if (src_bits != dst_bits) memcpy(dst_bits, src_bits, (size_t)height * stride);
        return 1;
    }

    uint8_t* snap = NULL;
    const uint8_t* read_src = src_bits;
    if (src_bits == dst_bits) {
        snap = (uint8_t*)malloc((size_t)height * (size_t)stride);
        if (!snap) return 0;
        memcpy(snap, src_bits, (size_t)height * (size_t)stride);
        read_src = snap;
    }

    float cx = (float)(width - 1) * 0.5f;
    float cy = (float)(height - 1) * 0.5f;
    float rad = angle_deg * (3.14159265f / 180.0f);
    float cos_a = cosf(rad);
    float sin_a = sinf(rad);
    float kh = persp_h * 0.0055f;
    float kv = persp_v * 0.0055f;

    // Binary-search exact largest zoom_inv in (0.25, 1.0] so all 4 corners stay inside source frame (zero black corners)
    float zoom_inv = 1.0f;
    if (auto_crop) {
        float lo = 0.25f, hi = 1.0f;
        static const float cu[4] = { -1.0f, 1.0f, -1.0f, 1.0f };
        static const float cv[4] = { -1.0f, -1.0f, 1.0f, 1.0f };
        for (int it = 0; it < 14; it++) {
            float mid = 0.5f * (lo + hi);
            int inside = 1;
            for (int c = 0; c < 4; c++) {
                float sx, sy;
                geom_map_point(cu[c], cv[c], cx, cy, cos_a, sin_a, kh, kv, mid, &sx, &sy);
                if (sx < 0.0f || sx > (float)(width - 1) || sy < 0.0f || sy > (float)(height - 1)) {
                    inside = 0;
                    break;
                }
            }
            if (inside) lo = mid; else hi = mid;
        }
        zoom_inv = lo;
    }

    float inv_cx = 1.0f / (cx > 1.0f ? cx : 1.0f);
    float inv_cy = 1.0f / (cy > 1.0f ? cy : 1.0f);

    for (int y = 0; y < height; y++) {
        uint8_t* drow = dst_bits + (size_t)y * stride;
        float v = ((float)y - cy) * inv_cy;
        for (int x = 0; x < width; x++) {
            float u = ((float)x - cx) * inv_cx;
            float sx, sy;
            geom_map_point(u, v, cx, cy, cos_a, sin_a, kh, kv, zoom_inv, &sx, &sy);
            int off = x * 4;
            if (!auto_crop && (sx < 0.0f || sx > (float)(width - 1) || sy < 0.0f || sy > (float)(height - 1))) {
                drow[off] = 14; drow[off + 1] = 17; drow[off + 2] = 23; drow[off + 3] = 255;
            } else {
                uint8_t px[4];
                sample_bilinear_argb(read_src, width, height, stride, sx, sy, px);
                drow[off] = px[0]; drow[off + 1] = px[1]; drow[off + 2] = px[2]; drow[off + 3] = px[3];
            }
        }
    }

    free(snap);
    return 1;
}

MR_EXPORT int mr_inpaint_object_removal(
    const uint8_t* src_bits,
    const uint8_t* mask_bits,
    int mask_stride,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    int iterations
) {
    if (!src_bits || !mask_bits || !dst_bits || width <= 4 || height <= 4) return 0;
    if (src_bits != dst_bits) {
        memcpy(dst_bits, src_bits, (size_t)height * (size_t)stride);
    }

    // 1. Find tight bounding box of painted mask (> 16)
    int min_x = width, min_y = height, max_x = -1, max_y = -1;
    for (int y = 0; y < height; y++) {
        const uint8_t* mrow = mask_bits + (size_t)y * mask_stride;
        for (int x = 0; x < width; x++) {
            if (mrow[x] > 16) {
                if (x < min_x) min_x = x;
                if (x > max_x) max_x = x;
                if (y < min_y) min_y = y;
                if (y > max_y) max_y = y;
            }
        }
    }
    if (max_x < min_x || max_y < min_y) return 1;

    int pad = 20;
    int rx0 = min_x - pad; if (rx0 < 0) rx0 = 0;
    int ry0 = min_y - pad; if (ry0 < 0) ry0 = 0;
    int rx1 = max_x + pad; if (rx1 >= width) rx1 = width - 1;
    int ry1 = max_y + pad; if (ry1 >= height) ry1 = height - 1;
    int rw = rx1 - rx0 + 1;
    int rh = ry1 - ry0 + 1;

    uint8_t* known = (uint8_t*)malloc((size_t)rw * (size_t)rh);
    uint8_t* orig_hole = (uint8_t*)malloc((size_t)rw * (size_t)rh);
    float* fbuf = (float*)malloc((size_t)rw * (size_t)rh * 3 * sizeof(float));
    float* fnext = (float*)malloc((size_t)rw * (size_t)rh * 3 * sizeof(float));
    if (!known || !orig_hole || !fbuf || !fnext) {
        free(known); free(orig_hole); free(fbuf); free(fnext);
        return 0;
    }

    int unknown_cnt = 0;
    for (int y = 0; y < rh; y++) {
        const uint8_t* srow = src_bits + (size_t)(ry0 + y) * stride;
        const uint8_t* mrow = mask_bits + (size_t)(ry0 + y) * mask_stride;
        for (int x = 0; x < rw; x++) {
            int idx = y * rw + x;
            int gx = rx0 + x;
            int is_hole = (mrow[gx] > 16) ? 1 : 0;
            orig_hole[idx] = (uint8_t)is_hole;
            known[idx] = (uint8_t)(1 - is_hole);
            if (is_hole) unknown_cnt++;
            int o = gx * 4;
            fbuf[idx * 3 + 0] = (float)srow[o];
            fbuf[idx * 3 + 1] = (float)srow[o + 1];
            fbuf[idx * 3 + 2] = (float)srow[o + 2];
        }
    }

    // 2. Onion-peel inward fill using inverse-distance weighted known 5x5 neighborhood
    int safety = rw + rh + 8;
    while (unknown_cnt > 0 && safety-- > 0) {
        int filled_this_wave = 0;
        memcpy(fnext, fbuf, (size_t)rw * (size_t)rh * 3 * sizeof(float));
        for (int y = 0; y < rh; y++) {
            for (int x = 0; x < rw; x++) {
                int idx = y * rw + x;
                if (known[idx]) continue;
                // Check if adjacent (4-connected) to a previously known pixel (== 1)
                int adj = 0;
                if (x > 0 && known[idx - 1] == 1) adj = 1;
                else if (x + 1 < rw && known[idx + 1] == 1) adj = 1;
                else if (y > 0 && known[idx - rw] == 1) adj = 1;
                else if (y + 1 < rh && known[idx + rw] == 1) adj = 1;
                if (!adj) continue;

                float sb = 0.0f, sg = 0.0f, sr = 0.0f, wsum = 0.0f;
                for (int dy = -2; dy <= 2; dy++) {
                    int ny = y + dy;
                    if (ny < 0 || ny >= rh) continue;
                    for (int dx = -2; dx <= 2; dx++) {
                        int nx = x + dx;
                        if (nx < 0 || nx >= rw) continue;
                        int nidx = ny * rw + nx;
                        if (known[nidx] != 1) continue;
                        float d2 = (float)(dx * dx + dy * dy);
                        float w = 1.0f / (d2 + 0.25f);
                        sb += fbuf[nidx * 3 + 0] * w;
                        sg += fbuf[nidx * 3 + 1] * w;
                        sr += fbuf[nidx * 3 + 2] * w;
                        wsum += w;
                    }
                }
                if (wsum > 1e-5f) {
                    fnext[idx * 3 + 0] = sb / wsum;
                    fnext[idx * 3 + 1] = sg / wsum;
                    fnext[idx * 3 + 2] = sr / wsum;
                    known[idx] = 2; // Mark newly filled in this wave
                    filled_this_wave++;
                }
            }
        }
        if (filled_this_wave == 0) break;
        for (int i = 0; i < rw * rh; i++) {
            if (known[i] == 2) {
                known[i] = 1;
                unknown_cnt--;
            }
        }
        memcpy(fbuf, fnext, (size_t)rw * (size_t)rh * 3 * sizeof(float));
    }

    // 3. Harmonic Poisson relaxation passes inside the hole for seamless lighting gradient continuity
    int iters = iterations > 0 ? iterations : 14;
    if (iters > 40) iters = 40;
    for (int it = 0; it < iters; it++) {
        for (int y = 1; y < rh - 1; y++) {
            for (int x = 1; x < rw - 1; x++) {
                int idx = y * rw + x;
                if (!orig_hole[idx]) continue;
                int iL = idx - 1, iR = idx + 1, iU = idx - rw, iD = idx + rw;
                for (int c = 0; c < 3; c++) {
                    float avg = 0.25f * (
                        fbuf[iL * 3 + c] + fbuf[iR * 3 + c] + fbuf[iU * 3 + c] + fbuf[iD * 3 + c]
                    );
                    fbuf[idx * 3 + c] = fbuf[idx * 3 + c] * 0.25f + avg * 0.75f;
                }
            }
        }
    }

    // 4. Write seamlessly blended result back with subtle local texture micro-variation so it blends organically
    for (int y = 0; y < rh; y++) {
        uint8_t* drow = dst_bits + (size_t)(ry0 + y) * stride;
        const uint8_t* mrow = mask_bits + (size_t)(ry0 + y) * mask_stride;
        for (int x = 0; x < rw; x++) {
            int idx = y * rw + x;
            if (!orig_hole[idx]) continue;
            int gx = rx0 + x;
            int o = gx * 4;
            float alpha = clamp01((float)mrow[gx] / 180.0f);
            // Subtle deterministic micro-grain matching photo sensor noise
            uint32_t h_v = (uint32_t)(gx * 374761393u + (ry0 + y) * 668265263u);
            h_v = (h_v ^ (h_v >> 13)) * 1274126177u;
            float n_val = (((float)(h_v & 255u) * (1.0f / 255.0f)) - 0.5f) * 3.5f;
            float nb = fbuf[idx * 3 + 0] + n_val;
            float ng = fbuf[idx * 3 + 1] + n_val;
            float nr = fbuf[idx * 3 + 2] + n_val;
            drow[o]     = clamp_u8((float)drow[o]     * (1.0f - alpha) + nb * alpha);
            drow[o + 1] = clamp_u8((float)drow[o + 1] * (1.0f - alpha) + ng * alpha);
            drow[o + 2] = clamp_u8((float)drow[o + 2] * (1.0f - alpha) + nr * alpha);
        }
    }

    free(known);
    free(orig_hole);
    free(fbuf);
    free(fnext);
    return 1;
}

/* ============================================================================
 * v7 Native C Kernel 1: Portrait Skin Tone Evening, Anti-Shine & Lens CA Defringe
 * ============================================================================ */
MR_EXPORT int mr_apply_portrait_and_defringe(
    const uint8_t* src_bits,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    float skin_even_01,
    float anti_shine_01,
    float ca_defringe_01
) {
    if (!src_bits || !dst_bits || width <= 2 || height <= 2) return 0;
    size_t total_bytes = (size_t)height * (size_t)stride;
    uint8_t* work = (uint8_t*)malloc(total_bytes);
    if (!work) return 0;
    memcpy(work, src_bits, total_bytes);

    int do_skin = (skin_even_01 > 0.005f || anti_shine_01 > 0.005f);
    int do_ca   = (ca_defringe_01 > 0.005f);

    if (do_skin) {
        for (int y = 0; y < height; y++) {
            const uint8_t* srow = src_bits + (size_t)y * stride;
            uint8_t* drow = work + (size_t)y * stride;
            for (int x = 0; x < width; x++) {
                int o = x * 4;
                float b = (float)srow[o] * (1.0f / 255.0f);
                float g = (float)srow[o + 1] * (1.0f / 255.0f);
                float r = (float)srow[o + 2] * (1.0f / 255.0f);
                float h, s, l;
                rgb_to_hsl(r, g, b, &h, &s, &l);

                // Smooth skin hue mask: warm peach/tan/olive hues (3°..48°, wrap near 358°)
                float h_dist = 100.0f;
                if (h >= 0.0f && h <= 55.0f) h_dist = fabsf(h - 22.0f);
                else if (h >= 348.0f) h_dist = fabsf(360.0f - h + 22.0f);
                float w_h = clamp01(1.0f - (h_dist - 14.0f) * (1.0f / 18.0f));
                float w_s = clamp01((s - 0.06f) * 6.0f) * clamp01((0.76f - s) * 4.0f);
                float w_l = clamp01((l - 0.18f) * 5.0f) * clamp01((0.97f - l) * 6.0f);
                float skin_w = w_h * w_s * w_l;

                // Anti-shine catches specular highlights on skin using HSV saturation (chroma/maxv),
                // because HSL saturation inflates artificially near white (L -> 1.0)!
                float shine_w = 0.0f;
                if (anti_shine_01 > 0.005f && l > 0.72f && r >= b * 0.95f && r >= g * 0.93f) {
                    float maxv_c = r > g ? (r > b ? r : b) : (g > b ? g : b);
                    float minv_c = r < g ? (r < b ? r : b) : (g < b ? g : b);
                    float hsv_s = (maxv_c - minv_c) / (maxv_c + 1e-5f);
                    float w_hi = clamp01((l - 0.72f) * 4.5f);
                    float w_lows = clamp01((0.38f - hsv_s) * 3.8f);
                    shine_w = w_hi * w_lows * (0.40f + 0.60f * w_h);
                }

                if (skin_w < 0.02f && shine_w < 0.02f) continue;

                // Sample sparse neighborhood (step 4, radius 12) for local matte skin chrominance reference
                float sum_cr = 0.0f, sum_cg = 0.0f, sum_cb = 0.0f, wsum = 0.0f;
                for (int dy = -12; dy <= 12; dy += 4) {
                    int ny = y + dy;
                    if (ny < 0) ny = 0; else if (ny >= height) ny = height - 1;
                    const uint8_t* nrow = src_bits + (size_t)ny * stride;
                    for (int dx = -12; dx <= 12; dx += 4) {
                        int nx = x + dx;
                        if (nx < 0) nx = 0; else if (nx >= width) nx = width - 1;
                        int no = nx * 4;
                        float nb = (float)nrow[no] * (1.0f / 255.0f);
                        float ng = (float)nrow[no + 1] * (1.0f / 255.0f);
                        float nr = (float)nrow[no + 2] * (1.0f / 255.0f);
                        float nl = 0.2126f * nr + 0.7152f * ng + 0.0722f * nb;
                        if (nr > nb && nl > 0.20f && nl < 0.86f) {
                            float nw = 1.0f / (1.0f + fabsf(nl - l) * 5.0f);
                            sum_cr += (nr - nl) * nw;
                            sum_cg += (ng - nl) * nw;
                            sum_cb += (nb - nl) * nw;
                            wsum += nw;
                        }
                    }
                }

                float cur_l = 0.2126f * r + 0.7152f * g + 0.0722f * b;
                float out_r = r, out_g = g, out_b = b;

                if (skin_even_01 > 0.005f && skin_w > 0.02f && wsum > 0.1f) {
                    float avg_cr = sum_cr / wsum;
                    float avg_cg = sum_cg / wsum;
                    float avg_cb = sum_cb / wsum;
                    float k = skin_even_01 * skin_w * 0.72f;
                    // Blend chrominance smoothly toward local skin mean while keeping 100% of cur_l texture!
                    float nr = cur_l + (r - cur_l) * (1.0f - k) + avg_cr * k;
                    float ng = cur_l + (g - cur_l) * (1.0f - k) + avg_cg * k;
                    float nb = cur_l + (b - cur_l) * (1.0f - k) + avg_cb * k;
                    // Gently calm excess magenta/redness blotches inside skin
                    float red_excess = nr - (ng * 1.18f + 0.04f);
                    if (red_excess > 0.0f) {
                        nr -= red_excess * k * 0.35f;
                        ng += red_excess * k * 0.12f;
                    }
                    out_r = nr; out_g = ng; out_b = nb;
                }

                if (anti_shine_01 > 0.005f && shine_w > 0.02f) {
                    float avg_cr = (wsum > 0.1f) ? (sum_cr / wsum) : 0.12f;
                    float avg_cg = (wsum > 0.1f) ? (sum_cg / wsum) : -0.02f;
                    float avg_cb = (wsum > 0.1f) ? (sum_cb / wsum) : -0.10f;
                    float ks = anti_shine_01 * shine_w;
                    // Roll off hot specular luminance and restore warm matte skin chroma
                    float target_l = cur_l - (cur_l - 0.68f) * ks * 0.55f;
                    float dr = (target_l + avg_cr * 1.12f) - out_r;
                    float dg = (target_l + avg_cg * 1.12f) - out_g;
                    float db = (target_l + avg_cb * 1.12f) - out_b;
                    out_r += dr * ks * 0.75f;
                    out_g += dg * ks * 0.75f;
                    out_b += db * ks * 0.75f;
                }

                drow[o]     = clamp_u8(out_b * 255.0f);
                drow[o + 1] = clamp_u8(out_g * 255.0f);
                drow[o + 2] = clamp_u8(out_r * 255.0f);
            }
        }
    }

    if (do_ca) {
        // Lens Chromatic Aberration (Purple/Magenta & Green Backlit Fringe) Killer
        uint8_t* src_ca = work;
        for (int y = 0; y < height; y++) {
            const uint8_t* srow = src_ca + (size_t)y * stride;
            uint8_t* drow = dst_bits + (size_t)y * stride;
            for (int x = 0; x < width; x++) {
                int o = x * 4;
                float b = (float)srow[o] * (1.0f / 255.0f);
                float g = (float)srow[o + 1] * (1.0f / 255.0f);
                float r = (float)srow[o + 2] * (1.0f / 255.0f);
                float lum = 0.2126f * r + 0.7152f * g + 0.0722f * b;

                // Measure purple/magenta fringe (both R and B elevated above G) or green fringe (G above both R and B)
                float min_rb = r < b ? r : b;
                float max_rb = r > b ? r : b;
                float purple_fringe = min_rb - g;
                float green_fringe  = g - max_rb;

                float fringe_amt = 0.0f;
                if (purple_fringe > 0.055f) fringe_amt = purple_fringe;
                else if (green_fringe > 0.065f) fringe_amt = green_fringe;

                if (fringe_amt <= 0.0f) {
                    drow[o] = srow[o]; drow[o + 1] = srow[o + 1];
                    drow[o + 2] = srow[o + 2]; drow[o + 3] = srow[o + 3];
                    continue;
                }

                // Check 5x5 local luminance contrast (CA fringes occur specifically along high-contrast backlit edges!)
                float min_l = lum, max_l = lum;
                for (int dy = -2; dy <= 2; dy += 2) {
                    int ny = y + dy;
                    if (ny < 0) ny = 0; else if (ny >= height) ny = height - 1;
                    const uint8_t* nrow = src_ca + (size_t)ny * stride;
                    for (int dx = -2; dx <= 2; dx += 2) {
                        int nx = x + dx;
                        if (nx < 0) nx = 0; else if (nx >= width) nx = width - 1;
                        int no = nx * 4;
                        float nl = (0.2126f * nrow[no + 2] + 0.7152f * nrow[no + 1] + 0.0722f * nrow[no]) * (1.0f / 255.0f);
                        if (nl < min_l) min_l = nl;
                        if (nl > max_l) max_l = nl;
                    }
                }
                float contrast_edge = max_l - min_l;
                float edge_w = clamp01((contrast_edge - 0.16f) * 3.8f);
                float str = clamp01(ca_defringe_01 * edge_w * clamp01(fringe_amt * 5.0f));
                if (str > 0.01f) {
                    // Desaturate fringe cleanly toward neutral luminance (eliminates purple/green halo without dark ring)
                    float nr = r * (1.0f - str) + lum * str;
                    float ng = g * (1.0f - str) + lum * str;
                    float nb = b * (1.0f - str) + lum * str;
                    drow[o]     = clamp_u8(nb * 255.0f);
                    drow[o + 1] = clamp_u8(ng * 255.0f);
                    drow[o + 2] = clamp_u8(nr * 255.0f);
                    drow[o + 3] = srow[o + 3];
                } else {
                    drow[o] = srow[o]; drow[o + 1] = srow[o + 1];
                    drow[o + 2] = srow[o + 2]; drow[o + 3] = srow[o + 3];
                }
            }
        }
    } else {
        memcpy(dst_bits, work, total_bytes);
    }

    free(work);
    return 1;
}

/* ============================================================================
 * v7 Native C Kernel 2: 16-bit Camera RAW Bayer CFA Bilinear Demosaic + sRGB Gamma
 * bayer_pattern: 0=RGGB, 1=BGGR, 2=GRBG, 3=GBRG
 * ============================================================================ */
MR_EXPORT int mr_demosaic_bayer16(
    const uint16_t* raw_u16,
    uint8_t* dst_bgra,
    int width,
    int height,
    int stride,
    int bayer_pattern,
    float black_level,
    float white_level,
    float wb_r,
    float wb_g,
    float wb_b
) {
    if (!raw_u16 || !dst_bgra || width < 4 || height < 4) return 0;
    float span = white_level - black_level;
    if (span < 1.0f) span = 65535.0f;
    float inv_span = 1.0f / span;

    // Color phase at (0,0): 0=R, 1=G_on_R_row, 2=G_on_B_row, 3=B
    for (int y = 0; y < height; y++) {
        uint8_t* drow = dst_bgra + (size_t)y * stride;
        int y_m1 = y > 0 ? y - 1 : 1;
        int y_p1 = y + 1 < height ? y + 1 : height - 2;
        for (int x = 0; x < width; x++) {
            int x_m1 = x > 0 ? x - 1 : 1;
            int x_p1 = x + 1 < width ? x + 1 : width - 2;

            int py = y & 1;
            int px = x & 1;
            // Determine pixel color class: 0=R, 1=Gr, 2=Gb, 3=B
            int cls = 0;
            if (bayer_pattern == 0) {        // RGGB
                cls = (py == 0) ? (px == 0 ? 0 : 1) : (px == 0 ? 2 : 3);
            } else if (bayer_pattern == 1) { // BGGR
                cls = (py == 0) ? (px == 0 ? 3 : 2) : (px == 0 ? 1 : 0);
            } else if (bayer_pattern == 2) { // GRBG
                cls = (py == 0) ? (px == 0 ? 1 : 0) : (px == 0 ? 3 : 2);
            } else {                         // GBRG
                cls = (py == 0) ? (px == 0 ? 2 : 3) : (px == 0 ? 0 : 1);
            }

            float c0  = (float)raw_u16[(size_t)y * width + x];
            float cL  = (float)raw_u16[(size_t)y * width + x_m1];
            float cR  = (float)raw_u16[(size_t)y * width + x_p1];
            float cU  = (float)raw_u16[(size_t)y_m1 * width + x];
            float cD  = (float)raw_u16[(size_t)y_p1 * width + x];
            float cUL = (float)raw_u16[(size_t)y_m1 * width + x_m1];
            float cUR = (float)raw_u16[(size_t)y_m1 * width + x_p1];
            float cDL = (float)raw_u16[(size_t)y_p1 * width + x_m1];
            float cDR = (float)raw_u16[(size_t)y_p1 * width + x_p1];

            float rv, gv, bv;
            if (cls == 0) { // R site
                rv = c0;
                gv = 0.25f * (cL + cR + cU + cD);
                bv = 0.25f * (cUL + cUR + cDL + cDR);
            } else if (cls == 3) { // B site
                bv = c0;
                gv = 0.25f * (cL + cR + cU + cD);
                rv = 0.25f * (cUL + cUR + cDL + cDR);
            } else if (cls == 1) { // G on R row
                gv = c0;
                rv = 0.5f * (cL + cR);
                bv = 0.5f * (cU + cD);
            } else { // G on B row
                gv = c0;
                bv = 0.5f * (cL + cR);
                rv = 0.5f * (cU + cD);
            }

            // Normalize, apply white balance, gentle highlight rolloff, and sRGB gamma
            rv = clamp01((rv - black_level) * inv_span * wb_r);
            gv = clamp01((gv - black_level) * inv_span * wb_g);
            bv = clamp01((bv - black_level) * inv_span * wb_b);

            rv = rv <= 0.0031308f ? (12.92f * rv) : (1.055f * powf(rv, 1.0f / 2.4f) - 0.055f);
            gv = gv <= 0.0031308f ? (12.92f * gv) : (1.055f * powf(gv, 1.0f / 2.4f) - 0.055f);
            bv = bv <= 0.0031308f ? (12.92f * bv) : (1.055f * powf(bv, 1.0f / 2.4f) - 0.055f);

            int o = x * 4;
            drow[o]     = clamp_u8(bv * 255.0f);
            drow[o + 1] = clamp_u8(gv * 255.0f);
            drow[o + 2] = clamp_u8(rv * 255.0f);
            drow[o + 3] = 255;
        }
    }
    return 1;
}


/* ============================================================================================
 * v6 Pro Creative Kernels:
 * 1) mr_adjust_layer_hsl        - 16-Thread Premultiplied ARGB32 Live Layer HSL / Colorize (Ctrl+U)
 * 2) mr_apply_bloom_and_halation- 16-Thread Cinema/Anime Pro-Mist Bloom & Kodak Vision3 Film Halation
 * 3) mr_magic_wand_mask         - Fast Scanline Flood-Fill Binary Selection Mask + Anti-Gap Expand
 * 4) mr_morphology_mask8        - Exact Separable Euclidean Dilate/Erode for Selection Expand/Shrink
 * 5) mr_trace_mask_contours     - Zero-Seam Directed Half-Edge Polygon Contour Tracer for QPainterPath
 * ============================================================================================ */

typedef struct {
    const uint8_t* src;
    uint8_t* dst;
    int width, stride;
    float hue_deg, sat_delta, lum_delta;
    int colorize;
} mr_layer_hsl_ctx_t;

static void mr_adjust_layer_hsl_rows(int y0, int y1, void* p_ctx) {
    const mr_layer_hsl_ctx_t* c = (const mr_layer_hsl_ctx_t*)p_ctx;
    int width = c->width, stride = c->stride, colorize = c->colorize;
    float hue_deg = c->hue_deg, sat_delta = c->sat_delta, lum_delta = c->lum_delta;

    for (int y = y0; y < y1; y++) {
        const uint8_t* srow = c->src + (size_t)y * stride;
        uint8_t* drow = c->dst + (size_t)y * stride;
        for (int x = 0; x < width; x++) {
            int o = x * 4;
            uint8_t a = srow[o + 3];
            if (a == 0) {
                drow[o] = 0; drow[o + 1] = 0; drow[o + 2] = 0; drow[o + 3] = 0;
                continue;
            }
            float inv_a = 1.0f / (float)a;
            float b01 = clamp01((float)srow[o]     * inv_a);
            float g01 = clamp01((float)srow[o + 1] * inv_a);
            float r01 = clamp01((float)srow[o + 2] * inv_a);

            float h, s, l;
            rgb_to_hsl(r01, g01, b01, &h, &s, &l);

            if (colorize) {
                h = fmodf(hue_deg, 360.0f);
                if (h < 0.0f) h += 360.0f;
                s = clamp01(0.50f + sat_delta * 0.50f);
            } else {
                h = fmodf(h + hue_deg, 360.0f);
                if (h < 0.0f) h += 360.0f;
                if (sat_delta >= 0.0f) {
                    if (s > 0.004f) s = clamp01(s + (1.0f - s) * sat_delta);
                } else {
                    s = clamp01(s * (1.0f + sat_delta));
                }
            }

            if (lum_delta >= 0.0f) {
                l = clamp01(l + (1.0f - l) * lum_delta);
            } else {
                l = clamp01(l * (1.0f + lum_delta));
            }

            float nr, ng, nb;
            hsl_to_rgb(h, s, l, &nr, &ng, &nb);
            float af = (float)a;
            uint8_t ub = clamp_u8(nb * af);
            uint8_t ug = clamp_u8(ng * af);
            uint8_t ur = clamp_u8(nr * af);
            drow[o]     = (ub > a) ? a : ub;
            drow[o + 1] = (ug > a) ? a : ug;
            drow[o + 2] = (ur > a) ? a : ur;
            drow[o + 3] = a;
        }
    }
}

MR_EXPORT int mr_adjust_layer_hsl(
    const uint8_t* src_bits,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    float hue_deg,
    float sat_delta,
    float lum_delta,
    int colorize
) {
    if (!src_bits || !dst_bits || width <= 0 || height <= 0) return 0;
    mr_layer_hsl_ctx_t ctx = {
        src_bits, dst_bits, width, stride,
        hue_deg, sat_delta, lum_delta, colorize
    };
    mr_parallel_for_rows(height, 32, mr_adjust_layer_hsl_rows, &ctx);
    return 1;
}

static void box_blur_4ch_separable(float* buf, float* tmp, int gw, int gh, int rad) {
    if (rad < 1 || gw < 2 || gh < 2) return;
    float inv_w = 1.0f / (float)(2 * rad + 1);
    for (int y = 0; y < gh; y++) {
        const float* srow = buf + (size_t)y * gw * 4;
        float* trow = tmp + (size_t)y * gw * 4;
        float acc0 = 0.0f, acc1 = 0.0f, acc2 = 0.0f, acc3 = 0.0f;
        for (int k = -rad; k <= rad; k++) {
            int ix = k < 0 ? 0 : (k >= gw ? gw - 1 : k);
            acc0 += srow[ix * 4 + 0];
            acc1 += srow[ix * 4 + 1];
            acc2 += srow[ix * 4 + 2];
            acc3 += srow[ix * 4 + 3];
        }
        for (int x = 0; x < gw; x++) {
            trow[x * 4 + 0] = acc0 * inv_w;
            trow[x * 4 + 1] = acc1 * inv_w;
            trow[x * 4 + 2] = acc2 * inv_w;
            trow[x * 4 + 3] = acc3 * inv_w;
            int x_rem = (x - rad) < 0 ? 0 : (x - rad);
            int x_add = (x + rad + 1) >= gw ? (gw - 1) : (x + rad + 1);
            acc0 += srow[x_add * 4 + 0] - srow[x_rem * 4 + 0];
            acc1 += srow[x_add * 4 + 1] - srow[x_rem * 4 + 1];
            acc2 += srow[x_add * 4 + 2] - srow[x_rem * 4 + 2];
            acc3 += srow[x_add * 4 + 3] - srow[x_rem * 4 + 3];
        }
    }
    for (int x = 0; x < gw; x++) {
        float acc0 = 0.0f, acc1 = 0.0f, acc2 = 0.0f, acc3 = 0.0f;
        for (int k = -rad; k <= rad; k++) {
            int iy = k < 0 ? 0 : (k >= gh ? gh - 1 : k);
            const float* tp = tmp + ((size_t)iy * gw + x) * 4;
            acc0 += tp[0]; acc1 += tp[1]; acc2 += tp[2]; acc3 += tp[3];
        }
        for (int y = 0; y < gh; y++) {
            float* dp = buf + ((size_t)y * gw + x) * 4;
            dp[0] = acc0 * inv_w;
            dp[1] = acc1 * inv_w;
            dp[2] = acc2 * inv_w;
            dp[3] = acc3 * inv_w;
            int y_rem = (y - rad) < 0 ? 0 : (y - rad);
            int y_add = (y + rad + 1) >= gh ? (gh - 1) : (y + rad + 1);
            const float* p_rem = tmp + ((size_t)y_rem * gw + x) * 4;
            const float* p_add = tmp + ((size_t)y_add * gw + x) * 4;
            acc0 += p_add[0] - p_rem[0];
            acc1 += p_add[1] - p_rem[1];
            acc2 += p_add[2] - p_rem[2];
            acc3 += p_add[3] - p_rem[3];
        }
    }
}

typedef struct {
    const uint8_t* src;
    uint8_t* dst;
    int width, height, stride;
    const float* bloom_grid;
    const float* hal_grid;
    int gw, gh;
    float bloom_01, halation_01;
} mr_bloom_hal_ctx_t;

static inline void sample_grid4_bilinear(
    const float* grid, int gw, int gh, float gx, float gy,
    float* c0, float* c1, float* c2, float* c3
) {
    if (gx < 0.0f) gx = 0.0f; else if (gx > (float)gw - 1.001f) gx = (float)gw - 1.001f;
    if (gy < 0.0f) gy = 0.0f; else if (gy > (float)gh - 1.001f) gy = (float)gh - 1.001f;
    int x0 = (int)gx, y0 = (int)gy;
    int x1 = (x0 + 1 < gw) ? (x0 + 1) : x0;
    int y1 = (y0 + 1 < gh) ? (y0 + 1) : y0;
    float tx = gx - (float)x0, ty = gy - (float)y0;
    float w00 = (1.0f - tx) * (1.0f - ty);
    float w10 = tx * (1.0f - ty);
    float w01 = (1.0f - tx) * ty;
    float w11 = tx * ty;
    const float* p00 = grid + ((size_t)y0 * gw + x0) * 4;
    const float* p10 = grid + ((size_t)y0 * gw + x1) * 4;
    const float* p01 = grid + ((size_t)y1 * gw + x0) * 4;
    const float* p11 = grid + ((size_t)y1 * gw + x1) * 4;
    *c0 = p00[0] * w00 + p10[0] * w10 + p01[0] * w01 + p11[0] * w11;
    *c1 = p00[1] * w00 + p10[1] * w10 + p01[1] * w01 + p11[1] * w11;
    *c2 = p00[2] * w00 + p10[2] * w10 + p01[2] * w01 + p11[2] * w11;
    *c3 = p00[3] * w00 + p10[3] * w10 + p01[3] * w01 + p11[3] * w11;
}

static void mr_bloom_hal_rows(int y0, int y1, void* p_ctx) {
    const mr_bloom_hal_ctx_t* c = (const mr_bloom_hal_ctx_t*)p_ctx;
    int width = c->width, height = c->height, stride = c->stride;
    int gw = c->gw, gh = c->gh;
    float bloom_s = c->bloom_01;
    float hal_s = c->halation_01;
    float sx = (float)(gw - 1) / (float)(width > 1 ? width - 1 : 1);
    float sy = (float)(gh - 1) / (float)(height > 1 ? height - 1 : 1);

    for (int y = y0; y < y1; y++) {
        const uint8_t* srow = c->src + (size_t)y * stride;
        uint8_t* drow = c->dst + (size_t)y * stride;
        float gy = (float)y * sy;
        for (int x = 0; x < width; x++) {
            int o = x * 4;
            float b = (float)srow[o];
            float g = (float)srow[o + 1];
            float r = (float)srow[o + 2];
            uint8_t a = srow[o + 3];
            float gx = (float)x * sx;

            if (hal_s > 0.005f) {
                float hb, hg, hr, hl_e;
                sample_grid4_bilinear(c->hal_grid, gw, gh, gx, gy, &hb, &hg, &hr, &hl_e);
                float lum01 = clamp01((0.2126f * r + 0.7152f * g + 0.0722f * b) * (1.0f / 255.0f));
                // Emulsion scatter shows richest crimson-amber glow on dark/mid pixels bordering bright highlights!
                float recv = (1.0f - 0.62f * lum01);
                float h_amt = hl_e * hal_s * recv;
                r = 255.0f - (255.0f - r) * (1.0f - clamp01(h_amt * 1.15f * (1.0f / 255.0f)));
                g = 255.0f - (255.0f - g) * (1.0f - clamp01(h_amt * 0.30f * (1.0f / 255.0f)));
                b = 255.0f - (255.0f - b) * (1.0f - clamp01(h_amt * 0.05f * (1.0f / 255.0f)));
            }

            if (bloom_s > 0.005f) {
                float bb, bg, br, _bl;
                sample_grid4_bilinear(c->bloom_grid, gw, gh, gx, gy, &bb, &bg, &br, &_bl);
                float k = bloom_s * 0.85f * (1.0f / 255.0f);
                b = 255.0f - (255.0f - b) * (1.0f - clamp01(bb * k));
                g = 255.0f - (255.0f - g) * (1.0f - clamp01(bg * k));
                r = 255.0f - (255.0f - r) * (1.0f - clamp01(br * k));
            }

            drow[o]     = clamp_u8(b);
            drow[o + 1] = clamp_u8(g);
            drow[o + 2] = clamp_u8(r);
            drow[o + 3] = a;
        }
    }
}

MR_EXPORT int mr_apply_bloom_and_halation(
    const uint8_t* src_bits,
    uint8_t* dst_bits,
    int width,
    int height,
    int stride,
    float bloom_01,
    float halation_01
) {
    if (!src_bits || !dst_bits || width <= 0 || height <= 0) return 0;
    if (bloom_01 <= 0.005f && halation_01 <= 0.005f) {
        if (src_bits != dst_bits) {
            for (int y = 0; y < height; y++) {
                memcpy(dst_bits + (size_t)y * stride, src_bits + (size_t)y * stride, (size_t)width * 4);
            }
        }
        return 1;
    }

    const uint8_t* read_base = src_bits;
    uint8_t* owned_src = NULL;
    if (src_bits == dst_bits) {
        owned_src = (uint8_t*)malloc((size_t)height * (size_t)stride);
        if (!owned_src) return 0;
        memcpy(owned_src, src_bits, (size_t)height * (size_t)stride);
        read_base = owned_src;
    }

    int gw = width / 4; if (gw < 12) gw = (width < 12 ? width : 12);
    int gh = height / 4; if (gh < 12) gh = (height < 12 ? height : 12);
    size_t g_elems = (size_t)gw * (size_t)gh * 4;
    float* bloom_grid = (float*)malloc(g_elems * sizeof(float));
    float* hal_grid   = (float*)malloc(g_elems * sizeof(float));
    float* tmp_grid   = (float*)malloc(g_elems * sizeof(float));
    if (!bloom_grid || !hal_grid || !tmp_grid) {
        free(bloom_grid); free(hal_grid); free(tmp_grid); free(owned_src);
        return 0;
    }

    for (int gy = 0; gy < gh; gy++) {
        int sy = (gy * height) / gh;
        const uint8_t* srow = read_base + (size_t)sy * stride;
        for (int gx = 0; gx < gw; gx++) {
            int sx = (gx * width) / gw;
            int o = sx * 4;
            float b = (float)srow[o];
            float g = (float)srow[o + 1];
            float r = (float)srow[o + 2];
            float lum = 0.2126f * r + 0.7152f * g + 0.0722f * b;
            float maxc = r > g ? (r > b ? r : b) : (g > b ? g : b);
            float peak = lum * 0.65f + maxc * 0.35f;

            // Dreamy Pro-Mist / Anime Bloom soft highlight knee (>132)
            float tb = clamp01((peak - 132.0f) * (1.0f / 123.0f));
            float wb = tb * tb;
            size_t go = ((size_t)gy * gw + gx) * 4;
            bloom_grid[go + 0] = b * wb;
            bloom_grid[go + 1] = g * wb;
            bloom_grid[go + 2] = r * wb;
            bloom_grid[go + 3] = peak * wb;

            // Film Halation crisp specular highlight knee (>168)
            float th = clamp01((peak - 168.0f) * (1.0f / 87.0f));
            float wh = th * th;
            hal_grid[go + 0] = b * wh;
            hal_grid[go + 1] = g * wh;
            hal_grid[go + 2] = r * wh;
            hal_grid[go + 3] = 255.0f * wh;
        }
    }

    int min_g = gw < gh ? gw : gh;
    if (bloom_01 > 0.005f) {
        int r_wide = min_g / 14; if (r_wide < 3) r_wide = 3; if (r_wide > 36) r_wide = 36;
        box_blur_4ch_separable(bloom_grid, tmp_grid, gw, gh, r_wide);
        box_blur_4ch_separable(bloom_grid, tmp_grid, gw, gh, r_wide);
    }
    if (halation_01 > 0.005f) {
        int r_hal = min_g / 34; if (r_hal < 2) r_hal = 2; if (r_hal > 16) r_hal = 16;
        box_blur_4ch_separable(hal_grid, tmp_grid, gw, gh, r_hal);
        box_blur_4ch_separable(hal_grid, tmp_grid, gw, gh, r_hal);
    }

    mr_bloom_hal_ctx_t ctx = {
        read_base, dst_bits, width, height, stride,
        bloom_grid, hal_grid, gw, gh, bloom_01, halation_01
    };
    mr_parallel_for_rows(height, 32, mr_bloom_hal_rows, &ctx);

    free(bloom_grid);
    free(hal_grid);
    free(tmp_grid);
    free(owned_src);
    return 1;
}

MR_EXPORT int mr_morphology_mask8(
    const uint8_t* src_mask,
    uint8_t* dst_mask,
    int width,
    int height,
    int stride,
    int delta_px
) {
    if (!src_mask || !dst_mask || width <= 0 || height <= 0) return 0;
    int rad = delta_px >= 0 ? delta_px : -delta_px;
    if (rad == 0) {
        if (src_mask != dst_mask) {
            for (int y = 0; y < height; y++) {
                memcpy(dst_mask + (size_t)y * stride, src_mask + (size_t)y * stride, (size_t)width);
            }
        }
        return 1;
    }
    if (rad > 64) rad = 64;
    int dilate = (delta_px > 0);
    int32_t* dt_x = (int32_t*)malloc((size_t)width * (size_t)height * sizeof(int32_t));
    if (!dt_x) return 0;
    const int32_t INF = 1 << 20;

    // Pass 1: exact 1D horizontal squared distance to target class (fg for dilate, bg/border for erode)
    for (int y = 0; y < height; y++) {
        const uint8_t* srow = src_mask + (size_t)y * stride;
        int32_t* drow = dt_x + (size_t)y * width;
        int last = dilate ? -10000 : -1; // For erode, outside image boundary (-1 and width) counts as background!
        for (int x = 0; x < width; x++) {
            int hit = dilate ? (srow[x] >= 128) : (srow[x] < 128);
            if (hit) last = x;
            int dx = x - last;
            drow[x] = (dx > 1000) ? INF : (dx * dx);
        }
        last = dilate ? (width + 10000) : width;
        for (int x = width - 1; x >= 0; x--) {
            int hit = dilate ? (srow[x] >= 128) : (srow[x] < 128);
            if (hit) last = x;
            int dx = last - x;
            int32_t d2 = (dx > 1000) ? INF : (dx * dx);
            if (d2 < drow[x]) drow[x] = d2;
        }
    }

    int32_t r2 = rad * rad;
    for (int y = 0; y < height; y++) {
        uint8_t* out_r = dst_mask + (size_t)y * stride;
        int ky0 = y - rad;
        int ky1 = y + rad;
        for (int x = 0; x < width; x++) {
            int within = 0;
            for (int ky = ky0; ky <= ky1; ky++) {
                int dy = ky - y;
                int32_t d2_cand;
                if (ky < 0 || ky >= height) {
                    if (dilate) continue;
                    d2_cand = dy * dy; // Outside canvas is background for erode!
                } else {
                    d2_cand = dt_x[(size_t)ky * width + x] + dy * dy;
                }
                if (d2_cand <= r2) {
                    within = 1;
                    break;
                }
            }
            if (dilate) {
                out_r[x] = within ? 255 : 0;
            } else {
                out_r[x] = within ? 0 : 255;
            }
        }
    }

    free(dt_x);
    return 1;
}

MR_EXPORT int mr_magic_wand_mask(
    const uint8_t* src_bits,
    uint8_t* out_mask8,
    int width,
    int height,
    int src_stride,
    int mask_stride,
    int seed_x,
    int seed_y,
    int tolerance,
    int expand_px
) {
    if (!src_bits || !out_mask8 || width <= 0 || height <= 0) return 0;
    if (seed_x < 0 || seed_x >= width || seed_y < 0 || seed_y >= height) return 0;

    for (int y = 0; y < height; y++) {
        memset(out_mask8 + (size_t)y * mask_stride, 0, (size_t)width);
    }

    const uint8_t* p0 = src_bits + (size_t)seed_y * src_stride + seed_x * 4;
    int b0 = p0[0], g0 = p0[1], r0 = p0[2], a0 = p0[3];
    int tol = tolerance < 0 ? 0 : (tolerance > 255 ? 255 : tolerance);
    int tol_sq = tol * tol * 3 + (tol > 0 ? 4 : 0);
    int tol_a = tol + 6;

    int32_t* stack_x = (int32_t*)malloc((size_t)width * (size_t)height * sizeof(int32_t));
    int32_t* stack_y = (int32_t*)malloc((size_t)width * (size_t)height * sizeof(int32_t));
    if (!stack_x || !stack_y) {
        free(stack_x); free(stack_y);
        return 0;
    }

    int sp = 0;
    stack_x[sp] = seed_x;
    stack_y[sp] = seed_y;
    sp++;
    int count = 0;

    #define WAND_MATCH(px_ptr) ( \
        (a0 < 8 && (px_ptr)[3] < 8) || ( \
            abs((int)(px_ptr)[3] - a0) <= tol_a && ( \
                ((int)(px_ptr)[0] - b0) * ((int)(px_ptr)[0] - b0) + \
                ((int)(px_ptr)[1] - g0) * ((int)(px_ptr)[1] - g0) + \
                ((int)(px_ptr)[2] - r0) * ((int)(px_ptr)[2] - r0) <= tol_sq \
            ) \
        ) \
    )

    while (sp > 0) {
        sp--;
        int x = stack_x[sp];
        int y = stack_y[sp];
        uint8_t* mrow = out_mask8 + (size_t)y * mask_stride;
        if (mrow[x]) continue;

        const uint8_t* srow = src_bits + (size_t)y * src_stride;
        int lx = x;
        while (lx > 0 && !mrow[lx - 1]) {
            const uint8_t* q = srow + (lx - 1) * 4;
            if (WAND_MATCH(q)) lx--; else break;
        }
        int rx = x;
        while (rx + 1 < width && !mrow[rx + 1]) {
            const uint8_t* q = srow + (rx + 1) * 4;
            if (WAND_MATCH(q)) rx++; else break;
        }

        memset(mrow + lx, 255, (size_t)(rx - lx + 1));
        count += (rx - lx + 1);

        for (int dir = -1; dir <= 1; dir += 2) {
            int ny = y + dir;
            if (ny < 0 || ny >= height) continue;
            uint8_t* nmrow = out_mask8 + (size_t)ny * mask_stride;
            const uint8_t* nsrow = src_bits + (size_t)ny * src_stride;
            int in_span = 0;
            for (int nx = lx; nx <= rx; nx++) {
                int ok = 0;
                if (!nmrow[nx]) {
                    const uint8_t* q = nsrow + nx * 4;
                    ok = WAND_MATCH(q);
                }
                if (ok && !in_span) {
                    stack_x[sp] = nx;
                    stack_y[sp] = ny;
                    sp++;
                    in_span = 1;
                } else if (!ok) {
                    in_span = 0;
                }
            }
        }
    }
    #undef WAND_MATCH

    free(stack_x);
    free(stack_y);

    if (count > 0 && expand_px != 0) {
        uint8_t* tmp = (uint8_t*)malloc((size_t)height * (size_t)mask_stride);
        if (tmp) {
            memcpy(tmp, out_mask8, (size_t)height * (size_t)mask_stride);
            mr_morphology_mask8(tmp, out_mask8, width, height, mask_stride, expand_px);
            free(tmp);
        }
    }
    return count;
}

MR_EXPORT int mr_trace_mask_contours(
    const uint8_t* mask8,
    int width,
    int height,
    int mask_stride,
    int32_t* out_buf,
    int max_ints
) {
    if (!mask8 || !out_buf || width <= 0 || height <= 0 || max_ints < 16) return 0;
    int vw = width + 1;
    int vh = height + 1;
    size_t n_verts_grid = (size_t)vw * (size_t)vh;
    uint8_t* edges = (uint8_t*)calloc(n_verts_grid, 1);
    if (!edges) {
        out_buf[0] = 0;
        return 0;
    }

    // Populate directed boundary unit edges around foreground (>=128) pixels:
    // bit 0: East (+1,0), bit 1: South (0,+1), bit 2: West (-1,0), bit 3: North (0,-1)
    for (int y = 0; y < height; y++) {
        const uint8_t* r_cur = mask8 + (size_t)y * mask_stride;
        const uint8_t* r_up  = (y > 0) ? (mask8 + (size_t)(y - 1) * mask_stride) : NULL;
        const uint8_t* r_dn  = (y + 1 < height) ? (mask8 + (size_t)(y + 1) * mask_stride) : NULL;
        for (int x = 0; x < width; x++) {
            if (r_cur[x] < 128) continue;
            if (!r_up || r_up[x] < 128)               edges[(size_t)y * vw + x]           |= (1u << 0);
            if (x + 1 >= width || r_cur[x + 1] < 128) edges[(size_t)y * vw + (x + 1)]     |= (1u << 1);
            if (!r_dn || r_dn[x] < 128)               edges[(size_t)(y + 1) * vw + x + 1] |= (1u << 2);
            if (x == 0 || r_cur[x - 1] < 128)         edges[(size_t)(y + 1) * vw + x]     |= (1u << 3);
        }
    }

    static const int DX[4] = { 1, 0, -1,  0 };
    static const int DY[4] = { 0, 1,  0, -1 };

    int write_pos = 0;
    int loop_count = 0;

    for (int sy = 0; sy < vh; sy++) {
        for (int sx = 0; sx < vw; sx++) {
            size_t sv = (size_t)sy * vw + sx;
            while (edges[sv] != 0) {
                if (write_pos + 10 >= max_ints) goto done_trace;

                int init_dir = 0;
                for (int d = 0; d < 4; d++) {
                    if (edges[sv] & (1u << d)) { init_dir = d; break; }
                }

                int header_pos = write_pos++;
                int n_pts = 0;
                int cx = sx, cy = sy;
                int dir = init_dir;

                // Record starting corner
                out_buf[write_pos++] = cx;
                out_buf[write_pos++] = cy;
                n_pts++;

                while (1) {
                    size_t cv = (size_t)cy * vw + cx;
                    edges[cv] &= (uint8_t)~(1u << dir);
                    cx += DX[dir];
                    cy += DY[dir];
                    if (cx == sx && cy == sy) break;

                    size_t nv = (size_t)cy * vw + cx;
                    uint8_t avail = edges[nv];
                    if (!avail) break;

                    // Right-hand wall-follower turn priority resolves diagonal saddle vertices cleanly:
                    // right turn ((dir+1)&3) -> straight (dir) -> left turn ((dir+3)&3) -> back ((dir+2)&3)
                    int next_dir = dir;
                    int cand0 = (dir + 1) & 3;
                    int cand1 = dir;
                    int cand2 = (dir + 3) & 3;
                    int cand3 = (dir + 2) & 3;
                    if (avail & (1u << cand0)) next_dir = cand0;
                    else if (avail & (1u << cand1)) next_dir = cand1;
                    else if (avail & (1u << cand2)) next_dir = cand2;
                    else next_dir = cand3;

                    if (next_dir != dir) {
                        if (write_pos + 4 >= max_ints) break;
                        out_buf[write_pos++] = cx;
                        out_buf[write_pos++] = cy;
                        n_pts++;
                        dir = next_dir;
                    }
                }

                if (n_pts >= 3) {
                    out_buf[header_pos] = n_pts;
                    loop_count++;
                } else {
                    write_pos = header_pos;
                }
            }
        }
    }

done_trace:
    if (write_pos < max_ints) {
        out_buf[write_pos] = 0;
    }
    free(edges);
    return loop_count;
}
