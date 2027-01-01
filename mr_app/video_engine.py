import ctypes
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import uuid
from PyQt5 import QtCore, QtGui
from .retouch_engine import HSL_BANDS, NATIVE_DSP, RetouchParams, apply_retouch_params_to_qimage
from .async_workers import GLOBAL_FRAME_CACHE


_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FFMPEG_CANDIDATES = [
    os.path.join(_APP_ROOT, "runtime", "bin", "ffmpeg.exe"),
    "ffmpeg",
]
FFPROBE_CANDIDATES = [
    os.path.join(_APP_ROOT, "runtime", "bin", "ffprobe.exe"),
    "ffprobe",
]


def _find_bin(candidates):
    for c in candidates:
        if os.path.isabs(c) and os.path.exists(c):
            return c
        found = shutil.which(c)
        if found:
            return found
    return candidates[0]


FFMPEG_BIN = _find_bin(FFMPEG_CANDIDATES)
FFPROBE_BIN = _find_bin(FFPROBE_CANDIDATES)
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


TRANSITION_PRESETS = [
    ("none", "无转场 (硬切)", "Hard Cut"),
    ("fade", "柔和叠化", "Cross Dissolve"),
    ("fadewhite", "高燃闪白", "Flash White"),
    ("fadeblack", "电影闪黑", "Dip to Black"),
    ("slideleft", "向左推镜", "Slide Left"),
    ("slideright", "向右推镜", "Slide Right"),
    ("circleopen", "圆形聚焦展开", "Circle Open"),
    ("pixelize", "像素马赛克", "Pixelize"),
]

MOTION_PRESETS = [
    ("none", "静止无运镜", "Static"),
    ("zoom_in", "缓慢推近特写 (Zoom In)", "Slow Zoom In"),
    ("zoom_out", "缓慢拉远全景 (Zoom Out)", "Slow Zoom Out"),
    ("pan_lr", "从左向右横摇 (Pan L→R)", "Pan Left → Right"),
    ("pan_tb", "从上向下扫镜 (条漫推镜)", "Pan Top → Bottom"),
]

FILTER_PRESETS = [
    ("none",        "原片直出",     "Original"),
    ("porcelain",   "清透冷白皮",   "Porcelain Skin"),
    ("anime_vivid", "清透动漫蓝",   "Anime Vivid"),
    ("fuji_chrome", "富士青橙胶片", "Fuji Classic"),
    ("teal_orange", "电影青橙色",   "Teal / Orange"),
    ("airy_jp",     "日系空气感",   "Airy Japanese"),
    ("warm_film",   "复古暖阳胶片", "Warm Vintage"),
    ("manga_bw",    "高反差黑白",   "Manga B/W"),
    ("cyber_rgb",   "赛博霓虹色差", "Cyber RGB"),
]

PIP_POSITIONS = [
    ("br", "右下角画中画", "Bottom-Right PiP"),
    ("tr", "右上角画中画", "Top-Right PiP"),
    ("tl", "左上角画中画", "Top-Left PiP"),
    ("center", "居中贴纸/立绘", "Center Overlay"),
]

PIP_KEYFRAME_ANIMS = [
    ("none", "vid_anim_none"),
    ("slide_in", "vid_anim_slide"),
    ("zoom_pop", "vid_anim_pop"),
    ("talk_bounce", "vid_anim_talk"),
    ("shake_hit", "vid_anim_shake"),
    ("float_idle", "vid_anim_float"),
    ("custom", "vid_anim_custom"),
]

# Styled Subtitle Templates: id -> (i18n_key, text_color, stroke_color, stroke_px, shadow_bool, box_bool)
SUB_STYLE_PRESETS = [
    ("classic", "vid_sub_st_classic", "#FFFFFF", "#0B0E14", 3, True, True),
    ("anime",   "vid_sub_st_anime",   "#FFE45E", "#1A1208", 4, True, False),
    ("neon",    "vid_sub_st_neon",    "#7BF6FF", "#0A3656", 4, True, False),
    ("cinema",  "vid_sub_st_cinema",  "#F7DFB0", "#14110C", 2, True, True),
    ("impact",  "vid_sub_st_impact",  "#FFFFFF", "#B8142C", 5, True, False),
]

POP_IN_DURATION = 0.42


def pip_custom_keyframe_state(pip, te):
    """Smooth cubic ease-in-out interpolation between custom Start -> End keyframes.
    Returns (norm_cx, norm_cy, scale_mult, opacity_01)."""
    dur = max(0.05, float(getattr(pip, "duration", 1.0)))
    u = max(0.0, min(1.0, float(te) / dur))
    e = u * u * (3.0 - 2.0 * u)
    nx = float(pip.kf_start_x) + (float(pip.kf_end_x) - float(pip.kf_start_x)) * e
    ny = float(pip.kf_start_y) + (float(pip.kf_end_y) - float(pip.kf_start_y)) * e
    sc = float(pip.kf_start_scale) + (float(pip.kf_end_scale) - float(pip.kf_start_scale)) * e
    op = float(pip.kf_start_opacity) + (float(pip.kf_end_opacity) - float(pip.kf_start_opacity)) * e
    return nx, ny, max(0.15, sc), max(0.0, min(1.0, op))


def pip_pop_scale(te):
    """easeOutBack zoom-pop scale curve (0 -> ~1.1 overshoot -> 1.0) over POP_IN_DURATION seconds."""
    if te >= POP_IN_DURATION:
        return 1.0
    u = max(0.0, te) / POP_IN_DURATION
    c1 = 1.70158
    c3 = c1 + 1.0
    return max(0.02, 1.0 + c3 * (u - 1.0) ** 3 + c1 * (u - 1.0) ** 2)


def pip_keyframe_offsets(anim, te, frame_w, frame_h):
    """Live monitor keyframe math -> (dx_px, dy_px, scale). Mirrors pip_keyframe_ffmpeg_exprs exactly."""
    te = max(0.0, float(te))
    if anim == "slide_in":
        return frame_w * max(0.0, 1.0 - te / 0.45) ** 3, 0.0, 1.0
    if anim == "zoom_pop":
        return 0.0, 0.0, pip_pop_scale(te)
    if anim == "talk_bounce":
        return 0.0, -abs(math.sin(te * 9.0)) * frame_h * 0.018, 1.0
    if anim == "shake_hit":
        k = max(0.0, 1.0 - te / 0.6)
        return math.sin(te * 55.0) * frame_w * 0.012 * k, math.cos(te * 47.0) * frame_h * 0.010 * k, 1.0
    if anim == "float_idle":
        return 0.0, math.sin(te * 2.6) * frame_h * 0.012, 1.0
    return 0.0, 0.0, 1.0


def pip_keyframe_ffmpeg_exprs(anim, t0):
    """FFmpeg overlay x/y time-expression offsets (t = timeline seconds) for V2 PiP keyframe motion."""
    te = f"(t-{float(t0):.3f})"
    if anim == "slide_in":
        return f"W*pow(max(0,1-{te}/0.45),3)", "0"
    if anim == "talk_bounce":
        return "0", f"-abs(sin({te}*9))*H*0.018"
    if anim == "shake_hit":
        k = f"max(0,1-{te}/0.6)"
        return f"sin({te}*55)*W*0.012*{k}", f"cos({te}*47)*H*0.010*{k}"
    if anim == "float_idle":
        return "0", f"sin({te}*2.6)*H*0.012"
    return "0", "0"


class VideoClipItem:
    """Pro NLE Clip model supporting trim, speed, reverse, transform, Ken Burns motion,
    xfade transition, Lumetri/DaVinci color grading, styled subtitles, and audio controls."""

    def __init__(
        self,
        source_path,
        title=None,
        is_image=False,
        source_duration=3.0,
        trim_in=0.0,
        trim_out=None,
        speed=1.0,
        reverse=False,
        hflip=False,
        rotate_deg=0,
        motion="none",
        transition="none",
        transition_dur=0.45,
        fade_in=False,
        fade_out=False,
        # Color Grading & Pro Retouch DSP (Shared with Retouch Studio!)
        exposure=0.0,        # -2.0 .. +2.0 EV
        contrast=0.0,        # -50 .. +50 (or -100..+100)
        saturation=0.0,      # -100 .. +100
        temperature=6500,    # 3500 .. 9500 K
        tint=0,              # -100 .. +100
        highlights=0,        # -100 .. +100
        shadows=0,           # -100 .. +100
        vibrance=0,          # -100 .. +100
        skin_smooth=0,       # 0 .. 100 (Bilateral Portrait Beauty Smooth)
        clarity=0,           # -100 .. +100
        dehaze=0,            # -100 .. +100
        sharpen=0.0,         # 0.0 .. 1.0 (CAS / Unsharp)
        vignette=0,          # -100 .. +100
        grain=0,             # 0 .. 100
        hsl=None,            # dict: band_id -> [hue, sat, lum]
        curves=None,         # dict: rgb/r/g/b -> [(x,y), ...]
        extra_grade=None,    # dict: color_wheels / selective_color / cube_lut_path / cube_lut_strength
        style_preset="none",
        # In-Video Hand-Drawn Paint Overlay Layer
        paint_overlay_path=None,
        has_paint=False,
        paint_qimage=None,
        # Onion-Skin Frame-by-Frame Hand-Drawn FX Cels
        anim_fps=8,
        anim_cel_paths=None,
        # Styled Subtitles
        subtitle="",
        sub_size=34,
        sub_color="#FFFFFF",
        sub_stroke=3,
        sub_stroke_color="#0B0E14",
        sub_shadow=True,
        sub_style="classic",
        sub_pos="bottom",    # "bottom", "center", "top"
        sub_box=True,
        sub_custom_x=None,
        sub_custom_y=None,
        # Audio
        has_audio=False,
        volume=1.0,
        muted=False,
        audio_fade_in=0.0,
        audio_fade_out=0.0,
        width=1920,
        height=1080,
        thumb_qimage=None,
    ):
        self.uid = uuid.uuid4().hex[:10]
        self.source_path = source_path
        self.title = title or os.path.basename(source_path)
        self.is_image = bool(is_image)
        self.source_duration = max(0.2, float(source_duration))
        self.trim_in = max(0.0, float(trim_in))
        self.trim_out = float(trim_out) if trim_out is not None else self.source_duration
        if self.trim_out <= self.trim_in + 0.1:
            self.trim_out = self.trim_in + 0.2

        self.speed = float(speed)
        self.reverse = bool(reverse)
        self.hflip = bool(hflip)
        self.rotate_deg = int(rotate_deg) % 360
        self.motion = motion
        self.transition = transition
        self.transition_dur = max(0.15, min(1.5, float(transition_dur)))
        self.fade_in = bool(fade_in)
        self.fade_out = bool(fade_out)

        self.exposure = float(exposure)
        self.contrast = float(contrast)
        self.saturation = float(saturation)
        self.temperature = int(temperature)
        self.tint = int(tint)
        self.highlights = int(highlights)
        self.shadows = int(shadows)
        self.vibrance = int(vibrance)
        self.skin_smooth = int(skin_smooth)
        self.clarity = int(clarity)
        self.dehaze = int(dehaze)
        self.sharpen = float(sharpen)
        self.vignette = int(vignette)
        self.grain = int(grain)
        self.hsl = (
            {k: list(v) for k, v in hsl.items()}
            if isinstance(hsl, dict)
            else {b_id: [0, 0, 0] for b_id, *_ in HSL_BANDS}
        )
        self.curves = (
            {k: [tuple(pt) for pt in v] for k, v in curves.items()}
            if isinstance(curves, dict)
            else {
                "rgb": [(0.0, 0.0), (1.0, 1.0)],
                "r":   [(0.0, 0.0), (1.0, 1.0)],
                "g":   [(0.0, 0.0), (1.0, 1.0)],
                "b":   [(0.0, 0.0), (1.0, 1.0)],
            }
        )
        self.style_preset = style_preset
        self.extra_grade = dict(extra_grade) if isinstance(extra_grade, dict) else {}

        self.paint_overlay_path = paint_overlay_path
        self.has_paint = bool(has_paint)
        self.paint_qimage = paint_qimage
        if self.paint_qimage is None and self.paint_overlay_path and os.path.exists(self.paint_overlay_path):
            loaded_p = QtGui.QImage(self.paint_overlay_path)
            if not loaded_p.isNull():
                self.paint_qimage = loaded_p.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
                self.has_paint = True

        self.anim_fps = max(2, min(24, int(anim_fps)))
        self.anim_cels = {}
        self.anim_cel_paths = {}
        if isinstance(anim_cel_paths, dict):
            for k, pth in anim_cel_paths.items():
                try:
                    ik = int(k)
                except (TypeError, ValueError):
                    continue
                if pth and os.path.exists(pth):
                    q_cel = QtGui.QImage(pth)
                    if not q_cel.isNull():
                        self.anim_cels[ik] = q_cel.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
                        self.anim_cel_paths[ik] = pth

        self.subtitle = subtitle
        self.sub_size = int(sub_size)
        self.sub_color = sub_color
        self.sub_stroke = int(sub_stroke)
        self.sub_stroke_color = sub_stroke_color or "#0B0E14"
        self.sub_shadow = bool(sub_shadow)
        self.sub_style = sub_style or "classic"
        self.sub_pos = sub_pos
        self.sub_box = bool(sub_box)
        self.sub_custom_x = float(sub_custom_x) if sub_custom_x is not None else None
        self.sub_custom_y = float(sub_custom_y) if sub_custom_y is not None else None

        self.has_audio = bool(has_audio)
        self.volume = float(volume)
        self.muted = bool(muted)
        self.audio_fade_in = max(0.0, min(5.0, float(audio_fade_in)))
        self.audio_fade_out = max(0.0, min(5.0, float(audio_fade_out)))
        self.width = int(width)
        self.height = int(height)
        self.thumb = thumb_qimage

    @property
    def effective_duration(self):
        raw = max(0.15, self.trim_out - self.trim_in)
        return raw / max(0.2, self.speed)

    def has_any_hsl(self):
        return any(v[0] != 0 or v[1] != 0 or v[2] != 0 for v in self.hsl.values())

    def has_custom_curves(self):
        ident = [(0.0, 0.0), (1.0, 1.0)]
        return any(pts != ident for pts in self.curves.values())

    def has_advanced_retouch(self):
        return (
            self.skin_smooth > 0
            or abs(self.clarity) > 0
            or abs(self.dehaze) > 0
            or abs(self.highlights) > 0
            or abs(self.shadows) > 0
            or abs(self.vibrance) > 0
            or abs(self.tint) > 0
            or abs(self.vignette) > 0
            or self.grain > 0
            or self.has_any_hsl()
            or self.has_custom_curves()
            or bool(self.extra_grade)
            or self.style_preset in ("porcelain", "fuji_chrome", "teal_orange", "airy_jp")
        )

    def has_color_adjustments(self):
        return (
            abs(self.exposure) > 0.01
            or abs(self.contrast) > 0.5
            or abs(self.saturation) > 0.5
            or abs(self.temperature - 6500) > 100
            or self.sharpen > 0.02
            or self.style_preset != "none"
            or self.has_advanced_retouch()
        )

    def has_paint_overlay(self):
        return bool(self.has_paint and self.paint_qimage is not None and not self.paint_qimage.isNull())

    def _paint_canvas_size(self):
        # Crisp transparent paint canvas matching clip aspect ratio (max edge 1280)
        bw = max(64, self.width)
        bh = max(64, self.height)
        if self.rotate_deg in (90, 270):
            bw, bh = bh, bw
        scale = min(1.0, 1280.0 / max(bw, bh))
        return max(64, int(round(bw * scale))), max(64, int(round(bh * scale)))

    def ensure_paint_layer(self):
        if self.paint_qimage is None or self.paint_qimage.isNull():
            pw, ph = self._paint_canvas_size()
            self.paint_qimage = QtGui.QImage(pw, ph, QtGui.QImage.Format_ARGB32_Premultiplied)
            self.paint_qimage.fill(QtCore.Qt.transparent)
        return self.paint_qimage

    # ---- Onion-Skin frame-by-frame animation cels (cel_idx = int(local_clip_sec * anim_fps)) ----

    def anim_cel_total(self):
        return max(1, int(math.ceil(self.effective_duration * self.anim_fps - 1e-6)))

    def ensure_anim_cel(self, cel_idx):
        idx = max(0, int(cel_idx))
        cel = self.anim_cels.get(idx)
        if cel is None or cel.isNull():
            pw, ph = self._paint_canvas_size()
            cel = QtGui.QImage(pw, ph, QtGui.QImage.Format_ARGB32_Premultiplied)
            cel.fill(QtCore.Qt.transparent)
            self.anim_cels[idx] = cel
        return cel

    def has_anim_cels(self):
        return any(c is not None and not c.isNull() for c in self.anim_cels.values())

    def clear_anim_cels(self):
        self.anim_cels = {}
        self.anim_cel_paths = {}

    def flush_anim_cels(self, work_dir):
        os.makedirs(work_dir, exist_ok=True)
        self.anim_cel_paths = {}
        for idx, cel in sorted(self.anim_cels.items()):
            if cel is None or cel.isNull():
                continue
            out_p = os.path.join(work_dir, f"clip_cel_{self.uid}_{idx:04d}.png")
            cel.save(out_p, "PNG")
            self.anim_cel_paths[idx] = out_p
        return dict(self.anim_cel_paths)

    def clear_paint_layer(self):
        self.paint_qimage = None
        self.paint_overlay_path = None
        self.has_paint = False

    def flush_paint_overlay_png(self, work_dir):
        if not self.has_paint_overlay():
            return None
        os.makedirs(work_dir, exist_ok=True)
        out_p = os.path.join(work_dir, f"clip_paint_{self.uid}.png")
        self.paint_qimage.save(out_p, "PNG")
        self.paint_overlay_path = out_p
        return out_p

    def reset_color_and_retouch(self):
        self.exposure = 0.0
        self.contrast = 0.0
        self.saturation = 0.0
        self.temperature = 6500
        self.tint = 0
        self.highlights = 0
        self.shadows = 0
        self.vibrance = 0
        self.skin_smooth = 0
        self.clarity = 0
        self.dehaze = 0
        self.sharpen = 0.0
        self.vignette = 0
        self.grain = 0
        self.hsl = {b_id: [0, 0, 0] for b_id, *_ in HSL_BANDS}
        self.curves = {
            "rgb": [(0.0, 0.0), (1.0, 1.0)],
            "r":   [(0.0, 0.0), (1.0, 1.0)],
            "g":   [(0.0, 0.0), (1.0, 1.0)],
            "b":   [(0.0, 0.0), (1.0, 1.0)],
        }
        self.extra_grade = {}
        self.style_preset = "none"

    def apply_style_preset_values(self, preset_id):
        """Populates live Retouch & Color sliders from any unified preset."""
        self.reset_color_and_retouch()
        self.style_preset = preset_id
        if preset_id in ("porcelain", "fuji_chrome", "teal_orange", "airy_jp"):
            rp = RetouchParams()
            rp.apply_preset(preset_id)
            self.apply_from_retouch_params(rp)
            self.style_preset = preset_id
        elif preset_id == "anime_vivid":
            self.exposure = 0.10
            self.contrast = 14.0
            self.vibrance = 26
            self.saturation = 12.0
            self.temperature = 5850
            self.dehaze = 14
            self.sharpen = 0.32
        elif preset_id == "warm_film":
            self.exposure = 0.06
            self.contrast = 10.0
            self.shadows = 16
            self.highlights = -12
            self.temperature = 7700
            self.vignette = -20
            self.grain = 18
        elif preset_id == "manga_bw":
            self.saturation = -100.0
            self.contrast = 26.0
            self.clarity = 32
            self.sharpen = 0.25
            self.vignette = -22
        elif preset_id == "cyber_rgb":
            self.temperature = 5400
            self.tint = 24
            self.contrast = 20.0
            self.vibrance = 30
            self.hsl["blue"] = [8, 32, 8]
            self.hsl["purple"] = [10, 38, 12]
            self.hsl["magenta"] = [-6, 36, 12]
        elif preset_id == "cinema_vig":
            self.contrast = 12.0
            self.vignette = -35

    def build_retouch_params(self):
        rp = RetouchParams()
        rp.preset_id = self.style_preset
        rp.temp = max(-100, min(100, int(round((self.temperature - 6500) / 30.0))))
        rp.tint = int(self.tint)
        rp.exposure = float(self.exposure)
        rp.contrast = max(-100, min(100, int(round(self.contrast * 1.4))))
        rp.highlights = int(self.highlights)
        rp.shadows = int(self.shadows)
        rp.vibrance = int(self.vibrance)
        rp.saturation = max(-100, min(100, int(round(self.saturation))))
        rp.skin_smooth = int(self.skin_smooth)
        rp.clarity = int(self.clarity)
        rp.dehaze = int(self.dehaze)
        rp.sharpen = max(0, min(100, int(round(self.sharpen * 100.0))))
        rp.vignette = int(self.vignette)
        rp.grain = int(self.grain)
        rp.hsl = {k: list(v) for k, v in self.hsl.items()}
        rp.curves = {k: list(v) for k, v in self.curves.items()}
        if self.extra_grade:
            if isinstance(self.extra_grade.get("color_wheels"), dict):
                for z, wv in self.extra_grade["color_wheels"].items():
                    if z in rp.color_wheels and len(wv) == 3:
                        rp.color_wheels[z] = [float(wv[0]), float(wv[1]), int(wv[2])]
            rp.wheel_balance = int(self.extra_grade.get("wheel_balance", 0))
            rp.wheel_blending = int(self.extra_grade.get("wheel_blending", 50))
            if isinstance(self.extra_grade.get("selective_color"), dict):
                for bid, sv in self.extra_grade["selective_color"].items():
                    if bid in rp.selective_color and len(sv) == 4:
                        rp.selective_color[bid] = [int(x) for x in sv]
            rp.cube_lut_path = str(self.extra_grade.get("cube_lut_path", ""))
            rp.cube_lut_strength = int(self.extra_grade.get("cube_lut_strength", 100))

        # Legacy preset compatibility if style_preset attribute was set directly in code without apply_style_preset_values
        if self.style_preset == "manga_bw" and rp.saturation > -95:
            rp.saturation = -100
        elif self.style_preset == "cinema_vig" and rp.vignette == 0:
            rp.vignette = -34
        return rp

    def apply_from_retouch_params(self, rp):
        self.temperature = max(3500, min(9500, int(round(6500 + rp.temp * 30.0))))
        self.tint = int(rp.tint)
        self.exposure = float(rp.exposure)
        self.contrast = round(rp.contrast / 1.4, 1)
        self.highlights = int(rp.highlights)
        self.shadows = int(rp.shadows)
        self.vibrance = int(rp.vibrance)
        self.saturation = float(rp.saturation)
        self.skin_smooth = int(rp.skin_smooth)
        self.clarity = int(rp.clarity)
        self.dehaze = int(rp.dehaze)
        self.sharpen = round(rp.sharpen / 100.0, 2)
        self.vignette = int(rp.vignette)
        self.grain = int(rp.grain)
        self.hsl = {k: list(v) for k, v in rp.hsl.items()}
        self.curves = {k: list(v) for k, v in rp.curves.items()}
        if rp.has_any_color_wheels() or rp.has_any_selective_color() or rp.cube_lut_path:
            self.extra_grade = {
                "color_wheels": {k: list(v) for k, v in rp.color_wheels.items()},
                "wheel_balance": rp.wheel_balance,
                "wheel_blending": rp.wheel_blending,
                "selective_color": {k: list(v) for k, v in rp.selective_color.items()},
                "cube_lut_path": rp.cube_lut_path,
                "cube_lut_strength": rp.cube_lut_strength,
            }
        else:
            self.extra_grade = {}
        if rp.preset_id and rp.preset_id != "none":
            self.style_preset = rp.preset_id

    def to_dict(self):
        return {
            "source_path": self.source_path,
            "title": self.title,
            "is_image": self.is_image,
            "source_duration": self.source_duration,
            "trim_in": self.trim_in,
            "trim_out": self.trim_out,
            "speed": self.speed,
            "reverse": self.reverse,
            "hflip": self.hflip,
            "rotate_deg": self.rotate_deg,
            "motion": self.motion,
            "transition": self.transition,
            "transition_dur": self.transition_dur,
            "fade_in": self.fade_in,
            "fade_out": self.fade_out,
            "exposure": self.exposure,
            "contrast": self.contrast,
            "saturation": self.saturation,
            "temperature": self.temperature,
            "tint": self.tint,
            "highlights": self.highlights,
            "shadows": self.shadows,
            "vibrance": self.vibrance,
            "skin_smooth": self.skin_smooth,
            "clarity": self.clarity,
            "dehaze": self.dehaze,
            "sharpen": self.sharpen,
            "vignette": self.vignette,
            "grain": self.grain,
            "hsl": {k: list(v) for k, v in self.hsl.items()},
            "curves": {k: [list(pt) for pt in v] for k, v in self.curves.items()},
            "extra_grade": dict(self.extra_grade),
            "style_preset": self.style_preset,
            "paint_overlay_path": self.paint_overlay_path,
            "has_paint": self.has_paint,
            "anim_fps": self.anim_fps,
            "anim_cel_paths": {str(k): v for k, v in self.anim_cel_paths.items() if k in self.anim_cels},
            "subtitle": self.subtitle,
            "sub_size": self.sub_size,
            "sub_color": self.sub_color,
            "sub_stroke": self.sub_stroke,
            "sub_stroke_color": self.sub_stroke_color,
            "sub_shadow": self.sub_shadow,
            "sub_style": self.sub_style,
            "sub_pos": self.sub_pos,
            "sub_box": self.sub_box,
            "sub_custom_x": self.sub_custom_x,
            "sub_custom_y": self.sub_custom_y,
            "has_audio": self.has_audio,
            "volume": self.volume,
            "muted": self.muted,
            "audio_fade_in": self.audio_fade_in,
            "audio_fade_out": self.audio_fade_out,
            "width": self.width,
            "height": self.height,
        }

    def clone(self):
        d = self.to_dict()
        d["anim_cel_paths"] = None  # Copy cels in-memory (implicitly shared, copy-on-write) instead of re-reading PNGs
        c = VideoClipItem(**d)
        c.uid = self.uid
        c.anim_cels = {k: QtGui.QImage(v) for k, v in self.anim_cels.items() if v is not None and not v.isNull()}
        c.anim_cel_paths = dict(self.anim_cel_paths)
        c.thumb = self.thumb.copy() if (self.thumb is not None and not self.thumb.isNull()) else None
        if self.paint_qimage is not None and not self.paint_qimage.isNull():
            c.paint_qimage = self.paint_qimage.copy()
            c.has_paint = self.has_paint
        return c

    def clone_split(self, split_source_time):
        split_t = max(self.trim_in + 0.15, min(self.trim_out - 0.15, float(split_source_time)))
        old_out = self.trim_out
        self.trim_out = split_t
        right = self.clone()
        right.uid = uuid.uuid4().hex[:10]
        right.title = f"{self.title} (2)"
        right.trim_in = split_t
        right.trim_out = old_out
        right.fade_in = False
        right.transition = "none"
        right.anim_cels = {}
        right.anim_cel_paths = {}
        self.fade_out = False
        return right


class PiPOverlayItem:
    """V2 Picture-in-Picture / Character Cutout / Green-Screen Overlay track item."""

    def __init__(
        self,
        source_path,
        title=None,
        is_image=True,
        start_time=0.0,
        duration=3.0,
        position="br",      # "br", "tr", "tl", "center"
        scale_pct=35,       # 15..100%
        chroma_key="none",  # "none", "green", "white"
        thumb_qimage=None,
        keyframe_anim="none",  # see PIP_KEYFRAME_ANIMS
        kf_start_x=0.20,
        kf_start_y=0.58,
        kf_start_scale=0.85,
        kf_start_opacity=1.0,
        kf_end_x=0.76,
        kf_end_y=0.44,
        kf_end_scale=1.15,
        kf_end_opacity=1.0,
        custom_x=None,
        custom_y=None,
    ):
        self.uid = uuid.uuid4().hex[:10]
        self.source_path = source_path
        self.title = title or os.path.basename(source_path)
        self.is_image = bool(is_image)
        self.start_time = max(0.0, float(start_time))
        self.duration = max(0.3, float(duration))
        self.position = position
        self.scale_pct = max(15, min(100, int(scale_pct)))
        self.chroma_key = chroma_key
        self.thumb = thumb_qimage
        self.keyframe_anim = keyframe_anim if keyframe_anim in {a for a, _ in PIP_KEYFRAME_ANIMS} else "none"
        self.kf_start_x = max(0.0, min(1.0, float(kf_start_x)))
        self.kf_start_y = max(0.0, min(1.0, float(kf_start_y)))
        self.kf_start_scale = max(0.2, min(2.0, float(kf_start_scale)))
        self.kf_start_opacity = max(0.0, min(1.0, float(kf_start_opacity)))
        self.kf_end_x = max(0.0, min(1.0, float(kf_end_x)))
        self.kf_end_y = max(0.0, min(1.0, float(kf_end_y)))
        self.kf_end_scale = max(0.2, min(2.0, float(kf_end_scale)))
        self.kf_end_opacity = max(0.0, min(1.0, float(kf_end_opacity)))
        self.custom_x = max(0.0, min(1.0, float(custom_x))) if custom_x is not None else None
        self.custom_y = max(0.0, min(1.0, float(custom_y))) if custom_y is not None else None

    def to_dict(self):
        return {
            "source_path": self.source_path,
            "title": self.title,
            "is_image": self.is_image,
            "start_time": self.start_time,
            "duration": self.duration,
            "position": self.position,
            "scale_pct": self.scale_pct,
            "chroma_key": self.chroma_key,
            "keyframe_anim": self.keyframe_anim,
            "kf_start_x": self.kf_start_x,
            "kf_start_y": self.kf_start_y,
            "kf_start_scale": self.kf_start_scale,
            "kf_start_opacity": self.kf_start_opacity,
            "kf_end_x": self.kf_end_x,
            "kf_end_y": self.kf_end_y,
            "kf_end_scale": self.kf_end_scale,
            "kf_end_opacity": self.kf_end_opacity,
            "custom_x": self.custom_x,
            "custom_y": self.custom_y,
        }

    def clone(self):
        c = PiPOverlayItem(**self.to_dict())
        c.uid = self.uid
        c.thumb = self.thumb.copy() if (self.thumb is not None and not self.thumb.isNull()) else None
        return c


class SubtitleSegmentItem:
    """T1 Independent Timeline Subtitle Track Segment (arbitrary start/duration across any clips)."""

    def __init__(
        self,
        text="",
        start_time=0.0,
        duration=2.0,
        sub_size=36,
        sub_color="#FFFFFF",
        sub_stroke=3,
        sub_stroke_color="#0B0E14",
        sub_shadow=True,
        sub_style="classic",
        sub_pos="bottom",
        sub_box=True,
        sub_custom_x=None,
        sub_custom_y=None,
    ):
        self.uid = uuid.uuid4().hex[:10]
        self.text = text or ""
        self.start_time = max(0.0, float(start_time))
        self.duration = max(0.25, float(duration))
        self.sub_size = max(14, min(96, int(sub_size)))
        self.sub_color = sub_color or "#FFFFFF"
        self.sub_stroke = max(0, min(12, int(sub_stroke)))
        self.sub_stroke_color = sub_stroke_color or "#0B0E14"
        self.sub_shadow = bool(sub_shadow)
        self.sub_style = sub_style or "classic"
        self.sub_pos = sub_pos if sub_pos in ("bottom", "center", "top") else "bottom"
        self.sub_box = bool(sub_box)
        self.sub_custom_x = float(sub_custom_x) if sub_custom_x is not None else None
        self.sub_custom_y = float(sub_custom_y) if sub_custom_y is not None else None

    def to_dict(self):
        return {
            "text": self.text,
            "start_time": self.start_time,
            "duration": self.duration,
            "sub_size": self.sub_size,
            "sub_color": self.sub_color,
            "sub_stroke": self.sub_stroke,
            "sub_stroke_color": self.sub_stroke_color,
            "sub_shadow": self.sub_shadow,
            "sub_style": self.sub_style,
            "sub_pos": self.sub_pos,
            "sub_box": self.sub_box,
            "sub_custom_x": self.sub_custom_x,
            "sub_custom_y": self.sub_custom_y,
        }

    def clone(self):
        c = SubtitleSegmentItem(**self.to_dict())
        c.uid = self.uid
        return c


class MRAudioPreviewPlayer:
    """Zero-dependency Windows winmm.dll MCI audio player for real-time synchronized timeline playback."""

    def __init__(self, alias="mr_vid_prev_aud"):
        self.alias = alias
        self._opened_path = ""
        self._is_playing = False
        self._mci = None
        if os.name == "nt":
            try:
                self._mci = ctypes.windll.winmm.mciSendStringW
                self._mci.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
                self._mci.restype = ctypes.c_uint
            except Exception:
                self._mci = None

    def _send(self, cmd):
        if self._mci is None:
            return -1
        buf = ctypes.create_unicode_buffer(256)
        try:
            return int(self._mci(cmd, buf, 255, None))
        except Exception:
            return -1

    def load(self, wav_path):
        if not wav_path or not os.path.exists(wav_path):
            self.close()
            return False
        abs_p = os.path.abspath(wav_path)
        if self._opened_path == abs_p:
            return True
        self.close()
        rc = self._send(f'open "{abs_p}" type waveaudio alias {self.alias}')
        if rc == 0:
            self._send(f"set {self.alias} time format milliseconds")
            self._opened_path = abs_p
            return True
        return False

    def play_from(self, sec):
        if not self._opened_path:
            return False
        ms = max(0, int(round(float(sec) * 1000.0)))
        self._send(f"stop {self.alias}")
        rc = self._send(f"play {self.alias} from {ms}")
        self._is_playing = (rc == 0)
        return self._is_playing

    def stop(self):
        if self._opened_path:
            self._send(f"stop {self.alias}")
        self._is_playing = False

    def close(self):
        if self._opened_path:
            self._send(f"stop {self.alias}")
            self._send(f"close {self.alias}")
        self._opened_path = ""
        self._is_playing = False


class MRTimelapseRecorder:
    """Krita RecorderDocker-inspired stroke snapshot recorder for speedpaint videos."""

    def __init__(self):
        self.enabled = False
        self._temp_dir = os.path.join(tempfile.gettempdir(), "mr_timelapse_frames")
        self.frames = []

    def clear(self):
        self.frames.clear()
        if os.path.exists(self._temp_dir):
            shutil.rmtree(self._temp_dir, ignore_errors=True)

    def record_snapshot(self, composite_qimage):
        if not self.enabled or composite_qimage is None or composite_qimage.isNull():
            return
        os.makedirs(self._temp_dir, exist_ok=True)
        idx = len(self.frames)
        w, h = composite_qimage.width(), composite_qimage.height()
        snap = (
            composite_qimage.scaled(1280, 1280, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
            if max(w, h) > 1280
            else composite_qimage
        )
        ew, eh = max(2, (snap.width() // 2) * 2), max(2, (snap.height() // 2) * 2)
        if ew != snap.width() or eh != snap.height():
            snap = snap.copy(0, 0, ew, eh)
        out_path = os.path.join(self._temp_dir, f"frame_{idx:05d}.png")
        if snap.save(out_path, "PNG"):
            self.frames.append(out_path)

    def compile_timelapse_mp4(self, fps=12):
        if len(self.frames) < 2:
            return None
        out_mp4 = os.path.join(self._temp_dir, f"speedpaint_{uuid.uuid4().hex[:6]}.mp4")
        pattern = os.path.join(self._temp_dir, "frame_%05d.png")
        cmd = [
            FFMPEG_BIN, "-y",
            "-framerate", str(max(2, int(fps))),
            "-i", pattern,
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
            "-c:v", "libopenh264", "-b:v", "4M",
            out_mp4,
        ]
        res = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
        return out_mp4 if (res.returncode == 0 and os.path.exists(out_mp4)) else None


def run_native_retouch_on_qimage(src_img, clip):
    """Applies our -O3 SIMD Native C Retouch Pipeline (Skin Smooth, 8-Band HSL, Curves, 3-Way Color Wheels, PS Selective Color, 3D LUT) directly to a QImage."""
    if src_img is None or src_img.isNull() or clip is None:
        return src_img
    if not clip.has_color_adjustments() or NATIVE_DSP.lib is None:
        return src_img

    rp = clip.build_retouch_params()
    out = apply_retouch_params_to_qimage(src_img, rp, allow_mask_overlay=False)
    if clip.style_preset == "cyber_rgb":
        argb = (
            src_img
            if src_img.format() == QtGui.QImage.Format_ARGB32
            else src_img.convertToFormat(QtGui.QImage.Format_ARGB32)
        )
        p = QtGui.QPainter(out)
        p.setCompositionMode(QtGui.QPainter.CompositionMode_Plus)
        p.setOpacity(0.22)
        p.drawImage(4, 0, argb)
        p.end()
    return out


def transform_raw_frame_qimage(src_img, clip):
    if src_img is None or src_img.isNull() or clip is None:
        return src_img
    if clip.hflip or clip.rotate_deg:
        tx = QtGui.QTransform()
        if clip.hflip:
            tx.scale(-1.0, 1.0)
        if clip.rotate_deg:
            tx.rotate(clip.rotate_deg)
        return src_img.transformed(tx, QtCore.Qt.SmoothTransformation)
    return src_img


def preview_grade_qimage(src_img, clip, anim_cel_idx=None):
    """Real-time 60fps Video Monitor preview powered directly by Native C mr_retouch_dsp.dll
    + live Hand-Drawn Paint Overlay + current Onion-Skin animation cel compositing!"""
    if src_img is None or src_img.isNull() or clip is None:
        return src_img

    img = transform_raw_frame_qimage(src_img, clip)
    if clip.has_color_adjustments():
        img = run_native_retouch_on_qimage(img, clip)

    cel = None
    if anim_cel_idx is not None:
        cel = clip.anim_cels.get(int(anim_cel_idx))
        if cel is not None and cel.isNull():
            cel = None

    if clip.has_paint_overlay() or cel is not None:
        if img.format() not in (QtGui.QImage.Format_ARGB32, QtGui.QImage.Format_ARGB32_Premultiplied):
            img = img.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
        else:
            img = img.copy()
        p = QtGui.QPainter(img)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        full = QtCore.QRect(0, 0, img.width(), img.height())
        if clip.has_paint_overlay():
            p.drawImage(full, clip.paint_qimage)
        if cel is not None:
            p.drawImage(full, cel)
        p.end()

    return img


def parse_srt_file(srt_path):
    """Parses standard .srt subtitle files into [(start_sec, end_sec, text), ...]."""
    with open(srt_path, "r", encoding="utf-8-sig", errors="replace") as f:
        raw = f.read()
    blocks = re.split(r"\n\s*\n", raw.strip())
    entries = []
    ts_re = re.compile(
        r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)"
    )
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        for i, ln in enumerate(lines):
            m = ts_re.search(ln)
            if m:
                g = [int(x) for x in m.groups()]
                t0 = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000.0
                t1 = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000.0
                txt = " ".join(lines[i + 1 :]).strip()
                if txt:
                    entries.append((t0, t1, txt))
                break
    return entries


def write_srt_file(clips, srt_path):
    def _fmt_ts(sec):
        ms = int(round((sec % 1.0) * 1000))
        tot = int(sec)
        hh = tot // 3600
        mm = (tot % 3600) // 60
        ss = tot % 60
        return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"

    cur = 0.0
    idx = 1
    out_lines = []
    for c in clips:
        dur = c.effective_duration
        if c.subtitle.strip():
            out_lines.append(str(idx))
            out_lines.append(f"{_fmt_ts(cur)} --> {_fmt_ts(cur + dur)}")
            out_lines.append(c.subtitle.strip())
            out_lines.append("")
            idx += 1
        cur += dur
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines))


class MRVideoEngine:
    """Pro FFmpeg 8 + FFprobe NLE engine:
    - Multi-track V1 + V2 (PiP / Chroma-Key) + A1/BGM mixing
    - Real xfade + acrossfade transitions
    - Ken Burns camera pan/zoom motion
    - Lumetri/DaVinci color grading & style presets
    - Audio waveform generation (showwavespic), FFT denoise (afftdn), EBU R128 loudnorm
    - Styled stroked subtitles & MP4 / WebM / GIF / MP3 / Lossless export
    """

    IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

    def __init__(self):
        self._work_dir = os.path.join(tempfile.gettempdir(), "mr_video_pro")
        os.makedirs(self._work_dir, exist_ok=True)
        self.last_pip_stage_ok = None

    def work_dir(self):
        os.makedirs(self._work_dir, exist_ok=True)
        return self._work_dir

    def probe_media(self, path):
        ext = os.path.splitext(path)[1].lower()
        if ext in self.IMAGE_EXTS:
            img = QtGui.QImage(path)
            if img.isNull():
                raise ValueError(f"Cannot load image: {path}")
            thumb = img.scaled(160, 90, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
            return VideoClipItem(
                source_path=path,
                title=os.path.basename(path),
                is_image=True,
                source_duration=3.0,
                trim_in=0.0,
                trim_out=3.0,
                has_audio=False,
                width=img.width(),
                height=img.height(),
                thumb_qimage=thumb,
            )

        cmd = [
            FFPROBE_BIN, "-v", "quiet", "-print_format", "json",
            "-show_format", "-show_streams", path,
        ]
        res = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW
        )
        info = json.loads(res.stdout or "{}")
        streams = info.get("streams", [])
        fmt = info.get("format", {})

        v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

        dur = float(fmt.get("duration") or v_stream.get("duration") or 3.0)
        w = int(v_stream.get("width") or 1280)
        h = int(v_stream.get("height") or 720)
        thumb = self.extract_frame_qimage(path, min(0.5, dur * 0.25), max_w=320)

        return VideoClipItem(
            source_path=path,
            title=os.path.basename(path),
            is_image=False,
            source_duration=max(0.2, dur),
            trim_in=0.0,
            trim_out=max(0.2, dur),
            has_audio=(a_stream is not None),
            width=w,
            height=h,
            thumb_qimage=thumb,
        )

    def probe_pip_media(self, path, start_time=0.0):
        clip = self.probe_media(path)
        return PiPOverlayItem(
            source_path=path,
            title=clip.title,
            is_image=clip.is_image,
            start_time=start_time,
            duration=min(4.0, clip.source_duration),
            position="br",
            scale_pct=35,
            chroma_key="none",
            thumb_qimage=clip.thumb,
        )

    def generate_audio_waveform_qimage(self, audio_path, width=600, height=42, color="#39B2FF"):
        """Uses FFmpeg 8's native C++ showwavespic filter to render a real audio waveform PNG!"""
        if not audio_path or not os.path.exists(audio_path):
            return QtGui.QImage()
        cmd = [
            FFMPEG_BIN, "-v", "quiet",
            "-i", audio_path,
            "-filter_complex", f"showwavespic=s={int(width)}x{int(height)}:colors={color}",
            "-frames:v", "1",
            "-f", "image2pipe",
            "-vcodec", "png",
            "-",
        ]
        res = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
        if res.returncode == 0 and res.stdout:
            img = QtGui.QImage.fromData(res.stdout, "PNG")
            if not img.isNull():
                return img
        return QtGui.QImage()

    def extract_frame_qimage(self, path, timestamp_sec=0.0, max_w=960):
        if not path or not os.path.exists(path):
            return QtGui.QImage()
        cached = GLOBAL_FRAME_CACHE.get(path, timestamp_sec, max_w)
        if cached is not None:
            return cached

        ext = os.path.splitext(path)[1].lower()
        if ext in self.IMAGE_EXTS:
            img = QtGui.QImage(path)
            if max_w and img.width() > max_w:
                img = img.scaledToWidth(max_w, QtCore.Qt.SmoothTransformation)
            GLOBAL_FRAME_CACHE.put(path, timestamp_sec, max_w, img)
            return img

        vf = f"scale='min({int(max_w)},iw)':-2" if max_w else "scale=iw:ih"
        cmd = [
            FFMPEG_BIN,
            "-ss", f"{max(0.0, float(timestamp_sec)):.3f}",
            "-i", path,
            "-frames:v", "1",
            "-vf", vf,
            "-f", "image2pipe", "-vcodec", "png", "-",
        ]
        res = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
        if res.returncode == 0 and res.stdout:
            img = QtGui.QImage.fromData(res.stdout, "PNG")
            if not img.isNull():
                GLOBAL_FRAME_CACHE.put(path, timestamp_sec, max_w, img)
                return img
        return QtGui.QImage()

    def create_clip_from_qimage(self, qimage, title="Canvas_Shot", duration=2.5):
        out_png = os.path.join(self.work_dir(), f"canvas_{uuid.uuid4().hex[:8]}.png")
        qimage.save(out_png, "PNG")
        thumb = qimage.scaled(160, 90, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        return VideoClipItem(
            source_path=out_png,
            title=title,
            is_image=True,
            source_duration=duration,
            trim_in=0.0,
            trim_out=duration,
            has_audio=False,
            width=qimage.width(),
            height=qimage.height(),
            thumb_qimage=thumb,
        )

    def create_layer_breakdown_clips(self, mr_doc, per_step_sec=1.6):
        if mr_doc is None or not mr_doc.layers:
            return []
        saved_vis = [lyr.visible for lyr in mr_doc.layers]
        clips = []
        motions = ["zoom_in", "pan_lr", "zoom_out", "pan_tb", "zoom_in"]
        try:
            vis_indices = [i for i, lyr in enumerate(mr_doc.layers) if saved_vis[i]]
            for upto_idx in vis_indices:
                lyr_obj = mr_doc.layers[upto_idx]
                if upto_idx == 0 and lyr_obj.is_paper and len(vis_indices) > 1:
                    continue
                for i, lyr in enumerate(mr_doc.layers):
                    lyr.visible = (i in vis_indices and i <= upto_idx)
                mr_doc.recomposite_all()
                step_img = mr_doc.composite_image.copy()
                idx_n = len(clips)
                clip = self.create_clip_from_qimage(
                    step_img,
                    title=f"Step {idx_n + 1}: {lyr_obj.name}",
                    duration=per_step_sec,
                )
                clip.subtitle = lyr_obj.name
                clip.motion = motions[idx_n % len(motions)]
                clip.transition = "fade" if idx_n > 0 else "none"
                clip.transition_dur = 0.35
                clips.append(clip)
        finally:
            for i, lyr in enumerate(mr_doc.layers):
                lyr.visible = saved_vis[i]
            mr_doc.recomposite_all()
        return clips

    def render_styled_subtitle_png(self, clip, width, height):
        """Renders anime/pro styled subtitle PNG with custom size, color, stroke outline, box & position."""
        text = (clip.subtitle or "").strip()
        if not text:
            return None

        img = QtGui.QImage(width, height, QtGui.QImage.Format_ARGB32_Premultiplied)
        img.fill(QtCore.Qt.transparent)

        p = QtGui.QPainter(img)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

        scale_factor = height / 720.0
        px_size = max(16, int(round(clip.sub_size * scale_factor)))
        font = QtGui.QFont("Microsoft YaHei UI", 10)
        font.setPixelSize(px_size)
        font.setWeight(QtGui.QFont.Bold)
        p.setFont(font)

        fm = QtGui.QFontMetrics(font)
        tw = fm.horizontalAdvance(text)
        if tw > width * 0.88 and tw > 10:
            px_size = max(14, int(px_size * (width * 0.88) / tw))
            font.setPixelSize(px_size)
            p.setFont(font)
            fm = QtGui.QFontMetrics(font)
            tw = fm.horizontalAdvance(text)
        th = fm.height()

        scx = getattr(clip, "sub_custom_x", None)
        scy = getattr(clip, "sub_custom_y", None)
        if scx is not None and scy is not None:
            cx = max(tw * 0.5 + 22.0, min(width - tw * 0.5 - 22.0, width * float(scx)))
            cy = max(th * 0.6 + 12.0, min(height - th * 0.6 - 12.0, height * float(scy)))
        else:
            cx = width / 2.0
            if clip.sub_pos == "top":
                cy = max(th + 24.0, height * 0.11)
            elif clip.sub_pos == "center":
                cy = height * 0.50
            else:
                cy = height - max(th + 22.0, height * 0.085)

        pill = QtCore.QRectF(cx - tw / 2.0 - 20.0, cy - th / 2.0 - 8.0, tw + 40.0, th + 16.0)
        if clip.sub_box:
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(10, 13, 20, 172))
            p.drawRoundedRect(pill, 8.0, 8.0)

        # Crisp vector QPainterPath drop shadow + optional neon glow + custom outline + fill
        path = QtGui.QPainterPath()
        tx = cx - tw / 2.0
        ty = cy + fm.ascent() - th / 2.0
        path.addText(QtCore.QPointF(tx, ty), font, text)

        if getattr(clip, "sub_shadow", True):
            sh_off = max(2.0, 3.0 * scale_factor)
            sh_path = path.translated(sh_off, sh_off)
            p.fillPath(sh_path, QtGui.QBrush(QtGui.QColor(0, 0, 0, 165)))

        if getattr(clip, "sub_style", "classic") == "neon":
            glow_pen = QtGui.QPen(
                QtGui.QColor(56, 228, 255, 110), max(4.0, 9.0 * scale_factor),
                QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin,
            )
            p.strokePath(path, glow_pen)

        if clip.sub_stroke > 0:
            stroke_w = max(1.5, clip.sub_stroke * 1.6 * scale_factor)
            scol = getattr(clip, "sub_stroke_color", "#0B0E14") or "#0B0E14"
            pen = QtGui.QPen(
                QtGui.QColor(scol), stroke_w,
                QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin,
            )
            p.strokePath(path, pen)

        p.fillPath(path, QtGui.QBrush(QtGui.QColor(clip.sub_color or "#FFFFFF")))
        p.end()

        out_png = os.path.join(self.work_dir(), f"sub_{uuid.uuid4().hex[:8]}.png")
        img.save(out_png, "PNG")
        return out_png

    @staticmethod
    def _aspect_pad_filter(w_box, h_box, fps_i, bg_fill="black"):
        if bg_fill == "blur":
            return (
                f"split[mbg][mfg];"
                f"[mbg]scale={w_box}:{h_box}:force_original_aspect_ratio=increase,crop={w_box}:{h_box},"
                f"gblur=sigma=26,format=rgb24,lutrgb=r='val*0.68':g='val*0.68':b='val*0.72'[mbg2];"
                f"[mfg]scale={w_box}:{h_box}:force_original_aspect_ratio=decrease[mfg2];"
                f"[mbg2][mfg2]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={int(fps_i)}"
            )
        return (
            f"scale={w_box}:{h_box}:force_original_aspect_ratio=decrease,"
            f"pad={w_box}:{h_box}:(ow-iw)/2:(oh-ih)/2:color=#10131A,setsar=1,fps={int(fps_i)}"
        )

    def _build_clip_video_filters(self, clip, target_w, target_h, fps, skip_color=False, skip_geom=False, bg_fill="black"):
        vf = []

        # 1. Speed & Reverse (for video clips)
        if not clip.is_image:
            if clip.reverse:
                vf.append("reverse")
            if abs(clip.speed - 1.0) > 0.01:
                vf.append(f"setpts={1.0 / clip.speed:.5f}*PTS")

        # 2. Geometric Flip & Rotate
        if not skip_geom:
            if clip.hflip:
                vf.append("hflip")
            if clip.rotate_deg == 90:
                vf.append("transpose=1")
            elif clip.rotate_deg == 180:
                vf.append("hflip,vflip")
            elif clip.rotate_deg == 270:
                vf.append("transpose=2")

        # 3. Scale + Pad + Ken Burns Camera Motion
        eff_dur = clip.effective_duration
        total_frames = max(2, int(round(eff_dur * fps)))
        if clip.motion != "none":
            ow = int(round(target_w * 1.24 / 2)) * 2
            oh = int(round(target_h * 1.24 / 2)) * 2
            vf.append(self._aspect_pad_filter(ow, oh, fps, bg_fill=bg_fill))
            if clip.motion == "zoom_in":
                vf.append(
                    f"zoompan=z='min(1.22,1.0+0.22*on/{total_frames})':"
                    f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={target_w}x{target_h}:fps={int(fps)}"
                )
            elif clip.motion == "zoom_out":
                vf.append(
                    f"zoompan=z='max(1.0,1.22-0.22*on/{total_frames})':"
                    f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={target_w}x{target_h}:fps={int(fps)}"
                )
            elif clip.motion == "pan_lr":
                dx = ow - target_w
                dy = (oh - target_h) // 2
                vf.append(f"crop={target_w}:{target_h}:'{dx}*n/{total_frames}':{dy}")
            elif clip.motion == "pan_tb":
                dx = (ow - target_w) // 2
                dy = oh - target_h
                vf.append(f"crop={target_w}:{target_h}:{dx}:'{dy}*n/{total_frames}'")
        else:
            vf.append(self._aspect_pad_filter(target_w, target_h, fps, bg_fill=bg_fill))

        # 4. DaVinci / Lumetri Color Grading (skipped when pre-processed by Native C Retouch DSP!)
        if not skip_color:
            exp = clip.exposure
            cont = clip.contrast / 50.0
            sat = clip.saturation / 100.0
            temp = clip.temperature
            sharp = clip.sharpen

            preset = clip.style_preset
            if preset == "anime_vivid":
                exp += 0.08
                cont += 0.16
                sat += 0.24
                temp = max(3500, temp - 700)
                sharp = max(sharp, 0.35)
            elif preset == "warm_film":
                exp += 0.04
                cont += 0.10
                sat -= 0.08
                temp = min(9500, temp + 1400)
            elif preset == "cyber_rgb":
                cont += 0.22
                sat += 0.28

            if abs(exp) > 0.01:
                vf.append(f"exposure={max(-2.0, min(2.0, exp)):.3f}")
            if abs(temp - 6500) > 100:
                vf.append(f"colortemperature=temperature={max(2500, min(12000, int(temp)))}")
            if abs(cont) > 0.01:
                mult = max(0.3, min(2.2, 1.0 + cont * 0.55))
                vf.append(f"lutrgb=r='clip((val-128)*{mult:.3f}+128,0,255)':g='clip((val-128)*{mult:.3f}+128,0,255)':b='clip((val-128)*{mult:.3f}+128,0,255)'")
            if preset == "manga_bw" or sat <= -0.98:
                vf.append("monochrome")
            elif abs(sat) > 0.01:
                vf.append(f"huesaturation=saturation={max(-1.0, min(1.0, sat)):.3f}")

            if preset == "cyber_rgb":
                vf.append("rgbashift=rh=4:bh=-4")
            if sharp > 0.02:
                vf.append(f"cas={min(1.0, sharp):.3f}")

        # 5. Clip Fade In / Out
        fade_d = min(0.45, eff_dur * 0.35)
        if clip.fade_in:
            vf.append(f"fade=t=in:st=0:d={fade_d:.3f}")
        if clip.fade_out:
            vf.append(f"fade=t=out:st={max(0.0, eff_dur - fade_d):.3f}:d={fade_d:.3f}")

        return ",".join(vf)

    def _render_fitted_paint_overlay_png(self, clip, target_w, target_h):
        """Renders clip.paint_qimage fitted into (target_w, target_h) matching FFmpeg aspect-fit padding."""
        if not clip.has_paint_overlay():
            return None
        canvas = QtGui.QImage(target_w, target_h, QtGui.QImage.Format_ARGB32_Premultiplied)
        canvas.fill(QtCore.Qt.transparent)
        pw, ph = clip.paint_qimage.width(), clip.paint_qimage.height()
        scale = min(target_w / max(1.0, pw), target_h / max(1.0, ph))
        dw = max(2, int(round(pw * scale)))
        dh = max(2, int(round(ph * scale)))
        dx = (target_w - dw) // 2
        dy = (target_h - dh) // 2
        p = QtGui.QPainter(canvas)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        p.drawImage(QtCore.QRect(dx, dy, dw, dh), clip.paint_qimage)
        p.end()
        out_png = os.path.join(self.work_dir(), f"vid_paint_{uuid.uuid4().hex[:8]}.png")
        canvas.save(out_png, "PNG")
        return out_png

    def _render_anim_cel_sequence(self, clip, target_w, target_h):
        """Renders Onion-Skin hand-drawn cels as a fitted transparent PNG sequence cel_0000.png.. at clip.anim_fps."""
        if not clip.has_anim_cels():
            return None, []
        n = clip.anim_cel_total()
        seq_dir = os.path.join(self.work_dir(), f"cels_{uuid.uuid4().hex[:8]}")
        os.makedirs(seq_dir, exist_ok=True)
        ref = next(c for c in clip.anim_cels.values() if c is not None and not c.isNull())
        pw, ph = ref.width(), ref.height()
        sc = min(target_w / max(1.0, pw), target_h / max(1.0, ph))
        dw, dh = max(2, int(round(pw * sc))), max(2, int(round(ph * sc)))
        fit = QtCore.QRect((target_w - dw) // 2, (target_h - dh) // 2, dw, dh)
        files = []
        for i in range(n):
            canvas = QtGui.QImage(target_w, target_h, QtGui.QImage.Format_ARGB32_Premultiplied)
            canvas.fill(QtCore.Qt.transparent)
            cel = clip.anim_cels.get(i)
            if cel is not None and not cel.isNull():
                qp = QtGui.QPainter(canvas)
                qp.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
                qp.drawImage(fit, cel)
                qp.end()
            fp = os.path.join(seq_dir, f"cel_{i:04d}.png")
            canvas.save(fp, "PNG")
            files.append(fp)
        files.append(seq_dir)
        return os.path.join(seq_dir, "cel_%04d.png"), files

    def _render_pip_pop_sequence(self, src_qimg, pw, ph, fps):
        """Pre-renders the easeOutBack Zoom-Pop entrance of an image PiP into a fixed-size PNG sequence."""
        box_w = max(4, int(round(pw * 1.2 / 2)) * 2)
        box_h = max(4, int(round(ph * 1.2 / 2)) * 2)
        seq_dir = os.path.join(self.work_dir(), f"pop_{uuid.uuid4().hex[:8]}")
        os.makedirs(seq_dir, exist_ok=True)
        n = int(math.ceil(POP_IN_DURATION * fps)) + 1
        files = []
        for i in range(n):
            s = pip_pop_scale(i / float(fps))
            fr = QtGui.QImage(box_w, box_h, QtGui.QImage.Format_ARGB32_Premultiplied)
            fr.fill(QtCore.Qt.transparent)
            sw, sh = pw * s, ph * s
            qp = QtGui.QPainter(fr)
            qp.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            qp.drawImage(QtCore.QRectF((box_w - sw) * 0.5, (box_h - sh) * 0.5, sw, sh), src_qimg)
            qp.end()
            fp = os.path.join(seq_dir, f"pop_{i:04d}.png")
            fr.save(fp, "PNG")
            files.append(fp)
        files.append(seq_dir)
        return os.path.join(seq_dir, "pop_%04d.png"), files, box_w, box_h

    def _pre_develop_video_frames_mp4(self, clip, target_w, target_h, fps, bitrate, bg_fill="black"):
        """Pipes moving video clip frames through Native C mr_retouch_dsp.dll (Skin Smooth, 8-Band HSL, Curves, Dehaze, Clarity)
        and hand-drawn paint overlay at 150+ FPS!"""
        raw_dur = max(0.15, clip.trim_out - clip.trim_in)
        eff_dur = clip.effective_duration
        pre_vf = self._build_clip_video_filters(clip, target_w, target_h, fps, skip_color=True, skip_geom=False, bg_fill=bg_fill)

        out_v_mp4 = os.path.join(self.work_dir(), f"v1_ret_{uuid.uuid4().hex[:6]}.mp4")
        dec_cmd = [
            FFMPEG_BIN, "-v", "quiet",
            "-ss", f"{clip.trim_in:.3f}", "-t", f"{raw_dur:.3f}",
            "-i", clip.source_path,
            "-filter_complex", f"[0:v]{pre_vf}[vdec]",
            "-map", "[vdec]",
            "-f", "rawvideo", "-pix_fmt", "bgra", "-",
        ]
        enc_cmd = [
            FFMPEG_BIN, "-y", "-v", "quiet",
            "-f", "rawvideo", "-pix_fmt", "bgra",
            "-s", f"{target_w}x{target_h}", "-r", str(int(fps)),
            "-i", "-",
            "-vf", "format=yuv420p",
            "-c:v", "libopenh264", "-b:v", bitrate,
            "-t", f"{eff_dur:.3f}",
            out_v_mp4,
        ]

        rp = clip.build_retouch_params()

        fitted_paint = None
        if clip.has_paint_overlay():
            fitted_paint = QtGui.QImage(target_w, target_h, QtGui.QImage.Format_ARGB32)
            fitted_paint.fill(QtCore.Qt.transparent)
            pw, ph = clip.paint_qimage.width(), clip.paint_qimage.height()
            sc = min(target_w / max(1.0, pw), target_h / max(1.0, ph))
            dw, dh = int(round(pw * sc)), int(round(ph * sc))
            qp = QtGui.QPainter(fitted_paint)
            qp.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            qp.drawImage(QtCore.QRect((target_w - dw) // 2, (target_h - dh) // 2, dw, dh), clip.paint_qimage)
            qp.end()

        frame_bytes = target_w * target_h * 4
        src_img = QtGui.QImage(target_w, target_h, QtGui.QImage.Format_ARGB32)
        src_ptr = int(src_img.bits())

        dec = subprocess.Popen(dec_cmd, stdout=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
        enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
        try:
            while True:
                chunk = dec.stdout.read(frame_bytes)
                if not chunk or len(chunk) < frame_bytes:
                    break
                ctypes.memmove(ctypes.c_void_p(src_ptr), chunk, frame_bytes)
                dst_img = apply_retouch_params_to_qimage(src_img, rp, allow_mask_overlay=False)
                if fitted_paint is not None:
                    qp = QtGui.QPainter(dst_img)
                    qp.drawImage(0, 0, fitted_paint)
                    qp.end()
                ptr_out = dst_img.bits()
                ptr_out.setsize(frame_bytes)
                enc.stdin.write(bytes(ptr_out))
        finally:
            try:
                dec.stdout.close()
            except Exception:
                pass
            try:
                enc.stdin.close()
            except Exception:
                pass
            dec.wait()
            enc.wait()
        return out_v_mp4 if os.path.exists(out_v_mp4) else None

    @staticmethod
    def _build_atempo_chain(speed):
        if abs(speed - 1.0) < 0.01:
            return []
        parts = []
        rem = float(speed)
        while rem > 2.0:
            parts.append("atempo=2.0")
            rem /= 2.0
        while rem < 0.5:
            parts.append("atempo=0.5")
            rem /= 0.5
        parts.append(f"atempo={rem:.4f}")
        return parts

    def lossless_trim_export(self, clip, output_path):
        if clip.is_image:
            return self.export_timeline([clip], output_path)
        cmd = [
            FFMPEG_BIN, "-y",
            "-ss", f"{clip.trim_in:.3f}",
            "-to", f"{clip.trim_out:.3f}",
            "-i", clip.source_path,
            "-c", "copy", "-avoid_negative_ts", "make_zero",
            output_path,
        ]
        res = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
        return res.returncode == 0 and os.path.exists(output_path)

    def render_t1_subtitle_png(self, seg, width, height):
        """Renders one independent T1 SubtitleSegmentItem as a crisp anti-aliased transparent PNG."""
        txt = (getattr(seg, "text", "") or "").strip()
        if not txt:
            return None
        dummy = VideoClipItem(
            source_path="",
            subtitle=txt,
            sub_size=seg.sub_size,
            sub_color=seg.sub_color,
            sub_stroke=seg.sub_stroke,
            sub_stroke_color=getattr(seg, "sub_stroke_color", "#0B0E14"),
            sub_shadow=getattr(seg, "sub_shadow", True),
            sub_style=getattr(seg, "sub_style", "classic"),
            sub_pos=seg.sub_pos,
            sub_box=seg.sub_box,
            sub_custom_x=getattr(seg, "sub_custom_x", None),
            sub_custom_y=getattr(seg, "sub_custom_y", None),
        )
        return self.render_styled_subtitle_png(dummy, width, height)

    def detect_audio_beats(self, audio_path, max_dur=120.0, min_gap=0.35):
        """Detects musical drum/onset beats from any audio/video file via 8kHz PCM RMS energy onset flux."""
        if not audio_path or not os.path.exists(audio_path):
            return []
        cmd = [
            FFMPEG_BIN, "-y", "-i", audio_path,
            "-t", f"{float(max_dur):.2f}",
            "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1",
        ]
        res = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
        raw = res.stdout or b""
        n_samp = len(raw) // 2
        if n_samp < 800:
            return []
        samples = struct.unpack(f"<{n_samp}h", raw[: n_samp * 2])
        win = 400  # 50 ms frame at 8000 Hz
        n_frames = n_samp // win
        if n_frames < 6:
            return []
        energies = []
        for i in range(n_frames):
            seg = samples[i * win : (i + 1) * win]
            rms = math.sqrt(sum(s * s for s in seg) / float(win))
            energies.append(rms)
        # Positive half-wave onset flux
        flux = [0.0] + [max(0.0, energies[i] - energies[i - 1]) for i in range(1, n_frames)]
        peaks = []
        last_t = -min_gap
        half_w = 10
        for i in range(2, n_frames - 1):
            if flux[i] <= 220.0:
                continue
            if flux[i] < flux[i - 1] or flux[i] < flux[i + 1]:
                continue
            lo = max(0, i - half_w)
            hi = min(n_frames, i + half_w + 1)
            loc = flux[lo:hi]
            mean_v = sum(loc) / float(len(loc))
            var_v = sum((v - mean_v) ** 2 for v in loc) / float(len(loc))
            thresh = mean_v + 1.25 * math.sqrt(var_v)
            if flux[i] > max(thresh, 300.0):
                t_sec = round(i * (win / 8000.0), 2)
                if t_sec - last_t >= min_gap:
                    peaks.append(t_sec)
                    last_t = t_sec
        return peaks

    def build_preview_audio_wav(
        self, clips, bgm_path=None, bgm_volume=0.75, bgm_fade_in=0.0, bgm_fade_out=0.0, bgm_auto_duck=False
    ):
        """Rapidly mixes active V1 clip audio + BGM into a cached 44.1kHz stereo WAV for real-time sync playback."""
        has_bgm = bool(bgm_path and os.path.exists(bgm_path) and float(bgm_volume) > 0.01)
        has_clip_aud = any((not c.is_image) and c.has_audio and (not c.muted) and c.volume > 0.01 for c in (clips or []))
        if not has_bgm and not has_clip_aud:
            return None

        tot_dur = 0.0
        for idx, c in enumerate(clips or []):
            eff = c.effective_duration
            if idx == 0:
                tot_dur = eff
            else:
                tr = min(c.transition_dur, tot_dur * 0.4, eff * 0.4) if c.transition != "none" else 0.0
                tot_dur += max(0.05, eff - tr)
        if tot_dur <= 0.1:
            return None

        out_wav = os.path.join(self.work_dir(), f"preview_mix_{uuid.uuid4().hex[:8]}.wav")
        temp_wavs = []
        try:
            seg_wavs = []
            for idx, c in enumerate(clips or []):
                eff = c.effective_duration
                use_aud = (not c.is_image) and c.has_audio and (not c.muted) and c.volume > 0.01
                sw = os.path.join(self.work_dir(), f"paud_{idx}_{uuid.uuid4().hex[:5]}.wav")
                temp_wavs.append(sw)
                if use_aud:
                    raw_dur = max(0.15, c.trim_out - c.trim_in)
                    af = []
                    if c.reverse:
                        af.append("areverse")
                    af.extend(self._build_atempo_chain(c.speed))
                    if abs(c.volume - 1.0) > 0.01:
                        af.append(f"volume={c.volume:.2f}")
                    if getattr(c, "audio_fade_in", 0.0) > 0.05:
                        fi_d = min(float(c.audio_fade_in), eff * 0.45)
                        af.append(f"afade=t=in:st=0:d={fi_d:.2f}")
                    if getattr(c, "audio_fade_out", 0.0) > 0.05:
                        fo_d = min(float(c.audio_fade_out), eff * 0.45)
                        fo_st = max(0.0, eff - fo_d)
                        af.append(f"afade=t=out:st={fo_st:.2f}:d={fo_d:.2f}")
                    af.append("aresample=44100,aformat=channel_layouts=stereo")
                    cmd = [
                        FFMPEG_BIN, "-y",
                        "-ss", f"{c.trim_in:.3f}", "-t", f"{raw_dur:.3f}",
                        "-i", c.source_path, "-vn",
                        "-af", ",".join(af),
                        "-t", f"{eff:.3f}", "-ar", "44100", "-ac", "2", sw,
                    ]
                    r = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
                    if r.returncode != 0 or not os.path.exists(sw):
                        sw = self._make_silence_wav(eff)
                        temp_wavs.append(sw)
                else:
                    sw = self._make_silence_wav(eff)
                    temp_wavs.append(sw)
                seg_wavs.append(sw)

            joined_wav = os.path.join(self.work_dir(), f"paud_join_{uuid.uuid4().hex[:6]}.wav")
            temp_wavs.append(joined_wav)
            if len(seg_wavs) == 1:
                shutil.copy2(seg_wavs[0], joined_wav)
            else:
                cmd_j = [FFMPEG_BIN, "-y"]
                for s_w in seg_wavs:
                    cmd_j += ["-i", s_w]
                cat_in = "".join(f"[{i}:a]" for i in range(len(seg_wavs)))
                cmd_j += [
                    "-filter_complex", f"{cat_in}concat=n={len(seg_wavs)}:v=0:a=1[aj]",
                    "-map", "[aj]", "-ar", "44100", "-ac", "2", joined_wav,
                ]
                subprocess.run(cmd_j, capture_output=True, creationflags=CREATE_NO_WINDOW, check=True)

            if has_bgm:
                bgm_af = [f"volume={float(bgm_volume):.2f}"]
                if float(bgm_fade_in) > 0.05:
                    bfi = min(float(bgm_fade_in), tot_dur * 0.45)
                    bgm_af.append(f"afade=t=in:st=0:d={bfi:.2f}")
                if float(bgm_fade_out) > 0.05:
                    bfo = min(float(bgm_fade_out), tot_dur * 0.45)
                    bgm_af.append(f"afade=t=out:st={max(0.0, tot_dur - bfo):.2f}:d={bfo:.2f}")
                bgm_af.append("aresample=44100,aformat=channel_layouts=stereo")
                if bgm_auto_duck and has_clip_aud:
                    fc_mix = (
                        f"[0:a]asplit=2[avoice][asc];"
                        f"[1:a]{','.join(bgm_af)}[ab_raw];"
                        f"[ab_raw][asc]sidechaincompress=threshold=0.025:ratio=7:attack=18:release=320:knee=2.5[ab];"
                        f"[avoice][ab]amix=inputs=2:duration=first:dropout_transition=1[am]"
                    )
                else:
                    fc_mix = (
                        f"[1:a]{','.join(bgm_af)}[ab];"
                        f"[0:a][ab]amix=inputs=2:duration=first:dropout_transition=1[am]"
                    )
                cmd_m = [
                    FFMPEG_BIN, "-y",
                    "-i", joined_wav,
                    "-stream_loop", "-1", "-i", bgm_path,
                    "-filter_complex", fc_mix,
                    "-map", "[am]", "-t", f"{tot_dur:.3f}", "-ar", "44100", "-ac", "2", out_wav,
                ]
                subprocess.run(cmd_m, capture_output=True, creationflags=CREATE_NO_WINDOW, check=True)
            else:
                shutil.copy2(joined_wav, out_wav)
            return out_wav if os.path.exists(out_wav) else None
        except Exception:
            return None
        finally:
            for tw in temp_wavs:
                try:
                    if os.path.exists(tw):
                        os.remove(tw)
                except OSError:
                    pass

    def export_timeline(
        self,
        clips,
        output_path,
        pip_overlays=None,
        subtitle_segments=None,
        target_w=1280,
        target_h=720,
        fps=30,
        bitrate="5M",
        bgm_path=None,
        bgm_volume=0.75,
        bgm_fade_in=0.0,
        bgm_fade_out=1.2,
        audio_denoise=False,
        audio_loudnorm=False,
        bgm_auto_duck=False,
        bg_fill="black",
        progress_cb=None,
    ):
        """Full Pro Multi-Track Render Pipeline:
        Stage 1: Normalize each V1 clip with Color Grading, Motion, Speed/Reverse, Styled Subtitles, & Audio DSP
        Stage 2: Join V1 clips with real xfade + acrossfade transitions (or fast concat when hard-cut)
        Stage 3: Composite V2 Picture-in-Picture / Chroma-Key overlays at exact timeline timestamps
        Stage 4: Mix A1 clip audio + A2 BGM music + EBU R128 loudnorm, and encode MP4 / WebM / GIF / MP3!
        """
        if not clips:
            return False

        pip_overlays = pip_overlays or []
        target_w = max(2, (int(target_w) // 2) * 2)
        target_h = max(2, (int(target_h) // 2) * 2)
        ext = os.path.splitext(output_path)[1].lower()
        is_gif = ext == ".gif"
        is_webm = ext == ".webm"
        is_audio_only = ext in (".mp3", ".wav")

        seg_files = []
        seg_durations = []
        temp_files = []

        try:
            total_stages = len(clips) + 3
            # -------- Stage 1: Render individual V1 segments (with guaranteed uniform stereo 44.1kHz audio track) --------
            for idx, clip in enumerate(clips):
                if progress_cb:
                    progress_cb(int((idx / total_stages) * 70))

                seg_mp4 = os.path.join(self.work_dir(), f"v1_seg_{idx:03d}_{uuid.uuid4().hex[:6]}.mp4")
                temp_files.append(seg_mp4)

                eff_dur = clip.effective_duration
                seg_durations.append(eff_dur)
                sub_png = self.render_styled_subtitle_png(clip, target_w, target_h)
                if sub_png:
                    temp_files.append(sub_png)

                cmd = [FFMPEG_BIN, "-y"]
                video_paint_png = None
                pre_baked_video = False

                if clip.is_image:
                    # Bake Native C Retouch DSP (Skin Smooth, 8-Band HSL, Curves, Dehaze) + Hand-Drawn Paint Layer directly onto full-res image!
                    src_path = clip.source_path
                    if (
                        clip.has_color_adjustments()
                        or clip.has_paint_overlay()
                        or clip.hflip
                        or clip.rotate_deg
                    ) and NATIVE_DSP.lib is not None:
                        baked_qimg = preview_grade_qimage(QtGui.QImage(clip.source_path), clip)
                        baked_png = os.path.join(self.work_dir(), f"baked_img_{idx:03d}_{uuid.uuid4().hex[:6]}.png")
                        baked_qimg.save(baked_png, "PNG")
                        temp_files.append(baked_png)
                        src_path = baked_png
                        base_vf = self._build_clip_video_filters(clip, target_w, target_h, fps, skip_color=True, skip_geom=True, bg_fill=bg_fill)
                    else:
                        base_vf = self._build_clip_video_filters(clip, target_w, target_h, fps, bg_fill=bg_fill)
                    cmd += ["-loop", "1", "-t", f"{eff_dur:.3f}", "-i", src_path]
                else:
                    raw_dur = max(0.15, clip.trim_out - clip.trim_in)
                    if clip.has_advanced_retouch() and NATIVE_DSP.lib is not None:
                        pre_mp4 = self._pre_develop_video_frames_mp4(clip, target_w, target_h, fps, bitrate, bg_fill=bg_fill)
                        if pre_mp4:
                            temp_files.append(pre_mp4)
                            cmd += ["-i", pre_mp4]
                            base_vf = "null"
                            pre_baked_video = True
                    if not pre_baked_video:
                        base_vf = self._build_clip_video_filters(clip, target_w, target_h, fps, bg_fill=bg_fill)
                        cmd += ["-ss", f"{clip.trim_in:.3f}", "-t", f"{raw_dur:.3f}", "-i", clip.source_path]
                        if clip.has_paint_overlay():
                            video_paint_png = self._render_fitted_paint_overlay_png(clip, target_w, target_h)
                            if video_paint_png:
                                temp_files.append(video_paint_png)

                use_real_audio = (not clip.is_image) and clip.has_audio and (not clip.muted) and clip.volume > 0.01
                silence_wav = None
                if not use_real_audio:
                    silence_wav = self._make_silence_wav(eff_dur)
                    temp_files.append(silence_wav)
                    cmd += ["-i", silence_wav]
                elif pre_baked_video:
                    # Input 0 is video-only pre_mp4; add original source at input 1 for audio stream!
                    cmd += ["-ss", f"{clip.trim_in:.3f}", "-t", f"{max(0.15, clip.trim_out - clip.trim_in):.3f}", "-i", clip.source_path]

                next_in_idx = 1 if (use_real_audio and not pre_baked_video) else 2

                paint_input_idx = None
                if video_paint_png:
                    paint_input_idx = next_in_idx
                    next_in_idx += 1
                    cmd += ["-loop", "1", "-t", f"{eff_dur:.3f}", "-i", video_paint_png]

                # Onion-Skin frame-by-frame hand-drawn FX cel animation (PNG sequence at clip.anim_fps)
                anim_input_idx = None
                anim_pattern, anim_files = self._render_anim_cel_sequence(clip, target_w, target_h)
                if anim_pattern:
                    temp_files.extend(anim_files)
                    anim_input_idx = next_in_idx
                    next_in_idx += 1
                    cmd += ["-framerate", str(int(clip.anim_fps)), "-start_number", "0", "-i", anim_pattern]

                sub_input_idx = None
                if sub_png:
                    sub_input_idx = next_in_idx
                    next_in_idx += 1
                    cmd += ["-loop", "1", "-t", f"{eff_dur:.3f}", "-i", sub_png]

                fc_parts = []
                v_chain = f"[0:v]{base_vf}[v0]"
                cur_v_lbl = "[v0]"
                if paint_input_idx is not None:
                    v_chain += f";{cur_v_lbl}[{paint_input_idx}:v]overlay=0:0:shortest=1[vp]"
                    cur_v_lbl = "[vp]"
                if anim_input_idx is not None:
                    v_chain += f";{cur_v_lbl}[{anim_input_idx}:v]overlay=0:0:eof_action=pass[vcel]"
                    cur_v_lbl = "[vcel]"
                if sub_input_idx is not None:
                    v_chain += f";{cur_v_lbl}[{sub_input_idx}:v]overlay=0:0:shortest=1,format=yuv420p[vout]"
                else:
                    v_chain += f";{cur_v_lbl}format=yuv420p[vout]"
                fc_parts.append(v_chain)

                if use_real_audio:
                    aud_src = "[1:a]" if pre_baked_video else "[0:a]"
                    af = []
                    if clip.reverse:
                        af.append("areverse")
                    af.extend(self._build_atempo_chain(clip.speed))
                    if abs(clip.volume - 1.0) > 0.01:
                        af.append(f"volume={clip.volume:.2f}")
                    if getattr(clip, "audio_fade_in", 0.0) > 0.05:
                        fi_d = min(float(clip.audio_fade_in), eff_dur * 0.45)
                        af.append(f"afade=t=in:st=0:d={fi_d:.2f}")
                    if getattr(clip, "audio_fade_out", 0.0) > 0.05:
                        fo_d = min(float(clip.audio_fade_out), eff_dur * 0.45)
                        af.append(f"afade=t=out:st={max(0.0, eff_dur - fo_d):.2f}:d={fo_d:.2f}")
                    if audio_denoise:
                        af.append("afftdn")
                    af.append("aresample=44100,aformat=channel_layouts=stereo")
                    fc_parts.append(f"{aud_src}{','.join(af)}[aout]")
                else:
                    fc_parts.append("[1:a]aresample=44100,aformat=channel_layouts=stereo[aout]")

                cmd += [
                    "-filter_complex", ";".join(fc_parts),
                    "-map", "[vout]", "-map", "[aout]",
                    "-c:v", "libopenh264", "-b:v", bitrate,
                    "-c:a", "aac", "-b:a", "160k",
                    "-t", f"{eff_dur:.3f}",
                    seg_mp4,
                ]
                res = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
                if res.returncode != 0 or not os.path.exists(seg_mp4):
                    raise RuntimeError(res.stderr.decode("utf-8", errors="replace")[-500:])
                seg_files.append(seg_mp4)

            if progress_cb:
                progress_cb(75)

            # -------- Stage 2: Join V1 segments (with xfade + acrossfade transitions if any clip uses transitions!) --------
            has_xfade = len(clips) > 1 and any(c.transition != "none" for c in clips[1:])
            joined_mp4 = os.path.join(self.work_dir(), f"v1_joined_{uuid.uuid4().hex[:6]}.mp4")
            temp_files.append(joined_mp4)

            if len(seg_files) == 1:
                shutil.copy2(seg_files[0], joined_mp4)
                timeline_dur = seg_durations[0]
            elif has_xfade:
                cmd_xf = [FFMPEG_BIN, "-y"]
                for sf in seg_files:
                    cmd_xf += ["-i", sf]

                v_prev = "[0:v]"
                a_prev = "[0:a]"
                cum_dur = seg_durations[0]
                xf_filters = []

                for i in range(1, len(seg_files)):
                    tr_name = clips[i].transition
                    tr_d = clips[i].transition_dur if tr_name != "none" else 0.05
                    tr_d = min(tr_d, cum_dur * 0.45, seg_durations[i] * 0.45)
                    offset = max(0.05, cum_dur - tr_d)
                    v_out = f"[vx{i}]"
                    a_out = f"[ax{i}]"
                    ff_tr = "fade" if tr_name == "none" else tr_name
                    xf_filters.append(
                        f"{v_prev}[{i}:v]xfade=transition={ff_tr}:duration={tr_d:.3f}:offset={offset:.3f}{v_out}"
                    )
                    xf_filters.append(
                        f"{a_prev}[{i}:a]acrossfade=d={tr_d:.3f}{a_out}"
                    )
                    v_prev = v_out
                    a_prev = a_out
                    cum_dur = offset + seg_durations[i]

                timeline_dur = cum_dur
                cmd_xf += [
                    "-filter_complex", ";".join(xf_filters),
                    "-map", v_prev, "-map", a_prev,
                    "-c:v", "libopenh264", "-b:v", bitrate,
                    "-c:a", "aac", "-b:a", "160k",
                    joined_mp4,
                ]
                res_xf = subprocess.run(cmd_xf, capture_output=True, creationflags=CREATE_NO_WINDOW)
                if res_xf.returncode != 0 or not os.path.exists(joined_mp4):
                    raise RuntimeError(res_xf.stderr.decode("utf-8", errors="replace")[-500:])
            else:
                concat_txt = os.path.join(self.work_dir(), f"concat_{uuid.uuid4().hex[:6]}.txt")
                temp_files.append(concat_txt)
                with open(concat_txt, "w", encoding="utf-8") as f:
                    for sf in seg_files:
                        safe_p = sf.replace("\\", "/").replace("'", "'\\''")
                        f.write(f"file '{safe_p}'\n")
                subprocess.run(
                    [FFMPEG_BIN, "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", joined_mp4],
                    capture_output=True, creationflags=CREATE_NO_WINDOW, check=True,
                )
                timeline_dur = sum(seg_durations)

            if progress_cb:
                progress_cb(86)

            # -------- Stage 3: Composite V2 Picture-in-Picture / Chroma-Key Overlays --------
            pip_ready_mp4 = joined_mp4
            if pip_overlays and not is_audio_only:
                pip_out = os.path.join(self.work_dir(), f"v2_pip_{uuid.uuid4().hex[:6]}.mp4")
                temp_files.append(pip_out)
                cmd_pip = [FFMPEG_BIN, "-y", "-i", joined_mp4]
                fc_pip = []
                cur_v = "[0:v]"

                for idx, pip in enumerate(pip_overlays):
                    in_idx = idx + 1
                    anim = getattr(pip, "keyframe_anim", "none") or "none"
                    pw = max(32, int(round(target_w * (pip.scale_pct / 100.0) / 2)) * 2)
                    ph = None
                    src_q = QtGui.QImage()
                    if pip.is_image:
                        src_q = QtGui.QImage(pip.source_path)
                        if not src_q.isNull():
                            ph = max(2, int(round(pw * src_q.height() / max(1, src_q.width()) / 2)) * 2)
                    t0 = pip.start_time
                    t1 = pip.start_time + pip.duration
                    pad_x = pad_y = 0

                    if anim == "custom":
                        # Smooth Start -> End Keyframe interpolation for X, Y, Scale & Opacity
                        avg_sc = 0.5 * (float(pip.kf_start_scale) + float(pip.kf_end_scale))
                        pw = max(32, int(round(pw * avg_sc / 2.0)) * 2)
                        if not src_q.isNull():
                            ph = max(2, int(round(pw * src_q.height() / max(1, src_q.width()) / 2)) * 2)
                        if pip.is_image:
                            cmd_pip += ["-loop", "1", "-t", f"{timeline_dur:.3f}", "-i", pip.source_path]
                        else:
                            cmd_pip += ["-stream_loop", "-1", "-t", f"{timeline_dur:.3f}", "-i", pip.source_path]
                        p_chain = [f"scale={pw}:{ph}" if ph else f"scale={pw}:-2"]
                        if pip.chroma_key == "green":
                            p_chain.append("colorkey=0x00FF00:0.28:0.12")
                        elif pip.chroma_key == "white":
                            p_chain.append("colorkey=0xFFFFFF:0.16:0.08")
                        avg_op = max(0.05, min(1.0, 0.5 * (float(pip.kf_start_opacity) + float(pip.kf_end_opacity))))
                        if avg_op < 0.99:
                            p_chain.append(f"format=rgba,colorchannelmixer=aa={avg_op:.2f}")
                        wv = str(pw) if ph else "w"
                        hv = str(ph) if ph else "h"
                        u_e = f"min(1,max(0,(t-{t0:.3f})/{max(0.05, float(pip.duration)):.3f}))"
                        sx_e = f"({float(pip.kf_start_x):.3f}+({float(pip.kf_end_x) - float(pip.kf_start_x):.3f})*{u_e})"
                        sy_e = f"({float(pip.kf_start_y):.3f}+({float(pip.kf_end_y) - float(pip.kf_start_y):.3f})*{u_e})"
                        x_expr = f"W*{sx_e}-({wv})/2"
                        y_expr = f"H*{sy_e}-({hv})/2"
                    else:
                        if anim == "zoom_pop" and ph is not None:
                            seq_pattern, seq_files, box_w, box_h = self._render_pip_pop_sequence(src_q, pw, ph, fps)
                            temp_files.extend(seq_files)
                            cmd_pip += ["-framerate", str(int(fps)), "-start_number", "0", "-i", seq_pattern]
                            p_chain = [f"setpts=PTS+{t0:.3f}/TB"]
                            pad_x = (box_w - pw) // 2
                            pad_y = (box_h - ph) // 2
                        else:
                            if pip.is_image:
                                cmd_pip += ["-loop", "1", "-t", f"{timeline_dur:.3f}", "-i", pip.source_path]
                            else:
                                cmd_pip += ["-stream_loop", "-1", "-t", f"{timeline_dur:.3f}", "-i", pip.source_path]
                            p_chain = [f"scale={pw}:{ph}" if ph else f"scale={pw}:-2"]

                        if pip.chroma_key == "green":
                            p_chain.append("colorkey=0x00FF00:0.28:0.12")
                        elif pip.chroma_key == "white":
                            p_chain.append("colorkey=0xFFFFFF:0.16:0.08")

                        wv = str(pw) if ph else "w"
                        hv = str(ph) if ph else "h"
                        pcx = getattr(pip, "custom_x", None)
                        pcy = getattr(pip, "custom_y", None)
                        if pcx is not None and pcy is not None:
                            bx = f"(W*{float(pcx):.4f}-({wv})/2)"
                            by = f"(H*{float(pcy):.4f}-({hv})/2)"
                        else:
                            bx, by = {
                                "br": (f"W-{wv}-28", f"H-{hv}-28"),
                                "tr": (f"W-{wv}-28", "28"),
                                "tl": ("28", "28"),
                                "center": (f"(W-{wv})/2", f"(H-{hv})/2"),
                            }.get(pip.position, (f"W-{wv}-28", f"H-{hv}-28"))
                        dx_e, dy_e = pip_keyframe_ffmpeg_exprs(anim, t0)
                        x_expr = f"{bx}+({dx_e})-{pad_x}"
                        y_expr = f"{by}+({dy_e})-{pad_y}"

                    p_lbl = f"[pip{idx}]"
                    v_next = f"[vpip{idx}]"
                    fc_pip.append(f"[{in_idx}:v]{','.join(p_chain)}{p_lbl}")
                    fc_pip.append(
                        f"{cur_v}{p_lbl}overlay=x='{x_expr}':y='{y_expr}':"
                        f"enable='between(t,{t0:.3f},{t1:.3f})',format=yuv420p{v_next}"
                    )
                    cur_v = v_next

                cmd_pip += [
                    "-filter_complex", ";".join(fc_pip),
                    "-map", cur_v, "-map", "0:a",
                    "-c:v", "libopenh264", "-b:v", bitrate,
                    "-c:a", "copy",
                    "-t", f"{timeline_dur:.3f}",
                    pip_out,
                ]
                res_p = subprocess.run(cmd_pip, capture_output=True, creationflags=CREATE_NO_WINDOW)
                self.last_pip_stage_ok = bool(res_p.returncode == 0 and os.path.exists(pip_out))
                if self.last_pip_stage_ok:
                    pip_ready_mp4 = pip_out
                else:
                    self.last_pip_stage_error = res_p.stderr.decode("utf-8", errors="replace")[-600:]

            # -------- Stage 3.5: Composite T1 Independent Subtitle Track Segments --------
            subtitle_segments = [s for s in (subtitle_segments or []) if (s.text or "").strip()]
            if subtitle_segments and not is_audio_only:
                t1_out = os.path.join(self.work_dir(), f"t1_subs_{uuid.uuid4().hex[:6]}.mp4")
                temp_files.append(t1_out)
                cmd_t1 = [FFMPEG_BIN, "-y", "-i", pip_ready_mp4]
                fc_t1 = []
                cur_v = "[0:v]"
                in_i = 1
                for idx, seg in enumerate(subtitle_segments):
                    spng = self.render_t1_subtitle_png(seg, target_w, target_h)
                    if not spng:
                        continue
                    temp_files.append(spng)
                    cmd_t1 += ["-loop", "1", "-t", f"{timeline_dur:.3f}", "-i", spng]
                    t0 = max(0.0, float(seg.start_time))
                    t1 = t0 + max(0.25, float(seg.duration))
                    v_next = f"[vt1_{idx}]"
                    fc_t1.append(
                        f"{cur_v}[{in_i}:v]overlay=0:0:enable='between(t,{t0:.3f},{t1:.3f})',format=yuv420p{v_next}"
                    )
                    cur_v = v_next
                    in_i += 1
                if fc_t1:
                    cmd_t1 += [
                        "-filter_complex", ";".join(fc_t1),
                        "-map", cur_v, "-map", "0:a",
                        "-c:v", "libopenh264", "-b:v", bitrate,
                        "-c:a", "copy",
                        "-t", f"{timeline_dur:.3f}",
                        t1_out,
                    ]
                    res_t1 = subprocess.run(cmd_t1, capture_output=True, creationflags=CREATE_NO_WINDOW)
                    if res_t1.returncode == 0 and os.path.exists(t1_out):
                        pip_ready_mp4 = t1_out

            if progress_cb:
                progress_cb(93)

            # -------- Stage 4: Final BGM Audio Mixing, Loudnorm & Target Container Encoding --------
            if is_gif:
                pal_png = os.path.join(self.work_dir(), f"pal_{uuid.uuid4().hex[:6]}.png")
                temp_files.append(pal_png)
                gif_w = min(640, target_w)
                subprocess.run(
                    [FFMPEG_BIN, "-y", "-i", pip_ready_mp4, "-vf", f"fps=15,scale={gif_w}:-1:flags=lanczos,palettegen", pal_png],
                    capture_output=True, creationflags=CREATE_NO_WINDOW, check=True,
                )
                subprocess.run(
                    [
                        FFMPEG_BIN, "-y", "-i", pip_ready_mp4, "-i", pal_png,
                        "-lavfi", f"fps=15,scale={gif_w}:-1:flags=lanczos[x];[x][1:v]paletteuse",
                        output_path,
                    ],
                    capture_output=True, creationflags=CREATE_NO_WINDOW, check=True,
                )
            elif is_audio_only:
                acodec = "libmp3lame" if ext == ".mp3" else "pcm_s16le"
                subprocess.run(
                    [FFMPEG_BIN, "-y", "-i", pip_ready_mp4, "-vn", "-c:a", acodec, output_path],
                    capture_output=True, creationflags=CREATE_NO_WINDOW, check=True,
                )
            elif (bgm_path and os.path.exists(bgm_path)) or audio_loudnorm or is_webm:
                cmd_fin = [FFMPEG_BIN, "-y", "-i", pip_ready_mp4]
                af_fin = []
                if bgm_path and os.path.exists(bgm_path):
                    cmd_fin += ["-stream_loop", "-1", "-i", bgm_path]
                    bgm_af = [f"volume={float(bgm_volume):.2f}"]
                    if float(bgm_fade_in) > 0.05:
                        bfi = min(float(bgm_fade_in), timeline_dur * 0.45)
                        bgm_af.append(f"afade=t=in:st=0:d={bfi:.2f}")
                    if float(bgm_fade_out) > 0.05:
                        bfo = min(float(bgm_fade_out), timeline_dur * 0.45)
                        bgm_af.append(f"afade=t=out:st={max(0.0, timeline_dur - bfo):.2f}:d={bfo:.2f}")
                    bgm_af.append("aresample=44100,aformat=channel_layouts=stereo")
                    ln_tail = ",loudnorm" if audio_loudnorm else ""
                    has_v1_voice = any((not c.is_image) and c.has_audio and (not c.muted) and c.volume > 0.01 for c in clips)
                    if bgm_auto_duck and has_v1_voice:
                        fc_aud = (
                            f"[0:a]asplit=2[avoice][asc];"
                            f"[1:a]{','.join(bgm_af)}[abgm_raw];"
                            f"[abgm_raw][asc]sidechaincompress=threshold=0.025:ratio=7:attack=18:release=320:knee=2.5[abgm];"
                            f"[avoice][abgm]amix=inputs=2:duration=first:dropout_transition=1{ln_tail}[amixed]"
                        )
                    else:
                        fc_aud = (
                            f"[1:a]{','.join(bgm_af)}[abgm];"
                            f"[0:a][abgm]amix=inputs=2:duration=first:dropout_transition=1{ln_tail}[amixed]"
                        )
                    cmd_fin += ["-filter_complex", fc_aud, "-map", "0:v:0", "-map", "[amixed]"]
                else:
                    if audio_loudnorm:
                        af_fin.append("loudnorm")
                    if af_fin:
                        cmd_fin += ["-af", ",".join(af_fin)]
                    cmd_fin += ["-map", "0:v:0", "-map", "0:a:0"]

                if is_webm:
                    cmd_fin += ["-c:v", "libvpx-vp9", "-b:v", bitrate, "-c:a", "libopus"]
                else:
                    cmd_fin += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]
                cmd_fin += ["-t", f"{timeline_dur:.3f}", output_path]
                subprocess.run(cmd_fin, capture_output=True, creationflags=CREATE_NO_WINDOW, check=True)
            else:
                shutil.copy2(pip_ready_mp4, output_path)

            if progress_cb:
                progress_cb(100)
            return os.path.exists(output_path)
        finally:
            for tf in temp_files:
                try:
                    if os.path.isdir(tf):
                        shutil.rmtree(tf, ignore_errors=True)
                    elif os.path.exists(tf):
                        os.remove(tf)
                except OSError:
                    pass

    def _make_silence_wav(self, duration_sec):
        import wave
        wav_path = os.path.join(self.work_dir(), f"sil_{uuid.uuid4().hex[:8]}.wav")
        rate = 22050
        nframes = max(2205, int(round(duration_sec * rate)))
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(b"\x00\x00\x00\x00" * nframes)
        return wav_path
