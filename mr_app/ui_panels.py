from PyQt5 import QtCore, QtGui, QtWidgets
from .i18n import STRINGS


BLEND_MODES = [
    ("normal", "blend_normal", ""),
    ("multiply", "blend_multiply", "MUL"),
    ("screen", "blend_screen", "SCR"),
    ("overlay", "blend_overlay", "OVR"),
    ("add", "blend_add", "GLOW"),
]


def make_mr_badge_pixmap(size_px=28):
    """Renders a crisp Photoshop-style 'MR' rounded-square icon pixmap."""
    s2 = size_px * 2
    img = QtGui.QImage(s2, s2, QtGui.QImage.Format_ARGB32_Premultiplied)
    img.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

    rect = QtCore.QRectF(1.0, 1.0, s2 - 2.0, s2 - 2.0)
    rad = rect.width() * 0.22
    b_grad = QtGui.QLinearGradient(rect.topLeft(), rect.bottomRight())
    b_grad.setColorAt(0.0, QtGui.QColor("#39B2FF"))
    b_grad.setColorAt(1.0, QtGui.QColor("#1A70BE"))
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(QtGui.QBrush(b_grad))
    p.drawRoundedRect(rect, rad, rad)

    bw = max(2.0, s2 * 0.055)
    inner = rect.adjusted(bw, bw, -bw, -bw)
    irad = max(2.0, rad - bw * 0.7)
    bg = QtGui.QLinearGradient(inner.topLeft(), inner.bottomRight())
    bg.setColorAt(0.0, QtGui.QColor("#072544"))
    bg.setColorAt(1.0, QtGui.QColor("#021122"))
    p.setBrush(QtGui.QBrush(bg))
    p.drawRoundedRect(inner, irad, irad)

    f = QtGui.QFont("Segoe UI", 10)
    f.setPixelSize(int(round(s2 * 0.46)))
    f.setWeight(QtGui.QFont.Bold)
    p.setFont(f)
    p.setPen(QtGui.QColor("#35ADFF"))
    p.drawText(inner, QtCore.Qt.AlignCenter, "MR")
    p.end()

    scaled = img.scaled(size_px, size_px, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
    return QtGui.QPixmap.fromImage(scaled)


def make_tool_icon(tool_id, active=False):
    pm = QtGui.QPixmap(22, 22)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    fg = QtGui.QColor("#F5F8FF") if active else QtGui.QColor("#A5B0C2")
    accent = QtGui.QColor("#5BB3FF") if active else QtGui.QColor("#6E7B91")
    pen = QtGui.QPen(fg, 1.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    p.setPen(pen)

    if tool_id == "pencil":
        poly = QtGui.QPolygonF([
            QtCore.QPointF(15.5, 3.5),
            QtCore.QPointF(18.5, 6.5),
            QtCore.QPointF(8.0, 17.0),
            QtCore.QPointF(4.0, 18.0),
            QtCore.QPointF(5.0, 14.0),
        ])
        p.drawPolygon(poly)
        p.drawLine(QtCore.QPointF(13.2, 5.8), QtCore.QPointF(16.2, 8.8))
    elif tool_id == "gpen":
        nib = QtGui.QPolygonF([
            QtCore.QPointF(17.5, 3.5),
            QtCore.QPointF(18.5, 4.5),
            QtCore.QPointF(13.5, 13.5),
            QtCore.QPointF(4.0, 18.0),
            QtCore.QPointF(8.5, 8.5),
        ])
        p.drawPolygon(nib)
        p.drawLine(QtCore.QPointF(4.2, 17.8), QtCore.QPointF(10.5, 11.5))
        p.setBrush(accent)
        p.drawEllipse(QtCore.QPointF(11.0, 11.0), 1.3, 1.3)
    elif tool_id == "eraser":
        p.save()
        p.translate(11, 11)
        p.rotate(-38)
        p.drawRoundedRect(QtCore.QRectF(-7, -4.5, 14, 9), 2.0, 2.0)
        p.fillRect(QtCore.QRectF(-1, -4.2, 7.8, 8.4), accent)
        p.restore()
        p.drawLine(QtCore.QPointF(4.0, 18.2), QtCore.QPointF(18.0, 18.2))
    elif tool_id == "fill":
        bucket = QtGui.QPolygonF([
            QtCore.QPointF(5.0, 10.5),
            QtCore.QPointF(11.0, 4.5),
            QtCore.QPointF(16.5, 10.0),
            QtCore.QPointF(10.5, 16.0),
        ])
        p.drawPolygon(bucket)
        p.setBrush(accent)
        p.setPen(QtCore.Qt.NoPen)
        drop = QtGui.QPainterPath()
        drop.moveTo(17.5, 12.2)
        drop.quadTo(20.2, 15.8, 17.5, 18.0)
        drop.quadTo(14.8, 15.8, 17.5, 12.2)
        p.drawPath(drop)
    elif tool_id == "cel":
        p.setBrush(accent)
        p.drawEllipse(QtCore.QRectF(4.0, 4.0, 14.0, 14.0))
        p.setBrush(QtGui.QColor("#1A1D24"))
        p.setPen(QtCore.Qt.NoPen)
        p.drawPie(QtCore.QRectF(4.8, 4.8, 12.4, 12.4), 90 * 16, 180 * 16)
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawEllipse(QtCore.QRectF(4.0, 4.0, 14.0, 14.0))
    elif tool_id == "airbrush":
        grad = QtGui.QRadialGradient(11.0, 11.0, 8.5)
        c1 = QtGui.QColor(fg)
        c1.setAlpha(220)
        c2 = QtGui.QColor(accent)
        c2.setAlpha(0)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(0.6, accent)
        grad.setColorAt(1.0, c2)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(grad))
        p.drawEllipse(QtCore.QPointF(11.0, 11.0), 8.2, 8.2)
    elif tool_id == "blender":
        p.setPen(QtGui.QPen(accent, 1.8))
        p.drawEllipse(QtCore.QRectF(3.5, 6.0, 9.5, 9.5))
        p.setPen(pen)
        p.drawEllipse(QtCore.QRectF(9.0, 6.0, 9.5, 9.5))
    elif tool_id == "liquify":
        w1 = QtGui.QPainterPath()
        w1.moveTo(4.0, 8.0)
        w1.cubicTo(8.0, 3.5, 13.5, 12.5, 18.0, 7.5)
        p.drawPath(w1)
        p.setPen(QtGui.QPen(accent, 1.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        w2 = QtGui.QPainterPath()
        w2.moveTo(4.0, 14.5)
        w2.cubicTo(8.5, 10.0, 13.5, 19.0, 18.0, 14.0)
        p.drawPath(w2)
    elif tool_id == "picker":
        p.drawLine(QtCore.QPointF(5.0, 17.0), QtCore.QPointF(12.5, 9.5))
        p.drawLine(QtCore.QPointF(9.5, 6.5), QtCore.QPointF(15.5, 12.5))
        p.setBrush(accent)
        p.drawEllipse(QtCore.QPointF(15.5, 6.5), 2.8, 2.8)
    elif tool_id == "select":
        p.setPen(QtGui.QPen(fg, 1.6, QtCore.Qt.DashLine))
        p.drawRect(QtCore.QRectF(4.0, 4.0, 14.0, 14.0))
        p.setPen(QtGui.QPen(accent, 1.8, QtCore.Qt.SolidLine))
        p.drawLine(QtCore.QPointF(15.0, 13.0), QtCore.QPointF(15.0, 18.5))
        p.drawLine(QtCore.QPointF(12.2, 15.8), QtCore.QPointF(17.8, 15.8))
    elif tool_id == "wand":
        p.drawLine(QtCore.QPointF(4.2, 17.8), QtCore.QPointF(13.8, 8.2))
        p.setPen(QtGui.QPen(accent, 1.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        p.drawLine(QtCore.QPointF(15.2, 3.2), QtCore.QPointF(15.2, 9.6))
        p.drawLine(QtCore.QPointF(12.0, 6.4), QtCore.QPointF(18.4, 6.4))
        p.drawLine(QtCore.QPointF(13.1, 4.3), QtCore.QPointF(17.3, 8.5))
        p.drawLine(QtCore.QPointF(17.3, 4.3), QtCore.QPointF(13.1, 8.5))
    elif tool_id == "transform":
        p.setPen(QtGui.QPen(fg, 1.5, QtCore.Qt.DashLine))
        p.drawRect(QtCore.QRectF(5.0, 5.0, 12.0, 12.0))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(accent)
        for x, y in ((4, 4), (16, 4), (4, 16), (16, 16)):
            p.drawRect(QtCore.QRectF(x, y, 2.5, 2.5))
    elif tool_id == "tone":
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(fg)
        for gx, gy, gr in ((6, 6, 2.2), (12, 6, 1.8), (17, 6, 1.3), (9, 11, 2.0), (15, 11, 1.5), (6, 16, 1.7), (12, 16, 1.3)):
            p.drawEllipse(QtCore.QPointF(gx, gy), gr, gr)
    elif tool_id == "bubble":
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawEllipse(QtCore.QRectF(3.5, 3.5, 15.0, 12.0))
        p.drawLine(QtCore.QPointF(8.5, 15.2), QtCore.QPointF(6.0, 19.0))
        p.drawLine(QtCore.QPointF(6.0, 19.0), QtCore.QPointF(11.5, 15.4))
        p.setPen(QtGui.QPen(accent, 1.5))
        p.drawLine(QtCore.QPointF(9.0, 7.2), QtCore.QPointF(9.0, 12.0))
        p.drawLine(QtCore.QPointF(13.0, 7.2), QtCore.QPointF(13.0, 12.0))
    elif tool_id == "manga_fx":
        cx, cy = 11.0, 11.0
        for ang_d in range(0, 360, 45):
            import math
            rad = math.radians(ang_d)
            p.drawLine(
                QtCore.QPointF(cx + math.cos(rad) * 3.8, cy + math.sin(rad) * 3.8),
                QtCore.QPointF(cx + math.cos(rad) * 9.2, cy + math.sin(rad) * 9.2),
            )

    p.end()
    return QtGui.QIcon(pm)


def make_layer_thumb_pixmap(qimg):
    pm = QtGui.QPixmap(30, 30)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    c_light = QtGui.QColor("#E8ECF2")
    c_dark = QtGui.QColor("#CBD2DE")
    cell = 6
    for y in range(0, 30, cell):
        for x in range(0, 30, cell):
            p.fillRect(x, y, cell, cell, c_light if ((x // cell + y // cell) % 2 == 0) else c_dark)
    if qimg is not None and not qimg.isNull():
        scaled = qimg.scaled(28, 28, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        ox = (30 - scaled.width()) // 2
        oy = (30 - scaled.height()) // 2
        p.drawImage(ox, oy, scaled)
    p.setPen(QtGui.QPen(QtGui.QColor("#434C5E"), 1))
    p.setBrush(QtCore.Qt.NoBrush)
    p.drawRoundedRect(0, 0, 29, 29, 3, 3)
    p.end()
    return pm


class MRTopBar(QtWidgets.QFrame):
    workspaceModeChanged = QtCore.pyqtSignal(str)  # "draw", "retouch", or "video"
    timelapseToggled = QtCore.pyqtSignal(bool)
    newClicked = QtCore.pyqtSignal()
    openClicked = QtCore.pyqtSignal()
    saveClicked = QtCore.pyqtSignal()
    exportClicked = QtCore.pyqtSignal()
    exportSliceClicked = QtCore.pyqtSignal()
    undoClicked = QtCore.pyqtSignal()
    redoClicked = QtCore.pyqtSignal()
    sizeChanged = QtCore.pyqtSignal(int)
    opacityChanged = QtCore.pyqtSignal(int)
    stabilizerChanged = QtCore.pyqtSignal(int)
    mirrorToggled = QtCore.pyqtSignal(bool)
    fitClicked = QtCore.pyqtSignal()
    refPinToggled = QtCore.pyqtSignal(bool)
    recoverDraftRequested = QtCore.pyqtSignal(str)  # "canvas" or "video"
    recentFileSelected = QtCore.pyqtSignal(str)
    pipeToRetouchClicked = QtCore.pyqtSignal()
    pipeToVideoClicked = QtCore.pyqtSignal()
    shortcutsClicked = QtCore.pyqtSignal()
    langToggleClicked = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(46)
        self.setStyleSheet("QFrame { background-color: #191C23; border-bottom: 1px solid #0F1116; }")

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 10, 4)
        lay.setSpacing(6)

        self.brand_lbl = QtWidgets.QLabel()
        self.brand_lbl.setFixedSize(28, 28)
        self.brand_lbl.setPixmap(make_mr_badge_pixmap(28))
        self.brand_lbl.setStyleSheet("border: none;")
        lay.addWidget(self.brand_lbl)
        lay.addSpacing(2)

        # Non-intrusive 3-Mode Workspace Switch: [ Draw | Retouch | Video ]
        self.mode_group = QtWidgets.QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.btn_mode_draw = self._make_seg_btn("left")
        self.btn_mode_retouch = self._make_seg_btn("mid")
        self.btn_mode_video = self._make_seg_btn("right")
        self.btn_mode_draw.setChecked(True)
        self.mode_group.addButton(self.btn_mode_draw, 0)
        self.mode_group.addButton(self.btn_mode_retouch, 1)
        self.mode_group.addButton(self.btn_mode_video, 2)
        self.btn_mode_draw.clicked.connect(lambda: self._switch_mode_ui("draw"))
        self.btn_mode_retouch.clicked.connect(lambda: self._switch_mode_ui("retouch"))
        self.btn_mode_video.clicked.connect(lambda: self._switch_mode_ui("video"))

        mode_wrap = QtWidgets.QWidget()
        mode_wrap.setStyleSheet("border: none;")
        mode_lay = QtWidgets.QHBoxLayout(mode_wrap)
        mode_lay.setContentsMargins(0, 0, 0, 0)
        mode_lay.setSpacing(0)
        mode_lay.addWidget(self.btn_mode_draw)
        mode_lay.addWidget(self.btn_mode_retouch)
        mode_lay.addWidget(self.btn_mode_video)
        lay.addWidget(mode_wrap)

        # Wrap all drawing-specific toolbar controls so Video mode has a clean uncluttered header
        self.draw_controls_wrap = QtWidgets.QWidget(self)
        self.draw_controls_wrap.setStyleSheet("border: none;")
        dlay = QtWidgets.QHBoxLayout(self.draw_controls_wrap)
        dlay.setContentsMargins(2, 0, 0, 0)
        dlay.setSpacing(6)

        self.btn_new = self._make_btn(self.newClicked.emit)
        self.btn_open = self._make_btn(self.openClicked.emit)
        self.btn_recent = QtWidgets.QToolButton()
        self.btn_recent.setText("▾")
        self.btn_recent.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.btn_recent.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_recent.setStyleSheet(
            "QToolButton { background-color: #232730; color: #C5D0E2; border: 1px solid #303643; "
            "border-radius: 4px; padding: 4px 4px; font-size: 10px; }"
            "QToolButton:hover { background-color: #2E3442; color: #FFFFFF; }"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        self.recent_menu = QtWidgets.QMenu(self)
        self.btn_recent.setMenu(self.recent_menu)

        self.btn_save = self._make_btn(self.saveClicked.emit)
        self.btn_export = self._make_btn(self.exportClicked.emit, primary=True)
        self.btn_export.setStyleSheet(
            "QPushButton { background-color: #1F578F; color: #F5F8FF; "
            "border: 1px solid #3994E6; border-top-left-radius: 5px; border-bottom-left-radius: 5px; "
            "border-top-right-radius: 0px; border-bottom-right-radius: 0px; "
            "padding: 4px 9px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background-color: #286BB0; }"
        )
        self.btn_export_menu = QtWidgets.QToolButton()
        self.btn_export_menu.setText("▾")
        self.btn_export_menu.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.btn_export_menu.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_export_menu.setStyleSheet(
            "QToolButton { background-color: #1A4A7A; color: #EAF4FF; border: 1px solid #3994E6; "
            "border-left: none; border-top-right-radius: 5px; border-bottom-right-radius: 5px; "
            "padding: 4px 4px; font-size: 10px; font-weight: bold; }"
            "QToolButton:hover { background-color: #286BB0; color: #FFFFFF; }"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        self.export_menu = QtWidgets.QMenu(self)
        self.act_export_single = self.export_menu.addAction("Export Single...", self.exportClicked.emit)
        self.act_export_slice = self.export_menu.addAction("✂ Slice Export...", self.exportSliceClicked.emit)
        self.btn_export_menu.setMenu(self.export_menu)

        exp_wrap = QtWidgets.QWidget(self.draw_controls_wrap)
        exp_wrap.setStyleSheet("border: none;")
        exp_lay = QtWidgets.QHBoxLayout(exp_wrap)
        exp_lay.setContentsMargins(0, 0, 0, 0)
        exp_lay.setSpacing(0)
        exp_lay.addWidget(self.btn_export)
        exp_lay.addWidget(self.btn_export_menu)

        for b in (self.btn_new, self.btn_open, self.btn_recent, self.btn_save, exp_wrap):
            dlay.addWidget(b)

        dlay.addWidget(self._make_vsep())

        self.btn_undo = self._make_btn(self.undoClicked.emit)
        self.btn_redo = self._make_btn(self.redoClicked.emit)
        dlay.addWidget(self.btn_undo)
        dlay.addWidget(self.btn_redo)

        dlay.addWidget(self._make_vsep())

        self.lbl_size_title = QtWidgets.QLabel("Size")
        self.lbl_size_title.setStyleSheet("color: #9AA5B8; font-size: 11px; border: none;")
        self.slider_size = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider_size.setRange(1, 100)
        self.slider_size.setValue(10)
        self.slider_size.setFixedWidth(90)
        self.lbl_size_val = QtWidgets.QLabel("10 px")
        self.lbl_size_val.setFixedWidth(38)
        self.lbl_size_val.setStyleSheet("color: #E5ECF6; font-size: 11px; border: none;")
        self.slider_size.valueChanged.connect(self._on_size_slider)
        dlay.addWidget(self.lbl_size_title)
        dlay.addWidget(self.slider_size)
        dlay.addWidget(self.lbl_size_val)

        self.lbl_op_title = QtWidgets.QLabel("Opacity")
        self.lbl_op_title.setStyleSheet("color: #9AA5B8; font-size: 11px; border: none;")
        self.slider_op = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider_op.setRange(1, 100)
        self.slider_op.setValue(100)
        self.slider_op.setFixedWidth(74)
        self.lbl_op_val = QtWidgets.QLabel("100%")
        self.lbl_op_val.setFixedWidth(36)
        self.lbl_op_val.setStyleSheet("color: #E5ECF6; font-size: 11px; border: none;")
        self.slider_op.valueChanged.connect(self._on_op_slider)
        dlay.addWidget(self.lbl_op_title)
        dlay.addWidget(self.slider_op)
        dlay.addWidget(self.lbl_op_val)

        dlay.addWidget(self._make_vsep())

        self.lbl_stab = QtWidgets.QLabel("Stabilizer")
        self.lbl_stab.setStyleSheet("color: #9AA5B8; font-size: 11px; border: none;")
        dlay.addWidget(self.lbl_stab)

        self.stab_group = QtWidgets.QButtonGroup(self)
        self.stab_group.setExclusive(True)
        self.btn_stab_off = self._make_seg_btn("left")
        self.btn_stab_smooth = self._make_seg_btn("mid")
        self.btn_stab_max = self._make_seg_btn("right")
        self.btn_stab_smooth.setChecked(True)
        self.stab_group.addButton(self.btn_stab_off, 0)
        self.stab_group.addButton(self.btn_stab_smooth, 2)
        self.stab_group.addButton(self.btn_stab_max, 3)
        self.stab_group.buttonClicked[int].connect(self.stabilizerChanged.emit)

        seg_wrap = QtWidgets.QWidget()
        seg_wrap.setStyleSheet("border: none;")
        seg_lay = QtWidgets.QHBoxLayout(seg_wrap)
        seg_lay.setContentsMargins(0, 0, 0, 0)
        seg_lay.setSpacing(0)
        seg_lay.addWidget(self.btn_stab_off)
        seg_lay.addWidget(self.btn_stab_smooth)
        seg_lay.addWidget(self.btn_stab_max)
        dlay.addWidget(seg_wrap)

        self.btn_mirror = QtWidgets.QPushButton()
        self.btn_mirror.setCheckable(True)
        self.btn_mirror.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_mirror.setStyleSheet(self._btn_css(False))
        self.btn_mirror.toggled.connect(self.mirrorToggled.emit)
        dlay.addWidget(self.btn_mirror)

        self.btn_fit = self._make_btn(self.fitClicked.emit)
        dlay.addWidget(self.btn_fit)

        self.btn_ref_pin = QtWidgets.QPushButton()
        self.btn_ref_pin.setCheckable(True)
        self.btn_ref_pin.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_ref_pin.setStyleSheet(self._btn_css(False))
        self.btn_ref_pin.toggled.connect(self.refPinToggled.emit)
        dlay.addWidget(self.btn_ref_pin)

        self.btn_rec = QtWidgets.QPushButton("● Rec")
        self.btn_rec.setCheckable(True)
        self.btn_rec.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_rec.setStyleSheet(
            "QPushButton { background-color: #232730; color: #B8C2D4; border: 1px solid #303643; "
            "border-radius: 5px; padding: 4px 8px; font-size: 10px; }"
            "QPushButton:hover { background-color: #2E3442; color: #FFFFFF; }"
            "QPushButton:checked { background-color: #6B232B; color: #FFE8EC; border-color: #D94E5D; font-weight: bold; }"
        )
        self.btn_rec.toggled.connect(self._on_rec_toggled)
        dlay.addWidget(self.btn_rec)

        dlay.addWidget(self._make_vsep())

        self.btn_pipe_retouch = QtWidgets.QPushButton()
        self.btn_pipe_retouch.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_pipe_retouch.setStyleSheet(
            "QPushButton { background-color: #1B3B3A; color: #D8FAF5; border: 1px solid #3A8A82; "
            "border-radius: 5px; padding: 4px 7px; font-size: 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #255452; color: #FFFFFF; }"
        )
        self.btn_pipe_retouch.clicked.connect(self.pipeToRetouchClicked.emit)
        dlay.addWidget(self.btn_pipe_retouch)

        self.btn_pipe_video = QtWidgets.QPushButton()
        self.btn_pipe_video.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_pipe_video.setStyleSheet(
            "QPushButton { background-color: #2D2246; color: #EFE6FF; border: 1px solid #6E52AD; "
            "border-radius: 5px; padding: 4px 7px; font-size: 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #3E2F61; color: #FFFFFF; }"
        )
        self.btn_pipe_video.clicked.connect(self.pipeToVideoClicked.emit)
        dlay.addWidget(self.btn_pipe_video)

        lay.addWidget(self.draw_controls_wrap)
        lay.addStretch(1)

        self.btn_help = QtWidgets.QPushButton("?")
        self.btn_help.setFixedWidth(26)
        self.btn_help.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_help.setStyleSheet(
            "QPushButton { background-color: #232A38; color: #9FD0FF; "
            "border: 1px solid #3A4B66; border-radius: 5px; padding: 4px 0px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background-color: #2E3D54; color: #FFFFFF; border-color: #5DA2EE; }"
        )
        self.btn_help.clicked.connect(self.shortcutsClicked.emit)
        lay.addWidget(self.btn_help)

        self.btn_lang = QtWidgets.QPushButton("EN | 中文")
        self.btn_lang.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_lang.setStyleSheet(
            "QPushButton { background-color: #252E3D; color: #DCE7F7; "
            "border: 1px solid #3F526D; border-radius: 5px; padding: 4px 10px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background-color: #314057; border-color: #5DA2EE; }"
        )
        self.btn_lang.clicked.connect(self.langToggleClicked.emit)
        lay.addWidget(self.btn_lang)

    def _btn_css(self, primary=False):
        if primary:
            return (
                "QPushButton { background-color: #1F578F; color: #F5F8FF; "
                "border: 1px solid #3994E6; border-radius: 5px; padding: 4px 10px; font-size: 11px; font-weight: bold; }"
                "QPushButton:hover { background-color: #286BB0; }"
            )
        return (
            "QPushButton { background-color: #232730; color: #D4DBE7; "
            "border: 1px solid #303643; border-radius: 5px; padding: 4px 9px; font-size: 11px; }"
            "QPushButton:hover { background-color: #2E3442; border-color: #495468; color: #FFFFFF; }"
            "QPushButton:checked { background-color: #2B4C73; border-color: #4FA3F7; color: #FFFFFF; }"
        )

    def _make_btn(self, cb, primary=False):
        b = QtWidgets.QPushButton()
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setStyleSheet(self._btn_css(primary))
        b.clicked.connect(lambda _=False: cb())
        return b

    def _make_vsep(self):
        line = QtWidgets.QFrame()
        line.setFrameShape(QtWidgets.QFrame.VLine)
        line.setStyleSheet("background-color: #2A303C; border: none; max-width: 1px;")
        line.setFixedHeight(20)
        return line

    def _make_seg_btn(self, pos):
        radius = {
            "left": "border-top-left-radius: 4px; border-bottom-left-radius: 4px;",
            "mid": "border-radius: 0px;",
            "right": "border-top-right-radius: 4px; border-bottom-right-radius: 4px;",
        }[pos]
        b = QtWidgets.QPushButton()
        b.setCheckable(True)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setStyleSheet(
            f"QPushButton {{ background-color: #232730; color: #9DA7B8; border: 1px solid #313744; "
            f"padding: 4px 8px; font-size: 11px; {radius} }}"
            f"QPushButton:checked {{ background-color: #285282; color: #FFFFFF; border-color: #4BA0F2; }}"
            f"QPushButton:hover:!checked {{ background-color: #2C313D; color: #DCE3EE; }}"
        )
        return b

    @staticmethod
    def slider_to_px(val):
        if val <= 40:
            return max(1, val)
        return int(round(40 + ((val - 40) / 60.0) ** 1.7 * 260))

    @staticmethod
    def px_to_slider(px):
        px = max(1, min(300, int(round(px))))
        if px <= 40:
            return px
        return min(100, int(round(40 + ((px - 40) / 260.0) ** (1.0 / 1.7) * 60)))

    def _on_size_slider(self, val):
        px = self.slider_to_px(val)
        self.lbl_size_val.setText(f"{px} px")
        self.sizeChanged.emit(px)

    def _on_op_slider(self, val):
        self.lbl_op_val.setText(f"{val}%")
        self.opacityChanged.emit(val)

    def set_brush_values_silent(self, px, opacity_pct):
        self.slider_size.blockSignals(True)
        self.slider_size.setValue(self.px_to_slider(px))
        self.lbl_size_val.setText(f"{int(round(px))} px")
        self.slider_size.blockSignals(False)

        pct = max(1, min(100, int(round(opacity_pct))))
        self.slider_op.blockSignals(True)
        self.slider_op.setValue(pct)
        self.lbl_op_val.setText(f"{pct}%")
        self.slider_op.blockSignals(False)

    def _switch_mode_ui(self, mode):
        is_draw = mode == "draw"
        self.btn_mode_draw.setChecked(mode == "draw")
        self.btn_mode_retouch.setChecked(mode == "retouch")
        self.btn_mode_video.setChecked(mode == "video")
        self.draw_controls_wrap.setVisible(is_draw)
        self.workspaceModeChanged.emit(mode)

    def _on_rec_toggled(self, checked):
        lang = getattr(self, "_lang", "zh")
        s = STRINGS[lang]
        self.btn_rec.setText(s["rec_on"] if checked else s["rec_off"])
        self.timelapseToggled.emit(checked)

    def retranslate(self, lang):
        self._lang = lang
        s = STRINGS[lang]
        self.brand_lbl.setToolTip(s["app_title"])
        self.btn_mode_draw.setText(s["mode_draw"])
        self.btn_mode_draw.setToolTip(s["mode_draw_tip"])
        self.btn_mode_retouch.setText(s["mode_retouch"])
        self.btn_mode_retouch.setToolTip(s["mode_retouch_tip"])
        self.btn_mode_video.setText(s["mode_video"])
        self.btn_mode_video.setToolTip(s["mode_video_tip"])
        self.btn_rec.setText(s["rec_on"] if self.btn_rec.isChecked() else s["rec_off"])
        self.btn_rec.setToolTip(s["rec_tip"])
        self.btn_new.setText(s["new"])
        self.btn_new.setToolTip(s["new_tip"])
        self.btn_open.setText(s["open"])
        self.btn_open.setToolTip(s["open_tip"])
        self.btn_save.setText(s["save"])
        self.btn_save.setToolTip(s["save_tip"])
        self.btn_export.setText(s["export"])
        self.btn_export.setToolTip(s["export_tip"])
        self.btn_export_menu.setToolTip(s["menu_export_slice"])
        self.act_export_single.setText(s["menu_export_single"])
        self.act_export_slice.setText(s["menu_export_slice"])
        self.btn_undo.setText(f"↶ {s['undo']}")
        self.btn_redo.setText(f"↷ {s['redo']}")
        self.lbl_size_title.setText(s["size"])
        self.lbl_op_title.setText(s["opacity"])
        self.lbl_stab.setText(s["stabilizer"])
        self.btn_stab_off.setText(s["stab_off"])
        self.btn_stab_smooth.setText(s["stab_smooth"])
        self.btn_stab_max.setText(s["stab_max"])
        self.btn_mirror.setText(f"⇄ {s['mirror']}")
        self.btn_mirror.setToolTip(s["mirror_tip"])
        self.btn_fit.setText(s["fit"])
        self.btn_fit.setToolTip(s["fit_tip"])
        self.btn_ref_pin.setText(s["ref_pin"])
        self.btn_ref_pin.setToolTip(s["ref_pin_tip"])
        self.btn_recent.setToolTip(s["recent_tip"])
        self.btn_pipe_retouch.setText(s["pipe_to_retouch"])
        self.btn_pipe_retouch.setToolTip(s["pipe_to_retouch_tip"])
        self.btn_pipe_video.setText(s["pipe_to_video"])
        self.btn_pipe_video.setToolTip(s["pipe_to_video_tip"])
        self.btn_help.setToolTip(s["help_tip"])
        self.btn_lang.setText(s["lang_btn"])
        self.btn_lang.setToolTip(s["lang_tip"])


class MRToolRail(QtWidgets.QFrame):
    toolSelected = QtCore.pyqtSignal(str)
    mangaFXClicked = QtCore.pyqtSignal()
    resetInkClicked = QtCore.pyqtSignal()
    swapColorClicked = QtCore.pyqtSignal()

    TOOL_SPECS = [
        ("ink", "pencil", "tool_pencil", "tool_pencil_tip"),
        ("ink", "gpen", "tool_gpen", "tool_gpen_tip"),
        ("ink", "eraser", "tool_eraser", "tool_eraser_tip"),
        ("render", "fill", "tool_fill", "tool_fill_tip"),
        ("render", "cel", "tool_cel", "tool_cel_tip"),
        ("render", "airbrush", "tool_airbrush", "tool_airbrush_tip"),
        ("render", "blender", "tool_blender", "tool_blender_tip"),
        ("render", "liquify", "tool_liquify", "tool_liquify_tip"),
        ("render", "picker", "tool_picker", "tool_picker_tip"),
        ("render", "select", "tool_select", "tool_select_tip"),
        ("render", "wand", "tool_wand", "tool_wand_tip"),
        ("render", "transform", "tool_transform", "tool_transform_tip"),
        ("manga", "tone", "tool_tone", "tool_tone_tip"),
        ("manga", "bubble", "tool_bubble", "tool_bubble_tip"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(88)
        self.setStyleSheet("QFrame { background-color: #191C23; border-right: 1px solid #0F1116; }")

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(3)

        self.lbl_sec_ink = self._make_sec_label("INKING")
        lay.addWidget(self.lbl_sec_ink)

        self.buttons = {}
        self._active_tool = "gpen"
        self._lasso_fill_mode = False
        self._select_lasso_mode = False
        self._wand_layer_mode = False
        self._lang = "en"

        added_render_hdr = False
        added_manga_hdr = False
        for sec, tid, _, _ in self.TOOL_SPECS:
            if sec == "render" and not added_render_hdr:
                lay.addSpacing(3)
                self.lbl_sec_render = self._make_sec_label("RENDER")
                lay.addWidget(self.lbl_sec_render)
                added_render_hdr = True
            elif sec == "manga" and not added_manga_hdr:
                lay.addSpacing(3)
                self.lbl_sec_manga = self._make_sec_label("MANGA")
                lay.addWidget(self.lbl_sec_manga)
                added_manga_hdr = True

            btn = QtWidgets.QToolButton(self)
            btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextUnderIcon)
            btn.setIconSize(QtCore.QSize(16, 16))
            btn.setFixedSize(75, 34)
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, t=tid: self.toolSelected.emit(t))
            self.buttons[tid] = btn
            lay.addWidget(btn)

        # Action button for Manga Focus/Speed Lines & Panel Frames Generator
        self.btn_manga_fx = QtWidgets.QToolButton(self)
        self.btn_manga_fx.setToolButtonStyle(QtCore.Qt.ToolButtonTextUnderIcon)
        self.btn_manga_fx.setIcon(make_tool_icon("manga_fx", active=False))
        self.btn_manga_fx.setIconSize(QtCore.QSize(16, 16))
        self.btn_manga_fx.setFixedSize(75, 34)
        self.btn_manga_fx.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_manga_fx.setStyleSheet(
            "QToolButton { background-color: #222536; color: #C5D2EC; "
            "border: 1px solid #353F5B; border-radius: 6px; font-size: 10px; padding-top: 2px; }"
            "QToolButton:hover { background-color: #2E3550; color: #FFFFFF; border-color: #5C7AE0; }"
        )
        self.btn_manga_fx.clicked.connect(self.mangaFXClicked.emit)
        lay.addWidget(self.btn_manga_fx)

        lay.addStretch(1)

        swatch_box = QtWidgets.QFrame(self)
        swatch_box.setStyleSheet(
            "QFrame { background-color: #21252E; border: 1px solid #2E3442; border-radius: 6px; }"
        )
        sw_lay = QtWidgets.QVBoxLayout(swatch_box)
        sw_lay.setContentsMargins(5, 5, 5, 5)
        sw_lay.setSpacing(4)

        chips_row = QtWidgets.QHBoxLayout()
        chips_row.setSpacing(4)
        self.fg_chip = QtWidgets.QFrame()
        self.fg_chip.setFixedSize(30, 20)
        self.bg_chip = QtWidgets.QFrame()
        self.bg_chip.setFixedSize(30, 20)
        self.set_swatch_colors(QtGui.QColor("#141518"), QtGui.QColor("#FFFFFF"))
        chips_row.addWidget(self.fg_chip)
        chips_row.addWidget(self.bg_chip)
        sw_lay.addLayout(chips_row)

        self.btn_reset_ink = QtWidgets.QPushButton("Ink B/W")
        self.btn_reset_ink.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_reset_ink.setStyleSheet(
            "QPushButton { background-color: #2A2F3B; color: #CFD7E6; border: none; "
            "border-radius: 3px; padding: 2px; font-size: 10px; }"
            "QPushButton:hover { background-color: #384152; color: #FFFFFF; }"
        )
        self.btn_reset_ink.clicked.connect(self.resetInkClicked.emit)
        sw_lay.addWidget(self.btn_reset_ink)

        self.btn_swap = QtWidgets.QPushButton("Swap")
        self.btn_swap.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_swap.setStyleSheet(
            "QPushButton { background-color: #2A2F3B; color: #CFD7E6; border: none; "
            "border-radius: 3px; padding: 2px; font-size: 10px; }"
            "QPushButton:hover { background-color: #384152; color: #FFFFFF; }"
        )
        self.btn_swap.clicked.connect(self.swapColorClicked.emit)
        sw_lay.addWidget(self.btn_swap)

        lay.addWidget(swatch_box)
        self.set_active_tool("gpen")

    def _make_sec_label(self, txt):
        lbl = QtWidgets.QLabel(txt)
        lbl.setAlignment(QtCore.Qt.AlignCenter)
        lbl.setStyleSheet(
            "color: #6F7C91; font-size: 9px; font-weight: bold; "
            "letter-spacing: 0.8px; padding: 2px 0px; border: none;"
        )
        return lbl

    def set_swatch_colors(self, fg_qcolor, bg_qcolor):
        self.fg_chip.setStyleSheet(
            f"background-color: {fg_qcolor.name()}; border: 1px solid #8A96AA; border-radius: 3px;"
        )
        self.bg_chip.setStyleSheet(
            f"background-color: {bg_qcolor.name()}; border: 1px solid #4A5262; border-radius: 3px;"
        )

    def set_active_tool(self, tool_id, lasso_fill=False, select_lasso=False, wand_layer=False):
        self._active_tool = tool_id
        self._lasso_fill_mode = lasso_fill
        self._select_lasso_mode = select_lasso
        self._wand_layer_mode = bool(wand_layer)
        for tid, btn in self.buttons.items():
            is_act = tid == tool_id
            btn.setIcon(make_tool_icon(tid, active=is_act))
            if is_act:
                btn.setStyleSheet(
                    "QToolButton { background-color: #213D61; color: #F5F8FF; "
                    "border: 1px solid #4BA3F7; border-left: 3px solid #67BAFF; "
                    "border-radius: 6px; font-size: 10px; font-weight: bold; padding-top: 2px; }"
                )
            else:
                btn.setStyleSheet(
                    "QToolButton { background-color: #20242D; color: #A6B0C2; "
                    "border: 1px solid #282D38; border-radius: 6px; font-size: 10px; padding-top: 2px; }"
                    "QToolButton:hover { background-color: #292F3B; color: #E2E8F4; border-color: #3C4658; }"
                )
        self._update_fill_label()

    def _update_fill_label(self):
        s = STRINGS[self._lang]
        if "fill" in self.buttons:
            key = "tool_lasso_fill" if self._lasso_fill_mode else "tool_fill"
            self.buttons["fill"].setText(s[key])
        if "select" in self.buttons:
            skey = "tool_lasso_select" if self._select_lasso_mode else "tool_select"
            self.buttons["select"].setText(s[skey])
        if "wand" in self.buttons:
            wkey = "tool_wand_layer" if self._wand_layer_mode else "tool_wand"
            self.buttons["wand"].setText(s[wkey])

    def retranslate(self, lang):
        self._lang = lang
        s = STRINGS[lang]
        self.lbl_sec_ink.setText(s["sec_ink"])
        self.lbl_sec_render.setText(s["sec_render"])
        self.lbl_sec_manga.setText(s["sec_manga"])
        for _, tid, label_key, tip_key in self.TOOL_SPECS:
            self.buttons[tid].setText(s[label_key])
            self.buttons[tid].setToolTip(s[tip_key])
        self._update_fill_label()
        self.btn_manga_fx.setText(s["tool_manga_fx"])
        self.btn_manga_fx.setToolTip(s["tool_manga_fx_tip"])
        self.btn_reset_ink.setText(s["reset_ink"])
        self.btn_swap.setText(s["swap_color"])


class MRLayerListWidget(QtWidgets.QListWidget):
    """Custom layer list widget supporting smooth drag-to-reorder with a cyan drop indicator
    without using Qt's destructive InternalMove on custom setItemWidget cards."""

    layerRowDropped = QtCore.pyqtSignal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._press_pos = None
        self._drag_src_row = -1
        self._drop_target_row = -1
        self._dragging_row = False

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and event.pos().x() >= 28:
            idx = self.indexAt(event.pos())
            if idx.isValid():
                self._press_pos = QtCore.QPoint(event.pos())
                self._drag_src_row = idx.row()
                self._drop_target_row = idx.row()
                self._dragging_row = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self._press_pos is not None
            and self._drag_src_row >= 0
            and (event.buttons() & QtCore.Qt.LeftButton)
        ):
            if not self._dragging_row:
                if (event.pos() - self._press_pos).manhattanLength() >= 8:
                    self._dragging_row = True
                    self.viewport().setCursor(QtCore.Qt.ClosedHandCursor)
            if self._dragging_row:
                n = self.count()
                target = n - 1
                for r in range(n):
                    rect = self.visualItemRect(self.item(r))
                    if event.pos().y() < rect.center().y():
                        target = r
                        break
                # Keep bottom locked Paper row anchored at count()-1
                if n > 1 and target >= n - 1:
                    target = n - 2
                self._drop_target_row = max(0, target)
                self.viewport().update()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        was_drag = self._dragging_row
        src = self._drag_src_row
        dst = self._drop_target_row
        self._press_pos = None
        self._drag_src_row = -1
        self._drop_target_row = -1
        self._dragging_row = False
        self.viewport().unsetCursor()
        self.viewport().update()
        super().mouseReleaseEvent(event)
        if was_drag and src >= 0 and dst >= 0 and src != dst:
            self.layerRowDropped.emit(src, dst)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._dragging_row and 0 <= self._drop_target_row < self.count():
            it = self.item(self._drop_target_row)
            r = self.visualItemRect(it)
            y = r.top() if self._drop_target_row <= self._drag_src_row else r.bottom()
            y = max(3, min(self.viewport().height() - 4, y))
            p = QtGui.QPainter(self.viewport())
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setPen(QtGui.QPen(QtGui.QColor("#48B5FF"), 2.4))
            p.drawLine(8, y, self.viewport().width() - 8, y)
            p.setBrush(QtGui.QColor("#48B5FF"))
            p.setPen(QtCore.Qt.NoPen)
            p.drawEllipse(QtCore.QPointF(10.0, float(y)), 3.5, 3.5)
            p.end()


class MRLayerControl(QtWidgets.QFrame):
    addLayerRequested = QtCore.pyqtSignal(str)
    extractLineartClicked = QtCore.pyqtSignal()
    layerHSLClicked = QtCore.pyqtSignal()
    duplicateClicked = QtCore.pyqtSignal()
    renameClicked = QtCore.pyqtSignal()
    deleteClicked = QtCore.pyqtSignal()
    soloToggled = QtCore.pyqtSignal(bool)
    selectDisplayRow = QtCore.pyqtSignal(int)
    toggleVisDisplayRow = QtCore.pyqtSignal(int)
    reorderDisplayRow = QtCore.pyqtSignal(int, int)
    blendModeChanged = QtCore.pyqtSignal(str)
    alphaLockToggled = QtCore.pyqtSignal(bool)
    clipAlphaToggled = QtCore.pyqtSignal(bool)
    layerOpacityChanged = QtCore.pyqtSignal(int)
    moveLayer = QtCore.pyqtSignal(int)
    mergeDownClicked = QtCore.pyqtSignal()
    combineVisibleClicked = QtCore.pyqtSignal()
    flattenAllClicked = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lang = "en"
        self._updating = False
        self.setStyleSheet(
            "QFrame#MRLayerControl { background-color: #1A1D24; border-left: 1px solid #101217; border-top: 1px solid #101217; }"
        )
        self.setObjectName("MRLayerControl")

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(9, 8, 9, 8)
        lay.setSpacing(6)

        # 1. Header + Solo ("Draw Separately") pill
        hdr_row = QtWidgets.QHBoxLayout()
        hdr_row.setSpacing(4)
        self.hdr_lbl = QtWidgets.QLabel("LAYER CONTROL")
        self.hdr_lbl.setStyleSheet(
            "color: #8CA0BE; font-size: 10px; font-weight: bold; letter-spacing: 0.6px; border: none;"
        )
        hdr_row.addWidget(self.hdr_lbl, 1)

        self.btn_solo = QtWidgets.QPushButton("Solo View")
        self.btn_solo.setCheckable(True)
        self.btn_solo.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_solo.setStyleSheet(
            "QPushButton { background-color: #242934; color: #BAC5D8; border: 1px solid #374050; "
            "border-radius: 4px; padding: 3px 8px; font-size: 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #2F3747; color: #FFFFFF; }"
            "QPushButton:checked { background-color: #8A5A24; color: #FFF8EC; border: 1px solid #E2A24F; }"
        )
        self.btn_solo.toggled.connect(self._on_solo_toggled)
        hdr_row.addWidget(self.btn_solo)
        lay.addLayout(hdr_row)

        # 2. Prominent + Add Layer |▾ / Copy / Rename / Delete row
        crud_row = QtWidgets.QHBoxLayout()
        crud_row.setSpacing(3)

        add_wrap = QtWidgets.QHBoxLayout()
        add_wrap.setSpacing(1)
        self.btn_add = QtWidgets.QPushButton("+ Add Layer")
        self.btn_add.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_add.setStyleSheet(
            "QPushButton { background-color: #20568F; color: #F5F8FF; border: 1px solid #4592E0; "
            "border-top-left-radius: 5px; border-bottom-left-radius: 5px; "
            "padding: 5px 8px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background-color: #2A6AB0; }"
        )
        self.btn_add.clicked.connect(lambda: self.addLayerRequested.emit("normal"))

        self.btn_add_menu = QtWidgets.QToolButton()
        self.btn_add_menu.setText("▾")
        self.btn_add_menu.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.btn_add_menu.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_add_menu.setStyleSheet(
            "QToolButton { background-color: #1B4A7C; color: #E8F0FC; border: 1px solid #4592E0; "
            "border-top-right-radius: 5px; border-bottom-right-radius: 5px; padding: 4px 4px; font-size: 10px; }"
            "QToolButton:hover { background-color: #2A6AB0; }"
            "QToolButton::menu-indicator { image: none; width: 0px; }"
        )
        self.add_menu = QtWidgets.QMenu(self)
        self.act_add_normal = self.add_menu.addAction("Normal", lambda: self.addLayerRequested.emit("normal"))
        self.act_add_ink = self.add_menu.addAction("Lineart", lambda: self.addLayerRequested.emit("ink"))
        self.act_add_base = self.add_menu.addAction("Base Color", lambda: self.addLayerRequested.emit("base"))
        self.act_add_shadow = self.add_menu.addAction("Shadow", lambda: self.addLayerRequested.emit("shadow"))
        self.act_add_glow = self.add_menu.addAction("Glow", lambda: self.addLayerRequested.emit("glow"))
        self.add_menu.addSeparator()
        self.act_extract_ink = self.add_menu.addAction("Extract Lineart", self.extractLineartClicked.emit)
        self.act_layer_hsl = self.add_menu.addAction("Layer HSL (Ctrl+U)", self.layerHSLClicked.emit)
        self.btn_add_menu.setMenu(self.add_menu)

        add_wrap.addWidget(self.btn_add)
        add_wrap.addWidget(self.btn_add_menu)
        crud_row.addLayout(add_wrap, 1)

        self.btn_dup = self._make_small_btn(self.duplicateClicked.emit)
        self.btn_ren = self._make_small_btn(self.renameClicked.emit)
        self.btn_del = self._make_small_btn(self.deleteClicked.emit, danger=True)
        crud_row.addWidget(self.btn_dup)
        crud_row.addWidget(self.btn_ren)
        crud_row.addWidget(self.btn_del)
        lay.addLayout(crud_row)

        # 3. Scrollable Visual Layer Cards List (supports direct drag-and-drop row reordering!)
        self.list_widget = MRLayerListWidget()
        self.list_widget.setStyleSheet(
            "QListWidget { background-color: #13161C; border: 1px solid #282E3A; "
            "border-radius: 6px; padding: 3px; outline: none; }"
            "QListWidget::item { background-color: #1B1F27; border: 1px solid #242934; "
            "border-radius: 5px; margin-bottom: 3px; padding: 0px; }"
            "QListWidget::item:hover { background-color: #222733; }"
            "QListWidget::item:selected { background-color: #223B5B; border: 1px solid #4CA3F5; }"
        )
        self.list_widget.currentRowChanged.connect(self._on_row_selected)
        self.list_widget.itemDoubleClicked.connect(lambda _: self.renameClicked.emit())
        self.list_widget.layerRowDropped.connect(self.reorderDisplayRow.emit)
        lay.addWidget(self.list_widget, 1)

        # 4. Blend mode + Lock α + Clip α + Up/Down row
        ctrl_row = QtWidgets.QHBoxLayout()
        ctrl_row.setSpacing(4)
        self.cmb_blend = QtWidgets.QComboBox()
        for mode_id, key, _ in BLEND_MODES:
            self.cmb_blend.addItem(STRINGS["en"][key], mode_id)
        self.cmb_blend.currentIndexChanged.connect(self._on_blend_changed)
        ctrl_row.addWidget(self.cmb_blend, 1)

        self.btn_alpha_lock = self._make_pill_toggle(self.alphaLockToggled)
        self.btn_clip_alpha = self._make_pill_toggle(self.clipAlphaToggled)
        self.btn_up = self._make_small_btn(lambda: self.moveLayer.emit(1))
        self.btn_down = self._make_small_btn(lambda: self.moveLayer.emit(-1))
        ctrl_row.addWidget(self.btn_alpha_lock)
        ctrl_row.addWidget(self.btn_clip_alpha)
        ctrl_row.addWidget(self.btn_up)
        ctrl_row.addWidget(self.btn_down)
        lay.addLayout(ctrl_row)

        op_row = QtWidgets.QHBoxLayout()
        op_row.setSpacing(6)
        self.lbl_layer_op = QtWidgets.QLabel("Opacity")
        self.lbl_layer_op.setStyleSheet("color: #96A1B3; font-size: 10px; border: none;")
        self.slider_layer_op = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider_layer_op.setRange(0, 100)
        self.slider_layer_op.setValue(100)
        self.lbl_layer_op_val = QtWidgets.QLabel("100%")
        self.lbl_layer_op_val.setFixedWidth(34)
        self.lbl_layer_op_val.setStyleSheet("color: #DCE3F0; font-size: 10px; border: none;")
        self.slider_layer_op.valueChanged.connect(self._on_layer_op_changed)
        op_row.addWidget(self.lbl_layer_op)
        op_row.addWidget(self.slider_layer_op, 1)
        op_row.addWidget(self.lbl_layer_op_val)
        lay.addLayout(op_row)

        # 5. Dedicated "Combine Separate Layers to Picture" Box
        combine_box = QtWidgets.QFrame(self)
        combine_box.setStyleSheet(
            "QFrame { background-color: #1F242E; border: 1px solid #303949; border-radius: 6px; }"
        )
        c_lay = QtWidgets.QVBoxLayout(combine_box)
        c_lay.setContentsMargins(6, 5, 6, 6)
        c_lay.setSpacing(4)

        self.lbl_combine = QtWidgets.QLabel("COMBINE SEPARATE LAYERS TO PICTURE")
        self.lbl_combine.setStyleSheet(
            "color: #8CA3C4; font-size: 9px; font-weight: bold; letter-spacing: 0.5px; border: none;"
        )
        c_lay.addWidget(self.lbl_combine)

        c_btns = QtWidgets.QHBoxLayout()
        c_btns.setSpacing(4)
        self.btn_merge_down = self._make_small_btn(self.mergeDownClicked.emit)
        self.btn_combine_vis = QtWidgets.QPushButton("Combine Visible")
        self.btn_combine_vis.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_combine_vis.setStyleSheet(
            "QPushButton { background-color: #245C56; color: #EEFCF9; border: 1px solid #44968C; "
            "border-radius: 4px; padding: 5px 8px; font-size: 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #2F756E; color: #FFFFFF; }"
        )
        self.btn_combine_vis.clicked.connect(self.combineVisibleClicked.emit)
        self.btn_flatten = self._make_small_btn(self.flattenAllClicked.emit)
        c_btns.addWidget(self.btn_merge_down)
        c_btns.addWidget(self.btn_combine_vis, 1)
        c_btns.addWidget(self.btn_flatten)
        c_lay.addLayout(c_btns)
        lay.addWidget(combine_box)

    def _make_pill_toggle(self, sig):
        b = QtWidgets.QPushButton()
        b.setCheckable(True)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setStyleSheet(
            "QPushButton { background-color: #242832; color: #9DA7B8; border: 1px solid #333A46; "
            "border-radius: 4px; padding: 3px 5px; font-size: 10px; }"
            "QPushButton:checked { background-color: #275180; color: #FFFFFF; border-color: #4EA1F5; }"
        )
        b.toggled.connect(sig.emit)
        return b

    def _make_small_btn(self, cb, danger=False):
        b = QtWidgets.QPushButton()
        b.setCursor(QtCore.Qt.PointingHandCursor)
        if danger:
            b.setStyleSheet(
                "QPushButton { background-color: #362226; color: #F2C6CC; border: 1px solid #5C333A; "
                "border-radius: 4px; padding: 4px 7px; font-size: 10px; font-weight: bold; }"
                "QPushButton:hover { background-color: #7A2E37; color: #FFFFFF; border-color: #B84B58; }"
            )
        else:
            b.setStyleSheet(
                "QPushButton { background-color: #242832; color: #CED6E4; border: 1px solid #323946; "
                "border-radius: 4px; padding: 4px 7px; font-size: 10px; }"
                "QPushButton:hover { background-color: #323A4A; color: #FFFFFF; }"
            )
        b.clicked.connect(lambda _=False: cb())
        return b

    def _on_solo_toggled(self, checked):
        s = STRINGS[self._lang]
        self.btn_solo.setText(s["solo_on"] if checked else s["solo_off"])
        if not self._updating:
            self.soloToggled.emit(checked)

    def _on_blend_changed(self, idx):
        if not self._updating and idx >= 0:
            mode_id = self.cmb_blend.itemData(idx)
            if mode_id:
                self.blendModeChanged.emit(str(mode_id))

    def _on_layer_op_changed(self, val):
        self.lbl_layer_op_val.setText(f"{val}%")
        if not self._updating:
            self.layerOpacityChanged.emit(val)

    def _on_row_selected(self, row):
        if not self._updating and row >= 0:
            self.selectDisplayRow.emit(row)

    def populate_from_document(self, doc):
        if doc is None:
            self.list_widget.clear()
            return
        self._updating = True
        try:
            s = STRINGS[self._lang]
            self.btn_solo.setChecked(doc.solo_active)
            self.btn_solo.setText(s["solo_on"] if doc.solo_active else s["solo_off"])

            self.list_widget.clear()
            badge_map = {m: b for m, _, b in BLEND_MODES}
            # Display top -> bottom (reverse of doc.layers)
            display_layers = list(reversed(doc.layers))
            active_display_row = len(doc.layers) - 1 - doc.active_index

            for row_idx, lyr in enumerate(display_layers):
                item = QtWidgets.QListWidgetItem(self.list_widget)
                item.setSizeHint(QtCore.QSize(230, 38))

                row_w = QtWidgets.QWidget()
                row_w.setStyleSheet("background: transparent; border: none;")
                rlay = QtWidgets.QHBoxLayout(row_w)
                rlay.setContentsMargins(5, 3, 6, 3)
                rlay.setSpacing(6)

                vis_btn = QtWidgets.QToolButton()
                vis_btn.setText("👁" if lyr.visible else "—")
                vis_btn.setFixedWidth(22)
                vis_btn.setCursor(QtCore.Qt.PointingHandCursor)
                vis_bg = "#213854" if lyr.visible else "#1E222A"
                vis_col = "#7CC0FF" if lyr.visible else "#5A6274"
                vis_btn.setStyleSheet(
                    f"QToolButton {{ color: {vis_col}; background-color: {vis_bg}; "
                    f"border: 1px solid #2F394A; border-radius: 4px; font-size: 11px; padding: 2px; }}"
                )
                vis_btn.clicked.connect(lambda _=False, r=row_idx: self.toggleVisDisplayRow.emit(r))
                rlay.addWidget(vis_btn)

                thumb_lbl = QtWidgets.QLabel()
                thumb_lbl.setFixedSize(30, 30)
                thumb_lbl.setPixmap(make_layer_thumb_pixmap(lyr.thumbnail(30)))
                rlay.addWidget(thumb_lbl)

                name_lbl = QtWidgets.QLabel(lyr.name)
                text_col = "#F0F4FC" if lyr.visible else "#6E7789"
                weight = "bold" if row_idx == active_display_row else "normal"
                name_lbl.setStyleSheet(
                    f"color: {text_col}; font-size: 11px; font-weight: {weight}; background: transparent;"
                )
                rlay.addWidget(name_lbl, 1)

                badge_txt = badge_map.get(lyr.blend_mode, "")
                if isinstance(getattr(lyr, "bubble_meta", None), dict):
                    badge_txt = (badge_txt + " 💬").strip()
                if lyr.alpha_locked or lyr.clip_alpha:
                    badge_txt = (badge_txt + " α").strip()
                if lyr.locked:
                    badge_txt = (badge_txt + " 🔒").strip()
                if badge_txt:
                    b_lbl = QtWidgets.QLabel(badge_txt)
                    b_lbl.setStyleSheet(
                        "color: #9EC2F2; background-color: #212C3E; border-radius: 3px; "
                        "padding: 1px 4px; font-size: 9px; font-weight: bold;"
                    )
                    rlay.addWidget(b_lbl)

                op_pct = int(round(lyr.opacity * 100))
                op_lbl = QtWidgets.QLabel(f"{op_pct}%")
                op_lbl.setStyleSheet("color: #8892A4; font-size: 10px; background: transparent;")
                rlay.addWidget(op_lbl)

                self.list_widget.setItemWidget(item, row_w)

            if 0 <= active_display_row < len(display_layers):
                self.list_widget.setCurrentRow(active_display_row)
                act = display_layers[active_display_row]
                b_idx = self.cmb_blend.findData(act.blend_mode)
                if b_idx >= 0:
                    self.cmb_blend.setCurrentIndex(b_idx)
                self.btn_alpha_lock.setChecked(act.alpha_locked)
                self.btn_clip_alpha.setChecked(act.clip_alpha)
                self.btn_del.setEnabled((not act.locked) and len(display_layers) > 1)
                if not self.slider_layer_op.isSliderDown():
                    pct = int(round(act.opacity * 100))
                    self.slider_layer_op.setValue(pct)
                    self.lbl_layer_op_val.setText(f"{pct}%")
        finally:
            self._updating = False

    def retranslate(self, lang):
        self._lang = lang
        s = STRINGS[lang]
        self.hdr_lbl.setText(s["panel_layers"])
        self.btn_solo.setText(s["solo_on"] if self.btn_solo.isChecked() else s["solo_off"])
        self.btn_solo.setToolTip(s["solo_tip"])
        self.btn_add.setText(s["btn_add_layer"])
        self.btn_add.setToolTip(s["btn_add_layer_tip"])
        self.btn_add_menu.setToolTip(s["btn_add_type_tip"])
        self.act_add_normal.setText(s["menu_add_normal"])
        self.act_add_ink.setText(s["menu_add_ink"])
        self.act_add_base.setText(s["menu_add_base"])
        self.act_add_shadow.setText(s["menu_add_shadow"])
        self.act_add_glow.setText(s["menu_add_glow"])
        self.act_extract_ink.setText(s["menu_extract_ink"])
        self.act_layer_hsl.setText("🎨 " + s["dlg_hsl_title"])

        self.btn_dup.setText(s["btn_dup_layer"])
        self.btn_dup.setToolTip(s["btn_dup_tip"])
        self.btn_ren.setText(s["btn_ren_layer"])
        self.btn_ren.setToolTip(s["btn_ren_tip"])
        self.btn_del.setText(s["btn_del_layer"])
        self.btn_del.setToolTip(s["btn_del_tip"])

        self._updating = True
        try:
            for i, (_, key, _) in enumerate(BLEND_MODES):
                if i < self.cmb_blend.count():
                    self.cmb_blend.setItemText(i, s[key])
        finally:
            self._updating = False

        self.btn_alpha_lock.setText(s["alpha_lock"])
        self.btn_alpha_lock.setToolTip(s["alpha_lock_tip"])
        self.btn_clip_alpha.setText(s["clip_alpha"])
        self.btn_clip_alpha.setToolTip(s["clip_alpha_tip"])
        self.lbl_layer_op.setText(s["layer_opacity"])
        self.btn_up.setText(s["btn_up"])
        self.btn_up.setToolTip(s["btn_up_tip"])
        self.btn_down.setText(s["btn_down"])
        self.btn_down.setToolTip(s["btn_down_tip"])
        self.lbl_combine.setText(s["sec_combine"])
        self.btn_merge_down.setText(s["btn_merge_down"])
        self.btn_merge_down.setToolTip(s["btn_merge_down_tip"])
        self.btn_combine_vis.setText(s["btn_combine_vis"])
        self.btn_combine_vis.setToolTip(s["btn_combine_vis_tip"])
        self.btn_flatten.setText(s["btn_flatten"])
        self.btn_flatten.setToolTip(s["btn_flatten_tip"])


class MRNewCanvasDialog(QtWidgets.QDialog):
    PRESETS = [
        ("preset_manga", 1500, 2100),
        ("preset_illust", 1800, 2400),
        ("preset_wide", 2400, 1600),
        ("preset_xhs_34", 1620, 2160),
        ("preset_webtoon", 1080, 3840),
        ("preset_square", 2000, 2000),
    ]

    def __init__(self, lang="en", parent=None):
        super().__init__(parent)
        s = STRINGS[lang]
        self.setWindowTitle(s["dlg_new_title"])
        self.setFixedWidth(400)
        self.setStyleSheet(
            "QDialog { background-color: #1B1E26; color: #E5ECF6; }"
            "QRadioButton { color: #DCE3F0; font-size: 12px; padding: 4px; }"
            "QSpinBox { background-color: #12151C; color: #F0F5FF; border: 1px solid #354155; "
            "border-radius: 4px; padding: 4px 6px; font-size: 11px; font-weight: bold; }"
            "QPushButton { background-color: #29303D; color: #E5ECF6; border: 1px solid #3A4456; "
            "border-radius: 5px; padding: 6px 14px; font-size: 11px; }"
            "QPushButton#primary { background-color: #1F578F; border-color: #4696E6; font-weight: bold; }"
        )
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(7)

        self.radios = []
        for idx, (key, w, h) in enumerate(self.PRESETS):
            rb = QtWidgets.QRadioButton(s[key])
            if idx == 0:
                rb.setChecked(True)
            rb.toggled.connect(lambda checked, pw=w, ph=h: self._on_preset_toggled(checked, pw, ph))
            self.radios.append((rb, w, h))
            lay.addWidget(rb)

        wh_row = QtWidgets.QHBoxLayout()
        wh_row.setSpacing(6)
        lbl_wh = QtWidgets.QLabel(s["dlg_new_custom_wh"])
        lbl_wh.setStyleSheet("color: #9FB2CE; font-size: 11px; font-weight: bold;")
        self.spin_w = QtWidgets.QSpinBox()
        self.spin_w.setRange(128, 8192)
        self.spin_w.setSingleStep(60)
        self.spin_w.setValue(1500)
        lbl_x = QtWidgets.QLabel("×")
        lbl_x.setStyleSheet("color: #8CA0BE; font-size: 12px; font-weight: bold;")
        self.spin_h = QtWidgets.QSpinBox()
        self.spin_h.setRange(128, 8192)
        self.spin_h.setSingleStep(60)
        self.spin_h.setValue(2100)
        wh_row.addWidget(lbl_wh)
        wh_row.addWidget(self.spin_w, 1)
        wh_row.addWidget(lbl_x)
        wh_row.addWidget(self.spin_h, 1)
        lay.addLayout(wh_row)

        btns = QtWidgets.QHBoxLayout()
        btns.addStretch(1)
        b_cancel = QtWidgets.QPushButton(s["dlg_cancel"])
        b_ok = QtWidgets.QPushButton(s["dlg_create"])
        b_ok.setObjectName("primary")
        b_cancel.clicked.connect(self.reject)
        b_ok.clicked.connect(self.accept)
        btns.addWidget(b_cancel)
        btns.addWidget(b_ok)
        lay.addLayout(btns)

    def _on_preset_toggled(self, checked, w, h):
        if checked:
            self.spin_w.setValue(int(w))
            self.spin_h.setValue(int(h))

    def selected_dimensions(self):
        return int(self.spin_w.value()), int(self.spin_h.value())


class MRMinimalSplash(QtWidgets.QWidget):
    """Frameless translucent obsidian-dark Antigravity-style 'MR' startup screen."""

    def __init__(self):
        super().__init__(
            None,
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.SplashScreen,
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setFixedSize(560, 340)

        screen = QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(geo.center() - self.rect().center())

        self._phase = 0.0
        self._badge = make_mr_badge_pixmap(112)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self):
        self._phase = (self._phase + 0.025) % 1.0
        self.update()

    def paintEvent(self, event):
        import math
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)

        card = QtCore.QRectF(2.0, 2.0, self.width() - 4.0, self.height() - 4.0)
        bg = QtGui.QLinearGradient(0, 0, 0, self.height())
        bg.setColorAt(0.0, QtGui.QColor("#11151F"))
        bg.setColorAt(1.0, QtGui.QColor("#0A0D13"))
        p.setBrush(QtGui.QBrush(bg))
        p.setPen(QtGui.QPen(QtGui.QColor("#222B3C"), 1.5))
        p.drawRoundedRect(card, 18.0, 18.0)

        cx = self.width() / 2.0
        cy = self.height() * 0.45
        glow = QtGui.QRadialGradient(cx, cy, 165.0)
        glow.setColorAt(0.0, QtGui.QColor(53, 173, 255, 34))
        glow.setColorAt(1.0, QtGui.QColor(53, 173, 255, 0))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(glow))
        p.drawEllipse(QtCore.QPointF(cx, cy), 165.0, 165.0)

        p.drawPixmap(int(cx - 56), int(cy - 56), self._badge)

        # Whisper-thin cyan shimmer progress bar
        track_w = 116.0
        seg_w = 44.0
        tx = cx - track_w / 2.0
        ty = cy + 78.0
        p.setBrush(QtGui.QColor("#1B2333"))
        p.drawRoundedRect(QtCore.QRectF(tx, ty, track_w, 3.5), 1.75, 1.75)

        pos = 0.5 - 0.5 * math.cos(self._phase * 2.0 * math.pi)
        sx = tx + (track_w - seg_w) * pos
        p.setBrush(QtGui.QColor("#35ADFF"))
        p.drawRoundedRect(QtCore.QRectF(sx, ty, seg_w, 3.5), 1.75, 1.75)
        p.end()

    def fade_and_close(self, on_done=None):
        self._anim = QtCore.QPropertyAnimation(self, b"windowOpacity")
        self._anim.setDuration(240)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)

        def _finish():
            self._timer.stop()
            self.close()
            if on_done:
                on_done()

        self._anim.finished.connect(_finish)
        self._anim.start()


class MRDrawBottomBar(QtWidgets.QFrame):
    """Sleek canvas bottom control bar for Free Rotation, Symmetry Rulers, Selection Actions & Zoom."""

    rotationChanged = QtCore.pyqtSignal(float)
    stepRotationRequested = QtCore.pyqtSignal(float)
    resetRotationRequested = QtCore.pyqtSignal()
    symmetryModeChanged = QtCore.pyqtSignal(str)
    perspectiveModeChanged = QtCore.pyqtSignal(str)
    expandSelectionClicked = QtCore.pyqtSignal()
    shrinkSelectionClicked = QtCore.pyqtSignal()
    invertSelectionClicked = QtCore.pyqtSignal()
    deleteSelectionClicked = QtCore.pyqtSignal()
    clearSelectionClicked = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(34)
        self.setStyleSheet(
            "QFrame#MRDrawBottomBar { background-color: #191C23; border-top: 1px solid #0F1116; }"
        )
        self.setObjectName("MRDrawBottomBar")
        self._lang = "zh"
        self._sym_mode = "none"

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(6)

        btn_css = (
            "QPushButton { background-color: #232732; color: #CFD8E8; border: 1px solid #323949; "
            "border-radius: 4px; padding: 3px 7px; font-size: 10px; }"
            "QPushButton:hover { background-color: #2E3647; color: #FFFFFF; border-color: #4D6287; }"
            "QPushButton:disabled { background-color: #1C1F27; color: #545D6E; border-color: #252933; }"
        )
        seg_css = (
            "QPushButton { background-color: #232732; color: #A6B2C7; border: 1px solid #303747; "
            "border-radius: 4px; padding: 3px 8px; font-size: 10px; }"
            "QPushButton:hover { background-color: #2C3344; color: #EAF1FF; }"
            "QPushButton:checked { background-color: #1A4E6E; color: #FFFFFF; "
            "border-color: #4BC5F5; font-weight: bold; }"
        )

        # --- Canvas Free Rotation Controls ---
        self.lbl_rot = QtWidgets.QLabel("旋转")
        self.lbl_rot.setStyleSheet("color: #8E99AD; font-size: 10px; font-weight: bold; border: none;")
        lay.addWidget(self.lbl_rot)

        self.btn_rot_ccw = QtWidgets.QPushButton("↺-15°")
        self.btn_rot_ccw.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_rot_ccw.setStyleSheet(btn_css)
        self.btn_rot_ccw.clicked.connect(lambda: self.stepRotationRequested.emit(-15.0))
        lay.addWidget(self.btn_rot_ccw)

        self.slider_rot = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider_rot.setRange(-180, 180)
        self.slider_rot.setValue(0)
        self.slider_rot.setFixedWidth(96)
        self.slider_rot.valueChanged.connect(self._on_rot_slider)
        lay.addWidget(self.slider_rot)

        self.lbl_rot_val = QtWidgets.QLabel("0°")
        self.lbl_rot_val.setFixedWidth(34)
        self.lbl_rot_val.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_rot_val.setStyleSheet("color: #79C7FF; font-size: 10px; font-weight: bold; border: none;")
        lay.addWidget(self.lbl_rot_val)

        self.btn_rot_cw = QtWidgets.QPushButton("↻+15°")
        self.btn_rot_cw.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_rot_cw.setStyleSheet(btn_css)
        self.btn_rot_cw.clicked.connect(lambda: self.stepRotationRequested.emit(15.0))
        lay.addWidget(self.btn_rot_cw)

        self.btn_rot_reset = QtWidgets.QPushButton("0° 回正")
        self.btn_rot_reset.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_rot_reset.setStyleSheet(btn_css)
        self.btn_rot_reset.clicked.connect(self.resetRotationRequested.emit)
        lay.addWidget(self.btn_rot_reset)

        lay.addWidget(self._vsep())

        # --- Symmetry Rulers (Off | Vertical Mirror | 6-Way Radial) ---
        self.lbl_sym = QtWidgets.QLabel("对称尺")
        self.lbl_sym.setStyleSheet("color: #8E99AD; font-size: 10px; font-weight: bold; border: none;")
        lay.addWidget(self.lbl_sym)

        self._sym_group = QtWidgets.QButtonGroup(self)
        self._sym_group.setExclusive(True)
        self.btn_sym_off = QtWidgets.QPushButton("关")
        self.btn_sym_vert = QtWidgets.QPushButton("┆ 垂直")
        self.btn_sym_rad6 = QtWidgets.QPushButton("✦ 6瓣")
        for btn, mode in ((self.btn_sym_off, "none"), (self.btn_sym_vert, "vertical"), (self.btn_sym_rad6, "radial6")):
            btn.setCheckable(True)
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            btn.setStyleSheet(seg_css)
            self._sym_group.addButton(btn)
            btn.clicked.connect(lambda _=False, m=mode: self._emit_sym(m))
            lay.addWidget(btn)
        self.btn_sym_off.setChecked(True)

        lay.addWidget(self._vsep())

        # --- Perspective Ruler (Off | 1-Point | 2-Point) ---
        self.lbl_persp = QtWidgets.QLabel("透视尺")
        self.lbl_persp.setStyleSheet("color: #8E99AD; font-size: 10px; font-weight: bold; border: none;")
        lay.addWidget(self.lbl_persp)

        self.cmb_persp = QtWidgets.QComboBox(self)
        self.cmb_persp.setFixedWidth(74)
        self.cmb_persp.setStyleSheet(
            "QComboBox { background-color: #232732; color: #F5D07A; border: 1px solid #363E50; "
            "border-radius: 4px; padding: 2px 6px; font-size: 10px; font-weight: bold; }"
            "QComboBox::drop-down { border: none; width: 16px; }"
            "QComboBox QAbstractItemView { background-color: #20242E; color: #E4ECF7; "
            "selection-background-color: #29527A; border: 1px solid #3A4356; }"
        )
        for pid, lbl in (("none", "关"), ("1pt", "1点透视"), ("2pt", "2点透视")):
            self.cmb_persp.addItem(lbl, pid)
        self.cmb_persp.currentIndexChanged.connect(
            lambda idx: self.perspectiveModeChanged.emit(self.cmb_persp.itemData(idx) or "none")
        )
        lay.addWidget(self.cmb_persp)

        lay.addWidget(self._vsep())

        # --- Active Selection Actions (Expand / Shrink / Invert / Clear Pixels / Deselect) ---
        self.btn_sel_exp = QtWidgets.QPushButton("扩边+2")
        self.btn_sel_shr = QtWidgets.QPushButton("缩边-2")
        self.btn_sel_inv = QtWidgets.QPushButton("反选")
        self.btn_sel_del = QtWidgets.QPushButton("清空选区")
        self.btn_sel_clear = QtWidgets.QPushButton("取消选区")
        for b in (self.btn_sel_exp, self.btn_sel_shr, self.btn_sel_inv, self.btn_sel_del, self.btn_sel_clear):
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setStyleSheet(btn_css)
            b.setEnabled(False)
            lay.addWidget(b)
        self.btn_sel_exp.clicked.connect(self.expandSelectionClicked.emit)
        self.btn_sel_shr.clicked.connect(self.shrinkSelectionClicked.emit)
        self.btn_sel_inv.clicked.connect(self.invertSelectionClicked.emit)
        self.btn_sel_del.clicked.connect(self.deleteSelectionClicked.emit)
        self.btn_sel_clear.clicked.connect(self.clearSelectionClicked.emit)

        lay.addStretch(1)

        self.lbl_zoom_val = QtWidgets.QLabel("36%")
        self.lbl_zoom_val.setFixedWidth(44)
        self.lbl_zoom_val.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.lbl_zoom_val.setStyleSheet("color: #8E99AD; font-size: 10px; font-weight: bold; border: none;")

        self.lbl_status_info = QtWidgets.QLabel("")
        self.lbl_status_info.setStyleSheet(
            "color: #7D8BA3; font-size: 10px; font-family: 'Microsoft YaHei UI', Consolas; border: none;"
        )
        lay.addWidget(self.lbl_status_info)
        lay.addWidget(self.lbl_zoom_val)

    def _vsep(self):
        sep = QtWidgets.QFrame(self)
        sep.setFrameShape(QtWidgets.QFrame.VLine)
        sep.setFixedHeight(16)
        sep.setStyleSheet("background-color: #2B3140; border: none;")
        return sep

    def _on_rot_slider(self, val):
        self.lbl_rot_val.setText(f"{int(val)}°")
        self.rotationChanged.emit(float(val))

    def _emit_sym(self, mode):
        self._sym_mode = mode
        self.symmetryModeChanged.emit(mode)

    def set_rotation_silent(self, deg):
        iv = int(round(deg))
        self.slider_rot.blockSignals(True)
        self.slider_rot.setValue(max(-180, min(180, iv)))
        self.slider_rot.blockSignals(False)
        self.lbl_rot_val.setText(f"{iv}°")

    def set_symmetry_silent(self, mode):
        self._sym_mode = mode
        mapping = {"none": self.btn_sym_off, "vertical": self.btn_sym_vert, "radial6": self.btn_sym_rad6}
        btn = mapping.get(mode, self.btn_sym_off)
        btn.blockSignals(True)
        btn.setChecked(True)
        btn.blockSignals(False)

    def set_selection_active(self, active):
        active = bool(active)
        sel_btns = (self.btn_sel_exp, self.btn_sel_shr, self.btn_sel_inv, self.btn_sel_del, self.btn_sel_clear)
        for b in sel_btns:
            b.setEnabled(active)
        if active:
            hl = (
                "QPushButton { background-color: #1F3B5C; color: #EAF4FF; border: 1px solid #4BA3F7; "
                "border-radius: 4px; padding: 3px 7px; font-size: 10px; font-weight: bold; }"
                "QPushButton:hover { background-color: #2B527F; color: #FFFFFF; }"
            )
            for b in sel_btns:
                b.setStyleSheet(hl)
        else:
            dis = (
                "QPushButton { background-color: #232732; color: #CFD8E8; border: 1px solid #323949; "
                "border-radius: 4px; padding: 3px 7px; font-size: 10px; }"
                "QPushButton:disabled { background-color: #1C1F27; color: #545D6E; border-color: #252933; }"
            )
            for b in sel_btns:
                b.setStyleSheet(dis)

    def set_zoom_silent(self, zoom):
        self.lbl_zoom_val.setText(f"{int(round(zoom * 100))}%")

    def set_status_badge(self, text, highlight=False):
        self.lbl_status_info.setText(text or "")
        if highlight:
            self.lbl_status_info.setStyleSheet(
                "color: #67DCFF; background-color: #16334D; border: 1px solid #358CE0; "
                "border-radius: 3px; padding: 1px 6px; font-size: 10px; font-weight: bold;"
            )
        else:
            self.lbl_status_info.setStyleSheet(
                "color: #7D8BA3; font-size: 10px; font-family: 'Microsoft YaHei UI', Consolas; border: none;"
            )

    def retranslate(self, lang):
        self._lang = lang
        s = STRINGS[lang]
        self.lbl_rot.setText(s["draw_rot_lbl"])
        self.lbl_rot.setToolTip(s["draw_rot_tip"])
        self.slider_rot.setToolTip(s["draw_rot_tip"])
        self.btn_rot_reset.setText(s["draw_rot_reset"])
        self.lbl_sym.setText(s["draw_sym_lbl"])
        self.lbl_sym.setToolTip(s["draw_sym_tip"])
        self.btn_sym_off.setText(s["draw_sym_off"])
        self.btn_sym_vert.setText(s["draw_sym_vert"])
        self.btn_sym_rad6.setText(s["draw_sym_rad6"])
        self.lbl_persp.setText(s["draw_persp_lbl"])
        self.lbl_persp.setToolTip(s["draw_persp_tip"])
        self.cmb_persp.setToolTip(s["draw_persp_tip"])
        self.cmb_persp.blockSignals(True)
        self.cmb_persp.setItemText(0, s["draw_persp_off"])
        self.cmb_persp.setItemText(1, s["draw_persp_1pt"])
        self.cmb_persp.setItemText(2, s["draw_persp_2pt"])
        self.cmb_persp.blockSignals(False)
        self.btn_sel_exp.setText(s["draw_sel_expand"])
        self.btn_sel_shr.setText(s["draw_sel_shrink"])
        self.btn_sel_inv.setText(s["draw_sel_inv"])
        self.btn_sel_del.setText(s["draw_sel_del"])
        self.btn_sel_clear.setText(s["draw_sel_none"])



class MRSliderResetFilter(QtCore.QObject):
    """Universal event filter: double-clicking ANY QSlider handle/groove snaps it back to its default value
    while emitting sliderPressed/sliderReleased so Undo stacks and high-res previews stay 100% synchronized."""

    def eventFilter(self, obj, event):
        if (
            isinstance(obj, QtWidgets.QSlider)
            and obj.isEnabled()
            and event.type() == QtCore.QEvent.MouseButtonDblClick
            and event.button() == QtCore.Qt.LeftButton
        ):
            def_val = obj.property("mr_default_val")
            if def_val is not None:
                iv = max(obj.minimum(), min(obj.maximum(), int(def_val)))
                if obj.value() != iv:
                    obj.sliderPressed.emit()
                    obj.setValue(iv)
                    obj.sliderReleased.emit()
                return True
        return super().eventFilter(obj, event)


def install_slider_double_click_reset(root_widget):
    """Attaches MRSliderResetFilter to every QSlider descendant of root_widget, recording initial default values."""
    flt = getattr(root_widget, "_mr_slider_reset_filter", None)
    if flt is None:
        flt = MRSliderResetFilter(root_widget)
        root_widget._mr_slider_reset_filter = flt
    count = 0
    for sld in root_widget.findChildren(QtWidgets.QSlider):
        if sld.property("mr_default_val") is None:
            sld.setProperty("mr_default_val", int(sld.value()))
        sld.removeEventFilter(flt)
        sld.installEventFilter(flt)
        count += 1
    return count


class MRShortcutsDialog(QtWidgets.QDialog):
    """Bilingual 3-Workspace Keyboard Shortcuts & Pro Gestures Quick-Reference Card (F1 / ?)."""

    def __init__(self, lang="zh", active_tab=0, parent=None):
        super().__init__(parent)
        self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowContextHelpButtonHint)
        s = STRINGS.get(lang, STRINGS["zh"])
        is_zh = (lang == "zh")
        self.setWindowTitle(s["help_dlg_title"])
        self.resize(620, 490)
        self.setStyleSheet(
            "QDialog { background-color: #151821; color: #E6EEF9; }"
            "QTabWidget::pane { background-color: #1A1E29; border: 1px solid #2C3547; border-radius: 6px; }"
            "QTabBar::tab { background-color: #12151C; color: #95A4BC; border: 1px solid #272F3F; "
            "padding: 6px 16px; font-size: 11px; font-weight: bold; border-top-left-radius: 5px; border-top-right-radius: 5px; margin-right: 3px; }"
            "QTabBar::tab:selected { background-color: #214066; color: #FFFFFF; border-color: #4DA3FF; }"
        )

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        tabs = QtWidgets.QTabWidget(self)
        draw_rows = (
            [
                ("1 / 2 (B) / 4 / 5 / 6 / Q", "铅笔 / G笔 / 赛璐璐 / 柔喷枪 / 晕染笔 / 原生 C 画布液化笔"),
                ("长按 E (松手弹回) / 点按 E", "临时橡皮（松开自动切回原画笔） / 常驻橡皮"),
                ("F (再按切换) / G / T", "智能油漆桶 ⇄ 套索铺色 / 45° 网点笔 / 可二次编辑矢量气泡字 (含系统字体)"),
                ("W (再按切换) / L / Ctrl+T", "智能魔棒选区 (全层⇄单层) / 矩形⇄套索选区 / 360° 自由旋转变形"),
                ("Ctrl+U / 底部 扩边+2 · 缩边-2", "当前层或选区实时色相·饱和度·单色着色 / 选区一键扩缩边"),
                ("Ctrl+C / Ctrl+Shift+C / X / V", "复制当前层或选区 / 合并复制 / 剪切选区 / 从系统剪贴板粘贴"),
                ("直接拖入文件 / 拖拽图层卡片", "拖入 PSD/图片自动建层 / 鼠标上下拖动图层卡片直接换序"),
                ("Shift + 拖拽画笔", "拉出锋利直线（支持对称尺同步）"),
                ("Space+左键 / R+左键 / M", "抓手平移画布 / 自由旋转画布 / 水平镜像翻转检查"),
                ("Alt+点击 或 右键 / [ ]", "画布快速吸色 / 减小或增大笔刷直径"),
                ("双击任意滑杆", "一键将滑杆归零 / 恢复默认值"),
                ("Ctrl+Z / Ctrl+Y / Ctrl+S", "单层极速撤销 / 重做 / 保存 .mrp 或分层 .psd"),
            ]
            if is_zh
            else [
                ("1 / 2 (B) / 4 / 5 / 6 / Q", "Pencil / G-Pen / Cel Shade / Airbrush / Blender / C Liquify"),
                ("Hold E (spring-back) / Tap E", "Temporary Eraser (release -> back to brush) / Eraser"),
                ("F (tap again) / G / T", "Smart Flood Fill ⇄ Lasso Fill / Halftone / Re-Editable Vector Bubble"),
                ("W (tap again) / L / Ctrl+T", "Magic Wand (All⇄Layer) / Rect⇄Lasso Selection / 360° Free Rotate"),
                ("Ctrl+U / Expand+2 · Shrink-2", "Live Layer Hue·Saturation·Colorize / Expand or Shrink Selection"),
                ("Ctrl+C / Ctrl+Shift+C / X / V", "Copy Layer or Selection / Copy Merged / Cut / Paste"),
                ("Drag Files / Drag Layer Cards", "Drop PSD or images as layers / Drag layer rows to reorder"),
                ("Shift + Drag Brush", "Snap Crisp Straight Line"),
                ("Space+Drag / R+Drag / M", "Pan Canvas / Free Rotate Canvas / Mirror Flip View"),
                ("Alt+Click or Right-Click / [ ]", "Quick Eyedropper / Decrease or Increase Brush Size"),
                ("Double-Click Any Slider", "Snap Slider Back to Default Value"),
                ("Ctrl+Z / Ctrl+Y / Ctrl+S", "COW Fast Undo / Redo / Save .mrp or Layered .psd"),
            ]
        )

        ret_rows = (
            [
                ("双击照片 或 Z / Ctrl+0", "1:1 (100%) 像素级放大检视 ⇄ 适屏显示"),
                ("J / S / C", "祛痘污点消除笔 / 仿制图章 (Alt+点击设源点) / 裁剪与透视矫正"),
                ("双击任意调色滑杆 / 三色轮", "一键将该项参数或色轮归零复位"),
                ("⫼ 对比 / 按住 ◉ 原图", "左右分屏实时对比 / 按住查看导入原片"),
                ("⚠ 溢出", "高光过曝红斜纹 (>=253) & 死黑暗部蓝区 (<=2) 实时预警"),
                ("A / B / C 快照", "一键保存或切换多套含局部手绘蒙版的调色方案"),
                ("支持打开 .DNG/.CR2/.NEF/.ARW", "原生 C 多核 16-bit Bayer RAW 解码与内嵌高清预览提取"),
            ]
            if is_zh
            else [
                ("Double-Click Photo or Z / Ctrl+0", "Toggle 1:1 (100%) Pixel Zoom ⇄ Fit to Window"),
                ("J / S / C", "Spot Heal / Clone Stamp (Alt+Click source) / Crop & Perspective"),
                ("Double-Click Any Slider / Wheel", "Snap Parameter or Grading Wheel Back to Neutral"),
                ("⫼ Split / Hold ◉ Orig", "Before/After Split Wipe / Hold to Peek Original"),
                ("⚠ Clip", "Highlight Red Zebra (>=253) & Shadow Blue Clipping Warning"),
                ("Snapshots A / B / C", "1-Click Save & Switch Full Grades + Brush Masks"),
                ("Open .DNG/.CR2/.NEF/.ARW", "Multi-Core Native C 16-bit Bayer RAW Demosaic"),
            ]
        )

        vid_rows = (
            [
                ("Space 或 K / J / L", "音画同步播放·暂停 / 后退 0.2s / 前进 0.2s"),
                ("I / O / C (或 Ctrl+B)", "在红针处设入点 / 设出点 / ✂ 分割片段"),
                ("M / ⚡ 自动打点", "在红针处手动打金色卡点标记 / 自动识别鼓点（时间轴磁吸）"),
                ("监视器直接拖拽画中画 / 字幕", "预览模式下直接拖拽移动 V2 贴纸与字幕，拖右下角或滚轮缩放"),
                ("直接拖入视频 / 配乐 / SRT / LUT", "拖入文件自动识别并导入 V1 片段、BGM、字幕或 3D LUT"),
                ("鼠标拖轨道块左右边缘 ↔", "直接修剪 V1 / V2 / T1 片段时长，拖拽 V1 主体直接换序"),
                ("◐ 洋葱皮逐帧 (剪辑内手绘)", "8 FPS 逐帧手绘动态漫刀光/闪电（自动叠印前后帧青绿影）"),
                ("双击任意调色/音量滑杆", "一键将滑杆恢复默认值"),
            ]
            if is_zh
            else [
                ("Space or K / J / L", "Synced Audio Play·Pause / Step -0.2s / Step +0.2s"),
                ("I / O / C (or Ctrl+B)", "Set Trim In / Set Trim Out / ✂ Split Clip at Playhead"),
                ("M / ⚡ Auto Beats", "Toggle Golden Beat Marker / Auto-Detect Drum Beats"),
                ("Direct Monitor Drag PiP / Subs", "Drag V2 PiP stickers & subtitles on monitor; corner/wheel resize"),
                ("Drop Video / Audio / SRT / LUT", "Auto-routes dropped media onto V1, BGM, subtitles, or 3D LUT"),
                ("Drag Clip Left/Right Edge ↔", "Direct Timeline Edge Trim & Drag V1 Body to Reorder"),
                ("◐ Onion Skin (Draw on Clip)", "8 FPS Frame-by-Frame FX Cel Animation"),
                ("Double-Click Any Slider", "Snap Slider Back to Default Value"),
            ]
        )

        tab_titles = (
            ("🎨 绘画 Draw", "✨ 修图 Retouch", "🎬 剪辑 Video")
            if is_zh
            else ("🎨 Draw Studio", "✨ Retouch Studio", "🎬 Video NLE")
        )
        for title, rows in zip(tab_titles, (draw_rows, ret_rows, vid_rows)):
            tabs.addTab(self._build_table(rows), title)
        tabs.setCurrentIndex(max(0, min(2, int(active_tab))))
        lay.addWidget(tabs, 1)

        btn_ok = QtWidgets.QPushButton("OK" if not is_zh else "知道了")
        btn_ok.setCursor(QtCore.Qt.PointingHandCursor)
        btn_ok.setFixedWidth(110)
        btn_ok.setStyleSheet(
            "QPushButton { background-color: #1F578F; color: #FFFFFF; border: 1px solid #4598EC; "
            "border-radius: 5px; padding: 6px 14px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background-color: #286EB3; }"
        )
        btn_ok.clicked.connect(self.accept)
        lay.addWidget(btn_ok, 0, QtCore.Qt.AlignRight)

    @staticmethod
    def _build_table(rows):
        w = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(w)
        g.setContentsMargins(12, 10, 12, 10)
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(7)
        for r_idx, (keys, desc) in enumerate(rows):
            kl = QtWidgets.QLabel(keys)
            kl.setStyleSheet(
                "color: #82C8FF; background-color: #121722; border: 1px solid #2D3B52; "
                "border-radius: 4px; padding: 3px 8px; font-family: Consolas, 'Microsoft YaHei UI'; "
                "font-size: 10px; font-weight: bold;"
            )
            dl = QtWidgets.QLabel(desc)
            dl.setWordWrap(True)
            dl.setStyleSheet("color: #DCE6F5; font-size: 11px; border: none;")
            g.addWidget(kl, r_idx, 0)
            g.addWidget(dl, r_idx, 1)
        g.setColumnStretch(1, 1)
        g.setRowStretch(len(rows), 1)
        return w
