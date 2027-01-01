from collections import deque
import colorsys
import ctypes
import json
import math
import os
import struct
import uuid
from PyQt5 import QtCore, QtGui


HSL_BANDS = [
    ("red",     0.0,   "#FF5454", "红",       "Red"),
    ("orange",  28.0,  "#FF9642", "橙(肤色)", "Orange"),
    ("yellow",  58.0,  "#FFE047", "黄",       "Yellow"),
    ("green",   120.0, "#4CE07A", "绿",       "Green"),
    ("aqua",    178.0, "#3AE8E2", "青",       "Aqua"),
    ("blue",    225.0, "#4B9BFF", "蓝",       "Blue"),
    ("purple",  275.0, "#A96EFF", "紫",       "Purple"),
    ("magenta", 322.0, "#FF64C4", "洋红",     "Magenta"),
]

# Photoshop 9-Band Selective Color target ranges (exact order 0..8 in mr_retouch_dsp.c)
SELECTIVE_COLOR_BANDS = [
    ("reds",     "#FF5454", "红色",   "Reds"),
    ("yellows",  "#FFE047", "黄色",   "Yellows"),
    ("greens",   "#4CE07A", "绿色",   "Greens"),
    ("cyans",    "#3AE8E2", "青色",   "Cyans"),
    ("blues",    "#4B9BFF", "蓝色",   "Blues"),
    ("magentas", "#FF64C4", "洋红",   "Magentas"),
    ("whites",   "#F0F5FF", "白色",   "Whites"),
    ("neutrals", "#8C99AE", "中性灰", "Neutrals"),
    ("blacks",   "#3A4354", "黑色",   "Blacks"),
]

# Local Brush Mode IDs matching mr_retouch_dsp.c
BRUSH_MODE_MAP = {
    "liq_push":    1,  # 液化推移 / 瘦脸塑形
    "liq_bloat":   2,  # 液化放大 / 大眼
    "liq_pucker":  3,  # 液化收缩 / 聚拢
    "liq_restore": 4,  # 液化局部还原
    "heal":        5,  # 祛痘 / 污点智能消除笔
    "clone":       6,  # 仿制图章
    "dodge":       7,  # 减淡提亮笔
    "burn":        8,  # 加深阴影笔
    "blur":        9,  # 局部柔焦虚化笔
    "sharpen":    10,  # 局部清晰锐化笔
}

RETOUCH_PRESETS = [
    ("none",        "原图直出",       "Original"),
    ("porcelain",   "清透冷白皮",     "Porcelain Skin"),
    ("fuji_chrome", "富士青橙胶片",   "Fuji Classic"),
    ("airy_jp",     "日系空气感",     "Airy Japanese"),
    ("teal_orange", "电影青橙色",     "Teal / Orange"),
    ("kodak_warm",  "复古暖阳胶片",   "Kodak Gold"),
    ("leica_bw",    "高反差黑白",     "Leica Mono B/W"),
    ("anime_pop",   "漫改二次元精修", "Anime Pop"),
    ("cyber_neon",  "赛博霓虹夜",     "Cyber Neon"),
]


class _NativeDSPBridge:
    """Loads mr_retouch_dsp_v2.dll / mr_retouch_dsp.dll (-O3 SIMD native C kernel) via ctypes."""

    def __init__(self):
        self.lib = None
        base_dir = os.path.dirname(os.path.abspath(__file__))
        candidates = [
            os.path.join(base_dir, "mr_retouch_dsp_v8.dll"),
            os.path.join(base_dir, "mr_retouch_dsp_v7.dll"),
            os.path.join(base_dir, "mr_retouch_dsp_v6.dll"),
            os.path.join(base_dir, "mr_retouch_dsp_v5.dll"),
            os.path.join(base_dir, "mr_retouch_dsp_v4.dll"),
            os.path.join(base_dir, "mr_retouch_dsp_v3.dll"),
            os.path.join(base_dir, "mr_retouch_dsp_v2.dll"),
            os.path.join(base_dir, "mr_retouch_dsp.dll"),
        ]
        for dll_path in candidates:
            if not os.path.exists(dll_path):
                continue
            try:
                lib = ctypes.CDLL(dll_path)
                lib.mr_process_photo_pipeline.argtypes = [
                    ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                ]
                lib.mr_process_photo_pipeline.restype = ctypes.c_int

                lib.mr_compute_histogram.argtypes = [
                    ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
                ]
                lib.mr_compute_histogram.restype = ctypes.c_int

                lib.mr_apply_local_brush.argtypes = [
                    ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
                    ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
                ]
                lib.mr_apply_local_brush.restype = ctypes.c_int

                if hasattr(lib, "mr_extract_lineart_to_alpha"):
                    lib.mr_extract_lineart_to_alpha.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ]
                    lib.mr_extract_lineart_to_alpha.restype = ctypes.c_int

                if hasattr(lib, "mr_smart_subject_cutout"):
                    lib.mr_smart_subject_cutout.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ]
                    lib.mr_smart_subject_cutout.restype = ctypes.c_int

                if hasattr(lib, "mr_apply_local_mask_adjust"):
                    lib.mr_apply_local_mask_adjust.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int,
                        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
                        ctypes.c_float, ctypes.c_int,
                        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
                    ]
                    lib.mr_apply_local_mask_adjust.restype = ctypes.c_int

                if hasattr(lib, "mr_apply_pro_color_grade_and_lut"):
                    lib.mr_apply_pro_color_grade_and_lut.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_void_p, ctypes.c_int,
                        ctypes.c_void_p, ctypes.c_int,
                        ctypes.c_void_p, ctypes.c_int, ctypes.c_float,
                    ]
                    lib.mr_apply_pro_color_grade_and_lut.restype = ctypes.c_int

                if hasattr(lib, "mr_apply_local_mask_v2"):
                    lib.mr_apply_local_mask_v2.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                    ]
                    lib.mr_apply_local_mask_v2.restype = ctypes.c_int

                if hasattr(lib, "mr_apply_local_mask_v3"):
                    lib.mr_apply_local_mask_v3.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_void_p, ctypes.c_int,
                        ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                    ]
                    lib.mr_apply_local_mask_v3.restype = ctypes.c_int

                if hasattr(lib, "mr_apply_clipping_warning"):
                    lib.mr_apply_clipping_warning.argtypes = [
                        ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_int,
                    ]
                    lib.mr_apply_clipping_warning.restype = ctypes.c_int

                if hasattr(lib, "mr_upscale_2x_edge_hd"):
                    lib.mr_upscale_2x_edge_hd.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_float,
                    ]
                    lib.mr_upscale_2x_edge_hd.restype = ctypes.c_int

                if hasattr(lib, "mr_apply_straighten_and_perspective"):
                    lib.mr_apply_straighten_and_perspective.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_int,
                    ]
                    lib.mr_apply_straighten_and_perspective.restype = ctypes.c_int

                if hasattr(lib, "mr_inpaint_object_removal"):
                    lib.mr_inpaint_object_removal.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int,
                    ]
                    lib.mr_inpaint_object_removal.restype = ctypes.c_int

                if hasattr(lib, "mr_apply_portrait_and_defringe"):
                    lib.mr_apply_portrait_and_defringe.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_float, ctypes.c_float, ctypes.c_float,
                    ]
                    lib.mr_apply_portrait_and_defringe.restype = ctypes.c_int

                if hasattr(lib, "mr_demosaic_bayer16"):
                    lib.mr_demosaic_bayer16.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_float, ctypes.c_float,
                        ctypes.c_float, ctypes.c_float, ctypes.c_float,
                    ]
                    lib.mr_demosaic_bayer16.restype = ctypes.c_int

                if hasattr(lib, "mr_get_parallel_worker_count"):
                    lib.mr_get_parallel_worker_count.argtypes = []
                    lib.mr_get_parallel_worker_count.restype = ctypes.c_int

                if hasattr(lib, "mr_adjust_layer_hsl"):
                    lib.mr_adjust_layer_hsl.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_int,
                    ]
                    lib.mr_adjust_layer_hsl.restype = ctypes.c_int

                if hasattr(lib, "mr_apply_bloom_and_halation"):
                    lib.mr_apply_bloom_and_halation.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_float, ctypes.c_float,
                    ]
                    lib.mr_apply_bloom_and_halation.restype = ctypes.c_int

                if hasattr(lib, "mr_morphology_mask8"):
                    lib.mr_morphology_mask8.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ]
                    lib.mr_morphology_mask8.restype = ctypes.c_int

                if hasattr(lib, "mr_magic_wand_mask"):
                    lib.mr_magic_wand_mask.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ]
                    lib.mr_magic_wand_mask.restype = ctypes.c_int

                if hasattr(lib, "mr_trace_mask_contours"):
                    lib.mr_trace_mask_contours.argtypes = [
                        ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_void_p, ctypes.c_int,
                    ]
                    lib.mr_trace_mask_contours.restype = ctypes.c_int

                self.lib = lib
                break
            except Exception:
                self.lib = None


NATIVE_DSP = _NativeDSPBridge()
_CUBE_LUT_CACHE = {}


def load_cube_lut_file(path):
    """Parses standard Adobe / DaVinci / Sony .cube 3D LUT files and caches the ctypes float table in RAM."""
    if not path or not os.path.exists(path):
        return None
    abs_p = os.path.abspath(path)
    try:
        mtime = round(os.path.getmtime(abs_p), 2)
    except OSError:
        mtime = 0.0
    ckey = (abs_p, mtime)
    if ckey in _CUBE_LUT_CACHE:
        return _CUBE_LUT_CACHE[ckey]

    title = os.path.splitext(os.path.basename(abs_p))[0]
    lut_size = 0
    domain_min = [0.0, 0.0, 0.0]
    domain_max = [1.0, 1.0, 1.0]
    floats = []

    with open(abs_p, "r", encoding="utf-8", errors="replace") as f:
        for raw_ln in f:
            ln = raw_ln.strip()
            if not ln or ln.startswith("#"):
                continue
            up = ln.upper()
            if up.startswith("TITLE"):
                parts = ln.split(None, 1)
                if len(parts) > 1:
                    title = parts[1].strip().strip('"').strip("'")
            elif up.startswith("LUT_3D_SIZE"):
                parts = ln.split()
                if len(parts) >= 2:
                    lut_size = int(parts[1])
            elif up.startswith("LUT_1D_SIZE"):
                raise ValueError("1D LUT not supported in 3D LUT slot")
            elif up.startswith("DOMAIN_MIN"):
                vals = [float(x) for x in ln.split()[1:4]]
                if len(vals) == 3:
                    domain_min = vals
            elif up.startswith("DOMAIN_MAX"):
                vals = [float(x) for x in ln.split()[1:4]]
                if len(vals) == 3:
                    domain_max = vals
            elif ln[0] in "0123456789+-." and lut_size >= 2:
                parts = ln.split()
                if len(parts) >= 3:
                    r_v, g_v, b_v = float(parts[0]), float(parts[1]), float(parts[2])
                    # Normalize custom domain if present
                    r_v = (r_v - domain_min[0]) / max(1e-6, domain_max[0] - domain_min[0])
                    g_v = (g_v - domain_min[1]) / max(1e-6, domain_max[1] - domain_min[1])
                    b_v = (b_v - domain_min[2]) / max(1e-6, domain_max[2] - domain_min[2])
                    floats.extend((
                        max(0.0, min(1.0, r_v)),
                        max(0.0, min(1.0, g_v)),
                        max(0.0, min(1.0, b_v)),
                    ))

    expected = lut_size * lut_size * lut_size * 3
    if lut_size < 2 or lut_size > 66 or len(floats) < expected:
        raise ValueError(f"Invalid .cube 3D LUT: size={lut_size}, floats={len(floats)}")

    c_arr = (ctypes.c_float * expected)(*floats[:expected])
    if len(_CUBE_LUT_CACHE) > 12:
        _CUBE_LUT_CACHE.clear()
    entry = (title, lut_size, c_arr)
    _CUBE_LUT_CACHE[ckey] = entry
    return entry


def export_params_as_cube_lut(params, out_path, lut_size=17, title="MR_Custom_Grade"):
    """Bakes the current color grade (Curves, WB, Tone, HSL, 3-Way Color Wheels, PS Selective Color)
    into an industry-standard .cube 3D LUT file usable in Premiere, DaVinci Resolve, CapCut, or MR!"""
    n = max(5, min(33, int(lut_size)))
    w = n * n
    h = n
    hald = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32)
    span = float(n - 1)
    for bi in range(n):
        bv = int(round((bi / span) * 255.0))
        for gi in range(n):
            gv = int(round((gi / span) * 255.0))
            for ri in range(n):
                rv = int(round((ri / span) * 255.0))
                hald.setPixel(gi * n + ri, bi, QtGui.qRgba(rv, gv, bv, 255))

    # Clone without vignette/grain/spatial masks/blur/bloom/halation so only pure 3D color transform is baked
    clean_p = params.clone()
    clean_p.bloom = 0
    clean_p.halation = 0
    clean_p.vignette = 0
    clean_p.grain = 0
    clean_p.skin_smooth = 0
    clean_p.clarity = 0
    clean_p.sharpen = 0
    clean_p.denoise = 0
    clean_p.mask_type = 0
    graded = apply_retouch_params_to_qimage(hald, clean_p, allow_mask_overlay=False)

    lines = [
        f'TITLE "{title}"',
        "# Generated by MR Studio Pro Color Engine",
        f"LUT_3D_SIZE {n}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
    ]
    for bi in range(n):
        for gi in range(n):
            for ri in range(n):
                px = graded.pixel(gi * n + ri, bi)
                rf = QtGui.qRed(px) / 255.0
                gf = QtGui.qGreen(px) / 255.0
                bf = QtGui.qBlue(px) / 255.0
                lines.append(f"{rf:.6f} {gf:.6f} {bf:.6f}")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return os.path.exists(out_path)


def _user_presets_path():
    app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    portable_dir = os.path.join(app_root, "user_data")
    try:
        os.makedirs(portable_dir, exist_ok=True)
        return os.path.join(portable_dir, "user_presets.json")
    except OSError:
        return os.path.join(os.path.expanduser("~"), ".mr_studio_user_presets.json")


def load_user_retouch_presets():
    p = _user_presets_path()
    if not os.path.exists(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            items = json.load(f)
            return items if isinstance(items, list) else []
    except Exception:
        return []


def save_user_retouch_preset(name, params):
    items = load_user_retouch_presets()
    clean_name = (name or "Custom").strip()[:28]
    entry = {
        "id": f"user_{uuid.uuid4().hex[:8]}",
        "name": clean_name,
        "params": params.to_dict(),
    }
    items = [it for it in items if it.get("name") != clean_name]
    items.append(entry)
    with open(_user_presets_path(), "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    return entry


def delete_user_retouch_preset(preset_id):
    items = load_user_retouch_presets()
    kept = [it for it in items if it.get("id") != preset_id]
    with open(_user_presets_path(), "w", encoding="utf-8") as f:
        json.dump(kept, f, ensure_ascii=False, indent=2)
    return len(kept) < len(items)


def evaluate_monotone_curve_256(points):
    """Fritsch-Carlson Monotone Cubic Hermite Spline (PCHIP) over 256 levels [0.0..1.0].
    Identical mathematical behavior to Photoshop & Lightroom Tone Curves (zero overshoot)."""
    if not points or len(points) < 2:
        return [i / 255.0 for i in range(256)]

    pts = sorted((max(0.0, min(1.0, float(x))), max(0.0, min(1.0, float(y)))) for x, y in points)
    # Deduplicate near-identical x coordinates
    clean = [pts[0]]
    for x, y in pts[1:]:
        if x - clean[-1][0] < 1e-4:
            clean[-1] = (clean[-1][0], y)
        else:
            clean.append((x, y))
    if len(clean) < 2:
        v = clean[0][1]
        return [v for _ in range(256)]

    n = len(clean)
    xs = [p[0] for p in clean]
    ys = [p[1] for p in clean]

    if n == 2:
        x0, y0 = clean[0]
        x1, y1 = clean[1]
        out = []
        for i in range(256):
            t = i / 255.0
            if t <= x0:
                out.append(y0)
            elif t >= x1:
                out.append(y1)
            else:
                u = (t - x0) / max(1e-6, x1 - x0)
                out.append(max(0.0, min(1.0, y0 + (y1 - y0) * u)))
        return out

    dx = [xs[i + 1] - xs[i] for i in range(n - 1)]
    sec = [(ys[i + 1] - ys[i]) / dx[i] for i in range(n - 1)]

    m = [0.0] * n
    m[0] = sec[0]
    m[-1] = sec[-1]
    for i in range(1, n - 1):
        if sec[i - 1] * sec[i] <= 0.0:
            m[i] = 0.0
        else:
            m[i] = (sec[i - 1] + sec[i]) * 0.5

    for i in range(n - 1):
        if abs(sec[i]) < 1e-6:
            m[i] = 0.0
            m[i + 1] = 0.0
        else:
            a = m[i] / sec[i]
            b = m[i + 1] / sec[i]
            h = math.hypot(a, b)
            if h > 3.0:
                tau = 3.0 / h
                m[i] = tau * a * sec[i]
                m[i + 1] = tau * b * sec[i]

    out = []
    seg = 0
    for i in range(256):
        t = i / 255.0
        if t <= xs[0]:
            out.append(ys[0])
            continue
        if t >= xs[-1]:
            out.append(ys[-1])
            continue
        while seg < n - 2 and t > xs[seg + 1]:
            seg += 1
        h = dx[seg]
        u = (t - xs[seg]) / h
        u2 = u * u
        u3 = u2 * u
        h00 = 2.0 * u3 - 3.0 * u2 + 1.0
        h10 = u3 - 2.0 * u2 + u
        h01 = -2.0 * u3 + 3.0 * u2
        h11 = u3 - u2
        val = h00 * ys[seg] + h10 * h * m[seg] + h01 * ys[seg + 1] + h11 * h * m[seg + 1]
        out.append(max(0.0, min(1.0, val)))
    return out


class LocalMaskLayer:
    """One independent non-destructive local adjustment mask layer (stackable in RetouchParams.mask_layers)."""

    MASK_FIELDS = (
        "mask_type", "mask_p0", "mask_p1", "mask_lum_min", "mask_lum_max",
        "mask_color_rgb", "mask_color_tol", "mask_feather", "mask_invert",
        "mask_exp", "mask_cont", "mask_sat", "mask_temp", "mask_hue",
        "mask_clarity", "mask_sharpen", "mask_blur",
    )

    def __init__(self, mask_type=5, name=""):
        self.uid = uuid.uuid4().hex[:8]
        self.name = name or ""
        self.enabled = True
        self.mask_type = int(mask_type)
        self.mask_p0 = (0.50, 0.14) if mask_type == 1 else (0.50, 0.46)
        self.mask_p1 = (0.50, 0.56) if mask_type == 1 else (0.78, 0.74)
        self.mask_lum_min = 55
        self.mask_lum_max = 100
        self.mask_color_rgb = (78, 152, 235)
        self.mask_color_tol = 32
        self.mask_feather = 55
        self.mask_invert = False
        self.mask_exp = 0.0
        self.mask_cont = 0
        self.mask_sat = 0
        self.mask_temp = 0
        self.mask_hue = 0
        self.mask_clarity = 0
        self.mask_sharpen = 0
        self.mask_blur = 0
        self.brush_mask_img = QtGui.QImage()

    def clone(self):
        c = LocalMaskLayer(mask_type=self.mask_type, name=self.name)
        c.uid = self.uid
        c.enabled = self.enabled
        for attr in self.MASK_FIELDS:
            setattr(c, attr, getattr(self, attr))
        if not self.brush_mask_img.isNull():
            c.brush_mask_img = self.brush_mask_img.copy()
        return c

    def has_active_adjustments(self):
        return self.mask_type in (1, 2, 3, 4, 5) and (
            abs(self.mask_exp) > 0.005
            or self.mask_cont != 0
            or self.mask_sat != 0
            or self.mask_temp != 0
            or self.mask_hue != 0
            or self.mask_clarity != 0
            or self.mask_sharpen != 0
            or self.mask_blur != 0
        )

    def sync_from_params(self, params, brush_mask_img=None):
        for attr in self.MASK_FIELDS:
            setattr(self, attr, getattr(params, attr))
        if brush_mask_img is not None and not brush_mask_img.isNull():
            self.brush_mask_img = brush_mask_img

    def apply_to_params(self, params):
        for attr in self.MASK_FIELDS:
            setattr(params, attr, getattr(self, attr))


class RetouchParams:
    """Complete non-destructive Lightroom/Photoshop/Snapseed/醒图 parametric adjustment model."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.preset_id = "none"
        # White Balance & Basic Light (-100 .. +100, except exposure -2.0 .. +2.0)
        self.temp = 0          # -100 (Cool Blue) .. +100 (Warm Amber)
        self.tint = 0          # -100 (Green) .. +100 (Magenta)
        self.exposure = 0.0    # -2.00 .. +2.00 EV
        self.contrast = 0      # -100 .. +100
        self.highlights = 0    # -100 .. +100
        self.shadows = 0       # -100 .. +100
        self.whites = 0        # -100 .. +100
        self.blacks = 0        # -100 .. +100
        self.vibrance = 0      # -100 .. +100
        self.saturation = 0    # -100 .. +100

        # Beauty, Detail & Cinema Effects
        self.skin_smooth = 0   # 0 .. 100 (Edge-preserving bilateral beauty smooth)
        self.clarity = 0       # -100 .. +100 (Midtone local contrast)
        self.dehaze = 0        # -100 .. +100 (Atmospheric veil removal)
        self.sharpen = 0       # 0 .. 100 (Unsharp mask)
        self.denoise = 0       # 0 .. 100
        self.vignette = 0      # -100 (Dark cinema) .. +100 (Dreamy white)
        self.grain = 0         # 0 .. 100 (35mm analog film grain)
        self.skin_even = 0     # 0 .. 100 (Portrait skin tone evening & redness calm)
        self.anti_shine = 0    # 0 .. 100 (Portrait T-zone specular anti-shine matte)
        self.ca_defringe = 0   # 0 .. 100 (Lens purple/green chromatic aberration defringe)
        self.bloom = 0         # 0 .. 100 (Dreamy Pro-Mist / Anime Orton highlight bloom glow)
        self.halation = 0      # 0 .. 100 (Kodak Vision3 warm red-orange film highlight halation)

        # 4-Channel Spline Tone Curves: Master RGB, Red, Green, Blue
        self.curves = {
            "rgb": [(0.0, 0.0), (1.0, 1.0)],
            "r":   [(0.0, 0.0), (1.0, 1.0)],
            "g":   [(0.0, 0.0), (1.0, 1.0)],
            "b":   [(0.0, 0.0), (1.0, 1.0)],
        }

        # 8-Band HSL Color Mixer: band_id -> [hue(-100..100), sat(-100..100), lum(-100..100)]
        self.hsl = {b_id: [0, 0, 0] for b_id, *_ in HSL_BANDS}

        # 3-Way Color Grading Wheels (Shadows / Midtones / Highlights): [hue_deg(0..360), sat_01(0..1), lum(-50..50)]
        self.color_wheels = {
            "shadows":    [210.0, 0.0, 0],
            "midtones":   [32.0,  0.0, 0],
            "highlights": [42.0,  0.0, 0],
        }
        self.wheel_balance = 0           # -100 .. +100
        self.wheel_blending = 50         # 0 .. 100

        # Photoshop 9-Band Selective Color CMYK: band_id -> [cyan, magenta, yellow, black] (-100..+100)
        self.selective_color = {b_id: [0, 0, 0, 0] for b_id, *_ in SELECTIVE_COLOR_BANDS}

        # External .cube 3D LUT Filter
        self.cube_lut_path = ""
        self.cube_lut_strength = 100     # 0 .. 150 %

        # 5-Mode Smart Local Mask:
        # 0=Off, 1=Linear Graduated, 2=Radial Spotlight, 3=Luminosity Range, 4=Eyedropper Color Range, 5=Hand-Painted Brush Mask
        self.mask_type = 0
        self.mask_p0 = (0.50, 0.14)      # Normalized (x0, y0)
        self.mask_p1 = (0.50, 0.56)      # Normalized (x1, y1)
        self.mask_lum_min = 55           # 0 .. 100 (Luminosity Range min)
        self.mask_lum_max = 100          # 0 .. 100 (Luminosity Range max)
        self.mask_color_rgb = (78, 152, 235)  # Sampled target RGB (0..255) for Color Range Mask
        self.mask_color_tol = 32         # 5 .. 100
        self.mask_show_overlay = False   # Live Ruby-Red mask selection preview (never baked on export)
        self.mask_feather = 55           # 5 .. 100
        self.mask_invert = False
        self.mask_exp = 0.0              # -2.0 .. +2.0 EV
        self.mask_cont = 0               # -100 .. +100
        self.mask_sat = 0                # -100 .. +100
        self.mask_temp = 0               # -100 .. +100
        self.mask_hue = 0                # -180 .. +180 deg
        self.mask_clarity = 0            # -100 .. +100 (Local midtone clarity)
        self.mask_sharpen = 0            # 0 .. 100 (Local luminance anti-halo sharpen)
        self.mask_blur = 0               # 0 .. 100 (Local optical bokeh blur)

        # Multi-Layer Non-Destructive Local Mask Stack (Feature 5)
        self.mask_layers = []
        self.active_mask_idx = -1

        # Geometry: Free-Angle Straighten & H/V Perspective Keystone Correction (Feature 6)
        self.straighten_deg = 0.0        # -45.0 .. +45.0 deg
        self.persp_h = 0                 # -40 .. +40
        self.persp_v = 0                 # -40 .. +40
        self.geom_auto_crop = True

    def clone(self):
        c = RetouchParams()
        c.preset_id = self.preset_id
        for attr in (
            "temp", "tint", "exposure", "contrast", "highlights", "shadows",
            "whites", "blacks", "vibrance", "saturation",
            "skin_smooth", "skin_even", "anti_shine", "ca_defringe", "bloom", "halation",
            "clarity", "dehaze", "sharpen", "denoise", "vignette", "grain",
            "wheel_balance", "wheel_blending",
            "cube_lut_path", "cube_lut_strength",
            "mask_type", "mask_p0", "mask_p1", "mask_lum_min", "mask_lum_max",
            "mask_color_rgb", "mask_color_tol", "mask_show_overlay",
            "mask_feather", "mask_invert",
            "mask_exp", "mask_cont", "mask_sat", "mask_temp", "mask_hue",
            "mask_clarity", "mask_sharpen", "mask_blur",
            "straighten_deg", "persp_h", "persp_v", "geom_auto_crop",
        ):
            setattr(c, attr, getattr(self, attr))
        c.curves = {k: list(v) for k, v in self.curves.items()}
        c.hsl = {k: list(v) for k, v in self.hsl.items()}
        c.color_wheels = {k: list(v) for k, v in self.color_wheels.items()}
        c.selective_color = {k: list(v) for k, v in self.selective_color.items()}
        c.mask_layers = [m.clone() for m in self.mask_layers]
        c.active_mask_idx = self.active_mask_idx
        return c

    def active_mask_layer(self):
        if 0 <= self.active_mask_idx < len(self.mask_layers):
            return self.mask_layers[self.active_mask_idx]
        return None

    def sync_active_layer_from_params(self, brush_mask_img=None):
        lyr = self.active_mask_layer()
        if lyr is not None:
            lyr.sync_from_params(self, brush_mask_img=brush_mask_img)

    def load_active_layer_into_params(self):
        lyr = self.active_mask_layer()
        if lyr is not None:
            lyr.apply_to_params(self)
        else:
            self.mask_type = 0

    def add_mask_layer(self, mask_type=5, name="", img_size=None):
        lyr = LocalMaskLayer(mask_type=mask_type, name=name)
        if img_size is not None and img_size.width() > 0 and img_size.height() > 0:
            bm = QtGui.QImage(img_size.width(), img_size.height(), QtGui.QImage.Format_Grayscale8)
            bm.fill(0)
            lyr.brush_mask_img = bm
        self.mask_layers.append(lyr)
        self.active_mask_idx = len(self.mask_layers) - 1
        lyr.apply_to_params(self)
        return lyr

    def remove_mask_layer(self, idx):
        if not (0 <= idx < len(self.mask_layers)):
            return False
        self.mask_layers.pop(idx)
        if not self.mask_layers:
            self.active_mask_idx = -1
            self.mask_type = 0
        else:
            self.active_mask_idx = min(idx, len(self.mask_layers) - 1)
            self.load_active_layer_into_params()
        return True

    def has_geometry_adjust(self):
        return abs(self.straighten_deg) >= 0.05 or self.persp_h != 0 or self.persp_v != 0

    def to_dict(self):
        return {
            "preset_id": self.preset_id,
            "temp": self.temp, "tint": self.tint,
            "exposure": self.exposure, "contrast": self.contrast,
            "highlights": self.highlights, "shadows": self.shadows,
            "whites": self.whites, "blacks": self.blacks,
            "vibrance": self.vibrance, "saturation": self.saturation,
            "skin_smooth": self.skin_smooth, "skin_even": self.skin_even,
            "anti_shine": self.anti_shine, "ca_defringe": self.ca_defringe,
            "bloom": self.bloom, "halation": self.halation,
            "clarity": self.clarity,
            "dehaze": self.dehaze, "sharpen": self.sharpen,
            "denoise": self.denoise, "vignette": self.vignette, "grain": self.grain,
            "curves": {k: [list(pt) for pt in v] for k, v in self.curves.items()},
            "hsl": {k: list(v) for k, v in self.hsl.items()},
            "color_wheels": {k: list(v) for k, v in self.color_wheels.items()},
            "wheel_balance": self.wheel_balance,
            "wheel_blending": self.wheel_blending,
            "selective_color": {k: list(v) for k, v in self.selective_color.items()},
            "cube_lut_path": self.cube_lut_path,
            "cube_lut_strength": self.cube_lut_strength,
        }

    def load_from_dict(self, d):
        if not isinstance(d, dict):
            return
        self.reset()
        for attr in (
            "preset_id", "temp", "tint", "exposure", "contrast", "highlights", "shadows",
            "whites", "blacks", "vibrance", "saturation",
            "skin_smooth", "skin_even", "anti_shine", "ca_defringe", "bloom", "halation",
            "clarity", "dehaze", "sharpen", "denoise", "vignette", "grain",
            "wheel_balance", "wheel_blending", "cube_lut_path", "cube_lut_strength",
        ):
            if attr in d:
                setattr(self, attr, d[attr])
        if isinstance(d.get("curves"), dict):
            for ch in ("rgb", "r", "g", "b"):
                if ch in d["curves"] and len(d["curves"][ch]) >= 2:
                    self.curves[ch] = [(float(p[0]), float(p[1])) for p in d["curves"][ch]]
        if isinstance(d.get("hsl"), dict):
            for bid, vals in d["hsl"].items():
                if bid in self.hsl and len(vals) == 3:
                    self.hsl[bid] = [int(vals[0]), int(vals[1]), int(vals[2])]
        if isinstance(d.get("color_wheels"), dict):
            for z in ("shadows", "midtones", "highlights"):
                if z in d["color_wheels"] and len(d["color_wheels"][z]) == 3:
                    wv = d["color_wheels"][z]
                    self.color_wheels[z] = [float(wv[0]), float(wv[1]), int(wv[2])]
        if isinstance(d.get("selective_color"), dict):
            for bid, vals in d["selective_color"].items():
                if bid in self.selective_color and len(vals) == 4:
                    self.selective_color[bid] = [int(vals[0]), int(vals[1]), int(vals[2]), int(vals[3])]

    def has_active_local_mask(self):
        return self.mask_type in (1, 2, 3, 4, 5) and (
            abs(self.mask_exp) > 0.005
            or self.mask_cont != 0
            or self.mask_sat != 0
            or self.mask_temp != 0
            or self.mask_hue != 0
            or self.mask_clarity != 0
            or self.mask_sharpen != 0
            or self.mask_blur != 0
        )

    def has_any_color_wheels(self):
        return any(v[1] > 0.005 or abs(v[2]) > 0 for v in self.color_wheels.values())

    def has_any_selective_color(self):
        return any(any(c != 0 for c in vals) for vals in self.selective_color.values())

    def build_wheel_floats_16(self):
        arr = (ctypes.c_float * 16)()
        for idx, z in enumerate(("shadows", "midtones", "highlights")):
            hue_deg, sat_01, lum_i = self.color_wheels.get(z, [0.0, 0.0, 0])
            sat = max(0.0, min(1.0, float(sat_01)))
            if sat > 0.003:
                pr, pg, pb = colorsys.hsv_to_rgb((float(hue_deg) % 360.0) / 360.0, 1.0, 1.0)
                # Center-balanced chromaticity delta vector
                strength = sat * 0.44
                arr[idx * 4 + 0] = (pr - 0.5) * strength
                arr[idx * 4 + 1] = (pg - 0.5) * strength
                arr[idx * 4 + 2] = (pb - 0.5) * strength
            arr[idx * 4 + 3] = float(lum_i) / 180.0
        arr[12] = max(-1.0, min(1.0, self.wheel_balance / 100.0))
        arr[13] = max(0.0, min(1.0, self.wheel_blending / 100.0))
        return arr

    def build_selective_color_floats_36(self):
        arr = (ctypes.c_float * 36)()
        for idx, (bid, *_) in enumerate(SELECTIVE_COLOR_BANDS):
            c_v, m_v, y_v, k_v = self.selective_color.get(bid, [0, 0, 0, 0])
            base = idx * 4
            arr[base + 0] = c_v / 100.0
            arr[base + 1] = m_v / 100.0
            arr[base + 2] = y_v / 100.0
            arr[base + 3] = k_v / 100.0
        return arr

    def has_any_hsl(self):
        return any(v[0] != 0 or v[1] != 0 or v[2] != 0 for v in self.hsl.values())

    def apply_preset(self, preset_id):
        self.reset()
        self.preset_id = preset_id

        if preset_id == "porcelain":
            # 醒图爆款清透冷白皮：提亮橙色肤色明度 + 柔肤磨皮 + 清透微冷高光
            self.temp = -8
            self.tint = 4
            self.exposure = 0.14
            self.highlights = -18
            self.shadows = 24
            self.vibrance = 14
            self.skin_smooth = 52
            self.clarity = -8
            self.sharpen = 18
            self.hsl["orange"] = [-4, -10, 30]
            self.hsl["red"] = [2, 8, 12]
            self.selective_color["yellows"] = [-10, 0, -22, -6]
            self.color_wheels["highlights"] = [205.0, 0.08, 3]
            self.curves["rgb"] = [(0.0, 0.0), (0.25, 0.27), (0.75, 0.79), (1.0, 1.0)]

        elif preset_id == "fuji_chrome":
            # 富士 Classic Chrome 青橙胶片
            self.temp = -6
            self.contrast = 16
            self.highlights = -22
            self.shadows = 14
            self.vibrance = 18
            self.saturation = -6
            self.clarity = 16
            self.vignette = -20
            self.grain = 16
            self.hsl["green"] = [18, -22, -10]
            self.hsl["blue"] = [-14, -12, -12]
            self.hsl["aqua"] = [-10, 16, -6]
            self.hsl["orange"] = [-4, 12, 8]
            self.curves["rgb"] = [(0.0, 0.03), (0.24, 0.21), (0.76, 0.80), (1.0, 0.98)]

        elif preset_id == "airy_jp":
            # 日系空气感清透高调
            self.temp = -10
            self.tint = -4
            self.exposure = 0.24
            self.contrast = -14
            self.highlights = -16
            self.shadows = 32
            self.vibrance = 20
            self.saturation = -8
            self.hsl["aqua"] = [-6, 22, 14]
            self.hsl["blue"] = [-12, 10, 16]
            self.hsl["green"] = [16, -16, 14]
            self.curves["rgb"] = [(0.0, 0.06), (0.50, 0.55), (1.0, 0.99)]

        elif preset_id == "teal_orange":
            # 好莱坞电影青橙色调
            self.contrast = 20
            self.highlights = -20
            self.shadows = 12
            self.clarity = 22
            self.dehaze = 14
            self.vignette = -28
            self.hsl["blue"] = [-26, 24, -12]
            self.hsl["aqua"] = [-14, 30, -6]
            self.hsl["orange"] = [-4, 24, 10]
            self.hsl["yellow"] = [-22, -18, 0]
            self.color_wheels["shadows"] = [196.0, 0.24, -3]
            self.color_wheels["highlights"] = [34.0, 0.22, 2]
            self.curves["b"] = [(0.0, 0.05), (0.5, 0.50), (1.0, 0.93)]
            self.curves["r"] = [(0.0, 0.0), (0.5, 0.52), (1.0, 1.0)]

        elif preset_id == "kodak_warm":
            # 柯达暖阳复古胶片
            self.temp = 24
            self.tint = 6
            self.exposure = 0.08
            self.contrast = 12
            self.shadows = 18
            self.highlights = -14
            self.vibrance = 16
            self.vignette = -18
            self.grain = 22
            self.curves["rgb"] = [(0.0, 0.04), (0.28, 0.26), (0.76, 0.81), (1.0, 0.98)]
            self.curves["b"] = [(0.0, 0.0), (0.5, 0.46), (1.0, 0.92)]

        elif preset_id == "leica_bw":
            # 徕卡高反差黑白纪实
            self.saturation = -100
            self.contrast = 28
            self.highlights = -16
            self.shadows = -8
            self.whites = 18
            self.blacks = -14
            self.clarity = 34
            self.sharpen = 24
            self.vignette = -26
            self.grain = 20
            self.curves["rgb"] = [(0.0, 0.0), (0.22, 0.17), (0.78, 0.84), (1.0, 1.0)]

        elif preset_id == "anime_pop":
            # 漫改二次元/插画成图精修：通透去灰 + 鲜明色彩 + 锐利线条
            self.exposure = 0.08
            self.contrast = 14
            self.highlights = -12
            self.shadows = 18
            self.vibrance = 30
            self.saturation = 8
            self.dehaze = 18
            self.clarity = 18
            self.sharpen = 30
            self.curves["rgb"] = [(0.0, 0.0), (0.22, 0.20), (0.78, 0.83), (1.0, 1.0)]

        elif preset_id == "cyber_neon":
            # 赛博霓虹夜景
            self.temp = -22
            self.tint = 26
            self.contrast = 24
            self.highlights = -14
            self.shadows = 16
            self.vibrance = 32
            self.dehaze = 20
            self.clarity = 20
            self.vignette = -30
            self.hsl["blue"] = [8, 36, 8]
            self.hsl["purple"] = [10, 42, 12]
            self.hsl["magenta"] = [-6, 40, 14]
            self.hsl["aqua"] = [-8, 34, 10]

    def build_bgr_lut_768(self):
        """Builds 768-byte ctypes array [B(256), G(256), R(256)] baking Master+RGB Curves & Temp/Tint WB."""
        c_rgb = evaluate_monotone_curve_256(self.curves["rgb"])
        c_r = evaluate_monotone_curve_256(self.curves["r"])
        c_g = evaluate_monotone_curve_256(self.curves["g"])
        c_b = evaluate_monotone_curve_256(self.curves["b"])

        # White Balance channel gains (Temp: Blue<->Red/Yellow, Tint: Green<->Magenta)
        t_norm = self.temp / 100.0
        ti_norm = self.tint / 100.0
        r_gain = (1.0 + t_norm * 0.20) * (1.0 + ti_norm * 0.08)
        g_gain = (1.0 + t_norm * 0.03) * (1.0 - ti_norm * 0.14)
        b_gain = (1.0 - t_norm * 0.22) * (1.0 + ti_norm * 0.08)

        def _interp256(arr, v01):
            p = max(0.0, min(1.0, v01)) * 255.0
            idx = int(p)
            if idx >= 255:
                return arr[255]
            f = p - idx
            return arr[idx] * (1.0 - f) + arr[idx + 1] * f

        arr = (ctypes.c_uint8 * 768)()
        for i in range(256):
            x = i / 255.0
            # Master curve -> WB gain -> per-channel curve
            m = c_rgb[i]
            vb = _interp256(c_b, m * b_gain)
            vg = _interp256(c_g, m * g_gain)
            vr = _interp256(c_r, m * r_gain)
            arr[i] = max(0, min(255, int(round(vb * 255.0))))
            arr[256 + i] = max(0, min(255, int(round(vg * 255.0))))
            arr[512 + i] = max(0, min(255, int(round(vr * 255.0))))
        return arr

    def build_hsl_lut_1080(self):
        """Builds 1080-float ctypes array (360 deg * [hue_shift, sat_mult, lum_shift]) across 8 color bands."""
        arr = (ctypes.c_float * 1080)()
        if not self.has_any_hsl():
            for d in range(360):
                arr[d * 3 + 1] = 1.0
            return arr

        band_specs = []
        for b_id, center_deg, *_ in HSL_BANDS:
            h_v, s_v, l_v = self.hsl[b_id]
            if h_v != 0 or s_v != 0 or l_v != 0:
                # Bandwidth: tighter around red/orange/yellow (34 deg), wider around green/blue/purple (46 deg)
                bw = 34.0 if b_id in ("red", "orange", "yellow") else 46.0
                band_specs.append((center_deg, bw, h_v * 0.36, s_v / 100.0, l_v / 100.0))

        for deg in range(360):
            dh_sum = 0.0
            ds_sum = 0.0
            dl_sum = 0.0
            for c_deg, bw, h_shift, s_delta, l_delta in band_specs:
                diff = abs(deg - c_deg)
                if diff > 180.0:
                    diff = 360.0 - diff
                if diff < bw:
                    t = 1.0 - diff / bw
                    w = t * t * (3.0 - 2.0 * t)
                    dh_sum += h_shift * w
                    ds_sum += s_delta * w
                    dl_sum += l_delta * w
            base = deg * 3
            arr[base] = dh_sum
            arr[base + 1] = max(0.0, min(2.6, 1.0 + ds_sum))
            arr[base + 2] = max(-1.0, min(1.0, dl_sum))
        return arr

    def build_params_floats_16(self):
        arr = (ctypes.c_float * 16)()
        arr[0] = float(self.exposure)
        arr[1] = self.contrast / 100.0
        arr[2] = self.highlights / 100.0
        arr[3] = self.shadows / 100.0
        arr[4] = self.whites / 100.0
        arr[5] = self.blacks / 100.0
        arr[6] = self.vibrance / 100.0
        arr[7] = self.saturation / 100.0
        arr[8] = self.dehaze / 100.0
        arr[9] = self.skin_smooth / 100.0
        arr[10] = self.clarity / 100.0
        arr[11] = self.sharpen / 100.0
        arr[12] = self.denoise / 100.0
        arr[13] = self.vignette / 100.0
        arr[14] = self.grain / 100.0
        arr[15] = 1.0 if self.has_any_hsl() else 0.0
        return arr


def apply_clipping_warning_inplace(qimg, hi_thresh=253, lo_thresh=2):
    """Preview-only Highlight Clipping (red diagonal zebra) & Dead-Black Shadow Clipping (blue) overlay."""
    if qimg is None or qimg.isNull() or NATIVE_DSP.lib is None:
        return False
    if not hasattr(NATIVE_DSP.lib, "mr_apply_clipping_warning"):
        return False
    if qimg.format() != QtGui.QImage.Format_ARGB32:
        return False
    return bool(
        NATIVE_DSP.lib.mr_apply_clipping_warning(
            ctypes.c_void_p(int(qimg.bits())),
            qimg.width(),
            qimg.height(),
            qimg.bytesPerLine(),
            int(hi_thresh),
            int(lo_thresh),
        )
    )


def upscale_qimage_2x_hd(src_argb, detail_boost=0.55):
    """Native C 2x Ringing-Clamped Lanczos-3 + Edge-Guided Micro-Detail Reconstruction upscale."""
    if src_argb is None or src_argb.isNull():
        return QtGui.QImage()
    src = (
        src_argb
        if src_argb.format() == QtGui.QImage.Format_ARGB32
        else src_argb.convertToFormat(QtGui.QImage.Format_ARGB32)
    )
    sw, sh = src.width(), src.height()
    if NATIVE_DSP.lib is not None and hasattr(NATIVE_DSP.lib, "mr_upscale_2x_edge_hd") and sw > 1 and sh > 1:
        dst = QtGui.QImage(sw * 2, sh * 2, QtGui.QImage.Format_ARGB32)
        ok = NATIVE_DSP.lib.mr_upscale_2x_edge_hd(
            ctypes.c_void_p(int(src.bits())),
            ctypes.c_void_p(int(dst.bits())),
            sw, sh,
            src.bytesPerLine(),
            dst.bytesPerLine(),
            float(detail_boost),
        )
        if ok:
            return dst
    return src.scaled(sw * 2, sh * 2, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation).convertToFormat(
        QtGui.QImage.Format_ARGB32
    )


def render_framed_watermarked_qimage(
    qimg,
    max_edge=0,
    frame_style="none",
    frame_caption="",
    watermark_text="",
    watermark_pos="br",
    watermark_opacity=0.65,
):
    """Applies optional social long-edge resize, Leica/Polaroid white darkroom border, and artist watermark."""
    if qimg is None or qimg.isNull():
        return QtGui.QImage()
    out = qimg.convertToFormat(QtGui.QImage.Format_ARGB32)

    # 1. Optional long-edge resize for social sharing (e.g. 2048px / 3840px)
    if max_edge and max_edge > 64 and max(out.width(), out.height()) > max_edge:
        out = out.scaled(
            int(max_edge), int(max_edge),
            QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation,
        ).convertToFormat(QtGui.QImage.Format_ARGB32)

    # 2. Optional Artist Watermark inside photo frame (drawn before outer gallery border)
    wm = (watermark_text or "").strip()
    if wm:
        p = QtGui.QPainter(out)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
        f_sz = max(14, int(round(min(out.width(), out.height()) * 0.028)))
        font = QtGui.QFont("Microsoft YaHei UI", f_sz)
        font.setBold(True)
        p.setFont(font)
        fm = QtGui.QFontMetrics(font)
        tw = fm.horizontalAdvance(wm)
        th = fm.height()
        margin = max(18, int(round(min(out.width(), out.height()) * 0.032)))
        if watermark_pos == "bl":
            tx, ty = margin, out.height() - margin - th
        elif watermark_pos == "bc":
            tx, ty = (out.width() - tw) // 2, out.height() - margin - th
        else:
            tx, ty = out.width() - margin - tw, out.height() - margin - th
        op = max(0.08, min(1.0, float(watermark_opacity)))
        p.setPen(QtGui.QColor(0, 0, 0, int(round(145 * op))))
        p.drawText(tx + 2, ty + 2, tw + 8, th + 6, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, wm)
        p.setPen(QtGui.QColor(255, 255, 255, int(round(245 * op))))
        p.drawText(tx, ty, tw + 8, th + 6, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, wm)
        p.end()

    # 3. Optional Photography White Border (Polaroid / Leica Gallery Frame)
    if frame_style in ("polaroid", "leica"):
        iw, ih = out.width(), out.height()
        side = max(24, int(round(min(iw, ih) * (0.048 if frame_style == "polaroid" else 0.038))))
        bot = max(72, int(round(min(iw, ih) * (0.145 if frame_style == "polaroid" else 0.125))))
        fw, fh = iw + side * 2, ih + side + bot
        framed = QtGui.QImage(fw, fh, QtGui.QImage.Format_RGB32)
        framed.fill(QtGui.QColor("#FAFAFA"))
        p = QtGui.QPainter(framed)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
        # Subtle gallery inner hairline shadow
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 28), 2))
        p.drawRect(side - 1, side - 1, iw + 1, ih + 1)
        p.drawImage(side, side, out)

        cap = (frame_caption or "").strip() or "MR STUDIO  ·  DARKROOM EDITION"
        bot_rect = QtCore.QRect(side, side + ih, iw, bot)
        if frame_style == "polaroid":
            f_sz = max(13, int(round(bot * 0.22)))
            f = QtGui.QFont("Segoe UI", f_sz)
            f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 2.2)
            p.setFont(f)
            p.setPen(QtGui.QColor("#2B303A"))
            p.drawText(bot_rect, QtCore.Qt.AlignCenter, cap)
        else:
            # Leica Darkroom style: bold left title + iconic red dot + right metadata caption
            f_left = QtGui.QFont("Segoe UI", max(14, int(round(bot * 0.25))))
            f_left.setBold(True)
            p.setFont(f_left)
            p.setPen(QtGui.QColor("#171A21"))
            p.drawText(bot_rect.adjusted(6, 0, -6, 0), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, "MR STUDIO")

            # Subtle red camera dot badge on right
            dot_r = max(6, int(round(bot * 0.11)))
            f_right = QtGui.QFont("Consolas", max(11, int(round(bot * 0.18))))
            p.setFont(f_right)
            rw = QtGui.QFontMetrics(f_right).horizontalAdvance(cap)
            rx = bot_rect.right() - rw - 6
            cy = bot_rect.center().y()
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor("#E32636"))
            p.drawEllipse(QtCore.QPointF(rx - dot_r * 2.0, cy), dot_r, dot_r)
            p.setPen(QtGui.QColor("#5C6472"))
            p.drawText(
                QtCore.QRect(rx, bot_rect.top(), rw + 6, bot_rect.height()),
                QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                cap,
            )
        p.end()
        return framed
    return out


def export_qimage_with_options(
    qimg,
    out_path,
    quality=95,
    max_edge=0,
    upscale_2x=False,
    frame_style="none",
    frame_caption="",
    watermark_text="",
    watermark_pos="br",
    watermark_opacity=0.65,
):
    """Full export pipeline: optional 2x HD upscale -> long-edge resize -> watermark -> white frame -> save."""
    if qimg is None or qimg.isNull() or not out_path:
        return False
    img = upscale_qimage_2x_hd(qimg, detail_boost=0.55) if upscale_2x else qimg
    img = render_framed_watermarked_qimage(
        img,
        max_edge=max_edge,
        frame_style=frame_style,
        frame_caption=frame_caption,
        watermark_text=watermark_text,
        watermark_pos=watermark_pos,
        watermark_opacity=watermark_opacity,
    )
    ext = os.path.splitext(out_path)[1].lower()
    q_int = max(50, min(100, int(quality)))
    if ext in (".jpg", ".jpeg"):
        rgb = QtGui.QImage(img.size(), QtGui.QImage.Format_RGB32)
        rgb.fill(QtGui.QColor(255, 255, 255))
        p = QtGui.QPainter(rgb)
        p.drawImage(0, 0, img)
        p.end()
        return bool(rgb.save(out_path, "JPG", q_int))
    elif ext == ".webp":
        return bool(img.save(out_path, "WEBP", q_int))
    else:
        return bool(img.save(out_path, "PNG"))


def _run_single_mask_c(d_ptr, s_ptr, w, h, bpl, mask_obj, show_ov, fallback_brush_img=None):
    m_cfg = (ctypes.c_float * 16)()
    m_cfg[0] = float(mask_obj.mask_p0[0]) * w
    m_cfg[1] = float(mask_obj.mask_p0[1]) * h
    m_cfg[2] = float(mask_obj.mask_p1[0]) * w
    m_cfg[3] = float(mask_obj.mask_p1[1]) * h
    m_cfg[4] = mask_obj.mask_feather / 100.0
    m_cfg[5] = 1.0 if mask_obj.mask_invert else 0.0
    m_cfg[6] = mask_obj.mask_lum_min / 100.0
    m_cfg[7] = mask_obj.mask_lum_max / 100.0
    cr, cg, cb = mask_obj.mask_color_rgb
    m_cfg[8] = cr / 255.0
    m_cfg[9] = cg / 255.0
    m_cfg[10] = cb / 255.0
    m_cfg[11] = mask_obj.mask_color_tol / 100.0
    m_cfg[12] = 1.0 if show_ov else 0.0

    a_cfg = (ctypes.c_float * 8)()
    a_cfg[0] = float(mask_obj.mask_exp)
    a_cfg[1] = mask_obj.mask_cont / 100.0
    a_cfg[2] = mask_obj.mask_sat / 100.0
    a_cfg[3] = mask_obj.mask_temp / 100.0
    a_cfg[4] = float(mask_obj.mask_hue)
    a_cfg[5] = mask_obj.mask_clarity / 100.0
    a_cfg[6] = mask_obj.mask_sharpen / 100.0
    a_cfg[7] = mask_obj.mask_blur / 100.0

    if hasattr(NATIVE_DSP.lib, "mr_apply_local_mask_v3"):
        bm_src = getattr(mask_obj, "brush_mask_img", None)
        if bm_src is None or bm_src.isNull():
            bm_src = fallback_brush_img
        bm_keep = None
        bm_ptr = ctypes.c_void_p(0)
        bm_stride = 0
        if mask_obj.mask_type == 5 and bm_src is not None and not bm_src.isNull():
            bm_keep = bm_src
            if bm_keep.width() != w or bm_keep.height() != h:
                bm_keep = bm_keep.scaled(w, h, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
            if bm_keep.format() != QtGui.QImage.Format_Grayscale8:
                bm_keep = bm_keep.convertToFormat(QtGui.QImage.Format_Grayscale8)
            bm_ptr = ctypes.c_void_p(int(bm_keep.bits()))
            bm_stride = bm_keep.bytesPerLine()

        NATIVE_DSP.lib.mr_apply_local_mask_v3(
            ctypes.c_void_p(d_ptr),
            ctypes.c_void_p(s_ptr),
            bm_ptr,
            int(bm_stride),
            ctypes.c_void_p(d_ptr),
            w, h, bpl,
            int(mask_obj.mask_type),
            ctypes.byref(m_cfg),
            ctypes.byref(a_cfg),
        )
    elif mask_obj.mask_type in (1, 2, 3, 4) and hasattr(NATIVE_DSP.lib, "mr_apply_local_mask_v2"):
        NATIVE_DSP.lib.mr_apply_local_mask_v2(
            ctypes.c_void_p(d_ptr),
            ctypes.c_void_p(s_ptr),
            ctypes.c_void_p(d_ptr),
            w, h, bpl,
            int(mask_obj.mask_type),
            ctypes.byref(m_cfg),
            ctypes.byref(a_cfg),
        )


def apply_retouch_params_to_qimage(src_argb, params, allow_mask_overlay=False, brush_mask_img=None, show_clipping=False):
    """Thread-safe standalone native C retouch + geometry straighten/perspective + 3-way color grading + PS selective color + 3D .cube LUT + multi-layer local mask runner."""
    if src_argb is None or src_argb.isNull():
        return QtGui.QImage()
    src = (
        src_argb
        if src_argb.format() == QtGui.QImage.Format_ARGB32
        else src_argb.convertToFormat(QtGui.QImage.Format_ARGB32)
    )
    w, h = src.width(), src.height()
    bpl = src.bytesPerLine()

    # Stage 0: Non-Destructive Free-Angle Straighten & H/V Perspective Keystone Correction
    if NATIVE_DSP.lib is not None and params.has_geometry_adjust() and hasattr(
        NATIVE_DSP.lib, "mr_apply_straighten_and_perspective"
    ):
        geom_src = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32)
        NATIVE_DSP.lib.mr_apply_straighten_and_perspective(
            ctypes.c_void_p(int(src.bits())),
            ctypes.c_void_p(int(geom_src.bits())),
            w, h, bpl,
            float(params.straighten_deg),
            float(params.persp_h),
            float(params.persp_v),
            1 if params.geom_auto_crop else 0,
        )
        src = geom_src

    dst = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32)

    lut_768 = params.build_bgr_lut_768()
    hsl_1080 = params.build_hsl_lut_1080()
    p_16 = params.build_params_floats_16()

    if NATIVE_DSP.lib is not None:
        s_ptr = int(src.bits())
        d_ptr = int(dst.bits())
        NATIVE_DSP.lib.mr_process_photo_pipeline(
            ctypes.c_void_p(s_ptr),
            ctypes.c_void_p(d_ptr),
            w, h, bpl,
            ctypes.byref(lut_768),
            ctypes.byref(hsl_1080),
            ctypes.byref(p_16),
        )

        # Stage 1.5: Native C Portrait Skin Evening, Anti-Shine & Lens Chromatic Aberration Defringe
        if (
            (params.skin_even > 0 or params.anti_shine > 0 or params.ca_defringe > 0)
            and hasattr(NATIVE_DSP.lib, "mr_apply_portrait_and_defringe")
        ):
            NATIVE_DSP.lib.mr_apply_portrait_and_defringe(
                ctypes.c_void_p(d_ptr),
                ctypes.c_void_p(d_ptr),
                w, h, bpl,
                params.skin_even / 100.0,
                params.anti_shine / 100.0,
                params.ca_defringe / 100.0,
            )

        # Stage 1.6: Multi-Core Native C Dreamy Bloom (Pro-Mist / Anime Glow) & Film Red Halation
        if (
            (getattr(params, "bloom", 0) > 0 or getattr(params, "halation", 0) > 0)
            and hasattr(NATIVE_DSP.lib, "mr_apply_bloom_and_halation")
        ):
            NATIVE_DSP.lib.mr_apply_bloom_and_halation(
                ctypes.c_void_p(d_ptr),
                ctypes.c_void_p(d_ptr),
                w, h, bpl,
                getattr(params, "bloom", 0) / 100.0,
                getattr(params, "halation", 0) / 100.0,
            )

        # Stage 2: 3-Way Color Grading Wheels + Photoshop Selective Color CMYK + Trilinear .cube 3D LUT
        has_wheels = 1 if params.has_any_color_wheels() else 0
        has_sel = 1 if params.has_any_selective_color() else 0
        lut_entry = None
        if params.cube_lut_path and params.cube_lut_strength > 0:
            try:
                lut_entry = load_cube_lut_file(params.cube_lut_path)
            except Exception:
                lut_entry = None

        if (has_wheels or has_sel or lut_entry is not None) and hasattr(
            NATIVE_DSP.lib, "mr_apply_pro_color_grade_and_lut"
        ):
            w_16 = params.build_wheel_floats_16() if has_wheels else None
            sc_36 = params.build_selective_color_floats_36() if has_sel else None
            lut_ptr = ctypes.byref(lut_entry[2]) if lut_entry is not None else ctypes.c_void_p(0)
            lut_sz = int(lut_entry[1]) if lut_entry is not None else 0
            lut_str = (params.cube_lut_strength / 100.0) if lut_entry is not None else 0.0
            NATIVE_DSP.lib.mr_apply_pro_color_grade_and_lut(
                ctypes.c_void_p(d_ptr),
                ctypes.c_void_p(d_ptr),
                w, h, bpl,
                ctypes.byref(w_16) if w_16 is not None else ctypes.c_void_p(0),
                has_wheels,
                ctypes.byref(sc_36) if sc_36 is not None else ctypes.c_void_p(0),
                has_sel,
                lut_ptr,
                lut_sz,
                float(lut_str),
            )

        # Stage 3: Multi-Layer Non-Destructive Local Mask Stack (or Single Active Mask Fallback)
        if params.mask_layers:
            params.sync_active_layer_from_params(brush_mask_img=brush_mask_img)
            for idx, m_lyr in enumerate(params.mask_layers):
                if not m_lyr.enabled:
                    continue
                is_act = (idx == params.active_mask_idx)
                show_ov = bool(allow_mask_overlay and params.mask_show_overlay and is_act)
                if m_lyr.mask_type in (1, 2, 3, 4, 5) and (m_lyr.has_active_adjustments() or show_ov):
                    _run_single_mask_c(
                        d_ptr, s_ptr, w, h, bpl, m_lyr, show_ov,
                        fallback_brush_img=(brush_mask_img if is_act else None),
                    )
        else:
            show_ov = bool(allow_mask_overlay and params.mask_show_overlay)
            if params.mask_type in (1, 2, 3, 4, 5) and (params.has_active_local_mask() or show_ov):
                _run_single_mask_c(d_ptr, s_ptr, w, h, bpl, params, show_ov, fallback_brush_img=brush_mask_img)

        if show_clipping:
            apply_clipping_warning_inplace(dst)
        return dst
    return src.copy()


class MRRetouchSession(QtCore.QObject):
    """Non-destructive + Local Brush Photo Retouching Session with 30-step Undo/Redo.
    Starts completely clean and empty, waiting for the user's own photo or canvas import."""

    imageUpdated = QtCore.pyqtSignal()
    histogramUpdated = QtCore.pyqtSignal(dict)

    PREVIEW_MAX_EDGE = 1280

    def __init__(self):
        super().__init__()
        self.original_import = QtGui.QImage()
        self.base_image = QtGui.QImage()          # Full-res Format_ARGB32 (after pixel brushes / crop)
        self.pre_liquify_base = QtGui.QImage()    # Reference for Liquify Reconstruct brush
        self.stroke_origin_base = QtGui.QImage()  # Reference for Clone Stamp stroke
        self.preview_base = QtGui.QImage()        # <= 1280px proxy for instant slider drag
        self.developed_image = QtGui.QImage()     # Latest output QImage shown on canvas
        self.brush_mask_img = QtGui.QImage()      # Full-res Format_Grayscale8 hand-painted local mask
        self.show_clipping_warning = False        # Preview-only highlight/shadow clipping zebra

        self.params = RetouchParams()
        self.snapshots = {"A": None, "B": None, "C": None}
        self.histogram = {"r": [0] * 256, "g": [0] * 256, "b": [0] * 256, "lum": [0] * 256}

        self._undo_stack = deque(maxlen=30)
        self._redo_stack = deque(maxlen=30)
        self.modified = False
        self._mask_coalesce_timer = QtCore.QTimer(self)
        self._mask_coalesce_timer.setSingleShot(True)
        self._mask_coalesce_timer.setInterval(16)
        self._mask_coalesce_timer.timeout.connect(lambda: self.develop(fast_preview=True))

    def has_image(self):
        return not self.base_image.isNull()

    def clear_image(self):
        self.original_import = QtGui.QImage()
        self.base_image = QtGui.QImage()
        self.pre_liquify_base = QtGui.QImage()
        self.stroke_origin_base = QtGui.QImage()
        self.preview_base = QtGui.QImage()
        self.developed_image = QtGui.QImage()
        self.brush_mask_img = QtGui.QImage()
        self.show_clipping_warning = False
        self.snapshots = {"A": None, "B": None, "C": None}
        self.params.reset()
        self._undo_stack.clear()
        self._redo_stack.clear()
        self.modified = False
        self.histogram = {"r": [0] * 256, "g": [0] * 256, "b": [0] * 256, "lum": [0] * 256}
        self.histogramUpdated.emit(self.histogram)
        self.imageUpdated.emit()

    def _active_brush_mask_target(self):
        lyr = self.params.active_mask_layer()
        if lyr is not None:
            w, h = self.base_image.width(), self.base_image.height()
            if (
                lyr.brush_mask_img.isNull()
                or lyr.brush_mask_img.width() != w
                or lyr.brush_mask_img.height() != h
                or lyr.brush_mask_img.format() != QtGui.QImage.Format_Grayscale8
            ):
                lyr.brush_mask_img = QtGui.QImage(w, h, QtGui.QImage.Format_Grayscale8)
                lyr.brush_mask_img.fill(0)
            self.brush_mask_img = lyr.brush_mask_img
            return lyr
        return None

    def ensure_brush_mask(self):
        if self.base_image.isNull():
            self.brush_mask_img = QtGui.QImage()
            return
        if self._active_brush_mask_target() is not None:
            return
        w, h = self.base_image.width(), self.base_image.height()
        if (
            self.brush_mask_img.isNull()
            or self.brush_mask_img.width() != w
            or self.brush_mask_img.height() != h
            or self.brush_mask_img.format() != QtGui.QImage.Format_Grayscale8
        ):
            self.brush_mask_img = QtGui.QImage(w, h, QtGui.QImage.Format_Grayscale8)
            self.brush_mask_img.fill(0)

    def clear_brush_mask(self):
        if self.base_image.isNull():
            return
        self.push_undo(include_pixels=False, include_mask=True)
        fresh = QtGui.QImage(
            self.base_image.width(), self.base_image.height(), QtGui.QImage.Format_Grayscale8
        )
        fresh.fill(0)
        self.brush_mask_img = fresh
        lyr = self.params.active_mask_layer()
        if lyr is not None:
            lyr.brush_mask_img = fresh
        self.develop(fast_preview=False)

    def paint_brush_mask_segment(self, p0, p1, radius, erase=False, feather=0.65, coalesce_preview=False):
        """60 FPS Dirty-ROI Hand-Painted Brush Mask Stamper.
        Converts & updates ONLY the tight stroke segment bounding box instead of the full 4K photo,
        and optionally coalesces live preview develops to 16ms (~60Hz) during rapid mouse movement."""
        if self.base_image.isNull():
            return
        self.ensure_brush_mask()
        w_img, h_img = self.brush_mask_img.width(), self.brush_mask_img.height()
        if w_img <= 0 or h_img <= 0:
            return

        r = max(4.0, float(radius))
        pad = int(math.ceil(r + 3.0))
        rx0 = max(0, int(math.floor(min(p0.x(), p1.x()))) - pad)
        ry0 = max(0, int(math.floor(min(p0.y(), p1.y()))) - pad)
        rx1 = min(w_img, int(math.ceil(max(p0.x(), p1.x()))) + pad)
        ry1 = min(h_img, int(math.ceil(max(p0.y(), p1.y()))) + pad)
        rw = rx1 - rx0
        rh = ry1 - ry0
        if rw <= 0 or rh <= 0:
            return

        roi_rect = QtCore.QRect(rx0, ry0, rw, rh)
        roi_argb = self.brush_mask_img.copy(roi_rect).convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)

        dx = float(p1.x() - p0.x())
        dy = float(p1.y() - p0.y())
        dist = math.hypot(dx, dy)
        step = max(2.0, r * 0.25)
        steps = max(1, int(math.ceil(dist / step)))

        painter = QtGui.QPainter(roi_argb)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setPen(QtCore.Qt.NoPen)
        inner_stop = max(0.05, min(0.92, 1.0 - float(feather) * 0.78))
        c_val = 0 if erase else 255
        c_core = QtGui.QColor(c_val, c_val, c_val, 230 if erase else 215)
        c_edge = QtGui.QColor(c_val, c_val, c_val, 0)

        for i in range(steps + 1):
            t = i / float(steps)
            cx = float(p0.x()) + dx * t - rx0
            cy = float(p0.y()) + dy * t - ry0
            grad = QtGui.QRadialGradient(QtCore.QPointF(cx, cy), r)
            grad.setColorAt(0.0, c_core)
            grad.setColorAt(inner_stop, c_core)
            grad.setColorAt(1.0, c_edge)
            painter.setBrush(QtGui.QBrush(grad))
            painter.drawEllipse(QtCore.QPointF(cx, cy), r, r)
        painter.end()

        roi_gray = roi_argb.convertToFormat(QtGui.QImage.Format_Grayscale8)
        # Blit dirty Grayscale8 ROI rows directly into brush_mask_img (detaches COW cleanly via .bits())
        dst_bpl = self.brush_mask_img.bytesPerLine()
        src_bpl = roi_gray.bytesPerLine()
        dst_base = int(self.brush_mask_img.bits())
        src_base = int(roi_gray.bits())
        for row_i in range(rh):
            ctypes.memmove(
                ctypes.c_void_p(dst_base + (ry0 + row_i) * dst_bpl + rx0),
                ctypes.c_void_p(src_base + row_i * src_bpl),
                rw,
            )

        lyr = self.params.active_mask_layer()
        if lyr is not None:
            lyr.brush_mask_img = self.brush_mask_img
        self.modified = True

        if coalesce_preview:
            if not self._mask_coalesce_timer.isActive():
                self._mask_coalesce_timer.start()
        else:
            if self._mask_coalesce_timer.isActive():
                self._mask_coalesce_timer.stop()
            self.develop(fast_preview=True)

    def apply_object_removal(self, mask_qimg, iterations=16):
        """Native C multi-scale onion-peel + harmonic inpainting to seamlessly remove wires/objects."""
        if (
            self.base_image.isNull()
            or mask_qimg is None
            or mask_qimg.isNull()
            or NATIVE_DSP.lib is None
            or not hasattr(NATIVE_DSP.lib, "mr_inpaint_object_removal")
        ):
            return False
        self.push_undo(include_pixels=True)
        w, h = self.base_image.width(), self.base_image.height()
        m_img = mask_qimg
        if m_img.width() != w or m_img.height() != h:
            m_img = m_img.scaled(w, h, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
        if m_img.format() != QtGui.QImage.Format_Grayscale8:
            m_img = m_img.convertToFormat(QtGui.QImage.Format_Grayscale8)

        out = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32)
        ok = NATIVE_DSP.lib.mr_inpaint_object_removal(
            ctypes.c_void_p(int(self.base_image.bits())),
            ctypes.c_void_p(int(m_img.bits())),
            m_img.bytesPerLine(),
            ctypes.c_void_p(int(out.bits())),
            w, h, self.base_image.bytesPerLine(),
            int(iterations),
        )
        if not ok:
            return False
        self.base_image = out
        self.pre_liquify_base = out.copy()
        self._rebuild_preview_proxy()
        self.develop(fast_preview=False)

        return True

    # ---------------- A / B / C Look Snapshots & One-Click Auto Light/WB Balance ----------------

    def save_snapshot(self, slot):
        if slot not in self.snapshots or self.base_image.isNull():
            return False
        msk = self.brush_mask_img.copy() if not self.brush_mask_img.isNull() else None
        self.snapshots[slot] = (self.params.clone(), msk)
        return True

    def has_snapshot(self, slot):
        return self.snapshots.get(slot) is not None

    def load_snapshot(self, slot):
        snap = self.snapshots.get(slot)
        if snap is None or self.base_image.isNull():
            return False
        self.push_undo(include_pixels=False, include_mask=True)
        p_snap, m_snap = snap
        self.params = p_snap.clone()
        if m_snap is not None and m_snap.size() == self.base_image.size():
            self.brush_mask_img = m_snap.copy()
        self.develop(fast_preview=False)
        return True

    def auto_balance_light_and_wb(self):
        """Histogram-driven one-click darkroom auto exposure, shadow/highlight recovery & gentle WB."""
        if self.base_image.isNull() or NATIVE_DSP.lib is None:
            return False
        src = self.preview_base if not self.preview_base.isNull() else self.base_image
        hist_arr = (ctypes.c_int32 * 1024)()
        NATIVE_DSP.lib.mr_compute_histogram(
            ctypes.c_void_p(int(src.bits())),
            src.width(), src.height(), src.bytesPerLine(),
            ctypes.byref(hist_arr),
        )
        hb = list(hist_arr[0:256])
        hg = list(hist_arr[256:512])
        hr = list(hist_arr[512:768])
        hl = list(hist_arr[768:1024])

        total = max(1, sum(hl))

        def _pct(arr, q):
            target = total * q
            acc = 0
            for idx, cnt in enumerate(arr):
                acc += cnt
                if acc >= target:
                    return idx
            return 255

        def _mean(arr):
            return sum(idx * cnt for idx, cnt in enumerate(arr)) / float(total)

        p02 = _pct(hl, 0.02)
        p50 = _pct(hl, 0.50)
        p98 = _pct(hl, 0.98)
        dark_ratio = sum(hl[:52]) / float(total)
        bright_ratio = sum(hl[220:]) / float(total)

        r_m = _mean(hr)
        g_m = _mean(hg)
        b_m = _mean(hb)

        self.push_undo(include_pixels=False)
        p = self.params
        # Gentle exposure target around mid-gray 122 so moody/bright photos stay natural
        exp_ev = ((122.0 - p50) / 118.0) * 0.92
        p.exposure = round(max(-0.85, min(1.15, exp_ev)), 2)

        # Recover crushed shadows & protect bright highlights
        if dark_ratio > 0.20 or p50 < 105:
            p.shadows = int(max(12, min(52, round((dark_ratio * 95.0) + max(0, 105 - p50) * 0.35))))
        else:
            p.shadows = 8

        if bright_ratio > 0.06 or p98 > 240:
            p.highlights = -int(max(14, min(48, round(bright_ratio * 140.0 + max(0, p98 - 235) * 1.1))))
        else:
            p.highlights = -8

        p.whites = int(max(-10, min(28, round((240 - p98) * 0.55))))
        p.blacks = -int(max(0, min(28, round(max(0, p02 - 12) * 0.65))))

        spread = p98 - p02
        p.contrast = int(max(6, min(20, round(10 + max(0, 200 - spread) * 0.10))))
        p.vibrance = 14
        p.clarity = 10

        # Subtle 30% gray-world WB nudge (preserves natural golden hour / autumn warmth)
        wb_temp = ((b_m - r_m) / 255.0) * 42.0
        wb_tint = ((g_m - 0.5 * (r_m + b_m)) / 255.0) * 34.0
        p.temp = int(max(-20, min(20, round(wb_temp))))
        p.tint = int(max(-16, min(16, round(wb_tint))))

        self.develop(fast_preview=False)
        return True

    def load_qimage(self, qimg, reset_history=True):
        if qimg is None or qimg.isNull():
            return False
        argb = qimg.convertToFormat(QtGui.QImage.Format_ARGB32)
        if not reset_history and not self.base_image.isNull():
            self.push_undo(include_pixels=True)
        else:
            self._undo_stack.clear()
            self._redo_stack.clear()
            self.snapshots = {"A": None, "B": None, "C": None}

        self.original_import = argb.copy()
        self.base_image = argb.copy()
        self.pre_liquify_base = argb.copy()
        self.brush_mask_img = QtGui.QImage(argb.width(), argb.height(), QtGui.QImage.Format_Grayscale8)
        self.brush_mask_img.fill(0)
        self.params.reset()
        self._rebuild_preview_proxy()
        self.develop(fast_preview=False)

        return True

    def reset_to_original_import(self):
        if self.original_import.isNull():
            return
        self.push_undo(include_pixels=True)
        self.base_image = self.original_import.copy()
        self.pre_liquify_base = self.original_import.copy()
        self.brush_mask_img = QtGui.QImage(
            self.base_image.width(), self.base_image.height(), QtGui.QImage.Format_Grayscale8
        )
        self.brush_mask_img.fill(0)
        self.params.reset()
        self._rebuild_preview_proxy()
        self.develop(fast_preview=False)


    def reset_parametric_only(self):
        if self.base_image.isNull():
            self.params.reset()
            return
        self.push_undo(include_pixels=False)
        self.params.reset()
        self.develop(fast_preview=False)

    def _rebuild_preview_proxy(self):
        if self.base_image.isNull():
            self.preview_base = QtGui.QImage()
            return
        w, h = self.base_image.width(), self.base_image.height()
        if max(w, h) > self.PREVIEW_MAX_EDGE:
            self.preview_base = self.base_image.scaled(
                self.PREVIEW_MAX_EDGE, self.PREVIEW_MAX_EDGE,
                QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation,
            ).convertToFormat(QtGui.QImage.Format_ARGB32)
        else:
            self.preview_base = self.base_image

    # ---------------- 30-Step Undo / Redo ----------------

    def push_undo(self, include_pixels=False, include_mask=False):
        pix = self.base_image.copy() if include_pixels else None
        liq = self.pre_liquify_base.copy() if include_pixels else None
        msk = (
            self.brush_mask_img.copy()
            if (include_pixels or include_mask) and not self.brush_mask_img.isNull()
            else None
        )
        self._undo_stack.append((self.params.clone(), pix, liq, msk))
        self._redo_stack.clear()

    def undo(self):
        if not self._undo_stack:
            return False
        params_snap, pix_snap, liq_snap, msk_snap = self._undo_stack.pop()
        cur_pix = self.base_image.copy() if pix_snap is not None else None
        cur_liq = self.pre_liquify_base.copy() if pix_snap is not None else None
        cur_msk = self.brush_mask_img.copy() if (msk_snap is not None and not self.brush_mask_img.isNull()) else None
        self._redo_stack.append((self.params.clone(), cur_pix, cur_liq, cur_msk))

        self.params = params_snap
        if pix_snap is not None:
            self.base_image = pix_snap
            self.pre_liquify_base = liq_snap if liq_snap is not None else pix_snap.copy()
            self._rebuild_preview_proxy()
        if msk_snap is not None:
            self.brush_mask_img = msk_snap
        self.develop(fast_preview=False)
        return True

    def redo(self):
        if not self._redo_stack:
            return False
        params_snap, pix_snap, liq_snap, msk_snap = self._redo_stack.pop()
        cur_pix = self.base_image.copy() if pix_snap is not None else None
        cur_liq = self.pre_liquify_base.copy() if pix_snap is not None else None
        cur_msk = self.brush_mask_img.copy() if (msk_snap is not None and not self.brush_mask_img.isNull()) else None
        self._undo_stack.append((self.params.clone(), cur_pix, cur_liq, cur_msk))

        self.params = params_snap
        if pix_snap is not None:
            self.base_image = pix_snap
            self.pre_liquify_base = liq_snap if liq_snap is not None else pix_snap.copy()
            self._rebuild_preview_proxy()
        if msk_snap is not None:
            self.brush_mask_img = msk_snap
        self.develop(fast_preview=False)
        return True

    # ---------------- Native C (-O3 SIMD) Photo Development & Histogram ----------------

    def _run_pipeline_on_qimage(self, src_argb, allow_mask_overlay=False):
        return apply_retouch_params_to_qimage(
            src_argb,
            self.params,
            allow_mask_overlay=allow_mask_overlay,
            brush_mask_img=self.brush_mask_img,
            show_clipping=False,
        )

    def apply_smart_cutout(self, tolerance=38, sticker_stroke_px=0, bg_color=None):
        """Border-seeded native C smart subject cutout + optional white sticker outline + transparent or studio backdrop."""
        if self.base_image.isNull() or NATIVE_DSP.lib is None or not hasattr(NATIVE_DSP.lib, "mr_smart_subject_cutout"):
            return False
        self.push_undo(include_pixels=True)
        w, h = self.base_image.width(), self.base_image.height()
        bpl = self.base_image.bytesPerLine()
        out = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32)
        if bg_color is None:
            bg_b, bg_g, bg_r, bg_a = 0, 0, 0, 0
        else:
            qc = QtGui.QColor(bg_color)
            bg_b, bg_g, bg_r, bg_a = qc.blue(), qc.green(), qc.red(), qc.alpha()

        NATIVE_DSP.lib.mr_smart_subject_cutout(
            ctypes.c_void_p(int(self.base_image.bits())),
            ctypes.c_void_p(int(out.bits())),
            w, h, bpl,
            int(tolerance),
            int(sticker_stroke_px),
            bg_b, bg_g, bg_r, bg_a,
        )
        self.base_image = out
        self.pre_liquify_base = out.copy()
        self._rebuild_preview_proxy()
        self.develop(fast_preview=False)

        return True

    def develop(self, fast_preview=False):
        if self.base_image.isNull():
            return
        src = self.preview_base if (fast_preview and not self.preview_base.isNull()) else self.base_image
        out = self._run_pipeline_on_qimage(src, allow_mask_overlay=True)
        # Compute accurate live RGB histogram BEFORE preview-only clipping warning overlay
        self._compute_histogram(out)
        if self.show_clipping_warning:
            apply_clipping_warning_inplace(out)
        if fast_preview and (out.width() != self.base_image.width() or out.height() != self.base_image.height()):
            self.developed_image = out.scaled(
                self.base_image.width(), self.base_image.height(),
                QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation,
            ).convertToFormat(QtGui.QImage.Format_ARGB32)
        else:
            self.developed_image = out

        self.imageUpdated.emit()

    def develop_full_for_export(self, upscale_2x=False):
        out = self._run_pipeline_on_qimage(self.base_image, allow_mask_overlay=False)
        if upscale_2x and not out.isNull():
            return upscale_qimage_2x_hd(out, detail_boost=0.55)
        return out

    def _compute_histogram(self, qimg):
        if qimg is None or qimg.isNull() or NATIVE_DSP.lib is None:
            return
        hist_arr = (ctypes.c_int32 * 1024)()
        NATIVE_DSP.lib.mr_compute_histogram(
            ctypes.c_void_p(int(qimg.bits())),
            qimg.width(), qimg.height(), qimg.bytesPerLine(),
            ctypes.byref(hist_arr),
        )
        self.histogram = {
            "b": list(hist_arr[0:256]),
            "g": list(hist_arr[256:512]),
            "r": list(hist_arr[512:768]),
            "lum": list(hist_arr[768:1024]),
        }
        self.histogramUpdated.emit(self.histogram)

    # ---------------- Local Retouching Brushes (Liquify / Heal / Clone / Dodge / Burn / Blur) ----------------

    def begin_brush_stroke(self, tool_id):
        if self.base_image.isNull():
            return
        self.push_undo(include_pixels=True)
        self.stroke_origin_base = self.base_image.copy()
        if not tool_id.startswith("liq_") and tool_id != "liq_restore":
            # Keep pre-liquify reference updated when non-liquify edits happen
            pass

    def finish_brush_stroke(self, tool_id):
        if not tool_id.startswith("liq_"):
            self.pre_liquify_base = self.base_image.copy()
        self._rebuild_preview_proxy()
        self.develop(fast_preview=False)


    def apply_brush_segment(self, tool_id, p0, p1, radius, strength=0.75, clone_offset=(0.0, 0.0)):
        if self.base_image.isNull() or NATIVE_DSP.lib is None:
            return
        mode = BRUSH_MODE_MAP.get(tool_id, 0)
        if mode == 0:
            return

        w, h = self.base_image.width(), self.base_image.height()
        bpl = self.base_image.bytesPerLine()
        base_ptr = ctypes.c_void_p(int(self.base_image.bits()))

        if mode == 4 and not self.pre_liquify_base.isNull():
            ref_ptr = ctypes.c_void_p(int(self.pre_liquify_base.bits()))
        elif mode == 6 and not self.stroke_origin_base.isNull():
            ref_ptr = ctypes.c_void_p(int(self.stroke_origin_base.bits()))
        else:
            ref_ptr = base_ptr

        dx = p1.x() - p0.x()
        dy = p1.y() - p0.y()
        dist = math.hypot(dx, dy)
        step_px = max(2.0, radius * (0.28 if mode in (1, 6, 7, 8, 9) else 0.42))
        steps = max(1, int(math.ceil(dist / step_px)))

        prev_x, prev_y = float(p0.x()), float(p0.y())
        for i in range(1, steps + 1):
            t = i / steps
            cx = float(p0.x()) + dx * t
            cy = float(p0.y()) + dy * t
            NATIVE_DSP.lib.mr_apply_local_brush(
                base_ptr, ref_ptr, w, h, bpl, mode,
                prev_x, prev_y, cx, cy,
                float(radius), float(strength),
                float(clone_offset[0]), float(clone_offset[1]),
            )
            prev_x, prev_y = cx, cy

        self._rebuild_preview_proxy()
        self.develop(fast_preview=True)

    # ---------------- Crop, Rotate & Flip ----------------

    def crop_image(self, rect_qrect):
        if self.base_image.isNull():
            return False
        r = rect_qrect.intersected(QtCore.QRect(0, 0, self.base_image.width(), self.base_image.height()))
        if r.width() < 16 or r.height() < 16:
            return False
        self.push_undo(include_pixels=True)
        self.base_image = self.base_image.copy(r).convertToFormat(QtGui.QImage.Format_ARGB32)
        self.pre_liquify_base = self.base_image.copy()
        if not self.brush_mask_img.isNull():
            self.brush_mask_img = self.brush_mask_img.copy(r).convertToFormat(QtGui.QImage.Format_Grayscale8)
        self._rebuild_preview_proxy()
        self.develop(fast_preview=False)

        return True

    def rotate_90(self, clockwise=True):
        if self.base_image.isNull():
            return
        self.push_undo(include_pixels=True)
        tx = QtGui.QTransform()
        tx.rotate(90.0 if clockwise else -90.0)
        self.base_image = self.base_image.transformed(tx, QtCore.Qt.SmoothTransformation).convertToFormat(
            QtGui.QImage.Format_ARGB32
        )
        self.pre_liquify_base = self.base_image.copy()
        if not self.brush_mask_img.isNull():
            self.brush_mask_img = self.brush_mask_img.transformed(
                tx, QtCore.Qt.SmoothTransformation
            ).convertToFormat(QtGui.QImage.Format_Grayscale8)
        self._rebuild_preview_proxy()
        self.develop(fast_preview=False)


    def flip(self, horizontal=True):
        if self.base_image.isNull():
            return
        self.push_undo(include_pixels=True)
        self.base_image = self.base_image.mirrored(horizontal, not horizontal).convertToFormat(
            QtGui.QImage.Format_ARGB32
        )
        self.pre_liquify_base = self.base_image.copy()
        if not self.brush_mask_img.isNull():
            self.brush_mask_img = self.brush_mask_img.mirrored(horizontal, not horizontal).convertToFormat(
                QtGui.QImage.Format_Grayscale8
            )
        self._rebuild_preview_proxy()
        self.develop(fast_preview=False)




# ==============================================================================
# Camera RAW (.DNG / .CR2 / .NEF / .ARW / .ORF / .RAF / .RW2) Zero-Dep Decoder
# Supports: (1) Native C 16-bit Bayer CFA TIFF/DNG demosaic (mr_demosaic_bayer16)
#           (2) Embedded full-res JPEG preview extraction from camera RAW containers
# ==============================================================================

CAMERA_RAW_EXTS = {".dng", ".cr2", ".nef", ".arw", ".orf", ".raf", ".rw2", ".pef", ".srw"}


def _read_tiff_ifd_tags(data, offset, endian):
    tags = {}
    n_bytes = len(data)
    if offset <= 0 or offset + 2 > n_bytes:
        return tags, 0
    cnt = struct.unpack_from(endian + "H", data, offset)[0]
    pos = offset + 2
    type_sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
    for _ in range(min(cnt, 256)):
        if pos + 12 > n_bytes:
            break
        tag, typ, num = struct.unpack_from(endian + "HHI", data, pos)
        val_off = pos + 8
        tsz = type_sizes.get(typ, 1)
        tot = tsz * num
        if tot <= 4:
            vpos = val_off
        else:
            vpos = struct.unpack_from(endian + "I", data, val_off)[0]
        if vpos + tot <= n_bytes:
            if typ == 3:
                vals = struct.unpack_from(f"{endian}{num}H", data, vpos)
            elif typ == 4:
                vals = struct.unpack_from(f"{endian}{num}I", data, vpos)
            elif typ in (1, 7):
                vals = data[vpos : vpos + num]
            elif typ == 5:
                vals = []
                for k in range(min(num, 16)):
                    a, b = struct.unpack_from(endian + "II", data, vpos + k * 8)
                    vals.append(a / float(b) if b else 0.0)
                vals = tuple(vals)
            else:
                vals = data[vpos : vpos + min(tot, 64)]
            tags[tag] = vals
        pos += 12
    next_ifd = struct.unpack_from(endian + "I", data, pos)[0] if pos + 4 <= n_bytes else 0
    return tags, next_ifd


def _try_decode_bayer16_dng(data):
    """Decodes an uncompressed 16-bit Bayer CFA TIFF/DNG using Native C mr_demosaic_bayer16."""
    if len(data) < 16 or NATIVE_DSP.lib is None or not hasattr(NATIVE_DSP.lib, "mr_demosaic_bayer16"):
        return QtGui.QImage()
    if data[:2] == b"II":
        endian = "<"
    elif data[:2] == b"MM":
        endian = ">"
    else:
        return QtGui.QImage()
    magic = struct.unpack_from(endian + "H", data, 2)[0]
    if magic != 42:
        return QtGui.QImage()

    ifd_queue = [struct.unpack_from(endian + "I", data, 4)[0]]
    visited = set()
    wb = (1.0, 1.0, 1.0)
    best_cfa = None

    while ifd_queue:
        off = ifd_queue.pop(0)
        if off <= 0 or off in visited:
            continue
        visited.add(off)
        tags, nxt = _read_tiff_ifd_tags(data, off, endian)
        if nxt > 0:
            ifd_queue.append(nxt)
        for sub_o in tags.get(330, ()):
            if isinstance(sub_o, int) and sub_o > 0:
                ifd_queue.append(sub_o)
        asn = tags.get(50728)
        if isinstance(asn, tuple) and len(asn) >= 3 and all(v > 1e-4 for v in asn[:3]):
            r_g = asn[1] / asn[0]
            b_g = asn[1] / asn[2]
            wb = (max(0.5, min(4.0, r_g)), 1.0, max(0.5, min(4.0, b_g)))

        photometric = (tags.get(262) or (0,))[0]
        comp = (tags.get(259) or (1,))[0]
        bps = (tags.get(258) or (0,))[0]
        w = (tags.get(256) or (0,))[0]
        h = (tags.get(257) or (0,))[0]
        if photometric == 32803 and comp == 1 and bps == 16 and w >= 8 and h >= 8:
            if best_cfa is None or (w * h > best_cfa[0] * best_cfa[1]):
                best_cfa = (w, h, tags)

    if best_cfa is None:
        return QtGui.QImage()
    w, h, tags = best_cfa
    offsets = tags.get(273) or ()
    counts = tags.get(279) or ()
    if not offsets:
        return QtGui.QImage()
    raw_chunks = bytearray()
    for i, so in enumerate(offsets):
        sc = counts[i] if i < len(counts) else (w * h * 2)
        raw_chunks.extend(data[so : so + sc])
    if len(raw_chunks) < w * h * 2:
        return QtGui.QImage()

    if endian == ">":
        vals = struct.unpack(f">{w * h}H", raw_chunks[: w * h * 2])
        raw_arr = (ctypes.c_uint16 * (w * h))(*vals)
    else:
        raw_arr = (ctypes.c_uint16 * (w * h)).from_buffer_copy(raw_chunks[: w * h * 2])

    pat_b = tags.get(33422)
    bayer_pat = 0
    if isinstance(pat_b, (bytes, bytearray)) and len(pat_b) >= 4:
        p4 = tuple(pat_b[:4])
        bayer_pat = {(0, 1, 1, 2): 0, (2, 1, 1, 0): 1, (1, 0, 2, 1): 2, (1, 2, 0, 1): 3}.get(p4, 0)

    bl_t = tags.get(50714)
    black_lvl = float(bl_t[0]) if isinstance(bl_t, tuple) and bl_t else 0.0
    wl_t = tags.get(50717)
    white_lvl = float(wl_t[0]) if isinstance(wl_t, tuple) and wl_t else 65535.0

    dst = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32)
    NATIVE_DSP.lib.mr_demosaic_bayer16(
        ctypes.byref(raw_arr),
        ctypes.c_void_p(int(dst.bits())),
        w, h, dst.bytesPerLine(),
        int(bayer_pat), black_lvl, white_lvl,
        float(wb[0]), float(wb[1]), float(wb[2]),
    )
    return dst


def _extract_largest_embedded_jpeg(data):
    """Extracts the highest-resolution embedded JPEG preview from CR2/NEF/ARW/DNG RAW containers."""
    best_qimg = QtGui.QImage()
    best_area = 0
    pos = 0
    n = len(data)
    scanned = 0
    while pos < n - 4 and scanned < 14:
        soi = data.find(b"\xff\xd8\xff", pos)
        if soi < 0:
            break
        eoi = data.find(b"\xff\xd9", soi + 4)
        if eoi < 0:
            break
        cand = data[soi : eoi + 2]
        if len(cand) > 8192:
            q = QtGui.QImage.fromData(cand, "JPG")
            if not q.isNull() and (q.width() * q.height() > best_area):
                best_area = q.width() * q.height()
                best_qimg = q
            scanned += 1
        pos = eoi + 2
    return best_qimg


def load_photo_or_raw_qimage(path):
    """Loads standard photos OR Camera RAW files (.DNG/.CR2/.NEF/.ARW/.ORF/.RAF/.RW2).
    Returns (QImage, is_raw_bool)."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in CAMERA_RAW_EXTS:
        return QtGui.QImage(path), False

    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return QtGui.QImage(), True

    q = _try_decode_bayer16_dng(data)
    if not q.isNull():
        return q, True

    q = _extract_largest_embedded_jpeg(data)
    if not q.isNull():
        return q, True

    q = QtGui.QImage(path)
    return q, True


def write_bayer16_dng_sample(out_path, width=256, height=192):
    """Writes a standards-compliant 16-bit RGGB Bayer CFA .DNG file (for camera RAW pipeline verification)."""
    w, h = (int(width) // 2) * 2, (int(height) // 2) * 2
    raw = bytearray(w * h * 2)
    for y in range(h):
        for x in range(w):
            rf = 0.25 + 0.60 * (x / max(1.0, w - 1.0))
            gf = 0.22 + 0.55 * (1.0 - y / max(1.0, h - 1.0))
            bf = 0.30 + 0.45 * (y / max(1.0, h - 1.0))
            if (x - w * 0.5) ** 2 + (y - h * 0.5) ** 2 < (min(w, h) * 0.22) ** 2:
                rf, gf, bf = 0.92, 0.32, 0.24
            py, px = y & 1, x & 1
            val = rf if (py == 0 and px == 0) else (bf if (py == 1 and px == 1) else gf)
            u16 = max(256, min(65000, int(round(val * 60000.0 + 256.0))))
            struct.pack_into("<H", raw, (y * w + x) * 2, u16)

    ifd_off = 8
    n_entries = 11
    strip_off = ifd_off + 2 + n_entries * 12 + 4
    entries = [
        (256, 4, 1, w),
        (257, 4, 1, h),
        (258, 3, 1, 16),
        (259, 3, 1, 1),
        (262, 3, 1, 32803),
        (273, 4, 1, strip_off),
        (277, 3, 1, 1),
        (278, 4, 1, h),
        (279, 4, 1, len(raw)),
        (33422, 1, 4, 0x02010100),
        (50717, 4, 1, 65000),
    ]
    hdr = bytearray()
    hdr.extend(b"II")
    hdr.extend(struct.pack("<HI", 42, ifd_off))
    hdr.extend(struct.pack("<H", len(entries)))
    for tag, typ, cnt, val in entries:
        hdr.extend(struct.pack("<HHII", tag, typ, cnt, val))
    hdr.extend(struct.pack("<I", 0))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(hdr)
        f.write(raw)
    return os.path.exists(out_path)
