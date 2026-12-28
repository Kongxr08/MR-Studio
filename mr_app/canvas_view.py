import math
from PyQt5 import QtCore, QtGui, QtWidgets
from .engine import MRBrushEngine, smart_flood_fill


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

        # Transform state (supports full-layer OR active-selection local transform!)
        self._tx_active = False
        self._tx_orig_img = None
        self._tx_bg_img = None
        self._tx_float_img = None
        self._tx_sel_path_orig = None
        self._tx_bounds = QtCore.QRectF()
        self._tx_rect = QtCore.QRectF()
        self._tx_drag_mode = None  # "move" or corner "tl", "tr", "bl", "br"
        self._tx_drag_start = QtCore.QPointF()
        self._tx_rect_start = QtCore.QRectF()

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

    def delete_selection_pixels(self):
        if self.document is None or not self.has_selection():
            return False
        lyr = self.document.active_layer()
        if lyr is None or lyr.locked or not lyr.visible:
            return False
        self.document.push_undo()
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

    def set_tool(self, tool_id, lasso_fill=False, select_lasso=False):
        if self.current_tool == "transform" and tool_id != "transform":
            self.commit_transform()
        self.current_tool = tool_id
        self.lasso_fill_mode = bool(lasso_fill)
        self.select_lasso_mode = bool(select_lasso)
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
            c_pts = [
                self.doc_to_widget(self._tx_rect.topLeft()),
                self.doc_to_widget(self._tx_rect.topRight()),
                self.doc_to_widget(self._tx_rect.bottomRight()),
                self.doc_to_widget(self._tx_rect.bottomLeft()),
            ]
            p.setPen(QtGui.QPen(QtGui.QColor("#35ADFF"), 1.6, QtCore.Qt.DashLine))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPolygon(QtGui.QPolygonF(c_pts))
            p.setPen(QtGui.QPen(QtGui.QColor("#0F131A"), 1.2))
            p.setBrush(QtGui.QColor("#F2F7FF"))
            for cpt in c_pts:
                p.drawRect(QtCore.QRectF(cpt.x() - 4.5, cpt.y() - 4.5, 9.0, 9.0))

        if (
            self._cursor_widget_pos is not None
            and not self._panning
            and not self._rotating_view
            and self.current_tool in ("pencil", "gpen", "eraser", "cel", "tone", "airbrush", "blender")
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
            dpos = self.widget_to_doc(wpos)
            init_press = 0.28 if self.current_tool == "gpen" else 0.88
            self._handle_pointer_press(dpos, init_press, event.modifiers())

    def mouseMoveEvent(self, event):
        wpos = event.localPos()
        self._cursor_widget_pos = wpos
        if self._using_tablet:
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

        if self.current_tool == "transform":
            self._press_transform(dpos)
            return

        if self.current_tool == "fill":
            if self.lasso_fill_mode:
                self._lasso_points = [dpos]
                self._drawing = True
                self.update()
            else:
                self.document.push_undo()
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

        # Brush stroke start
        self.document.push_undo()
        self._drawing = True
        self._stroke_layer = lyr
        self._sel_pre_stroke_img = lyr.image.copy() if self.has_selection() else None
        self._stroke_dist = 0.0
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

        if self.current_tool == "fill" and self.lasso_fill_mode:
            if not self._lasso_points or math.hypot(
                dpos.x() - self._lasso_points[-1].x(), dpos.y() - self._lasso_points[-1].y()
            ) >= 2.5:
                self._lasso_points.append(dpos)
                self.update()
            return

        self._raw_target_pos = QtCore.QPointF(dpos)
        alpha = self._stabilizer_alpha()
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

        if self.current_tool == "fill" and self.lasso_fill_mode:
            self._drawing = False
            lyr = self.document.active_layer()
            if lyr is not None and len(self._lasso_points) >= 3:
                self.document.push_undo()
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
        self.update()

    def _press_transform(self, dpos):
        if not self._tx_active:
            self.begin_transform()
        if not self._tx_active:
            return
        tol = 14.0 / max(0.1, self.zoom)
        corners = {
            "tl": self._tx_rect.topLeft(),
            "tr": self._tx_rect.topRight(),
            "bl": self._tx_rect.bottomLeft(),
            "br": self._tx_rect.bottomRight(),
        }
        for k, cpt in corners.items():
            if math.hypot(dpos.x() - cpt.x(), dpos.y() - cpt.y()) <= tol:
                self._tx_drag_mode = k
                self._tx_drag_start = dpos
                self._tx_rect_start = QtCore.QRectF(self._tx_rect)
                return
        self._tx_drag_mode = "move"
        self._tx_drag_start = dpos
        self._tx_rect_start = QtCore.QRectF(self._tx_rect)

    def _move_transform(self, dpos):
        if not self._tx_active or self._tx_orig_img is None:
            return
        lyr = self.document.active_layer()
        if lyr is None:
            return
        dx = dpos.x() - self._tx_drag_start.x()
        dy = dpos.y() - self._tx_drag_start.y()
        r = QtCore.QRectF(self._tx_rect_start)
        if self._tx_drag_mode == "move":
            r.translate(dx, dy)
        elif self._tx_drag_mode == "tl":
            r.setTopLeft(r.topLeft() + QtCore.QPointF(dx, dy))
        elif self._tx_drag_mode == "tr":
            r.setTopRight(r.topRight() + QtCore.QPointF(dx, dy))
        elif self._tx_drag_mode == "bl":
            r.setBottomLeft(r.bottomLeft() + QtCore.QPointF(dx, dy))
        elif self._tx_drag_mode == "br":
            r.setBottomRight(r.bottomRight() + QtCore.QPointF(dx, dy))

        if abs(r.width()) >= 8 and abs(r.height()) >= 8:
            self._tx_rect = r.normalized()
            if self._tx_bg_img is not None and self._tx_float_img is not None:
                lyr.image = self._tx_bg_img.copy()
                p = QtGui.QPainter(lyr.image)
                p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
                p.drawImage(self._tx_rect, self._tx_float_img, self._tx_bounds)
                p.end()
                if self._tx_sel_path_orig is not None:
                    sx = self._tx_rect.width() / max(1.0, self._tx_bounds.width())
                    sy = self._tx_rect.height() / max(1.0, self._tx_bounds.height())
                    stx = QtGui.QTransform()
                    stx.translate(self._tx_rect.left(), self._tx_rect.top())
                    stx.scale(sx, sy)
                    stx.translate(-self._tx_bounds.left(), -self._tx_bounds.top())
                    self.selection_path = stx.map(self._tx_sel_path_orig)
            else:
                lyr.image.fill(QtCore.Qt.transparent)
                p = QtGui.QPainter(lyr.image)
                p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
                p.drawImage(self._tx_rect, self._tx_orig_img, self._tx_bounds)
                p.end()
            self.document.recomposite_all()

    def commit_transform(self):
        if not self._tx_active or self._tx_orig_img is None:
            return
        lyr = self.document.active_layer()
        if lyr is not None and self._tx_rect != self._tx_bounds:
            transformed = lyr.image.copy()
            lyr.image = self._tx_orig_img
            self.document.push_undo()
            lyr.image = transformed
            self.document.recomposite_all()
            self.strokeFinished.emit()
        self._tx_active = False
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
        self._tx_orig_img = None
        self._tx_bg_img = None
        self._tx_float_img = None
        self._tx_sel_path_orig = None
        self.update()

    def _cancel_transform_if_needed(self):
        if self._tx_active:
            self.cancel_transform()
