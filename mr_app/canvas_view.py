import ctypes
import math
from PyQt5 import QtCore, QtGui, QtWidgets
from .engine import MRBrushEngine, smart_flood_fill
from .retouch_engine import NATIVE_DSP


class MRCanvasView(QtWidgets.QWidget):
    colorSampled = QtCore.pyqtSignal(QtGui.QColor)
    zoomChanged = QtCore.pyqtSignal(float)
    rotationChanged = QtCore.pyqtSignal(float)
    selectionChanged = QtCore.pyqtSignal(bool)
    strokeFinished = QtCore.pyqtSignal()
    speechBubbleRequested = QtCore.pyqtSignal(QtCore.QPointF)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setAttribute(QtCore.Qt.WA_StaticContents, False)

        self.document = None
        self.brush_engine = MRBrushEngine()

        # Active tool & brush settings
        self.current_tool = "gpen"
        self.lasso_fill_mode = False
        self.select_lasso_mode = False  # False=Rect Marquee, True=Free Lasso Selection
        self.wand_layer_only = False    # False=Sample Composite Visible, True=Sample Active Layer Only
        self.wand_tolerance = 32
        self.brush_size = 10.0
        self.brush_opacity = 1.0
        self.stabilizer_level = 2  # 0=Off, 2=Smooth, 3=Max
        self.fg_color = QtGui.QColor("#141518")
        self.bg_color = QtGui.QColor("#FFFFFF")

        # Viewport transform (Zoom, Pan, Mirror, Free Rotation)
        self.zoom = 0.36
        self.pan_offset = QtCore.QPointF(0.0, 0.0)
        self.mirror_view = False
        self.view_angle_deg = 0.0
        self._panning = False
        self._rotating_view = False
        self._space_down = False
        self._r_key_down = False
        self._pan_start_mouse = QtCore.QPointF()
        self._pan_start_offset = QtCore.QPointF()
        self._rot_start_angle = 0.0
        self._rot_mouse_start_ang = 0.0

        # Symmetry Ruler ("none", "vertical", "radial6")
        self.symmetry_mode = "none"

        # Perspective Ruler ("none", "1pt", "2pt") + Shift Straight-Line Assist
        self.persp_mode = "none"
        self.persp_vp1 = QtCore.QPointF(750.0, 880.0)
        self.persp_vp2 = QtCore.QPointF(1290.0, 880.0)
        self._dragging_vp = 0  # 0=none, 1=vp1, 2=vp2
        self._stroke_start_pt = QtCore.QPointF()
        self._persp_locked_dir = None
        self._shift_line_active = False
        self._shift_line_p0 = QtCore.QPointF()
        self._shift_line_p1 = QtCore.QPointF()

        # Selection Marquee / Lasso state (in document coordinates)
        self.selection_path = QtGui.QPainterPath()
        self._sel_dragging = False
        self._sel_start_pt = QtCore.QPointF()
        self._sel_cur_rect = QtCore.QRectF()
        self._sel_lasso_pts = []
        self._sel_pre_stroke_img = None
        self._ants_offset = 0.0
        self._ants_timer = QtCore.QTimer(self)
        self._ants_timer.setInterval(130)
        self._ants_timer.timeout.connect(self._tick_marching_ants)

        # Active stroke state
        self._drawing = False
        self._using_tablet = False
        self._stroke_layer = None
        self._cel_buffer = None
        self._smudge_state = None
        self._stab_pos = QtCore.QPointF()
        self._raw_target_pos = QtCore.QPointF()
        self._prev_pt = QtCore.QPointF()
        self._prev_mid = QtCore.QPointF()
        self._prev_press = 0.5
        self._stroke_dist = 0.0

        # Lasso fill state
        self._lasso_points = []

        # Transform state (supports full-layer OR active-selection local scale, move & 360° free rotation!)
        self._tx_active = False
        self._tx_orig_img = None
        self._tx_bg_img = None
        self._tx_float_img = None
        self._tx_sel_path_orig = None
        self._tx_bounds = QtCore.QRectF()
        self._tx_rect = QtCore.QRectF()
        self._tx_angle_deg = 0.0
        self._tx_start_angle = 0.0
        self._tx_drag_start_ang = 0.0
        self._tx_drag_mode = None  # "move", "rotate", or corner "tl", "tr", "bl", "br"
        self._tx_drag_start = QtCore.QPointF()
        self._tx_rect_start = QtCore.QRectF()
        self._liq_alpha_snap = None

        # Live cursor tracking
        self._cursor_widget_pos = None

    def set_document(self, doc):
        if self.document is not None:
            try:
                self.document.canvasUpdated.disconnect(self._on_doc_updated)
            except Exception:
                pass
        self._cancel_transform_if_needed()
        self.clear_selection()
        self.document = doc
        if doc is not None:
            doc.canvasUpdated.connect(self._on_doc_updated)
            self._reset_perspective_vps()
            QtCore.QTimer.singleShot(20, self.fit_to_view)
        self.update()

    def _on_doc_updated(self, dirty_doc_rect):
        self.update()

    def fit_to_view(self):
        if self.document is None or self.width() < 40 or self.height() < 40:
            return
        avail_w = self.width() - 64.0
        avail_h = self.height() - 64.0
        rad = math.radians(abs(self.view_angle_deg))
        rot_w = self.document.width * abs(math.cos(rad)) + self.document.height * abs(math.sin(rad))
        rot_h = self.document.width * abs(math.sin(rad)) + self.document.height * abs(math.cos(rad))
        zx = avail_w / max(1.0, rot_w)
        zy = avail_h / max(1.0, rot_h)
        self.zoom = max(0.08, min(4.0, min(zx, zy)))
        self.pan_offset = QtCore.QPointF(0.0, 0.0)
        self.zoomChanged.emit(self.zoom)
        self.update()

    def set_mirror(self, enabled):
        self.mirror_view = bool(enabled)
        self.update()

    def set_rotation(self, deg):
        a = ((float(deg) + 180.0) % 360.0) - 180.0
        if abs(a) < 0.05:
            a = 0.0
        self.view_angle_deg = a
        self.rotationChanged.emit(self.view_angle_deg)
        self.update()

    def step_rotation(self, delta_deg):
        self.set_rotation(self.view_angle_deg + float(delta_deg))

    def reset_rotation(self):
        self.set_rotation(0.0)

    def set_symmetry_mode(self, mode):
        self.symmetry_mode = mode if mode in ("none", "vertical", "radial6") else "none"
        self.update()

    def _reset_perspective_vps(self):
        if self.document is None:
            return
        w, h = float(self.document.width), float(self.document.height)
        if self.persp_mode == "2pt":
            self.persp_vp1 = QtCore.QPointF(w * 0.14, h * 0.44)
            self.persp_vp2 = QtCore.QPointF(w * 0.86, h * 0.44)
        else:
            self.persp_vp1 = QtCore.QPointF(w * 0.50, h * 0.44)
            self.persp_vp2 = QtCore.QPointF(w * 0.86, h * 0.44)

    def set_perspective_mode(self, mode):
        mode = mode if mode in ("none", "1pt", "2pt") else "none"
        changed = mode != self.persp_mode
        self.persp_mode = mode
        if changed and mode != "none":
            self._reset_perspective_vps()
        self.update()

    def _snap_to_perspective(self, dpos):
        """Magnetically snaps brush stroke position along the closest 1-pt or 2-pt perspective ray."""
        if self.persp_mode not in ("1pt", "2pt"):
            return dpos
        p0 = self._stroke_start_pt
        vx = dpos.x() - p0.x()
        vy = dpos.y() - p0.y()
        dist = math.hypot(vx, vy)
        if self._persp_locked_dir is None:
            if dist < 6.0:
                return dpos
            ux, uy = vx / dist, vy / dist
            candidates = [(0.0, 1.0)]
            if self.persp_mode == "1pt":
                candidates.append((1.0, 0.0))
            for vp in ([self.persp_vp1] if self.persp_mode == "1pt" else [self.persp_vp1, self.persp_vp2]):
                dx, dy = vp.x() - p0.x(), vp.y() - p0.y()
                d_vp = math.hypot(dx, dy)
                if d_vp > 8.0:
                    candidates.append((dx / d_vp, dy / d_vp))
            best = max(candidates, key=lambda c: abs(ux * c[0] + uy * c[1]))
            self._persp_locked_dir = best
        ax, ay = self._persp_locked_dir
        proj = vx * ax + vy * ay
        return QtCore.QPointF(p0.x() + ax * proj, p0.y() + ay * proj)

    # ---------------- Local Selection Helpers (Rect / Lasso) ----------------

    def has_selection(self):
        return (not self.selection_path.isEmpty()) and (not self.selection_path.boundingRect().isEmpty())

    def _tick_marching_ants(self):
        if not self.has_selection():
            self._ants_timer.stop()
            return
        self._ants_offset = (self._ants_offset + 1.5) % 12.0
        self.update()

    def set_selection_path(self, qpath):
        if self.document is None or qpath is None or qpath.isEmpty():
            self.clear_selection()
            return
        doc_bounds = QtGui.QPainterPath()
        doc_bounds.addRect(0.0, 0.0, float(self.document.width), float(self.document.height))
        clipped = qpath.intersected(doc_bounds)
        if clipped.isEmpty() or clipped.boundingRect().width() < 2 or clipped.boundingRect().height() < 2:
            self.clear_selection()
            return
        self.selection_path = clipped
        if not self._ants_timer.isActive():
            self._ants_timer.start()
        self.selectionChanged.emit(True)
        self.update()

    def clear_selection(self):
        had = self.has_selection()
        self.selection_path = QtGui.QPainterPath()
        self._sel_dragging = False
        self._sel_cur_rect = QtCore.QRectF()
        self._sel_lasso_pts.clear()
        self._ants_timer.stop()
        if had:
            self.selectionChanged.emit(False)
        self.update()

    def invert_selection(self):
        if self.document is None or not self.has_selection():
            return False
        full = QtGui.QPainterPath()
        full.addRect(0.0, 0.0, float(self.document.width), float(self.document.height))
        inv = full.subtracted(self.selection_path)
        self.set_selection_path(inv)
        return True

    def _mask8_to_qpath(self, mask_qimg):
        path = QtGui.QPainterPath()
        path.setFillRule(QtCore.Qt.OddEvenFill)
        if mask_qimg is None or mask_qimg.isNull() or NATIVE_DSP.lib is None:
            return path
        if not hasattr(NATIVE_DSP.lib, "mr_trace_mask_contours"):
            return path
        w, h = mask_qimg.width(), mask_qimg.height()
        bpl = mask_qimg.bytesPerLine()
        max_ints = max(32768, min(1048576, (w + h) * 32))
        out_buf = (ctypes.c_int32 * max_ints)()
        loops = NATIVE_DSP.lib.mr_trace_mask_contours(
            ctypes.c_void_p(int(mask_qimg.bits())),
            w, h, bpl,
            ctypes.byref(out_buf),
            max_ints,
        )
        if loops <= 0:
            return path
        pos = 0
        while pos < max_ints:
            n_pts = int(out_buf[pos])
            pos += 1
            if n_pts <= 0 or pos + n_pts * 2 > max_ints:
                break
            x0 = float(out_buf[pos])
            y0 = float(out_buf[pos + 1])
            pos += 2
            path.moveTo(x0, y0)
            for _ in range(n_pts - 1):
                xi = float(out_buf[pos])
                yi = float(out_buf[pos + 1])
                pos += 2
                path.lineTo(xi, yi)
            path.closeSubpath()
        return path

    def magic_wand_select_at(self, sx, sy, add_to_existing=False):
        if self.document is None or NATIVE_DSP.lib is None or not hasattr(NATIVE_DSP.lib, "mr_magic_wand_mask"):
            return False
        w, h = self.document.width, self.document.height
        if not (0 <= sx < w and 0 <= sy < h):
            return False
        act = self.document.active_layer()
        ref_src = (act.image if (self.wand_layer_only and act is not None) else self.document.composite_image)
        ref_argb = (
            ref_src
            if ref_src.format() in (QtGui.QImage.Format_ARGB32, QtGui.QImage.Format_ARGB32_Premultiplied)
            else ref_src.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
        )
        mask = QtGui.QImage(w, h, QtGui.QImage.Format_Grayscale8)
        cnt = NATIVE_DSP.lib.mr_magic_wand_mask(
            ctypes.c_void_p(int(ref_argb.bits())),
            ctypes.c_void_p(int(mask.bits())),
            w, h,
            ref_argb.bytesPerLine(),
            mask.bytesPerLine(),
            int(sx), int(sy),
            int(self.wand_tolerance),
            1,
        )
        if cnt <= 0:
            self.clear_selection()
            return False
        new_path = self._mask8_to_qpath(mask)
        if new_path.isEmpty():
            self.clear_selection()
            return False
        if add_to_existing and self.has_selection():
            new_path = self.selection_path.united(new_path)
        self.set_selection_path(new_path)
        return True

    def modify_selection_radius(self, delta_px):
        if (
            self.document is None
            or not self.has_selection()
            or delta_px == 0
            or NATIVE_DSP.lib is None
            or not hasattr(NATIVE_DSP.lib, "mr_morphology_mask8")
        ):
            return False
        w, h = self.document.width, self.document.height
        src_m = QtGui.QImage(w, h, QtGui.QImage.Format_Grayscale8)
        src_m.fill(0)
        p = QtGui.QPainter(src_m)
        p.setRenderHint(QtGui.QPainter.Antialiasing, False)
        p.fillPath(self.selection_path, QtGui.QColor(255, 255, 255))
        p.end()

        dst_m = QtGui.QImage(w, h, QtGui.QImage.Format_Grayscale8)
        NATIVE_DSP.lib.mr_morphology_mask8(
            ctypes.c_void_p(int(src_m.bits())),
            ctypes.c_void_p(int(dst_m.bits())),
            w, h,
            src_m.bytesPerLine(),
            int(delta_px),
        )
        new_path = self._mask8_to_qpath(dst_m)
        if new_path.isEmpty():
            self.clear_selection()
            return False
        self.set_selection_path(new_path)
        return True

    def delete_selection_pixels(self):
        if self.document is None or not self.has_selection():
            return False
        lyr = self.document.active_layer()
        if lyr is None or lyr.locked or not lyr.visible:
            return False
        self.document.push_undo(lyr)
        p = QtGui.QPainter(lyr.image)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setCompositionMode(QtGui.QPainter.CompositionMode_Clear)
        p.fillPath(self.selection_path, QtCore.Qt.transparent)
        p.end()
        dirty = self.selection_path.boundingRect().toAlignedRect().adjusted(-4, -4, 4, 4)
        self.document.recomposite_rect(dirty)
        self.strokeFinished.emit()
        return True

    def _apply_selection_clip_restore(self, target_img, pre_img, dirty_rect):
        if not self.has_selection() or pre_img is None or dirty_rect.isEmpty():
            return
        r = dirty_rect.intersected(QtCore.QRect(0, 0, target_img.width(), target_img.height()))
        if r.isEmpty():
            return
        outside = QtGui.QPainterPath()
        outside.addRect(QtCore.QRectF(r))
        outside = outside.subtracted(self.selection_path)
        if outside.isEmpty():
            return
        p = QtGui.QPainter(target_img)
        p.setClipPath(outside)
        p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
        p.drawImage(r, pre_img, r)
        p.end()

    def set_tool(self, tool_id, lasso_fill=False, select_lasso=False, wand_layer=False):
        if self.current_tool == "transform" and tool_id != "transform":
            self.commit_transform()
        self.current_tool = tool_id
        self.lasso_fill_mode = bool(lasso_fill)
        self.select_lasso_mode = bool(select_lasso)
        self.wand_layer_only = bool(wand_layer)
        if tool_id == "transform":
            self.begin_transform()
        self.update()

    # ---------------- Invertible Coordinate Mapping (Zoom + Pan + Mirror + Free Rotation) ----------------

    def _doc_to_widget_transform(self):
        t = QtGui.QTransform()
        if self.document is None:
            return t
        cx_w = self.width() * 0.5 + self.pan_offset.x()
        cy_w = self.height() * 0.5 + self.pan_offset.y()
        t.translate(cx_w, cy_w)
        if abs(self.view_angle_deg) > 1e-3:
            t.rotate(self.view_angle_deg)
        sx = -self.zoom if self.mirror_view else self.zoom
        t.scale(sx, self.zoom)
        t.translate(-self.document.width * 0.5, -self.document.height * 0.5)
        return t

    def widget_to_doc(self, wpt):
        if self.document is None:
            return QtCore.QPointF(0, 0)
        inv, ok = self._doc_to_widget_transform().inverted()
        return inv.map(QtCore.QPointF(wpt)) if ok else QtCore.QPointF(0, 0)

    def doc_to_widget(self, dpt):
        if self.document is None:
            return QtCore.QPointF(0, 0)
        return self._doc_to_widget_transform().map(QtCore.QPointF(dpt))

    def _symmetry_segment_pairs(self, p0, p1):
        if self.document is None or self.symmetry_mode == "none":
            return [(p0, p1)]
        w, h = float(self.document.width), float(self.document.height)
        if self.symmetry_mode == "vertical":
            return [
                (p0, p1),
                (QtCore.QPointF(w - p0.x(), p0.y()), QtCore.QPointF(w - p1.x(), p1.y())),
            ]
        if self.symmetry_mode == "radial6":
            cx, cy = w * 0.5, h * 0.5
            pairs = []
            for k in range(6):
                ang = math.radians(k * 60.0)
                ca, sa = math.cos(ang), math.sin(ang)
                x0, y0 = p0.x() - cx, p0.y() - cy
                x1, y1 = p1.x() - cx, p1.y() - cy
                rp0 = QtCore.QPointF(cx + x0 * ca - y0 * sa, cy + x0 * sa + y0 * ca)
                rp1 = QtCore.QPointF(cx + x1 * ca - y1 * sa, cy + x1 * sa + y1 * ca)
                pairs.append((rp0, rp1))
            return pairs
        return [(p0, p1)]

    # ---------------- Paint Event ----------------

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, self.zoom < 1.25 or abs(self.view_angle_deg) > 0.05)

        p.fillRect(self.rect(), QtGui.QColor("#14171E"))
        if self.document is None:
            p.end()
            return

        tx = self._doc_to_widget_transform()
        doc_rect = QtCore.QRectF(0.0, 0.0, float(self.document.width), float(self.document.height))

        p.save()
        p.setTransform(tx, combine=True)

        sh_off = 5.0 / max(0.15, self.zoom)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 95))
        p.drawRect(doc_rect.translated(sh_off, sh_off))

        p.fillRect(doc_rect, QtGui.QColor("#E4E8F0"))
        p.drawImage(0, 0, self.document.composite_image)

        pen_w = 1.0 / max(0.15, self.zoom)
        p.setPen(QtGui.QPen(QtGui.QColor("#2A313F"), pen_w))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(doc_rect)

        # Symmetry Ruler Live Cyan Guide Axes
        if self.symmetry_mode == "vertical":
            cx = self.document.width * 0.5
            sym_pen = QtGui.QPen(QtGui.QColor(58, 232, 226, 200), 1.6 / max(0.15, self.zoom), QtCore.Qt.DashLine)
            p.setPen(sym_pen)
            p.drawLine(QtCore.QPointF(cx, 0.0), QtCore.QPointF(cx, float(self.document.height)))
        elif self.symmetry_mode == "radial6":
            cx, cy = self.document.width * 0.5, self.document.height * 0.5
            rad = math.hypot(cx, cy)
            sym_pen = QtGui.QPen(QtGui.QColor(58, 232, 226, 175), 1.4 / max(0.15, self.zoom), QtCore.Qt.DashLine)
            p.setPen(sym_pen)
            for k in range(3):
                ang = math.radians(k * 60.0)
                dx, dy = math.cos(ang) * rad, math.sin(ang) * rad
                p.drawLine(QtCore.QPointF(cx - dx, cy - dy), QtCore.QPointF(cx + dx, cy + dy))
            p.setBrush(QtGui.QColor("#3AE8E2"))
            p.drawEllipse(QtCore.QPointF(cx, cy), 4.5 / max(0.15, self.zoom), 4.5 / max(0.15, self.zoom))

        # Perspective Ruler Live Golden Guide Fan & Draggable Vanishing Points (1-Pt / 2-Pt)
        if self.persp_mode in ("1pt", "2pt"):
            w_doc, h_doc = float(self.document.width), float(self.document.height)
            ray_len = math.hypot(w_doc, h_doc) * 1.6
            inv_z = 1.0 / max(0.15, self.zoom)
            p.save()
            p.setClipRect(doc_rect)
            # Horizon line
            hz_y = self.persp_vp1.y()
            p.setPen(QtGui.QPen(QtGui.QColor(255, 198, 72, 200), 1.4 * inv_z, QtCore.Qt.SolidLine))
            p.drawLine(QtCore.QPointF(0.0, hz_y), QtCore.QPointF(w_doc, hz_y))
            # Radiating guide fans from VP1 (and VP2 in 2pt)
            vps = [(self.persp_vp1, QtGui.QColor(255, 190, 68, 115))]
            if self.persp_mode == "2pt":
                vps.append((self.persp_vp2, QtGui.QColor(115, 210, 255, 115)))
            for vp, col in vps:
                p.setPen(QtGui.QPen(col, 1.0 * inv_z, QtCore.Qt.DashLine))
                for k in range(16):
                    ang = math.radians(k * 22.5)
                    p.drawLine(vp, QtCore.QPointF(vp.x() + math.cos(ang) * ray_len, vp.y() + math.sin(ang) * ray_len))
            p.restore()

            # Draw draggable Vanishing Point diamond handles (visible even if dragged outside canvas!)
            vp_list = [(self.persp_vp1, QtGui.QColor("#FFC247"))]
            if self.persp_mode == "2pt":
                vp_list.append((self.persp_vp2, QtGui.QColor("#5ECBFF")))
            hr = 7.0 * inv_z
            for vp, col in vp_list:
                p.setPen(QtGui.QPen(QtGui.QColor("#0F131A"), 1.6 * inv_z))
                p.setBrush(col)
                dia = QtGui.QPolygonF([
                    QtCore.QPointF(vp.x(), vp.y() - hr),
                    QtCore.QPointF(vp.x() + hr, vp.y()),
                    QtCore.QPointF(vp.x(), vp.y() + hr),
                    QtCore.QPointF(vp.x() - hr, vp.y()),
                ])
                p.drawPolygon(dia)

        # Shift Straight-Line Live Preview
        if self._shift_line_active:
            inv_z = 1.0 / max(0.15, self.zoom)
            p.setPen(QtGui.QPen(QtGui.QColor("#4DC4FF"), 1.8 * inv_z, QtCore.Qt.DashLine))
            p.drawLine(self._shift_line_p0, self._shift_line_p1)

        # Active Selection Marching Ants Outline (animated!)
        if self.has_selection():
            p.setBrush(QtCore.Qt.NoBrush)
            w_ant = 1.5 / max(0.15, self.zoom)
            p.setPen(QtGui.QPen(QtGui.QColor("#0B0E14"), w_ant))
            p.drawPath(self.selection_path)
            ant_pen = QtGui.QPen(QtGui.QColor("#FFFFFF"), w_ant, QtCore.Qt.CustomDashLine)
            ant_pen.setDashPattern([4.5, 4.5])
            ant_pen.setDashOffset(self._ants_offset)
            p.setPen(ant_pen)
            p.drawPath(self.selection_path)

        # In-progress Selection Drag Preview (Rect or Lasso)
        if self._sel_dragging:
            w_ant = 1.5 / max(0.15, self.zoom)
            p.setBrush(QtGui.QColor(53, 173, 255, 38))
            p.setPen(QtGui.QPen(QtGui.QColor("#4DC4FF"), w_ant, QtCore.Qt.DashLine))
            if not self.select_lasso_mode and not self._sel_cur_rect.isEmpty():
                p.drawRect(self._sel_cur_rect.normalized())
            elif self.select_lasso_mode and len(self._sel_lasso_pts) >= 2:
                p.drawPolygon(QtGui.QPolygonF(self._sel_lasso_pts))

        p.restore()

        if self._lasso_points and len(self._lasso_points) >= 2:
            poly = QtGui.QPolygonF([self.doc_to_widget(pt) for pt in self._lasso_points])
            fill_c = QtGui.QColor(self.fg_color)
            fill_c.setAlpha(65)
            p.setBrush(fill_c)
            p.setPen(QtGui.QPen(QtGui.QColor("#35ADFF"), 1.6, QtCore.Qt.DashLine))
            p.drawPolygon(poly)

        if self._tx_active and not self._tx_rect.isEmpty():
            quad_doc, top_mid_doc, rot_pt_doc = self._tx_rotated_points()
            c_pts = [self.doc_to_widget(pt) for pt in quad_doc]
            w_top_mid = self.doc_to_widget(top_mid_doc)
            w_rot_pt = self.doc_to_widget(rot_pt_doc)

            p.setPen(QtGui.QPen(QtGui.QColor("#35ADFF"), 1.6, QtCore.Qt.DashLine))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPolygon(QtGui.QPolygonF(c_pts))

            # Rotation stem & glowing cyan 360° rotation handle
            p.setPen(QtGui.QPen(QtGui.QColor("#3CE8FF"), 1.8))
            p.drawLine(w_top_mid, w_rot_pt)
            p.setPen(QtGui.QPen(QtGui.QColor("#0F131A"), 1.4))
            p.setBrush(QtGui.QColor("#3CE8FF"))
            p.drawEllipse(w_rot_pt, 6.0, 6.0)

            p.setPen(QtGui.QPen(QtGui.QColor("#0F131A"), 1.2))
            p.setBrush(QtGui.QColor("#F2F7FF"))
            for cpt in c_pts:
                p.drawRect(QtCore.QRectF(cpt.x() - 4.5, cpt.y() - 4.5, 9.0, 9.0))

            if abs(self._tx_angle_deg) > 0.1:
                ang_txt = f"{self._tx_angle_deg:+.1f}°"
                af = QtGui.QFont("Segoe UI", 8)
                af.setBold(True)
                p.setFont(af)
                tw_a = QtGui.QFontMetrics(af).horizontalAdvance(ang_txt) + 12
                ar = QtCore.QRectF(w_rot_pt.x() + 10.0, w_rot_pt.y() - 10.0, tw_a, 19.0)
                p.setPen(QtGui.QPen(QtGui.QColor("#3CE8FF"), 1.0))
                p.setBrush(QtGui.QColor(15, 22, 34, 225))
                p.drawRoundedRect(ar, 4.0, 4.0)
                p.setPen(QtGui.QColor("#EAF6FF"))
                p.drawText(ar, QtCore.Qt.AlignCenter, ang_txt)

        if (
            self._cursor_widget_pos is not None
            and not self._panning
            and not self._rotating_view
            and self.current_tool in ("pencil", "gpen", "eraser", "cel", "tone", "airbrush", "blender", "liquify")
        ):
            r_px = max(2.0, (self.brush_size * self.zoom) / 2.0)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(15, 18, 24, 175), 2.0))
            p.drawEllipse(self._cursor_widget_pos, r_px, r_px)
            p.setPen(QtGui.QPen(QtGui.QColor(235, 242, 255, 210), 1.0))
            p.drawEllipse(self._cursor_widget_pos, r_px, r_px)

        p.end()

    # ---------------- Tablet & Mouse Input Pipeline ----------------

    def tabletEvent(self, event):
        if self.document is None:
            return
        etype = event.type()
        wpos = event.posF()
        self._cursor_widget_pos = wpos
        dpos = self.widget_to_doc(wpos)
        press = max(0.05, min(1.0, event.pressure()))

        if etype == QtCore.QEvent.TabletPress:
            self._using_tablet = True
            self._handle_pointer_press(dpos, press, event.modifiers())
            event.accept()
        elif etype == QtCore.QEvent.TabletMove:
            if self._drawing and self._using_tablet:
                self._handle_pointer_move(dpos, press)
                event.accept()
            else:
                self.update()
        elif etype == QtCore.QEvent.TabletRelease:
            if self._using_tablet:
                self._handle_pointer_release(dpos, press)
                self._using_tablet = False
                event.accept()

    def mousePressEvent(self, event):
        if self.document is None:
            return
        if self._using_tablet:
            return
        wpos = event.localPos()
        self._cursor_widget_pos = wpos

        if event.button() == QtCore.Qt.LeftButton and self._r_key_down:
            self._rotating_view = True
            cx_w = self.width() * 0.5 + self.pan_offset.x()
            cy_w = self.height() * 0.5 + self.pan_offset.y()
            self._rot_start_angle = self.view_angle_deg
            self._rot_mouse_start_ang = math.degrees(math.atan2(wpos.y() - cy_w, wpos.x() - cx_w))
            self.setCursor(QtCore.Qt.ClosedHandCursor)
            return

        if event.button() == QtCore.Qt.MiddleButton or (
            event.button() == QtCore.Qt.LeftButton and self._space_down
        ):
            self._panning = True
            self._pan_start_mouse = wpos
            self._pan_start_offset = QtCore.QPointF(self.pan_offset)
            self.setCursor(QtCore.Qt.ClosedHandCursor)
            return

        if event.button() == QtCore.Qt.RightButton:
            # Right-click quick eyedropper
            self._sample_color_at(self.widget_to_doc(wpos))
            return

        if event.button() == QtCore.Qt.LeftButton:
            # Hit-test draggable Perspective Vanishing Point handles first
            if self.persp_mode in ("1pt", "2pt"):
                vp1_w = self.doc_to_widget(self.persp_vp1)
                if math.hypot(wpos.x() - vp1_w.x(), wpos.y() - vp1_w.y()) <= 15.0:
                    self._dragging_vp = 1
                    self.setCursor(QtCore.Qt.ClosedHandCursor)
                    return
                if self.persp_mode == "2pt":
                    vp2_w = self.doc_to_widget(self.persp_vp2)
                    if math.hypot(wpos.x() - vp2_w.x(), wpos.y() - vp2_w.y()) <= 15.0:
                        self._dragging_vp = 2
                        self.setCursor(QtCore.Qt.ClosedHandCursor)
                        return
            dpos = self.widget_to_doc(wpos)
            init_press = 0.28 if self.current_tool == "gpen" else 0.88
            self._handle_pointer_press(dpos, init_press, event.modifiers())

    def mouseMoveEvent(self, event):
        wpos = event.localPos()
        self._cursor_widget_pos = wpos
        if self._using_tablet:
            return

        if self._dragging_vp:
            dpos = self.widget_to_doc(wpos)
            if self._dragging_vp == 1:
                self.persp_vp1 = dpos
                if self.persp_mode == "2pt":
                    self.persp_vp2 = QtCore.QPointF(self.persp_vp2.x(), dpos.y())
            else:
                self.persp_vp2 = dpos
                self.persp_vp1 = QtCore.QPointF(self.persp_vp1.x(), dpos.y())
            self.update()
            return

        if self._rotating_view:
            cx_w = self.width() * 0.5 + self.pan_offset.x()
            cy_w = self.height() * 0.5 + self.pan_offset.y()
            cur_ang = math.degrees(math.atan2(wpos.y() - cy_w, wpos.x() - cx_w))
            self.set_rotation(self._rot_start_angle + (cur_ang - self._rot_mouse_start_ang))
            return

        if self._panning:
            delta = wpos - self._pan_start_mouse
            self.pan_offset = self._pan_start_offset + delta
            self.update()
            return

        if event.buttons() & QtCore.Qt.LeftButton:
            dpos = self.widget_to_doc(wpos)
            # Smooth natural mouse pressure ramp for crisp G-Pen lineart entry
            step_d = math.hypot(dpos.x() - self._raw_target_pos.x(), dpos.y() - self._raw_target_pos.y())
            self._stroke_dist += step_d
            if self.current_tool == "gpen":
                ramp = min(1.0, 0.30 + self._stroke_dist / max(12.0, self.brush_size * 1.8))
                vel_taper = max(0.55, 1.0 - min(0.42, step_d / 95.0))
                sim_press = ramp * vel_taper
            else:
                sim_press = 0.90
            self._handle_pointer_move(dpos, sim_press)
        else:
            self.update()

    def mouseReleaseEvent(self, event):
        if self._dragging_vp:
            self._dragging_vp = 0
            self.setCursor(QtCore.Qt.ArrowCursor)
            self.update()
            return
        if self._rotating_view:
            self._rotating_view = False
            self.setCursor(QtCore.Qt.OpenHandCursor if self._r_key_down else QtCore.Qt.ArrowCursor)
            return
        if self._panning:
            self._panning = False
            self.setCursor(QtCore.Qt.OpenHandCursor if self._space_down else QtCore.Qt.ArrowCursor)
            return
        if self._using_tablet:
            return
        if event.button() == QtCore.Qt.LeftButton:
            dpos = self.widget_to_doc(event.localPos())
            end_press = 0.16 if self.current_tool == "gpen" else 0.85
            self._handle_pointer_release(dpos, end_press)

    def leaveEvent(self, event):
        self._cursor_widget_pos = None
        self.update()

    def wheelEvent(self, event):
        if self.document is None:
            return
        wpos = QtCore.QPointF(event.pos())
        before_doc = self.widget_to_doc(wpos)
        factor = 1.14 if event.angleDelta().y() > 0 else (1.0 / 1.14)
        self.zoom = max(0.08, min(8.0, self.zoom * factor))
        after_widget = self.doc_to_widget(before_doc)
        self.pan_offset += (wpos - after_widget)
        self.zoomChanged.emit(self.zoom)
        self.update()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Space and not event.isAutoRepeat():
            self._space_down = True
            self.setCursor(QtCore.Qt.OpenHandCursor)
            return
        if event.key() == QtCore.Qt.Key_R and not event.isAutoRepeat() and not (event.modifiers() & QtCore.Qt.ControlModifier):
            self._r_key_down = True
            self.setCursor(QtCore.Qt.OpenHandCursor)
            return
        if event.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace) and self.has_selection() and not self._tx_active:
            self.delete_selection_pixels()
            return
        if self._tx_active:
            if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                self.commit_transform()
                return
            if event.key() == QtCore.Qt.Key_Escape:
                self.cancel_transform()
                return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == QtCore.Qt.Key_Space and not event.isAutoRepeat():
            self._space_down = False
            if not self._panning:
                self.setCursor(QtCore.Qt.ArrowCursor)
            return
        if event.key() == QtCore.Qt.Key_R and not event.isAutoRepeat():
            self._r_key_down = False
            if not self._rotating_view:
                self.setCursor(QtCore.Qt.ArrowCursor)
            return
        super().keyReleaseEvent(event)

    # ---------------- Pointer Dispatch: Brushes, Stabilizer, Fill, Picker, Transform ----------------

    def _sample_color_at(self, dpt):
        if self.document is None:
            return
        ix, iy = int(dpt.x()), int(dpt.y())
        if 0 <= ix < self.document.width and 0 <= iy < self.document.height:
            c = QtGui.QColor.fromRgba(self.document.composite_image.pixel(ix, iy))
            c.setAlpha(255)
            self.fg_color = c
            self.colorSampled.emit(c)

    def _handle_pointer_press(self, dpos, pressure, modifiers):
        if modifiers & QtCore.Qt.AltModifier or self.current_tool == "picker":
            self._sample_color_at(dpos)
            return

        if self.current_tool == "bubble":
            cx = max(40.0, min(float(self.document.width - 40), dpos.x()))
            cy = max(40.0, min(float(self.document.height - 40), dpos.y()))
            self.speechBubbleRequested.emit(QtCore.QPointF(cx, cy))
            return

        lyr = self.document.active_layer()
        if lyr is None or lyr.locked or not lyr.visible:
            return

        if self.current_tool == "select":
            self._sel_dragging = True
            self._sel_start_pt = QtCore.QPointF(dpos)
            self._sel_cur_rect = QtCore.QRectF(dpos, dpos)
            self._sel_lasso_pts = [QtCore.QPointF(dpos)]
            self.update()
            return

        if self.current_tool == "wand":
            self.magic_wand_select_at(
                int(dpos.x()),
                int(dpos.y()),
                add_to_existing=bool(modifiers & QtCore.Qt.ShiftModifier),
            )
            return

        if self.current_tool == "transform":
            self._press_transform(dpos)
            return

        if self.current_tool == "liquify":
            if lyr.is_paper:
                return
            self.document.push_undo(lyr)
            self._drawing = True
            self._stroke_layer = lyr
            self._sel_pre_stroke_img = lyr.image.copy() if self.has_selection() else None
            self._liq_alpha_snap = lyr.image.copy() if lyr.alpha_locked else None
            self._prev_pt = QtCore.QPointF(dpos)
            self._raw_target_pos = QtCore.QPointF(dpos)
            return

        if self.current_tool == "fill":
            if self.lasso_fill_mode:
                self._lasso_points = [dpos]
                self._drawing = True
                self.update()
            else:
                self.document.push_undo(lyr)
                pre_img = lyr.image.copy() if self.has_selection() else None
                dirty = smart_flood_fill(
                    self.document.composite_image,
                    lyr.image,
                    int(dpos.x()),
                    int(dpos.y()),
                    self.fg_color,
                )
                if not dirty.isEmpty():
                    if pre_img is not None:
                        self._apply_selection_clip_restore(lyr.image, pre_img, dirty)
                    self.document.recomposite_rect(dirty)
                    self.strokeFinished.emit()
            return

        # Shift Straight-Line Assist (hold Shift + drag with any brush to snap a crisp straight line)
        if (modifiers & QtCore.Qt.ShiftModifier) and self.current_tool in (
            "pencil", "gpen", "eraser", "cel", "tone", "airbrush", "blender"
        ):
            self._shift_line_active = True
            self._shift_line_p0 = QtCore.QPointF(dpos)
            self._shift_line_p1 = QtCore.QPointF(dpos)
            self._stroke_layer = lyr
            self.update()
            return

        # Brush stroke start
        self.document.push_undo(lyr)
        self._drawing = True
        self._stroke_layer = lyr
        self._sel_pre_stroke_img = lyr.image.copy() if self.has_selection() else None
        self._stroke_dist = 0.0
        self._stroke_start_pt = QtCore.QPointF(dpos)
        self._persp_locked_dir = None
        self._stab_pos = QtCore.QPointF(dpos)
        self._raw_target_pos = QtCore.QPointF(dpos)
        self._prev_pt = QtCore.QPointF(dpos)
        self._prev_mid = QtCore.QPointF(dpos)
        self._prev_press = pressure
        self._smudge_state = {"color": None} if self.current_tool == "blender" else None

        if self.current_tool in ("cel", "tone"):
            self._cel_buffer = QtGui.QImage(
                self.document.width, self.document.height, QtGui.QImage.Format_ARGB32_Premultiplied
            )
            self._cel_buffer.fill(QtCore.Qt.transparent)
            stamp_op = self.brush_opacity if self.current_tool == "tone" else 1.0
            comp_op = 1.0 if self.current_tool == "tone" else self.brush_opacity
            dirty = QtCore.QRect()
            for sp0, sp1 in self._symmetry_segment_pairs(dpos, dpos):
                d = self.brush_engine.stamp_segment(
                    self.current_tool, self._cel_buffer, sp0, sp1, pressure, pressure,
                    self.brush_size, stamp_op, self.fg_color, alpha_locked=False,
                )
                dirty = d if dirty.isEmpty() else dirty.united(d)
            if self.has_selection() and not dirty.isEmpty():
                blank = QtGui.QImage(self.document.width, self.document.height, QtGui.QImage.Format_ARGB32_Premultiplied)
                blank.fill(QtCore.Qt.transparent)
                self._apply_selection_clip_restore(self._cel_buffer, blank, dirty)
            mode = QtGui.QPainter.CompositionMode_SourceAtop if lyr.alpha_locked else QtGui.QPainter.CompositionMode_SourceOver
            self.document.recomposite_rect(dirty, lyr, self._cel_buffer, comp_op, mode)
        else:
            self._cel_buffer = None
            dirty = QtCore.QRect()
            for sp0, sp1 in self._symmetry_segment_pairs(dpos, dpos):
                d = self.brush_engine.stamp_segment(
                    self.current_tool, lyr.image, sp0, sp1, pressure, pressure,
                    self.brush_size, self.brush_opacity, self.fg_color,
                    alpha_locked=lyr.alpha_locked, smudge_state=self._smudge_state,
                )
                dirty = d if dirty.isEmpty() else dirty.united(d)
            if self._sel_pre_stroke_img is not None and not dirty.isEmpty():
                self._apply_selection_clip_restore(lyr.image, self._sel_pre_stroke_img, dirty)
            self.document.recomposite_rect(dirty)

    def _stabilizer_alpha(self):
        if self.stabilizer_level == 3:
            return 0.17  # Strong stabilizer
        if self.stabilizer_level == 2:
            return 0.38  # Smooth weighted
        return 1.0       # Off (instant)

    def _stamp_quadratic_bezier(self, m0, ctrl, m1, p0_press, p1_press):
        lyr = self._stroke_layer
        chord = math.hypot(ctrl.x() - m0.x(), ctrl.y() - m0.y()) + math.hypot(m1.x() - ctrl.x(), m1.y() - ctrl.y())
        segs = max(1, min(12, int(math.ceil(chord / 5.0))))
        dirty_total = QtCore.QRect()
        last_p = m0
        last_pr = p0_press

        is_buf_tool = (self.current_tool in ("cel", "tone") and self._cel_buffer is not None)
        target = self._cel_buffer if is_buf_tool else lyr.image
        alpha_lck = False if is_buf_tool else lyr.alpha_locked

        for s in range(1, segs + 1):
            t = s / segs
            it = 1.0 - t
            bx = it * it * m0.x() + 2 * it * t * ctrl.x() + t * t * m1.x()
            by = it * it * m0.y() + 2 * it * t * ctrl.y() + t * t * m1.y()
            cur_p = QtCore.QPointF(bx, by)
            cur_pr = p0_press + (p1_press - p0_press) * t
            for sp0, sp1 in self._symmetry_segment_pairs(last_p, cur_p):
                d = self.brush_engine.stamp_segment(
                    self.current_tool, target, sp0, sp1, last_pr, cur_pr,
                    self.brush_size, self.brush_opacity, self.fg_color,
                    alpha_locked=alpha_lck, smudge_state=self._smudge_state,
                )
                dirty_total = d if dirty_total.isEmpty() else dirty_total.united(d)
            last_p = cur_p
            last_pr = cur_pr

        if not dirty_total.isEmpty():
            if is_buf_tool:
                if self.has_selection():
                    p_cl = QtGui.QPainter(self._cel_buffer)
                    out_p = QtGui.QPainterPath()
                    out_p.addRect(QtCore.QRectF(dirty_total))
                    out_p = out_p.subtracted(self.selection_path)
                    p_cl.setCompositionMode(QtGui.QPainter.CompositionMode_Clear)
                    p_cl.fillPath(out_p, QtCore.Qt.transparent)
                    p_cl.end()
                comp_op = 1.0 if self.current_tool == "tone" else self.brush_opacity
                mode = QtGui.QPainter.CompositionMode_SourceAtop if lyr.alpha_locked else QtGui.QPainter.CompositionMode_SourceOver
                self.document.recomposite_rect(dirty_total, lyr, self._cel_buffer, comp_op, mode)
            else:
                if self._sel_pre_stroke_img is not None:
                    self._apply_selection_clip_restore(lyr.image, self._sel_pre_stroke_img, dirty_total)
                self.document.recomposite_rect(dirty_total)

    def _handle_pointer_move(self, dpos, pressure):
        if self._shift_line_active:
            self._shift_line_p1 = QtCore.QPointF(dpos)
            self.update()
            return

        if self._sel_dragging:
            if not self.select_lasso_mode:
                self._sel_cur_rect = QtCore.QRectF(self._sel_start_pt, dpos)
            else:
                if not self._sel_lasso_pts or math.hypot(
                    dpos.x() - self._sel_lasso_pts[-1].x(), dpos.y() - self._sel_lasso_pts[-1].y()
                ) >= 2.5:
                    self._sel_lasso_pts.append(QtCore.QPointF(dpos))
            self.update()
            return

        if self.current_tool == "transform" and self._tx_drag_mode is not None:
            self._move_transform(dpos)
            return

        if not self._drawing:
            return

        if self.current_tool == "liquify":
            self._raw_target_pos = QtCore.QPointF(dpos)
            if self._stroke_layer is not None:
                self._apply_liquify_segment(self._stroke_layer, self._prev_pt, dpos)
            self._prev_pt = QtCore.QPointF(dpos)
            return

        if self.current_tool == "fill" and self.lasso_fill_mode:
            if not self._lasso_points or math.hypot(
                dpos.x() - self._lasso_points[-1].x(), dpos.y() - self._lasso_points[-1].y()
            ) >= 2.5:
                self._lasso_points.append(dpos)
                self.update()
            return

        if self.persp_mode in ("1pt", "2pt"):
            dpos = self._snap_to_perspective(dpos)
        self._raw_target_pos = QtCore.QPointF(dpos)
        alpha = 1.0 if self.persp_mode in ("1pt", "2pt") else self._stabilizer_alpha()
        new_pos = QtCore.QPointF(
            self._stab_pos.x() + (dpos.x() - self._stab_pos.x()) * alpha,
            self._stab_pos.y() + (dpos.y() - self._stab_pos.y()) * alpha,
        )
        self._stab_pos = new_pos
        new_mid = QtCore.QPointF(
            (self._prev_pt.x() + new_pos.x()) * 0.5,
            (self._prev_pt.y() + new_pos.y()) * 0.5,
        )
        self._stamp_quadratic_bezier(self._prev_mid, self._prev_pt, new_mid, self._prev_press, pressure)
        self._prev_pt = new_pos
        self._prev_mid = new_mid
        self._prev_press = pressure

    def _handle_pointer_release(self, dpos, end_pressure):
        if self._shift_line_active:
            self._shift_line_active = False
            lyr = self._stroke_layer
            p0 = QtCore.QPointF(self._shift_line_p0)
            p1 = QtCore.QPointF(dpos)
            self._stroke_layer = None
            if lyr is not None and math.hypot(p1.x() - p0.x(), p1.y() - p0.y()) >= 1.5:
                self.document.push_undo(lyr)
                pre_img = lyr.image.copy() if self.has_selection() else None
                smudge = {"color": None} if self.current_tool == "blender" else None
                dirty = QtCore.QRect()
                steps = max(2, int(math.ceil(math.hypot(p1.x() - p0.x(), p1.y() - p0.y()) / 8.0)))
                last = p0
                for k in range(1, steps + 1):
                    t = k / steps
                    cur = QtCore.QPointF(p0.x() + (p1.x() - p0.x()) * t, p0.y() + (p1.y() - p0.y()) * t)
                    for sp0, sp1 in self._symmetry_segment_pairs(last, cur):
                        d = self.brush_engine.stamp_segment(
                            self.current_tool, lyr.image, sp0, sp1, 0.85, 0.85,
                            self.brush_size, self.brush_opacity, self.fg_color,
                            alpha_locked=lyr.alpha_locked, smudge_state=smudge,
                        )
                        dirty = d if dirty.isEmpty() else dirty.united(d)
                    last = cur
                if pre_img is not None and not dirty.isEmpty():
                    self._apply_selection_clip_restore(lyr.image, pre_img, dirty)
                if not dirty.isEmpty():
                    self.document.recomposite_rect(dirty)
                    self.strokeFinished.emit()
            self.update()
            return

        if self._sel_dragging:
            self._sel_dragging = False
            path = QtGui.QPainterPath()
            if not self.select_lasso_mode:
                r = self._sel_cur_rect.normalized()
                if r.width() >= 4.0 and r.height() >= 4.0:
                    path.addRect(r)
            else:
                if len(self._sel_lasso_pts) >= 3:
                    path.moveTo(self._sel_lasso_pts[0])
                    for pt in self._sel_lasso_pts[1:]:
                        path.lineTo(pt)
                    path.closeSubpath()
            self._sel_cur_rect = QtCore.QRectF()
            self._sel_lasso_pts.clear()
            if not path.isEmpty():
                self.set_selection_path(path)
            else:
                self.clear_selection()
            return

        if self.current_tool == "transform":
            self._tx_drag_mode = None
            return

        if not self._drawing:
            return

        if self.current_tool == "liquify":
            if self._stroke_layer is not None:
                self._apply_liquify_segment(self._stroke_layer, self._prev_pt, dpos)
            self._drawing = False
            self._stroke_layer = None
            self._sel_pre_stroke_img = None
            self._liq_alpha_snap = None
            self.strokeFinished.emit()
            return

        if self.current_tool == "fill" and self.lasso_fill_mode:
            self._drawing = False
            lyr = self.document.active_layer()
            if lyr is not None and len(self._lasso_points) >= 3:
                self.document.push_undo(lyr)
                path = QtGui.QPainterPath()
                path.moveTo(self._lasso_points[0])
                for pt in self._lasso_points[1:]:
                    path.lineTo(pt)
                path.closeSubpath()
                p = QtGui.QPainter(lyr.image)
                p.setRenderHint(QtGui.QPainter.Antialiasing, True)
                if self.has_selection():
                    p.setClipPath(self.selection_path)
                if lyr.alpha_locked:
                    p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceAtop)
                p.setOpacity(self.brush_opacity)
                p.fillPath(path, self.fg_color)
                p.end()
                dirty = path.boundingRect().toAlignedRect().adjusted(-4, -4, 4, 4)
                self.document.recomposite_rect(dirty)
                self.strokeFinished.emit()
            self._lasso_points.clear()
            self.update()
            return

        # Smoothly catch up stabilizer tail to final cursor release point
        if self.persp_mode in ("1pt", "2pt"):
            dpos = self._snap_to_perspective(dpos)
        self._stamp_quadratic_bezier(self._prev_mid, self._prev_pt, dpos, self._prev_press, end_pressure)

        # Commit Cel-Shade / Halftone stroke buffer cleanly onto active layer
        lyr = self._stroke_layer
        if self.current_tool in ("cel", "tone") and self._cel_buffer is not None and lyr is not None:
            p = QtGui.QPainter(lyr.image)
            if self.has_selection():
                p.setClipPath(self.selection_path)
            p.setCompositionMode(
                QtGui.QPainter.CompositionMode_SourceAtop if lyr.alpha_locked else QtGui.QPainter.CompositionMode_SourceOver
            )
            p.setOpacity(1.0 if self.current_tool == "tone" else self.brush_opacity)
            p.drawImage(0, 0, self._cel_buffer)
            p.end()
            self._cel_buffer = None
            self.document.recomposite_all()

        self._drawing = False
        self._stroke_layer = None
        self._smudge_state = None
        self._sel_pre_stroke_img = None
        self.strokeFinished.emit()

    # ---------------- Interactive Layer Transform ----------------

    def _compute_nonempty_bounds(self, img):
        # Quick downsampled bounding box check for responsive transform handles
        small = img.scaled(
            max(1, img.width() // 4), max(1, img.height() // 4), QtCore.Qt.IgnoreAspectRatio
        ).convertToFormat(QtGui.QImage.Format_RGBA8888)
        sw, sh = small.width(), small.height()
        bpl = small.bytesPerLine()
        ptr = small.bits()
        ptr.setsize(sh * bpl)
        buf = memoryview(ptr)
        min_x, min_y, max_x, max_y = sw, sh, -1, -1
        for y in range(sh):
            ro = y * bpl
            for x in range(sw):
                if buf[ro + x * 4 + 3] > 4:
                    if x < min_x:
                        min_x = x
                    if x > max_x:
                        max_x = x
                    if y < min_y:
                        min_y = y
                    if y > max_y:
                        max_y = y
        if max_x < min_x:
            return QtCore.QRectF(img.width() * 0.2, img.height() * 0.2, img.width() * 0.6, img.height() * 0.6)
        return QtCore.QRectF(
            max(0, min_x * 4 - 4),
            max(0, min_y * 4 - 4),
            min(img.width(), (max_x - min_x + 2) * 4 + 8),
            min(img.height(), (max_y - min_y + 2) * 4 + 8),
        )

    def begin_transform(self):
        if self.document is None:
            return
        lyr = self.document.active_layer()
        if lyr is None or lyr.locked or lyr.is_paper:
            return
        self._tx_active = True
        self._tx_orig_img = lyr.image.copy()
        if self.has_selection():
            self._tx_sel_path_orig = QtGui.QPainterPath(self.selection_path)
            self._tx_bounds = self.selection_path.boundingRect()
            self._tx_bg_img = lyr.image.copy()
            p_bg = QtGui.QPainter(self._tx_bg_img)
            p_bg.setCompositionMode(QtGui.QPainter.CompositionMode_Clear)
            p_bg.fillPath(self.selection_path, QtCore.Qt.transparent)
            p_bg.end()

            self._tx_float_img = QtGui.QImage(lyr.image.size(), QtGui.QImage.Format_ARGB32_Premultiplied)
            self._tx_float_img.fill(QtCore.Qt.transparent)
            p_fl = QtGui.QPainter(self._tx_float_img)
            p_fl.setClipPath(self.selection_path)
            p_fl.drawImage(0, 0, lyr.image)
            p_fl.end()
        else:
            self._tx_sel_path_orig = None
            self._tx_bg_img = None
            self._tx_float_img = None
            self._tx_bounds = self._compute_nonempty_bounds(lyr.image)
        self._tx_rect = QtCore.QRectF(self._tx_bounds)
        self._tx_angle_deg = 0.0
        self.update()

    def _tx_rotated_points(self):
        r = self._tx_rect
        cx, cy = r.center().x(), r.center().y()
        t = QtGui.QTransform()
        t.translate(cx, cy)
        if abs(self._tx_angle_deg) > 1e-3:
            t.rotate(self._tx_angle_deg)
        t.translate(-cx, -cy)
        quad = [
            t.map(r.topLeft()),
            t.map(r.topRight()),
            t.map(r.bottomRight()),
            t.map(r.bottomLeft()),
        ]
        top_mid = t.map(QtCore.QPointF(cx, r.top()))
        stem = 28.0 / max(0.15, self.zoom)
        rot_pt = t.map(QtCore.QPointF(cx, r.top() - stem))
        return quad, top_mid, rot_pt

    def _press_transform(self, dpos):
        if not self._tx_active:
            self.begin_transform()
        if not self._tx_active:
            return
        tol = 16.0 / max(0.1, self.zoom)
        quad, _top_mid, rot_pt = self._tx_rotated_points()

        if math.hypot(dpos.x() - rot_pt.x(), dpos.y() - rot_pt.y()) <= tol:
            c = self._tx_rect.center()
            self._tx_drag_mode = "rotate"
            self._tx_start_angle = self._tx_angle_deg
            self._tx_drag_start_ang = math.degrees(math.atan2(dpos.y() - c.y(), dpos.x() - c.x()))
            return

        for k, cpt in zip(("tl", "tr", "br", "bl"), quad):
            if math.hypot(dpos.x() - cpt.x(), dpos.y() - cpt.y()) <= tol:
                self._tx_drag_mode = k
                self._tx_drag_start = dpos
                self._tx_rect_start = QtCore.QRectF(self._tx_rect)
                return

        if QtGui.QPolygonF(quad).containsPoint(dpos, QtCore.Qt.OddEvenFill):
            self._tx_drag_mode = "move"
            self._tx_drag_start = dpos
            self._tx_rect_start = QtCore.QRectF(self._tx_rect)
        else:
            c = self._tx_rect.center()
            self._tx_drag_mode = "rotate"
            self._tx_start_angle = self._tx_angle_deg
            self._tx_drag_start_ang = math.degrees(math.atan2(dpos.y() - c.y(), dpos.x() - c.x()))

    def _render_active_transform_preview(self, lyr):
        cx, cy = self._tx_rect.center().x(), self._tx_rect.center().y()
        local_dst = QtCore.QRectF(
            -self._tx_rect.width() * 0.5,
            -self._tx_rect.height() * 0.5,
            self._tx_rect.width(),
            self._tx_rect.height(),
        )
        if self._tx_bg_img is not None and self._tx_float_img is not None:
            lyr.image = self._tx_bg_img.copy()
            p = QtGui.QPainter(lyr.image)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            p.translate(cx, cy)
            if abs(self._tx_angle_deg) > 1e-3:
                p.rotate(self._tx_angle_deg)
            p.drawImage(local_dst, self._tx_float_img, self._tx_bounds)
            p.end()
            if self._tx_sel_path_orig is not None:
                sx = self._tx_rect.width() / max(1.0, self._tx_bounds.width())
                sy = self._tx_rect.height() / max(1.0, self._tx_bounds.height())
                stx = QtGui.QTransform()
                stx.translate(cx, cy)
                if abs(self._tx_angle_deg) > 1e-3:
                    stx.rotate(self._tx_angle_deg)
                stx.scale(sx, sy)
                stx.translate(-self._tx_bounds.center().x(), -self._tx_bounds.center().y())
                self.selection_path = stx.map(self._tx_sel_path_orig)
        else:
            lyr.image.fill(QtCore.Qt.transparent)
            p = QtGui.QPainter(lyr.image)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            p.translate(cx, cy)
            if abs(self._tx_angle_deg) > 1e-3:
                p.rotate(self._tx_angle_deg)
            p.drawImage(local_dst, self._tx_orig_img, self._tx_bounds)
            p.end()
        self.document.recomposite_all()

    def _move_transform(self, dpos):
        if not self._tx_active or self._tx_orig_img is None:
            return
        lyr = self.document.active_layer()
        if lyr is None:
            return

        if self._tx_drag_mode == "rotate":
            c = self._tx_rect.center()
            cur_ang = math.degrees(math.atan2(dpos.y() - c.y(), dpos.x() - c.x()))
            ang = ((self._tx_start_angle + (cur_ang - self._tx_drag_start_ang) + 180.0) % 360.0) - 180.0
            self._tx_angle_deg = 0.0 if abs(ang) < 0.05 else ang
            self._render_active_transform_preview(lyr)
            return

        dx = dpos.x() - self._tx_drag_start.x()
        dy = dpos.y() - self._tx_drag_start.y()
        r = QtCore.QRectF(self._tx_rect_start)
        if self._tx_drag_mode == "move":
            r.translate(dx, dy)
        else:
            rad = math.radians(-self._tx_angle_deg)
            ldx = dx * math.cos(rad) - dy * math.sin(rad)
            ldy = dx * math.sin(rad) + dy * math.cos(rad)
            dpt = QtCore.QPointF(ldx, ldy)
            if self._tx_drag_mode == "tl":
                r.setTopLeft(r.topLeft() + dpt)
            elif self._tx_drag_mode == "tr":
                r.setTopRight(r.topRight() + dpt)
            elif self._tx_drag_mode == "bl":
                r.setBottomLeft(r.bottomLeft() + dpt)
            elif self._tx_drag_mode == "br":
                r.setBottomRight(r.bottomRight() + dpt)

        if abs(r.width()) >= 8 and abs(r.height()) >= 8:
            self._tx_rect = r.normalized()
            self._render_active_transform_preview(lyr)

    def _apply_liquify_segment(self, lyr, p0, p1):
        if NATIVE_DSP is None or NATIVE_DSP.lib is None or self.document is None:
            return QtCore.QRect()
        dist = math.hypot(p1.x() - p0.x(), p1.y() - p0.y())
        if dist < 0.35:
            return QtCore.QRect()
        rad = max(3.0, self.brush_size * 0.5)
        strength = max(0.10, min(1.0, 0.86 * self.brush_opacity))
        img = lyr.image
        w, h = img.width(), img.height()
        bpl = img.bytesPerLine()
        ptr = int(img.bits())

        steps = max(1, min(16, int(math.ceil(dist / max(2.5, rad * 0.30)))))
        dirty = QtCore.QRect()
        last = p0
        for k in range(1, steps + 1):
            t = k / float(steps)
            cur = QtCore.QPointF(p0.x() + (p1.x() - p0.x()) * t, p0.y() + (p1.y() - p0.y()) * t)
            for sp0, sp1 in self._symmetry_segment_pairs(last, cur):
                NATIVE_DSP.lib.mr_apply_local_brush(
                    ctypes.c_void_p(ptr),
                    None,
                    w, h, bpl,
                    1,
                    float(sp0.x()), float(sp0.y()),
                    float(sp1.x()), float(sp1.y()),
                    float(rad), float(strength),
                    0.0, 0.0,
                )
                pad = int(math.ceil(rad + 4.0))
                rx0 = max(0, int(min(sp0.x(), sp1.x())) - pad)
                ry0 = max(0, int(min(sp0.y(), sp1.y())) - pad)
                rx1 = min(w - 1, int(max(sp0.x(), sp1.x())) + pad)
                ry1 = min(h - 1, int(max(sp0.y(), sp1.y())) + pad)
                if rx1 >= rx0 and ry1 >= ry0:
                    d = QtCore.QRect(rx0, ry0, rx1 - rx0 + 1, ry1 - ry0 + 1)
                    dirty = d if dirty.isEmpty() else dirty.united(d)
            last = cur

        if not dirty.isEmpty():
            if lyr.alpha_locked and self._liq_alpha_snap is not None:
                pa = QtGui.QPainter(lyr.image)
                pa.setCompositionMode(QtGui.QPainter.CompositionMode_DestinationIn)
                pa.drawImage(dirty, self._liq_alpha_snap, dirty)
                pa.end()
            if self._sel_pre_stroke_img is not None:
                self._apply_selection_clip_restore(lyr.image, self._sel_pre_stroke_img, dirty)
            self.document.recomposite_rect(dirty)
        return dirty

    def commit_transform(self):
        if not self._tx_active or self._tx_orig_img is None:
            return
        lyr = self.document.active_layer()
        if lyr is not None and (self._tx_rect != self._tx_bounds or abs(self._tx_angle_deg) > 0.05):
            transformed = lyr.image.copy()
            lyr.image = self._tx_orig_img
            self.document.push_undo(lyr)
            lyr.image = transformed
            self.document.recomposite_all()
            self.strokeFinished.emit()
        self._tx_active = False
        self._tx_angle_deg = 0.0
        self._tx_orig_img = None
        self._tx_bg_img = None
        self._tx_float_img = None
        self._tx_sel_path_orig = None
        self.update()

    def cancel_transform(self):
        if self._tx_active and self._tx_orig_img is not None:
            lyr = self.document.active_layer()
            if lyr is not None:
                lyr.image = self._tx_orig_img
                self.document.recomposite_all()
            if self._tx_sel_path_orig is not None:
                self.selection_path = QtGui.QPainterPath(self._tx_sel_path_orig)
        self._tx_active = False
        self._tx_angle_deg = 0.0
        self._tx_orig_img = None
        self._tx_bg_img = None
        self._tx_float_img = None
        self._tx_sel_path_orig = None
        self.update()

    def _cancel_transform_if_needed(self):
        if self._tx_active:
            self.cancel_transform()
