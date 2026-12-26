from PyQt5 import QtCore, QtGui, QtWidgets


class _TimelineTracksCanvas(QtWidgets.QWidget):
    """Custom QPainter Multi-Track NLE Canvas rendering:
    - Top Timecode Ruler (00:00, 00:01, 00:02...)
    - V2 PiP / Overlay Track (draggable start_time blocks + chroma-key badges)
    - V1 Main Video Track (proportional clip blocks, filmstrip thumbnails, grade/motion badges, xfade transition pills)
    - A1 / BGM Audio Track (real FFmpeg showwavespic waveforms + clip audio waveforms)
    - Interactive Red Playhead Needle across all tracks
    """

    globalTimeScrubbed = QtCore.pyqtSignal(float)
    v1ClipSelected = QtCore.pyqtSignal(int)
    v2PipSelected = QtCore.pyqtSignal(int)
    v2PipDragStarted = QtCore.pyqtSignal()
    v2PipMoved = QtCore.pyqtSignal(int, float)

    RULER_H = 24
    V2_Y = 26
    V2_H = 38
    V1_Y = 68
    V1_H = 62
    A1_Y = 134
    A1_H = 42
    TOTAL_H = 180

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.TOTAL_H)
        self.setMouseTracking(True)
        self.px_per_sec = 86.0

        self.clips = []
        self.pip_overlays = []
        self.selected_v1 = -1
        self.selected_v2 = -1
        self.playhead_sec = 0.0

        self.bgm_title = ""
        self.bgm_waveform = QtGui.QImage()
        self.clip_waveforms = {}  # uid -> QImage

        self._scrubbing = False
        self._dragging_pip_idx = -1
        self._pip_drag_offset_sec = 0.0
        self._pip_drag_notified = False

    def total_duration(self):
        v1_dur = sum(c.effective_duration for c in self.clips)
        v2_dur = max((p.start_time + p.duration for p in self.pip_overlays), default=0.0)
        return max(v1_dur, v2_dur, 0.0)

    def sync_content_width(self, viewport_w=600):
        tot = max(6.0, self.total_duration() + 2.5)
        w = max(viewport_w, int(round(tot * self.px_per_sec)) + 48)
        if self.width() != w:
            self.setMinimumWidth(w)
            self.resize(w, self.TOTAL_H)
        self.update()

    def sec_to_x(self, sec):
        return 10.0 + max(0.0, float(sec)) * self.px_per_sec

    def x_to_sec(self, x):
        return max(0.0, (float(x) - 10.0) / max(10.0, self.px_per_sec))

    def _v1_spans(self):
        spans = []
        cur = 0.0
        for idx, c in enumerate(self.clips):
            dur = c.effective_duration
            spans.append((idx, cur, cur + dur, c))
            cur += dur
        return spans

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)

        w = self.width()
        p.fillRect(self.rect(), QtGui.QColor("#11141B"))

        # Track lane backgrounds
        p.fillRect(QtCore.QRect(0, 0, w, self.RULER_H), QtGui.QColor("#171B24"))
        p.fillRect(QtCore.QRect(0, self.V2_Y, w, self.V2_H), QtGui.QColor("#141822"))
        p.fillRect(QtCore.QRect(0, self.V1_Y, w, self.V1_H), QtGui.QColor("#161B26"))
        p.fillRect(QtCore.QRect(0, self.A1_Y, w, self.A1_H), QtGui.QColor("#121820"))

        # Subtle horizontal track dividers
        p.setPen(QtGui.QPen(QtGui.QColor("#202736"), 1))
        for y in (self.RULER_H, self.V2_Y + self.V2_H + 1, self.V1_Y + self.V1_H + 1):
            p.drawLine(0, y, w, y)

        # 1. Timecode Ruler ticks & labels
        self._draw_ruler(p, w)

        # 2. V2 PiP / Sticker Overlay blocks
        self._draw_v2_track(p)

        # 3. V1 Main Video clips + xfade transition pills
        spans = self._v1_spans()
        self._draw_v1_track(p, spans)

        # 4. A1 Audio & Waveform lane
        self._draw_a1_track(p, spans)

        # 5. Playhead red needle + top handle
        px = self.sec_to_x(self.playhead_sec)
        p.setPen(QtGui.QPen(QtGui.QColor("#FF4A5A"), 2.0))
        p.drawLine(QtCore.QPointF(px, 4.0), QtCore.QPointF(px, self.TOTAL_H))

        head = QtGui.QPolygonF([
            QtCore.QPointF(px - 6.5, 1.0),
            QtCore.QPointF(px + 6.5, 1.0),
            QtCore.QPointF(px + 6.5, 9.0),
            QtCore.QPointF(px, 15.0),
            QtCore.QPointF(px - 6.5, 9.0),
        ])
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor("#FF4A5A"))
        p.drawPolygon(head)

        p.end()

    def _draw_ruler(self, p, width):
        if self.px_per_sec >= 120:
            major_step = 1.0
        elif self.px_per_sec >= 55:
            major_step = 2.0
        else:
            major_step = 5.0
        minor_step = major_step / 4.0

        max_sec = self.x_to_sec(width) + major_step
        f = QtGui.QFont("Consolas", 8)
        p.setFont(f)

        t = 0.0
        idx = 0
        while t <= max_sec:
            x = self.sec_to_x(t)
            is_major = (idx % 4 == 0)
            if is_major:
                p.setPen(QtGui.QPen(QtGui.QColor("#4B5972"), 1))
                p.drawLine(QtCore.QPointF(x, 12), QtCore.QPointF(x, self.RULER_H))
                # Vertical subtle gridline through tracks
                p.setPen(QtGui.QPen(QtGui.QColor(38, 46, 62, 110), 1, QtCore.Qt.DotLine))
                p.drawLine(QtCore.QPointF(x, self.RULER_H + 1), QtCore.QPointF(x, self.TOTAL_H))

                mm = int(t) // 60
                ss = t - mm * 60
                lbl = f"{mm:02d}:{ss:04.1f}" if major_step < 2.0 else f"{mm:02d}:{int(round(ss)):02d}"
                p.setPen(QtGui.QColor("#92A3BE"))
                p.drawText(QtCore.QPointF(x + 3, 11), lbl)
            else:
                p.setPen(QtGui.QPen(QtGui.QColor("#2E3748"), 1))
                p.drawLine(QtCore.QPointF(x, 18), QtCore.QPointF(x, self.RULER_H))
            t += minor_step
            idx += 1

    def _draw_v2_track(self, p):
        if not self.pip_overlays:
            p.setPen(QtGui.QColor("#3E4A61"))
            f = QtGui.QFont("Microsoft YaHei UI", 8)
            p.setFont(f)
            p.drawText(
                QtCore.QRectF(14, self.V2_Y, 520, self.V2_H),
                QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                "V2 — PiP / Cutout Sticker Overlay Track",
            )
            return

        for idx, pip in enumerate(self.pip_overlays):
            x0 = self.sec_to_x(pip.start_time)
            bw = max(36.0, pip.duration * self.px_per_sec)
            rect = QtCore.QRectF(x0, self.V2_Y + 3, bw, self.V2_H - 6)
            sel = (idx == self.selected_v2)

            p.setPen(QtGui.QPen(QtGui.QColor("#B77BFF" if sel else "#664696"), 2.0 if sel else 1.2))
            p.setBrush(QtGui.QColor("#34244F" if sel else "#261C3B"))
            p.drawRoundedRect(rect, 5.0, 5.0)

            text_x = rect.left() + 6
            if pip.thumb is not None and not pip.thumb.isNull() and rect.width() > 54:
                th_rect = QtCore.QRectF(rect.left() + 4, rect.top() + 3, 36, rect.height() - 6)
                p.save()
                clip_path = QtGui.QPainterPath()
                clip_path.addRoundedRect(th_rect, 3.0, 3.0)
                p.setClipPath(clip_path)
                p.drawImage(th_rect, pip.thumb)
                p.restore()
                text_x = th_rect.right() + 6

            f = QtGui.QFont("Microsoft YaHei UI", 8)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QtGui.QColor("#EFE6FF"))
            key_tag = f" [{pip.chroma_key.upper()}]" if pip.chroma_key != "none" else ""
            label = f"PiP: {pip.title}{key_tag} ({pip.scale_pct}%)"
            avail_w = max(0.0, rect.right() - text_x - 5)
            elided = QtGui.QFontMetrics(f).elidedText(label, QtCore.Qt.ElideRight, int(avail_w))
            p.drawText(
                QtCore.QRectF(text_x, rect.top(), avail_w, rect.height()),
                QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                elided,
            )

    def _draw_v1_track(self, p, spans):
        for idx, t0, t1, clip in spans:
            x0 = self.sec_to_x(t0)
            bw = max(32.0, (t1 - t0) * self.px_per_sec - 1.5)
            rect = QtCore.QRectF(x0, self.V1_Y + 3, bw, self.V1_H - 6)
            sel = (idx == self.selected_v1 and self.selected_v2 < 0)

            grad = QtGui.QLinearGradient(rect.topLeft(), rect.bottomLeft())
            if sel:
                grad.setColorAt(0.0, QtGui.QColor("#274770"))
                grad.setColorAt(1.0, QtGui.QColor("#1C3352"))
            else:
                grad.setColorAt(0.0, QtGui.QColor("#222B3A"))
                grad.setColorAt(1.0, QtGui.QColor("#1A212D"))

            p.setPen(QtGui.QPen(QtGui.QColor("#4CA8FF" if sel else "#344157"), 2.0 if sel else 1.0))
            p.setBrush(QtGui.QBrush(grad))
            p.drawRoundedRect(rect, 6.0, 6.0)

            # Filmstrip thumbnail inside clip block
            inner = rect.adjusted(4, 4, -4, -4)
            text_left = inner.left() + 3
            if clip.thumb is not None and not clip.thumb.isNull() and inner.width() >= 48:
                tw = min(72.0, inner.width() * 0.44)
                th_rect = QtCore.QRectF(inner.left(), inner.top(), tw, inner.height())
                p.save()
                cpath = QtGui.QPainterPath()
                cpath.addRoundedRect(th_rect, 4.0, 4.0)
                p.setClipPath(cpath)
                p.fillRect(th_rect, QtGui.QColor("#0D1016"))
                scaled = clip.thumb.scaled(
                    int(max(8, tw)), int(max(8, th_rect.height())),
                    QtCore.Qt.KeepAspectRatioByExpanding, QtCore.Qt.SmoothTransformation,
                )
                sx = max(0, (scaled.width() - int(tw)) // 2)
                sy = max(0, (scaled.height() - int(th_rect.height())) // 2)
                p.drawImage(
                    th_rect.topLeft(),
                    scaled.copy(sx, sy, int(tw), int(th_rect.height())),
                )
                p.restore()
                text_left = th_rect.right() + 6

            # Clip title & badges
            avail_w = max(0.0, inner.right() - text_left)
            if avail_w > 18:
                f_title = QtGui.QFont("Microsoft YaHei UI", 8)
                f_title.setBold(True)
                p.setFont(f_title)
                p.setPen(QtGui.QColor("#F0F5FF"))
                raw_title = f"{idx + 1}. {clip.title}"
                el_t = QtGui.QFontMetrics(f_title).elidedText(raw_title, QtCore.Qt.ElideRight, int(avail_w))
                p.drawText(
                    QtCore.QRectF(text_left, inner.top() + 1, avail_w, 18),
                    QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                    el_t,
                )

                badges = [f"{clip.effective_duration:.1f}s"]
                if abs(clip.speed - 1.0) > 0.01:
                    badges.append(f"{clip.speed:g}x")
                if clip.reverse:
                    badges.append("REV")
                if getattr(clip, "has_paint_overlay", lambda: False)():
                    badges.append("DRAW")
                if getattr(clip, "has_advanced_retouch", lambda: False)():
                    badges.append("RET")
                elif clip.has_color_adjustments():
                    badges.append("LUT")
                if clip.motion != "none":
                    badges.append("CAM")
                if clip.subtitle.strip():
                    badges.append("CC")

                f_sub = QtGui.QFont("Consolas", 8)
                p.setFont(f_sub)
                p.setPen(QtGui.QColor("#8CC4FF" if sel else "#8D9EB8"))
                b_txt = " · ".join(badges)
                el_b = QtGui.QFontMetrics(f_sub).elidedText(b_txt, QtCore.Qt.ElideRight, int(avail_w))
                p.drawText(
                    QtCore.QRectF(text_left, inner.bottom() - 17, avail_w, 16),
                    QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                    el_b,
                )

        # Draw xfade transition pills across clip junctions
        for idx, t0, _t1, clip in spans:
            if idx > 0 and clip.transition != "none":
                jx = self.sec_to_x(t0)
                pill = QtCore.QRectF(jx - 13, self.V1_Y + self.V1_H / 2.0 - 9, 26, 18)
                p.setPen(QtGui.QPen(QtGui.QColor("#FFD257"), 1.2))
                p.setBrush(QtGui.QColor("#382B12"))
                p.drawRoundedRect(pill, 5.0, 5.0)
                f_tr = QtGui.QFont("Segoe UI Symbol", 8)
                f_tr.setBold(True)
                p.setFont(f_tr)
                p.setPen(QtGui.QColor("#FFE28A"))
                p.drawText(pill, QtCore.Qt.AlignCenter, "⇄")

    def _draw_a1_track(self, p, spans):
        tot_dur = self.total_duration()
        if self.bgm_title and tot_dur > 0.05:
            x0 = self.sec_to_x(0.0)
            bw = max(48.0, tot_dur * self.px_per_sec)
            rect = QtCore.QRectF(x0, self.A1_Y + 3, bw, self.A1_H - 6)
            p.setPen(QtGui.QPen(QtGui.QColor("#2D7F76"), 1.2))
            p.setBrush(QtGui.QColor("#142C2B"))
            p.drawRoundedRect(rect, 5.0, 5.0)

            if not self.bgm_waveform.isNull():
                p.drawImage(rect.adjusted(3, 2, -3, -2), self.bgm_waveform)

            f = QtGui.QFont("Microsoft YaHei UI", 8)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QtGui.QColor("#A8FFF0"))
            p.drawText(
                rect.adjusted(7, 2, -6, -2),
                QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft,
                f"♪ BGM: {self.bgm_title}",
            )
            return

        # Otherwise draw per-clip original audio blocks / waveforms
        any_clip_audio = False
        for _idx, t0, t1, clip in spans:
            if clip.has_audio:
                any_clip_audio = True
                x0 = self.sec_to_x(t0)
                bw = max(28.0, (t1 - t0) * self.px_per_sec - 1.5)
                rect = QtCore.QRectF(x0, self.A1_Y + 3, bw, self.A1_H - 6)
                muted = clip.muted or clip.volume <= 0.01
                p.setPen(QtGui.QPen(QtGui.QColor("#475163" if muted else "#2E7B8C"), 1.0))
                p.setBrush(QtGui.QColor("#1A1E26" if muted else "#142934"))
                p.drawRoundedRect(rect, 5.0, 5.0)

                wf = self.clip_waveforms.get(clip.uid)
                if wf is not None and not wf.isNull() and not muted:
                    p.drawImage(rect.adjusted(2, 2, -2, -2), wf)

                f = QtGui.QFont("Consolas", 8)
                p.setFont(f)
                p.setPen(QtGui.QColor("#788397" if muted else "#9BE8FF"))
                tag = "MUTE" if muted else f"A1 {int(round(clip.volume * 100))}%"
                p.drawText(rect.adjusted(6, 1, -4, -1), QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft, tag)

        if not any_clip_audio:
            p.setPen(QtGui.QColor("#3E4A61"))
            f = QtGui.QFont("Microsoft YaHei UI", 8)
            p.setFont(f)
            p.drawText(
                QtCore.QRectF(14, self.A1_Y, 520, self.A1_H),
                QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                "A1 — Audio & FFmpeg Waveform Track (Import Video with Audio or Add BGM)",
            )

    # ---------------- Mouse Scrubbing, Selection & V2 Dragging ----------------

    def mousePressEvent(self, event):
        if event.button() != QtCore.Qt.LeftButton:
            return
        pos = event.pos()
        t_sec = min(max(0.0, self.x_to_sec(pos.x())), max(0.0, self.total_duration()))

        # Top ruler click -> pure scrub
        if pos.y() <= self.RULER_H + 2:
            self._scrubbing = True
            self.playhead_sec = t_sec
            self.globalTimeScrubbed.emit(t_sec)
            self.update()
            return

        # V2 PiP Track click -> select & start drag
        if self.V2_Y <= pos.y() <= self.V2_Y + self.V2_H:
            for idx in range(len(self.pip_overlays) - 1, -1, -1):
                pip = self.pip_overlays[idx]
                x0 = self.sec_to_x(pip.start_time)
                x1 = x0 + max(36.0, pip.duration * self.px_per_sec)
                if x0 <= pos.x() <= x1:
                    self.selected_v2 = idx
                    self._dragging_pip_idx = idx
                    self._pip_drag_offset_sec = t_sec - pip.start_time
                    self._pip_drag_notified = False
                    self.v2PipSelected.emit(idx)
                    self.playhead_sec = t_sec
                    self.globalTimeScrubbed.emit(t_sec)
                    self.update()
                    return

        # V1 Main Video Track click -> select clip & scrub to exact click point!
        if self.V1_Y <= pos.y() <= self.V1_Y + self.V1_H:
            for idx, t0, t1, _clip in self._v1_spans():
                x0 = self.sec_to_x(t0)
                x1 = x0 + max(32.0, (t1 - t0) * self.px_per_sec)
                if x0 <= pos.x() <= x1:
                    self.selected_v2 = -1
                    self.selected_v1 = idx
                    self.v1ClipSelected.emit(idx)
                    self._scrubbing = True
                    self.playhead_sec = t_sec
                    self.globalTimeScrubbed.emit(t_sec)
                    self.update()
                    return

        # Click anywhere else (A1 or empty space) -> scrub playhead
        self._scrubbing = True
        self.playhead_sec = t_sec
        self.globalTimeScrubbed.emit(t_sec)
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.pos()
        if self._dragging_pip_idx >= 0 and (event.buttons() & QtCore.Qt.LeftButton):
            if not self._pip_drag_notified:
                self._pip_drag_notified = True
                self.v2PipDragStarted.emit()
            t_sec = self.x_to_sec(pos.x())
            new_start = max(0.0, round(t_sec - self._pip_drag_offset_sec, 2))
            self.v2PipMoved.emit(self._dragging_pip_idx, new_start)
            self.sync_content_width(self.parentWidget().width() if self.parentWidget() else 600)
            return

        if self._scrubbing and (event.buttons() & QtCore.Qt.LeftButton):
            t_sec = min(max(0.0, self.x_to_sec(pos.x())), max(0.0, self.total_duration()))
            self.playhead_sec = t_sec
            self.globalTimeScrubbed.emit(t_sec)
            self.update()

    def mouseReleaseEvent(self, event):
        self._scrubbing = False
        self._dragging_pip_idx = -1
        self._pip_drag_notified = False


class MultiTrackTimelineWidget(QtWidgets.QFrame):
    """Fixed left Track Headers (V2 / V1 / A1) + Horizontally Scrollable Multi-Track Canvas."""

    globalTimeScrubbed = QtCore.pyqtSignal(float)
    v1ClipSelected = QtCore.pyqtSignal(int)
    v2PipSelected = QtCore.pyqtSignal(int)
    v2PipDragStarted = QtCore.pyqtSignal()
    v2PipMoved = QtCore.pyqtSignal(int, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(192)
        self.setStyleSheet(
            "MultiTrackTimelineWidget { background-color: #11141B; border: 1px solid #242B39; border-radius: 6px; }"
        )

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Left fixed track headers column (78px)
        hdr_col = QtWidgets.QFrame(self)
        hdr_col.setFixedWidth(82)
        hdr_col.setStyleSheet(
            "QFrame { background-color: #171B24; border-right: 1px solid #252D3D; border-top-left-radius: 6px; border-bottom-left-radius: 6px; }"
        )
        h_lay = QtWidgets.QVBoxLayout(hdr_col)
        h_lay.setContentsMargins(6, 0, 4, 8)
        h_lay.setSpacing(0)

        self.lbl_tc_hdr = QtWidgets.QLabel("TC")
        self.lbl_tc_hdr.setFixedHeight(_TimelineTracksCanvas.RULER_H)
        self.lbl_tc_hdr.setAlignment(QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft)
        self.lbl_tc_hdr.setStyleSheet("color: #6E7E99; font-family: Consolas; font-size: 9px; font-weight: bold; border: none;")

        self.lbl_v2 = QtWidgets.QLabel("V2 画中画")
        self.lbl_v2.setFixedHeight(_TimelineTracksCanvas.V2_H + 4)
        self.lbl_v2.setAlignment(QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft)
        self.lbl_v2.setStyleSheet("color: #C79BFF; font-size: 10px; font-weight: bold; border: none;")

        self.lbl_v1 = QtWidgets.QLabel("V1 主视频")
        self.lbl_v1.setFixedHeight(_TimelineTracksCanvas.V1_H + 4)
        self.lbl_v1.setAlignment(QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft)
        self.lbl_v1.setStyleSheet("color: #7CC2FF; font-size: 10px; font-weight: bold; border: none;")

        self.lbl_a1 = QtWidgets.QLabel("A1 音频波")
        self.lbl_a1.setFixedHeight(_TimelineTracksCanvas.A1_H)
        self.lbl_a1.setAlignment(QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft)
        self.lbl_a1.setStyleSheet("color: #6BE8D8; font-size: 10px; font-weight: bold; border: none;")

        h_lay.addWidget(self.lbl_tc_hdr)
        h_lay.addWidget(self.lbl_v2)
        h_lay.addWidget(self.lbl_v1)
        h_lay.addWidget(self.lbl_a1)
        h_lay.addStretch(1)
        lay.addWidget(hdr_col)

        # Scrollable tracks canvas
        self.scroll = QtWidgets.QScrollArea(self)
        self.scroll.setWidgetResizable(False)
        self.scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
        self.scroll.setStyleSheet("QScrollArea { background-color: #11141B; border: none; }")

        self.canvas = _TimelineTracksCanvas(self.scroll)
        self.scroll.setWidget(self.canvas)
        lay.addWidget(self.scroll, 1)

        self.canvas.globalTimeScrubbed.connect(self.globalTimeScrubbed)
        self.canvas.v1ClipSelected.connect(self.v1ClipSelected)
        self.canvas.v2PipSelected.connect(self.v2PipSelected)
        self.canvas.v2PipDragStarted.connect(self.v2PipDragStarted)
        self.canvas.v2PipMoved.connect(self.v2PipMoved)

    def set_track_labels(self, v2_txt, v1_txt, a1_txt):
        self.lbl_v2.setText(v2_txt)
        self.lbl_v1.setText(v1_txt)
        self.lbl_a1.setText(a1_txt)

    def set_zoom_px_per_sec(self, px_per_sec):
        self.canvas.px_per_sec = max(25.0, min(220.0, float(px_per_sec)))
        self.refresh()

    def set_playhead(self, global_sec, ensure_visible=False):
        self.canvas.playhead_sec = max(0.0, float(global_sec))
        if ensure_visible:
            px = int(self.canvas.sec_to_x(self.canvas.playhead_sec))
            bar = self.scroll.horizontalScrollBar()
            vw = self.scroll.viewport().width()
            if px < bar.value() + 20 or px > bar.value() + vw - 40:
                bar.setValue(max(0, px - int(vw * 0.3)))
        self.canvas.update()

    def refresh(self):
        vw = max(400, self.scroll.viewport().width())
        self.canvas.sync_content_width(vw)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh()
