import math
from PyQt5 import QtCore, QtGui, QtWidgets
from .engine import MRBrushEngine, smart_flood_fill


class MRCanvasView(QtWidgets.QWidget):
    colorSampled = QtCore.pyqtSignal(QtGui.QColor)
    zoomChanged = QtCore.pyqtSignal(float)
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
        self.brush_size = 10.0
        self.brush_opacity = 1.0
        self.stabilizer_level = 2  # 0=Off, 2=Smooth, 3=Max
        self.fg_color = QtGui.QColor("#141518")
        self.bg_color = QtGui.QColor("#FFFFFF")

        # Viewport transform
        self.zoom = 0.36
        self.pan_offset = QtCore.QPointF(0.0, 0.0)
        self.mirror_view = False
        self._panning = False
        self._space_down = False
        self._pan_start_mouse = QtCore.QPointF()
        self._pan_start_offset = QtCore.QPointF()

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

        # Transform state
        self._tx_active = False
        self._tx_orig_img = None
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
        zx = avail_w / max(1, self.document.width)
        zy = avail_h / max(1, self.document.height)
        self.zoom = max(0.08, min(4.0, min(zx, zy)))
        self.pan_offset = QtCore.QPointF(0.0, 0.0)
        self.zoomChanged.emit(self.zoom)
        self.update()

    def set_mirror(self, enabled):
        self.mirror_view = bool(enabled)
        self.update()

    def set_tool(self, tool_id, lasso_fill=False):
        if self.current_tool == "transform" and tool_id != "transform":
            self.commit_transform()
        self.current_tool = tool_id
        self.lasso_fill_mode = bool(lasso_fill)
        if tool_id == "transform":
            self.begin_transform()
        self.update()

    # ---------------- Coordinate Mapping ----------------

    def _canvas_origin(self):
        if self.document is None:
            return QtCore.QPointF(0, 0)
        cw = self.document.width * self.zoom
        ch = self.document.height * self.zoom
        ox = (self.width() - cw) / 2.0 + self.pan_offset.x()
        oy = (self.height() - ch) / 2.0 + self.pan_offset.y()
        return QtCore.QPointF(ox, oy)

    def widget_to_doc(self, wpt):
        if self.document is None:
            return QtCore.QPointF(0, 0)
        orig = self._canvas_origin()
        dx = (wpt.x() - orig.x()) / self.zoom
        dy = (wpt.y() - orig.y()) / self.zoom
        if self.mirror_view:
            dx = self.document.width - dx
        return QtCore.QPointF(dx, dy)

    def doc_to_widget(self, dpt):
        if self.document is None:
            return QtCore.QPointF(0, 0)
        orig = self._canvas_origin()
        dx = (self.document.width - dpt.x()) if self.mirror_view else dpt.x()
        return QtCore.QPointF(orig.x() + dx * self.zoom, orig.y() + dpt.y() * self.zoom)

    # ---------------- Paint Event ----------------

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, self.zoom < 1.25)

        # Dark neutral studio backdrop
        p.fillRect(self.rect(), QtGui.QColor("#14171E"))
        if self.document is None:
            p.end()
            return

        orig = self._canvas_origin()
        cw = self.document.width * self.zoom
        ch = self.document.height * self.zoom
        canvas_rect = QtCore.QRectF(orig.x(), orig.y(), cw, ch)

        # Subtle drop shadow under paper
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 95))
        p.drawRoundedRect(canvas_rect.adjusted(3, 5, 5, 7), 2, 2)

        # Checkerboard base behind transparent areas (visible when Paper layer is hidden)
        p.fillRect(canvas_rect, QtGui.QColor("#E4E8F0"))

        p.save()
        if self.mirror_view:
            p.translate(orig.x() + cw, orig.y())
            p.scale(-self.zoom, self.zoom)
        else:
            p.translate(orig.x(), orig.y())
            p.scale(self.zoom, self.zoom)
        p.drawImage(0, 0, self.document.composite_image)
        p.restore()

        # Crisp hairline canvas frame
        p.setPen(QtGui.QPen(QtGui.QColor("#2A313F"), 1.0))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(canvas_rect)

        # Lasso Fill live loop overlay
        if self._lasso_points and len(self._lasso_points) >= 2:
            poly = QtGui.QPolygonF([self.doc_to_widget(pt) for pt in self._lasso_points])
            fill_c = QtGui.QColor(self.fg_color)
            fill_c.setAlpha(65)
            p.setBrush(fill_c)
            p.setPen(QtGui.QPen(QtGui.QColor("#35ADFF"), 1.6, QtCore.Qt.DashLine))
            p.drawPolygon(poly)

        # Interactive Transform bounding box & handles
        if self._tx_active and not self._tx_rect.isEmpty():
            tl = self.doc_to_widget(self._tx_rect.topLeft())
            br = self.doc_to_widget(self._tx_rect.bottomRight())
            wrect = QtCore.QRectF(tl, br).normalized()
            p.setPen(QtGui.QPen(QtGui.QColor("#35ADFF"), 1.6, QtCore.Qt.DashLine))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawRect(wrect)
            p.setPen(QtGui.QPen(QtGui.QColor("#0F131A"), 1.2))
            p.setBrush(QtGui.QColor("#F2F7FF"))
            for hx, hy in (
                (wrect.left(), wrect.top()),
                (wrect.right(), wrect.top()),
                (wrect.left(), wrect.bottom()),
                (wrect.right(), wrect.bottom()),
            ):
                p.drawRect(QtCore.QRectF(hx - 4.5, hy - 4.5, 9.0, 9.0))

        # Live Brush Size Cursor Ring
        if (
            self._cursor_widget_pos is not None
            and not self._panning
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
                dirty = smart_flood_fill(
                    self.document.composite_image,
                    lyr.image,
                    int(dpos.x()),
                    int(dpos.y()),
                    self.fg_color,
                )
                if not dirty.isEmpty():
                    self.document.recomposite_rect(dirty)
                    self.strokeFinished.emit()
            return

        # Brush stroke start
        self.document.push_undo()
        self._drawing = True
        self._stroke_layer = lyr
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
            dirty = self.brush_engine.stamp_segment(
                self.current_tool, self._cel_buffer, dpos, dpos, pressure, pressure,
                self.brush_size, stamp_op, self.fg_color, alpha_locked=False,
            )
            mode = QtGui.QPainter.CompositionMode_SourceAtop if lyr.alpha_locked else QtGui.QPainter.CompositionMode_SourceOver
            self.document.recomposite_rect(dirty, lyr, self._cel_buffer, comp_op, mode)
        else:
            self._cel_buffer = None
            dirty = self.brush_engine.stamp_segment(
                self.current_tool, lyr.image, dpos, dpos, pressure, pressure,
                self.brush_size, self.brush_opacity, self.fg_color,
                alpha_locked=lyr.alpha_locked, smudge_state=self._smudge_state,
            )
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
            d = self.brush_engine.stamp_segment(
                self.current_tool, target, last_p, cur_p, last_pr, cur_pr,
                self.brush_size, self.brush_opacity, self.fg_color,
                alpha_locked=alpha_lck, smudge_state=self._smudge_state,
            )
            dirty_total = d if dirty_total.isEmpty() else dirty_total.united(d)
            last_p = cur_p
            last_pr = cur_pr

        if not dirty_total.isEmpty():
            if is_buf_tool:
                comp_op = 1.0 if self.current_tool == "tone" else self.brush_opacity
                mode = QtGui.QPainter.CompositionMode_SourceAtop if lyr.alpha_locked else QtGui.QPainter.CompositionMode_SourceOver
                self.document.recomposite_rect(dirty_total, lyr, self._cel_buffer, comp_op, mode)
            else:
                self.document.recomposite_rect(dirty_total)

    def _handle_pointer_move(self, dpos, pressure):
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
            r.setBottomLeft(r.topLeft() if False else r.bottomLeft() + QtCore.QPointF(dx, dy))
        elif self._tx_drag_mode == "br":
            r.setBottomRight(r.bottomRight() + QtCore.QPointF(dx, dy))

        if abs(r.width()) >= 8 and abs(r.height()) >= 8:
            self._tx_rect = r.normalized()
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
        self.update()

    def cancel_transform(self):
        if self._tx_active and self._tx_orig_img is not None:
            lyr = self.document.active_layer()
            if lyr is not None:
                lyr.image = self._tx_orig_img
                self.document.recomposite_all()
        self._tx_active = False
        self._tx_orig_img = None
        self.update()

    def _cancel_transform_if_needed(self):
        if self._tx_active:
            self.cancel_transform()
