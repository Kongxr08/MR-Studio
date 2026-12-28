import colorsys
import math
from PyQt5 import QtCore, QtGui, QtWidgets
from .retouch_engine import evaluate_monotone_curve_256


class RetouchHistogramWidget(QtWidgets.QWidget):
    """Darkroom real-time overlapping RGB + Luminance smooth area histogram."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(78)
        self._hist = {"r": [0] * 256, "g": [0] * 256, "b": [0] * 256, "lum": [0] * 256}

    def set_histogram(self, hist_dict):
        if hist_dict:
            self._hist = hist_dict
            self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)

        rect = self.rect().adjusted(1, 1, -1, -1)
        p.setPen(QtGui.QPen(QtGui.QColor("#28303F"), 1))
        p.setBrush(QtGui.QColor("#11141B"))
        p.drawRoundedRect(QtCore.QRectF(rect), 5.0, 5.0)

        inner = rect.adjusted(5, 5, -5, -5)
        w = max(10, inner.width())
        h = max(10, inner.height())

        # Subtle vertical quarter-tone gridlines
        p.setPen(QtGui.QPen(QtGui.QColor(46, 56, 74, 120), 1, QtCore.Qt.DotLine))
        for q in (0.25, 0.50, 0.75):
            gx = inner.left() + int(round(w * q))
            p.drawLine(gx, inner.top(), gx, inner.bottom())

        # Ignore extreme 0 and 255 clipping spikes when normalizing scale so midtones stay readable
        peak = 1
        for ch in ("r", "g", "b", "lum"):
            arr = self._hist.get(ch, [])
            if len(arr) >= 256:
                mid_max = max(arr[2:254]) if any(arr[2:254]) else max(arr)
                if mid_max > peak:
                    peak = mid_max

        specs = [
            ("lum", QtGui.QColor(215, 226, 245, 55), QtGui.QColor(225, 235, 250, 120)),
            ("b",   QtGui.QColor(68, 156, 255, 65),  QtGui.QColor(82, 172, 255, 190)),
            ("g",   QtGui.QColor(72, 224, 134, 60),  QtGui.QColor(88, 238, 148, 185)),
            ("r",   QtGui.QColor(255, 86, 98, 65),   QtGui.QColor(255, 104, 114, 190)),
        ]

        base_y = float(inner.bottom())
        for ch, fill_c, line_c in specs:
            arr = self._hist.get(ch, [])
            if len(arr) < 256:
                continue
            area = QtGui.QPainterPath()
            line = QtGui.QPainterPath()
            area.moveTo(inner.left(), base_y)
            for i in range(0, 256, 2):
                # 3-bin box smooth for clean visual contour
                v = arr[i]
                if 0 < i < 255:
                    v = (arr[i - 1] + arr[i] * 2 + arr[i + 1]) * 0.25
                norm = min(1.0, math.sqrt(v / float(peak)) * 0.96) if peak > 0 else 0.0
                px = inner.left() + (i / 255.0) * w
                py = base_y - norm * h
                area.lineTo(px, py)
                if i == 0:
                    line.moveTo(px, py)
                else:
                    line.lineTo(px, py)
            area.lineTo(inner.right(), base_y)
            area.closeSubpath()

            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(fill_c)
            p.drawPath(area)
            p.setPen(QtGui.QPen(line_c, 1.15))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(line)

        p.end()


class RetouchCurvesWidget(QtWidgets.QWidget):
    """Interactive Photoshop / Lightroom Monotone Cubic Spline Tone Curve Graph.
    - Left-click to grab or add a control point and drag live at 60fps
    - Right-click (or double-click) an interior point to remove it
    """

    curveChanged = QtCore.pyqtSignal(str, list, bool)  # (channel_id, points_list, is_final_release)

    CHANNEL_COLORS = {
        "rgb": QtGui.QColor("#EEF4FF"),
        "r":   QtGui.QColor("#FF6470"),
        "g":   QtGui.QColor("#52E892"),
        "b":   QtGui.QColor("#58AEFF"),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(288, 228)
        self.setCursor(QtCore.Qt.CrossCursor)
        self.channel = "rgb"
        self._curves = {
            "rgb": [(0.0, 0.0), (1.0, 1.0)],
            "r":   [(0.0, 0.0), (1.0, 1.0)],
            "g":   [(0.0, 0.0), (1.0, 1.0)],
            "b":   [(0.0, 0.0), (1.0, 1.0)],
        }
        self._luma_hist = [0] * 256
        self._drag_idx = -1

    def set_curves_dict(self, curves_dict):
        self._curves = {k: list(v) for k, v in curves_dict.items()}
        self.update()

    def set_active_channel(self, ch):
        if ch in self._curves:
            self.channel = ch
            self._drag_idx = -1
            self.update()

    def set_backdrop_histogram(self, hist_dict):
        if hist_dict and "lum" in hist_dict:
            self._luma_hist = hist_dict["lum"]
            self.update()

    def _graph_rect(self):
        return self.rect().adjusted(10, 10, -10, -10)

    def _pt_to_pixel(self, nx, ny):
        r = self._graph_rect()
        return QtCore.QPointF(r.left() + nx * r.width(), r.bottom() - ny * r.height())

    def _pixel_to_pt(self, qpos):
        r = self._graph_rect()
        nx = max(0.0, min(1.0, (qpos.x() - r.left()) / max(1.0, float(r.width()))))
        ny = max(0.0, min(1.0, (r.bottom() - qpos.y()) / max(1.0, float(r.height()))))
        return nx, ny

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)

        gr = self._graph_rect()
        p.setPen(QtGui.QPen(QtGui.QColor("#2C3546"), 1.0))
        p.setBrush(QtGui.QColor("#11151D"))
        p.drawRoundedRect(QtCore.QRectF(gr), 5.0, 5.0)

        # Backdrop luminance histogram silhouette
        if any(self._luma_hist):
            peak = max(self._luma_hist[2:254]) if any(self._luma_hist[2:254]) else max(self._luma_hist)
            if peak > 0:
                hp = QtGui.QPainterPath()
                hp.moveTo(gr.left(), gr.bottom())
                for i in range(0, 256, 3):
                    norm = min(1.0, math.sqrt(self._luma_hist[i] / float(peak)) * 0.88)
                    hp.lineTo(gr.left() + (i / 255.0) * gr.width(), gr.bottom() - norm * gr.height())
                hp.lineTo(gr.right(), gr.bottom())
                hp.closeSubpath()
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(155, 175, 208, 32))
                p.drawPath(hp)

        # 4x4 Rule-of-Quarters Grid + Diagonal Baseline
        p.setPen(QtGui.QPen(QtGui.QColor(52, 63, 82, 145), 1.0, QtCore.Qt.DotLine))
        for q in (0.25, 0.50, 0.75):
            gx = gr.left() + gr.width() * q
            gy = gr.top() + gr.height() * q
            p.drawLine(QtCore.QPointF(gx, gr.top()), QtCore.QPointF(gx, gr.bottom()))
            p.drawLine(QtCore.QPointF(gr.left(), gy), QtCore.QPointF(gr.right(), gy))

        p.setPen(QtGui.QPen(QtGui.QColor(86, 102, 128, 130), 1.1, QtCore.Qt.DashLine))
        p.drawLine(gr.bottomLeft(), gr.topRight())

        # Faint inactive channel curves for context
        for ch_id in ("r", "g", "b", "rgb"):
            if ch_id == self.channel:
                continue
            pts = self._curves.get(ch_id, [])
            if pts == [(0.0, 0.0), (1.0, 1.0)]:
                continue
            lut = evaluate_monotone_curve_256(pts)
            c_col = QtGui.QColor(self.CHANNEL_COLORS[ch_id])
            c_col.setAlpha(90)
            path = QtGui.QPainterPath()
            for i in range(0, 256, 4):
                pt = self._pt_to_pixel(i / 255.0, lut[i])
                if i == 0:
                    path.moveTo(pt)
                else:
                    path.lineTo(pt)
            p.setPen(QtGui.QPen(c_col, 1.2))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(path)

        # Active Channel Spline Curve & Control Points
        act_pts = self._curves.get(self.channel, [(0.0, 0.0), (1.0, 1.0)])
        lut = evaluate_monotone_curve_256(act_pts)
        main_col = self.CHANNEL_COLORS.get(self.channel, QtGui.QColor("#FFFFFF"))

        c_path = QtGui.QPainterPath()
        for i in range(256):
            pt = self._pt_to_pixel(i / 255.0, lut[i])
            if i == 0:
                c_path.moveTo(pt)
            else:
                c_path.lineTo(pt)

        p.setPen(QtGui.QPen(main_col, 2.2))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPath(c_path)

        for idx, (nx, ny) in enumerate(act_pts):
            cp = self._pt_to_pixel(nx, ny)
            is_drag = (idx == self._drag_idx)
            p.setPen(QtGui.QPen(QtGui.QColor("#0F131A"), 1.6))
            p.setBrush(QtGui.QColor("#FFD84D") if is_drag else main_col)
            rad = 5.5 if is_drag else 4.5
            p.drawEllipse(cp, rad, rad)

        p.end()

    def mousePressEvent(self, event):
        pts = list(self._curves.get(self.channel, [(0.0, 0.0), (1.0, 1.0)]))
        pos = event.pos()

        # Find nearest control point within 12px
        hit_idx = -1
        best_d = 13.0
        for idx, (nx, ny) in enumerate(pts):
            cp = self._pt_to_pixel(nx, ny)
            d = math.hypot(cp.x() - pos.x(), cp.y() - pos.y())
            if d < best_d:
                best_d = d
                hit_idx = idx

        if event.button() == QtCore.Qt.RightButton:
            if hit_idx > 0 and hit_idx < len(pts) - 1:
                pts.pop(hit_idx)
                self._curves[self.channel] = pts
                self.curveChanged.emit(self.channel, list(pts), True)
                self.update()
            return

        if event.button() == QtCore.Qt.LeftButton:
            if hit_idx >= 0:
                self._drag_idx = hit_idx
            else:
                if len(pts) >= 10:
                    return
                nx, ny = self._pixel_to_pt(pos)
                pts.append((nx, ny))
                pts.sort(key=lambda t: t[0])
                for i, (px, py) in enumerate(pts):
                    if abs(px - nx) < 1e-5 and abs(py - ny) < 1e-5:
                        self._drag_idx = i
                        break
                self._curves[self.channel] = pts
                self.curveChanged.emit(self.channel, list(pts), False)
            self.update()

    def mouseMoveEvent(self, event):
        if self._drag_idx < 0 or not (event.buttons() & QtCore.Qt.LeftButton):
            return
        pts = list(self._curves.get(self.channel, [(0.0, 0.0), (1.0, 1.0)]))
        if not (0 <= self._drag_idx < len(pts)):
            return
        nx, ny = self._pixel_to_pt(event.pos())
        if self._drag_idx == 0:
            nx = 0.0
        elif self._drag_idx == len(pts) - 1:
            nx = 1.0
        else:
            lo = pts[self._drag_idx - 1][0] + 0.025
            hi = pts[self._drag_idx + 1][0] - 0.025
            nx = max(lo, min(hi, nx))
        pts[self._drag_idx] = (nx, ny)
        self._curves[self.channel] = pts
        self.curveChanged.emit(self.channel, list(pts), False)
        self.update()

    def mouseReleaseEvent(self, event):
        if self._drag_idx >= 0:
            self._drag_idx = -1
            pts = list(self._curves.get(self.channel, [(0.0, 0.0), (1.0, 1.0)]))
            self.curveChanged.emit(self.channel, pts, True)
            self.update()


class RetouchGradingWheelWidget(QtWidgets.QWidget):
    """DaVinci Resolve / Lightroom Classic interactive Color Grading Wheel (Shadows / Midtones / Highlights).
    - Left-drag: pick Hue (0..360°) & Saturation (0..1) live at 60fps (hold Shift to lock Hue angle)
    - Right-click or Double-click: reset saturation back to 0 (neutral center)
    """

    wheelChanged = QtCore.pyqtSignal(str, float, float, bool)  # (zone_id, hue_deg, sat_01, is_final)
    _WHEEL_PIXMAP_CACHE = {}

    def __init__(self, zone_id="shadows", wheel_px=88, parent=None):
        super().__init__(parent)
        self.zone_id = zone_id
        self.wheel_px = int(wheel_px)
        self.setFixedSize(self.wheel_px, self.wheel_px)
        self.setCursor(QtCore.Qt.CrossCursor)
        self.hue_deg = 210.0
        self.sat_01 = 0.0
        self._dragging = False

    def set_value(self, hue_deg, sat_01):
        self.hue_deg = float(hue_deg) % 360.0
        self.sat_01 = max(0.0, min(1.0, float(sat_01)))
        self.update()

    @classmethod
    def _get_disc_pixmap(cls, size_px):
        if size_px in cls._WHEEL_PIXMAP_CACHE:
            return cls._WHEEL_PIXMAP_CACHE[size_px]
        ss = size_px * 2
        img = QtGui.QImage(ss, ss, QtGui.QImage.Format_ARGB32_Premultiplied)
        img.fill(QtCore.Qt.transparent)
        cx = cy = (ss - 1) * 0.5
        rad = (ss * 0.5) - 4.0

        for y in range(ss):
            dy = cy - y  # +y up so 0°=Red right, 90°=Yellow/Green top, 180°=Cyan left, 240°=Blue bottom-left
            for x in range(ss):
                dx = x - cx
                dist = math.hypot(dx, dy)
                if dist <= rad + 1.4:
                    sat = min(1.0, dist / max(1.0, rad))
                    ang = math.degrees(math.atan2(dy, dx)) % 360.0
                    # Gentle desaturation near center for darkroom look
                    rr, gg, bb = colorsys.hsv_to_rgb(ang / 360.0, sat ** 0.88, 0.90)
                    aa = 1.0 if dist <= rad - 0.5 else max(0.0, (rad + 1.4 - dist) / 1.9)
                    ri = int(round(rr * 255 * aa))
                    gi = int(round(gg * 255 * aa))
                    bi = int(round(bb * 255 * aa))
                    ai = int(round(255 * aa))
                    img.setPixel(x, y, QtGui.qRgba(ri, gi, bi, ai))

        pm = QtGui.QPixmap.fromImage(
            img.scaled(size_px, size_px, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        )
        cls._WHEEL_PIXMAP_CACHE[size_px] = pm
        return pm

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.drawPixmap(0, 0, self._get_disc_pixmap(self.wheel_px))

        cx = cy = self.wheel_px * 0.5
        rad = self.wheel_px * 0.5 - 3.5

        # Outer darkroom bezel & center crosshair
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor("#2B3446"), 1.5))
        p.drawEllipse(QtCore.QPointF(cx, cy), rad + 0.5, rad + 0.5)

        p.setPen(QtGui.QPen(QtGui.QColor(18, 22, 30, 145), 1.0))
        p.drawLine(QtCore.QPointF(cx - 5, cy), QtCore.QPointF(cx + 5, cy))
        p.drawLine(QtCore.QPointF(cx, cy - 5), QtCore.QPointF(cx, cy + 5))

        # Active tint vector & puck
        ang_rad = math.radians(self.hue_deg)
        px = cx + math.cos(ang_rad) * (self.sat_01 * (rad - 3.0))
        py = cy - math.sin(ang_rad) * (self.sat_01 * (rad - 3.0))

        if self.sat_01 > 0.01:
            p.setPen(QtGui.QPen(QtGui.QColor(15, 19, 27, 190), 1.6))
            p.drawLine(QtCore.QPointF(cx, cy), QtCore.QPointF(px, py))

        rr, gg, bb = colorsys.hsv_to_rgb((self.hue_deg % 360.0) / 360.0, self.sat_01, 0.96)
        puck_c = QtGui.QColor(int(rr * 255), int(gg * 255), int(bb * 255))
        p.setBrush(puck_c)
        rim = QtGui.QColor("#FFD84D") if self._dragging else QtGui.QColor("#FFFFFF")
        p.setPen(QtGui.QPen(QtGui.QColor("#0F131B"), 2.4))
        p.drawEllipse(QtCore.QPointF(px, py), 5.2, 5.2)
        p.setPen(QtGui.QPen(rim, 1.3))
        p.drawEllipse(QtCore.QPointF(px, py), 5.2, 5.2)
        p.end()

    def _update_from_pos(self, pos, lock_hue=False, is_final=False):
        cx = cy = self.wheel_px * 0.5
        rad = max(10.0, self.wheel_px * 0.5 - 6.5)
        dx = pos.x() - cx
        dy = cy - pos.y()
        dist = math.hypot(dx, dy)
        self.sat_01 = max(0.0, min(1.0, dist / rad))
        if not lock_hue and dist > 1.2:
            self.hue_deg = math.degrees(math.atan2(dy, dx)) % 360.0
        self.wheelChanged.emit(self.zone_id, self.hue_deg, self.sat_01, is_final)
        self.update()

    def mouseDoubleClickEvent(self, event):
        self.sat_01 = 0.0
        self._dragging = False
        self.wheelChanged.emit(self.zone_id, self.hue_deg, 0.0, True)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.RightButton:
            self.sat_01 = 0.0
            self._dragging = False
            self.wheelChanged.emit(self.zone_id, self.hue_deg, 0.0, True)
            self.update()
            return
        if event.button() == QtCore.Qt.LeftButton:
            self._dragging = True
            self._update_from_pos(
                event.pos(),
                lock_hue=bool(event.modifiers() & QtCore.Qt.ShiftModifier),
                is_final=False,
            )

    def mouseMoveEvent(self, event):
        if self._dragging and (event.buttons() & QtCore.Qt.LeftButton):
            self._update_from_pos(
                event.pos(),
                lock_hue=bool(event.modifiers() & QtCore.Qt.ShiftModifier),
                is_final=False,
            )

    def mouseReleaseEvent(self, event):
        if self._dragging:
            self._dragging = False
            self._update_from_pos(
                event.pos(),
                lock_hue=bool(event.modifiers() & QtCore.Qt.ShiftModifier),
                is_final=True,
            )


class RetouchCanvasWidget(QtWidgets.QWidget):
    """High-DPI Zoomable Photo Retouching Viewport featuring:
    - Interactive Split-Screen Before / After Wipe Handle + Hold-Original mode
    - Live Brush Ring Cursor & Clone Stamp Source Crosshair (+)
    - Interactive Aspect-Ratio Crop Frame with Rule-of-Thirds overlay & handles
    """

    cloneSourcePicked = QtCore.pyqtSignal(QtCore.QPointF)
    fileDropped = QtCore.pyqtSignal(str)
    emptyCanvasClicked = QtCore.pyqtSignal()
    localMaskHandlesMoved = QtCore.pyqtSignal(bool)  # is_final_release
    maskColorSampled = QtCore.pyqtSignal(int, int, int)  # (r, g, b) from base_image
    zoomChanged = QtCore.pyqtSignal(float)
    maskStrokeFinished = QtCore.pyqtSignal()
    inpaintApplied = QtCore.pyqtSignal()

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self._empty_hint = ""

        self.zoom = 1.0
        self.pan = QtCore.QPointF(0.0, 0.0)
        self._auto_fit_pending = True

        self.current_tool = "heal"  # view, heal, clone, liq_push, liq_bloat, liq_pucker, liq_restore, dodge, burn, blur, crop
        self.brush_radius = 34.0
        self.brush_strength = 0.72

        # Clone Stamp state
        self.clone_source_pt = None     # QPointF in image coordinates
        self.clone_offset = (0.0, 0.0)  # (src_x - dst_x, src_y - dst_y)
        self._clone_offset_locked = False

        # Before / After comparison state
        self.split_compare = False
        self.split_ratio = 0.50         # 0.05 .. 0.95 across displayed image width
        self.hold_original = False
        self._dragging_split = False
        self.before_label = "原图 BEFORE"
        self.after_label = "精修后 AFTER"

        # Crop state
        self.crop_rect_img = QtCore.QRectF()
        self.crop_aspect = 0.0          # 0.0 = free, else width / height
        self._crop_drag_mode = None     # "move", "tl", "tr", "bl", "br"
        self._crop_drag_origin = QtCore.QPointF()
        self._crop_rect_start = QtCore.QRectF()

        # Local Linear / Radial / Hand-Painted Brush Mask & Color-Range Eyedropper state
        self.show_mask_overlay = False
        self.mask_eyedropper_active = False
        self.mask_paint_mode = None     # None, "add", or "erase"
        self.mask_brush_radius = 75.0
        self._painting_mask = False
        self._mask_drag_handle = None   # "p0" or "p1"
        self._checker_brush = self._make_checker_brush()

        # Interaction state
        self._hover_pos = QtCore.QPointF(-999, -999)
        self._panning = False
        self._pan_last = QtCore.QPoint()
        self._space_held = False
        self._painting = False
        self._painting_inpaint = False
        self._inpaint_mask_img = QtGui.QImage()
        self._inpaint_preview_img = QtGui.QImage()
        self._last_stroke_had_drag = False
        self._last_stroke_was_brush = False
        self._last_img_pt = QtCore.QPointF()

        self.session.imageUpdated.connect(self._on_session_image_updated)

    @staticmethod
    def _make_checker_brush():
        tile = QtGui.QImage(16, 16, QtGui.QImage.Format_RGB32)
        p = QtGui.QPainter(tile)
        c1 = QtGui.QColor("#1A1F2A")
        c2 = QtGui.QColor("#242B3A")
        p.fillRect(0, 0, 8, 8, c1)
        p.fillRect(8, 8, 8, 8, c1)
        p.fillRect(8, 0, 8, 8, c2)
        p.fillRect(0, 8, 8, 8, c2)
        p.end()
        return QtGui.QBrush(tile)

    def _on_session_image_updated(self):
        img = self.session.developed_image
        if not img.isNull():
            if self.crop_rect_img.isEmpty() or self.crop_rect_img.right() > img.width() or self.crop_rect_img.bottom() > img.height():
                self.reset_crop_box()
        self.update()

    def fit_to_view(self):
        img = self.session.developed_image
        if img.isNull() or self.width() < 40 or self.height() < 40:
            self._auto_fit_pending = True
            return
        avail_w = max(40.0, self.width() - 48.0)
        avail_h = max(40.0, self.height() - 48.0)
        self.zoom = min(avail_w / img.width(), avail_h / img.height())
        dw = img.width() * self.zoom
        dh = img.height() * self.zoom
        self.pan = QtCore.QPointF((self.width() - dw) * 0.5, (self.height() - dh) * 0.5)
        self._auto_fit_pending = False
        self.zoomChanged.emit(self.zoom)
        self.update()

    def toggle_100_percent(self, anchor_widget_pos=None):
        """One-click / Double-click toggle between Fit-to-View and crisp 1:1 (100%) pixel zoom."""
        img = self.session.developed_image
        if img.isNull():
            return
        if abs(self.zoom - 1.0) < 0.04:
            self.fit_to_view()
            return
        if anchor_widget_pos is None:
            ipt = QtCore.QPointF(img.width() * 0.5, img.height() * 0.5)
        else:
            anchor = QtCore.QPointF(anchor_widget_pos)
            ipt = self.screen_to_image(anchor)
            ipt = QtCore.QPointF(
                max(0.0, min(float(img.width()), ipt.x())),
                max(0.0, min(float(img.height()), ipt.y())),
            )
        self.zoom = 1.0
        self.pan = QtCore.QPointF(
            self.width() * 0.5 - ipt.x() * self.zoom,
            self.height() * 0.5 - ipt.y() * self.zoom,
        )
        self._auto_fit_pending = False
        self.zoomChanged.emit(self.zoom)
        self.update()

    def set_mask_paint_mode(self, mode):
        self.mask_paint_mode = mode if mode in ("add", "erase") else None
        if self.mask_paint_mode is not None:
            self.mask_eyedropper_active = False
            self.setCursor(QtCore.Qt.CrossCursor)
        else:
            self.unsetCursor()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._auto_fit_pending:
            self.fit_to_view()

    def set_tool(self, tool_id):
        self.current_tool = tool_id
        if tool_id == "crop":
            self.reset_crop_box()
        self.update()

    def set_crop_aspect(self, ratio_wh):
        self.crop_aspect = float(ratio_wh)
        self.reset_crop_box()
        self.update()

    def reset_crop_box(self):
        img = self.session.developed_image
        if img.isNull():
            return
        iw, ih = float(img.width()), float(img.height())
        pad_w, pad_h = iw * 0.08, ih * 0.08
        bw, bh = iw - 2 * pad_w, ih - 2 * pad_h
        if self.crop_aspect > 0.01:
            if bw / bh > self.crop_aspect:
                bw = bh * self.crop_aspect
            else:
                bh = bw / self.crop_aspect
        self.crop_rect_img = QtCore.QRectF((iw - bw) * 0.5, (ih - bh) * 0.5, bw, bh)

    def current_crop_qrect(self):
        return self.crop_rect_img.toAlignedRect()

    def screen_to_image(self, qpos):
        return QtCore.QPointF(
            (qpos.x() - self.pan.x()) / max(1e-4, self.zoom),
            (qpos.y() - self.pan.y()) / max(1e-4, self.zoom),
        )

    def image_to_screen(self, ipt):
        return QtCore.QPointF(
            self.pan.x() + ipt.x() * self.zoom,
            self.pan.y() + ipt.y() * self.zoom,
        )

    def image_rect_on_screen(self):
        img = self.session.developed_image
        if img.isNull():
            return QtCore.QRectF()
        return QtCore.QRectF(self.pan.x(), self.pan.y(), img.width() * self.zoom, img.height() * self.zoom)

    def set_mask_eyedropper(self, active):
        self.mask_eyedropper_active = bool(active)
        if active:
            self.setCursor(QtCore.Qt.CrossCursor)
        else:
            self.unsetCursor()
        self.update()

    def _sample_base_rgb_at(self, ipt):
        base = self.session.base_image
        if base.isNull():
            return None
        ix = max(0, min(base.width() - 1, int(round(ipt.x()))))
        iy = max(0, min(base.height() - 1, int(round(ipt.y()))))
        rs = gs = bs = cnt = 0
        for dy in (-1, 0, 1):
            yy = max(0, min(base.height() - 1, iy + dy))
            for dx in (-1, 0, 1):
                xx = max(0, min(base.width() - 1, ix + dx))
                px = base.pixel(xx, yy)
                rs += QtGui.qRed(px)
                gs += QtGui.qGreen(px)
                bs += QtGui.qBlue(px)
                cnt += 1
        return (int(round(rs / cnt)), int(round(gs / cnt)), int(round(bs / cnt)))

    def set_empty_hint(self, text):
        self._empty_hint = text or ""
        self.update()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            for u in event.mimeData().urls():
                if u.isLocalFile():
                    ext = u.toLocalFile().lower().rsplit(".", 1)[-1]
                    if ext in ("png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"):
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            for u in event.mimeData().urls():
                if u.isLocalFile():
                    p = u.toLocalFile()
                    self.fileDropped.emit(p)
                    event.acceptProposedAction()
                    return

    # ---------------- Painting & Overlay HUD ----------------

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)

        p.fillRect(self.rect(), QtGui.QColor("#0E1117"))

        img = self.session.developed_image
        if img.isNull():
            avail = self.rect().adjusted(24, 24, -24, -24)
            p.setPen(QtGui.QPen(QtGui.QColor("#252E3F"), 1.5, QtCore.Qt.DashLine))
            p.drawRoundedRect(QtCore.QRectF(avail), 12.0, 12.0)
            p.setPen(QtGui.QColor("#7384A0"))
            f = p.font()
            f.setPointSize(10)
            p.setFont(f)
            p.drawText(avail, QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, self._empty_hint)
            p.end()
            return
        if self._auto_fit_pending:
            self.fit_to_view()

        dest = self.image_rect_on_screen()

        # Drop shadow + darkroom transparency checkerboard behind photo
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 145))
        p.drawRoundedRect(dest.adjusted(3, 5, 6, 8), 4.0, 4.0)
        p.fillRect(dest, self._checker_brush)

        orig = self.session.original_import
        can_compare = (not orig.isNull()) and (orig.size() == img.size())

        if self.hold_original and can_compare:
            p.drawImage(dest, orig)
            self._draw_corner_badge(p, dest.left() + 12, dest.top() + 12, self.before_label, "#3A2B18", "#FFD47A")
        elif self.split_compare and can_compare:
            split_x = dest.left() + dest.width() * self.split_ratio
            # Left half: Original Before
            p.save()
            p.setClipRect(QtCore.QRectF(dest.left(), dest.top(), split_x - dest.left(), dest.height()))
            p.drawImage(dest, orig)
            p.restore()
            # Right half: Retouched After
            p.save()
            p.setClipRect(QtCore.QRectF(split_x, dest.top(), dest.right() - split_x, dest.height()))
            p.drawImage(dest, img)
            p.restore()

            # Split Wipe Divider Line + Handle (placed at 82% height so portrait center stays unobstructed)
            p.setPen(QtGui.QPen(QtGui.QColor("#FFFFFF"), 2.0))
            p.drawLine(QtCore.QPointF(split_x, dest.top()), QtCore.QPointF(split_x, dest.bottom()))

            hy = dest.top() + dest.height() * 0.82
            p.setPen(QtGui.QPen(QtGui.QColor("#11161F"), 1.5))
            p.setBrush(QtGui.QColor("#F4F8FF"))
            p.drawEllipse(QtCore.QPointF(split_x, hy), 15.0, 15.0)
            f = QtGui.QFont("Segoe UI Symbol", 8)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QtGui.QColor("#162338"))
            p.drawText(QtCore.QRectF(split_x - 15, hy - 15, 30, 30), QtCore.Qt.AlignCenter, "◀▶")

            self._draw_corner_badge(p, dest.left() + 12, dest.top() + 12, self.before_label, "#222938", "#DCE6F7")
            self._draw_corner_badge(p, dest.right() - 108, dest.top() + 12, self.after_label, "#1B4674", "#9ED0FF")
        else:
            p.drawImage(dest, img)

        # Photo crisp border
        p.setPen(QtGui.QPen(QtGui.QColor("#2A3344"), 1.0))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(dest)

        # Live Magic Object Removal (Inpaint) Magenta Stroke Preview Overlay
        if self._painting_inpaint and not self._inpaint_preview_img.isNull():
            p.drawImage(dest, self._inpaint_preview_img)

        # Interactive Local Linear / Radial Mask Handles (shown when Cut/Mask tab is active & mask_type > 0)
        mtype = self.session.params.mask_type
        if self.show_mask_overlay and mtype in (1, 2):
            iw, ih = float(img.width()), float(img.height())
            s0 = self.image_to_screen(QtCore.QPointF(self.session.params.mask_p0[0] * iw, self.session.params.mask_p0[1] * ih))
            s1 = self.image_to_screen(QtCore.QPointF(self.session.params.mask_p1[0] * iw, self.session.params.mask_p1[1] * ih))
            p.setPen(QtGui.QPen(QtGui.QColor(78, 214, 255, 200), 1.6, QtCore.Qt.DashLine))
            p.setBrush(QtCore.Qt.NoBrush)
            if mtype == 1:
                p.drawLine(s0, s1)
                vx, vy = s1.x() - s0.x(), s1.y() - s0.y()
                vlen = max(1.0, math.hypot(vx, vy))
                nx, ny = -vy / vlen * 95.0, vx / vlen * 95.0
                p.drawLine(QtCore.QPointF(s0.x() - nx, s0.y() - ny), QtCore.QPointF(s0.x() + nx, s0.y() + ny))
                p.drawLine(QtCore.QPointF(s1.x() - nx, s1.y() - ny), QtCore.QPointF(s1.x() + nx, s1.y() + ny))
            else:
                rx = max(12.0, abs(s1.x() - s0.x()))
                ry = max(12.0, abs(s1.y() - s0.y()))
                p.drawEllipse(s0, rx, ry)
                p.drawLine(s0, s1)

            p.setPen(QtGui.QPen(QtGui.QColor("#0D121A"), 1.6))
            p.setBrush(QtGui.QColor("#3AE8E2"))
            p.drawEllipse(s0, 6.5, 6.5)
            p.setBrush(QtGui.QColor("#FFFFFF"))
            p.drawEllipse(s1, 6.0, 6.0)

        # Eyedropper Color-Range Mask Live Loupe Ring
        if self.mask_eyedropper_active and self.rect().contains(self._hover_pos.toPoint()):
            ipt = self.screen_to_image(self._hover_pos)
            rgb = self._sample_base_rgb_at(ipt)
            if rgb is not None:
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(QtGui.QPen(QtGui.QColor("#0B0F17"), 5.5))
                p.drawEllipse(self._hover_pos, 15.0, 15.0)
                p.setPen(QtGui.QPen(QtGui.QColor(*rgb), 3.6))
                p.drawEllipse(self._hover_pos, 15.0, 15.0)
                p.setPen(QtGui.QPen(QtGui.QColor("#FFFFFF"), 1.2))
                p.drawEllipse(self._hover_pos, 17.5, 17.5)

        # Crop Overlay & Rule-of-Thirds Grid
        elif self.current_tool == "crop" and not self.crop_rect_img.isEmpty():
            tl = self.image_to_screen(self.crop_rect_img.topLeft())
            br = self.image_to_screen(self.crop_rect_img.bottomRight())
            crect = QtCore.QRectF(tl, br)

            # Darken outside crop box
            dim_path = QtGui.QPainterPath()
            dim_path.addRect(dest)
            inner_path = QtGui.QPainterPath()
            inner_path.addRect(crect)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(8, 10, 15, 165))
            p.drawPath(dim_path.subtracted(inner_path))

            # Rule-of-thirds grid & corner handles
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 120), 1.0, QtCore.Qt.DashLine))
            p.setBrush(QtCore.Qt.NoBrush)
            for frac in (1.0 / 3.0, 2.0 / 3.0):
                gx = crect.left() + crect.width() * frac
                gy = crect.top() + crect.height() * frac
                p.drawLine(QtCore.QPointF(gx, crect.top()), QtCore.QPointF(gx, crect.bottom()))
                p.drawLine(QtCore.QPointF(crect.left(), gy), QtCore.QPointF(crect.right(), gy))

            p.setPen(QtGui.QPen(QtGui.QColor("#52ADFF"), 2.0))
            p.drawRect(crect)
            p.setBrush(QtGui.QColor("#FFFFFF"))
            for pt in (crect.topLeft(), crect.topRight(), crect.bottomLeft(), crect.bottomRight()):
                p.drawRect(QtCore.QRectF(pt.x() - 5, pt.y() - 5, 10, 10))

        # Hand-Painted Local Mask Brush / Eraser Soft Ring Cursor
        elif self.mask_paint_mode in ("add", "erase") and self.rect().contains(self._hover_pos.toPoint()):
            scr_r = max(4.0, self.mask_brush_radius * self.zoom)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 175), 2.8))
            p.drawEllipse(self._hover_pos, scr_r, scr_r)
            ring_col = "#FF5478" if self.mask_paint_mode == "add" else "#5CE1FF"
            p.setPen(QtGui.QPen(QtGui.QColor(ring_col), 1.6, QtCore.Qt.DashLine))
            p.drawEllipse(self._hover_pos, scr_r, scr_r)
            f_frac = max(0.15, 1.0 - (self.session.params.mask_feather / 100.0) * 0.72)
            p.setPen(QtGui.QPen(QtGui.QColor(ring_col), 1.0, QtCore.Qt.DotLine))
            p.drawEllipse(self._hover_pos, scr_r * f_frac, scr_r * f_frac)

        # Local Retouch Brush Ring Cursor & Clone Stamp Source Crosshair
        elif self.current_tool not in ("view", "crop") and self.rect().contains(self._hover_pos.toPoint()):
            scr_r = max(3.0, self.brush_radius * self.zoom)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 160), 2.2))
            p.drawEllipse(self._hover_pos, scr_r, scr_r)
            ring_col = (
                "#FF54B8" if self.current_tool == "inpaint"
                else ("#5CE1FF" if self.current_tool.startswith("liq_") else ("#FFD84D" if self.current_tool == "heal" else "#FFFFFF"))
            )
            p.setPen(QtGui.QPen(QtGui.QColor(ring_col), 1.3))
            p.drawEllipse(self._hover_pos, scr_r, scr_r)

            if self.current_tool == "clone":
                src_pt = None
                if self._clone_offset_locked:
                    cur_ipt = self.screen_to_image(self._hover_pos)
                    src_pt = self.image_to_screen(
                        QtCore.QPointF(cur_ipt.x() + self.clone_offset[0], cur_ipt.y() + self.clone_offset[1])
                    )
                elif self.clone_source_pt is not None:
                    src_pt = self.image_to_screen(self.clone_source_pt)
                if src_pt is not None:
                    p.setPen(QtGui.QPen(QtGui.QColor("#3AE8E2"), 1.8))
                    p.drawLine(QtCore.QPointF(src_pt.x() - 9, src_pt.y()), QtCore.QPointF(src_pt.x() + 9, src_pt.y()))
                    p.drawLine(QtCore.QPointF(src_pt.x(), src_pt.y() - 9), QtCore.QPointF(src_pt.x(), src_pt.y() + 9))
                    p.drawEllipse(src_pt, 6.0, 6.0)

        p.end()

    def _draw_corner_badge(self, p, x, y, text, bg_hex, fg_hex):
        f = QtGui.QFont("Microsoft YaHei UI", 8)
        f.setBold(True)
        p.setFont(f)
        tw = QtGui.QFontMetrics(f).horizontalAdvance(text)
        r = QtCore.QRectF(x, y, max(76, tw + 18), 22)
        p.setPen(QtGui.QPen(QtGui.QColor(fg_hex), 1.0))
        bg = QtGui.QColor(bg_hex)
        bg.setAlpha(215)
        p.setBrush(bg)
        p.drawRoundedRect(r, 5.0, 5.0)
        p.setPen(QtGui.QColor(fg_hex))
        p.drawText(r, QtCore.Qt.AlignCenter, text)

    # ---------------- Mouse & Wheel Interaction ----------------

    def wheelEvent(self, event):
        img = self.session.developed_image
        if img.isNull():
            return
        before_ipt = self.screen_to_image(event.pos())
        factor = 1.15 if event.angleDelta().y() > 0 else (1.0 / 1.15)
        self.zoom = max(0.10, min(10.0, self.zoom * factor))
        self.pan = QtCore.QPointF(
            event.pos().x() - before_ipt.x() * self.zoom,
            event.pos().y() - before_ipt.y() * self.zoom,
        )
        self._auto_fit_pending = False
        self.zoomChanged.emit(self.zoom)
        self.update()

    def mouseDoubleClickEvent(self, event):
        if event.button() != QtCore.Qt.LeftButton or self.session.developed_image.isNull():
            return
        if self.current_tool == "crop" or self.mask_eyedropper_active or self.mask_paint_mode in ("add", "erase"):
            return
        # Revert accidental single-click zero-drag brush dab before toggling 1:1 zoom
        if self._last_stroke_was_brush and not self._last_stroke_had_drag:
            self.session.undo()
            self._last_stroke_was_brush = False
        self.toggle_100_percent(event.pos())

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            self.setCursor(QtCore.Qt.OpenHandCursor)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == QtCore.Qt.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            self.unsetCursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def mousePressEvent(self, event):
        if self.session.developed_image.isNull():
            if event.button() == QtCore.Qt.LeftButton:
                self.emptyCanvasClicked.emit()
            return
        pos = event.pos()
        self._hover_pos = QtCore.QPointF(pos)
        dest = self.image_rect_on_screen()

        # 0.5 Smart Color-Range Mask Eyedropper pick!
        if event.button() == QtCore.Qt.LeftButton and self.mask_eyedropper_active and dest.contains(QtCore.QPointF(pos)):
            rgb = self._sample_base_rgb_at(self.screen_to_image(pos))
            if rgb is not None:
                self.set_mask_eyedropper(False)
                self.maskColorSampled.emit(rgb[0], rgb[1], rgb[2])
            return

        # 1. Check Split Before/After divider grab first
        if event.button() == QtCore.Qt.LeftButton and self.split_compare and not dest.isEmpty():
            split_x = dest.left() + dest.width() * self.split_ratio
            if abs(pos.x() - split_x) <= 16 and dest.top() <= pos.y() <= dest.bottom():
                self._dragging_split = True
                return

        # 1.5 Check Local Mask Handle grab when visible
        if (
            event.button() == QtCore.Qt.LeftButton
            and self.show_mask_overlay
            and self.session.params.mask_type in (1, 2)
        ):
            img = self.session.developed_image
            iw, ih = float(img.width()), float(img.height())
            s0 = self.image_to_screen(QtCore.QPointF(self.session.params.mask_p0[0] * iw, self.session.params.mask_p0[1] * ih))
            s1 = self.image_to_screen(QtCore.QPointF(self.session.params.mask_p1[0] * iw, self.session.params.mask_p1[1] * ih))
            if math.hypot(pos.x() - s0.x(), pos.y() - s0.y()) <= 16:
                self._mask_drag_handle = "p0"
                return
            if math.hypot(pos.x() - s1.x(), pos.y() - s1.y()) <= 16:
                self._mask_drag_handle = "p1"
                return

        # 2. Panning (Middle button, Space+Left, or View tool)
        if (
            event.button() == QtCore.Qt.MiddleButton
            or (event.button() == QtCore.Qt.LeftButton and (self._space_held or self.current_tool == "view"))
        ):
            self._panning = True
            self._pan_last = pos
            self.setCursor(QtCore.Qt.ClosedHandCursor)
            return

        if event.button() != QtCore.Qt.LeftButton:
            return

        ipt = self.screen_to_image(pos)

        # 2.5 Non-Destructive Hand-Painted Brush Mask Stroke (mask_type == 5)
        if self.mask_paint_mode in ("add", "erase"):
            self._painting_mask = True
            self._last_stroke_was_brush = False
            self._last_img_pt = ipt
            self.session.push_undo(include_pixels=False, include_mask=True)
            self.session.paint_brush_mask_segment(
                ipt, ipt,
                radius=self.mask_brush_radius,
                erase=(self.mask_paint_mode == "erase"),
                feather=self.session.params.mask_feather / 100.0,
            )
            self.update()
            return

        # 3. Crop Frame Handles / Move
        if self.current_tool == "crop" and not self.crop_rect_img.isEmpty():
            tl = self.image_to_screen(self.crop_rect_img.topLeft())
            br = self.image_to_screen(self.crop_rect_img.bottomRight())
            crect = QtCore.QRectF(tl, br)
            for tag, cpt in (
                ("tl", crect.topLeft()),
                ("tr", crect.topRight()),
                ("bl", crect.bottomLeft()),
                ("br", crect.bottomRight()),
            ):
                if math.hypot(pos.x() - cpt.x(), pos.y() - cpt.y()) <= 14:
                    self._crop_drag_mode = tag
                    self._crop_drag_origin = ipt
                    self._crop_rect_start = QtCore.QRectF(self.crop_rect_img)
                    return
            if crect.contains(QtCore.QPointF(pos)):
                self._crop_drag_mode = "move"
                self._crop_drag_origin = ipt
                self._crop_rect_start = QtCore.QRectF(self.crop_rect_img)
            return

        # 4. Clone Stamp Alt+Click Source Anchor Sampling
        if self.current_tool == "clone" and (event.modifiers() & QtCore.Qt.AltModifier):
            self.clone_source_pt = ipt
            self._clone_offset_locked = False
            self.cloneSourcePicked.emit(ipt)
            self.update()
            return

        # 4.5 Magic Object Removal (Inpaint) Stroke Start
        if self.current_tool == "inpaint":
            img = self.session.base_image
            if not img.isNull():
                self._painting_inpaint = True
                self._last_stroke_was_brush = False
                self._last_img_pt = ipt
                self._inpaint_mask_img = QtGui.QImage(img.width(), img.height(), QtGui.QImage.Format_ARGB32_Premultiplied)
                self._inpaint_mask_img.fill(QtGui.QColor(0, 0, 0, 255))
                self._inpaint_preview_img = QtGui.QImage(img.width(), img.height(), QtGui.QImage.Format_ARGB32_Premultiplied)
                self._inpaint_preview_img.fill(QtCore.Qt.transparent)
                self._stamp_inpaint_segment(ipt, ipt)
                self.update()
            return

        # 5. Local Retouching Brush Stroke Start
        if self.current_tool not in ("view", "crop"):
            if self.current_tool == "clone":
                if self.clone_source_pt is None:
                    # Smart fallback neighbor offset if user paints directly without Alt+Click
                    self.clone_offset = (-self.brush_radius * 2.0, 0.0)
                    self._clone_offset_locked = True
                elif not self._clone_offset_locked:
                    self.clone_offset = (
                        self.clone_source_pt.x() - ipt.x(),
                        self.clone_source_pt.y() - ipt.y(),
                    )
                    self._clone_offset_locked = True

            self._painting = True
            self._last_stroke_had_drag = False
            self._last_stroke_was_brush = True
            self._last_img_pt = ipt
            self.session.begin_brush_stroke(self.current_tool)
            # Immediate single-click dab for Spot Heal / Bloat / Pucker / Clone / Dodge / Burn
            if self.current_tool != "liq_push":
                self.session.apply_brush_segment(
                    self.current_tool, ipt, ipt,
                    radius=self.brush_radius,
                    strength=self.brush_strength,
                    clone_offset=self.clone_offset,
                )
            self.update()

    def mouseMoveEvent(self, event):
        pos = event.pos()
        self._hover_pos = QtCore.QPointF(pos)
        dest = self.image_rect_on_screen()

        if self._dragging_split and not dest.isEmpty():
            self.split_ratio = max(0.04, min(0.96, (pos.x() - dest.left()) / max(1.0, dest.width())))
            self.update()
            return

        if self._mask_drag_handle is not None:
            img = self.session.developed_image
            if not img.isNull():
                ipt = self.screen_to_image(pos)
                nx = max(0.02, min(0.98, ipt.x() / max(1.0, float(img.width()))))
                ny = max(0.02, min(0.98, ipt.y() / max(1.0, float(img.height()))))
                if self._mask_drag_handle == "p0":
                    self.session.params.mask_p0 = (nx, ny)
                else:
                    self.session.params.mask_p1 = (nx, ny)
                self.localMaskHandlesMoved.emit(False)
                self.update()
            return

        if self._panning:
            delta = pos - self._pan_last
            self._pan_last = pos
            self.pan += QtCore.QPointF(delta.x(), delta.y())
            self._auto_fit_pending = False
            self.update()
            return

        ipt = self.screen_to_image(pos)

        if self._crop_drag_mode is not None:
            img = self.session.developed_image
            if img.isNull():
                return
            iw, ih = float(img.width()), float(img.height())
            dx = ipt.x() - self._crop_drag_origin.x()
            dy = ipt.y() - self._crop_drag_origin.y()
            r = QtCore.QRectF(self._crop_rect_start)

            if self._crop_drag_mode == "move":
                nx = max(0.0, min(iw - r.width(), r.left() + dx))
                ny = max(0.0, min(ih - r.height(), r.top() + dy))
                self.crop_rect_img = QtCore.QRectF(nx, ny, r.width(), r.height())
            else:
                if "l" in self._crop_drag_mode:
                    r.setLeft(max(0.0, min(r.right() - 32.0, r.left() + dx)))
                if "r" in self._crop_drag_mode:
                    r.setRight(min(iw, max(r.left() + 32.0, r.right() + dx)))
                if "t" in self._crop_drag_mode:
                    r.setTop(max(0.0, min(r.bottom() - 32.0, r.top() + dy)))
                if "b" in self._crop_drag_mode:
                    r.setBottom(min(ih, max(r.top() + 32.0, r.bottom() + dy)))
                if self.crop_aspect > 0.01:
                    nh = r.width() / self.crop_aspect
                    if r.top() + nh <= ih:
                        r.setHeight(nh)
                    else:
                        r.setHeight(ih - r.top())
                        r.setWidth(r.height() * self.crop_aspect)
                self.crop_rect_img = r
            self.update()
            return

        if self._painting_mask and (event.buttons() & QtCore.Qt.LeftButton):
            self.session.paint_brush_mask_segment(
                self._last_img_pt,
                ipt,
                radius=self.mask_brush_radius,
                erase=(self.mask_paint_mode == "erase"),
                feather=self.session.params.mask_feather / 100.0,
                coalesce_preview=True,
            )
            self._last_img_pt = ipt
            self.update()
            return

        if self._painting_inpaint and (event.buttons() & QtCore.Qt.LeftButton):
            self._stamp_inpaint_segment(self._last_img_pt, ipt)
            self._last_img_pt = ipt
            self.update()
            return

        if self._painting and (event.buttons() & QtCore.Qt.LeftButton):
            if math.hypot(ipt.x() - self._last_img_pt.x(), ipt.y() - self._last_img_pt.y()) > 1.5:
                self._last_stroke_had_drag = True
            self.session.apply_brush_segment(
                self.current_tool,
                self._last_img_pt,
                ipt,
                radius=self.brush_radius,
                strength=self.brush_strength,
                clone_offset=self.clone_offset,
            )
            self._last_img_pt = ipt
            self.update()
            return

        self.update()

    def mouseReleaseEvent(self, event):
        if self._dragging_split:
            self._dragging_split = False
        if self._mask_drag_handle is not None:
            self._mask_drag_handle = None
            self.localMaskHandlesMoved.emit(True)
        if self._panning:
            self._panning = False
            if self._space_held:
                self.setCursor(QtCore.Qt.OpenHandCursor)
            else:
                self.unsetCursor()
        if self._crop_drag_mode is not None:
            self._crop_drag_mode = None
        if self._painting_mask:
            self._painting_mask = False
            if self.session._mask_coalesce_timer.isActive():
                self.session._mask_coalesce_timer.stop()
            self.session.develop(fast_preview=False)
            self.maskStrokeFinished.emit()
        if self._painting_inpaint:
            self._painting_inpaint = False
            msk = self._inpaint_mask_img
            self._inpaint_mask_img = QtGui.QImage()
            self._inpaint_preview_img = QtGui.QImage()
            if not msk.isNull() and self.session.apply_object_removal(msk):
                self.inpaintApplied.emit()
        if self._painting:
            self._painting = False
            self.session.finish_brush_stroke(self.current_tool)
        self.update()

    def _stamp_inpaint_segment(self, p0, p1):
        if self._inpaint_mask_img.isNull() or self._inpaint_preview_img.isNull():
            return
        r = max(6.0, float(self.brush_radius))
        pen_w = r * 2.0
        pm = QtGui.QPainter(self._inpaint_mask_img)
        pm.setRenderHint(QtGui.QPainter.Antialiasing, True)
        pm.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255), pen_w, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        pm.drawLine(p0, p1)
        pm.end()

        pp = QtGui.QPainter(self._inpaint_preview_img)
        pp.setRenderHint(QtGui.QPainter.Antialiasing, True)
        pp.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
        pp.setPen(QtGui.QPen(QtGui.QColor(255, 72, 164, 145), pen_w, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        pp.drawLine(p0, p1)
        pp.end()
