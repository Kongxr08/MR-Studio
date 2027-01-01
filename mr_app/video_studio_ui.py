import ctypes
import json
import math
import os
import time
import uuid
from PyQt5 import QtCore, QtGui, QtWidgets
from .engine import MRBrushEngine
from .i18n import STRINGS
from .retouch_engine import (
    BRUSH_MODE_MAP,
    HSL_BANDS,
    NATIVE_DSP,
    RetouchParams,
    load_cube_lut_file,
    load_user_retouch_presets,
)
from .video_engine import (
    FILTER_PRESETS,
    MOTION_PRESETS,
    PIP_KEYFRAME_ANIMS,
    PIP_POSITIONS,
    SUB_STYLE_PRESETS,
    TRANSITION_PRESETS,
    MRAudioPreviewPlayer,
    MRVideoEngine,
    PiPOverlayItem,
    SubtitleSegmentItem,
    VideoClipItem,
    parse_srt_file,
    pip_custom_keyframe_state,
    pip_keyframe_offsets,
    preview_grade_qimage,
    transform_raw_frame_qimage,
    write_srt_file,
)
from .video_timeline import MultiTrackTimelineWidget
from .async_workers import (
    GLOBAL_FRAME_CACHE,
    MRAudioPreviewWarmThread,
    MRClipPrewarmThread,
    MRLatestScrubFrameWorker,
    MRVideoExportThread,
)


def _apply_preview_chroma_key(src_img, key_mode):
    """Fast cached chroma-key preview for V2 PiP overlays on the monitor."""
    if src_img is None or src_img.isNull() or key_mode not in ("green", "white"):
        return src_img
    small = (
        src_img.scaledToWidth(320, QtCore.Qt.SmoothTransformation)
        if src_img.width() > 320
        else src_img.copy()
    )
    rgba = small.convertToFormat(QtGui.QImage.Format_ARGB32)
    w, h = rgba.width(), rgba.height()
    ptr = rgba.bits()
    ptr.setsize(rgba.byteCount())
    buf = bytearray(ptr)
    if key_mode == "green":
        for i in range(0, len(buf), 4):
            b, g, r = buf[i], buf[i + 1], buf[i + 2]
            if g > 105 and g > r * 1.35 and g > b * 1.35:
                buf[i + 3] = 0
    elif key_mode == "white":
        for i in range(0, len(buf), 4):
            b, g, r = buf[i], buf[i + 1], buf[i + 2]
            if r > 228 and g > 228 and b > 228:
                buf[i + 3] = 0
    out = QtGui.QImage(bytes(buf), w, h, rgba.bytesPerLine(), QtGui.QImage.Format_ARGB32)
    return out.copy()


class VideoMonitorWidget(QtWidgets.QWidget):
    """Interactive Broadcast NLE Monitor & Direct Draw/Retouch Canvas!
    Modes:
    - 'preview': Standard NLE playback + Ken Burns motion + V2 PiP + Subtitles + Split Before/After
    - 'draw':    Paint directly onto the active clip's transparent hand-drawn layer (G-Pen, Pencil, Cel, Airbrush, Eraser)
    - 'retouch': Sculpt & heal directly on the active clip (Spot Heal, Liquify Push/Bloat/Slim, Dodge, Burn, Bokeh Blur)
    """

    paintStrokeStarted = QtCore.pyqtSignal()
    paintStrokeUpdated = QtCore.pyqtSignal()
    paintStrokeFinished = QtCore.pyqtSignal()

    retouchStrokeStep = QtCore.pyqtSignal(str, QtCore.QPointF, QtCore.QPointF, float, float, bool)
    retouchStrokeFinished = QtCore.pyqtSignal()

    overlayDragStarted = QtCore.pyqtSignal()
    overlayManipulated = QtCore.pyqtSignal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(240)
        self.setMouseTracking(True)
        self.brush_engine = MRBrushEngine()

        self.interaction_mode = "preview"  # "preview", "draw", "retouch"
        self.draw_tool = "gpen"            # "gpen", "pencil", "cel", "airbrush", "eraser"
        self.draw_color = QtGui.QColor("#FF4D5E")
        self.draw_size = 10.0
        self.draw_opacity = 1.0

        self.retouch_tool = "heal"         # "heal", "liq_push", "liq_bloat", "liq_pucker", "dodge", "burn", "blur"
        self.retouch_size = 36.0
        self.retouch_strength = 0.78

        self._raw_frame = QtGui.QImage()
        self._frame = QtGui.QImage()
        self._active_clip = None
        self._clip_progress = 0.0
        self._pip_renders = []
        self._t1_subs = []
        self._show_safe_grid = False
        self._empty_hint = ""

        # Split Before/After comparison on monitor
        self.split_compare = False
        self.split_ratio = 0.50
        self._dragging_split = False
        self.before_label = "原图 BEFORE"
        self.after_label = "精修后 AFTER"

        self._last_dest = QtCore.QRect()
        self._hover_pos = QtCore.QPointF(-999, -999)
        self._drawing_active = False
        self._retouching_active = False
        self._last_paint_pt = QtCore.QPointF()
        self._last_press = 0.85
        self._last_norm_pt = QtCore.QPointF()

        # Onion-Skin frame-by-frame cel animation + V2 keyframe timing + Direct PiP/Subtitle monitor manipulation
        self.onion_enabled = False
        self.cel_idx = 0
        self.cel_total = 1
        self._global_time = 0.0
        self._tint_cache = {}
        self._drawn_pips = []
        self._drawn_subs = []
        self._drag_overlay_kind = None
        self._drag_overlay_obj = None
        self._drag_overlay_offset = QtCore.QPointF()
        self._drag_pip_start_scale = 35
        self._drag_pip_start_pos = QtCore.QPointF()
        self.bg_fill_mode = "black"
        self.target_aspect = (1920, 1080)
        self._blur_bg_cache = (0, (0, 0), QtGui.QImage())

    def _tinted_cel(self, cel, hex_c):
        key = (cel.cacheKey(), hex_c)
        hit = self._tint_cache.get(key)
        if hit is not None:
            return hit
        if len(self._tint_cache) > 12:
            self._tint_cache.clear()
        t = cel.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
        qp = QtGui.QPainter(t)
        qp.setCompositionMode(QtGui.QPainter.CompositionMode_SourceIn)
        qp.fillRect(t.rect(), QtGui.QColor(hex_c))
        qp.end()
        self._tint_cache[key] = t
        return t

    def _draw_target_img(self):
        if self.onion_enabled:
            return self._active_clip.ensure_anim_cel(self.cel_idx)
        return self._active_clip.ensure_paint_layer()

    def set_interaction_mode(self, mode):
        self.interaction_mode = mode
        if mode in ("draw", "retouch"):
            self.setCursor(QtCore.Qt.CrossCursor)
        else:
            self.unsetCursor()
        self.update()

    def set_safe_grid(self, enabled):
        self._show_safe_grid = bool(enabled)
        self.update()

    def set_split_compare(self, enabled):
        self.split_compare = bool(enabled)
        self.update()

    def set_canvas_output_spec(self, target_w, target_h, bg_fill_mode="black"):
        self.target_aspect = (max(2, int(target_w)), max(2, int(target_h)))
        self.bg_fill_mode = bg_fill_mode or "black"
        self.update()

    def _get_frosted_backdrop_qimage(self):
        if self._frame is None or self._frame.isNull():
            return QtGui.QImage()
        tw_a, th_a = self.target_aspect
        ck = self._frame.cacheKey()
        if self._blur_bg_cache[0] == ck and self._blur_bg_cache[1] == (tw_a, th_a):
            return self._blur_bg_cache[2]
        # Fast smooth multi-stage downscale + cover-crop produces a silky frosted-glass blur in <0.12ms!
        bw = 56 if tw_a >= th_a else max(28, int(round(56 * tw_a / max(1, th_a))))
        bh = max(28, int(round(bw * th_a / max(1, tw_a))))
        tiny = self._frame.scaled(bw, bh, QtCore.Qt.KeepAspectRatioByExpanding, QtCore.Qt.SmoothTransformation)
        ox = max(0, (tiny.width() - bw) // 2)
        oy = max(0, (tiny.height() - bh) // 2)
        cropped = tiny.copy(ox, oy, bw, bh).scaled(
            max(14, bw // 2), max(14, bh // 2), QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation
        ).scaled(bw, bh, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
        qp = QtGui.QPainter(cropped)
        qp.fillRect(cropped.rect(), QtGui.QColor(10, 14, 22, 82))
        qp.end()
        self._blur_bg_cache = (ck, (tw_a, th_a), cropped)
        return cropped

    def set_monitor_state(self, graded_qimg, raw_qimg=None, clip=None, clip_progress=0.0, pip_renders=None, global_time=None, t1_subs=None):
        self._frame = graded_qimg if graded_qimg is not None else QtGui.QImage()
        self._raw_frame = raw_qimg if (raw_qimg is not None and not raw_qimg.isNull()) else self._frame
        self._active_clip = clip
        self._clip_progress = max(0.0, min(1.0, float(clip_progress)))
        self._pip_renders = pip_renders or []
        self._t1_subs = t1_subs or []
        if global_time is not None:
            self._global_time = float(global_time)
        self.update()

    def set_empty_hint(self, text):
        self._empty_hint = text
        self.update()

    def current_frame(self):
        return self._frame

    def _compute_canvas_and_dest_rects(self):
        margin = 10
        avail = self.rect().adjusted(margin, margin, -margin, -margin)
        if self._frame is None or self._frame.isNull():
            return QtCore.QRect(), QtCore.QRect()
        fw, fh = self._frame.width(), self._frame.height()
        if self.bg_fill_mode == "blur" and self.interaction_mode == "preview":
            tw_a, th_a = self.target_aspect
            c_sc = min(avail.width() / max(1, tw_a), avail.height() / max(1, th_a))
            cw = max(2, int(round(tw_a * c_sc)))
            ch = max(2, int(round(th_a * c_sc)))
            cx = avail.left() + (avail.width() - cw) // 2
            cy = avail.top() + (avail.height() - ch) // 2
            canvas_r = QtCore.QRect(cx, cy, cw, ch)
            f_sc = min(cw / max(1, fw), ch / max(1, fh))
            dw = max(2, int(round(fw * f_sc)))
            dh = max(2, int(round(fh * f_sc)))
            dx = cx + (cw - dw) // 2
            dy = cy + (ch - dh) // 2
            return canvas_r, QtCore.QRect(dx, dy, dw, dh)
        scale = min(avail.width() / max(1, fw), avail.height() / max(1, fh))
        dw = max(2, int(round(fw * scale)))
        dh = max(2, int(round(fh * scale)))
        dx = avail.left() + (avail.width() - dw) // 2
        dy = avail.top() + (avail.height() - dh) // 2
        fg_r = QtCore.QRect(dx, dy, dw, dh)
        return fg_r, fg_r

    def _compute_dest_rect(self):
        return self._compute_canvas_and_dest_rects()[1]

    def _screen_to_norm(self, pos):
        d = self._last_dest
        if d.isEmpty():
            return QtCore.QPointF(0.5, 0.5)
        nx = max(0.0, min(1.0, (pos.x() - d.left()) / max(1.0, float(d.width()))))
        ny = max(0.0, min(1.0, (pos.y() - d.top()) / max(1.0, float(d.height()))))
        return QtCore.QPointF(nx, ny)

    def _screen_to_paint_pt(self, pos, paint_img):
        npt = self._screen_to_norm(pos)
        return QtCore.QPointF(npt.x() * paint_img.width(), npt.y() * paint_img.height())

    def paintEvent(self, event):
        self._drawn_pips = []
        self._drawn_subs = []
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

        p.fillRect(self.rect(), QtGui.QColor("#0E1117"))
        margin = 10
        avail = self.rect().adjusted(margin, margin, -margin, -margin)

        if self._frame is None or self._frame.isNull():
            self._last_dest = QtCore.QRect()
            p.setPen(QtGui.QPen(QtGui.QColor("#252E3F"), 1.5, QtCore.Qt.DashLine))
            p.drawRoundedRect(QtCore.QRectF(avail), 10.0, 10.0)
            p.setPen(QtGui.QColor("#6E7E97"))
            f = p.font()
            f.setPointSize(10)
            p.setFont(f)
            p.drawText(avail, QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, self._empty_hint)
            p.end()
            return

        canvas_r, dest = self._compute_canvas_and_dest_rects()
        self._last_dest = dest
        dx, dy, dw, dh = dest.x(), dest.y(), dest.width(), dest.height()

        # Drop shadow
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 135))
        p.drawRoundedRect(QtCore.QRectF(canvas_r.adjusted(2, 4, 5, 7)), 4.0, 4.0)

        # Frosted-Glass Blurred Aspect Backdrop wings when bg_fill_mode == "blur"
        if canvas_r != dest and self.bg_fill_mode == "blur":
            frost = self._get_frosted_backdrop_qimage()
            if not frost.isNull():
                p.drawImage(canvas_r, frost)
                p.setPen(QtGui.QPen(QtGui.QColor("#2A3446"), 1.0))
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawRect(canvas_r)

        p.save()
        p.setClipRect(dest)

        # Keep frame steady 1:1 while actively painting/retouching on monitor so strokes align pixel-for-pixel!
        use_motion = (self.interaction_mode == "preview") and (not self.split_compare)
        motion = (self._active_clip.motion if (self._active_clip and use_motion) else "none")
        prog = self._clip_progress

        def _draw_fitted_img(qimg):
            if motion == "zoom_in":
                z = 1.0 + 0.18 * prog
                zw, zh = dw * z, dh * z
                p.drawImage(QtCore.QRectF(dx - (zw - dw) * 0.5, dy - (zh - dh) * 0.5, zw, zh), qimg)
            elif motion == "zoom_out":
                z = 1.18 - 0.18 * prog
                zw, zh = dw * z, dh * z
                p.drawImage(QtCore.QRectF(dx - (zw - dw) * 0.5, dy - (zh - dh) * 0.5, zw, zh), qimg)
            elif motion == "pan_lr":
                z = 1.16
                zw, zh = dw * z, dh * z
                ox = -(zw - dw) * prog
                p.drawImage(QtCore.QRectF(dx + ox, dy - (zh - dh) * 0.5, zw, zh), qimg)
            elif motion == "pan_tb":
                z = 1.18
                zw, zh = dw * z, dh * z
                oy = -(zh - dh) * prog
                p.drawImage(QtCore.QRectF(dx - (zw - dw) * 0.5, dy + oy, zw, zh), qimg)
            else:
                p.drawImage(dest, qimg)

        if self.split_compare and not self._raw_frame.isNull():
            split_x = dest.left() + dest.width() * self.split_ratio
            p.save()
            p.setClipRect(QtCore.QRectF(dest.left(), dest.top(), split_x - dest.left(), dest.height()))
            p.drawImage(dest, self._raw_frame)
            p.restore()

            p.save()
            p.setClipRect(QtCore.QRectF(split_x, dest.top(), dest.right() - split_x, dest.height()))
            p.drawImage(dest, self._frame)
            p.restore()

            p.setPen(QtGui.QPen(QtGui.QColor("#FFFFFF"), 2.0))
            p.drawLine(QtCore.QPointF(split_x, dest.top()), QtCore.QPointF(split_x, dest.bottom()))
            hy = dest.top() + dest.height() * 0.80
            p.setPen(QtGui.QPen(QtGui.QColor("#11161F"), 1.5))
            p.setBrush(QtGui.QColor("#F4F8FF"))
            p.drawEllipse(QtCore.QPointF(split_x, hy), 13.0, 13.0)
            f_sp = QtGui.QFont("Segoe UI Symbol", 7)
            f_sp.setBold(True)
            p.setFont(f_sp)
            p.setPen(QtGui.QColor("#162338"))
            p.drawText(QtCore.QRectF(split_x - 13, hy - 13, 26, 26), QtCore.Qt.AlignCenter, "◀▶")
        else:
            _draw_fitted_img(self._frame)
            # Classic animation-desk Onion Skin: previous cel ghost (red) + next cel ghost (green)
            if self.interaction_mode == "draw" and self.onion_enabled and self._active_clip is not None:
                for off, tint, op in ((-1, "#FF4D6A", 0.36), (1, "#33E07A", 0.28)):
                    ghost = self._active_clip.anim_cels.get(self.cel_idx + off)
                    if ghost is not None and not ghost.isNull():
                        p.setOpacity(op)
                        p.drawImage(dest, self._tinted_cel(ghost, tint))
                        p.setOpacity(1.0)

        # Draw active V2 Picture-in-Picture / Cutout overlays (with live preset OR custom start->end keyframe motion!)
        for pip_img, pip_item, is_sel in self._pip_renders:
            if pip_img is None or pip_img.isNull():
                continue
            pw = max(24, int(round(dw * (pip_item.scale_pct / 100.0))))
            ph = max(24, int(round(pw * pip_img.height() / max(1, pip_img.width()))))
            te = self._global_time - pip_item.start_time
            anim_id = getattr(pip_item, "keyframe_anim", "none")
            if anim_id == "custom":
                nx, ny, ksc, kop = pip_custom_keyframe_state(pip_item, te)
                sw, sh = pw * ksc, ph * ksc
                cx_p = dest.left() + dw * nx
                cy_p = dest.top() + dh * ny
                pip_rect = QtCore.QRectF(cx_p - sw * 0.5, cy_p - sh * 0.5, sw, sh)
                p.save()
                p.setOpacity(kop)
                p.drawImage(pip_rect, pip_img)
                p.restore()
            else:
                pad = max(10, int(round(dw * 0.025)))
                pcx = getattr(pip_item, "custom_x", None)
                pcy = getattr(pip_item, "custom_y", None)
                if pcx is not None and pcy is not None:
                    px = dest.left() + dw * float(pcx) - pw * 0.5
                    py = dest.top() + dh * float(pcy) - ph * 0.5
                elif pip_item.position == "tr":
                    px, py = dest.right() - pw - pad, dest.top() + pad
                elif pip_item.position == "tl":
                    px, py = dest.left() + pad, dest.top() + pad
                elif pip_item.position == "center":
                    px, py = dest.center().x() - pw // 2, dest.center().y() - ph // 2
                else:
                    px, py = dest.right() - pw - pad, dest.bottom() - ph - pad
                kdx, kdy, ksc = pip_keyframe_offsets(anim_id, te, dw, dh)
                sw, sh = pw * ksc, ph * ksc
                pip_rect = QtCore.QRectF(px + kdx + (pw - sw) * 0.5, py + kdy + (ph - sh) * 0.5, sw, sh)
                p.drawImage(pip_rect, pip_img)
            self._drawn_pips.append((pip_item, QtCore.QRectF(pip_rect)))
            if is_sel or (self.interaction_mode == "preview" and pip_rect.contains(self._hover_pos)):
                p.setPen(QtGui.QPen(QtGui.QColor("#C28BFF"), 1.8, QtCore.Qt.DashLine))
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawRect(pip_rect)
                # Bottom-right resize grip handle
                p.setPen(QtGui.QPen(QtGui.QColor("#141022"), 1.2))
                p.setBrush(QtGui.QColor("#E9D6FF"))
                p.drawRect(QtCore.QRectF(pip_rect.right() - 4.5, pip_rect.bottom() - 4.5, 9.0, 9.0))

        # Draw live styled stroked subtitles (Clip subtitle + Independent T1 Subtitle Track segments)
        sub_objs = []
        clip = self._active_clip
        if clip is not None and (clip.subtitle or "").strip():
            sub_objs.append((
                clip,
                clip.subtitle.strip(), clip.sub_size, clip.sub_pos, clip.sub_box,
                clip.sub_stroke, clip.sub_color,
                getattr(clip, "sub_stroke_color", "#0B0E14"),
                getattr(clip, "sub_shadow", True),
                getattr(clip, "sub_style", "classic"),
            ))
        for seg in self._t1_subs:
            if (seg.text or "").strip():
                sub_objs.append((
                    seg,
                    seg.text.strip(), seg.sub_size, seg.sub_pos, seg.sub_box,
                    seg.sub_stroke, seg.sub_color,
                    getattr(seg, "sub_stroke_color", "#0B0E14"),
                    getattr(seg, "sub_shadow", True),
                    getattr(seg, "sub_style", "classic"),
                ))

        for sub_ref, txt, s_sz, s_pos, s_box, s_stroke, s_col, s_scol, s_shadow, s_style in sub_objs:
            scale_f = dh / 720.0
            px_sz = max(13, int(round(s_sz * scale_f)))
            sf = QtGui.QFont("Microsoft YaHei UI", 10)
            sf.setPixelSize(px_sz)
            sf.setWeight(QtGui.QFont.Bold)
            p.setFont(sf)
            fm = QtGui.QFontMetrics(sf)
            tw = fm.horizontalAdvance(txt)
            if tw > dw * 0.88 and tw > 10:
                px_sz = max(11, int(px_sz * (dw * 0.88) / tw))
                sf.setPixelSize(px_sz)
                p.setFont(sf)
                fm = QtGui.QFontMetrics(sf)
                tw = fm.horizontalAdvance(txt)
            th = fm.height()

            scx = getattr(sub_ref, "sub_custom_x", None)
            scy = getattr(sub_ref, "sub_custom_y", None)
            if scx is not None and scy is not None:
                cx = dest.left() + max(tw * 0.5 + 14.0, min(dw - tw * 0.5 - 14.0, dw * float(scx)))
                cy = dest.top() + max(th * 0.6 + 8.0, min(dh - th * 0.6 - 8.0, dh * float(scy)))
            else:
                cx = dest.center().x()
                if s_pos == "top":
                    cy = dest.top() + max(th + 14.0, dh * 0.11)
                elif s_pos == "center":
                    cy = dest.center().y()
                else:
                    cy = dest.bottom() - max(th * 0.7 + 12.0, dh * 0.085)

            pill = QtCore.QRectF(cx - tw / 2.0 - 14.0, cy - th / 2.0 - 5.0, tw + 28.0, th + 10.0)
            self._drawn_subs.append((sub_ref, QtCore.QRectF(pill)))
            if s_box:
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(10, 13, 20, 178))
                p.drawRoundedRect(pill, 6.0, 6.0)
            if self.interaction_mode == "preview" and (self._drag_overlay_obj is sub_ref or pill.contains(self._hover_pos)):
                p.setPen(QtGui.QPen(QtGui.QColor("#5CE1FF"), 1.3, QtCore.Qt.DashLine))
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawRoundedRect(pill.adjusted(-1, -1, 1, 1), 6.0, 6.0)

            path = QtGui.QPainterPath()
            tx = cx - tw / 2.0
            ty = cy + fm.ascent() - th / 2.0
            path.addText(QtCore.QPointF(tx, ty), sf, txt)
            if s_shadow:
                sh_o = max(1.5, 2.6 * scale_f)
                p.fillPath(path.translated(sh_o, sh_o), QtGui.QBrush(QtGui.QColor(0, 0, 0, 165)))
            if s_style == "neon":
                p.strokePath(
                    path,
                    QtGui.QPen(QtGui.QColor(56, 228, 255, 115), max(3.5, 8.0 * scale_f), QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin),
                )
            if s_stroke > 0:
                sw_p = max(1.2, s_stroke * 1.5 * scale_f)
                p.strokePath(
                    path,
                    QtGui.QPen(QtGui.QColor(s_scol or "#0B0E14"), sw_p, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin),
                )
            p.fillPath(path, QtGui.QBrush(QtGui.QColor(s_col or "#FFFFFF")))

        # Optional Broadcast Rule-of-Thirds & Title Safe Grid
        if self._show_safe_grid:
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 78), 1.0, QtCore.Qt.DashLine))
            p.setBrush(QtCore.Qt.NoBrush)
            for frac in (1.0 / 3.0, 2.0 / 3.0):
                gx = dest.left() + int(round(dw * frac))
                gy = dest.top() + int(round(dh * frac))
                p.drawLine(gx, dest.top(), gx, dest.bottom())
                p.drawLine(dest.left(), gy, dest.right(), gy)
            p.setPen(QtGui.QPen(QtGui.QColor(72, 184, 255, 105), 1.0, QtCore.Qt.DotLine))
            s90 = dest.adjusted(int(dw * 0.05), int(dh * 0.05), -int(dw * 0.05), -int(dh * 0.05))
            s80 = dest.adjusted(int(dw * 0.10), int(dh * 0.10), -int(dw * 0.10), -int(dh * 0.10))
            p.drawRect(s90)
            p.drawRect(s80)

        p.restore()

        # Frame border (highlighted when in Draw or Retouch canvas mode!)
        if self.interaction_mode == "draw":
            border_c = "#FF7EB6"
        elif self.interaction_mode == "retouch":
            border_c = "#4CE8D8"
        else:
            border_c = "#2A3446"
        p.setPen(QtGui.QPen(QtGui.QColor(border_c), 1.6 if self.interaction_mode != "preview" else 1.0))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(dest)

        # Onion-Skin cel counter badge
        if self.interaction_mode == "draw" and self.onion_enabled and self._active_clip is not None:
            fps_a = self._active_clip.anim_fps
            badge = f"◐ CEL {self.cel_idx + 1}/{self.cel_total} · {fps_a} FPS"
            bf = QtGui.QFont("Segoe UI", 8)
            bf.setBold(True)
            p.setFont(bf)
            bw_txt = QtGui.QFontMetrics(bf).horizontalAdvance(badge) + 18
            br = QtCore.QRectF(dest.left() + 10, dest.top() + 10, bw_txt, 22)
            p.setPen(QtGui.QPen(QtGui.QColor("#FF7EB6"), 1.0))
            p.setBrush(QtGui.QColor(40, 18, 38, 215))
            p.drawRoundedRect(br, 5.0, 5.0)
            p.setPen(QtGui.QColor("#FFE3F1"))
            p.drawText(br, QtCore.Qt.AlignCenter, badge)

        # Live Brush Ring Cursor on Monitor when in Draw or Retouch mode
        if self.interaction_mode in ("draw", "retouch") and dest.contains(self._hover_pos.toPoint()):
            rad = (self.draw_size * 0.5) if self.interaction_mode == "draw" else self.retouch_size
            rad = max(3.0, rad)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 170), 2.2))
            p.drawEllipse(self._hover_pos, rad, rad)
            c_ring = self.draw_color.name() if (self.interaction_mode == "draw" and self.draw_tool != "eraser") else "#5CE1FF"
            p.setPen(QtGui.QPen(QtGui.QColor(c_ring), 1.3))
            p.drawEllipse(self._hover_pos, rad, rad)

        p.end()

    # ---------------- Direct Tablet & Mouse Painting / Retouching on Video Monitor ----------------

    def tabletEvent(self, event):
        if self.interaction_mode != "draw" or self._active_clip is None or self._last_dest.isEmpty():
            event.ignore()
            return
        pos = event.posF()
        self._hover_pos = pos
        press = max(0.05, min(1.0, event.pressure()))
        t = event.type()
        if t == QtCore.QEvent.TabletPress:
            self._start_draw_stroke(pos, press)
            event.accept()
        elif t == QtCore.QEvent.TabletMove and self._drawing_active:
            self._continue_draw_stroke(pos, press)
            event.accept()
        elif t == QtCore.QEvent.TabletRelease and self._drawing_active:
            self._end_draw_stroke()
            event.accept()

    def mousePressEvent(self, event):
        pos = QtCore.QPointF(event.pos())
        self._hover_pos = pos
        dest = self._last_dest
        if dest.isEmpty():
            return

        # 1. Split Before/After divider drag
        if event.button() == QtCore.Qt.LeftButton and self.split_compare:
            split_x = dest.left() + dest.width() * self.split_ratio
            if abs(pos.x() - split_x) <= 15 and dest.top() <= pos.y() <= dest.bottom():
                self._dragging_split = True
                return

        if event.button() != QtCore.Qt.LeftButton:
            return
        if not dest.contains(event.pos()):
            return

        # 2. Preview-mode Direct Mouse Drag & Corner Resize of Subtitles and V2 PiP Stickers!
        if self.interaction_mode == "preview":
            for sub_obj, pill_r in reversed(self._drawn_subs):
                if pill_r.adjusted(-4.0, -4.0, 4.0, 4.0).contains(pos):
                    self.overlayDragStarted.emit()
                    self._drag_overlay_kind = "sub_move"
                    self._drag_overlay_obj = sub_obj
                    self._drag_overlay_offset = pos - pill_r.center()
                    self.setCursor(QtCore.Qt.ClosedHandCursor)
                    self.update()
                    return
            for pip_item, pip_r in reversed(self._drawn_pips):
                grip_r = QtCore.QRectF(pip_r.right() - 13.0, pip_r.bottom() - 13.0, 22.0, 22.0)
                if grip_r.contains(pos):
                    self.overlayDragStarted.emit()
                    self._drag_overlay_kind = "pip_resize"
                    self._drag_overlay_obj = pip_item
                    self._drag_pip_start_scale = int(pip_item.scale_pct)
                    self._drag_pip_start_pos = QtCore.QPointF(pos)
                    self.setCursor(QtCore.Qt.SizeFDiagCursor)
                    self.update()
                    return
                if pip_r.contains(pos):
                    self.overlayDragStarted.emit()
                    self._drag_overlay_kind = "pip_move"
                    self._drag_overlay_obj = pip_item
                    self._drag_overlay_offset = pos - pip_r.center()
                    self.setCursor(QtCore.Qt.ClosedHandCursor)
                    self.update()
                    return

        if self._active_clip is None:
            return

        if self.interaction_mode == "draw":
            self._start_draw_stroke(pos, 0.85)
        elif self.interaction_mode == "retouch":
            self._retouching_active = True
            npt = self._screen_to_norm(pos)
            self._last_norm_pt = npt
            n_rad = self.retouch_size / max(1.0, float(dest.width()))
            self.retouchStrokeStep.emit(self.retouch_tool, npt, npt, n_rad, self.retouch_strength, True)

    def mouseMoveEvent(self, event):
        pos = QtCore.QPointF(event.pos())
        self._hover_pos = pos
        dest = self._last_dest

        if self._dragging_split and not dest.isEmpty():
            self.split_ratio = max(0.05, min(0.95, (pos.x() - dest.left()) / max(1.0, float(dest.width()))))
            self.update()
            return

        if self._drag_overlay_kind is not None and self._drag_overlay_obj is not None and not dest.isEmpty():
            if self._drag_overlay_kind == "sub_move":
                c_pt = pos - self._drag_overlay_offset
                nx = max(0.05, min(0.95, (c_pt.x() - dest.left()) / max(1.0, float(dest.width()))))
                ny = max(0.05, min(0.95, (c_pt.y() - dest.top()) / max(1.0, float(dest.height()))))
                self._drag_overlay_obj.sub_custom_x = round(nx, 4)
                self._drag_overlay_obj.sub_custom_y = round(ny, 4)
                self.overlayManipulated.emit("sub", self._drag_overlay_obj)
                self.update()
                return
            if self._drag_overlay_kind == "pip_move":
                c_pt = pos - self._drag_overlay_offset
                nx = max(0.04, min(0.96, (c_pt.x() - dest.left()) / max(1.0, float(dest.width()))))
                ny = max(0.04, min(0.96, (c_pt.y() - dest.top()) / max(1.0, float(dest.height()))))
                pip = self._drag_overlay_obj
                if getattr(pip, "keyframe_anim", "none") == "custom":
                    pip.kf_start_x = round(nx, 3)
                    pip.kf_start_y = round(ny, 3)
                    pip.kf_end_x = round(nx, 3)
                    pip.kf_end_y = round(ny, 3)
                else:
                    pip.custom_x = round(nx, 4)
                    pip.custom_y = round(ny, 4)
                self.overlayManipulated.emit("pip", pip)
                self.update()
                return
            if self._drag_overlay_kind == "pip_resize":
                pip = self._drag_overlay_obj
                dx_pct = ((pos.x() - self._drag_pip_start_pos.x()) / max(1.0, float(dest.width()))) * 140.0
                pip.scale_pct = max(15, min(100, int(round(self._drag_pip_start_scale + dx_pct))))
                self.overlayManipulated.emit("pip", pip)
                self.update()
                return

        if self._drawing_active and (event.buttons() & QtCore.Qt.LeftButton):
            self._continue_draw_stroke(pos, 0.88)
            return

        if self._retouching_active and (event.buttons() & QtCore.Qt.LeftButton) and not dest.isEmpty():
            npt = self._screen_to_norm(pos)
            n_rad = self.retouch_size / max(1.0, float(dest.width()))
            self.retouchStrokeStep.emit(self.retouch_tool, self._last_norm_pt, npt, n_rad, self.retouch_strength, False)
            self._last_norm_pt = npt
            return

        self.update()

    def mouseReleaseEvent(self, event):
        if self._dragging_split:
            self._dragging_split = False
        if self._drag_overlay_kind is not None:
            self._drag_overlay_kind = None
            self._drag_overlay_obj = None
            if self.interaction_mode == "preview":
                self.unsetCursor()
        if self._drawing_active:
            self._end_draw_stroke()
        if self._retouching_active:
            self._retouching_active = False
            self.retouchStrokeFinished.emit()
        self.update()

    def wheelEvent(self, event):
        if self.interaction_mode == "preview" and not self._last_dest.isEmpty():
            pos = QtCore.QPointF(event.pos())
            for pip_item, pip_r in reversed(self._drawn_pips):
                if pip_r.contains(pos):
                    self.overlayDragStarted.emit()
                    delta = 3 if event.angleDelta().y() > 0 else -3
                    pip_item.scale_pct = max(15, min(100, int(pip_item.scale_pct) + delta))
                    self.overlayManipulated.emit("pip", pip_item)
                    self.update()
                    event.accept()
                    return
        super().wheelEvent(event)

    def _start_draw_stroke(self, screen_pos, pressure):
        if self._active_clip is None or self._last_dest.isEmpty():
            return
        self.paintStrokeStarted.emit()
        paint_img = self._draw_target_img()
        pt = self._screen_to_paint_pt(screen_pos, paint_img)
        self._drawing_active = True
        self._last_paint_pt = pt
        self._last_press = pressure
        self._stamp_on_clip_paint(paint_img, pt, pt, pressure, pressure)
        if not self.onion_enabled:
            self._active_clip.has_paint = True
        self.paintStrokeUpdated.emit()

    def _continue_draw_stroke(self, screen_pos, pressure):
        if self._active_clip is None or self._last_dest.isEmpty():
            return
        paint_img = self._draw_target_img()
        pt = self._screen_to_paint_pt(screen_pos, paint_img)
        self._stamp_on_clip_paint(paint_img, self._last_paint_pt, pt, self._last_press, pressure)
        self._last_paint_pt = pt
        self._last_press = pressure
        if not self.onion_enabled:
            self._active_clip.has_paint = True
        self.paintStrokeUpdated.emit()

    def _end_draw_stroke(self):
        self._drawing_active = False
        self.paintStrokeFinished.emit()

    def _stamp_on_clip_paint(self, paint_img, p0, p1, pr0, pr1):
        scale_ratio = paint_img.width() / max(1.0, float(self._last_dest.width()))
        eff_sz = max(1.5, self.draw_size * scale_ratio)
        col = QtGui.QColor(self.draw_color)
        self.brush_engine.stamp_segment(
            self.draw_tool,
            paint_img,
            p0, p1,
            pr0, pr1,
            eff_sz,
            self.draw_opacity,
            col,
        )


class MRVideoStudioWorkspace(QtWidgets.QWidget):
    """Pro Multi-Track Video NLE + Direct In-Video Drawing & Retouching Studio inside MR.exe.
    Chains seamlessly with Drawing (Page 0) and Retouch (Page 1) via Dynamic Link round-trip sync!"""

    requestCurrentCanvasClip = QtCore.pyqtSignal()
    requestLayerBreakdownClips = QtCore.pyqtSignal()
    requestTimelapseClip = QtCore.pyqtSignal()
    requestActiveLayerPiP = QtCore.pyqtSignal()
    sendFrameToDrawing = QtCore.pyqtSignal(QtGui.QImage, str)

    # 3-Module Closed-Loop Dynamic Link Signals
    requestLinkClipToDraw = QtCore.pyqtSignal(int, QtGui.QImage, QtGui.QImage, str)
    requestLinkClipToRetouch = QtCore.pyqtSignal(int, QtGui.QImage, object, str)

    toastRequested = QtCore.pyqtSignal(str)

    RESOLUTIONS = [
        ("3840 × 2160 (4K UHD 超清)", 3840, 2160),
        ("1920 × 1080 (1080p 横屏高清)", 1920, 1080),
        ("1280 × 720 (720p 快速导出)", 1280, 720),
        ("1080 × 1920 (9:16 竖屏短视频/动态漫)", 1080, 1920),
        ("1080 × 1080 (1:1 方形社媒)", 1080, 1080),
    ]
    FPS_CHOICES = [24, 30, 60]
    EXPORT_FORMATS = [
        ("MP4 (H.264 通用高清视频)", ".mp4"),
        ("WebM (VP9 网页高清视频)", ".webm"),
        ("GIF (双遍调色板高清动图)", ".gif"),
        ("MP3 (仅导出混音音频)", ".mp3"),
    ]
    SPEEDS = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0]
    SUB_COLORS = ["#FFFFFF", "#FFD84D", "#5CE1FF", "#FF7EB6", "#FF5959", "#7CFF9B"]
    DRAW_SWATCHES = ["#141518", "#FFFFFF", "#FF4D5E", "#FFD84D", "#3CE8FF", "#FF7EB6"]

    IN_VIDEO_DRAW_TOOLS = [
        ("gpen",     "tool_gpen"),
        ("pencil",   "tool_pencil"),
        ("cel",      "tool_cel"),
        ("airbrush", "tool_airbrush"),
        ("eraser",   "tool_eraser"),
    ]
    IN_VIDEO_RET_TOOLS = [
        ("heal",       "vret_heal"),
        ("liq_push",   "vret_push"),
        ("liq_bloat",  "vret_bloat"),
        ("liq_pucker", "vret_pucker"),
        ("dodge",      "vret_dodge"),
        ("burn",       "vret_burn"),
        ("blur",       "vret_blur"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)
        self.engine = MRVideoEngine()
        self.clips = []
        self.pip_overlays = []
        self.selected_idx = -1
        self.selected_pip_idx = -1
        self.bgm_path = None
        self.lang = "zh"
        self._updating_inspector = False
        self._active_hsl_band = "orange"

        # Caches for 0ms 60fps real-time Retouch DSP & Drawing on Monitor
        self._raw_frame_key = None
        self._raw_frame_img = QtGui.QImage()
        self._pip_img_cache = {}
        self._active_retouch_work_img = QtGui.QImage()

        # 30-Step Video NLE Undo / Redo Snapshot Stack
        self._undo_stack = []
        self._redo_stack = []

        # Global Timeline Playback State
        self._playing = False
        self._global_time = 0.0
        self._play_clip_time = 0.0
        self._play_timer = QtCore.QTimer(self)
        self._play_timer.setInterval(50)
        self._play_timer.timeout.connect(self._on_play_tick)
        self._play_wall_start = 0.0
        self._play_timeline_start = 0.0

        self.subtitle_segments = []
        self.selected_t1_idx = -1
        self.beat_markers = []
        self._audio_player = MRAudioPreviewPlayer()
        self._audio_cache_sig = None
        self._audio_cache_wav = None
        self._shared_retouch_presets_cache = []
        self._v1_trim_undo_pushed = False
        self._t1_drag_undo_pushed = False

        self._preset_btns = {}
        self._hsl_band_btns = {}
        self._sub_color_btns = []
        self._vdraw_tool_btns = {}
        self._vdraw_color_btns = []
        self._vret_tool_btns = {}
        self._prewarm_threads = []
        self._export_thread = None
        self.modified = False
        self._scrub_worker = MRLatestScrubFrameWorker(self.engine, self)
        self._scrub_worker.frameDecoded.connect(self._on_async_scrub_frame_ready)
        self._audio_warm_thread = None
        self._audio_warm_timer = QtCore.QTimer(self)
        self._audio_warm_timer.setSingleShot(True)
        self._audio_warm_timer.setInterval(380)
        self._audio_warm_timer.timeout.connect(self._start_silent_audio_prewarm)

        self._build_ui()
        self._register_nle_shortcuts()

    # ---------------- UI Construction ----------------

    def _build_ui(self):
        root_lay = QtWidgets.QHBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # ================= 1. Left Project, Media & 3-Module Live Link Column (234px) =================
        left_col = QtWidgets.QFrame(self)
        left_col.setFixedWidth(234)
        left_col.setStyleSheet("QFrame { background-color: #181B22; border-right: 1px solid #0E1015; }")
        l_lay = QtWidgets.QVBoxLayout(left_col)
        l_lay.setContentsMargins(9, 8, 9, 8)
        l_lay.setSpacing(5)

        self.lbl_proj_hdr = self._make_sec_label("PROJECT & MEDIA BIN")
        l_lay.addWidget(self.lbl_proj_hdr)

        proj_row = QtWidgets.QHBoxLayout()
        proj_row.setSpacing(5)
        self.btn_open_mrv = self._make_small_btn(self.open_mrv_dialog)
        self.btn_save_mrv = self._make_small_btn(self.save_mrv_dialog)
        proj_row.addWidget(self.btn_open_mrv, 1)
        proj_row.addWidget(self.btn_save_mrv, 1)
        l_lay.addLayout(proj_row)

        l_lay.addWidget(self._make_hline())

        self.lbl_bin_hdr = self._make_sec_label("V1 MAIN TRACK IMPORT")
        l_lay.addWidget(self.lbl_bin_hdr)

        self.btn_import = self._make_action_btn(self.import_media_dialog, primary=True)
        self.btn_from_canvas = self._make_action_btn(self.requestCurrentCanvasClip.emit)
        self.btn_from_layers = self._make_action_btn(self.requestLayerBreakdownClips.emit, accent="teal")
        self.btn_from_tl = self._make_action_btn(self.requestTimelapseClip.emit)
        for b in (self.btn_import, self.btn_from_canvas, self.btn_from_layers, self.btn_from_tl):
            l_lay.addWidget(b)

        l_lay.addWidget(self._make_hline())

        # NEW: 3-Module Seamless Closed-Loop Dynamic Link Box!
        self.lbl_link_hdr = self._make_sec_label("3-MODULE LIVE LINK")
        l_lay.addWidget(self.lbl_link_hdr)
        self.btn_link_draw = self._make_action_btn(self.link_active_clip_to_drawing, accent="teal")
        self.btn_link_retouch = self._make_action_btn(self.link_active_clip_to_retouch, accent="purple")
        l_lay.addWidget(self.btn_link_draw)
        l_lay.addWidget(self.btn_link_retouch)

        l_lay.addWidget(self._make_hline())

        self.lbl_pip_hdr = self._make_sec_label("V2 PIP / STICKER OVERLAY")
        l_lay.addWidget(self.lbl_pip_hdr)
        self.btn_pip_file = self._make_action_btn(self.import_pip_dialog)
        self.btn_pip_layer = self._make_action_btn(self.requestActiveLayerPiP.emit)
        l_lay.addWidget(self.btn_pip_file)
        l_lay.addWidget(self.btn_pip_layer)

        l_lay.addWidget(self._make_hline())

        self.lbl_bgm_hdr = self._make_sec_label("A1 / BGM & WAVEFORM")
        l_lay.addWidget(self.lbl_bgm_hdr)
        self.btn_bgm_add = self._make_action_btn(self.select_bgm_dialog)
        self.lbl_bgm_status = QtWidgets.QLabel("BGM: None")
        self.lbl_bgm_status.setWordWrap(True)
        self.lbl_bgm_status.setStyleSheet("color: #93A2B8; font-size: 10px; border: none;")
        self.slider_bgm_vol = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider_bgm_vol.setRange(0, 150)
        self.slider_bgm_vol.setValue(80)
        self.btn_bgm_clear = self._make_small_btn(self.clear_bgm)
        l_lay.addWidget(self.btn_bgm_add)
        l_lay.addWidget(self.lbl_bgm_status)
        l_lay.addWidget(self.slider_bgm_vol)
        l_lay.addWidget(self.btn_bgm_clear)

        # Beat Markers (Auto-Detect Musical Beats + Manual 'M' Marker + Clear)
        beat_row = QtWidgets.QHBoxLayout()
        beat_row.setSpacing(4)
        self.btn_beats_auto = self._make_small_btn(self.auto_detect_beats_clicked)
        self.btn_beats_auto.setStyleSheet(
            "QPushButton { background-color: #362C14; color: #FFE182; border: 1px solid #755C1D; "
            "border-radius: 4px; padding: 3px 5px; font-size: 9px; font-weight: bold; }"
            "QPushButton:hover { background-color: #4D3F1C; color: #FFFFFF; }"
        )
        self.btn_beat_mark = self._make_small_btn(self.toggle_beat_marker_at_playhead)
        self.btn_beats_clear = self._make_small_btn(self.clear_beat_markers)
        beat_row.addWidget(self.btn_beats_auto, 2)
        beat_row.addWidget(self.btn_beat_mark, 2)
        beat_row.addWidget(self.btn_beats_clear, 1)
        l_lay.addLayout(beat_row)

        l_lay.addStretch(1)
        root_lay.addWidget(left_col)

        # ================= 2. Center Interactive Canvas Monitor + Transport + Timeline =================
        center_col = QtWidgets.QWidget(self)
        c_lay = QtWidgets.QVBoxLayout(center_col)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(0)

        # Top Monitor Mode Bar: [ 🎬 Preview | ✏️ Draw on Clip | ✨ Retouch Clip ] + Freeze + Before/After + Safe Grid
        mon_top = QtWidgets.QFrame(center_col)
        mon_top.setFixedHeight(38)
        mon_top.setStyleSheet("QFrame { background-color: #171B23; border-bottom: 1px solid #0E1016; }")
        mt_lay = QtWidgets.QHBoxLayout(mon_top)
        mt_lay.setContentsMargins(10, 4, 10, 4)
        mt_lay.setSpacing(6)

        self._vmon_mode_grp = QtWidgets.QButtonGroup(self)
        self._vmon_mode_grp.setExclusive(True)
        self.btn_vmon_preview = self._make_mode_tab_btn("left")
        self.btn_vmon_draw = self._make_mode_tab_btn("mid", accent="pink")
        self.btn_vmon_retouch = self._make_mode_tab_btn("right", accent="cyan")
        self.btn_vmon_preview.setChecked(True)
        for idx, (m_id, btn) in enumerate((
            ("preview", self.btn_vmon_preview),
            ("draw", self.btn_vmon_draw),
            ("retouch", self.btn_vmon_retouch),
        )):
            self._vmon_mode_grp.addButton(btn, idx)
            btn.clicked.connect(lambda _=False, m=m_id: self.set_monitor_canvas_mode(m))

        mode_seg = QtWidgets.QHBoxLayout()
        mode_seg.setSpacing(0)
        mode_seg.addWidget(self.btn_vmon_preview)
        mode_seg.addWidget(self.btn_vmon_draw)
        mode_seg.addWidget(self.btn_vmon_retouch)
        mt_lay.addLayout(mode_seg)

        mt_lay.addStretch(1)

        self.btn_freeze = self._make_small_btn(self.freeze_current_frame_as_clip)
        self.btn_vmon_split = self._make_toggle_pill(self._on_vmon_split_toggled)
        self.btn_safe_grid = self._make_toggle_pill(self._on_safe_grid_toggled)
        mt_lay.addWidget(self.btn_freeze)
        mt_lay.addWidget(self.btn_vmon_split)
        mt_lay.addWidget(self.btn_safe_grid)
        c_lay.addWidget(mon_top)

        # Contextual In-Video DRAW Toolbar Strip
        self.vdraw_strip = QtWidgets.QFrame(center_col)
        self.vdraw_strip.setFixedHeight(36)
        self.vdraw_strip.setStyleSheet("QFrame { background-color: #1F1B29; border-bottom: 1px solid #3D2B4F; }")
        vd_lay = QtWidgets.QHBoxLayout(self.vdraw_strip)
        vd_lay.setContentsMargins(10, 3, 10, 3)
        vd_lay.setSpacing(5)

        self._vdraw_grp = QtWidgets.QButtonGroup(self)
        self._vdraw_grp.setExclusive(True)
        for tid, _k in self.IN_VIDEO_DRAW_TOOLS:
            b = QtWidgets.QPushButton(tid)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background-color: #272336; color: #D8D2EB; border: 1px solid #3D3654; "
                "border-radius: 4px; padding: 3px 7px; font-size: 10px; }"
                "QPushButton:checked { background-color: #6B2D5C; color: #FFFFFF; border-color: #FF7EB6; font-weight: bold; }"
            )
            b.clicked.connect(lambda _=False, t=tid: self._select_in_video_draw_tool(t))
            self._vdraw_grp.addButton(b)
            self._vdraw_tool_btns[tid] = b
            vd_lay.addWidget(b)
        self._vdraw_tool_btns["gpen"].setChecked(True)

        vd_lay.addSpacing(4)
        for hx in self.DRAW_SWATCHES:
            cb = QtWidgets.QPushButton()
            cb.setFixedSize(17, 17)
            cb.setCursor(QtCore.Qt.PointingHandCursor)
            cb.setProperty("hexColor", hx)
            cb.clicked.connect(lambda _=False, c=hx: self._set_in_video_draw_color(QtGui.QColor(c)))
            self._vdraw_color_btns.append(cb)
            vd_lay.addWidget(cb)

        self.btn_vdraw_pick_col = self._make_small_btn(self._pick_custom_draw_color)
        vd_lay.addWidget(self.btn_vdraw_pick_col)

        self.lbl_vdraw_sz = QtWidgets.QLabel("Size")
        self.lbl_vdraw_sz.setStyleSheet("color: #CFC6E6; font-size: 10px; border: none;")
        self.sld_vdraw_sz = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sld_vdraw_sz.setRange(2, 90)
        self.sld_vdraw_sz.setValue(10)
        self.sld_vdraw_sz.setFixedWidth(60)
        self.sld_vdraw_sz.valueChanged.connect(self._on_vdraw_size_changed)
        vd_lay.addWidget(self.lbl_vdraw_sz)
        vd_lay.addWidget(self.sld_vdraw_sz)

        # Onion-Skin frame-by-frame hand-drawn FX animation controls
        vd_lay.addSpacing(4)
        self.btn_onion = self._make_toggle_pill(self._on_onion_toggled)
        self.btn_onion.setStyleSheet(
            "QPushButton { background-color: #2A2236; color: #E8D9F5; border: 1px solid #4A3A60; "
            "border-radius: 4px; padding: 3px 7px; font-size: 10px; }"
            "QPushButton:checked { background-color: #7A2A5E; color: #FFFFFF; border-color: #FF7EB6; font-weight: bold; }"
        )
        self.btn_cel_prev = self._make_small_btn(lambda: self.step_anim_cel(-1))
        self.lbl_cel_idx = QtWidgets.QLabel("1/1")
        self.lbl_cel_idx.setFixedWidth(34)
        self.lbl_cel_idx.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_cel_idx.setStyleSheet("color: #FFB7DA; font-family: Consolas; font-size: 10px; border: none;")
        self.btn_cel_next = self._make_small_btn(lambda: self.step_anim_cel(1))
        for w_on in (self.btn_onion, self.btn_cel_prev, self.lbl_cel_idx, self.btn_cel_next):
            vd_lay.addWidget(w_on)
        self.btn_cel_prev.setEnabled(False)
        self.btn_cel_next.setEnabled(False)

        vd_lay.addStretch(1)
        self.btn_clear_paint = self._make_small_btn(self.clear_active_clip_paint, danger=True)
        vd_lay.addWidget(self.btn_clear_paint)
        self.vdraw_strip.hide()
        c_lay.addWidget(self.vdraw_strip)

        # Contextual In-Video RETOUCH Toolbar Strip
        self.vret_strip = QtWidgets.QFrame(center_col)
        self.vret_strip.setFixedHeight(36)
        self.vret_strip.setStyleSheet("QFrame { background-color: #16242B; border-bottom: 1px solid #284C5C; }")
        vr_lay = QtWidgets.QHBoxLayout(self.vret_strip)
        vr_lay.setContentsMargins(10, 3, 10, 3)
        vr_lay.setSpacing(5)

        self._vret_grp = QtWidgets.QButtonGroup(self)
        self._vret_grp.setExclusive(True)
        for tid, _k in self.IN_VIDEO_RET_TOOLS:
            b = QtWidgets.QPushButton(tid)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background-color: #1D2E38; color: #C9E4F0; border: 1px solid #2F4B5A; "
                "border-radius: 4px; padding: 3px 7px; font-size: 10px; }"
                "QPushButton:checked { background-color: #1E5D6B; color: #FFFFFF; border-color: #4CE8D8; font-weight: bold; }"
            )
            b.clicked.connect(lambda _=False, t=tid: self._select_in_video_retouch_tool(t))
            self._vret_grp.addButton(b)
            self._vret_tool_btns[tid] = b
            vr_lay.addWidget(b)
        self._vret_tool_btns["heal"].setChecked(True)

        self.lbl_vret_sz = QtWidgets.QLabel("Size")
        self.lbl_vret_sz.setStyleSheet("color: #BFE2EE; font-size: 10px; border: none;")
        self.sld_vret_sz = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sld_vret_sz.setRange(8, 140)
        self.sld_vret_sz.setValue(36)
        self.sld_vret_sz.setFixedWidth(74)
        self.sld_vret_sz.valueChanged.connect(self._on_vret_prop_changed)

        self.lbl_vret_str = QtWidgets.QLabel("Flow")
        self.lbl_vret_str.setStyleSheet("color: #BFE2EE; font-size: 10px; border: none;")
        self.sld_vret_str = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sld_vret_str.setRange(15, 100)
        self.sld_vret_str.setValue(78)
        self.sld_vret_str.setFixedWidth(66)
        self.sld_vret_str.valueChanged.connect(self._on_vret_prop_changed)

        vr_lay.addSpacing(6)
        vr_lay.addWidget(self.lbl_vret_sz)
        vr_lay.addWidget(self.sld_vret_sz)
        vr_lay.addWidget(self.lbl_vret_str)
        vr_lay.addWidget(self.sld_vret_str)
        vr_lay.addStretch(1)
        self.vret_strip.hide()
        c_lay.addWidget(self.vret_strip)

        # Interactive Video Monitor Canvas
        self.monitor = VideoMonitorWidget(center_col)
        self.monitor.paintStrokeStarted.connect(self._push_undo_snapshot)
        self.monitor.paintStrokeUpdated.connect(lambda: self._refresh_monitor_frame(force_extract=False))
        self.monitor.paintStrokeFinished.connect(self._on_in_video_paint_finished)
        self.monitor.retouchStrokeStep.connect(self._on_in_video_retouch_step)
        self.monitor.retouchStrokeFinished.connect(self._on_in_video_retouch_finished)
        self.monitor.overlayDragStarted.connect(self._push_undo_snapshot)
        self.monitor.overlayManipulated.connect(self._on_monitor_overlay_manipulated)
        self._highlight_vdraw_color_swatches("#FF4D5E")
        c_lay.addWidget(self.monitor, 1)

        # Transport & NLE Action Bar
        trans_bar = QtWidgets.QFrame(center_col)
        trans_bar.setFixedHeight(42)
        trans_bar.setStyleSheet("QFrame { background-color: #191D26; border-top: 1px solid #0E1016; }")
        t_lay = QtWidgets.QHBoxLayout(trans_bar)
        t_lay.setContentsMargins(10, 4, 10, 4)
        t_lay.setSpacing(6)

        self.btn_play = self._make_action_btn(self.toggle_play, primary=True)
        self.btn_play.setFixedWidth(82)
        t_lay.addWidget(self.btn_play)

        self.slider_scrub = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider_scrub.setRange(0, 1000)
        self.slider_scrub.valueChanged.connect(self._on_scrub_slider)
        t_lay.addWidget(self.slider_scrub, 1)

        self.lbl_timecode = QtWidgets.QLabel("00:00.0 / 00:00.0")
        self.lbl_timecode.setStyleSheet(
            "color: #E2EAF7; font-family: Consolas, monospace; font-size: 11px; font-weight: bold; border: none;"
        )
        t_lay.addWidget(self.lbl_timecode)

        self.btn_set_in = self._make_small_btn(self.set_in_at_playhead)
        self.btn_set_out = self._make_small_btn(self.set_out_at_playhead)
        self.btn_split = self._make_small_btn(self.split_at_playhead)
        self.btn_frame_to_draw = self._make_action_btn(self.extract_frame_to_drawing, accent="teal")
        for b in (self.btn_set_in, self.btn_set_out, self.btn_split, self.btn_frame_to_draw):
            t_lay.addWidget(b)

        c_lay.addWidget(trans_bar)

        # Multi-Track Timeline Dock (224px)
        tl_box = QtWidgets.QFrame(center_col)
        tl_box.setFixedHeight(224)
        tl_box.setStyleSheet("QFrame { background-color: #14171F; border-top: 1px solid #0D0F14; }")
        tl_lay = QtWidgets.QVBoxLayout(tl_box)
        tl_lay.setContentsMargins(8, 4, 8, 5)
        tl_lay.setSpacing(4)

        tl_hdr = QtWidgets.QHBoxLayout()
        tl_hdr.setSpacing(5)
        self.lbl_tl_hdr = QtWidgets.QLabel("MULTI-TRACK TIMELINE")
        self.lbl_tl_hdr.setStyleSheet("color: #8CA0BE; font-size: 10px; font-weight: bold; border: none;")
        tl_hdr.addWidget(self.lbl_tl_hdr)

        self.lbl_total_dur = QtWidgets.QLabel("0.0s")
        self.lbl_total_dur.setStyleSheet(
            "color: #88C4FF; background-color: #1D2B3F; border-radius: 3px; padding: 2px 7px; font-size: 10px; border: none;"
        )
        tl_hdr.addWidget(self.lbl_total_dur)
        tl_hdr.addStretch(1)

        self.btn_vid_undo = self._make_small_btn(self.undo_video)
        self.btn_vid_redo = self._make_small_btn(self.redo_video)
        self.btn_move_l = self._make_small_btn(lambda: self.move_selected_clip(-1))
        self.btn_move_r = self._make_small_btn(lambda: self.move_selected_clip(1))
        self.btn_del_clip = self._make_small_btn(self.delete_selected_item, danger=True)
        self.btn_clear_tl = self._make_small_btn(self.clear_timeline)
        for b in (self.btn_vid_undo, self.btn_vid_redo, self.btn_move_l, self.btn_move_r, self.btn_del_clip, self.btn_clear_tl):
            tl_hdr.addWidget(b)

        self.lbl_zoom = QtWidgets.QLabel("Zoom")
        self.lbl_zoom.setStyleSheet("color: #8B9BB4; font-size: 10px; border: none; margin-left: 4px;")
        self.slider_zoom = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider_zoom.setFixedWidth(72)
        self.slider_zoom.setRange(35, 180)
        self.slider_zoom.setValue(86)
        tl_hdr.addWidget(self.lbl_zoom)
        tl_hdr.addWidget(self.slider_zoom)
        tl_lay.addLayout(tl_hdr)

        self.timeline = MultiTrackTimelineWidget(tl_box)
        self.slider_zoom.valueChanged.connect(self.timeline.set_zoom_px_per_sec)
        self.timeline.globalTimeScrubbed.connect(self.seek_global_time)
        self.timeline.v1ClipSelected.connect(self.select_clip)
        self.timeline.v1ClipTrimmed.connect(self._on_v1_clip_trimmed_on_timeline)
        self.timeline.v1ClipReordered.connect(self._on_v1_clip_reordered_on_timeline)
        self.timeline.v2PipSelected.connect(self.select_pip)
        self.timeline.v2PipDragStarted.connect(self._push_undo_snapshot)
        self.timeline.v2PipMoved.connect(self._on_pip_dragged_on_timeline)
        self.timeline.v2PipResized.connect(self._on_pip_resized_on_timeline)
        self.timeline.t1SubSelected.connect(self.select_t1_subtitle)
        self.timeline.t1SubChanged.connect(self._on_t1_sub_changed_on_timeline)
        tl_lay.addWidget(self.timeline, 1)

        c_lay.addWidget(tl_box)
        root_lay.addWidget(center_col, 1)

        # ================= 3. Right 4-Tab Pro NLE + Native Retouch Inspector Column (330px) =================
        right_col = QtWidgets.QFrame(self)
        right_col.setFixedWidth(330)
        right_col.setStyleSheet("QFrame { background-color: #181B22; border-left: 1px solid #0E1015; }")
        r_lay = QtWidgets.QVBoxLayout(right_col)
        r_lay.setContentsMargins(8, 8, 8, 8)
        r_lay.setSpacing(6)

        self.tabs = QtWidgets.QTabWidget(right_col)
        self.tabs.setStyleSheet(
            "QTabWidget::pane { background-color: #181B22; border: 1px solid #28303F; border-radius: 6px; top: -1px; }"
            "QTabBar::tab { background-color: #13161D; color: #96A5BD; border: 1px solid #262E3D; "
            "padding: 6px 7px; font-size: 10px; font-weight: bold; border-top-left-radius: 5px; border-top-right-radius: 5px; margin-right: 2px; }"
            "QTabBar::tab:selected { background-color: #213654; color: #FFFFFF; border-color: #4899EC; }"
            "QTabBar::tab:hover:!selected { background-color: #1C222E; color: #DCE5F2; }"
        )

        self._build_tab_edit_motion()
        self._build_tab_retouch_color()
        self._build_tab_titles_srt()
        self._build_tab_audio_export()

        r_lay.addWidget(self.tabs, 1)
        root_lay.addWidget(right_col)

    def _make_mode_tab_btn(self, pos, accent="blue"):
        rad = {
            "left": "border-top-left-radius: 4px; border-bottom-left-radius: 4px;",
            "mid": "border-radius: 0px;",
            "right": "border-top-right-radius: 4px; border-bottom-right-radius: 4px;",
        }[pos]
        checked_css = {
            "blue": "background-color: #244D7A; border-color: #4FA3FF;",
            "pink": "background-color: #6B2A5A; border-color: #FF7EB6;",
            "cyan": "background-color: #1D5A68; border-color: #4CE8D8;",
        }[accent]
        b = QtWidgets.QPushButton()
        b.setCheckable(True)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setStyleSheet(
            f"QPushButton {{ background-color: #212632; color: #AEB9CC; border: 1px solid #313848; "
            f"padding: 4px 10px; font-size: 10px; font-weight: bold; {rad} }}"
            f"QPushButton:checked {{ {checked_css} color: #FFFFFF; }}"
            f"QPushButton:hover:!checked {{ background-color: #2A3140; color: #FFFFFF; }}"
        )
        return b

    def _build_tab_edit_motion(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(9, 9, 9, 9)
        lay.setSpacing(7)

        form = QtWidgets.QGridLayout()
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(6)

        self.lbl_in = self._make_field_label("In (s)")
        self.spin_in = self._make_dspin(0.0, 7200.0, 0.1)
        self.spin_in.valueChanged.connect(self._on_edit_tab_changed)

        self.lbl_out = self._make_field_label("Out / Dur (s)")
        self.spin_out = self._make_dspin(0.2, 7200.0, 0.1)
        self.spin_out.valueChanged.connect(self._on_edit_tab_changed)

        self.lbl_spd = self._make_field_label("Speed")
        self.cmb_speed = QtWidgets.QComboBox()
        for sp in self.SPEEDS:
            self.cmb_speed.addItem(f"{sp:g}x", sp)
        self.cmb_speed.setCurrentIndex(3)
        self.cmb_speed.currentIndexChanged.connect(self._on_edit_tab_changed)

        form.addWidget(self.lbl_in, 0, 0)
        form.addWidget(self.spin_in, 0, 1)
        form.addWidget(self.lbl_out, 1, 0)
        form.addWidget(self.spin_out, 1, 1)
        form.addWidget(self.lbl_spd, 2, 0)
        form.addWidget(self.cmb_speed, 2, 1)
        lay.addLayout(form)

        tf_row = QtWidgets.QHBoxLayout()
        tf_row.setSpacing(5)
        self.btn_reverse = self._make_toggle_pill(self._on_edit_tab_changed)
        self.btn_hflip = self._make_toggle_pill(self._on_edit_tab_changed)
        self.btn_rot90 = self._make_small_btn(self._rotate_active_clip_90)
        tf_row.addWidget(self.btn_reverse, 1)
        tf_row.addWidget(self.btn_hflip, 1)
        tf_row.addWidget(self.btn_rot90, 1)
        lay.addLayout(tf_row)

        fade_row = QtWidgets.QHBoxLayout()
        self.chk_fade_in = QtWidgets.QCheckBox("Fade In")
        self.chk_fade_out = QtWidgets.QCheckBox("Fade Out")
        for chk in (self.chk_fade_in, self.chk_fade_out):
            chk.setStyleSheet("QCheckBox { color: #CFD8E8; font-size: 10px; border: none; }")
            chk.toggled.connect(self._on_edit_tab_changed)
            fade_row.addWidget(chk)
        lay.addLayout(fade_row)

        lay.addWidget(self._make_hline())

        m_grid = QtWidgets.QGridLayout()
        m_grid.setHorizontalSpacing(8)
        m_grid.setVerticalSpacing(6)

        self.lbl_motion = self._make_field_label("Motion")
        self.cmb_motion = QtWidgets.QComboBox()
        self.cmb_motion.currentIndexChanged.connect(self._on_edit_tab_changed)

        self.lbl_trans = self._make_field_label("Transition")
        self.cmb_trans = QtWidgets.QComboBox()
        self.cmb_trans.currentIndexChanged.connect(self._on_edit_tab_changed)

        self.lbl_trans_dur = self._make_field_label("Trans Dur (s)")
        self.spin_trans_dur = self._make_dspin(0.15, 1.50, 0.05)
        self.spin_trans_dur.setValue(0.45)
        self.spin_trans_dur.valueChanged.connect(self._on_edit_tab_changed)

        m_grid.addWidget(self.lbl_motion, 0, 0)
        m_grid.addWidget(self.cmb_motion, 0, 1)
        m_grid.addWidget(self.lbl_trans, 1, 0)
        m_grid.addWidget(self.cmb_trans, 1, 1)
        m_grid.addWidget(self.lbl_trans_dur, 2, 0)
        m_grid.addWidget(self.spin_trans_dur, 2, 1)
        lay.addLayout(m_grid)

        self.pip_box = QtWidgets.QFrame(page)
        self.pip_box.setStyleSheet(
            "QFrame { background-color: #1D1829; border: 1px solid #4A356E; border-radius: 6px; }"
        )
        p_lay = QtWidgets.QVBoxLayout(self.pip_box)
        p_lay.setContentsMargins(8, 7, 8, 7)
        p_lay.setSpacing(5)

        self.lbl_pip_box = QtWidgets.QLabel("V2 PiP Overlay")
        self.lbl_pip_box.setStyleSheet("color: #D2A8FF; font-size: 10px; font-weight: bold; border: none;")
        p_lay.addWidget(self.lbl_pip_box)

        pg = QtWidgets.QGridLayout()
        pg.setHorizontalSpacing(6)
        pg.setVerticalSpacing(5)

        self.lbl_pip_start = self._make_field_label("Start (s)")
        self.spin_pip_start = self._make_dspin(0.0, 7200.0, 0.1)
        self.spin_pip_start.valueChanged.connect(self._on_pip_inspector_changed)

        self.lbl_pip_dur = self._make_field_label("Duration (s)")
        self.spin_pip_dur = self._make_dspin(0.3, 7200.0, 0.2)
        self.spin_pip_dur.valueChanged.connect(self._on_pip_inspector_changed)

        self.lbl_pip_pos = self._make_field_label("Position")
        self.cmb_pip_pos = QtWidgets.QComboBox()
        self.cmb_pip_pos.currentIndexChanged.connect(self._on_pip_inspector_changed)

        self.lbl_pip_scale = self._make_field_label("Scale (%)")
        self.spin_pip_scale = QtWidgets.QSpinBox()
        self.spin_pip_scale.setRange(15, 100)
        self.spin_pip_scale.setValue(35)
        self.spin_pip_scale.setSuffix("%")
        self.spin_pip_scale.setStyleSheet(self.spin_in.styleSheet().replace("QDoubleSpinBox", "QSpinBox"))
        self.spin_pip_scale.valueChanged.connect(self._on_pip_inspector_changed)

        self.lbl_pip_key = self._make_field_label("Chroma Key")
        self.cmb_pip_key = QtWidgets.QComboBox()
        self.cmb_pip_key.currentIndexChanged.connect(self._on_pip_inspector_changed)

        self.lbl_pip_anim = self._make_field_label("Keyframe Anim")
        self.cmb_pip_anim = QtWidgets.QComboBox()
        self.cmb_pip_anim.currentIndexChanged.connect(self._on_pip_inspector_changed)

        pg.addWidget(self.lbl_pip_start, 0, 0)
        pg.addWidget(self.spin_pip_start, 0, 1)
        pg.addWidget(self.lbl_pip_dur, 1, 0)
        pg.addWidget(self.spin_pip_dur, 1, 1)
        pg.addWidget(self.lbl_pip_pos, 2, 0)
        pg.addWidget(self.cmb_pip_pos, 2, 1)
        pg.addWidget(self.lbl_pip_scale, 3, 0)
        pg.addWidget(self.spin_pip_scale, 3, 1)
        pg.addWidget(self.lbl_pip_key, 4, 0)
        pg.addWidget(self.cmb_pip_key, 4, 1)
        pg.addWidget(self.lbl_pip_anim, 5, 0)
        pg.addWidget(self.cmb_pip_anim, 5, 1)
        p_lay.addLayout(pg)

        # Contextual Custom Start -> End Keyframe Controls (visible when keyframe_anim == "custom")
        self.pip_custom_kf_box = QtWidgets.QFrame(self.pip_box)
        self.pip_custom_kf_box.setStyleSheet(
            "QFrame { background-color: #151120; border: 1px solid #3C2C5C; border-radius: 4px; }"
        )
        kf_lay = QtWidgets.QVBoxLayout(self.pip_custom_kf_box)
        kf_lay.setContentsMargins(6, 5, 6, 5)
        kf_lay.setSpacing(4)
        self.lbl_kf_start = QtWidgets.QLabel("Start KF")
        self.lbl_kf_start.setStyleSheet("color: #B49CE0; font-size: 9px; font-weight: bold; border: none;")
        kf_lay.addWidget(self.lbl_kf_start)
        s_row = QtWidgets.QHBoxLayout()
        s_row.setSpacing(3)
        self.sp_kf_sx = self._make_dspin(0.0, 1.0, 0.05)
        self.sp_kf_sy = self._make_dspin(0.0, 1.0, 0.05)
        self.sp_kf_ss = self._make_dspin(0.2, 2.0, 0.1)
        self.sp_kf_so = self._make_dspin(0.0, 1.0, 0.1)
        for sp in (self.sp_kf_sx, self.sp_kf_sy, self.sp_kf_ss, self.sp_kf_so):
            sp.valueChanged.connect(self._on_pip_inspector_changed)
            s_row.addWidget(sp)
        kf_lay.addLayout(s_row)

        self.lbl_kf_end = QtWidgets.QLabel("End KF")
        self.lbl_kf_end.setStyleSheet("color: #7EE8D8; font-size: 9px; font-weight: bold; border: none;")
        kf_lay.addWidget(self.lbl_kf_end)
        e_row = QtWidgets.QHBoxLayout()
        e_row.setSpacing(3)
        self.sp_kf_ex = self._make_dspin(0.0, 1.0, 0.05)
        self.sp_kf_ey = self._make_dspin(0.0, 1.0, 0.05)
        self.sp_kf_es = self._make_dspin(0.2, 2.0, 0.1)
        self.sp_kf_eo = self._make_dspin(0.0, 1.0, 0.1)
        for sp in (self.sp_kf_ex, self.sp_kf_ey, self.sp_kf_es, self.sp_kf_eo):
            sp.valueChanged.connect(self._on_pip_inspector_changed)
            e_row.addWidget(sp)
        kf_lay.addLayout(e_row)
        self.pip_custom_kf_box.hide()
        p_lay.addWidget(self.pip_custom_kf_box)

        self.btn_pip_del = self._make_small_btn(self.delete_selected_pip, danger=True)
        p_lay.addWidget(self.btn_pip_del)

        lay.addWidget(self.pip_box)
        lay.addStretch(1)
        self.tabs.addTab(page, "Edit")

    def _build_tab_retouch_color(self):
        """Upgraded Tab 2 combining Native C Portrait Beauty/Clarity, 9 Presets, Lumetri Tone, and 8-Band HSL!"""
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        page = QtWidgets.QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self.lbl_lut_hdr = self._make_sec_label("STYLE FILTER PRESETS")
        lay.addWidget(self.lbl_lut_hdr)

        lut_grid = QtWidgets.QGridLayout()
        lut_grid.setSpacing(4)
        self._preset_btns = {}
        for idx, (pid, zh_name, _en_name) in enumerate(FILTER_PRESETS):
            b = QtWidgets.QPushButton(zh_name)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background-color: #212632; color: #D4DCEB; border: 1px solid #323B4D; "
                "border-radius: 4px; padding: 5px 3px; font-size: 9px; font-weight: bold; }"
                "QPushButton:hover { background-color: #2B3344; }"
                "QPushButton:checked { background-color: #234B78; color: #FFFFFF; border: 1px solid #53A8FF; }"
            )
            b.clicked.connect(lambda _=False, k=pid: self._select_style_preset(k))
            self._preset_btns[pid] = b
            lut_grid.addWidget(b, idx // 3, idx % 3)
        lay.addLayout(lut_grid)

        # Shared Retouch Saved Presets & .cube 3D LUT Bridge (Feature 4)
        self.lbl_shared_hdr = self._make_sec_label("SHARED RETOUCH PRESETS & .CUBE LUT")
        lay.addWidget(self.lbl_shared_hdr)
        sp_row = QtWidgets.QHBoxLayout()
        sp_row.setSpacing(4)
        self.cmb_shared_preset = QtWidgets.QComboBox()
        self.cmb_shared_preset.activated.connect(self._on_shared_retouch_preset_selected)
        self.btn_shared_refresh = self._make_small_btn(self.refresh_shared_retouch_presets)
        self.btn_shared_refresh.setText("↻")
        self.btn_shared_refresh.setFixedWidth(28)
        sp_row.addWidget(self.cmb_shared_preset, 1)
        sp_row.addWidget(self.btn_shared_refresh)
        lay.addLayout(sp_row)

        vlut_row = QtWidgets.QHBoxLayout()
        vlut_row.setSpacing(4)
        self.btn_vid_lut_load = self._make_action_btn(self.import_video_cube_lut_dialog, accent="purple")
        self.btn_vid_lut_clear = self._make_small_btn(self.clear_video_cube_lut, danger=True)
        self.btn_vid_lut_clear.setText("✕")
        vlut_row.addWidget(self.btn_vid_lut_load, 1)
        vlut_row.addWidget(self.btn_vid_lut_clear)
        lay.addLayout(vlut_row)

        self.lbl_vid_lut_name = QtWidgets.QLabel("Video 3D LUT: None")
        self.lbl_vid_lut_name.setStyleSheet("color: #9FB2CE; font-size: 9px; border: none;")
        lay.addWidget(self.lbl_vid_lut_name)
        self.lbl_vid_lut_str, self.sld_vid_lut_str, self.val_vid_lut_str = self._add_grade_slider(
            lay, 0, 150, 100, self._on_video_lut_strength_changed
        )

        lay.addWidget(self._make_hline())

        # Native C Portrait Skin Smooth, Dehaze, Clarity & Sharpen
        self.lbl_beauty_hdr = self._make_sec_label("PORTRAIT BEAUTY & CLARITY")
        lay.addWidget(self.lbl_beauty_hdr)
        self.lbl_skin, self.sld_skin, self.val_skin = self._add_grade_slider(lay, 0, 100, 0, self._on_color_slider_changed)
        self.lbl_dehaze, self.sld_dehaze, self.val_dehaze = self._add_grade_slider(lay, -100, 100, 0, self._on_color_slider_changed)
        self.lbl_clarity, self.sld_clarity, self.val_clarity = self._add_grade_slider(lay, -100, 100, 0, self._on_color_slider_changed)
        self.lbl_sharp, self.sld_sharp, self.val_sharp = self._add_grade_slider(lay, 0, 100, 0, self._on_color_slider_changed)

        lay.addWidget(self._make_hline())

        # Lumetri / Lightroom Tone & Film FX
        self.lbl_grade_hdr = self._make_sec_label("LUMETRI / LIGHTROOM TONE")
        lay.addWidget(self.lbl_grade_hdr)
        self.lbl_exp, self.sld_exp, self.val_exp = self._add_grade_slider(lay, -150, 150, 0, self._on_color_slider_changed)
        self.lbl_cont, self.sld_cont, self.val_cont = self._add_grade_slider(lay, -60, 60, 0, self._on_color_slider_changed)
        self.lbl_high, self.sld_high, self.val_high = self._add_grade_slider(lay, -100, 100, 0, self._on_color_slider_changed)
        self.lbl_shad, self.sld_shad, self.val_shad = self._add_grade_slider(lay, -100, 100, 0, self._on_color_slider_changed)
        self.lbl_temp, self.sld_temp, self.val_temp = self._add_grade_slider(lay, 3500, 9500, 6500, self._on_color_slider_changed)
        self.lbl_vib, self.sld_vib, self.val_vib = self._add_grade_slider(lay, -100, 100, 0, self._on_color_slider_changed)
        self.lbl_sat, self.sld_sat, self.val_sat = self._add_grade_slider(lay, -100, 100, 0, self._on_color_slider_changed)
        self.lbl_vig, self.sld_vig, self.val_vig = self._add_grade_slider(lay, -100, 100, 0, self._on_color_slider_changed)
        self.lbl_grain, self.sld_grain, self.val_grain = self._add_grade_slider(lay, 0, 100, 0, self._on_color_slider_changed)

        lay.addWidget(self._make_hline())

        # 8-Band Video HSL Color Mixer right inside Video Studio!
        self.lbl_hsl_hdr = self._make_sec_label("8-BAND VIDEO HSL MIXER")
        lay.addWidget(self.lbl_hsl_hdr)
        h_grid = QtWidgets.QGridLayout()
        h_grid.setSpacing(4)
        self._hsl_grp = QtWidgets.QButtonGroup(self)
        self._hsl_grp.setExclusive(True)
        for idx, (bid, _deg, hex_c, zh_n, _en_n) in enumerate(HSL_BANDS):
            hb = QtWidgets.QPushButton(zh_n)
            hb.setCheckable(True)
            hb.setCursor(QtCore.Qt.PointingHandCursor)
            hb.setStyleSheet(
                f"QPushButton {{ background-color: #1F2430; color: #E4ECFA; border: 1px solid #323B4D; "
                f"border-left: 3px solid {hex_c}; border-radius: 4px; padding: 4px 3px; font-size: 9px; font-weight: bold; }}"
                f"QPushButton:checked {{ background-color: #253B59; color: #FFFFFF; border: 1px solid {hex_c}; border-left: 4px solid {hex_c}; }}"
            )
            hb.clicked.connect(lambda _=False, k=bid: self._select_video_hsl_band(k))
            self._hsl_grp.addButton(hb)
            self._hsl_band_btns[bid] = hb
            h_grid.addWidget(hb, idx // 4, idx % 4)
        self._hsl_band_btns[self._active_hsl_band].setChecked(True)
        lay.addLayout(h_grid)

        self.lbl_vhsl_h, self.sld_vhsl_h, self.val_vhsl_h = self._add_grade_slider(lay, -100, 100, 0, self._on_video_hsl_changed)
        self.lbl_vhsl_s, self.sld_vhsl_s, self.val_vhsl_s = self._add_grade_slider(lay, -100, 100, 0, self._on_video_hsl_changed)
        self.lbl_vhsl_l, self.sld_vhsl_l, self.val_vhsl_l = self._add_grade_slider(lay, -100, 100, 0, self._on_video_hsl_changed)

        lay.addSpacing(4)
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(6)
        self.btn_grade_reset = self._make_action_btn(self.reset_active_clip_grade)
        self.btn_grade_all = self._make_action_btn(self.apply_grade_to_all_clips, accent="teal")
        btn_row.addWidget(self.btn_grade_reset, 1)
        btn_row.addWidget(self.btn_grade_all, 1)
        lay.addLayout(btn_row)

        lay.addStretch(1)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, "Retouch/Color")

    def _build_tab_titles_srt(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(9, 9, 9, 9)
        lay.setSpacing(7)

        # T1 Independent Subtitle Track Box (Feature 3)
        self.lbl_t1_hdr = self._make_sec_label("INDEPENDENT SUBTITLE TRACK (T1)")
        lay.addWidget(self.lbl_t1_hdr)
        t1_row = QtWidgets.QHBoxLayout()
        t1_row.setSpacing(5)
        self.btn_t1_add = self._make_action_btn(self.add_t1_subtitle_at_playhead, accent="teal")
        self.btn_t1_del = self._make_small_btn(self.delete_selected_t1_subtitle, danger=True)
        t1_row.addWidget(self.btn_t1_add, 1)
        t1_row.addWidget(self.btn_t1_del)
        lay.addLayout(t1_row)

        t1_time = QtWidgets.QHBoxLayout()
        t1_time.setSpacing(5)
        self.lbl_t1_start = self._make_field_label("Start (s)")
        self.spin_t1_start = self._make_dspin(0.0, 7200.0, 0.1)
        self.spin_t1_start.valueChanged.connect(self._on_t1_time_spin_changed)
        self.lbl_t1_dur = self._make_field_label("Dur (s)")
        self.spin_t1_dur = self._make_dspin(0.25, 600.0, 0.2)
        self.spin_t1_dur.valueChanged.connect(self._on_t1_time_spin_changed)
        t1_time.addWidget(self.lbl_t1_start)
        t1_time.addWidget(self.spin_t1_start)
        t1_time.addWidget(self.lbl_t1_dur)
        t1_time.addWidget(self.spin_t1_dur)
        lay.addLayout(t1_time)

        lay.addWidget(self._make_hline())

        self.lbl_sub = self._make_field_label("Clip Caption / Dialogue")
        self.edit_sub = QtWidgets.QLineEdit()
        self.edit_sub.setStyleSheet(
            "QLineEdit { background-color: #12151C; color: #F2F6FC; border: 1px solid #2F3848; "
            "border-radius: 5px; padding: 6px 8px; font-size: 11px; }"
            "QLineEdit:focus { border-color: #4998EC; }"
        )
        self.edit_sub.textChanged.connect(self._on_subtitle_tab_changed)
        lay.addWidget(self.lbl_sub)
        lay.addWidget(self.edit_sub)

        sg = QtWidgets.QGridLayout()
        sg.setHorizontalSpacing(8)
        sg.setVerticalSpacing(7)

        self.lbl_sub_size = self._make_field_label("Font Size")
        self.spin_sub_size = QtWidgets.QSpinBox()
        self.spin_sub_size.setRange(16, 84)
        self.spin_sub_size.setValue(34)
        self.spin_sub_size.setSuffix(" px")
        self.spin_sub_size.setStyleSheet(self.spin_in.styleSheet().replace("QDoubleSpinBox", "QSpinBox"))
        self.spin_sub_size.valueChanged.connect(self._on_subtitle_tab_changed)

        self.lbl_sub_stroke = self._make_field_label("Outline Width")
        self.spin_sub_stroke = QtWidgets.QSpinBox()
        self.spin_sub_stroke.setRange(0, 10)
        self.spin_sub_stroke.setValue(3)
        self.spin_sub_stroke.setSuffix(" px")
        self.spin_sub_stroke.setStyleSheet(self.spin_sub_size.styleSheet())
        self.spin_sub_stroke.valueChanged.connect(self._on_subtitle_tab_changed)

        self.lbl_sub_pos = self._make_field_label("Position")
        self.cmb_sub_pos = QtWidgets.QComboBox()
        self.cmb_sub_pos.currentIndexChanged.connect(self._on_subtitle_tab_changed)

        self.lbl_sub_style = self._make_field_label("Caption Style")
        self.cmb_sub_style = QtWidgets.QComboBox()
        self.cmb_sub_style.currentIndexChanged.connect(self._on_subtitle_style_selected)

        sg.addWidget(self.lbl_sub_size, 0, 0)
        sg.addWidget(self.spin_sub_size, 0, 1)
        sg.addWidget(self.lbl_sub_stroke, 1, 0)
        sg.addWidget(self.spin_sub_stroke, 1, 1)
        sg.addWidget(self.lbl_sub_pos, 2, 0)
        sg.addWidget(self.cmb_sub_pos, 2, 1)
        sg.addWidget(self.lbl_sub_style, 3, 0)
        sg.addWidget(self.cmb_sub_style, 3, 1)
        lay.addLayout(sg)

        self.lbl_sub_color = self._make_field_label("Text Color")
        lay.addWidget(self.lbl_sub_color)

        sw_row = QtWidgets.QHBoxLayout()
        sw_row.setSpacing(6)
        self._sub_color_btns = []
        for hex_c in self.SUB_COLORS:
            b = QtWidgets.QPushButton()
            b.setFixedSize(28, 24)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setProperty("hexColor", hex_c)
            b.setStyleSheet(
                f"QPushButton {{ background-color: {hex_c}; border: 2px solid #2C3444; border-radius: 4px; }}"
                f"QPushButton:hover {{ border-color: #FFFFFF; }}"
            )
            b.clicked.connect(lambda _=False, c=hex_c: self._pick_subtitle_color(c))
            self._sub_color_btns.append(b)
            sw_row.addWidget(b)
        sw_row.addStretch(1)
        lay.addLayout(sw_row)

        self.chk_sub_box = QtWidgets.QCheckBox("Dark Backing Pill")
        self.chk_sub_box.setChecked(True)
        self.chk_sub_box.setStyleSheet("QCheckBox { color: #CFD8E8; font-size: 11px; border: none; }")
        self.chk_sub_box.toggled.connect(self._on_subtitle_tab_changed)
        lay.addWidget(self.chk_sub_box)

        lay.addWidget(self._make_hline())

        srt_row = QtWidgets.QHBoxLayout()
        srt_row.setSpacing(6)
        self.btn_srt_in = self._make_action_btn(self.import_srt_dialog)
        self.btn_srt_out = self._make_action_btn(self.export_srt_dialog, accent="teal")
        srt_row.addWidget(self.btn_srt_in, 1)
        srt_row.addWidget(self.btn_srt_out, 1)
        lay.addLayout(srt_row)

        lay.addStretch(1)
        self.tabs.addTab(page, "Titles")

    def _build_tab_audio_export(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(9, 9, 9, 9)
        lay.setSpacing(7)

        self.lbl_clip_vol, self.sld_clip_vol, self.val_clip_vol = self._add_grade_slider(
            lay, 0, 200, 100, self._on_audio_tab_changed
        )

        self.chk_clip_mute = QtWidgets.QCheckBox("Mute Original Audio")
        self.chk_clip_mute.setStyleSheet("QCheckBox { color: #D4DDEC; font-size: 11px; border: none; }")
        self.chk_clip_mute.toggled.connect(self._on_audio_tab_changed)
        lay.addWidget(self.chk_clip_mute)

        af_grid = QtWidgets.QGridLayout()
        af_grid.setHorizontalSpacing(6)
        af_grid.setVerticalSpacing(5)
        self.lbl_aud_fi = self._make_field_label("Fade In (s)")
        self.spin_aud_fi = self._make_dspin(0.0, 5.0, 0.2)
        self.spin_aud_fi.setValue(0.0)
        self.spin_aud_fi.valueChanged.connect(self._on_audio_tab_changed)
        self.lbl_aud_fo = self._make_field_label("Fade Out (s)")
        self.spin_aud_fo = self._make_dspin(0.0, 5.0, 0.2)
        self.spin_aud_fo.setValue(0.0)
        self.spin_aud_fo.valueChanged.connect(self._on_audio_tab_changed)
        self.lbl_bgm_fades = self._make_field_label("BGM Fade In / Out (s)")
        bgm_f_row = QtWidgets.QHBoxLayout()
        bgm_f_row.setSpacing(4)
        self.spin_bgm_fi = self._make_dspin(0.0, 5.0, 0.2)
        self.spin_bgm_fi.setValue(0.0)
        self.spin_bgm_fo = self._make_dspin(0.0, 5.0, 0.2)
        self.spin_bgm_fo.setValue(1.2)
        bgm_f_row.addWidget(self.spin_bgm_fi, 1)
        bgm_f_row.addWidget(self.spin_bgm_fo, 1)
        af_grid.addWidget(self.lbl_aud_fi, 0, 0)
        af_grid.addWidget(self.spin_aud_fi, 0, 1)
        af_grid.addWidget(self.lbl_aud_fo, 1, 0)
        af_grid.addWidget(self.spin_aud_fo, 1, 1)
        af_grid.addWidget(self.lbl_bgm_fades, 2, 0)
        af_grid.addLayout(bgm_f_row, 2, 1)
        lay.addLayout(af_grid)

        lay.addWidget(self._make_hline())

        self.chk_denoise = QtWidgets.QCheckBox("FFT Voice Denoise (afftdn)")
        self.chk_loudnorm = QtWidgets.QCheckBox("EBU R128 Loudness Leveling")
        self.chk_bgm_duck = QtWidgets.QCheckBox("Auto-Duck BGM Under Voice")
        self.chk_bgm_duck.toggled.connect(lambda _c: self.schedule_silent_audio_prewarm())
        for chk in (self.chk_denoise, self.chk_loudnorm, self.chk_bgm_duck):
            chk.setStyleSheet("QCheckBox { color: #AEE6FF; font-size: 11px; font-weight: bold; border: none; }")
            lay.addWidget(chk)

        lay.addStretch(1)

        exp_box = QtWidgets.QFrame(page)
        exp_box.setStyleSheet("QFrame { background-color: #1E2430; border: 1px solid #313B4E; border-radius: 7px; }")
        e_lay = QtWidgets.QVBoxLayout(exp_box)
        e_lay.setContentsMargins(9, 9, 9, 9)
        e_lay.setSpacing(6)

        eg = QtWidgets.QGridLayout()
        eg.setHorizontalSpacing(6)
        eg.setVerticalSpacing(6)

        self.lbl_res = self._make_field_label("Resolution")
        self.cmb_res = QtWidgets.QComboBox()
        for label, w, h in self.RESOLUTIONS:
            self.cmb_res.addItem(label, (w, h))
        self.cmb_res.setCurrentIndex(1)

        self.lbl_fps = self._make_field_label("FPS")
        self.cmb_fps = QtWidgets.QComboBox()
        for fps in self.FPS_CHOICES:
            self.cmb_fps.addItem(f"{fps} FPS", fps)
        self.cmb_fps.setCurrentIndex(1)

        self.lbl_fmt = self._make_field_label("Format")
        self.cmb_fmt = QtWidgets.QComboBox()
        for label, ext in self.EXPORT_FORMATS:
            self.cmb_fmt.addItem(label, ext)

        self.lbl_bg_fill = self._make_field_label("Aspect Fill")
        self.cmb_bg_fill = QtWidgets.QComboBox()
        self.cmb_bg_fill.addItem("Cinema Black Bars", "black")
        self.cmb_bg_fill.addItem("Frosted-Glass Blur Backdrop", "blur")
        self.cmb_res.currentIndexChanged.connect(self._sync_monitor_output_spec)
        self.cmb_bg_fill.currentIndexChanged.connect(self._sync_monitor_output_spec)

        eg.addWidget(self.lbl_res, 0, 0)
        eg.addWidget(self.cmb_res, 0, 1)
        eg.addWidget(self.lbl_fps, 1, 0)
        eg.addWidget(self.cmb_fps, 1, 1)
        eg.addWidget(self.lbl_fmt, 2, 0)
        eg.addWidget(self.cmb_fmt, 2, 1)
        eg.addWidget(self.lbl_bg_fill, 3, 0)
        eg.addWidget(self.cmb_bg_fill, 3, 1)
        e_lay.addLayout(eg)

        self.prog_bar = QtWidgets.QProgressBar()
        self.prog_bar.setRange(0, 100)
        self.prog_bar.setValue(0)
        self.prog_bar.setFixedHeight(6)
        self.prog_bar.setTextVisible(False)
        self.prog_bar.setStyleSheet(
            "QProgressBar { background-color: #131720; border: none; border-radius: 3px; }"
            "QProgressBar::chunk { background-color: #39AAFF; border-radius: 3px; }"
        )
        e_lay.addWidget(self.prog_bar)

        self.btn_export_master = self._make_action_btn(self.export_master_dialog, primary=True)
        self.btn_exp_lossless = self._make_action_btn(self.export_lossless_dialog, accent="teal")
        e_lay.addWidget(self.btn_export_master)
        e_lay.addWidget(self.btn_exp_lossless)

        lay.addWidget(exp_box)
        self.tabs.addTab(page, "Export")

    # ---------------- UI Widget Helpers ----------------

    def _make_sec_label(self, txt):
        lbl = QtWidgets.QLabel(txt)
        lbl.setStyleSheet("color: #8CA0BE; font-size: 10px; font-weight: bold; border: none;")
        return lbl

    def _make_field_label(self, txt):
        lbl = QtWidgets.QLabel(txt)
        lbl.setStyleSheet("color: #BDC8DB; font-size: 10px; border: none;")
        return lbl

    def _make_hline(self):
        sep = QtWidgets.QFrame()
        sep.setFrameShape(QtWidgets.QFrame.HLine)
        sep.setStyleSheet("background-color: #252C39; max-height: 1px; border: none;")
        return sep

    def _add_grade_slider(self, parent_lay, lo, hi, default_val, slot):
        hdr = QtWidgets.QHBoxLayout()
        lbl = self._make_field_label("")
        val_lbl = QtWidgets.QLabel(str(default_val))
        val_lbl.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        val_lbl.setStyleSheet("color: #8CC4FF; font-family: Consolas; font-size: 10px; border: none;")
        hdr.addWidget(lbl)
        hdr.addStretch(1)
        hdr.addWidget(val_lbl)
        parent_lay.addLayout(hdr)

        sld = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        sld.setRange(lo, hi)
        sld.setValue(default_val)
        sld.valueChanged.connect(slot)
        parent_lay.addWidget(sld)
        return lbl, sld, val_lbl

    def _make_dspin(self, lo, hi, step):
        sp = QtWidgets.QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setSingleStep(step)
        sp.setDecimals(2)
        sp.setStyleSheet(
            "QDoubleSpinBox { background-color: #12151D; color: #ECF2FC; border: 1px solid #303847; "
            "border-radius: 4px; padding: 3px 6px; font-size: 11px; }"
        )
        return sp

    def _make_toggle_pill(self, slot):
        b = QtWidgets.QPushButton()
        b.setCheckable(True)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setStyleSheet(
            "QPushButton { background-color: #222733; color: #CBD4E3; border: 1px solid #323A4A; "
            "border-radius: 4px; padding: 4px 7px; font-size: 10px; }"
            "QPushButton:checked { background-color: #244B76; color: #FFFFFF; border-color: #4EA3FF; font-weight: bold; }"
        )
        b.toggled.connect(slot)
        return b

    def _make_action_btn(self, cb, primary=False, accent=None):
        b = QtWidgets.QPushButton()
        b.setCursor(QtCore.Qt.PointingHandCursor)
        if primary:
            b.setStyleSheet(
                "QPushButton { background-color: #1E5791; color: #F5F9FF; border: 1px solid #4598EC; "
                "border-radius: 5px; padding: 5px 9px; font-size: 11px; font-weight: bold; }"
                "QPushButton:hover { background-color: #286EB3; }"
            )
        elif accent == "teal":
            b.setStyleSheet(
                "QPushButton { background-color: #205752; color: #ECFCF9; border: 1px solid #43968D; "
                "border-radius: 5px; padding: 5px 9px; font-size: 11px; font-weight: bold; }"
                "QPushButton:hover { background-color: #2A7069; }"
            )
        elif accent == "purple":
            b.setStyleSheet(
                "QPushButton { background-color: #3D2863; color: #F4ECFF; border: 1px solid #7C58BD; "
                "border-radius: 5px; padding: 5px 9px; font-size: 11px; font-weight: bold; }"
                "QPushButton:hover { background-color: #4E347E; }"
            )
        else:
            b.setStyleSheet(
                "QPushButton { background-color: #222732; color: #D5DCE8; border: 1px solid #323A49; "
                "border-radius: 5px; padding: 5px 9px; font-size: 11px; }"
                "QPushButton:hover { background-color: #2E3544; color: #FFFFFF; }"
            )
        b.clicked.connect(lambda _=False: cb())
        return b

    def _make_small_btn(self, cb, danger=False):
        b = QtWidgets.QPushButton()
        b.setCursor(QtCore.Qt.PointingHandCursor)
        if danger:
            b.setStyleSheet(
                "QPushButton { background-color: #382226; color: #F5C6CC; border: 1px solid #61353C; "
                "border-radius: 4px; padding: 3px 7px; font-size: 10px; font-weight: bold; }"
                "QPushButton:hover { background-color: #7A2E37; color: #FFFFFF; }"
            )
        else:
            b.setStyleSheet(
                "QPushButton { background-color: #232832; color: #CBD4E2; border: 1px solid #323947; "
                "border-radius: 4px; padding: 3px 7px; font-size: 10px; }"
                "QPushButton:hover { background-color: #313949; color: #FFFFFF; }"
            )
        b.clicked.connect(lambda _=False: cb())
        return b

    # ---------------- In-Video Canvas Mode, Direct Drawing & Direct Retouching ----------------

    def set_monitor_canvas_mode(self, mode):
        if mode in ("draw", "retouch"):
            self.stop_playback_if_running()
        self.btn_vmon_preview.setChecked(mode == "preview")
        self.btn_vmon_draw.setChecked(mode == "draw")
        self.btn_vmon_retouch.setChecked(mode == "retouch")
        self.vdraw_strip.setVisible(mode == "draw")
        self.vret_strip.setVisible(mode == "retouch")
        if mode == "retouch":
            self.tabs.setCurrentIndex(1)
        self.monitor.set_interaction_mode(mode)

    def _on_vmon_split_toggled(self, checked):
        self.monitor.set_split_compare(checked)

    def _on_safe_grid_toggled(self, checked):
        self.monitor.set_safe_grid(checked)

    def _select_in_video_draw_tool(self, tool_id):
        if tool_id in self._vdraw_tool_btns:
            self._vdraw_tool_btns[tool_id].setChecked(True)
        self.monitor.draw_tool = tool_id

    def _set_in_video_draw_color(self, qcolor):
        self.monitor.draw_color = QtGui.QColor(qcolor)
        self._highlight_vdraw_color_swatches(qcolor.name())
        self.monitor.update()

    def _highlight_vdraw_color_swatches(self, active_hex):
        up = (active_hex or "").upper()
        for b in self._vdraw_color_btns:
            hx = b.property("hexColor")
            bd = "#FFFFFF" if hx.upper() == up else "#343B4D"
            b.setStyleSheet(f"QPushButton {{ background-color: {hx}; border: 2px solid {bd}; border-radius: 3px; }}")

    def _pick_custom_draw_color(self):
        col = QtWidgets.QColorDialog.getColor(self.monitor.draw_color, self)
        if col.isValid():
            self._set_in_video_draw_color(col)

    def _on_vdraw_size_changed(self, val):
        self.monitor.draw_size = float(val)
        self.monitor.update()

    # ---------------- Onion-Skin Frame-by-Frame Cel Animation ----------------

    def _on_onion_toggled(self, checked):
        self.monitor.onion_enabled = bool(checked)
        self.btn_cel_prev.setEnabled(bool(checked))
        self.btn_cel_next.setEnabled(bool(checked))
        if checked:
            self.stop_playback_if_running()
        self._refresh_monitor_frame(force_extract=False)

    def step_anim_cel(self, delta):
        clip = self.active_clip()
        if clip is None:
            return
        self.stop_playback_if_running()
        start = self._clip_start_time(self.selected_idx)
        fps_a = float(clip.anim_fps)
        total = clip.anim_cel_total()
        cur = int(max(0.0, self._global_time - start) * fps_a + 1e-6)
        new_idx = max(0, min(total - 1, cur + int(delta)))
        self.seek_global_time(start + (new_idx + 0.02) / fps_a)

    def go_to_anim_cel(self, cel_idx):
        clip = self.active_clip()
        if clip is None:
            return
        start = self._clip_start_time(self.selected_idx)
        new_idx = max(0, min(clip.anim_cel_total() - 1, int(cel_idx)))
        self.seek_global_time(start + (new_idx + 0.02) / float(clip.anim_fps))

    # ---------------- Async Background Media Pre-Warm & Shutdown ----------------

    def _launch_prewarm(self, clips):
        todo = [c for c in clips if c is not None and os.path.exists(c.source_path)]
        if not todo:
            return
        th = MRClipPrewarmThread(self.engine, todo, self)
        th.waveformReady.connect(self._on_prewarm_waveform)
        th.finished.connect(lambda t=th: self._prewarm_threads.remove(t) if t in self._prewarm_threads else None)
        self._prewarm_threads.append(th)
        th.start()

    def _on_prewarm_waveform(self, uid, wf_img):
        if wf_img is not None and not wf_img.isNull():
            self.timeline.canvas.clip_waveforms[uid] = wf_img
            self.timeline.canvas.update()

    def shutdown_workers(self):
        self._audio_warm_timer.stop()
        self._scrub_worker.stop_worker()
        if self._audio_warm_thread is not None and self._audio_warm_thread.isRunning():
            self._audio_warm_thread.requestInterruption()
            self._audio_warm_thread.wait(4000)
        for th in list(self._prewarm_threads):
            if th.isRunning():
                th.requestInterruption()
                th.wait(8000)
        if self._export_thread is not None and self._export_thread.isRunning():
            self._export_thread.wait(120000)

    def clear_active_clip_paint(self):
        clip = self.active_clip()
        if clip is None or not clip.has_paint_overlay():
            return
        self._push_undo_snapshot()
        clip.clear_paint_layer()
        self.timeline.canvas.update()
        self._refresh_monitor_frame(force_extract=False)

    def _on_in_video_paint_finished(self):
        clip = self.active_clip()
        if clip is not None and clip.has_paint_overlay():
            clip.flush_paint_overlay_png(self.engine.work_dir())
            self.timeline.canvas.update()
            self._refresh_monitor_frame(force_extract=False)

    def _select_in_video_retouch_tool(self, tool_id):
        if tool_id in self._vret_tool_btns:
            self._vret_tool_btns[tool_id].setChecked(True)
        self.monitor.retouch_tool = tool_id

    def _on_vret_prop_changed(self, *_):
        self.monitor.retouch_size = float(self.sld_vret_sz.value())
        self.monitor.retouch_strength = self.sld_vret_str.value() / 100.0
        self.monitor.update()

    def freeze_current_frame_as_clip(self, push_undo=True):
        """Extracts the exact high-res video frame at the playhead and inserts an editable Freeze-Frame clip!"""
        clip = self.active_clip()
        if clip is None:
            return None
        if clip.is_image:
            return clip
        if push_undo:
            self._push_undo_snapshot()

        raw_hi = self.engine.extract_frame_qimage(clip.source_path, self._play_clip_time, max_w=1920)
        if raw_hi.isNull():
            return None
        raw_hi = transform_raw_frame_qimage(raw_hi, clip)
        freeze_clip = self.engine.create_clip_from_qimage(
            raw_hi, title=f"Freeze_{clip.title}", duration=1.8
        )
        freeze_clip.apply_from_retouch_params(clip.build_retouch_params())
        freeze_clip.style_preset = clip.style_preset
        freeze_clip.subtitle = clip.subtitle

        insert_pos = self.selected_idx + 1
        self.clips.insert(insert_pos, freeze_clip)
        self.selected_idx = insert_pos
        self._global_time = self._clip_start_time(insert_pos)
        self._raw_frame_key = None
        self._sync_all_views()
        if push_undo:
            self.toastRequested.emit(STRINGS[self.lang]["toast_freeze_added"])
        return freeze_clip

    def _on_in_video_retouch_step(self, tool_id, norm_p0, norm_p1, norm_radius, strength, is_first):
        clip = self.active_clip()
        if clip is None or NATIVE_DSP.lib is None:
            return
        mode = BRUSH_MODE_MAP.get(tool_id, 0)
        if mode == 0:
            return

        if is_first:
            self._push_undo_snapshot()
            if not clip.is_image:
                clip = self.freeze_current_frame_as_clip(push_undo=False)
                if clip is None:
                    return
            base_qimg = QtGui.QImage(clip.source_path)
            if base_qimg.isNull():
                return
            base_qimg = transform_raw_frame_qimage(base_qimg, clip).convertToFormat(QtGui.QImage.Format_ARGB32)
            clip.hflip = False
            clip.rotate_deg = 0
            clip.source_path = os.path.join(self.engine.work_dir(), f"vret_{uuid.uuid4().hex[:8]}.png")
            self._active_retouch_work_img = base_qimg

        work = self._active_retouch_work_img
        if work is None or work.isNull():
            return

        w, h = work.width(), work.height()
        bpl = work.bytesPerLine()
        ptr = ctypes.c_void_p(int(work.bits()))

        x0, y0 = norm_p0.x() * w, norm_p0.y() * h
        x1, y1 = norm_p1.x() * w, norm_p1.y() * h
        rad_px = max(3.0, norm_radius * w)

        dx, dy = x1 - x0, y1 - y0
        dist = math.hypot(dx, dy)
        step_px = max(2.0, rad_px * 0.32)
        steps = max(1, int(math.ceil(dist / step_px)))
        px_prev, py_prev = x0, y0
        for i in range(1, steps + 1):
            t = i / steps
            cx = x0 + dx * t
            cy = y0 + dy * t
            NATIVE_DSP.lib.mr_apply_local_brush(
                ptr, ptr, w, h, bpl, mode,
                float(px_prev), float(py_prev), float(cx), float(cy),
                float(rad_px), float(strength), 0.0, 0.0,
            )
            px_prev, py_prev = cx, cy

        self._raw_frame_img = (
            work.scaledToWidth(960, QtCore.Qt.SmoothTransformation) if w > 960 else work.copy()
        )
        self._raw_frame_key = (clip.source_path, 0.0)
        self._refresh_monitor_frame(force_extract=False)

    def _on_in_video_retouch_finished(self):
        clip = self.active_clip()
        work = self._active_retouch_work_img
        if clip is not None and work is not None and not work.isNull():
            work.save(clip.source_path, "PNG")
            clip.width = work.width()
            clip.height = work.height()
            clip.thumb = work.scaled(160, 90, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
            self._active_retouch_work_img = QtGui.QImage()
            self._raw_frame_key = None
            self.timeline.canvas.update()
            self._refresh_monitor_frame(force_extract=True)

    # ---------------- 3-Module Dynamic Link Round-Trip Sync ----------------

    def link_active_clip_to_drawing(self):
        clip = self.active_clip()
        if clip is None:
            return
        self.stop_playback_if_running()
        hi_raw = self.engine.extract_frame_qimage(clip.source_path, self._play_clip_time, max_w=1920)
        hi_raw = transform_raw_frame_qimage(hi_raw, clip)
        paint_copy = clip.paint_qimage.copy() if clip.has_paint_overlay() else QtGui.QImage()
        self.requestLinkClipToDraw.emit(self.selected_idx, hi_raw, paint_copy, clip.title)

    def link_active_clip_to_retouch(self):
        clip = self.active_clip()
        if clip is None:
            return
        self.stop_playback_if_running()
        hi_raw = self.engine.extract_frame_qimage(clip.source_path, self._play_clip_time, max_w=1920)
        hi_raw = transform_raw_frame_qimage(hi_raw, clip)
        rp = clip.build_retouch_params()
        self.requestLinkClipToRetouch.emit(self.selected_idx, hi_raw, rp, clip.title)

    def apply_linked_drawing_to_clip(self, clip_idx, composite_qimage, overlay_only_qimage=None):
        """Updates target clip in-place when user finishes multi-layer drawing in Drawing Studio!"""
        if not (0 <= clip_idx < len(self.clips)) or composite_qimage is None or composite_qimage.isNull():
            return False
        self._push_undo_snapshot()
        clip = self.clips[clip_idx]
        if clip.is_image:
            out_png = os.path.join(self.engine.work_dir(), f"linked_draw_{uuid.uuid4().hex[:8]}.png")
            composite_qimage.save(out_png, "PNG")
            clip.source_path = out_png
            clip.width = composite_qimage.width()
            clip.height = composite_qimage.height()
            clip.hflip = False
            clip.rotate_deg = 0
            clip.clear_paint_layer()
            clip.thumb = composite_qimage.scaled(160, 90, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        elif overlay_only_qimage is not None and not overlay_only_qimage.isNull():
            # Moving video clip: store non-paper transparent layers as persistent paint overlay over moving video!
            clip.paint_qimage = overlay_only_qimage.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
            clip.has_paint = True
            clip.flush_paint_overlay_png(self.engine.work_dir())
        self.selected_idx = clip_idx
        self._raw_frame_key = None
        self._sync_all_views()
        return True

    def apply_linked_retouch_to_clip(self, clip_idx, edited_base_qimage, retouch_params):
        """Updates target clip in-place with pixel retouches (Liquify/Heal/Clone/Crop) AND Curves/8-Band HSL/Beauty!"""
        if not (0 <= clip_idx < len(self.clips)):
            return False
        self._push_undo_snapshot()
        clip = self.clips[clip_idx]
        if clip.is_image and edited_base_qimage is not None and not edited_base_qimage.isNull():
            out_png = os.path.join(self.engine.work_dir(), f"linked_ret_{uuid.uuid4().hex[:8]}.png")
            edited_base_qimage.save(out_png, "PNG")
            clip.source_path = out_png
            clip.width = edited_base_qimage.width()
            clip.height = edited_base_qimage.height()
            clip.hflip = False
            clip.rotate_deg = 0
            clip.thumb = edited_base_qimage.scaled(160, 90, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        if retouch_params is not None:
            clip.apply_from_retouch_params(retouch_params)
        self.selected_idx = clip_idx
        self._raw_frame_key = None
        self._sync_all_views()
        return True

    # ---------------- NLE Keyboard Shortcuts ----------------

    def _register_nle_shortcuts(self):
        sc_split = QtWidgets.QShortcut(QtGui.QKeySequence("Ctrl+B"), self)
        sc_split.activated.connect(lambda: self.split_at_playhead() if self.isVisible() else None)

    def keyPressEvent(self, event):
        fw = QtWidgets.QApplication.focusWidget()
        if isinstance(fw, (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox)):
            super().keyPressEvent(event)
            return
        k = event.key()
        if k in (QtCore.Qt.Key_Space, QtCore.Qt.Key_K):
            self.toggle_play()
            event.accept()
        elif k == QtCore.Qt.Key_J:
            self.seek_global_time(max(0.0, self._global_time - 0.2))
            event.accept()
        elif k == QtCore.Qt.Key_L:
            self.seek_global_time(min(self.total_timeline_duration(), self._global_time + 0.2))
            event.accept()
        elif k == QtCore.Qt.Key_I:
            self.set_in_at_playhead()
            event.accept()
        elif k == QtCore.Qt.Key_O:
            self.set_out_at_playhead()
            event.accept()
        elif k == QtCore.Qt.Key_C:
            self.split_at_playhead()
            event.accept()
        elif k == QtCore.Qt.Key_M:
            self.toggle_beat_marker_at_playhead()
            event.accept()
        elif k in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            self.delete_selected_item()
            event.accept()
        else:
            super().keyPressEvent(event)

    # ---------------- 30-Step Video Undo / Redo ----------------

    def _capture_state(self):
        return {
            "clips": [c.clone() for c in self.clips],
            "pips": [p.clone() for p in self.pip_overlays],
            "t1_subs": [s.clone() for s in self.subtitle_segments],
            "sel_v1": self.selected_idx,
            "sel_v2": self.selected_pip_idx,
            "sel_t1": self.selected_t1_idx,
            "bgm": self.bgm_path,
            "bgm_vol": self.slider_bgm_vol.value(),
        }

    def _push_undo_snapshot(self):
        self._undo_stack.append(self._capture_state())
        if len(self._undo_stack) > 30:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self.modified = True
        self.schedule_silent_audio_prewarm()

    def _restore_state(self, st):
        self.stop_playback_if_running()
        self.clips = [c.clone() for c in st["clips"]]
        self.pip_overlays = [p.clone() for p in st["pips"]]
        self.subtitle_segments = [s.clone() for s in st.get("t1_subs", [])]
        self.selected_idx = min(st["sel_v1"], len(self.clips) - 1) if self.clips else -1
        self.selected_pip_idx = min(st["sel_v2"], len(self.pip_overlays) - 1) if self.pip_overlays else -1
        self.selected_t1_idx = min(st.get("sel_t1", -1), len(self.subtitle_segments) - 1) if self.subtitle_segments else -1
        self._raw_frame_key = None
        self.set_bgm_file(st["bgm"], push_undo=False)
        self.slider_bgm_vol.setValue(st["bgm_vol"])
        self._sync_all_views()

    def undo_video(self):
        if not self._undo_stack:
            return
        self._redo_stack.append(self._capture_state())
        self._restore_state(self._undo_stack.pop())

    def redo_video(self):
        if not self._redo_stack:
            return
        self._undo_stack.append(self._capture_state())
        self._restore_state(self._redo_stack.pop())

    # ---------------- Multi-Track State, Time Mapping & Scrubbing ----------------

    def total_timeline_duration(self):
        v1 = sum(c.effective_duration for c in self.clips)
        v2 = max((p.start_time + p.duration for p in self.pip_overlays), default=0.0)
        t1 = max((s.start_time + s.duration for s in self.subtitle_segments), default=0.0)
        return max(v1, v2, t1, 0.0)

    def active_clip(self):
        if 0 <= self.selected_idx < len(self.clips):
            return self.clips[self.selected_idx]
        return None

    def active_pip(self):
        if 0 <= self.selected_pip_idx < len(self.pip_overlays):
            return self.pip_overlays[self.selected_pip_idx]
        return None

    def active_t1_sub(self):
        if 0 <= self.selected_t1_idx < len(self.subtitle_segments):
            return self.subtitle_segments[self.selected_t1_idx]
        return None

    def _clip_start_time(self, idx):
        return sum(c.effective_duration for c in self.clips[: max(0, idx)])

    def _global_to_clip_and_source_time(self, global_sec):
        if not self.clips:
            return -1, 0.0, 0.0
        cur = 0.0
        for idx, c in enumerate(self.clips):
            dur = c.effective_duration
            if global_sec <= cur + dur or idx == len(self.clips) - 1:
                local_eff = max(0.0, min(dur, global_sec - cur))
                prog = local_eff / max(0.05, dur)
                if c.is_image:
                    src_t = 0.0
                elif c.reverse:
                    src_t = max(c.trim_in, c.trim_out - local_eff * c.speed)
                else:
                    src_t = min(c.trim_out, c.trim_in + local_eff * c.speed)
                return idx, src_t, prog
            cur += dur
        return len(self.clips) - 1, self.clips[-1].trim_out, 1.0

    def add_clip(self, clip):
        self._push_undo_snapshot()
        self.clips.append(clip)
        self.selected_pip_idx = -1
        self.select_clip(len(self.clips) - 1)
        self._launch_prewarm([clip])

    def add_clips(self, clip_list):
        if not clip_list:
            return
        self._push_undo_snapshot()
        start_i = len(self.clips)
        self.clips.extend(clip_list)
        self.selected_pip_idx = -1
        self.select_clip(start_i)
        self._launch_prewarm(list(clip_list))

    def add_pip_overlay(self, pip_item):
        self._push_undo_snapshot()
        pip_item.start_time = round(self._global_time, 2)
        tot = sum(c.effective_duration for c in self.clips)
        if tot > 0.3:
            pip_item.duration = min(pip_item.duration, max(0.8, tot - pip_item.start_time))
        self.pip_overlays.append(pip_item)
        self.select_pip(len(self.pip_overlays) - 1)

    def _ensure_clip_waveform(self, clip):
        if clip.has_audio and clip.uid not in self.timeline.canvas.clip_waveforms:
            wf = self.engine.generate_audio_waveform_qimage(clip.source_path, width=360, height=36, color="#49D8FF")
            if not wf.isNull():
                self.timeline.canvas.clip_waveforms[clip.uid] = wf

    def select_clip(self, index):
        if not self.clips:
            self.selected_idx = -1
            self._sync_all_views()
            return
        self.selected_idx = max(0, min(len(self.clips) - 1, index))
        self.selected_pip_idx = -1
        self._global_time = self._clip_start_time(self.selected_idx)
        self._play_clip_time = self.clips[self.selected_idx].trim_in
        self._sync_all_views()

    def select_pip(self, pip_index):
        if not (0 <= pip_index < len(self.pip_overlays)):
            self.selected_pip_idx = -1
        else:
            self.selected_pip_idx = pip_index
            self.tabs.setCurrentIndex(0)
        self._sync_all_views()

    def seek_global_time(self, global_sec):
        tot = self.total_timeline_duration()
        self._global_time = max(0.0, min(tot, float(global_sec)))
        c_idx, src_t, _prog = self._global_to_clip_and_source_time(self._global_time)
        if c_idx >= 0 and c_idx != self.selected_idx:
            self.selected_idx = c_idx
            self._populate_inspector()
        self._play_clip_time = src_t
        self._sync_time_widgets()
        self._refresh_monitor_frame(force_extract=False, interactive_scrub=True)
        self.timeline.canvas.selected_v1 = self.selected_idx
        self.timeline.set_playhead(self._global_time)

    def select_t1_subtitle(self, t1_idx):
        if not (0 <= t1_idx < len(self.subtitle_segments)):
            self.selected_t1_idx = -1
        else:
            self.selected_t1_idx = t1_idx
            self.selected_pip_idx = -1
            self.tabs.setCurrentIndex(2)
            seg = self.subtitle_segments[t1_idx]
            if not (seg.start_time <= self._global_time <= seg.start_time + seg.duration):
                self._global_time = seg.start_time + 0.05
        self._sync_all_views()

    def _sync_all_views(self):
        self.timeline.canvas.clips = self.clips
        self.timeline.canvas.pip_overlays = self.pip_overlays
        self.timeline.canvas.subtitle_segments = self.subtitle_segments
        self.timeline.canvas.selected_v1 = self.selected_idx
        self.timeline.canvas.selected_v2 = self.selected_pip_idx
        self.timeline.canvas.selected_t1 = self.selected_t1_idx
        self.timeline.set_playhead(self._global_time)
        self.timeline.refresh()

        tot = self.total_timeline_duration()
        pip_tag = f" · {len(self.pip_overlays)} V2" if self.pip_overlays else ""
        t1_tag = f" · {len(self.subtitle_segments)} T1" if self.subtitle_segments else ""
        self.lbl_total_dur.setText(f"{len(self.clips)} V1{pip_tag}{t1_tag} · {tot:.1f}s")

        self._populate_inspector()
        self._sync_time_widgets()
        self._refresh_monitor_frame(force_extract=False)

    def _sync_time_widgets(self):
        tot = self.total_timeline_duration()
        val = int(round((self._global_time / max(0.1, tot)) * 1000)) if tot > 0.01 else 0
        self.slider_scrub.blockSignals(True)
        self.slider_scrub.setValue(max(0, min(1000, val)))
        self.slider_scrub.blockSignals(False)

        def _fmt(sec):
            mm = int(sec) // 60
            ss = sec - mm * 60
            return f"{mm:02d}:{ss:04.1f}"

        self.lbl_timecode.setText(f"{_fmt(self._global_time)} / {_fmt(tot)}")

    def _on_scrub_slider(self, val):
        tot = self.total_timeline_duration()
        if tot <= 0.01:
            return
        self.seek_global_time((val / 1000.0) * tot)

    # ---------------- Real-Time 60fps Graded & Painted Monitor Rendering ----------------

    def _get_pip_preview_image(self, pip_item):
        key = (pip_item.source_path, pip_item.chroma_key)
        if key in self._pip_img_cache:
            return self._pip_img_cache[key]
        raw = self.engine.extract_frame_qimage(pip_item.source_path, 0.0, max_w=360)
        processed = _apply_preview_chroma_key(raw, pip_item.chroma_key)
        self._pip_img_cache[key] = processed
        return processed

    def _on_async_scrub_frame_ready(self, source_path, ts, qimg):
        clip = self.active_clip()
        if clip is None or clip.source_path != source_path or qimg.isNull():
            return
        if abs(ts - self._play_clip_time) <= 0.16 or self._raw_frame_img.isNull():
            self._raw_frame_key = (clip.source_path, round(ts, 2))
            self._raw_frame_img = qimg
            self._refresh_monitor_frame(force_extract=False, interactive_scrub=False)

    def _refresh_monitor_frame(self, force_extract=False, interactive_scrub=False):
        if not self.clips:
            self.monitor.set_monitor_state(QtGui.QImage(), QtGui.QImage(), None, 0.0, [])
            return

        c_idx, src_t, prog = self._global_to_clip_and_source_time(self._global_time)
        clip = self.clips[c_idx] if 0 <= c_idx < len(self.clips) else self.active_clip()
        if clip is None:
            self.monitor.set_monitor_state(QtGui.QImage(), QtGui.QImage(), None, 0.0, [])
            return

        cache_key = (clip.source_path, 0.0 if clip.is_image else round(src_t, 2))
        if force_extract or cache_key != self._raw_frame_key or self._raw_frame_img.isNull():
            cached = GLOBAL_FRAME_CACHE.get(clip.source_path, 0.0 if clip.is_image else src_t, 960)
            if cached is not None and not force_extract:
                self._raw_frame_key = cache_key
                self._raw_frame_img = cached
            elif interactive_scrub and (not clip.is_image) and (not self._raw_frame_img.isNull()) and (not force_extract):
                # Non-blocking 60fps scrub: display latest cached frame while worker decodes exact newest position!
                self._scrub_worker.request_frame(clip.source_path, src_t, max_w=960)
            else:
                self._raw_frame_key = cache_key
                self._raw_frame_img = self.engine.extract_frame_qimage(clip.source_path, src_t, max_w=960)

        raw_oriented = transform_raw_frame_qimage(self._raw_frame_img, clip)
        clip_start = self._clip_start_time(c_idx)
        cel_total = clip.anim_cel_total()
        cel_idx = min(cel_total - 1, int(max(0.0, self._global_time - clip_start) * clip.anim_fps + 1e-6))
        self.monitor.cel_idx = cel_idx
        self.monitor.cel_total = cel_total
        self.lbl_cel_idx.setText(f"{cel_idx + 1}/{cel_total}")
        graded = preview_grade_qimage(self._raw_frame_img, clip, anim_cel_idx=cel_idx)

        active_pips = []
        for idx, pip in enumerate(self.pip_overlays):
            if pip.start_time <= self._global_time + 1e-3 <= pip.start_time + pip.duration + 1e-3:
                p_img = self._get_pip_preview_image(pip)
                active_pips.append((p_img, pip, idx == self.selected_pip_idx))

        active_t1 = [
            s for s in self.subtitle_segments
            if s.start_time <= self._global_time + 1e-3 <= s.start_time + s.duration + 1e-3
        ]

        self.monitor.set_monitor_state(
            graded, raw_qimg=raw_oriented, clip=clip, clip_progress=prog,
            pip_renders=active_pips, global_time=self._global_time, t1_subs=active_t1,
        )

    # ---------------- Populate & Sync 4-Tab Inspector ----------------

    def _populate_inspector(self):
        self._updating_inspector = True
        try:
            clip = self.active_clip()
            has_clip = clip is not None
            for w in (
                self.spin_in, self.spin_out, self.cmb_speed, self.btn_reverse, self.btn_hflip, self.btn_rot90,
                self.chk_fade_in, self.chk_fade_out, self.cmb_motion, self.cmb_trans, self.spin_trans_dur,
                self.sld_skin, self.sld_dehaze, self.sld_clarity, self.sld_sharp,
                self.sld_exp, self.sld_cont, self.sld_high, self.sld_shad, self.sld_temp,
                self.sld_vib, self.sld_sat, self.sld_vig, self.sld_grain,
                self.sld_vhsl_h, self.sld_vhsl_s, self.sld_vhsl_l,
                self.edit_sub, self.spin_sub_size, self.spin_sub_stroke, self.cmb_sub_pos, self.cmb_sub_style, self.chk_sub_box,
                self.sld_clip_vol, self.chk_clip_mute, self.spin_aud_fi, self.spin_aud_fo,
            ):
                w.setEnabled(has_clip)

            if clip is not None:
                self.spin_in.setEnabled(not clip.is_image)
                max_dur = 600.0 if clip.is_image else max(0.5, clip.source_duration)
                self.spin_in.setMaximum(max_dur)
                self.spin_out.setMaximum(max_dur)
                self.spin_in.setValue(0.0 if clip.is_image else clip.trim_in)
                self.spin_out.setValue(clip.trim_out)

                s_idx = self.cmb_speed.findData(clip.speed)
                self.cmb_speed.setCurrentIndex(s_idx if s_idx >= 0 else 3)
                self.cmb_speed.setEnabled(not clip.is_image)

                self.btn_reverse.setEnabled(not clip.is_image)
                self.btn_reverse.setChecked(clip.reverse)
                self.btn_hflip.setChecked(clip.hflip)
                self.chk_fade_in.setChecked(clip.fade_in)
                self.chk_fade_out.setChecked(clip.fade_out)

                m_idx = self.cmb_motion.findData(clip.motion)
                self.cmb_motion.setCurrentIndex(max(0, m_idx))
                t_idx = self.cmb_trans.findData(clip.transition)
                self.cmb_trans.setCurrentIndex(max(0, t_idx))
                self.spin_trans_dur.setValue(clip.transition_dur)

                # Tab 2: Retouch & Color
                for pid, btn in self._preset_btns.items():
                    btn.setChecked(pid == clip.style_preset)
                self.sld_skin.setValue(int(clip.skin_smooth))
                self.sld_dehaze.setValue(int(clip.dehaze))
                self.sld_clarity.setValue(int(clip.clarity))
                self.sld_sharp.setValue(int(round(clip.sharpen * 100)))
                self.sld_exp.setValue(int(round(clip.exposure * 100)))
                self.sld_cont.setValue(int(round(clip.contrast)))
                self.sld_high.setValue(int(clip.highlights))
                self.sld_shad.setValue(int(clip.shadows))
                self.sld_temp.setValue(int(clip.temperature))
                self.sld_vib.setValue(int(clip.vibrance))
                self.sld_sat.setValue(int(round(clip.saturation)))
                self.sld_vig.setValue(int(clip.vignette))
                self.sld_grain.setValue(int(clip.grain))
                self._sync_video_hsl_sliders(clip)
                self._update_color_value_labels(clip)

                # Sync Video .cube 3D LUT controls
                eg = getattr(clip, "extra_grade", {}) or {}
                lpath = eg.get("cube_lut_path", "")
                lstr = int(eg.get("cube_lut_strength", 100))
                self.sld_vid_lut_str.setValue(lstr)
                self.val_vid_lut_str.setText(f"{lstr}%")
                if lpath and os.path.exists(lpath):
                    self.lbl_vid_lut_name.setText(f"LUT: {os.path.basename(lpath)}")
                else:
                    self.lbl_vid_lut_name.setText(STRINGS[self.lang]["vid_lut_none"])

                # Tab 3: Titles (T1 Independent Subtitle if selected, else Clip subtitle)
                t1_seg = self.active_t1_sub()
                self.spin_t1_start.setEnabled(t1_seg is not None)
                self.spin_t1_dur.setEnabled(t1_seg is not None)
                self.btn_t1_del.setEnabled(t1_seg is not None)
                if t1_seg is not None:
                    self.spin_t1_start.setValue(t1_seg.start_time)
                    self.spin_t1_dur.setValue(t1_seg.duration)
                    self.edit_sub.setText(t1_seg.text)
                    self.spin_sub_size.setValue(t1_seg.sub_size)
                    self.spin_sub_stroke.setValue(t1_seg.sub_stroke)
                    p_idx = self.cmb_sub_pos.findData(t1_seg.sub_pos)
                    self.cmb_sub_pos.setCurrentIndex(max(0, p_idx))
                    st_idx = self.cmb_sub_style.findData(getattr(t1_seg, "sub_style", "classic"))
                    self.cmb_sub_style.setCurrentIndex(max(0, st_idx))
                    self.chk_sub_box.setChecked(t1_seg.sub_box)
                    self._highlight_sub_color_swatch(t1_seg.sub_color)
                else:
                    self.edit_sub.setText(clip.subtitle)
                    self.spin_sub_size.setValue(clip.sub_size)
                    self.spin_sub_stroke.setValue(clip.sub_stroke)
                    p_idx = self.cmb_sub_pos.findData(clip.sub_pos)
                    self.cmb_sub_pos.setCurrentIndex(max(0, p_idx))
                    st_idx = self.cmb_sub_style.findData(getattr(clip, "sub_style", "classic"))
                    self.cmb_sub_style.setCurrentIndex(max(0, st_idx))
                    self.chk_sub_box.setChecked(clip.sub_box)
                    self._highlight_sub_color_swatch(clip.sub_color)

                # Tab 4: Audio
                self.sld_clip_vol.setValue(int(round(clip.volume * 100)))
                self.val_clip_vol.setText(f"{int(round(clip.volume * 100))}%")
                self.chk_clip_mute.setChecked(clip.muted)
                self.spin_aud_fi.setValue(float(getattr(clip, "audio_fade_in", 0.0)))
                self.spin_aud_fo.setValue(float(getattr(clip, "audio_fade_out", 0.0)))

            pip = self.active_pip() or (self.pip_overlays[0] if self.pip_overlays else None)
            has_pip = pip is not None
            self.pip_box.setEnabled(has_pip)
            if has_pip:
                self.spin_pip_start.setValue(pip.start_time)
                self.spin_pip_dur.setValue(pip.duration)
                pp_idx = self.cmb_pip_pos.findData(pip.position)
                self.cmb_pip_pos.setCurrentIndex(max(0, pp_idx))
                self.spin_pip_scale.setValue(pip.scale_pct)
                pk_idx = self.cmb_pip_key.findData(pip.chroma_key)
                self.cmb_pip_key.setCurrentIndex(max(0, pk_idx))
                pa_idx = self.cmb_pip_anim.findData(getattr(pip, "keyframe_anim", "none"))
                self.cmb_pip_anim.setCurrentIndex(max(0, pa_idx))
                is_custom_kf = (getattr(pip, "keyframe_anim", "none") == "custom")
                self.pip_custom_kf_box.setVisible(is_custom_kf)
                self.sp_kf_sx.setValue(float(getattr(pip, "kf_start_x", 0.20)))
                self.sp_kf_sy.setValue(float(getattr(pip, "kf_start_y", 0.58)))
                self.sp_kf_ss.setValue(float(getattr(pip, "kf_start_scale", 0.85)))
                self.sp_kf_so.setValue(float(getattr(pip, "kf_start_opacity", 1.0)))
                self.sp_kf_ex.setValue(float(getattr(pip, "kf_end_x", 0.76)))
                self.sp_kf_ey.setValue(float(getattr(pip, "kf_end_y", 0.44)))
                self.sp_kf_es.setValue(float(getattr(pip, "kf_end_scale", 1.15)))
                self.sp_kf_eo.setValue(float(getattr(pip, "kf_end_opacity", 1.0)))
        finally:
            self._updating_inspector = False

    def _update_color_value_labels(self, clip):
        self.val_skin.setText(f"{int(clip.skin_smooth)}%")
        self.val_dehaze.setText(f"{int(clip.dehaze):+d}")
        self.val_clarity.setText(f"{int(clip.clarity):+d}")
        self.val_sharp.setText(f"{int(round(clip.sharpen * 100))}%")
        self.val_exp.setText(f"{clip.exposure:+.2f} EV")
        self.val_cont.setText(f"{int(round(clip.contrast)):+d}")
        self.val_high.setText(f"{int(clip.highlights):+d}")
        self.val_shad.setText(f"{int(clip.shadows):+d}")
        self.val_temp.setText(f"{int(clip.temperature)}K")
        self.val_vib.setText(f"{int(clip.vibrance):+d}")
        self.val_sat.setText(f"{int(round(clip.saturation)):+d}")
        self.val_vig.setText(f"{int(clip.vignette):+d}")
        self.val_grain.setText(f"{int(clip.grain)}%")

    def _select_video_hsl_band(self, band_id):
        self._active_hsl_band = band_id
        if band_id in self._hsl_band_btns:
            self._hsl_band_btns[band_id].setChecked(True)
        clip = self.active_clip()
        if clip is not None:
            self._updating_inspector = True
            try:
                self._sync_video_hsl_sliders(clip)
            finally:
                self._updating_inspector = False

    def _sync_video_hsl_sliders(self, clip):
        hv, sv, lv = clip.hsl.get(self._active_hsl_band, [0, 0, 0])
        self.sld_vhsl_h.setValue(hv)
        self.sld_vhsl_s.setValue(sv)
        self.sld_vhsl_l.setValue(lv)
        self.val_vhsl_h.setText(f"{hv:+d}")
        self.val_vhsl_s.setText(f"{sv:+d}")
        self.val_vhsl_l.setText(f"{lv:+d}")

    def _on_video_hsl_changed(self, *_):
        if self._updating_inspector:
            return
        clip = self.active_clip()
        if clip is None:
            return
        hv = self.sld_vhsl_h.value()
        sv = self.sld_vhsl_s.value()
        lv = self.sld_vhsl_l.value()
        clip.hsl[self._active_hsl_band] = [hv, sv, lv]
        self.val_vhsl_h.setText(f"{hv:+d}")
        self.val_vhsl_s.setText(f"{sv:+d}")
        self.val_vhsl_l.setText(f"{lv:+d}")
        self.timeline.canvas.update()
        self._refresh_monitor_frame(force_extract=False)

    def _highlight_sub_color_swatch(self, active_hex):
        up = (active_hex or "#FFFFFF").upper()
        for b in self._sub_color_btns:
            hx = b.property("hexColor")
            border = "#FFFFFF" if hx.upper() == up else "#2C3444"
            b.setStyleSheet(f"QPushButton {{ background-color: {hx}; border: 2px solid {border}; border-radius: 4px; }}")

    def _on_edit_tab_changed(self, *_):
        if self._updating_inspector:
            return
        clip = self.active_clip()
        if clip is None:
            return
        if clip.is_image:
            clip.trim_in = 0.0
            clip.trim_out = max(0.3, self.spin_out.value())
            clip.source_duration = clip.trim_out
            clip.speed = 1.0
        else:
            tin = self.spin_in.value()
            tout = max(tin + 0.15, self.spin_out.value())
            clip.trim_in = tin
            clip.trim_out = min(clip.source_duration, tout)
            clip.speed = float(self.cmb_speed.currentData() or 1.0)
            clip.reverse = self.btn_reverse.isChecked()

        clip.hflip = self.btn_hflip.isChecked()
        clip.fade_in = self.chk_fade_in.isChecked()
        clip.fade_out = self.chk_fade_out.isChecked()
        clip.motion = self.cmb_motion.currentData() or "none"
        clip.transition = self.cmb_trans.currentData() or "none"
        clip.transition_dur = self.spin_trans_dur.value()
        self._sync_all_views()

    def _rotate_active_clip_90(self):
        clip = self.active_clip()
        if clip is None:
            return
        self._push_undo_snapshot()
        clip.rotate_deg = (clip.rotate_deg + 90) % 360
        self._refresh_monitor_frame(force_extract=False)

    def _on_pip_inspector_changed(self, *_):
        if self._updating_inspector:
            return
        pip = self.active_pip() or (self.pip_overlays[0] if self.pip_overlays else None)
        if pip is None:
            return
        pip.start_time = self.spin_pip_start.value()
        pip.duration = self.spin_pip_dur.value()
        new_pos = self.cmb_pip_pos.currentData() or "br"
        if self.sender() is self.cmb_pip_pos:
            pip.custom_x = None
            pip.custom_y = None
        pip.position = new_pos
        pip.scale_pct = self.spin_pip_scale.value()
        pip.chroma_key = self.cmb_pip_key.currentData() or "none"
        pip.keyframe_anim = self.cmb_pip_anim.currentData() or "none"
        self.pip_custom_kf_box.setVisible(pip.keyframe_anim == "custom")
        pip.kf_start_x = float(self.sp_kf_sx.value())
        pip.kf_start_y = float(self.sp_kf_sy.value())
        pip.kf_start_scale = float(self.sp_kf_ss.value())
        pip.kf_start_opacity = float(self.sp_kf_so.value())
        pip.kf_end_x = float(self.sp_kf_ex.value())
        pip.kf_end_y = float(self.sp_kf_ey.value())
        pip.kf_end_scale = float(self.sp_kf_es.value())
        pip.kf_end_opacity = float(self.sp_kf_eo.value())
        self.timeline.refresh()
        self._refresh_monitor_frame(force_extract=False)

    def _on_v1_clip_trimmed_on_timeline(self, clip_idx, new_in, new_out, is_final):
        if not (0 <= clip_idx < len(self.clips)):
            return
        if not self._v1_trim_undo_pushed:
            self._push_undo_snapshot()
            self._v1_trim_undo_pushed = True
        c = self.clips[clip_idx]
        if c.is_image:
            c.trim_in = 0.0
            c.trim_out = max(0.3, float(new_out))
            c.source_duration = c.trim_out
        else:
            c.trim_in = max(0.0, float(new_in))
            c.trim_out = max(c.trim_in + 0.15, min(c.source_duration, float(new_out)))
        if is_final:
            self._v1_trim_undo_pushed = False
        self._sync_all_views()

    def _on_v1_clip_reordered_on_timeline(self, old_idx, new_idx):
        if not (0 <= old_idx < len(self.clips) and 0 <= new_idx < len(self.clips)) or old_idx == new_idx:
            return
        self._push_undo_snapshot()
        c = self.clips.pop(old_idx)
        self.clips.insert(new_idx, c)
        self.select_clip(new_idx)

    def _on_pip_resized_on_timeline(self, pip_idx, new_start, new_dur, is_final):
        if 0 <= pip_idx < len(self.pip_overlays):
            p = self.pip_overlays[pip_idx]
            p.start_time = max(0.0, float(new_start))
            p.duration = max(0.3, float(new_dur))
            self.selected_pip_idx = pip_idx
            self._populate_inspector()
            self._sync_time_widgets()
            self._refresh_monitor_frame(force_extract=False)

    def add_t1_subtitle_at_playhead(self, text=None, start_time=None, duration=2.2):
        self._push_undo_snapshot()
        st = round(self._global_time if start_time is None else float(start_time), 2)
        default_txt = ("新字幕台词" if self.lang == "zh" else "New Subtitle") if text is None else text
        seg = SubtitleSegmentItem(text=default_txt, start_time=st, duration=float(duration))
        self.subtitle_segments.append(seg)
        self.select_t1_subtitle(len(self.subtitle_segments) - 1)
        return seg

    def delete_selected_t1_subtitle(self):
        if 0 <= self.selected_t1_idx < len(self.subtitle_segments):
            self._push_undo_snapshot()
            self.subtitle_segments.pop(self.selected_t1_idx)
            self.selected_t1_idx = min(self.selected_t1_idx, len(self.subtitle_segments) - 1) if self.subtitle_segments else -1
            self._sync_all_views()

    def _on_t1_sub_changed_on_timeline(self, t1_idx, new_start, new_dur, is_final):
        if not (0 <= t1_idx < len(self.subtitle_segments)):
            return
        if not self._t1_drag_undo_pushed:
            self._push_undo_snapshot()
            self._t1_drag_undo_pushed = True
        seg = self.subtitle_segments[t1_idx]
        seg.start_time = max(0.0, float(new_start))
        seg.duration = max(0.25, float(new_dur))
        if is_final:
            self._t1_drag_undo_pushed = False
        self.selected_t1_idx = t1_idx
        self._populate_inspector()
        self._refresh_monitor_frame(force_extract=False)

    def _on_t1_time_spin_changed(self, *_):
        if self._updating_inspector:
            return
        seg = self.active_t1_sub()
        if seg is None:
            return
        seg.start_time = float(self.spin_t1_start.value())
        seg.duration = max(0.25, float(self.spin_t1_dur.value()))
        self.timeline.refresh()
        self._refresh_monitor_frame(force_extract=False)

    def refresh_shared_retouch_presets(self):
        s = STRINGS[self.lang]
        self._shared_retouch_presets_cache = load_user_retouch_presets()
        self.cmb_shared_preset.blockSignals(True)
        self.cmb_shared_preset.clear()
        self.cmb_shared_preset.addItem(s["vid_shared_preset_ph"], "")
        for item in self._shared_retouch_presets_cache:
            self.cmb_shared_preset.addItem(f"★ {item.get('name', 'Preset')}", item.get("id", ""))
        self.cmb_shared_preset.blockSignals(False)

    def _on_shared_retouch_preset_selected(self, idx):
        pid = self.cmb_shared_preset.itemData(idx)
        clip = self.active_clip()
        if not pid or clip is None:
            return
        for item in self._shared_retouch_presets_cache:
            if item.get("id") == pid:
                self._push_undo_snapshot()
                rp = RetouchParams()
                rp.load_from_dict(item.get("params", {}))
                clip.apply_from_retouch_params(rp)
                self._populate_inspector()
                self.timeline.canvas.update()
                self._refresh_monitor_frame(force_extract=False)
                break

    def load_video_cube_lut_path(self, path):
        clip = self.active_clip()
        if clip is None or not path or not os.path.exists(path):
            return False
        entry = load_cube_lut_file(path)
        if entry is None:
            return False
        self._push_undo_snapshot()
        eg = dict(getattr(clip, "extra_grade", {}) or {})
        eg["cube_lut_path"] = os.path.abspath(path)
        eg["cube_lut_strength"] = int(self.sld_vid_lut_str.value())
        clip.extra_grade = eg
        self._populate_inspector()
        self.timeline.canvas.update()
        self._refresh_monitor_frame(force_extract=False)
        self.toastRequested.emit(f"{STRINGS[self.lang]['toast_lut_loaded']}{entry[0]} ({entry[1]}³)")
        return True

    def import_video_cube_lut_dialog(self):
        s = STRINGS[self.lang]
        if self.active_clip() is None:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, s["vid_lut_load"], os.path.expanduser("~"), "3D CUBE LUT (*.cube)"
        )
        if path and os.path.exists(path):
            try:
                self.load_video_cube_lut_path(path)
            except Exception as exc:
                self.toastRequested.emit(str(exc))

    def clear_video_cube_lut(self):
        clip = self.active_clip()
        if clip is None:
            return
        eg = dict(getattr(clip, "extra_grade", {}) or {})
        if not eg.get("cube_lut_path"):
            return
        self._push_undo_snapshot()
        eg.pop("cube_lut_path", None)
        clip.extra_grade = eg
        self._populate_inspector()
        self.timeline.canvas.update()
        self._refresh_monitor_frame(force_extract=False)

    def _on_video_lut_strength_changed(self, val):
        if self._updating_inspector:
            return
        clip = self.active_clip()
        self.val_vid_lut_str.setText(f"{int(val)}%")
        if clip is None:
            return
        eg = dict(getattr(clip, "extra_grade", {}) or {})
        if eg.get("cube_lut_path"):
            eg["cube_lut_strength"] = int(val)
            clip.extra_grade = eg
            self._refresh_monitor_frame(force_extract=False)

    def _on_pip_dragged_on_timeline(self, pip_idx, new_start):
        if 0 <= pip_idx < len(self.pip_overlays):
            self.pip_overlays[pip_idx].start_time = new_start
            self.selected_pip_idx = pip_idx
            self._populate_inspector()
            self._sync_time_widgets()
            self._refresh_monitor_frame(force_extract=False)

    def _select_style_preset(self, preset_id):
        clip = self.active_clip()
        if clip is None:
            return
        self._push_undo_snapshot()
        clip.apply_style_preset_values(preset_id)
        self._populate_inspector()
        self.timeline.canvas.update()
        self._refresh_monitor_frame(force_extract=False)

    def _on_color_slider_changed(self, *_):
        if self._updating_inspector:
            return
        clip = self.active_clip()
        if clip is None:
            return
        clip.skin_smooth = int(self.sld_skin.value())
        clip.dehaze = int(self.sld_dehaze.value())
        clip.clarity = int(self.sld_clarity.value())
        clip.sharpen = self.sld_sharp.value() / 100.0
        clip.exposure = self.sld_exp.value() / 100.0
        clip.contrast = float(self.sld_cont.value())
        clip.highlights = int(self.sld_high.value())
        clip.shadows = int(self.sld_shad.value())
        clip.temperature = int(self.sld_temp.value())
        clip.vibrance = int(self.sld_vib.value())
        clip.saturation = float(self.sld_sat.value())
        clip.vignette = int(self.sld_vig.value())
        clip.grain = int(self.sld_grain.value())
        self._update_color_value_labels(clip)
        self.timeline.canvas.update()
        self._refresh_monitor_frame(force_extract=False)

    def reset_active_clip_grade(self):
        clip = self.active_clip()
        if clip is None:
            return
        self._push_undo_snapshot()
        clip.reset_color_and_retouch()
        self._populate_inspector()
        self.timeline.canvas.update()
        self._refresh_monitor_frame(force_extract=False)

    def apply_grade_to_all_clips(self):
        src = self.active_clip()
        if src is None or len(self.clips) < 2:
            return
        self._push_undo_snapshot()
        rp = src.build_retouch_params()
        for c in self.clips:
            c.apply_from_retouch_params(rp)
            c.style_preset = src.style_preset
        self.timeline.canvas.update()
        self.toastRequested.emit(STRINGS[self.lang]["toast_grade_all"])

    def _on_subtitle_tab_changed(self, *_):
        if self._updating_inspector:
            return
        t1 = self.active_t1_sub()
        if t1 is not None:
            t1.text = self.edit_sub.text()
            t1.sub_size = self.spin_sub_size.value()
            t1.sub_stroke = self.spin_sub_stroke.value()
            if self.sender() is self.cmb_sub_pos:
                t1.sub_custom_x = None
                t1.sub_custom_y = None
            t1.sub_pos = self.cmb_sub_pos.currentData() or "bottom"
            t1.sub_box = self.chk_sub_box.isChecked()
            self.timeline.canvas.update()
            self._refresh_monitor_frame(force_extract=False)
            return
        clip = self.active_clip()
        if clip is None:
            return
        clip.subtitle = self.edit_sub.text()
        clip.sub_size = self.spin_sub_size.value()
        clip.sub_stroke = self.spin_sub_stroke.value()
        if self.sender() is self.cmb_sub_pos:
            clip.sub_custom_x = None
            clip.sub_custom_y = None
        clip.sub_pos = self.cmb_sub_pos.currentData() or "bottom"
        clip.sub_box = self.chk_sub_box.isChecked()
        self.timeline.canvas.update()
        self._refresh_monitor_frame(force_extract=False)

    def _pick_subtitle_color(self, hex_color):
        t1 = self.active_t1_sub()
        if t1 is not None:
            t1.sub_color = hex_color
            self._highlight_sub_color_swatch(hex_color)
            self._refresh_monitor_frame(force_extract=False)
            return
        clip = self.active_clip()
        if clip is None:
            return
        clip.sub_color = hex_color
        self._highlight_sub_color_swatch(hex_color)
        self._refresh_monitor_frame(force_extract=False)

    def _on_subtitle_style_selected(self, idx):
        if self._updating_inspector:
            return
        sid = self.cmb_sub_style.itemData(idx)
        if not sid:
            return
        spec = next((sp for sp in SUB_STYLE_PRESETS if sp[0] == sid), None)
        if spec is None:
            return
        _, _k, fill_c, stroke_c, stroke_w, shadow_on, box_on = spec
        target = self.active_t1_sub() or self.active_clip()
        if target is None:
            return
        target.sub_style = sid
        target.sub_color = fill_c
        target.sub_stroke_color = stroke_c
        target.sub_stroke = stroke_w
        target.sub_shadow = shadow_on
        target.sub_box = box_on
        self._populate_inspector()
        self.timeline.canvas.update()
        self._refresh_monitor_frame(force_extract=False)

    def _on_audio_tab_changed(self, *_):
        if self._updating_inspector:
            return
        clip = self.active_clip()
        if clip is None:
            return
        clip.volume = self.sld_clip_vol.value() / 100.0
        clip.muted = self.chk_clip_mute.isChecked()
        clip.audio_fade_in = float(self.spin_aud_fi.value())
        clip.audio_fade_out = float(self.spin_aud_fo.value())
        self.val_clip_vol.setText(f"{self.sld_clip_vol.value()}%")
        self.timeline.canvas.update()

    def auto_detect_beats_clicked(self):
        s = STRINGS[self.lang]
        src = self.bgm_path if (self.bgm_path and os.path.exists(self.bgm_path)) else None
        if src is None:
            for c in self.clips:
                if (not c.is_image) and c.has_audio and os.path.exists(c.source_path):
                    src = c.source_path
                    break
        if not src:
            self.toastRequested.emit(s["vid_bgm_none"])
            return []
        tot = max(4.0, self.total_timeline_duration())
        beats = self.engine.detect_audio_beats(src, max_dur=tot)
        self.beat_markers = sorted(set(round(b, 2) for b in beats))
        self.timeline.canvas.beat_markers = list(self.beat_markers)
        self.timeline.canvas.update()
        self.toastRequested.emit(f"{s['toast_beats_detected']}{len(self.beat_markers)}")
        return list(self.beat_markers)

    def toggle_beat_marker_at_playhead(self):
        s = STRINGS[self.lang]
        t = round(self._global_time, 2)
        near = [b for b in self.beat_markers if abs(b - t) < 0.14]
        if near:
            for b in near:
                self.beat_markers.remove(b)
            self.toastRequested.emit(f"{s['toast_beat_removed']}{t:.2f}s")
        else:
            self.beat_markers.append(t)
            self.beat_markers.sort()
            self.toastRequested.emit(f"{s['toast_beat_added']}{t:.2f}s")
        self.timeline.canvas.beat_markers = list(self.beat_markers)
        self.timeline.canvas.update()

    def clear_beat_markers(self):
        self.beat_markers.clear()
        self.timeline.canvas.beat_markers = []
        self.timeline.canvas.update()

    # ---------------- Playback (with Synchronized Real-Time Audio), Split, Trim & Track Editing ----------------

    def _sync_monitor_output_spec(self, *_):
        w, h = self.cmb_res.currentData() or (1920, 1080)
        bf = self.cmb_bg_fill.currentData() or "black"
        self.monitor.set_canvas_output_spec(w, h, bf)

    def _audio_mix_signature(self):
        return (
            tuple(
                (
                    c.source_path, round(c.trim_in, 2), round(c.trim_out, 2), round(c.speed, 2),
                    c.reverse, c.has_audio, c.muted, round(c.volume, 2),
                    round(getattr(c, "audio_fade_in", 0.0), 2), round(getattr(c, "audio_fade_out", 0.0), 2),
                )
                for c in self.clips
            ),
            self.bgm_path or "",
            self.slider_bgm_vol.value(),
            round(self.spin_bgm_fi.value(), 2),
            round(self.spin_bgm_fo.value(), 2),
            bool(self.chk_bgm_duck.isChecked()),
        )

    def schedule_silent_audio_prewarm(self):
        if not self.clips and not self.bgm_path:
            return
        self._audio_warm_timer.start()

    def _start_silent_audio_prewarm(self):
        if self._playing:
            return
        sig = self._audio_mix_signature()
        if sig == self._audio_cache_sig and self._audio_cache_wav and os.path.exists(self._audio_cache_wav):
            return
        if self._audio_warm_thread is not None and self._audio_warm_thread.isRunning():
            return
        th = MRAudioPreviewWarmThread(
            self.engine, sig, self.clips, self.bgm_path,
            self.slider_bgm_vol.value() / 100.0,
            float(self.spin_bgm_fi.value()),
            float(self.spin_bgm_fo.value()),
            bgm_auto_duck=bool(self.chk_bgm_duck.isChecked()),
            parent=self,
        )
        th.previewWavReady.connect(self._on_silent_audio_prewarm_ready)
        self._audio_warm_thread = th
        th.start()

    def _on_silent_audio_prewarm_ready(self, sig, wav_path):
        if sig == self._audio_mix_signature() and wav_path and os.path.exists(wav_path):
            old_w = self._audio_cache_wav
            self._audio_cache_sig = sig
            self._audio_cache_wav = wav_path
            if old_w and old_w != wav_path and os.path.exists(old_w) and not self._playing:
                try:
                    os.remove(old_w)
                except OSError:
                    pass

    def prepare_sync_audio_preview(self):
        sig = self._audio_mix_signature()
        if sig == self._audio_cache_sig and self._audio_cache_wav and os.path.exists(self._audio_cache_wav):
            return self._audio_cache_wav
        old_wav = self._audio_cache_wav
        self._audio_player.close()
        if old_wav and os.path.exists(old_wav):
            try:
                os.remove(old_wav)
            except OSError:
                pass
        wav = self.engine.build_preview_audio_wav(
            self.clips, self.bgm_path, self.slider_bgm_vol.value() / 100.0,
            bgm_fade_in=float(self.spin_bgm_fi.value()),
            bgm_fade_out=float(self.spin_bgm_fo.value()),
            bgm_auto_duck=bool(self.chk_bgm_duck.isChecked()),
        )
        self._audio_cache_sig = sig
        self._audio_cache_wav = wav
        return wav

    def toggle_play(self):
        if not self.clips and not self.pip_overlays:
            return
        if self.monitor.interaction_mode != "preview":
            self.set_monitor_canvas_mode("preview")
        self._playing = not self._playing
        s = STRINGS[self.lang]
        self.btn_play.setText(s["vid_pause"] if self._playing else s["vid_play"])
        if self._playing:
            if self._global_time >= self.total_timeline_duration() - 0.05:
                self._global_time = 0.0
            wav = self.prepare_sync_audio_preview()
            if wav and self._audio_player.load(wav):
                self._audio_player.play_from(self._global_time)
            self._play_wall_start = time.perf_counter()
            self._play_timeline_start = self._global_time
            self._play_timer.start()
        else:
            self._play_timer.stop()
            self._audio_player.stop()

    def stop_playback_if_running(self):
        if self._playing:
            self._playing = False
            self._play_timer.stop()
            self._audio_player.stop()
            self.btn_play.setText(STRINGS[self.lang]["vid_play"])

    def hideEvent(self, event):
        self.stop_playback_if_running()
        super().hideEvent(event)

    def _on_play_tick(self):
        tot = self.total_timeline_duration()
        if tot <= 0.05:
            self.stop_playback_if_running()
            return
        elapsed = time.perf_counter() - self._play_wall_start
        self._global_time = self._play_timeline_start + max(0.0, elapsed)
        if self._global_time >= tot:
            self._global_time = 0.0
            self.stop_playback_if_running()
        c_idx, src_t, _prog = self._global_to_clip_and_source_time(self._global_time)
        if c_idx >= 0 and c_idx != self.selected_idx:
            self.selected_idx = c_idx
            self._populate_inspector()
        self._play_clip_time = src_t
        self._sync_time_widgets()
        self._refresh_monitor_frame(force_extract=False)
        self.timeline.canvas.selected_v1 = self.selected_idx
        self.timeline.set_playhead(self._global_time, ensure_visible=True)

    def set_in_at_playhead(self):
        clip = self.active_clip()
        if clip is None or clip.is_image:
            return
        self._push_undo_snapshot()
        clip.trim_in = min(self._play_clip_time, clip.trim_out - 0.15)
        self._global_time = self._clip_start_time(self.selected_idx)
        self._sync_all_views()

    def set_out_at_playhead(self):
        clip = self.active_clip()
        if clip is None or clip.is_image:
            return
        self._push_undo_snapshot()
        clip.trim_out = max(clip.trim_in + 0.15, self._play_clip_time)
        self._sync_all_views()

    def split_at_playhead(self):
        clip = self.active_clip()
        if clip is None:
            return
        self._push_undo_snapshot()
        c_start = self._clip_start_time(self.selected_idx)
        local_eff = self._global_time - c_start
        dur = clip.effective_duration
        if not (0.15 < local_eff < dur - 0.15):
            local_eff = dur * 0.5

        if clip.is_image:
            left_d = max(0.3, round(local_eff, 2))
            right_d = max(0.3, round(dur - left_d, 2))
            clip.trim_out = left_d
            clip.source_duration = left_d
            right = clip.clone()
            right.uid = right.uid + "b"
            right.title = f"{clip.title} (2)"
            right.trim_out = right_d
            right.source_duration = right_d
            right.transition = "none"
        else:
            split_src = clip.trim_in + local_eff * clip.speed
            right = clip.clone_split(split_src)

        self.clips.insert(self.selected_idx + 1, right)
        self.select_clip(self.selected_idx + 1)

    def extract_frame_to_drawing(self):
        frame = self.monitor.current_frame()
        clip = self.active_clip()
        if frame is not None and not frame.isNull():
            name = f"VideoFrame_{clip.title}" if clip else "VideoFrame"
            self.sendFrameToDrawing.emit(frame.copy(), name)

    def move_selected_clip(self, delta):
        if not (0 <= self.selected_idx < len(self.clips)):
            return
        new_i = max(0, min(len(self.clips) - 1, self.selected_idx + delta))
        if new_i == self.selected_idx:
            return
        self._push_undo_snapshot()
        c = self.clips.pop(self.selected_idx)
        self.clips.insert(new_i, c)
        self.select_clip(new_i)

    def delete_selected_pip(self):
        idx = self.selected_pip_idx if self.selected_pip_idx >= 0 else (0 if self.pip_overlays else -1)
        if 0 <= idx < len(self.pip_overlays):
            self._push_undo_snapshot()
            self.pip_overlays.pop(idx)
            self.selected_pip_idx = min(idx, len(self.pip_overlays) - 1) if self.pip_overlays else -1
            self._sync_all_views()

    def delete_selected_item(self):
        if 0 <= self.selected_pip_idx < len(self.pip_overlays):
            self.delete_selected_pip()
            return
        if 0 <= self.selected_idx < len(self.clips):
            self._push_undo_snapshot()
            self.clips.pop(self.selected_idx)
            self.selected_idx = min(self.selected_idx, len(self.clips) - 1) if self.clips else -1
            self._global_time = self._clip_start_time(self.selected_idx) if self.selected_idx >= 0 else 0.0
            self._sync_all_views()

    def clear_timeline(self):
        if not self.clips and not self.pip_overlays:
            return
        self._push_undo_snapshot()
        self.stop_playback_if_running()
        self.clips.clear()
        self.pip_overlays.clear()
        self.subtitle_segments.clear()
        self.selected_idx = -1
        self.selected_pip_idx = -1
        self.selected_t1_idx = -1
        self._global_time = 0.0
        self._sync_all_views()

    # ---------------- BGM, .mrv Project IO, .srt Subtitles & Export ----------------

    def set_bgm_file(self, path, push_undo=True):
        if push_undo:
            self._push_undo_snapshot()
        if path and os.path.exists(path):
            self.bgm_path = path
            base = os.path.basename(path)
            self.lbl_bgm_status.setText(f"♪ {base}")
            self.timeline.canvas.bgm_title = base
            self.timeline.canvas.bgm_waveform = self.engine.generate_audio_waveform_qimage(
                path, width=720, height=38, color="#3FF0D8"
            )
        else:
            self.bgm_path = None
            self.lbl_bgm_status.setText(STRINGS[self.lang]["vid_bgm_none"])
            self.timeline.canvas.bgm_title = ""
            self.timeline.canvas.bgm_waveform = QtGui.QImage()
        self.timeline.canvas.update()

    def clear_bgm(self):
        self.set_bgm_file(None, push_undo=True)

    def save_mrv_project(self, path):
        for c in self.clips:
            if c.has_paint_overlay():
                c.flush_paint_overlay_png(self.engine.work_dir())
            if c.has_anim_cels():
                c.flush_anim_cels(self.engine.work_dir())
        data = {
            "format": "MR_VIDEO_PROJECT_V4",
            "bgm_path": self.bgm_path,
            "bgm_volume": self.slider_bgm_vol.value(),
            "bgm_fade_in": float(self.spin_bgm_fi.value()),
            "bgm_fade_out": float(self.spin_bgm_fo.value()),
            "audio_denoise": self.chk_denoise.isChecked(),
            "audio_loudnorm": self.chk_loudnorm.isChecked(),
            "bgm_auto_duck": self.chk_bgm_duck.isChecked(),
            "bg_fill_mode": self.cmb_bg_fill.currentData() or "black",
            "beat_markers": list(self.beat_markers),
            "clips": [c.to_dict() for c in self.clips],
            "pip_overlays": [p.to_dict() for p in self.pip_overlays],
            "subtitle_segments": [s.to_dict() for s in self.subtitle_segments],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        self.modified = False
        return os.path.exists(path)

    def load_mrv_project(self, path):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self._push_undo_snapshot()
        loaded_clips = []
        for cd in data.get("clips", []):
            c = VideoClipItem(**cd)
            if os.path.exists(c.source_path):
                c.thumb = self.engine.extract_frame_qimage(c.source_path, c.trim_in, max_w=240)
                self._ensure_clip_waveform(c)
            loaded_clips.append(c)

        loaded_pips = []
        for pd in data.get("pip_overlays", []):
            p = PiPOverlayItem(**pd)
            if os.path.exists(p.source_path):
                p.thumb = self.engine.extract_frame_qimage(p.source_path, 0.0, max_w=160)
            loaded_pips.append(p)

        self.clips = loaded_clips
        self.pip_overlays = loaded_pips
        self.subtitle_segments = [SubtitleSegmentItem(**sd) for sd in data.get("subtitle_segments", [])]
        self.selected_idx = 0 if self.clips else -1
        self.selected_pip_idx = -1
        self.selected_t1_idx = -1
        self._global_time = 0.0
        self._raw_frame_key = None
        self.slider_bgm_vol.setValue(int(data.get("bgm_volume", 80)))
        self.spin_bgm_fi.setValue(float(data.get("bgm_fade_in", 0.0)))
        self.spin_bgm_fo.setValue(float(data.get("bgm_fade_out", 1.2)))
        self.beat_markers = [float(b) for b in data.get("beat_markers", [])]
        self.timeline.canvas.beat_markers = list(self.beat_markers)
        self.chk_denoise.setChecked(bool(data.get("audio_denoise", False)))
        self.chk_loudnorm.setChecked(bool(data.get("audio_loudnorm", False)))
        self.chk_bgm_duck.setChecked(bool(data.get("bgm_auto_duck", False)))
        bf_i = self.cmb_bg_fill.findData(data.get("bg_fill_mode", "black"))
        if bf_i >= 0:
            self.cmb_bg_fill.setCurrentIndex(bf_i)
        self.set_bgm_file(data.get("bgm_path"), push_undo=False)
        self._sync_all_views()
        return True

    def save_mrv_dialog(self):
        s = STRINGS[self.lang]
        default_p = os.path.join(os.path.expanduser("~"), "Videos", "manga_edit.mrv")
        os.makedirs(os.path.dirname(default_p), exist_ok=True)
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, s["vid_save_mrv"], default_p, "MR Video Project (*.mrv)")
        if path:
            if not path.lower().endswith(".mrv"):
                path += ".mrv"
            if self.save_mrv_project(path):
                self.toastRequested.emit(s["toast_mrv_saved"] + os.path.basename(path))

    def open_mrv_dialog(self):
        s = STRINGS[self.lang]
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, s["vid_open_mrv"], os.path.join(os.path.expanduser("~"), "Videos"), "MR Video Project (*.mrv)"
        )
        if path and os.path.exists(path):
            if self.load_mrv_project(path):
                self.toastRequested.emit(s["toast_mrv_loaded"] + os.path.basename(path))

    def import_srt_file(self, srt_path):
        entries = parse_srt_file(srt_path)
        if not entries or not self.clips:
            return 0
        self._push_undo_snapshot()
        cur = 0.0
        matched = 0
        for c in self.clips:
            dur = c.effective_duration
            mid_map = []
            for t0, t1, txt in entries:
                overlap = min(cur + dur, t1) - max(cur, t0)
                if overlap > 0.12:
                    mid_map.append(txt)
            if mid_map:
                c.subtitle = " / ".join(mid_map)
                matched += 1
            cur += dur
        self._sync_all_views()
        return matched

    def export_srt_file(self, srt_path):
        write_srt_file(self.clips, srt_path)
        return os.path.exists(srt_path)

    def import_srt_dialog(self):
        s = STRINGS[self.lang]
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, s["vid_srt_import"], os.path.expanduser("~"), "SRT Subtitles (*.srt)"
        )
        if path:
            n = self.import_srt_file(path)
            self.toastRequested.emit(f"{s['toast_srt_done']}{n} clips")

    def export_srt_dialog(self):
        if not self.clips:
            return
        s = STRINGS[self.lang]
        default_p = os.path.join(os.path.expanduser("~"), "Videos", "subtitles.srt")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, s["vid_srt_export"], default_p, "SRT Subtitles (*.srt)")
        if path:
            if not path.lower().endswith(".srt"):
                path += ".srt"
            if self.export_srt_file(path):
                self.toastRequested.emit(s["toast_srt_done"] + os.path.basename(path))

    def import_media_dialog(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self,
            STRINGS[self.lang]["vid_import"],
            os.path.expanduser("~"),
            "Videos & Images (*.mp4 *.mkv *.mov *.webm *.avi *.gif *.png *.jpg *.jpeg *.webp)",
        )
        added = []
        for p in paths:
            try:
                added.append(self.engine.probe_media(p))
            except Exception:
                pass
        if added:
            self.add_clips(added)

    def import_pip_dialog(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            STRINGS[self.lang]["vid_pip_add_file"],
            os.path.expanduser("~"),
            "Overlay Images & Videos (*.png *.webp *.gif *.mp4 *.mov *.webm *.jpg)",
        )
        if path:
            try:
                pip = self.engine.probe_pip_media(path, start_time=self._global_time)
                self.add_pip_overlay(pip)
                self.toastRequested.emit(STRINGS[self.lang]["toast_pip_added"] + pip.title)
            except Exception:
                pass

    def _on_monitor_overlay_manipulated(self, kind, obj):
        self.modified = True
        if kind == "pip" and obj in self.pip_overlays:
            idx = self.pip_overlays.index(obj)
            self.selected_pip_idx = idx
            self.timeline.canvas.selected_v2 = idx
            self._populate_inspector()
        elif kind == "sub" and obj in self.subtitle_segments:
            idx = self.subtitle_segments.index(obj)
            self.selected_t1_idx = idx
            self.timeline.canvas.selected_t1 = idx
            self._populate_inspector()

    def handle_dropped_files(self, paths):
        """Universal drag-and-drop router for Video Studio (.mrv, .srt, .cube, audio BGM, video & image clips)."""
        s = STRINGS[self.lang]
        media_clips = []
        handled = 0
        aud_exts = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
        vid_img_exts = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".gif", ".png", ".jpg", ".jpeg", ".webp", ".bmp"}

        for raw_p in (paths or []):
            if not raw_p or not os.path.isfile(raw_p):
                continue
            ext = os.path.splitext(raw_p)[1].lower()
            if ext == ".mrv":
                if self.load_mrv_project(raw_p):
                    self.toastRequested.emit(s["toast_mrv_loaded"] + os.path.basename(raw_p))
                    handled += 1
            elif ext == ".srt":
                n = self.import_srt_file(raw_p)
                self.toastRequested.emit(f"{s['toast_srt_done']}{n} clips")
                handled += 1
            elif ext == ".cube":
                if self.load_video_cube_lut_path(raw_p):
                    handled += 1
            elif ext in aud_exts:
                self.set_bgm_file(raw_p, push_undo=True)
                handled += 1
            elif ext in vid_img_exts:
                try:
                    media_clips.append(self.engine.probe_media(raw_p))
                except Exception:
                    pass

        if media_clips:
            self.add_clips(media_clips)
            self.toastRequested.emit(f"{s['toast_clip_added']}{len(media_clips)}")
            handled += len(media_clips)
        return handled

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if urls and self.handle_dropped_files(urls) > 0:
            event.acceptProposedAction()

    def select_bgm_dialog(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            STRINGS[self.lang]["vid_bgm_add"],
            os.path.expanduser("~"),
            "Audio Files (*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus)",
        )
        if path:
            self.set_bgm_file(path, push_undo=True)

    def export_master_dialog(self):
        if not self.clips:
            return
        self.stop_playback_if_running()
        s = STRINGS[self.lang]
        ext = self.cmb_fmt.currentData() or ".mp4"
        filter_map = {
            ".mp4": "MP4 Video (*.mp4)",
            ".webm": "WebM VP9 Video (*.webm)",
            ".gif": "Animated GIF (*.gif)",
            ".mp3": "MP3 Audio (*.mp3)",
        }
        default_out = os.path.join(os.path.expanduser("~"), "Videos", f"mr_master_render{ext}")
        os.makedirs(os.path.dirname(default_out), exist_ok=True)
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, s["vid_export_btn"], default_out, filter_map[ext])
        if path:
            if not path.lower().endswith(ext):
                path += ext
            self._run_export(path)

    def export_lossless_dialog(self):
        clip = self.active_clip()
        if clip is None:
            return
        self.stop_playback_if_running()
        s = STRINGS[self.lang]
        ext = ".mp4" if clip.is_image else (os.path.splitext(clip.source_path)[1] or ".mp4")
        default_out = os.path.join(os.path.expanduser("~"), "Videos", f"trimmed_{os.path.splitext(clip.title)[0]}{ext}")
        os.makedirs(os.path.dirname(default_out), exist_ok=True)
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, s["vid_lossless_cut"], default_out, f"Video (*{ext});;MP4 Video (*.mp4)"
        )
        if path:
            self.prog_bar.setValue(35)
            QtWidgets.QApplication.processEvents()
            ok = self.engine.lossless_trim_export(clip, path)
            self.prog_bar.setValue(100 if ok else 0)
            if ok:
                self.toastRequested.emit(s["toast_vid_done"] + os.path.basename(path))

    def _run_export(self, output_path):
        """Non-blocking background render via MRVideoExportThread: keep drawing / retouching while it encodes!"""
        if self._export_thread is not None and self._export_thread.isRunning():
            return None
        s = STRINGS[self.lang]
        w, h = self.cmb_res.currentData() or (1920, 1080)
        fps = int(self.cmb_fps.currentData() or 30)
        vol = self.slider_bgm_vol.value() / 100.0
        bitrate = "14M" if w >= 3840 else ("7M" if w >= 1920 else "4M")
        self.prog_bar.setValue(3)
        self.btn_export_master.setEnabled(False)

        th = MRVideoExportThread(
            self.engine,
            self.clips,
            self.pip_overlays,
            output_path,
            w, h, fps, bitrate,
            self.bgm_path, vol,
            self.chk_denoise.isChecked(),
            self.chk_loudnorm.isChecked(),
            subtitle_segments=self.subtitle_segments,
            bgm_fade_in=float(self.spin_bgm_fi.value()),
            bgm_fade_out=float(self.spin_bgm_fo.value()),
            bgm_auto_duck=bool(self.chk_bgm_duck.isChecked()),
            bg_fill=self.cmb_bg_fill.currentData() or "black",
            parent=self,
        )
        th.progressChanged.connect(self.prog_bar.setValue)
        th.exportFinished.connect(self._on_export_thread_finished)
        self._export_thread = th
        th.start()
        self.toastRequested.emit(s["toast_vid_rendering"])
        return th

    def _on_export_thread_finished(self, ok, out_path, err):
        s = STRINGS[self.lang]
        self.btn_export_master.setEnabled(True)
        self.prog_bar.setValue(100 if ok else 0)
        if ok:
            self.toastRequested.emit(s["toast_vid_done"] + os.path.basename(out_path))
        else:
            self.toastRequested.emit(s["toast_vid_fail"] + (err or "")[-90:])

    # ---------------- Live Bilingual Retranslation ----------------

    def retranslate(self, lang):
        self.lang = lang
        s = STRINGS[lang]
        is_zh = (lang == "zh")

        self.lbl_proj_hdr.setText(s["vid_proj_hdr"])
        self.btn_open_mrv.setText(s["vid_open_mrv"])
        self.btn_save_mrv.setText(s["vid_save_mrv"])

        self.lbl_bin_hdr.setText(s["vid_bin_hdr"])
        self.btn_import.setText(s["vid_import"])
        self.btn_from_canvas.setText(s["vid_from_canvas"])
        self.btn_from_layers.setText(s["vid_from_layers"])
        self.btn_from_tl.setText(s["vid_from_timelapse"])

        self.lbl_link_hdr.setText(s["vid_link_hdr"])
        self.btn_link_draw.setText(s["vid_link_to_draw"])
        self.btn_link_draw.setToolTip(s["vid_link_to_draw_tip"])
        self.btn_link_retouch.setText(s["vid_link_to_retouch"])
        self.btn_link_retouch.setToolTip(s["vid_link_to_retouch_tip"])

        self.lbl_pip_hdr.setText(s["vid_pip_hdr"])
        self.btn_pip_file.setText(s["vid_pip_add_file"])
        self.btn_pip_layer.setText(s["vid_pip_from_layer"])

        self.lbl_bgm_hdr.setText(s["vid_bgm_hdr"])
        self.btn_bgm_add.setText(s["vid_bgm_add"])
        self.btn_bgm_clear.setText(s["vid_bgm_clear"])
        self.btn_beats_auto.setText(s["vid_beats_auto"])
        self.btn_beats_auto.setToolTip(s["vid_beats_auto_tip"])
        self.btn_beat_mark.setText(s["vid_beats_mark"])
        self.btn_beat_mark.setToolTip(s["vid_beats_mark_tip"])
        self.btn_beats_clear.setText(s["vid_beats_clear"])
        if not self.bgm_path:
            self.lbl_bgm_status.setText(s["vid_bgm_none"])

        # Top Monitor Mode Bar & Contextual Draw / Retouch Strips
        self.btn_vmon_preview.setText(s["vmon_mode_preview"])
        self.btn_vmon_draw.setText(s["vmon_mode_draw"])
        self.btn_vmon_retouch.setText(s["vmon_mode_retouch"])
        self.btn_freeze.setText(s["vmon_freeze"])
        self.btn_freeze.setToolTip(s["vmon_freeze_tip"])
        self.btn_vmon_split.setText(s["vmon_split_cmp"])
        self.btn_safe_grid.setText(s["vid_safe_grid"])
        self.btn_safe_grid.setToolTip(s["vid_safe_grid_tip"])

        for tid, k in self.IN_VIDEO_DRAW_TOOLS:
            self._vdraw_tool_btns[tid].setText(s[k])
        self.btn_vdraw_pick_col.setText(s["vmon_color_btn"])
        self.lbl_vdraw_sz.setText(s["vmon_brush_size"])
        self.btn_clear_paint.setText(s["vmon_clear_paint"])
        self.btn_onion.setText(s["vmon_onion"])
        self.btn_onion.setToolTip(s["vmon_onion_tip"])
        self.btn_cel_prev.setText(s["vmon_cel_prev"])
        self.btn_cel_next.setText(s["vmon_cel_next"])

        for tid, k in self.IN_VIDEO_RET_TOOLS:
            self._vret_tool_btns[tid].setText(s[k])
        self.lbl_vret_sz.setText(s["vmon_brush_size"])
        self.lbl_vret_str.setText(s["vmon_brush_str"])

        self.monitor.before_label = s["ret_before_lbl"]
        self.monitor.after_label = s["ret_after_lbl"]

        self.btn_play.setText(s["vid_pause"] if self._playing else s["vid_play"])
        self.btn_play.setToolTip(s["vid_audio_sync_tip"])
        self.btn_set_in.setText(s["vid_set_in"])
        self.btn_set_out.setText(s["vid_set_out"])
        self.btn_split.setText(s["vid_split"])
        self.btn_frame_to_draw.setText(s["vid_frame_to_draw"])
        self.btn_frame_to_draw.setToolTip(s["vid_frame_to_draw_tip"])

        self.lbl_tl_hdr.setText(s["vid_timeline_hdr"])
        self.timeline.set_track_labels(s["vid_track_v2"], s["vid_track_v1"], s["vid_track_a1"], t1_txt=s["vid_track_t1"])
        self.btn_vid_undo.setText(s["vid_undo"])
        self.btn_vid_redo.setText(s["vid_redo"])
        self.btn_move_l.setText(s["vid_move_left"])
        self.btn_move_r.setText(s["vid_move_right"])
        self.btn_del_clip.setText(s["vid_del_clip"])
        self.btn_clear_tl.setText(s["vid_clear_all"])
        self.lbl_zoom.setText(s["vid_zoom"])

        # 4 Tabs
        self.tabs.setTabText(0, s["vid_tab_edit"])
        self.tabs.setTabText(1, s["vid_tab_color_ret"])
        self.tabs.setTabText(2, s["vid_tab_sub"])
        self.tabs.setTabText(3, s["vid_tab_export"])

        # Tab 1: Edit & Motion
        self.lbl_in.setText(s["vid_trim_in"])
        self.lbl_out.setText(s["vid_trim_out"])
        self.lbl_spd.setText(s["vid_speed"])
        self.btn_reverse.setText(s["vid_reverse"])
        self.btn_hflip.setText(s["vid_hflip"])
        self.btn_rot90.setText(s["vid_rot90"])
        self.chk_fade_in.setText(s["vid_fade_in"])
        self.chk_fade_out.setText(s["vid_fade_out"])
        self.lbl_motion.setText(s["vid_motion"])
        self.lbl_trans.setText(s["vid_transition"])
        self.lbl_trans_dur.setText(s["vid_trans_dur"])

        self._updating_inspector = True
        try:
            cur_m = self.cmb_motion.currentData()
            self.cmb_motion.clear()
            for mid, zh_t, en_t in MOTION_PRESETS:
                self.cmb_motion.addItem(zh_t if is_zh else en_t, mid)
            if cur_m:
                self.cmb_motion.setCurrentIndex(max(0, self.cmb_motion.findData(cur_m)))

            cur_tr = self.cmb_trans.currentData()
            self.cmb_trans.clear()
            for tid, zh_t, en_t in TRANSITION_PRESETS:
                self.cmb_trans.addItem(zh_t if is_zh else en_t, tid)
            if cur_tr:
                self.cmb_trans.setCurrentIndex(max(0, self.cmb_trans.findData(cur_tr)))

            cur_pp = self.cmb_pip_pos.currentData()
            self.cmb_pip_pos.clear()
            for pid, zh_t, en_t in PIP_POSITIONS:
                self.cmb_pip_pos.addItem(zh_t if is_zh else en_t, pid)
            if cur_pp:
                self.cmb_pip_pos.setCurrentIndex(max(0, self.cmb_pip_pos.findData(cur_pp)))

            cur_pk = self.cmb_pip_key.currentData()
            self.cmb_pip_key.clear()
            for kid, k_lbl in (
                ("none", s["vid_key_none"]),
                ("green", s["vid_key_green"]),
                ("white", s["vid_key_white"]),
            ):
                self.cmb_pip_key.addItem(k_lbl, kid)
            if cur_pk:
                self.cmb_pip_key.setCurrentIndex(max(0, self.cmb_pip_key.findData(cur_pk)))

            cur_pa = self.cmb_pip_anim.currentData()
            self.cmb_pip_anim.clear()
            for aid, a_key in PIP_KEYFRAME_ANIMS:
                self.cmb_pip_anim.addItem(s[a_key], aid)
            if cur_pa:
                self.cmb_pip_anim.setCurrentIndex(max(0, self.cmb_pip_anim.findData(cur_pa)))

            cur_sp = self.cmb_sub_pos.currentData()
            self.cmb_sub_pos.clear()
            for sid, s_lbl in (
                ("bottom", s["vid_pos_bot"]),
                ("center", s["vid_pos_mid"]),
                ("top", s["vid_pos_top"]),
            ):
                self.cmb_sub_pos.addItem(s_lbl, sid)
            if cur_sp:
                self.cmb_sub_pos.setCurrentIndex(max(0, self.cmb_sub_pos.findData(cur_sp)))

            cur_st = self.cmb_sub_style.currentData()
            self.cmb_sub_style.clear()
            for sid, skey, *_ in SUB_STYLE_PRESETS:
                self.cmb_sub_style.addItem(s[skey], sid)
            if cur_st:
                self.cmb_sub_style.setCurrentIndex(max(0, self.cmb_sub_style.findData(cur_st)))
        finally:
            self._updating_inspector = False

        self.lbl_pip_box.setText(s["vid_pip_box"])
        self.lbl_pip_start.setText(s["vid_pip_start"])
        self.lbl_pip_dur.setText(s["vid_pip_dur"])
        self.lbl_pip_pos.setText(s["vid_pip_pos"])
        self.lbl_pip_scale.setText(s["vid_pip_scale"])
        self.lbl_pip_key.setText(s["vid_pip_key"])
        self.lbl_pip_anim.setText(s["vid_pip_anim"])
        self.lbl_kf_start.setText(s["vid_kf_start"])
        self.lbl_kf_end.setText(s["vid_kf_end"])
        self.btn_pip_del.setText(s["vid_pip_del"])

        # Tab 2: Retouch & Color
        self.lbl_lut_hdr.setText(s["vid_lut_hdr"])
        self.lbl_shared_hdr.setText(s["vid_shared_hdr"])
        self.btn_vid_lut_load.setText(s["vid_lut_load"])
        self.lbl_vid_lut_str.setText(s["ret_lut_str"])
        self.refresh_shared_retouch_presets()
        for pid, zh_t, en_t in FILTER_PRESETS:
            if pid in self._preset_btns:
                self._preset_btns[pid].setText(zh_t if is_zh else en_t)
        self.lbl_beauty_hdr.setText(s["vid_beauty_hdr"])
        self.lbl_skin.setText(s["vid_skin_smooth"])
        self.lbl_dehaze.setText(s["vid_dehaze"])
        self.lbl_clarity.setText(s["vid_clarity"])
        self.lbl_sharp.setText(s["vid_sharp"])

        self.lbl_grade_hdr.setText(s["vid_grade_hdr"])
        self.lbl_exp.setText(s["vid_exp"])
        self.lbl_cont.setText(s["vid_cont"])
        self.lbl_high.setText(s["vid_high"])
        self.lbl_shad.setText(s["vid_shad"])
        self.lbl_temp.setText(s["vid_temp"])
        self.lbl_vib.setText(s["vid_vib"])
        self.lbl_sat.setText(s["vid_sat"])
        self.lbl_vig.setText(s["vid_vignette"])
        self.lbl_grain.setText(s["vid_grain"])

        self.lbl_hsl_hdr.setText(s["vid_hsl_hdr"])
        for bid, _deg, _hc, zh_n, en_n in HSL_BANDS:
            if bid in self._hsl_band_btns:
                self._hsl_band_btns[bid].setText(zh_n if is_zh else en_n)
        self.lbl_vhsl_h.setText(s["ret_hsl_hue"])
        self.lbl_vhsl_s.setText(s["ret_hsl_sat"])
        self.lbl_vhsl_l.setText(s["ret_hsl_lum"])

        self.btn_grade_reset.setText(s["vid_grade_reset"])
        self.btn_grade_all.setText(s["vid_grade_all"])

        # Tab 3: Titles & SRT
        self.lbl_t1_hdr.setText(s["vid_t1_hdr"])
        self.btn_t1_add.setText(s["vid_t1_add"])
        self.btn_t1_del.setText(s["vid_t1_del"])
        self.lbl_t1_start.setText(s["vid_t1_start"])
        self.lbl_t1_dur.setText(s["vid_t1_dur"])
        self.lbl_sub.setText(s["vid_subtitle"])
        self.edit_sub.setPlaceholderText(s["vid_sub_ph"])
        self.lbl_sub_size.setText(s["vid_sub_size"])
        self.lbl_sub_stroke.setText(s["vid_sub_stroke"])
        self.lbl_sub_pos.setText(s["vid_sub_pos"])
        self.lbl_sub_style.setText(s["vid_sub_style"])
        self.lbl_sub_color.setText(s["vid_sub_color"])
        self.chk_sub_box.setText(s["vid_sub_box"])
        self.btn_srt_in.setText(s["vid_srt_import"])
        self.btn_srt_out.setText(s["vid_srt_export"])

        # Tab 4: Audio & Export
        self.lbl_clip_vol.setText(s["vid_clip_vol"])
        self.chk_clip_mute.setText(s["vid_clip_mute"])
        self.lbl_aud_fi.setText(s["vid_audio_fade_in"])
        self.lbl_aud_fo.setText(s["vid_audio_fade_out"])
        self.lbl_bgm_fades.setText(s["vid_bgm_fades"])
        self.chk_denoise.setText(s["vid_dsp_denoise"])
        self.chk_loudnorm.setText(s["vid_dsp_loudnorm"])
        self.chk_bgm_duck.setText(s["vid_bgm_duck"])
        self.chk_bgm_duck.setToolTip(s["vid_bgm_duck_tip"])
        self.lbl_res.setText(s["vid_res"])
        self.lbl_fps.setText(s["vid_fps"])
        self.lbl_fmt.setText(s["vid_fmt"])
        self.lbl_bg_fill.setText(s["vid_bg_fill"])
        cur_bf = self.cmb_bg_fill.currentData() or "black"
        self.cmb_bg_fill.blockSignals(True)
        self.cmb_bg_fill.clear()
        self.cmb_bg_fill.addItem(s["vid_bg_black"], "black")
        self.cmb_bg_fill.addItem(s["vid_bg_blur"], "blur")
        self.cmb_bg_fill.setCurrentIndex(max(0, self.cmb_bg_fill.findData(cur_bf)))
        self.cmb_bg_fill.blockSignals(False)
        self._sync_monitor_output_spec()
        self.btn_export_master.setText(s["vid_export_btn"])
        self.btn_exp_lossless.setText(s["vid_lossless_cut"])
        self.btn_exp_lossless.setToolTip(s["vid_lossless_tip"])

        self.monitor.set_empty_hint(s["vid_empty_hint"])
        self._populate_inspector()
