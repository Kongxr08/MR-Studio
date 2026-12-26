import math
from PyQt5 import QtCore, QtGui, QtWidgets


class MRColorWheelWidget(QtWidgets.QWidget):
    colorChanged = QtCore.pyqtSignal(QtGui.QColor)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(185, 185)
        self._h = 210.0  # 0..360
        self._s = 0.0    # 0..1
        self._v = 0.08   # 0..1 (default crisp manga ink)
        self._drag_mode = None  # "ring" or "square"

    def current_color(self):
        c = QtGui.QColor()
        c.setHsvF((self._h % 360.0) / 360.0, max(0.0, min(1.0, self._s)), max(0.0, min(1.0, self._v)))
        return c

    def set_color(self, qcolor, emit=False):
        if not qcolor.isValid():
            return
        h, s, v, _ = qcolor.getHsvF()
        if h >= 0.0:
            self._h = h * 360.0
        self._s = max(0.0, min(1.0, s))
        self._v = max(0.0, min(1.0, v))
        self.update()
        if emit:
            self.colorChanged.emit(self.current_color())

    def _geom(self):
        sz = min(self.width(), self.height()) - 10
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        r_outer = sz / 2.0
        ring_w = max(14.0, r_outer * 0.19)
        r_inner = r_outer - ring_w
        sq_half = (r_inner - 5.0) * 0.7071
        sq_rect = QtCore.QRectF(cx - sq_half, cy - sq_half, sq_half * 2.0, sq_half * 2.0)
        return cx, cy, r_outer, r_inner, ring_w, sq_rect

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)

        cx, cy, r_outer, r_inner, ring_w, sq_rect = self._geom()

        # 1. Smooth C++ Conical Hue Ring
        r_mid = (r_outer + r_inner) / 2.0
        conical = QtGui.QConicalGradient(cx, cy, 0.0)
        for deg in (0, 60, 120, 180, 240, 300, 360):
            hc = QtGui.QColor()
            hc.setHsvF((deg % 360) / 360.0, 1.0, 1.0)
            conical.setColorAt(deg / 360.0, hc)

        ring_pen = QtGui.QPen(QtGui.QBrush(conical), ring_w)
        p.setPen(ring_pen)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawEllipse(QtCore.QPointF(cx, cy), r_mid, r_mid)

        # Subtle ring borders
        p.setPen(QtGui.QPen(QtGui.QColor("#101319"), 1.2))
        p.drawEllipse(QtCore.QPointF(cx, cy), r_outer, r_outer)
        p.drawEllipse(QtCore.QPointF(cx, cy), r_inner, r_inner)

        # 2. Inner Saturation (X) / Value (Y) Square
        pure_hue = QtGui.QColor()
        pure_hue.setHsvF((self._h % 360.0) / 360.0, 1.0, 1.0)

        grad_s = QtGui.QLinearGradient(sq_rect.topLeft(), sq_rect.topRight())
        grad_s.setColorAt(0.0, QtGui.QColor(255, 255, 255))
        grad_s.setColorAt(1.0, pure_hue)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(grad_s))
        p.drawRoundedRect(sq_rect, 3.0, 3.0)

        grad_v = QtGui.QLinearGradient(sq_rect.topLeft(), sq_rect.bottomLeft())
        grad_v.setColorAt(0.0, QtGui.QColor(0, 0, 0, 0))
        grad_v.setColorAt(1.0, QtGui.QColor(0, 0, 0, 255))
        p.setBrush(QtGui.QBrush(grad_v))
        p.drawRoundedRect(sq_rect, 3.0, 3.0)

        p.setPen(QtGui.QPen(QtGui.QColor("#2D3545"), 1.0))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(sq_rect, 3.0, 3.0)

        # 3. Hue indicator handle on ring
        rad = math.radians(self._h)
        hx = cx + math.cos(rad) * r_mid
        hy = cy - math.sin(rad) * r_mid
        p.setPen(QtGui.QPen(QtGui.QColor("#0F1218"), 2.5))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawEllipse(QtCore.QPointF(hx, hy), ring_w * 0.42, ring_w * 0.42)
        p.setPen(QtGui.QPen(QtGui.QColor("#FFFFFF"), 1.6))
        p.drawEllipse(QtCore.QPointF(hx, hy), ring_w * 0.42, ring_w * 0.42)

        # 4. Saturation / Value indicator handle inside square
        sx = sq_rect.left() + self._s * sq_rect.width()
        sy = sq_rect.top() + (1.0 - self._v) * sq_rect.height()
        p.setPen(QtGui.QPen(QtGui.QColor("#0D1016"), 2.6))
        p.setBrush(self.current_color())
        p.drawEllipse(QtCore.QPointF(sx, sy), 5.5, 5.5)
        p.setPen(QtGui.QPen(QtGui.QColor("#FFFFFF"), 1.5))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawEllipse(QtCore.QPointF(sx, sy), 5.5, 5.5)
        p.end()

    def _handle_pos(self, pos, initial=False):
        cx, cy, r_outer, r_inner, _, sq_rect = self._geom()
        dx = pos.x() - cx
        dy = cy - pos.y()
        dist = math.hypot(dx, dy)

        if initial:
            if sq_rect.adjusted(-4, -4, 4, 4).contains(pos):
                self._drag_mode = "square"
            elif r_inner - 6 <= dist <= r_outer + 8:
                self._drag_mode = "ring"
            else:
                self._drag_mode = None

        if self._drag_mode == "ring":
            ang = math.degrees(math.atan2(dy, dx))
            self._h = ang % 360.0
            self.update()
            self.colorChanged.emit(self.current_color())
        elif self._drag_mode == "square":
            self._s = max(0.0, min(1.0, (pos.x() - sq_rect.left()) / max(1.0, sq_rect.width())))
            self._v = max(0.0, min(1.0, 1.0 - (pos.y() - sq_rect.top()) / max(1.0, sq_rect.height())))
            self.update()
            self.colorChanged.emit(self.current_color())

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self._handle_pos(event.localPos(), initial=True)

    def mouseMoveEvent(self, event):
        if self._drag_mode is not None:
            self._handle_pos(event.localPos(), initial=False)

    def mouseReleaseEvent(self, event):
        self._drag_mode = None


class MRColorPanel(QtWidgets.QWidget):
    colorSelected = QtCore.pyqtSignal(QtGui.QColor)

    DEFAULT_SWATCHES = [
        "#141518", "#FFFFFF", "#F2D5C4", "#D9A396",
        "#5B7DB8", "#8B6BB5", "#E25568", "#F7C97E",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background-color: #1A1D24; border-left: 1px solid #101217;")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 8)
        lay.setSpacing(5)

        hdr_row = QtWidgets.QHBoxLayout()
        self.hdr_lbl = QtWidgets.QLabel("COLOR WHEEL")
        self.hdr_lbl.setStyleSheet(
            "color: #8CA0BE; font-size: 10px; font-weight: bold; letter-spacing: 0.6px; border: none;"
        )
        self.hex_lbl = QtWidgets.QLabel("#141518")
        self.hex_lbl.setStyleSheet(
            "color: #9AA6BA; background-color: #232833; border-radius: 3px; "
            "padding: 1px 6px; font-size: 10px; font-family: Consolas, monospace; border: none;"
        )
        hdr_row.addWidget(self.hdr_lbl)
        hdr_row.addStretch(1)
        hdr_row.addWidget(self.hex_lbl)
        lay.addLayout(hdr_row)

        self.wheel = MRColorWheelWidget(self)
        self.wheel.setFixedHeight(182)
        self.wheel.colorChanged.connect(self._on_wheel_changed)
        lay.addWidget(self.wheel)

        # Quick Manga & Skin/Shading Swatch Strip
        sw_row = QtWidgets.QHBoxLayout()
        sw_row.setSpacing(4)
        self.swatch_btns = []
        for hex_col in self.DEFAULT_SWATCHES:
            b = QtWidgets.QToolButton(self)
            b.setFixedSize(24, 18)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setProperty("hex_col", hex_col)
            b.setStyleSheet(
                f"QToolButton {{ background-color: {hex_col}; border: 1px solid #394254; border-radius: 3px; }}"
                f"QToolButton:hover {{ border: 1px solid #8CC4FF; }}"
            )
            b.clicked.connect(lambda _=False, btn=b: self._pick_swatch(btn))
            self.swatch_btns.append(b)
            sw_row.addWidget(b)
        lay.addLayout(sw_row)

    def _pick_swatch(self, btn):
        c = QtGui.QColor(btn.property("hex_col"))
        self.set_color(c, emit=True)

    def _on_wheel_changed(self, qcolor):
        self.hex_lbl.setText(qcolor.name().upper())
        self.colorSelected.emit(qcolor)

    def set_color(self, qcolor, emit=False):
        self.hex_lbl.setText(qcolor.name().upper())
        self.wheel.set_color(qcolor, emit=emit)
