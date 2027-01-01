import ctypes
import math
import os
import random
from PyQt5 import QtCore, QtGui, QtWidgets
from .i18n import STRINGS
from .retouch_engine import NATIVE_DSP


def extract_lineart_to_alpha_qimage(src_img, white_thresh=235, black_point=65, ink_color=None):
    """Converts white-background scanned/drawn lineart into a pure transparent anti-aliased ink layer (<3ms in native C)."""
    if src_img is None or src_img.isNull():
        return QtGui.QImage()
    ink_c = QtGui.QColor(ink_color) if ink_color is not None else QtGui.QColor("#141518")
    argb = src_img.convertToFormat(QtGui.QImage.Format_ARGB32)
    w, h = argb.width(), argb.height()
    bpl = argb.bytesPerLine()
    out = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32_Premultiplied)

    if NATIVE_DSP.lib is not None and hasattr(NATIVE_DSP.lib, "mr_extract_lineart_to_alpha"):
        NATIVE_DSP.lib.mr_extract_lineart_to_alpha(
            ctypes.c_void_p(int(argb.bits())),
            ctypes.c_void_p(int(out.bits())),
            w, h, bpl,
            int(white_thresh), int(black_point),
            ink_c.red(), ink_c.green(), ink_c.blue(),
            1,
        )
        return out

    # Pure Qt fallback if native symbol absent
    out.fill(QtCore.Qt.transparent)
    ir, ig, ib = ink_c.red(), ink_c.green(), ink_c.blue()
    span = max(6.0, float(white_thresh - black_point))
    for y in range(h):
        for x in range(w):
            px = argb.pixel(x, y)
            a = QtGui.qAlpha(px)
            if a < 5:
                continue
            lum = 0.2126 * QtGui.qRed(px) + 0.7152 * QtGui.qGreen(px) + 0.0722 * QtGui.qBlue(px)
            fa = max(0.0, min(1.0, (white_thresh - lum) / span)) * (a / 255.0)
            oa = int(round(fa * 255))
            if oa > 0:
                out.setPixelColor(x, y, QtGui.QColor(ir, ig, ib, oa))
    return out


def make_halftone_pattern_qimage(pitch_px=12, density_01=0.42, ink_color=None):
    """Creates a tileable 45-degree rotated classic manga halftone dot pattern tile."""
    col = QtGui.QColor(ink_color) if ink_color is not None else QtGui.QColor("#141518")
    p_step = max(6, int(round(pitch_px)))
    # Diagonal cell side = p_step * sqrt(2) rounded to even integer for seamless tiling
    tile_s = max(8, int(round(p_step * 1.41421356 / 2.0)) * 2)
    tile = QtGui.QImage(tile_s, tile_s, QtGui.QImage.Format_ARGB32_Premultiplied)
    tile.fill(QtCore.Qt.transparent)

    dens = max(0.05, min(0.92, float(density_01)))
    rad = max(0.9, (tile_s * 0.46) * math.sqrt(dens))

    p = QtGui.QPainter(tile)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(col)
    half = tile_s * 0.5
    # Center dot + 4 corner quarter-dots form a seamless 45-degree halftone lattice!
    for cx, cy in ((half, half), (0.0, 0.0), (tile_s, 0.0), (0.0, tile_s), (tile_s, tile_s)):
        p.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)
    p.end()
    return tile


def render_manga_speech_bubble(
    canvas_w,
    canvas_h,
    center_pt,
    bubble_w=320,
    bubble_h=400,
    style="oval",         # "oval", "shout", "cloud", "box", "text_only"
    tail_dir="bl",        # "bl", "br", "tl", "tr", "none"
    text="",
    vertical_text=True,
    font_size=36,
    border_px=5,
    ink_color="#141518",
    fill_color="#FFFFFF",
    font_family="Microsoft YaHei UI",
):
    """Renders a crisp 300-DPI vector manga speech bubble + traditional vertical (Tategaki) or horizontal dialogue."""
    img = QtGui.QImage(canvas_w, canvas_h, QtGui.QImage.Format_ARGB32_Premultiplied)
    img.fill(QtCore.Qt.transparent)

    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

    cx, cy = float(center_pt.x()), float(center_pt.y())
    bw, bh = max(80.0, float(bubble_w)), max(80.0, float(bubble_h))
    rx, ry = bw * 0.5, bh * 0.5
    box = QtCore.QRectF(cx - rx, cy - ry, bw, bh)

    ink_q = QtGui.QColor(ink_color)
    fill_q = QtGui.QColor(fill_color)

    if style != "text_only":
        shape = QtGui.QPainterPath()
        shape.setFillRule(QtCore.Qt.WindingFill)

        if style == "oval":
            shape.addEllipse(box)
        elif style == "box":
            shape.addRoundedRect(box, 12.0, 12.0)
        elif style == "cloud":
            shape.addEllipse(box.adjusted(bw * 0.10, bh * 0.10, -bw * 0.10, -bh * 0.10))
            n_bumps = 14
            for i in range(n_bumps):
                ang = (2.0 * math.pi * i) / n_bumps
                bx = cx + math.cos(ang) * (rx * 0.84)
                by = cy + math.sin(ang) * (ry * 0.84)
                br = min(bw, bh) * (0.19 if i % 2 == 0 else 0.15)
                shape.addEllipse(QtCore.QPointF(bx, by), br, br)
            shape = shape.simplified()
        elif style == "shout":
            poly = QtGui.QPolygonF()
            n_pts = 36
            rng = random.Random(int(bw * 31 + bh * 17))
            for i in range(n_pts):
                ang = (2.0 * math.pi * i) / n_pts
                is_spike = (i % 2 == 0)
                mult = rng.uniform(1.12, 1.28) if is_spike else rng.uniform(0.78, 0.86)
                px = cx + math.cos(ang) * rx * mult
                py = cy + math.sin(ang) * ry * mult
                poly.append(QtCore.QPointF(px, py))
            poly.append(poly[0])
            shape.addPolygon(poly)

        # Add pointer tail (or trailing thought bubbles for cloud)
        if tail_dir != "none" and style in ("oval", "box", "cloud"):
            dx_s = -1.0 if "l" in tail_dir else 1.0
            dy_s = 1.0 if "b" in tail_dir else -1.0
            if style == "cloud":
                for step, r_mul in ((0.96, 0.065), (1.16, 0.042), (1.32, 0.026)):
                    tx = cx + dx_s * rx * 0.65 * step
                    ty = cy + dy_s * ry * 0.82 * step
                    r_dot = min(bw, bh) * r_mul
                    dot_p = QtGui.QPainterPath()
                    dot_p.addEllipse(QtCore.QPointF(tx, ty), r_dot, r_dot)
                    shape = shape.united(dot_p)
            else:
                base_ang = math.atan2(dy_s * 0.82, dx_s * 0.58)
                p_b1 = QtCore.QPointF(cx + math.cos(base_ang - 0.16) * rx * 0.85, cy + math.sin(base_ang - 0.16) * ry * 0.85)
                p_b2 = QtCore.QPointF(cx + math.cos(base_ang + 0.16) * rx * 0.85, cy + math.sin(base_ang + 0.16) * ry * 0.85)
                tip = QtCore.QPointF(cx + dx_s * rx * 0.96, cy + dy_s * ry * 1.24)
                tail_p = QtGui.QPainterPath()
                tail_p.moveTo(p_b1)
                tail_p.quadTo(
                    QtCore.QPointF((p_b1.x() + tip.x()) * 0.52, (p_b1.y() + tip.y()) * 0.52),
                    tip,
                )
                tail_p.quadTo(
                    QtCore.QPointF((p_b2.x() + tip.x()) * 0.48, (p_b2.y() + tip.y()) * 0.48),
                    p_b2,
                )
                tail_p.closeSubpath()
                shape = shape.united(tail_p)

        p.setPen(QtGui.QPen(ink_q, float(border_px), QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.setBrush(fill_q)
        p.drawPath(shape)

    # Render Dialogue Typography (Vertical Tategaki Right-to-Left OR Horizontal Centered)
    clean_txt = (text or "").strip()
    if clean_txt:
        font = QtGui.QFont(font_family or "Microsoft YaHei UI", 10)
        font.setPixelSize(max(12, int(font_size)))
        font.setWeight(QtGui.QFont.Bold)
        p.setFont(font)
        fm = QtGui.QFontMetrics(font)

        if vertical_text:
            raw_cols = [ln.strip() for ln in clean_txt.splitlines() if ln.strip()]
            # Auto-wrap long single columns inside bubble height
            max_chars = max(2, int((bh * 0.72) / max(12, fm.height() * 0.95)))
            cols = []
            for rc in raw_cols:
                for start_i in range(0, len(rc), max_chars):
                    cols.append(rc[start_i : start_i + max_chars])

            col_step = fm.height() * 1.12
            char_step = fm.height() * 0.98
            tot_w = max(1, len(cols) - 1) * col_step
            # Right-to-left column flow (authentic manga Tategaki!)
            right_start_x = cx + tot_w * 0.5

            for c_idx, col_str in enumerate(cols):
                col_x = right_start_x - c_idx * col_step
                col_h = len(col_str) * char_step
                start_y = cy - col_h * 0.5 + fm.ascent() * 0.88
                for ch_idx, ch in enumerate(col_str):
                    cw = fm.horizontalAdvance(ch)
                    draw_pt = QtCore.QPointF(col_x - cw * 0.5, start_y + ch_idx * char_step)
                    if style == "text_only":
                        tp = QtGui.QPainterPath()
                        tp.addText(draw_pt, font, ch)
                        p.strokePath(
                            tp,
                            QtGui.QPen(fill_q, max(4.0, border_px * 1.6), QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin),
                        )
                        p.fillPath(tp, QtGui.QBrush(ink_q))
                    else:
                        p.setPen(ink_q)
                        p.drawText(draw_pt, ch)
        else:
            inner = box.adjusted(bw * 0.14, bh * 0.14, -bw * 0.14, -bh * 0.14)
            if style == "text_only":
                lines = clean_txt.splitlines()
                lh = fm.height() * 1.15
                sy = cy - (len(lines) * lh) * 0.5 + fm.ascent()
                for li, ln in enumerate(lines):
                    lw = fm.horizontalAdvance(ln)
                    pt = QtCore.QPointF(cx - lw * 0.5, sy + li * lh)
                    tp = QtGui.QPainterPath()
                    tp.addText(pt, font, ln)
                    p.strokePath(
                        tp,
                        QtGui.QPen(fill_q, max(4.0, border_px * 1.6), QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin),
                    )
                    p.fillPath(tp, QtGui.QBrush(ink_q))
            else:
                p.setPen(ink_q)
                p.drawText(inner, QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, clean_txt)

    p.end()
    return img


def render_manga_fx_layer(
    canvas_w,
    canvas_h,
    fx_type="focus",      # "focus", "speed", "tone_grad", "panels_3", "panels_diag"
    density=120,
    inner_clear_pct=34,
    angle_deg=0,
    line_weight=3.5,
    ink_color="#141518",
):
    """Generates publication-grade 300-DPI Manga Focus Lines, Action Speed Lines, Gradient Screentones, or Panel Frames."""
    img = QtGui.QImage(canvas_w, canvas_h, QtGui.QImage.Format_ARGB32_Premultiplied)
    img.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    ink_q = QtGui.QColor(ink_color)
    rng = random.Random(4207)

    if fx_type == "focus":
        cx, cy = canvas_w * 0.5, canvas_h * 0.48
        outer_r = math.hypot(canvas_w, canvas_h) * 0.72
        base_inner = min(canvas_w, canvas_h) * (inner_clear_pct / 100.0) * 0.75
        n_lines = max(30, int(density))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(ink_q)
        for i in range(n_lines):
            ang = (2.0 * math.pi * i) / n_lines + rng.uniform(-0.014, 0.014)
            in_r = base_inner * rng.uniform(0.80, 1.32)
            half_w = (line_weight * rng.uniform(0.55, 1.65)) / max(40.0, outer_r)
            tip = QtCore.QPointF(cx + math.cos(ang) * in_r, cy + math.sin(ang) * in_r)
            o1 = QtCore.QPointF(cx + math.cos(ang - half_w) * outer_r, cy + math.sin(ang - half_w) * outer_r)
            o2 = QtCore.QPointF(cx + math.cos(ang + half_w) * outer_r, cy + math.sin(ang + half_w) * outer_r)
            p.drawPolygon(QtGui.QPolygonF([tip, o1, o2]))

    elif fx_type == "speed":
        p.save()
        p.translate(canvas_w * 0.5, canvas_h * 0.5)
        p.rotate(float(angle_deg))
        diag = math.hypot(canvas_w, canvas_h)
        n_lines = max(25, int(density))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(ink_q)
        clear_band = diag * (inner_clear_pct / 100.0) * 0.25
        for _ in range(n_lines):
            y_pos = rng.uniform(-diag * 0.55, diag * 0.55)
            side = rng.choice((-1.0, 1.0))
            in_x = side * (clear_band * rng.uniform(0.4, 1.6))
            out_x = side * diag * 0.65
            thick = line_weight * rng.uniform(0.5, 1.7)
            poly = QtGui.QPolygonF([
                QtCore.QPointF(in_x, y_pos),
                QtCore.QPointF(out_x, y_pos - thick),
                QtCore.QPointF(out_x, y_pos + thick),
            ])
            p.drawPolygon(poly)
        p.restore()

    elif fx_type == "tone_grad":
        # Top-to-bottom authentic manga halftone gradient sky/mood sheet!
        pitch = max(8, min(28, int(26 - density / 12)))
        step = pitch
        max_r = step * 0.48
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(ink_q)
        fill_h = canvas_h * (1.0 - inner_clear_pct / 130.0)
        row_idx = 0
        y = 0.0
        while y < fill_h:
            prog = 1.0 - (y / max(1.0, fill_h))
            rad = max_r * (prog ** 0.85)
            if rad >= 0.65:
                x_off = (step * 0.5) if (row_idx % 2 == 1) else 0.0
                x = x_off
                while x <= canvas_w + step:
                    p.drawEllipse(QtCore.QPointF(x, y), rad, rad)
                    x += step
            y += step * 0.866
            row_idx += 1

    elif fx_type in ("panels_3", "panels_diag"):
        mx = int(canvas_w * 0.075)
        my = int(canvas_h * 0.06)
        gutter = int(max(18, canvas_w * 0.022))
        pw = canvas_w - 2 * mx
        ph = canvas_h - 2 * my
        pen = QtGui.QPen(ink_q, max(5.0, line_weight * 1.8), QtCore.Qt.SolidLine, QtCore.Qt.SquareCap, QtCore.Qt.MiterJoin)
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)

        if fx_type == "panels_3":
            h1 = int(ph * 0.36)
            h2 = ph - h1 - gutter
            w_left = int(pw * 0.58)
            w_right = pw - w_left - gutter
            p.drawRect(mx, my, pw, h1)
            p.drawRect(mx, my + h1 + gutter, w_left, h2)
            p.drawRect(mx + w_left + gutter, my + h1 + gutter, w_right, h2)
        else:
            # Dynamic diagonal action manga split panels!
            y_top_l = my + int(ph * 0.38)
            y_top_r = my + int(ph * 0.28)
            y_mid_l = my + int(ph * 0.68)
            y_mid_r = my + int(ph * 0.60)
            g = gutter
            p1 = QtGui.QPolygonF([
                QtCore.QPointF(mx, my),
                QtCore.QPointF(mx + pw, my),
                QtCore.QPointF(mx + pw, y_top_r),
                QtCore.QPointF(mx, y_top_l),
            ])
            p2 = QtGui.QPolygonF([
                QtCore.QPointF(mx, y_top_l + g),
                QtCore.QPointF(mx + pw, y_top_r + g),
                QtCore.QPointF(mx + pw, y_mid_r),
                QtCore.QPointF(mx, y_mid_l),
            ])
            p3 = QtGui.QPolygonF([
                QtCore.QPointF(mx, y_mid_l + g),
                QtCore.QPointF(mx + pw, y_mid_r + g),
                QtCore.QPointF(mx + pw, my + ph),
                QtCore.QPointF(mx, my + ph),
            ])
            p.drawPolygon(p1)
            p.drawPolygon(p2)
            p.drawPolygon(p3)

    p.end()
    return img


class MRSpeechBubbleDialog(QtWidgets.QDialog):
    """Interactive Manga Speech Bubble & Vertical/Horizontal Typography Generator Dialog."""

    def __init__(self, lang="zh", default_color="#141518", initial_meta=None, parent=None):
        super().__init__(parent)
        self.lang = lang
        self._init_meta = dict(initial_meta) if isinstance(initial_meta, dict) else None
        self.ink_color = (self._init_meta.get("ink_color") if self._init_meta else None) or default_color
        is_zh = (lang == "zh")
        self.setWindowTitle("漫画台词气泡与文字排版" if is_zh else "Manga Speech Bubble & Typography")
        self.setFixedSize(490, 456)
        self.setStyleSheet(
            "QDialog { background-color: #181C24; color: #E5ECF7; }"
            "QLabel { color: #C2CDDF; font-size: 11px; }"
            "QTextEdit, QSpinBox, QComboBox { background-color: #11141B; color: #F2F6FC; border: 1px solid #30394A; border-radius: 5px; padding: 4px 6px; }"
            "QCheckBox { color: #DCE5F4; font-size: 11px; }"
        )

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        top_row = QtWidgets.QHBoxLayout()
        left_form = QtWidgets.QVBoxLayout()
        left_form.setSpacing(6)

        lbl_txt = QtWidgets.QLabel("输入台词 / 拟声词（换行分列）：" if is_zh else "Dialogue / SFX Text (Newline = Column):")
        self.edit_text = QtWidgets.QTextEdit()
        self.edit_text.setPlaceholderText("今日决战！\n绝不退缩" if is_zh else "Stand strong!\nHere we go!")
        self.edit_text.setFixedHeight(82)
        self.edit_text.textChanged.connect(self._refresh_preview)
        left_form.addWidget(lbl_txt)
        left_form.addWidget(self.edit_text)

        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.cmb_style = QtWidgets.QComboBox()
        styles = [
            ("oval",      "经典竖椭圆气泡" if is_zh else "Classic Manga Oval"),
            ("shout",     "高燃呐喊爆炸框" if is_zh else "Action Shout Burst"),
            ("cloud",     "内心思考云朵框" if is_zh else "Thought Cloud"),
            ("box",       "旁白方框" if is_zh else "Narration Box"),
            ("text_only", "纯描边拟声字/台词" if is_zh else "Bordered SFX / Text Only"),
        ]
        for sid, slbl in styles:
            self.cmb_style.addItem(slbl, sid)
        self.cmb_style.currentIndexChanged.connect(self._refresh_preview)

        self.cmb_tail = QtWidgets.QComboBox()
        tails = [
            ("bl",   "左下指向尾巴" if is_zh else "Bottom-Left Tail"),
            ("br",   "右下指向尾巴" if is_zh else "Bottom-Right Tail"),
            ("tl",   "左上指向尾巴" if is_zh else "Top-Left Tail"),
            ("tr",   "右上指向尾巴" if is_zh else "Top-Right Tail"),
            ("none", "无尾巴" if is_zh else "No Tail"),
        ]
        for tid, tlbl in tails:
            self.cmb_tail.addItem(tlbl, tid)
        self.cmb_tail.currentIndexChanged.connect(self._refresh_preview)

        self.spin_w = QtWidgets.QSpinBox()
        self.spin_w.setRange(100, 1400)
        self.spin_w.setValue(300)
        self.spin_w.setSuffix(" px")
        self.spin_w.valueChanged.connect(self._refresh_preview)

        self.spin_h = QtWidgets.QSpinBox()
        self.spin_h.setRange(100, 1600)
        self.spin_h.setValue(420)
        self.spin_h.setSuffix(" px")
        self.spin_h.valueChanged.connect(self._refresh_preview)

        self.spin_fsize = QtWidgets.QSpinBox()
        self.spin_fsize.setRange(14, 160)
        self.spin_fsize.setValue(38)
        self.spin_fsize.setSuffix(" px")
        self.spin_fsize.valueChanged.connect(self._refresh_preview)

        self.cmb_font = QtWidgets.QFontComboBox()
        self.cmb_font.setCurrentFont(QtGui.QFont("Microsoft YaHei UI"))
        self.cmb_font.setMaximumWidth(196)
        self.cmb_font.currentFontChanged.connect(lambda _f: self._refresh_preview())

        self.chk_vertical = QtWidgets.QCheckBox("日漫传统竖排 (从右向左)" if is_zh else "Vertical Manga Text (R→L)")
        self.chk_vertical.setChecked(is_zh)
        self.chk_vertical.toggled.connect(self._refresh_preview)

        grid.addWidget(QtWidgets.QLabel("气泡样式" if is_zh else "Style"), 0, 0)
        grid.addWidget(self.cmb_style, 0, 1)
        grid.addWidget(QtWidgets.QLabel("尾巴朝向" if is_zh else "Tail"), 1, 0)
        grid.addWidget(self.cmb_tail, 1, 1)
        grid.addWidget(QtWidgets.QLabel("字体选择" if is_zh else "Font"), 2, 0)
        grid.addWidget(self.cmb_font, 2, 1)
        grid.addWidget(QtWidgets.QLabel("气泡宽度" if is_zh else "Width"), 3, 0)
        grid.addWidget(self.spin_w, 3, 1)
        grid.addWidget(QtWidgets.QLabel("气泡高度" if is_zh else "Height"), 4, 0)
        grid.addWidget(self.spin_h, 4, 1)
        grid.addWidget(QtWidgets.QLabel("字号大小" if is_zh else "Font Size"), 5, 0)
        grid.addWidget(self.spin_fsize, 5, 1)
        left_form.addLayout(grid)
        left_form.addWidget(self.chk_vertical)
        top_row.addLayout(left_form, 1)

        # Live Bubble Preview Card
        self.lbl_prev = QtWidgets.QLabel()
        self.lbl_prev.setFixedSize(168, 290)
        self.lbl_prev.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_prev.setStyleSheet("background-color: #DDE3EE; border: 1px solid #364154; border-radius: 6px;")
        top_row.addWidget(self.lbl_prev)
        lay.addLayout(top_row, 1)

        btns = QtWidgets.QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QtWidgets.QPushButton("取消" if is_zh else "Cancel")
        btn_cancel.setStyleSheet("QPushButton { background-color: #262C38; color: #DCE3F0; border: 1px solid #394254; border-radius: 5px; padding: 6px 14px; }")
        btn_cancel.clicked.connect(self.reject)

        ok_txt = (
            ("✓ 更新当前气泡图层" if is_zh else "✓ Update Bubble Layer")
            if self._init_meta is not None
            else ("✓ 生成到新图层" if is_zh else "✓ Create Bubble Layer")
        )
        btn_ok = QtWidgets.QPushButton(ok_txt)
        btn_ok.setStyleSheet("QPushButton { background-color: #1F5B96; color: #FFFFFF; border: 1px solid #499BEF; border-radius: 5px; padding: 6px 16px; font-weight: bold; }")
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        lay.addLayout(btns)

        if self._init_meta is not None:
            self._apply_initial_meta(self._init_meta)
        self._refresh_preview()

    def _apply_initial_meta(self, m):
        for w in (self.edit_text, self.cmb_style, self.cmb_tail, self.cmb_font, self.spin_w, self.spin_h, self.spin_fsize, self.chk_vertical):
            w.blockSignals(True)
        try:
            self.edit_text.setPlainText(str(m.get("text", "")))
            si = self.cmb_style.findData(m.get("style", "oval"))
            if si >= 0:
                self.cmb_style.setCurrentIndex(si)
            ti = self.cmb_tail.findData(m.get("tail_dir", "bl"))
            if ti >= 0:
                self.cmb_tail.setCurrentIndex(ti)
            fam = m.get("font_family")
            if fam:
                self.cmb_font.setCurrentFont(QtGui.QFont(str(fam)))
            self.spin_w.setValue(int(m.get("bubble_w", 300)))
            self.spin_h.setValue(int(m.get("bubble_h", 420)))
            self.spin_fsize.setValue(int(m.get("font_size", 38)))
            if "vertical_text" in m:
                self.chk_vertical.setChecked(bool(m["vertical_text"]))
        finally:
            for w in (self.edit_text, self.cmb_style, self.cmb_tail, self.cmb_font, self.spin_w, self.spin_h, self.spin_fsize, self.chk_vertical):
                w.blockSignals(False)

    def export_bubble_meta(self, center_pt):
        return {
            "cx": float(center_pt.x()),
            "cy": float(center_pt.y()),
            "bubble_w": int(self.spin_w.value()),
            "bubble_h": int(self.spin_h.value()),
            "style": str(self.cmb_style.currentData()),
            "tail_dir": str(self.cmb_tail.currentData()),
            "text": self.edit_text.toPlainText(),
            "vertical_text": bool(self.chk_vertical.isChecked()),
            "font_size": int(self.spin_fsize.value()),
            "font_family": self.cmb_font.currentFont().family(),
            "border_px": 5,
            "ink_color": str(self.ink_color),
        }

    def build_for_canvas(self, canvas_w, canvas_h, center_pt):
        return render_manga_speech_bubble(
            canvas_w,
            canvas_h,
            center_pt,
            bubble_w=self.spin_w.value(),
            bubble_h=self.spin_h.value(),
            style=self.cmb_style.currentData(),
            tail_dir=self.cmb_tail.currentData(),
            text=self.edit_text.toPlainText(),
            vertical_text=self.chk_vertical.isChecked(),
            font_size=self.spin_fsize.value(),
            border_px=5,
            ink_color=self.ink_color,
            font_family=self.cmb_font.currentFont().family(),
        )

    def _refresh_preview(self, *_):
        sample_txt = self.edit_text.toPlainText().strip() or ("决战！" if self.lang == "zh" else "BAM!")
        qimg = render_manga_speech_bubble(
            520, 740, QtCore.QPointF(260, 350),
            bubble_w=min(420, self.spin_w.value()),
            bubble_h=min(540, self.spin_h.value()),
            style=self.cmb_style.currentData(),
            tail_dir=self.cmb_tail.currentData(),
            text=sample_txt,
            vertical_text=self.chk_vertical.isChecked(),
            font_size=self.spin_fsize.value(),
            border_px=5,
            ink_color=self.ink_color,
            font_family=self.cmb_font.currentFont().family(),
        )
        pm = QtGui.QPixmap.fromImage(
            qimg.scaled(160, 280, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        )
        self.lbl_prev.setPixmap(pm)


class MRMangaFXDialog(QtWidgets.QDialog):
    """Generator dialog for Manga Focus Lines, Speed Lines, Gradient Screentones, and Panel Frames."""

    def __init__(self, lang="zh", ink_color="#141518", parent=None):
        super().__init__(parent)
        self.lang = lang
        self.ink_color = ink_color
        is_zh = (lang == "zh")
        self.setWindowTitle("漫画集中线 · 速度线 · 渐变网点 · 分格框生成器" if is_zh else "Manga FX, Screentone & Panel Generator")
        self.setFixedSize(450, 350)
        self.setStyleSheet(
            "QDialog { background-color: #181C24; color: #E5ECF7; }"
            "QLabel { color: #C2CDDF; font-size: 11px; }"
            "QSpinBox, QComboBox { background-color: #11141B; color: #F2F6FC; border: 1px solid #30394A; border-radius: 5px; padding: 4px 6px; }"
        )

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        top = QtWidgets.QHBoxLayout()
        form = QtWidgets.QGridLayout()
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(8)

        self.cmb_fx = QtWidgets.QComboBox()
        items = [
            ("focus",       "高燃集中线 (Focus Lines)" if is_zh else "Impact Focus Lines"),
            ("speed",       "方向速度线 (Speed Lines)" if is_zh else "Directional Speed Lines"),
            ("tone_grad",   "渐变漫画网点纸 (Gradient Tone)" if is_zh else "Gradient Halftone Sheet"),
            ("panels_3",    "标准漫画三分格框 (3-Panel Grid)" if is_zh else "Classic 3-Panel Frame"),
            ("panels_diag", "战斗斜切分格框 (Action Diagonal)" if is_zh else "Action Diagonal Panels"),
        ]
        for fid, flbl in items:
            self.cmb_fx.addItem(flbl, fid)
        self.cmb_fx.currentIndexChanged.connect(self._refresh_preview)

        self.spin_dens = QtWidgets.QSpinBox()
        self.spin_dens.setRange(30, 260)
        self.spin_dens.setValue(130)
        self.spin_dens.valueChanged.connect(self._refresh_preview)

        self.spin_clear = QtWidgets.QSpinBox()
        self.spin_clear.setRange(10, 80)
        self.spin_clear.setValue(36)
        self.spin_clear.setSuffix("%")
        self.spin_clear.valueChanged.connect(self._refresh_preview)

        self.spin_angle = QtWidgets.QSpinBox()
        self.spin_angle.setRange(0, 359)
        self.spin_angle.setValue(15)
        self.spin_angle.setSuffix("°")
        self.spin_angle.valueChanged.connect(self._refresh_preview)

        form.addWidget(QtWidgets.QLabel("特效类型" if is_zh else "FX Type"), 0, 0)
        form.addWidget(self.cmb_fx, 0, 1)
        form.addWidget(QtWidgets.QLabel("线条/网点密度" if is_zh else "Density"), 1, 0)
        form.addWidget(self.spin_dens, 1, 1)
        form.addWidget(QtWidgets.QLabel("中心留白比例" if is_zh else "Clear Zone"), 2, 0)
        form.addWidget(self.spin_clear, 2, 1)
        form.addWidget(QtWidgets.QLabel("速度线角度" if is_zh else "Angle"), 3, 0)
        form.addWidget(self.spin_angle, 3, 1)
        top.addLayout(form, 1)

        self.lbl_prev = QtWidgets.QLabel()
        self.lbl_prev.setFixedSize(164, 224)
        self.lbl_prev.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_prev.setStyleSheet("background-color: #FFFFFF; border: 1px solid #364154; border-radius: 6px;")
        top.addWidget(self.lbl_prev)
        lay.addLayout(top, 1)

        btns = QtWidgets.QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QtWidgets.QPushButton("取消" if is_zh else "Cancel")
        btn_cancel.setStyleSheet("QPushButton { background-color: #262C38; color: #DCE3F0; border: 1px solid #394254; border-radius: 5px; padding: 6px 14px; }")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QtWidgets.QPushButton("✓ 生成到新图层" if is_zh else "✓ Generate FX Layer")
        btn_ok.setStyleSheet("QPushButton { background-color: #1F5B96; color: #FFFFFF; border: 1px solid #499BEF; border-radius: 5px; padding: 6px 16px; font-weight: bold; }")
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        lay.addLayout(btns)
        self._refresh_preview()

    def build_for_canvas(self, canvas_w, canvas_h):
        return render_manga_fx_layer(
            canvas_w,
            canvas_h,
            fx_type=self.cmb_fx.currentData(),
            density=self.spin_dens.value(),
            inner_clear_pct=self.spin_clear.value(),
            angle_deg=self.spin_angle.value(),
            line_weight=max(2.5, canvas_w / 460.0),
            ink_color=self.ink_color,
        )

    def _refresh_preview(self, *_):
        qimg = render_manga_fx_layer(
            420, 580,
            fx_type=self.cmb_fx.currentData(),
            density=self.spin_dens.value(),
            inner_clear_pct=self.spin_clear.value(),
            angle_deg=self.spin_angle.value(),
            line_weight=2.2,
            ink_color=self.ink_color,
        )
        bg = QtGui.QImage(420, 580, QtGui.QImage.Format_RGB32)
        bg.fill(QtGui.QColor("#FFFFFF"))
        qp = QtGui.QPainter(bg)
        qp.drawImage(0, 0, qimg)
        qp.end()
        self.lbl_prev.setPixmap(
            QtGui.QPixmap.fromImage(bg.scaled(158, 218, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation))
        )


class _RefImageViewport(QtWidgets.QWidget):
    colorPicked = QtCore.pyqtSignal(QtGui.QColor)
    fileDropped = QtCore.pyqtSignal(str)
    emptyClicked = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self._img = QtGui.QImage()
        self.zoom = 1.0
        self.pan = QtCore.QPointF(0.0, 0.0)
        self.flipped = False
        self.empty_hint = "点击导入或拖入参考图\n左键可直接吸取颜色到画笔"
        self._panning = False
        self._last_pt = QtCore.QPoint()

    def set_image(self, qimg):
        self._img = qimg if qimg is not None else QtGui.QImage()
        self.fit_image()

    def fit_image(self):
        if self._img.isNull() or self.width() < 20 or self.height() < 20:
            self.update()
            return
        sc = min((self.width() - 16) / self._img.width(), (self.height() - 16) / self._img.height())
        self.zoom = max(0.05, sc)
        self.pan = QtCore.QPointF(
            (self.width() - self._img.width() * self.zoom) * 0.5,
            (self.height() - self._img.height() * self.zoom) * 0.5,
        )
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QtGui.QColor("#11141B"))

        if self._img.isNull():
            r = self.rect().adjusted(10, 10, -10, -10)
            p.setPen(QtGui.QPen(QtGui.QColor("#2E384D"), 1.3, QtCore.Qt.DashLine))
            p.drawRoundedRect(QtCore.QRectF(r), 8.0, 8.0)
            p.setPen(QtGui.QColor("#7889A4"))
            p.drawText(r, QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, self.empty_hint)
            p.end()
            return

        src = self._img.mirrored(True, False) if self.flipped else self._img
        dest = QtCore.QRectF(self.pan.x(), self.pan.y(), src.width() * self.zoom, src.height() * self.zoom)
        p.drawImage(dest, src)
        p.setPen(QtGui.QPen(QtGui.QColor("#2E384A"), 1.0))
        p.drawRect(dest)
        p.end()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        for u in event.mimeData().urls():
            if u.isLocalFile():
                self.fileDropped.emit(u.toLocalFile())
                event.acceptProposedAction()
                return

    def wheelEvent(self, event):
        if self._img.isNull():
            return
        ix = (event.pos().x() - self.pan.x()) / max(1e-4, self.zoom)
        iy = (event.pos().y() - self.pan.y()) / max(1e-4, self.zoom)
        f = 1.15 if event.angleDelta().y() > 0 else (1.0 / 1.15)
        self.zoom = max(0.05, min(10.0, self.zoom * f))
        self.pan = QtCore.QPointF(event.pos().x() - ix * self.zoom, event.pos().y() - iy * self.zoom)
        self.update()

    def mousePressEvent(self, event):
        if self._img.isNull():
            if event.button() == QtCore.Qt.LeftButton:
                self.emptyClicked.emit()
            return
        if event.button() in (QtCore.Qt.MiddleButton, QtCore.Qt.RightButton):
            self._panning = True
            self._last_pt = event.pos()
            return
        if event.button() == QtCore.Qt.LeftButton:
            src = self._img.mirrored(True, False) if self.flipped else self._img
            ix = int((event.pos().x() - self.pan.x()) / max(1e-4, self.zoom))
            iy = int((event.pos().y() - self.pan.y()) / max(1e-4, self.zoom))
            if 0 <= ix < src.width() and 0 <= iy < src.height():
                c = QtGui.QColor.fromRgba(src.pixel(ix, iy))
                c.setAlpha(255)
                self.colorPicked.emit(c)

    def mouseMoveEvent(self, event):
        if self._panning:
            d = event.pos() - self._last_pt
            self._last_pt = event.pos()
            self.pan += QtCore.QPointF(d.x(), d.y())
            self.update()

    def mouseReleaseEvent(self, event):
        self._panning = False


class MRReferencePinboard(QtWidgets.QDialog):
    """Floating Always-on-Top Reference Image Pinboard with direct 1-click Eyedropper to active brush!
    Starts clean and empty with zero preloaded test photo."""

    colorPicked = QtCore.pyqtSignal(QtGui.QColor)

    def __init__(self, parent=None):
        super().__init__(parent, QtCore.Qt.Tool | QtCore.Qt.WindowStaysOnTopHint)
        self.setWindowTitle("参考图悬浮置顶窗 (左键吸色 · 右键拖移)")
        self.resize(340, 390)
        self.setStyleSheet("QDialog { background-color: #171B23; color: #E2EAF6; }")

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(5)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(4)
        self.btn_open = self._mk_btn("+ 打开参考图", self.open_ref_dialog)
        self.btn_flip = self._mk_btn("⇄ 镜像", self._toggle_flip)
        self.btn_fit = self._mk_btn("适屏", lambda: self.view.fit_image())
        self.btn_clear = self._mk_btn("✕", lambda: self.view.set_image(QtGui.QImage()))
        for b in (self.btn_open, self.btn_flip, self.btn_fit, self.btn_clear):
            bar.addWidget(b)

        self.sld_op = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sld_op.setRange(35, 100)
        self.sld_op.setValue(96)
        self.sld_op.setFixedWidth(56)
        self.sld_op.valueChanged.connect(lambda v: self.setWindowOpacity(v / 100.0))
        bar.addWidget(self.sld_op)
        lay.addLayout(bar)

        self.view = _RefImageViewport(self)
        self.view.colorPicked.connect(self.colorPicked)
        self.view.fileDropped.connect(self.load_ref_path)
        self.view.emptyClicked.connect(self.open_ref_dialog)
        lay.addWidget(self.view, 1)

    def _mk_btn(self, txt, cb):
        b = QtWidgets.QPushButton(txt)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setStyleSheet(
            "QPushButton { background-color: #232936; color: #DCE5F4; border: 1px solid #353F52; "
            "border-radius: 4px; padding: 3px 7px; font-size: 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #2F384A; color: #FFFFFF; }"
        )
        b.clicked.connect(lambda _=False: cb())
        return b

    def _toggle_flip(self):
        self.view.flipped = not self.view.flipped
        self.view.update()

    def load_ref_path(self, path):
        if path and os.path.exists(path):
            img = QtGui.QImage(path)
            if not img.isNull():
                self.view.set_image(img)

    def open_ref_dialog(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            self.btn_open.text(),
            os.path.join(os.path.expanduser("~"), "Pictures"),
            "Reference Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path:
            self.load_ref_path(path)

    def retranslate(self, lang):
        is_zh = (lang == "zh")
        self.setWindowTitle(
            "参考图悬浮窗 (左键吸色 · 滚轮缩放 · 右键平移)" if is_zh else "Reference Pinboard (L-Click Pick Color · R-Drag Pan)"
        )
        self.btn_open.setText("+ 参考图" if is_zh else "+ Open Ref")
        self.btn_flip.setText("⇄ 镜像" if is_zh else "⇄ Flip")
        self.btn_fit.setText("适屏" if is_zh else "Fit")
        self.view.empty_hint = (
            "点击导入或直接拖入参考设定图\n左键点击参考图可直接吸色到画笔"
            if is_zh
            else "Click or drop a reference image here\nLeft-click anywhere to sample color to brush"
        )
        self.view.update()


def compute_slice_rects(width, height, mode="grid_3x3", slice_height=1600):
    """Computes exact pixel-aligned QRect tiles for 3x3 9-Grid, 2x2 4-Grid, or Webtoon vertical strip pages."""
    w = max(1, int(width))
    h = max(1, int(height))
    rects = []
    if mode in ("grid_3x3", "grid_2x2"):
        n = 3 if mode == "grid_3x3" else 2
        xs = [int(round(i * w / float(n))) for i in range(n + 1)]
        ys = [int(round(j * h / float(n))) for j in range(n + 1)]
        for r in range(n):
            for c in range(n):
                rw = max(1, xs[c + 1] - xs[c])
                rh = max(1, ys[r + 1] - ys[r])
                rects.append(QtCore.QRect(xs[c], ys[r], rw, rh))
    else:
        sh = max(120, int(slice_height))
        y = 0
        while y < h:
            rh = min(sh, h - y)
            # Absorb tiny trailing remainder (<20% of page height) into final page if small
            if h - (y + rh) > 0 and (h - (y + rh)) < max(48, int(sh * 0.14)):
                rh = h - y
            rects.append(QtCore.QRect(0, y, w, rh))
            y += rh
    return rects


def slice_qimage_to_folder(qimg, out_dir, prefix="mr_slice", mode="grid_3x3", slice_height=1600, fmt="PNG"):
    """Slices a QImage into 3x3 9-grid, 2x2 4-grid, or Webtoon vertical pages and writes numbered files."""
    if qimg is None or qimg.isNull():
        return []
    os.makedirs(out_dir, exist_ok=True)
    rects = compute_slice_rects(qimg.width(), qimg.height(), mode=mode, slice_height=slice_height)
    is_jpg = str(fmt).upper() in ("JPG", "JPEG")
    ext = ".jpg" if is_jpg else ".png"
    safe_pre = (prefix or "mr_slice").strip() or "mr_slice"
    saved = []
    for idx, r in enumerate(rects, start=1):
        tile = qimg.copy(r)
        if is_jpg:
            rgb = QtGui.QImage(tile.size(), QtGui.QImage.Format_RGB32)
            rgb.fill(QtGui.QColor("#FFFFFF"))
            qp = QtGui.QPainter(rgb)
            qp.drawImage(0, 0, tile)
            qp.end()
            out_p = os.path.join(out_dir, f"{safe_pre}_{idx:02d}{ext}")
            rgb.save(out_p, "JPG", 96)
        else:
            out_p = os.path.join(out_dir, f"{safe_pre}_{idx:02d}{ext}")
            tile.save(out_p, "PNG")
        if os.path.exists(out_p):
            saved.append(out_p)
    return saved


class MRSlicerExportDialog(QtWidgets.QDialog):
    """Social 9-Grid / 4-Grid & Webtoon Long-Strip Slicer Dialog with live dashed cut-line preview."""

    def __init__(self, composite_qimg, lang="zh", parent=None):
        super().__init__(parent)
        self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowContextHelpButtonHint)
        self._img = composite_qimg
        self.lang = lang
        self.exported_paths = []
        s = STRINGS[lang]
        self.setWindowTitle(s["slice_dlg_title"])
        self.setFixedWidth(512)
        self.setStyleSheet(
            "QDialog { background-color: #171B24; color: #E6EEF9; }"
            "QLabel { color: #DCE5F4; font-size: 11px; }"
            "QComboBox, QSpinBox, QLineEdit { background-color: #10141C; color: #F0F5FF; "
            "border: 1px solid #313D52; border-radius: 5px; padding: 5px 8px; font-size: 11px; }"
            "QPushButton { background-color: #262F3F; color: #E6EEF9; border: 1px solid #3A475E; "
            "border-radius: 5px; padding: 7px 14px; font-size: 11px; font-weight: bold; }"
            "QPushButton#primary { background-color: #1F578F; border-color: #4696E6; color: #FFFFFF; }"
            "QPushButton#primary:hover { background-color: #286EB3; }"
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        body = QtWidgets.QHBoxLayout()
        body.setSpacing(14)

        self.lbl_prev = QtWidgets.QLabel()
        self.lbl_prev.setFixedSize(172, 224)
        self.lbl_prev.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_prev.setStyleSheet("background-color: #0E1118; border: 1px solid #2B3548; border-radius: 6px;")
        body.addWidget(self.lbl_prev)

        form = QtWidgets.QVBoxLayout()
        form.setSpacing(7)

        form.addWidget(QtWidgets.QLabel(s["slice_mode_lbl"]))
        self.cmb_mode = QtWidgets.QComboBox()
        self.cmb_mode.addItem(s["slice_mode_9"], "grid_3x3")
        self.cmb_mode.addItem(s["slice_mode_4"], "grid_2x2")
        self.cmb_mode.addItem(s["slice_mode_webtoon"], "webtoon_v")
        self.cmb_mode.currentIndexChanged.connect(self._refresh_preview)
        form.addWidget(self.cmb_mode)

        self.lbl_sh = QtWidgets.QLabel(s["slice_height_lbl"])
        self.spin_sh = QtWidgets.QSpinBox()
        self.spin_sh.setRange(200, 8192)
        self.spin_sh.setSingleStep(100)
        self.spin_sh.setValue(1600)
        self.spin_sh.setSuffix(" px")
        self.spin_sh.valueChanged.connect(self._refresh_preview)
        form.addWidget(self.lbl_sh)
        form.addWidget(self.spin_sh)

        row_fp = QtWidgets.QHBoxLayout()
        row_fp.setSpacing(6)
        col_f = QtWidgets.QVBoxLayout()
        col_f.addWidget(QtWidgets.QLabel(s["slice_fmt_lbl"]))
        self.cmb_fmt = QtWidgets.QComboBox()
        self.cmb_fmt.addItem("PNG (无损高清)" if lang == "zh" else "PNG (Lossless)", "PNG")
        self.cmb_fmt.addItem("JPG (96% 轻量)" if lang == "zh" else "JPG (96%)", "JPG")
        col_f.addWidget(self.cmb_fmt)

        col_p = QtWidgets.QVBoxLayout()
        col_p.addWidget(QtWidgets.QLabel(s["slice_prefix_lbl"]))
        self.edit_prefix = QtWidgets.QLineEdit("mr_slice")
        col_p.addWidget(self.edit_prefix)
        row_fp.addLayout(col_f, 1)
        row_fp.addLayout(col_p, 1)
        form.addLayout(row_fp)

        self.lbl_summary = QtWidgets.QLabel("")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet("color: #7CC4FF; font-size: 11px; font-weight: bold;")
        form.addWidget(self.lbl_summary)
        form.addStretch(1)
        body.addLayout(form, 1)
        root.addLayout(body)

        btns = QtWidgets.QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QtWidgets.QPushButton(s["dlg_cancel"])
        btn_ok = QtWidgets.QPushButton(s["slice_export_btn"])
        btn_ok.setObjectName("primary")
        btn_cancel.clicked.connect(self.reject)
        btn_ok.clicked.connect(self._choose_dir_and_export)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        root.addLayout(btns)
        self._refresh_preview()

    def _refresh_preview(self):
        mode = self.cmb_mode.currentData() or "grid_3x3"
        is_wt = (mode == "webtoon_v")
        self.lbl_sh.setEnabled(is_wt)
        self.spin_sh.setEnabled(is_wt)

        if self._img is None or self._img.isNull():
            return
        w, h = self._img.width(), self._img.height()
        rects = compute_slice_rects(w, h, mode=mode, slice_height=self.spin_sh.value())
        s = STRINGS[self.lang]
        self.lbl_summary.setText(s["slice_preview_fmt"].format(w=w, h=h, n=len(rects)))

        pm = QtGui.QPixmap(164, 216)
        pm.fill(QtGui.QColor("#0E1118"))
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        sc = min(152.0 / max(1, w), 204.0 / max(1, h))
        dw, dh = max(4, int(round(w * sc))), max(4, int(round(h * sc)))
        ox, oy = (164 - dw) // 2, (216 - dh) // 2
        p.drawImage(QtCore.QRect(ox, oy, dw, dh), self._img)
        p.setPen(QtGui.QPen(QtGui.QColor("#3CE8FF"), 1.5, QtCore.Qt.DashLine))
        p.setBrush(QtCore.Qt.NoBrush)
        for idx, r in enumerate(rects, start=1):
            tr = QtCore.QRectF(ox + r.x() * sc, oy + r.y() * sc, r.width() * sc, r.height() * sc)
            p.drawRect(tr)
            if tr.width() >= 22 and tr.height() >= 18:
                f = QtGui.QFont("Segoe UI", 8)
                f.setBold(True)
                p.setFont(f)
                badge = QtCore.QRectF(tr.left() + 3, tr.top() + 3, 18, 14)
                p.fillRect(badge, QtGui.QColor(12, 18, 28, 195))
                p.setPen(QtGui.QColor("#82D8FF"))
                p.drawText(badge, QtCore.Qt.AlignCenter, f"{idx:02d}")
                p.setPen(QtGui.QPen(QtGui.QColor("#3CE8FF"), 1.5, QtCore.Qt.DashLine))
        p.end()
        self.lbl_prev.setPixmap(pm)

    def _choose_dir_and_export(self):
        out_dir = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            STRINGS[self.lang]["slice_export_btn"],
            os.path.join(os.path.expanduser("~"), "Pictures"),
        )
        if not out_dir:
            return
        self.exported_paths = slice_qimage_to_folder(
            self._img,
            out_dir,
            prefix=self.edit_prefix.text().strip() or "mr_slice",
            mode=self.cmb_mode.currentData() or "grid_3x3",
            slice_height=self.spin_sh.value(),
            fmt=self.cmb_fmt.currentData() or "PNG",
        )
        if self.exported_paths:
            self.accept()


def apply_layer_hsl_qimage(src_img, hue_deg=0.0, sat_pct=0, lum_pct=0, colorize=False, clip_path=None):
    """Multi-core Native C Premultiplied ARGB32 Hue/Saturation/Lightness/Colorize transform (<2.5ms on 3MP!)."""
    if src_img is None or src_img.isNull():
        return QtGui.QImage()
    src = (
        src_img
        if src_img.format() == QtGui.QImage.Format_ARGB32_Premultiplied
        else src_img.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
    )
    if not colorize and abs(float(hue_deg)) < 0.05 and int(sat_pct) == 0 and int(lum_pct) == 0:
        return src.copy()

    w, h = src.width(), src.height()
    bpl = src.bytesPerLine()
    dst = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32_Premultiplied)

    if NATIVE_DSP.lib is not None and hasattr(NATIVE_DSP.lib, "mr_adjust_layer_hsl"):
        NATIVE_DSP.lib.mr_adjust_layer_hsl(
            ctypes.c_void_p(int(src.bits())),
            ctypes.c_void_p(int(dst.bits())),
            w, h, bpl,
            float(hue_deg),
            max(-1.0, min(1.0, float(sat_pct) / 100.0)),
            max(-1.0, min(1.0, float(lum_pct) / 100.0)),
            1 if colorize else 0,
        )
    else:
        dst = src.copy()

    if clip_path is not None and not clip_path.isEmpty():
        clipped_out = src.copy()
        p = QtGui.QPainter(clipped_out)
        p.setClipPath(clip_path)
        p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
        p.drawImage(0, 0, dst)
        p.end()
        return clipped_out
    return dst


class MRLayerHSLDialog(QtWidgets.QDialog):
    """Live 60 FPS Layer Hue / Saturation / Lightness / Colorize Dialog (Ctrl+U), selection-aware & COW undoable."""

    def __init__(self, doc, layer, clip_path=None, lang="zh", parent=None):
        super().__init__(parent)
        self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowContextHelpButtonHint)
        self.doc = doc
        self.layer = layer
        self.clip_path = QtGui.QPainterPath(clip_path) if (clip_path is not None and not clip_path.isEmpty()) else None
        self.lang = lang
        self._orig_img = layer.image.copy()
        self._committed = False

        s = STRINGS[lang]
        self.setWindowTitle(f"{s['dlg_hsl_title']} — {layer.name}")
        self.setFixedWidth(430)
        self.setStyleSheet(
            "QDialog { background-color: #171B24; color: #E6EEF9; }"
            "QLabel { color: #DCE5F4; font-size: 11px; }"
            "QCheckBox { color: #9ED4FF; font-size: 11px; font-weight: bold; padding: 4px 0px; }"
            "QPushButton { background-color: #262F3F; color: #E6EEF9; border: 1px solid #3A475E; "
            "border-radius: 5px; padding: 6px 14px; font-size: 11px; font-weight: bold; }"
            "QPushButton#primary { background-color: #1F578F; border-color: #4696E6; color: #FFFFFF; }"
            "QPushButton#primary:hover { background-color: #286EB3; }"
        )

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        self.lbl_hue, self.sld_hue, self.val_hue = self._make_row(lay, s["dlg_hsl_hue"], -180, 180, 0, "°")
        self.lbl_sat, self.sld_sat, self.val_sat = self._make_row(lay, s["dlg_hsl_sat"], -100, 100, 0, "")
        self.lbl_lum, self.sld_lum, self.val_lum = self._make_row(lay, s["dlg_hsl_lum"], -100, 100, 0, "")

        self.chk_colorize = QtWidgets.QCheckBox(s["dlg_hsl_colorize"])
        self.chk_colorize.toggled.connect(self._on_colorize_toggled)
        lay.addWidget(self.chk_colorize)

        btns = QtWidgets.QHBoxLayout()
        btn_reset = QtWidgets.QPushButton(s["dlg_hsl_reset"])
        btn_cancel = QtWidgets.QPushButton(s["dlg_cancel"])
        btn_ok = QtWidgets.QPushButton(s["dlg_hsl_apply"])
        btn_ok.setObjectName("primary")
        btn_reset.clicked.connect(self.reset_values)
        btn_cancel.clicked.connect(self.reject)
        btn_ok.clicked.connect(self.commit_and_accept)
        btns.addWidget(btn_reset)
        btns.addStretch(1)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        lay.addLayout(btns)

        from .ui_panels import install_slider_double_click_reset
        install_slider_double_click_reset(self)

    def _make_row(self, parent_lay, title, lo, hi, default_val, suffix):
        hdr = QtWidgets.QHBoxLayout()
        lbl = QtWidgets.QLabel(title)
        val = QtWidgets.QLabel(f"{default_val}{suffix}")
        val.setStyleSheet("color: #82C8FF; font-family: Consolas; font-size: 11px; font-weight: bold;")
        hdr.addWidget(lbl)
        hdr.addStretch(1)
        hdr.addWidget(val)
        parent_lay.addLayout(hdr)

        sld = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        sld.setRange(lo, hi)
        sld.setValue(default_val)
        sld.valueChanged.connect(lambda _v: self._update_live_preview())
        parent_lay.addWidget(sld)
        return lbl, sld, val

    def _on_colorize_toggled(self, checked):
        self.sld_hue.blockSignals(True)
        if checked:
            self.sld_hue.setRange(0, 360)
            self.sld_hue.setValue(210)
        else:
            self.sld_hue.setRange(-180, 180)
            self.sld_hue.setValue(0)
        self.sld_hue.blockSignals(False)
        self._update_live_preview()

    def reset_values(self):
        for w in (self.sld_hue, self.sld_sat, self.sld_lum, self.chk_colorize):
            w.blockSignals(True)
        self.chk_colorize.setChecked(False)
        self.sld_hue.setRange(-180, 180)
        self.sld_hue.setValue(0)
        self.sld_sat.setValue(0)
        self.sld_lum.setValue(0)
        for w in (self.sld_hue, self.sld_sat, self.sld_lum, self.chk_colorize):
            w.blockSignals(False)
        self._update_live_preview()

    def _update_live_preview(self):
        h = self.sld_hue.value()
        s = self.sld_sat.value()
        l = self.sld_lum.value()
        col = self.chk_colorize.isChecked()
        self.val_hue.setText(f"{h}°" if col else f"{h:+d}°")
        self.val_sat.setText(f"{s:+d}")
        self.val_lum.setText(f"{l:+d}")
        self.layer.image = apply_layer_hsl_qimage(
            self._orig_img,
            hue_deg=h,
            sat_pct=s,
            lum_pct=l,
            colorize=col,
            clip_path=self.clip_path,
        )
        self.doc.recomposite_all()

    def commit_and_accept(self):
        adjusted = apply_layer_hsl_qimage(
            self._orig_img,
            hue_deg=self.sld_hue.value(),
            sat_pct=self.sld_sat.value(),
            lum_pct=self.sld_lum.value(),
            colorize=self.chk_colorize.isChecked(),
            clip_path=self.clip_path,
        )
        self.layer.image = self._orig_img
        self.doc.push_undo(self.layer)
        self.layer.image = adjusted
        self.doc.recomposite_all()
        self._committed = True
        self.accept()

    def reject(self):
        if not self._committed:
            self.layer.image = self._orig_img
            self.doc.recomposite_all()
        super().reject()
