import json
import math
import os
from PyQt5 import QtCore, QtGui, QtWidgets
from .i18n import STRINGS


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
        self._lang = "zh"
        self.setStyleSheet("background-color: #1A1D24; border-left: 1px solid #101217;")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(4)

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
        self.wheel.setFixedHeight(170)
        self.wheel.colorChanged.connect(self._on_wheel_changed)
        lay.addWidget(self.wheel)

        # Character Palette Selector + Save Current Color + New Character Palette
        pal_ctrl = QtWidgets.QHBoxLayout()
        pal_ctrl.setSpacing(4)
        self.cmb_palette = QtWidgets.QComboBox(self)
        self.cmb_palette.setStyleSheet(
            "QComboBox { background-color: #232732; color: #D7E1F2; border: 1px solid #323A4B; "
            "border-radius: 3px; padding: 1px 5px; font-size: 10px; }"
            "QComboBox::drop-down { border: none; width: 14px; }"
            "QComboBox QAbstractItemView { background-color: #20242E; color: #E4ECF7; "
            "selection-background-color: #29527A; }"
        )
        self.cmb_palette.currentIndexChanged.connect(self._on_palette_switched)

        mini_btn_css = (
            "QPushButton { background-color: #252B37; color: #C9D6EA; border: 1px solid #364054; "
            "border-radius: 3px; padding: 1px 6px; font-size: 9px; font-weight: bold; }"
            "QPushButton:hover { background-color: #303A4D; color: #FFFFFF; border-color: #539BF5; }"
        )
        self.btn_add_swatch = QtWidgets.QPushButton("+ 存色")
        self.btn_add_swatch.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_add_swatch.setStyleSheet(mini_btn_css)
        self.btn_add_swatch.clicked.connect(lambda: self.add_current_color_to_palette())

        self.btn_new_pal = QtWidgets.QPushButton("+ 新色卡")
        self.btn_new_pal.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_new_pal.setStyleSheet(mini_btn_css)
        self.btn_new_pal.clicked.connect(self.prompt_new_palette)

        pal_ctrl.addWidget(self.cmb_palette, 1)
        pal_ctrl.addWidget(self.btn_add_swatch)
        pal_ctrl.addWidget(self.btn_new_pal)
        lay.addLayout(pal_ctrl)

        # Character Swatch Strip (8 slots; click to pick, right-click to remove)
        self.sw_row = QtWidgets.QHBoxLayout()
        self.sw_row.setSpacing(4)
        self.swatch_btns = []
        lay.addLayout(self.sw_row)

        self.palettes = self._load_palettes()
        self._active_pal_name = next(iter(self.palettes.keys()))
        self._rebuild_palette_combo()
        self._rebuild_swatches()

    def _palettes_file(self):
        app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        udir = os.path.join(app_root, "user_data")
        try:
            os.makedirs(udir, exist_ok=True)
            return os.path.join(udir, "mr_char_palettes.json")
        except OSError:
            return os.path.join(os.path.expanduser("~"), ".mr_char_palettes.json")

    def _load_palettes(self):
        default_data = {
            "默认漫画 / Default": list(self.DEFAULT_SWATCHES),
            "日漫少女 / Anime Girl": [
                "#241C2B", "#FFE4D6", "#F2B6A0", "#D97585",
                "#5D7CE6", "#9DB8FF", "#FFE184", "#FFFFFF",
            ],
        }
        p = self._palettes_file()
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict) and loaded:
                    return {str(k): [str(c) for c in v[:8]] for k, v in loaded.items() if isinstance(v, list)}
            except Exception:
                pass
        return default_data

    def _save_palettes(self):
        try:
            with open(self._palettes_file(), "w", encoding="utf-8") as f:
                json.dump(self.palettes, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _rebuild_palette_combo(self):
        self.cmb_palette.blockSignals(True)
        self.cmb_palette.clear()
        for name in self.palettes.keys():
            self.cmb_palette.addItem(name, name)
        idx = self.cmb_palette.findData(self._active_pal_name)
        self.cmb_palette.setCurrentIndex(max(0, idx))
        self.cmb_palette.blockSignals(False)

    def _on_palette_switched(self, idx):
        name = self.cmb_palette.itemData(idx)
        if name and name in self.palettes:
            self._active_pal_name = name
            self._rebuild_swatches()

    def _rebuild_swatches(self):
        while self.sw_row.count():
            it = self.sw_row.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.swatch_btns = []
        colors = self.palettes.get(self._active_pal_name, list(self.DEFAULT_SWATCHES))
        tip = STRINGS.get(self._lang, STRINGS["en"]).get("char_pal_tip", "")
        for idx, hex_col in enumerate(colors[:8]):
            b = QtWidgets.QToolButton(self)
            b.setFixedSize(26, 18)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setProperty("hex_col", hex_col)
            b.setToolTip(f"{hex_col} — {tip}")
            b.setStyleSheet(
                f"QToolButton {{ background-color: {hex_col}; border: 1px solid #3D475B; border-radius: 3px; }}"
                f"QToolButton:hover {{ border: 1px solid #8CC4FF; }}"
            )
            b.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda _pos, i=idx: self.remove_swatch_at(i))
            b.clicked.connect(lambda _=False, btn=b: self._pick_swatch(btn))
            self.swatch_btns.append(b)
            self.sw_row.addWidget(b)
        self.sw_row.addStretch(1)

    def create_palette(self, name, colors=None):
        clean = (name or "").strip()[:24]
        if not clean:
            return False
        self.palettes[clean] = list(colors[:8]) if colors else [self.hex_lbl.text()]
        self._active_pal_name = clean
        self._save_palettes()
        self._rebuild_palette_combo()
        self._rebuild_swatches()
        return True

    def prompt_new_palette(self):
        s = STRINGS[self._lang]
        name, ok = QtWidgets.QInputDialog.getText(self, s["char_pal_new_title"], s["char_pal_new_prompt"])
        if ok and name.strip():
            self.create_palette(name.strip(), [self.hex_lbl.text()])

    def add_current_color_to_palette(self, hex_col=None):
        col = (hex_col or self.hex_lbl.text()).upper()
        lst = self.palettes.setdefault(self._active_pal_name, [])
        if col in lst:
            lst.remove(col)
        lst.insert(0, col)
        del lst[8:]
        self._save_palettes()
        self._rebuild_swatches()

    def remove_swatch_at(self, idx):
        lst = self.palettes.get(self._active_pal_name, [])
        if 0 <= idx < len(lst) and len(lst) > 1:
            lst.pop(idx)
            self._save_palettes()
            self._rebuild_swatches()

    def retranslate(self, lang):
        self._lang = lang
        s = STRINGS[lang]
        self.hdr_lbl.setText(s["panel_color"])
        self.btn_add_swatch.setText(s["char_pal_add"])
        self.btn_new_pal.setText(s["char_pal_new"])
        self._rebuild_swatches()

    def _pick_swatch(self, btn):
        c = QtGui.QColor(btn.property("hex_col"))
        self.set_color(c, emit=True)

    def _on_wheel_changed(self, qcolor):
        self.hex_lbl.setText(qcolor.name().upper())
        self.colorSelected.emit(qcolor)

    def set_color(self, qcolor, emit=False):
        self.hex_lbl.setText(qcolor.name().upper())
        self.wheel.set_color(qcolor, emit=emit)
