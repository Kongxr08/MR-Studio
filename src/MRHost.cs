using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;

unsafe class MRNativePhotoDSP {
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    public delegate int ProcessPipelineDel(
        IntPtr srcBits, IntPtr dstBits, int width, int height, int stride,
        IntPtr lutRGB, IntPtr hslLut, IntPtr paramFloats
    );

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    public delegate int ComputeHistogramDel(
        IntPtr srcBits, int width, int height, int stride, IntPtr histOut
    );

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    public delegate int ApplyLocalBrushDel(
        IntPtr baseBits, IntPtr origBits, int width, int height, int stride,
        int mode, float x0, float y0, float x1, float y1,
        float radius, float strength, float srcOffsetX, float srcOffsetY
    );

    public static readonly ProcessPipelineDel PinPipeline = new ProcessPipelineDel(ProcessPipeline);
    public static readonly ComputeHistogramDel PinHistogram = new ComputeHistogramDel(ComputeHistogram);
    public static readonly ApplyLocalBrushDel PinBrush = new ApplyLocalBrushDel(ApplyLocalBrush);

    static float Clamp01(float v) {
        if (v < 0f) return 0f;
        if (v > 1f) return 1f;
        return v;
    }

    static byte ClampByte(float v) {
        int iv = (int)(v + 0.5f);
        if (iv < 0) return 0;
        if (iv > 255) return 255;
        return (byte)iv;
    }

    static float SampleLut(byte* lut, float val01) {
        float pos = Clamp01(val01) * 255f;
        int idx = (int)pos;
        if (idx >= 255) return lut[255] * (1f / 255f);
        float frac = pos - idx;
        return (lut[idx] * (1f - frac) + lut[idx + 1] * frac) * (1f / 255f);
    }

    static void RgbToHsl(float r, float g, float b, out float h, out float s, out float l) {
        float max = r > g ? (r > b ? r : b) : (g > b ? g : b);
        float min = r < g ? (r < b ? r : b) : (g < b ? g : b);
        l = (max + min) * 0.5f;
        float d = max - min;
        if (d < 1e-5f) {
            h = 0f;
            s = 0f;
            return;
        }
        s = (l > 0.5f) ? (d / (2f - max - min + 1e-5f)) : (d / (max + min + 1e-5f));
        if (max == r) {
            h = ((g - b) / d) * 60f;
            if (h < 0f) h += 360f;
        } else if (max == g) {
            h = (((b - r) / d) + 2f) * 60f;
        } else {
            h = (((r - g) / d) + 4f) * 60f;
        }
        if (h >= 360f) h -= 360f;
    }

    static float Hue2Rgb(float p, float q, float t) {
        if (t < 0f) t += 1f;
        if (t > 1f) t -= 1f;
        if (t < 1f / 6f) return p + (q - p) * 6f * t;
        if (t < 0.5f) return q;
        if (t < 2f / 3f) return p + (q - p) * (2f / 3f - t) * 6f;
        return p;
    }

    static void HslToRgb(float h, float s, float l, out float r, out float g, out float b) {
        if (s < 1e-5f) {
            r = g = b = l;
            return;
        }
        float q = l < 0.5f ? l * (1f + s) : (l + s - l * s);
        float p = 2f * l - q;
        float hk = h * (1f / 360f);
        r = Hue2Rgb(p, q, hk + 1f / 3f);
        g = Hue2Rgb(p, q, hk);
        b = Hue2Rgb(p, q, hk - 1f / 3f);
    }

    public static int ProcessPipeline(
        IntPtr srcBits, IntPtr dstBits, int width, int height, int stride,
        IntPtr lutRGB, IntPtr hslLut, IntPtr paramFloats
    ) {
        if (srcBits == IntPtr.Zero || dstBits == IntPtr.Zero || width <= 0 || height <= 0) return 0;

        byte* srcBase = (byte*)srcBits.ToPointer();
        byte* dstBase = (byte*)dstBits.ToPointer();
        byte* lutB = (byte*)lutRGB.ToPointer();
        byte* lutG = lutB + 256;
        byte* lutR = lutB + 512;
        float* hsl = (float*)hslLut.ToPointer();
        float* p = (float*)paramFloats.ToPointer();

        float exposure = p[0];
        float contrast = p[1];
        float highlights = p[2];
        float shadows = p[3];
        float whites = p[4];
        float blacks = p[5];
        float vibrance = p[6];
        float saturation = p[7];
        float dehaze = p[8];
        float skinSmooth = p[9];
        float clarity = p[10];
        float sharpen = p[11];
        float denoise = p[12];
        float vignette = p[13];
        float grain = p[14];
        bool hasHsl = p[15] > 0.5f;

        float expMult = (float)Math.Pow(2.0, exposure);
        bool doTone = Math.Abs(exposure) > 0.005f || Math.Abs(contrast) > 0.005f ||
                      Math.Abs(highlights) > 0.005f || Math.Abs(shadows) > 0.005f ||
                      Math.Abs(whites) > 0.005f || Math.Abs(blacks) > 0.005f ||
                      Math.Abs(dehaze) > 0.005f;
        bool doColor = hasHsl || Math.Abs(vibrance) > 0.005f || Math.Abs(saturation) > 0.005f;
        bool doSpatial = skinSmooth > 0.01f || denoise > 0.01f || Math.Abs(clarity) > 0.01f ||
                         sharpen > 0.01f || Math.Abs(vignette) > 0.01f || grain > 0.01f;

        byte[] workArr = doSpatial ? new byte[height * stride] : null;
        GCHandle workHandle = default(GCHandle);
        byte* workBase = dstBase;
        if (doSpatial) {
            workHandle = GCHandle.Alloc(workArr, GCHandleType.Pinned);
            workBase = (byte*)workHandle.AddrOfPinnedObject().ToPointer();
        }

        try {
            // Pass 1: Tone mapping, Dehaze, Recovery, Curves/WB LUT & 8-Band HSL
            Parallel.For(0, height, y => {
                byte* sRow = srcBase + y * stride;
                byte* wRow = workBase + y * stride;
                for (int x = 0; x < width; x++) {
                    int off = x * 4;
                    float b = sRow[off] * (1f / 255f);
                    float g = sRow[off + 1] * (1f / 255f);
                    float r = sRow[off + 2] * (1f / 255f);
                    byte a = sRow[off + 3];

                    if (doTone) {
                        if (Math.Abs(dehaze) > 0.005f) {
                            float minC = r < g ? (r < b ? r : b) : (g < b ? g : b);
                            if (dehaze > 0f) {
                                float t = Clamp01(1f - dehaze * 0.72f * minC);
                                float invT = 1f / Math.Max(0.22f, t);
                                r = Clamp01((r - (1f - t) * 0.85f) * invT);
                                g = Clamp01((g - (1f - t) * 0.85f) * invT);
                                b = Clamp01((b - (1f - t) * 0.85f) * invT);
                            } else {
                                float fog = -dehaze * 0.45f;
                                r = r * (1f - fog) + 0.88f * fog;
                                g = g * (1f - fog) + 0.90f * fog;
                                b = b * (1f - fog) + 0.93f * fog;
                            }
                        }

                        if (Math.Abs(exposure) > 0.005f) {
                            r *= expMult;
                            g *= expMult;
                            b *= expMult;
                            // Soft highlight roll-off shoulder above 0.85
                            if (r > 0.85f) r = 0.85f + 0.15f * (1f - (float)Math.Exp(-(r - 0.85f) * 6.5f));
                            if (g > 0.85f) g = 0.85f + 0.15f * (1f - (float)Math.Exp(-(g - 0.85f) * 6.5f));
                            if (b > 0.85f) b = 0.85f + 0.15f * (1f - (float)Math.Exp(-(b - 0.85f) * 6.5f));
                        }

                        float lum = 0.2126f * r + 0.7152f * g + 0.0722f * b;
                        float invLum = 1f - Clamp01(lum);
                        float clLum = Clamp01(lum);
                        float dL = 0f;
                        if (Math.Abs(shadows) > 0.005f) dL += shadows * 0.36f * invLum * invLum * (0.25f + 0.75f * clLum * 2f);
                        if (Math.Abs(highlights) > 0.005f) dL += highlights * 0.36f * clLum * clLum;
                        if (Math.Abs(whites) > 0.005f) dL += whites * 0.24f * clLum * clLum * clLum;
                        if (Math.Abs(blacks) > 0.005f) dL += blacks * 0.24f * invLum * invLum * invLum;

                        if (Math.Abs(dL) > 1e-4f) {
                            float targetL = Clamp01(lum + dL);
                            if (lum > 0.015f) {
                                float ratio = targetL / lum;
                                // Blend ratio + additive to avoid dark noise amplification
                                float mix = Clamp01(lum * 4f);
                                r = Clamp01((r * ratio) * mix + (r + dL) * (1f - mix));
                                g = Clamp01((g * ratio) * mix + (g + dL) * (1f - mix));
                                b = Clamp01((b * ratio) * mix + (b + dL) * (1f - mix));
                            } else {
                                r = Clamp01(r + dL);
                                g = Clamp01(g + dL);
                                b = Clamp01(b + dL);
                            }
                        }

                        if (Math.Abs(contrast) > 0.005f) {
                            float cSlope = 1f + contrast * 0.85f;
                            if (contrast > 0f) {
                                // Smooth S-curve contrast
                                r = Clamp01((r - 0.5f) * cSlope + 0.5f - contrast * 0.12f * (r - 0.5f) * (r - 0.5f) * Math.Sign(r - 0.5f));
                                g = Clamp01((g - 0.5f) * cSlope + 0.5f - contrast * 0.12f * (g - 0.5f) * (g - 0.5f) * Math.Sign(g - 0.5f));
                                b = Clamp01((b - 0.5f) * cSlope + 0.5f - contrast * 0.12f * (b - 0.5f) * (b - 0.5f) * Math.Sign(b - 0.5f));
                            } else {
                                r = Clamp01((r - 0.5f) * cSlope + 0.5f);
                                g = Clamp01((g - 0.5f) * cSlope + 0.5f);
                                b = Clamp01((b - 0.5f) * cSlope + 0.5f);
                            }
                        }
                    }

                    // Curves + Temp/Tint White Balance LUT
                    r = SampleLut(lutR, r);
                    g = SampleLut(lutG, g);
                    b = SampleLut(lutB, b);

                    if (doColor) {
                        float h, s, l;
                        RgbToHsl(r, g, b, out h, out s, out l);
                        if (hasHsl && s > 0.015f) {
                            int hi = ((int)h) % 360;
                            if (hi < 0) hi += 360;
                            int hBase = hi * 3;
                            h += hsl[hBase];
                            if (h < 0f) h += 360f;
                            if (h >= 360f) h -= 360f;
                            s = Clamp01(s * hsl[hBase + 1]);
                            float lumWeight = 1f - Math.Abs(2f * l - 1f) * 0.55f;
                            l = Clamp01(l + hsl[hBase + 2] * 0.34f * lumWeight);
                        }
                        if (Math.Abs(vibrance) > 0.005f) {
                            // Skin-tone protection around 14..42 deg when boosting vibrance
                            float skinGuard = 1f;
                            if (vibrance > 0f && h >= 10f && h <= 46f) {
                                float dist = Math.Abs(h - 26f) / 20f;
                                skinGuard = 0.45f + 0.55f * Clamp01(dist);
                            }
                            s = Clamp01(s * (1f + vibrance * (1f - s) * 1.15f * skinGuard));
                        }
                        if (Math.Abs(saturation) > 0.005f) {
                            s = Clamp01(s * (1f + saturation));
                        }
                        HslToRgb(h, s, l, out r, out g, out b);
                    }

                    wRow[off] = ClampByte(b * 255f);
                    wRow[off + 1] = ClampByte(g * 255f);
                    wRow[off + 2] = ClampByte(r * 255f);
                    wRow[off + 3] = a;
                }
            });

            if (!doSpatial) return 1;

            // Pass 2: Edge-Preserving Skin Smooth / Denoise, Clarity, Sharpen, Vignette, Film Grain
            float smoothAmt = Math.Max(skinSmooth, denoise * 0.85f);
            float sigmaColor = 26f + smoothAmt * 42f;
            float inv2SigmaSq = 1f / (2f * sigmaColor * sigmaColor);
            float halfW = width * 0.5f;
            float halfH = height * 0.5f;
            float invDiagSq = 1f / Math.Max(1f, halfW * halfW + halfH * halfH);

            int[] offX12 = new int[] { -2, 2, 0, 0, -4, 4, 0, 0, -3, 3, -3, 3 };
            int[] offY12 = new int[] { 0, 0, -2, 2, 0, 0, -4, 4, -3, -3, 3, 3 };

            Parallel.For(0, height, y => {
                byte* cRow = workBase + y * stride;
                byte* dRow = dstBase + y * stride;
                int ym1 = y > 0 ? y - 1 : 0;
                int yp1 = y < height - 1 ? y + 1 : height - 1;
                int ym8 = y > 8 ? y - 8 : 0;
                int yp8 = y < height - 9 ? y + 8 : height - 1;

                for (int x = 0; x < width; x++) {
                    int off = x * 4;
                    float b = cRow[off];
                    float g = cRow[off + 1];
                    float r = cRow[off + 2];
                    byte a = cRow[off + 3];

                    // 1. Edge-preserving bilateral filter (Skin Beauty Smooth & Denoise)
                    if (smoothAmt > 0.01f) {
                        float sumB = b * 1.5f, sumG = g * 1.5f, sumR = r * 1.5f, sumW = 1.5f;
                        for (int k = 0; k < 12; k++) {
                            int nx = x + offX12[k];
                            int ny = y + offY12[k];
                            if (nx < 0) nx = 0; else if (nx >= width) nx = width - 1;
                            if (ny < 0) ny = 0; else if (ny >= height) ny = height - 1;
                            byte* nPtr = workBase + ny * stride + nx * 4;
                            float nb = nPtr[0], ng = nPtr[1], nr = nPtr[2];
                            float db = nb - b, dg = ng - g, dr = nr - r;
                            float d2 = db * db + dg * dg + dr * dr;
                            if (d2 < 7500f) {
                                float w = (float)Math.Exp(-d2 * inv2SigmaSq);
                                sumB += nb * w;
                                sumG += ng * w;
                                sumR += nr * w;
                                sumW += w;
                            }
                        }
                        float bb = sumB / sumW;
                        float bg = sumG / sumW;
                        float br = sumR / sumW;

                        // Skin Smooth focuses extra strongly on warm skin/midtone hues while preserving crisp dark ink/eyes
                        float blend = smoothAmt * 0.85f;
                        if (skinSmooth > denoise) {
                            bool warmSkin = (r > g * 0.92f && g > b * 0.82f && r > 45f);
                            blend = warmSkin ? Math.Min(0.95f, skinSmooth * 0.92f) : (skinSmooth * 0.48f);
                        }
                        b = b * (1f - blend) + bb * blend;
                        g = g * (1f - blend) + bg * blend;
                        r = r * (1f - blend) + br * blend;
                    }

                    // 2. Clarity (Wide-radius Midtone Local Contrast)
                    if (Math.Abs(clarity) > 0.01f) {
                        int xm8 = x > 8 ? x - 8 : 0;
                        int xp8 = x < width - 9 ? x + 8 : width - 1;
                        byte* pN = workBase + ym8 * stride + x * 4;
                        byte* pS = workBase + yp8 * stride + x * 4;
                        byte* pW = cRow + xm8 * 4;
                        byte* pE = cRow + xp8 * 4;
                        byte* pNW = workBase + ym8 * stride + xm8 * 4;
                        byte* pNE = workBase + ym8 * stride + xp8 * 4;
                        byte* pSW = workBase + yp8 * stride + xm8 * 4;
                        byte* pSE = workBase + yp8 * stride + xp8 * 4;

                        float wideB = (pN[0] + pS[0] + pW[0] + pE[0] + pNW[0] + pNE[0] + pSW[0] + pSE[0]) * 0.125f;
                        float wideG = (pN[1] + pS[1] + pW[1] + pE[1] + pNW[1] + pNE[1] + pSW[1] + pSE[1]) * 0.125f;
                        float wideR = (pN[2] + pS[2] + pW[2] + pE[2] + pNW[2] + pNE[2] + pSW[2] + pSE[2]) * 0.125f;

                        float lum01 = (0.2126f * r + 0.7152f * g + 0.0722f * b) * (1f / 255f);
                        float midMask = 4f * lum01 * (1f - lum01);
                        float cAmt = clarity * 0.70f * (0.25f + 0.75f * midMask);
                        b += (b - wideB) * cAmt;
                        g += (g - wideG) * cAmt;
                        r += (r - wideR) * cAmt;
                    }

                    // 3. Unsharp Mask (Detail Sharpen)
                    if (sharpen > 0.01f) {
                        int xm1 = x > 0 ? x - 1 : 0;
                        int xp1 = x < width - 1 ? x + 1 : width - 1;
                        byte* uN = workBase + ym1 * stride + x * 4;
                        byte* uS = workBase + yp1 * stride + x * 4;
                        byte* uW = cRow + xm1 * 4;
                        byte* uE = cRow + xp1 * 4;
                        float blurB = (uN[0] + uS[0] + uW[0] + uE[0]) * 0.25f;
                        float blurG = (uN[1] + uS[1] + uW[1] + uE[1]) * 0.25f;
                        float blurR = (uN[2] + uS[2] + uW[2] + uE[2]) * 0.25f;
                        float sAmt = sharpen * 1.45f;
                        b += (cRow[off] - blurB) * sAmt;
                        g += (cRow[off + 1] - blurG) * sAmt;
                        r += (cRow[off + 2] - blurR) * sAmt;
                    }

                    // 4. Cinema / Dreamy Vignette
                    if (Math.Abs(vignette) > 0.01f) {
                        float dx = x - halfW;
                        float dy = y - halfH;
                        float r2 = (dx * dx + dy * dy) * invDiagSq;
                        float fall = r2 * r2; // smooth 4th-order corner falloff
                        if (vignette < 0f) {
                            float vMult = Math.Max(0.12f, 1f + vignette * 0.92f * fall);
                            b *= vMult;
                            g *= vMult;
                            r *= vMult;
                        } else {
                            float vLift = vignette * 210f * fall;
                            b += vLift;
                            g += vLift;
                            r += vLift;
                        }
                    }

                    // 5. Analog 35mm Film Grain
                    if (grain > 0.01f) {
                        uint hSeed = (uint)(x * 374761393 + y * 668265263);
                        hSeed = (hSeed ^ (hSeed >> 13)) * 1274126177;
                        float noise = ((int)(hSeed & 0xFFFF) * (1f / 32768f)) - 1f;
                        float lum01 = Clamp01((0.2126f * r + 0.7152f * g + 0.0722f * b) * (1f / 255f));
                        float gAmt = noise * grain * 34f * (0.35f + 0.65f * 4f * lum01 * (1f - lum01));
                        b += gAmt;
                        g += gAmt;
                        r += gAmt;
                    }

                    dRow[off] = ClampByte(b);
                    dRow[off + 1] = ClampByte(g);
                    dRow[off + 2] = ClampByte(r);
                    dRow[off + 3] = a;
                }
            });
            return 1;
        } finally {
            if (workHandle.IsAllocated) workHandle.Free();
        }
    }

    public static int ComputeHistogram(IntPtr srcBits, int width, int height, int stride, IntPtr histOut) {
        if (srcBits == IntPtr.Zero || histOut == IntPtr.Zero || width <= 0 || height <= 0) return 0;
        byte* srcBase = (byte*)srcBits.ToPointer();
        int* hOut = (int*)histOut.ToPointer();
        for (int i = 0; i < 1024; i++) hOut[i] = 0;

        int stepY = height > 900 ? 2 : 1;
        int stepX = width > 900 ? 2 : 1;
        for (int y = 0; y < height; y += stepY) {
            byte* row = srcBase + y * stride;
            for (int x = 0; x < width; x += stepX) {
                int off = x * 4;
                byte b = row[off];
                byte g = row[off + 1];
                byte r = row[off + 2];
                int lum = (r * 54 + g * 183 + b * 19) >> 8;
                hOut[b]++;
                hOut[256 + g]++;
                hOut[512 + r]++;
                hOut[768 + lum]++;
            }
        }
        return 1;
    }

    static void BilinearSample(byte* buf, int width, int height, int stride, float fx, float fy, out float b, out float g, out float r, out float a) {
        if (fx < 0f) fx = 0f; else if (fx > width - 1.001f) fx = width - 1.001f;
        if (fy < 0f) fy = 0f; else if (fy > height - 1.001f) fy = height - 1.001f;
        int x0 = (int)fx;
        int y0 = (int)fy;
        int x1 = x0 + 1 < width ? x0 + 1 : x0;
        int y1 = y0 + 1 < height ? y0 + 1 : y0;
        float tx = fx - x0;
        float ty = fy - y0;

        byte* p00 = buf + y0 * stride + x0 * 4;
        byte* p10 = buf + y0 * stride + x1 * 4;
        byte* p01 = buf + y1 * stride + x0 * 4;
        byte* p11 = buf + y1 * stride + x1 * 4;

        float w00 = (1f - tx) * (1f - ty);
        float w10 = tx * (1f - ty);
        float w01 = (1f - tx) * ty;
        float w11 = tx * ty;

        b = p00[0] * w00 + p10[0] * w10 + p01[0] * w01 + p11[0] * w11;
        g = p00[1] * w00 + p10[1] * w10 + p01[1] * w01 + p11[1] * w11;
        r = p00[2] * w00 + p10[2] * w10 + p01[2] * w01 + p11[2] * w11;
        a = p00[3] * w00 + p10[3] * w10 + p01[3] * w01 + p11[3] * w11;
    }

    public static int ApplyLocalBrush(
        IntPtr baseBits, IntPtr origBits, int width, int height, int stride,
        int mode, float x0, float y0, float x1, float y1,
        float radius, float strength, float srcOffsetX, float srcOffsetY
    ) {
        if (baseBits == IntPtr.Zero || radius < 1.5f) return 0;
        byte* dstBase = (byte*)baseBits.ToPointer();
        byte* refOrig = origBits != IntPtr.Zero ? (byte*)origBits.ToPointer() : dstBase;

        int rx0 = Math.Max(0, (int)Math.Floor(Math.Min(x0, x1) - radius - 3f));
        int ry0 = Math.Max(0, (int)Math.Floor(Math.Min(y0, y1) - radius - 3f));
        int rx1 = Math.Min(width - 1, (int)Math.Ceiling(Math.Max(x0, x1) + radius + 3f));
        int ry1 = Math.Min(height - 1, (int)Math.Ceiling(Math.Max(y0, y1) + radius + 3f));
        int rw = rx1 - rx0 + 1;
        int rh = ry1 - ry0 + 1;
        if (rw <= 0 || rh <= 0) return 0;

        float rSq = radius * radius;
        float invRSq = 1f / rSq;

        // Snapshot current ROI so spatial warps / blurs read cleanly without in-place tearing
        byte[] roiSnap = new byte[rh * rw * 4];
        for (int yy = 0; yy < rh; yy++) {
            byte* sRow = dstBase + (ry0 + yy) * stride + rx0 * 4;
            Marshal.Copy((IntPtr)sRow, roiSnap, yy * rw * 4, rw * 4);
        }

        // Mode 5: Spot Healing / Blemish Removal — pre-sample 24 clean perimeter anchor points outside brush circle
        float[] ringX = null, ringY = null, ringB = null, ringG = null, ringR = null;
        if (mode == 5) {
            int nRing = 24;
            ringX = new float[nRing]; ringY = new float[nRing];
            ringB = new float[nRing]; ringG = new float[nRing]; ringR = new float[nRing];
            float sampleR = radius * 1.18f;
            for (int k = 0; k < nRing; k++) {
                double ang = (2.0 * Math.PI * k) / nRing;
                float sx = x1 + (float)Math.Cos(ang) * sampleR;
                float sy = y1 + (float)Math.Sin(ang) * sampleR;
                ringX[k] = sx;
                ringY[k] = sy;
                float sb, sg, sr, sa;
                BilinearSample(dstBase, width, height, stride, sx, sy, out sb, out sg, out sr, out sa);
                ringB[k] = sb; ringG[k] = sg; ringR[k] = sr;
            }
        }

        GCHandle snapHandle = GCHandle.Alloc(roiSnap, GCHandleType.Pinned);
        try {
            byte* snapPtr = (byte*)snapHandle.AddrOfPinnedObject().ToPointer();
            float dxVec = x1 - x0;
            float dyVec = y1 - y0;

            for (int yy = 0; yy < rh; yy++) {
                int py = ry0 + yy;
                byte* outRow = dstBase + py * stride;
                byte* snapRow = snapPtr + yy * rw * 4;

                for (int xx = 0; xx < rw; xx++) {
                    int px = rx0 + xx;
                    float dx = px - x1;
                    float dy = py - y1;
                    float d2 = dx * dx + dy * dy;
                    if (d2 >= rSq) continue;

                    float norm = 1f - d2 * invRSq;
                    float falloff = norm * norm; // smooth C1 bell curve (1 - r^2/R^2)^2
                    int outOff = px * 4;
                    int sOff = xx * 4;

                    if (mode == 1) {
                        // Liquify Forward Push (瘦脸推移)
                        float wAmt = falloff * strength * 0.92f;
                        float srcX = px - dxVec * wAmt;
                        float srcY = py - dyVec * wAmt;
                        float sb, sg, sr, sa;
                        // Sample from roiSnap if inside ROI, else dstBase
                        if (srcX >= rx0 && srcX < rx1 && srcY >= ry0 && srcY < ry1) {
                            BilinearSample(snapPtr, rw, rh, rw * 4, srcX - rx0, srcY - ry0, out sb, out sg, out sr, out sa);
                        } else {
                            BilinearSample(dstBase, width, height, stride, srcX, srcY, out sb, out sg, out sr, out sa);
                        }
                        outRow[outOff] = ClampByte(sb);
                        outRow[outOff + 1] = ClampByte(sg);
                        outRow[outOff + 2] = ClampByte(sr);
                    } else if (mode == 2 || mode == 3) {
                        // Mode 2: Liquify Bloat (大眼放大) | Mode 3: Liquify Pucker (收缩瘦鼻)
                        float dir = (mode == 2) ? -1f : 1f;
                        float scale = 1f + dir * falloff * strength * 0.24f;
                        float srcX = x1 + dx * scale;
                        float srcY = y1 + dy * scale;
                        float sb, sg, sr, sa;
                        if (srcX >= rx0 && srcX < rx1 && srcY >= ry0 && srcY < ry1) {
                            BilinearSample(snapPtr, rw, rh, rw * 4, srcX - rx0, srcY - ry0, out sb, out sg, out sr, out sa);
                        } else {
                            BilinearSample(dstBase, width, height, stride, srcX, srcY, out sb, out sg, out sr, out sa);
                        }
                        outRow[outOff] = ClampByte(sb);
                        outRow[outOff + 1] = ClampByte(sg);
                        outRow[outOff + 2] = ClampByte(sr);
                    } else if (mode == 4) {
                        // Liquify Reconstruct (局部还原笔)
                        byte* oPix = refOrig + py * stride + outOff;
                        float mix = Clamp01(falloff * strength * 0.65f);
                        outRow[outOff] = ClampByte(snapRow[sOff] * (1f - mix) + oPix[0] * mix);
                        outRow[outOff + 1] = ClampByte(snapRow[sOff + 1] * (1f - mix) + oPix[1] * mix);
                        outRow[outOff + 2] = ClampByte(snapRow[sOff + 2] * (1f - mix) + oPix[2] * mix);
                    } else if (mode == 5) {
                        // Spot Healing / Blemish Removal (祛痘/污点消除笔 — Shepard Harmonic Membrane Inpainting + Micro-grain)
                        float sumB = 0f, sumG = 0f, sumR = 0f, sumW = 0f;
                        for (int k = 0; k < 24; k++) {
                            float kx = px - ringX[k];
                            float ky = py - ringY[k];
                            float kd2 = kx * kx + ky * ky + 4f;
                            float kw = 1f / (kd2 * kd2);
                            sumB += ringB[k] * kw;
                            sumG += ringG[k] * kw;
                            sumR += ringR[k] * kw;
                            sumW += kw;
                        }
                        float hb = sumB / sumW;
                        float hg = sumG / sumW;
                        float hr = sumR / sumW;
                        // Preserve subtle natural skin pore micro-noise so healed patch never looks plastic
                        uint hs = (uint)(px * 374761393 + py * 668265263);
                        hs = (hs ^ (hs >> 13)) * 1274126177;
                        float micro = (((int)(hs & 0xFFFF) * (1f / 32768f)) - 1f) * 2.4f;
                        float feather = Clamp01(norm * 1.45f) * strength;
                        feather = feather * feather * (3f - 2f * feather);
                        outRow[outOff] = ClampByte(snapRow[sOff] * (1f - feather) + (hb + micro) * feather);
                        outRow[outOff + 1] = ClampByte(snapRow[sOff + 1] * (1f - feather) + (hg + micro) * feather);
                        outRow[outOff + 2] = ClampByte(snapRow[sOff + 2] * (1f - feather) + (hr + micro) * feather);
                    } else if (mode == 6) {
                        // Clone Stamp (仿制图章)
                        float sx = px + srcOffsetX;
                        float sy = py + srcOffsetY;
                        if (sx >= 0f && sx < width && sy >= 0f && sy < height) {
                            float sb, sg, sr, sa;
                            BilinearSample(refOrig, width, height, stride, sx, sy, out sb, out sg, out sr, out sa);
                            float mix = Clamp01(falloff * strength * 0.85f);
                            outRow[outOff] = ClampByte(snapRow[sOff] * (1f - mix) + sb * mix);
                            outRow[outOff + 1] = ClampByte(snapRow[sOff + 1] * (1f - mix) + sg * mix);
                            outRow[outOff + 2] = ClampByte(snapRow[sOff + 2] * (1f - mix) + sr * mix);
                        }
                    } else if (mode == 7 || mode == 8) {
                        // Mode 7: Dodge (减淡提亮) | Mode 8: Burn (加深阴影)
                        float amt = falloff * strength * 0.16f;
                        float b = snapRow[sOff] * (1f / 255f);
                        float g = snapRow[sOff + 1] * (1f / 255f);
                        float r = snapRow[sOff + 2] * (1f / 255f);
                        if (mode == 7) {
                            b = b + (1f - b) * amt;
                            g = g + (1f - g) * amt;
                            r = r + (1f - r) * amt;
                        } else {
                            b = b * (1f - amt);
                            g = g * (1f - amt);
                            r = r * (1f - amt);
                        }
                        outRow[outOff] = ClampByte(b * 255f);
                        outRow[outOff + 1] = ClampByte(g * 255f);
                        outRow[outOff + 2] = ClampByte(r * 255f);
                    } else if (mode == 9) {
                        // Mode 9: Local Blur / Bokeh Soften Brush (局部柔焦虚化)
                        float sumB = 0f, sumG = 0f, sumR = 0f;
                        int cnt = 0;
                        for (int ky = -2; ky <= 2; ky++) {
                            int syy = yy + ky * 2;
                            if (syy < 0) syy = 0; else if (syy >= rh) syy = rh - 1;
                            for (int kx = -2; kx <= 2; kx++) {
                                int sxx = xx + kx * 2;
                                if (sxx < 0) sxx = 0; else if (sxx >= rw) sxx = rw - 1;
                                byte* kp = snapPtr + (syy * rw + sxx) * 4;
                                sumB += kp[0]; sumG += kp[1]; sumR += kp[2];
                                cnt++;
                            }
                        }
                        float mix = Clamp01(falloff * strength * 0.75f);
                        outRow[outOff] = ClampByte(snapRow[sOff] * (1f - mix) + (sumB / cnt) * mix);
                        outRow[outOff + 1] = ClampByte(snapRow[sOff + 1] * (1f - mix) + (sumG / cnt) * mix);
                        outRow[outOff + 2] = ClampByte(snapRow[sOff + 2] * (1f - mix) + (sumR / cnt) * mix);
                    }
                }
            }
            return 1;
        } finally {
            if (snapHandle.IsAllocated) snapHandle.Free();
        }
    }
}

class MRAppExecutable {
    [DllImport("shcore.dll")]
    static extern int SetProcessDpiAwareness(int value);

    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    static extern int SetCurrentProcessExplicitAppUserModelID(string AppID);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SetDllDirectory(string lpPathName);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr LoadLibrary(string lpFileName);

    [DllImport("python313.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern void Py_Initialize();

    [DllImport("python313.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern int PyRun_SimpleString([MarshalAs(UnmanagedType.LPUTF8Str)] string command);

    [DllImport("python313.dll", CallingConvention = CallingConvention.Cdecl)]
    static extern int Py_FinalizeEx();

    static string EscapePy(string s) {
        return s.Replace("\\", "\\\\").Replace("'", "\\'");
    }

    [STAThread]
    static int Main(string[] args) {
        try { SetProcessDpiAwareness(1); } catch { try { SetProcessDPIAware(); } catch { } }
        try { SetCurrentProcessExplicitAppUserModelID("MR.MangaRenderStudio.3.0"); } catch { }

        string appDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
        string rtRoot = Path.Combine(appDir, "runtime");
        string pyDir = Path.Combine(rtRoot, "python");
        string binDir = Path.Combine(rtRoot, "bin");
        string siteDir = Path.Combine(rtRoot, "site-packages");

        Environment.SetEnvironmentVariable("PYTHONHOME", pyDir);
        Environment.SetEnvironmentVariable("PYTHONNOUSERSITE", "1");
        Environment.SetEnvironmentVariable("PATH", pyDir + ";" + binDir + ";" + Environment.GetEnvironmentVariable("PATH"));
        Environment.SetEnvironmentVariable("QT_PLUGIN_PATH", binDir);
        Environment.SetEnvironmentVariable("QT_QPA_PLATFORM_PLUGIN_PATH", Path.Combine(binDir, "platforms"));
        SetDllDirectory(pyDir);
        LoadLibrary(Path.Combine(pyDir, "python313.dll"));

        long ptrPipeline = Marshal.GetFunctionPointerForDelegate(MRNativePhotoDSP.PinPipeline).ToInt64();
        long ptrHistogram = Marshal.GetFunctionPointerForDelegate(MRNativePhotoDSP.PinHistogram).ToInt64();
        long ptrBrush = Marshal.GetFunctionPointerForDelegate(MRNativePhotoDSP.PinBrush).ToInt64();

        Py_Initialize();

        StringBuilder argvList = new StringBuilder();
        argvList.Append("['" + EscapePy(Path.Combine(appDir, "MR.exe")) + "'");
        foreach (string a in args) {
            argvList.Append(", '" + EscapePy(a) + "'");
        }
        argvList.Append("]");

        string boot =
            "import os, sys\n" +
            "os.add_dll_directory(r'" + binDir + "')\n" +
            "os.add_dll_directory(r'" + pyDir + "')\n" +
            "sys.path.insert(0, r'" + siteDir + "')\n" +
            "sys.path.insert(0, r'" + appDir + "')\n" +
            "sys._mr_native_dsp = {\n" +
            "    'pipeline': " + ptrPipeline.ToString() + ",\n" +
            "    'histogram': " + ptrHistogram.ToString() + ",\n" +
            "    'brush': " + ptrBrush.ToString() + ",\n" +
            "}\n" +
            "sys.argv = " + argvList.ToString() + "\n" +
            "import mr_app.main\n" +
            "mr_app.main.run(r'" + appDir + "', sys.argv)\n";

        int rc = PyRun_SimpleString(boot);
        GC.KeepAlive(MRNativePhotoDSP.PinPipeline);
        GC.KeepAlive(MRNativePhotoDSP.PinHistogram);
        GC.KeepAlive(MRNativePhotoDSP.PinBrush);
        Py_FinalizeEx();
        return rc;
    }
}
