import os
from PyQt5 import QtCore, QtGui, QtWidgets
from .i18n import STRINGS
from .retouch_engine import (
    HSL_BANDS,
    MRRetouchSession,
    RETOUCH_PRESETS,
    SELECTIVE_COLOR_BANDS,
    delete_user_retouch_preset,
    export_params_as_cube_lut,
    export_qimage_with_options,
    load_cube_lut_file,
    load_user_retouch_presets,
    save_user_retouch_preset,
)
from .retouch_widgets import (
    RetouchCanvasWidget,
    RetouchCurvesWidget,
    RetouchGradingWheelWidget,
    RetouchHistogramWidget,
)
from .async_workers import MRBatchRetouchThread


class MRExportPhotoDialog(QtWidgets.QDialog):
    """Darkroom Export Studio Dialog: Format, Quality, Social/4K/2x Resize, Gallery White Frame & Artist Watermark."""

    def __init__(self, lang="zh", default_2x=False, parent=None):
        super().__init__(parent)
        self.lang = lang
        s = STRINGS[lang]
        self.setWindowTitle(s["ret_exp_dlg_title"])
        self.setMinimumWidth(410)
        self.setStyleSheet(
            "QDialog { background-color: #181C24; color: #E4ECF8; }"
            "QLabel { color: #CBD6E8; font-size: 11px; }"
            "QLineEdit { background-color: #11151C; color: #FFFFFF; border: 1px solid #38465E; border-radius: 4px; padding: 5px 7px; font-size: 11px; }"
            "QPushButton { background-color: #242B38; color: #DCE6F7; border: 1px solid #3B475C; border-radius: 5px; padding: 6px 12px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background-color: #303A4D; }"
        )
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(9)
        form = QtWidgets.QFormLayout()
        form.setSpacing(8)

        self.cmb_fmt = QtWidgets.QComboBox()
        self.cmb_fmt.addItem("JPEG (.jpg)", "jpg")
        self.cmb_fmt.addItem("PNG Lossless (.png)", "png")
        self.cmb_fmt.addItem("WebP (.webp)", "webp")
        form.addRow(s["ret_exp_fmt"], self.cmb_fmt)

        q_wrap = QtWidgets.QHBoxLayout()
        self.sld_qual = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sld_qual.setRange(60, 100)
        self.sld_qual.setValue(96)
        self.lbl_qual = QtWidgets.QLabel("96%")
        self.lbl_qual.setStyleSheet("color: #8AC4FF; font-family: Consolas;")
        self.sld_qual.valueChanged.connect(lambda v: self.lbl_qual.setText(f"{v}%"))
        q_wrap.addWidget(self.sld_qual, 1)
        q_wrap.addWidget(self.lbl_qual)
        form.addRow(s["ret_exp_qual"], q_wrap)

        self.cmb_res = QtWidgets.QComboBox()
        self.cmb_res.addItem(s["ret_exp_res_orig"], ("orig", 0))
        self.cmb_res.addItem(s["ret_exp_res_2x"],   ("2x", 0))
        self.cmb_res.addItem(s["ret_exp_res_4k"],   ("max", 3840))
        self.cmb_res.addItem(s["ret_exp_res_2k"],   ("max", 2048))
        self.cmb_res.addItem(s["ret_exp_res_1k"],   ("max", 1280))
        if default_2x:
            self.cmb_res.setCurrentIndex(1)
        form.addRow(s["ret_exp_res"], self.cmb_res)

        self.cmb_frame = QtWidgets.QComboBox()
        self.cmb_frame.addItem(s["ret_exp_frame_none"],     "none")
        self.cmb_frame.addItem(s["ret_exp_frame_polaroid"], "polaroid")
        self.cmb_frame.addItem(s["ret_exp_frame_leica"],    "leica")
        form.addRow(s["ret_exp_frame"], self.cmb_frame)

        self.edt_caption = QtWidgets.QLineEdit("MR STUDIO  ·  DARKROOM EDITION")
        form.addRow(s["ret_exp_caption"], self.edt_caption)

        self.edt_wm = QtWidgets.QLineEdit("")
        self.edt_wm.setPlaceholderText("© Your Name / Studio (Optional)")
        form.addRow(s["ret_exp_wm"], self.edt_wm)

        self.cmb_wm_pos = QtWidgets.QComboBox()
        self.cmb_wm_pos.addItem(s["ret_exp_wm_br"], "br")
        self.cmb_wm_pos.addItem(s["ret_exp_wm_bl"], "bl")
        self.cmb_wm_pos.addItem(s["ret_exp_wm_bc"], "bc")
        form.addRow(s["ret_exp_wm_pos"], self.cmb_wm_pos)

        op_wrap = QtWidgets.QHBoxLayout()
        self.sld_wm_op = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sld_wm_op.setRange(15, 100)
        self.sld_wm_op.setValue(65)
        self.lbl_wm_op = QtWidgets.QLabel("65%")
        self.lbl_wm_op.setStyleSheet("color: #8AC4FF; font-family: Consolas;")
        self.sld_wm_op.valueChanged.connect(lambda v: self.lbl_wm_op.setText(f"{v}%"))
        op_wrap.addWidget(self.sld_wm_op, 1)
        op_wrap.addWidget(self.lbl_wm_op)
        form.addRow(s["ret_exp_wm_op"], op_wrap)

        lay.addLayout(form)

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.addStretch(1)
        b_cancel = QtWidgets.QPushButton(s["dlg_cancel"])
        b_cancel.clicked.connect(self.reject)
        b_ok = QtWidgets.QPushButton(s["ret_exp_confirm"])
        b_ok.setStyleSheet(
            "QPushButton { background-color: #1E5A96; color: #FFFFFF; border: 1px solid #4CA4FF; "
            "border-radius: 5px; padding: 6px 14px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background-color: #2872BC; }"
        )
        b_ok.clicked.connect(self.accept)
        btn_row.addWidget(b_cancel)
        btn_row.addWidget(b_ok)
        lay.addLayout(btn_row)

    def get_options(self):
        rmode, m_edge = self.cmb_res.currentData() or ("orig", 0)
        return {
            "fmt": self.cmb_fmt.currentData() or "jpg",
            "quality": int(self.sld_qual.value()),
            "upscale_2x": (rmode == "2x"),
            "max_edge": int(m_edge),
            "frame_style": self.cmb_frame.currentData() or "none",
            "frame_caption": self.edt_caption.text().strip(),
            "watermark_text": self.edt_wm.text().strip(),
            "watermark_pos": self.cmb_wm_pos.currentData() or "br",
            "watermark_opacity": self.sld_wm_op.value() / 100.0,
        }


class MRRetouchStudioWorkspace(QtWidgets.QWidget):
    """Self-contained Pro Photo Retouching & Illustration Post-Processing Studio inside MR.exe.
    Combines Photoshop (Liquify, Spot Healing, Clone Stamp, Dodge/Burn, Curves),
    Lightroom/Darktable (Live RGB Histogram, Basic Tone, 8-Band HSL, Clarity/Dehaze),
    and Snapseed/醒图 (Bilateral Skin Beauty Smooth, One-Click Portrait/Film/Anime Presets, Split Before/After).
    """

    requestImportDrawingCanvas = QtCore.pyqtSignal()
    requestImportActiveLayer = QtCore.pyqtSignal()
    sendRetouchedToDrawing = QtCore.pyqtSignal(QtGui.QImage, str)
    sendRetouchedToVideo = QtCore.pyqtSignal(QtGui.QImage, str)
    sendCutoutToVideoPiP = QtCore.pyqtSignal(QtGui.QImage, str)
    toastRequested = QtCore.pyqtSignal(str)

    MASK_TAB_INDEX = 5

    TOOL_ITEMS = [
        ("heal",        "ret_tool_heal"),
        ("inpaint",     "ret_tool_inpaint"),
        ("clone",       "ret_tool_clone"),
        ("liq_push",    "ret_tool_liq_push"),
        ("liq_bloat",   "ret_tool_liq_bloat"),
        ("liq_pucker",  "ret_tool_liq_pucker"),
        ("liq_restore", "ret_tool_liq_restore"),
        ("dodge",       "ret_tool_dodge"),
        ("burn",        "ret_tool_burn"),
        ("sharpen",     "ret_tool_sharpen"),
        ("blur",        "ret_tool_blur"),
        ("crop",        "ret_tool_crop"),
        ("view",        "ret_tool_view"),
    ]

    CROP_RATIOS = [
        ("Free", 0.0),
        ("1 : 1", 1.0),
        ("3 : 4", 0.75),
        ("4 : 3", 4.0 / 3.0),
        ("16 : 9", 16.0 / 9.0),
        ("9 : 16", 9.0 / 16.0),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)
        self.lang = "zh"
        self.session = MRRetouchSession()
        self._updating_ui = False
        self._slider_drag_undo_pushed = False
        self._active_hsl_band = "orange"  # Default to Orange (Skin tone band!)
        self._active_sel_band = "yellows"

        self._tool_btns = {}
        self._preset_btns = {}
        self._curve_ch_btns = {}
        self._hsl_band_btns = {}
        self._sel_band_btns = {}
        self._wheel_widgets = {}
        self._wheel_lum_sliders = {}
        self._wheel_title_lbls = {}
        self._mask_mode_btns = {}
        self._snap_btns = {}
        self._snap_menu_actions = {}
        self._user_presets_cache = []
        self._batch_worker = None

        self._build_ui()
        self._wire_session()
        self._sync_inspector_from_params()
        self.select_retouch_tool("heal")

    def _wire_session(self):
        self.session.histogramUpdated.connect(self._on_histogram_updated)
        self.session.imageUpdated.connect(self._update_res_badge)
        self.canvas.fileDropped.connect(self._on_file_dropped)
        self.canvas.emptyCanvasClicked.connect(self.open_photo_dialog)
        self.canvas.localMaskHandlesMoved.connect(self._on_mask_handles_dragged)
        self.canvas.maskColorSampled.connect(self._on_canvas_mask_color_sampled)
        self.canvas.zoomChanged.connect(self._on_canvas_zoom_changed)
        self.canvas.inpaintApplied.connect(lambda: self.toastRequested.emit(STRINGS[self.lang]["toast_inpaint_done"]))
        self.tabs.currentChanged.connect(self._on_inspector_tab_changed)

    def _on_histogram_updated(self, hist):
        self.hist_widget.set_histogram(hist)
        self.curves_widget.set_backdrop_histogram(hist)

    def _update_res_badge(self):
        img = self.session.developed_image
        if not img.isNull():
            self.lbl_res_badge.setText(f"{img.width()} × {img.height()} px")
        else:
            self.lbl_res_badge.setText("—")

    # ---------------- UI Layout ----------------

    def _build_ui(self):
        root_lay = QtWidgets.QHBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # ================= 1. Left Photo Bridge & Local Retouching Tools (234px) =================
        left_col = QtWidgets.QFrame(self)
        left_col.setFixedWidth(234)
        left_col.setStyleSheet("QFrame { background-color: #181B22; border-right: 1px solid #0E1015; }")
        l_lay = QtWidgets.QVBoxLayout(left_col)
        l_lay.setContentsMargins(9, 9, 9, 9)
        l_lay.setSpacing(6)

        self.lbl_src_hdr = self._make_sec_label("PHOTO & CANVAS BRIDGE")
        l_lay.addWidget(self.lbl_src_hdr)

        self.btn_open_photo = self._make_action_btn(self.open_photo_dialog, primary=True)
        self.btn_from_canvas = self._make_action_btn(self.requestImportDrawingCanvas.emit)
        self.btn_from_layer = self._make_action_btn(self.requestImportActiveLayer.emit)
        self.btn_to_draw = self._make_action_btn(self.send_back_to_drawing, accent="teal")
        self.btn_to_video = self._make_action_btn(self.send_to_video_timeline, accent="purple")
        for b in (self.btn_open_photo, self.btn_from_canvas, self.btn_from_layer, self.btn_to_draw, self.btn_to_video):
            l_lay.addWidget(b)

        l_lay.addWidget(self._make_hline())

        self.lbl_tools_hdr = self._make_sec_label("LOCAL RETOUCH TOOLS")
        l_lay.addWidget(self.lbl_tools_hdr)

        t_grid = QtWidgets.QGridLayout()
        t_grid.setHorizontalSpacing(5)
        t_grid.setVerticalSpacing(5)
        self._tool_group = QtWidgets.QButtonGroup(self)
        self._tool_group.setExclusive(True)

        for idx, (tid, _key) in enumerate(self.TOOL_ITEMS):
            b = QtWidgets.QPushButton(tid)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background-color: #202530; color: #C9D3E4; border: 1px solid #2E3646; "
                "border-radius: 5px; padding: 5px 4px; font-size: 10px; }"
                "QPushButton:hover { background-color: #2A3140; color: #FFFFFF; }"
                "QPushButton:checked { background-color: #224772; color: #FFFFFF; border: 1px solid #4FA4FF; font-weight: bold; }"
            )
            b.clicked.connect(lambda _=False, k=tid: self.select_retouch_tool(k))
            self._tool_group.addButton(b)
            self._tool_btns[tid] = b
            if idx == len(self.TOOL_ITEMS) - 1 and len(self.TOOL_ITEMS) % 2 == 1:
                t_grid.addWidget(b, idx // 2, 0, 1, 2)
            else:
                t_grid.addWidget(b, idx // 2, idx % 2)
        l_lay.addLayout(t_grid)

        # Brush Size & Strength Sliders
        self.lbl_b_rad, self.sld_b_rad, self.val_b_rad = self._add_compact_slider(
            l_lay, 4, 180, 34, self._on_brush_prop_changed, suffix=" px"
        )
        self.lbl_b_str, self.sld_b_str, self.val_b_str = self._add_compact_slider(
            l_lay, 5, 100, 72, self._on_brush_prop_changed, suffix="%"
        )

        self.lbl_clone_hint = QtWidgets.QLabel("")
        self.lbl_clone_hint.setWordWrap(True)
        self.lbl_clone_hint.setStyleSheet("color: #6BE8D8; font-size: 9px; border: none;")
        self.lbl_clone_hint.hide()
        l_lay.addWidget(self.lbl_clone_hint)

        l_lay.addStretch(1)
        l_lay.addWidget(self._make_hline())

        self.batch_prog = QtWidgets.QProgressBar()
        self.batch_prog.setFixedHeight(8)
        self.batch_prog.setTextVisible(False)
        self.batch_prog.setStyleSheet(
            "QProgressBar { background-color: #131720; border: 1px solid #2A3446; border-radius: 4px; }"
            "QProgressBar::chunk { background-color: #3AE8E2; border-radius: 3px; }"
        )
        self.batch_prog.hide()
        l_lay.addWidget(self.batch_prog)

        self.btn_batch_export = self._make_action_btn(self.batch_export_dialog, accent="teal")
        l_lay.addWidget(self.btn_batch_export)

        self.chk_export_2x = QtWidgets.QCheckBox("2× HD Upscale Export")
        self.chk_export_2x.setCursor(QtCore.Qt.PointingHandCursor)
        self.chk_export_2x.setStyleSheet(
            "QCheckBox { color: #7EE8D8; font-size: 10px; font-weight: bold; spacing: 5px; border: none; padding: 2px 0px; }"
            "QCheckBox::indicator { width: 13px; height: 13px; border-radius: 3px; border: 1px solid #437A88; background: #141922; }"
            "QCheckBox::indicator:checked { background: #279B90; border-color: #6AF0DF; }"
        )
        l_lay.addWidget(self.chk_export_2x)

        self.btn_export_photo = self._make_action_btn(self.export_photo_dialog, primary=True)
        l_lay.addWidget(self.btn_export_photo)
        root_lay.addWidget(left_col)

        # ================= 2. Center Retouch Viewport + Bottom Compare/Crop Bar =================
        center_col = QtWidgets.QWidget(self)
        c_lay = QtWidgets.QVBoxLayout(center_col)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(0)

        self.canvas = RetouchCanvasWidget(self.session, center_col)
        c_lay.addWidget(self.canvas, 1)

        # Contextual Geometry Bar (Free-Angle Straighten -45..+45 deg & H/V Perspective, visible in Crop tool)
        self.geom_bar = QtWidgets.QFrame(center_col)
        self.geom_bar.setFixedHeight(38)
        self.geom_bar.setStyleSheet("QFrame { background-color: #151A24; border-top: 1px solid #29364A; }")
        g_lay = QtWidgets.QHBoxLayout(self.geom_bar)
        g_lay.setContentsMargins(10, 3, 10, 3)
        g_lay.setSpacing(8)

        self.lbl_geom_ang = QtWidgets.QLabel("Straighten")
        self.lbl_geom_ang.setStyleSheet("color: #C7D4E8; font-size: 10px; font-weight: bold; border: none;")
        self.sld_geom_ang = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sld_geom_ang.setRange(-450, 450)
        self.sld_geom_ang.setValue(0)
        self.sld_geom_ang.setFixedWidth(135)
        self.sld_geom_ang.sliderPressed.connect(self._on_param_slider_pressed)
        self.sld_geom_ang.valueChanged.connect(self._on_geom_slider_changed)
        self.sld_geom_ang.sliderReleased.connect(self._on_param_slider_released)
        self.val_geom_ang = QtWidgets.QLabel("0.0°")
        self.val_geom_ang.setStyleSheet("color: #88C2FF; font-family: Consolas; font-size: 10px; min-width: 38px; border: none;")

        self.lbl_geom_ph = QtWidgets.QLabel("Persp H")
        self.lbl_geom_ph.setStyleSheet("color: #C7D4E8; font-size: 10px; border: none;")
        self.sld_geom_ph = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sld_geom_ph.setRange(-40, 40)
        self.sld_geom_ph.setValue(0)
        self.sld_geom_ph.setFixedWidth(92)
        self.sld_geom_ph.sliderPressed.connect(self._on_param_slider_pressed)
        self.sld_geom_ph.valueChanged.connect(self._on_geom_slider_changed)
        self.sld_geom_ph.sliderReleased.connect(self._on_param_slider_released)
        self.val_geom_ph = QtWidgets.QLabel("0")
        self.val_geom_ph.setStyleSheet("color: #88C2FF; font-family: Consolas; font-size: 10px; min-width: 24px; border: none;")

        self.lbl_geom_pv = QtWidgets.QLabel("Persp V")
        self.lbl_geom_pv.setStyleSheet("color: #C7D4E8; font-size: 10px; border: none;")
        self.sld_geom_pv = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sld_geom_pv.setRange(-40, 40)
        self.sld_geom_pv.setValue(0)
        self.sld_geom_pv.setFixedWidth(92)
        self.sld_geom_pv.sliderPressed.connect(self._on_param_slider_pressed)
        self.sld_geom_pv.valueChanged.connect(self._on_geom_slider_changed)
        self.sld_geom_pv.sliderReleased.connect(self._on_param_slider_released)
        self.val_geom_pv = QtWidgets.QLabel("0")
        self.val_geom_pv.setStyleSheet("color: #88C2FF; font-family: Consolas; font-size: 10px; min-width: 24px; border: none;")

        self.chk_geom_autocrop = QtWidgets.QCheckBox("Auto-Crop")
        self.chk_geom_autocrop.setChecked(True)
        self.chk_geom_autocrop.setStyleSheet("color: #9EE2D8; font-size: 10px; border: none;")
        self.chk_geom_autocrop.toggled.connect(self._on_geom_autocrop_toggled)

        self.btn_geom_reset = self._make_small_btn(self._reset_geometry)

        for w_g in (
            self.lbl_geom_ang, self.sld_geom_ang, self.val_geom_ang,
            self.lbl_geom_ph, self.sld_geom_ph, self.val_geom_ph,
            self.lbl_geom_pv, self.sld_geom_pv, self.val_geom_pv,
            self.chk_geom_autocrop,
        ):
            g_lay.addWidget(w_g)
        g_lay.addStretch(1)
        g_lay.addWidget(self.btn_geom_reset)
        self.geom_bar.hide()
        c_lay.addWidget(self.geom_bar)

        bot_bar = QtWidgets.QFrame(center_col)
        bot_bar.setFixedHeight(44)
        bot_bar.setStyleSheet("QFrame { background-color: #191D26; border-top: 1px solid #0E1016; }")
        b_lay = QtWidgets.QHBoxLayout(bot_bar)
        b_lay.setContentsMargins(10, 4, 10, 4)
        b_lay.setSpacing(5)

        self.btn_undo = self._make_small_btn(self.undo_retouch)
        self.btn_redo = self._make_small_btn(self.redo_retouch)
        self.btn_rot_l = self._make_small_btn(lambda: self._rotate_photo(False))
        self.btn_rot_r = self._make_small_btn(lambda: self._rotate_photo(True))
        self.btn_flip_h = self._make_small_btn(lambda: self.session.flip(True))
        self.btn_flip_v = self._make_small_btn(lambda: self.session.flip(False))
        for b in (self.btn_undo, self.btn_redo, self.btn_rot_l, self.btn_rot_r, self.btn_flip_h, self.btn_flip_v):
            b_lay.addWidget(b)

        # Contextual Crop Sub-Bar (visible when Crop tool active)
        self.crop_sub_wrap = QtWidgets.QWidget(bot_bar)
        self.crop_sub_wrap.setStyleSheet("border: none;")
        cs_lay = QtWidgets.QHBoxLayout(self.crop_sub_wrap)
        cs_lay.setContentsMargins(4, 0, 4, 0)
        cs_lay.setSpacing(4)
        self.cmb_crop_ratio = QtWidgets.QComboBox()
        for r_lbl, r_val in self.CROP_RATIOS:
            self.cmb_crop_ratio.addItem(r_lbl, r_val)
        self.cmb_crop_ratio.currentIndexChanged.connect(
            lambda: self.canvas.set_crop_aspect(self.cmb_crop_ratio.currentData() or 0.0)
        )
        self.btn_crop_apply = self._make_action_btn(self._apply_crop, accent="teal")
        self.btn_crop_cancel = self._make_small_btn(lambda: self.select_retouch_tool("heal"))
        cs_lay.addWidget(self.cmb_crop_ratio)
        cs_lay.addWidget(self.btn_crop_apply)
        cs_lay.addWidget(self.btn_crop_cancel)
        self.crop_sub_wrap.hide()
        b_lay.addWidget(self.crop_sub_wrap)

        b_lay.addStretch(1)

        self.btn_split_cmp = QtWidgets.QPushButton()
        self.btn_split_cmp.setCheckable(True)
        self.btn_split_cmp.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_split_cmp.setStyleSheet(
            "QPushButton { background-color: #232834; color: #DCE5F5; border: 1px solid #354054; "
            "border-radius: 4px; padding: 4px 9px; font-size: 10px; font-weight: bold; }"
            "QPushButton:checked { background-color: #224B78; color: #FFFFFF; border-color: #54A8FF; }"
        )
        self.btn_split_cmp.toggled.connect(self._toggle_split_compare)

        self.btn_hold_orig = QtWidgets.QPushButton()
        self.btn_hold_orig.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_hold_orig.setStyleSheet(
            "QPushButton { background-color: #232834; color: #CBD4E3; border: 1px solid #333C4D; "
            "border-radius: 4px; padding: 4px 8px; font-size: 10px; }"
            "QPushButton:pressed { background-color: #6B4D21; color: #FFF3D6; border-color: #F2B84B; }"
        )
        self.btn_hold_orig.pressed.connect(lambda: self._set_hold_original(True))
        self.btn_hold_orig.released.connect(lambda: self._set_hold_original(False))

        self.btn_clip_warn = QtWidgets.QPushButton("⚠ Clip")
        self.btn_clip_warn.setCheckable(True)
        self.btn_clip_warn.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_clip_warn.setStyleSheet(
            "QPushButton { background-color: #232834; color: #DCE5F5; border: 1px solid #354054; "
            "border-radius: 4px; padding: 4px 7px; font-size: 10px; font-weight: bold; }"
            "QPushButton:checked { background-color: #7D2330; color: #FFE8EC; border-color: #FF6278; }"
        )
        self.btn_clip_warn.toggled.connect(self._toggle_clipping_warning)

        self.btn_zoom_100 = QtWidgets.QPushButton("1:1")
        self.btn_zoom_100.setCheckable(True)
        self.btn_zoom_100.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_zoom_100.setStyleSheet(
            "QPushButton { background-color: #232834; color: #CBD4E3; border: 1px solid #333C4D; "
            "border-radius: 4px; padding: 4px 7px; font-size: 10px; font-family: Consolas; font-weight: bold; }"
            "QPushButton:checked { background-color: #224B78; color: #FFFFFF; border-color: #54A8FF; }"
        )
        self.btn_zoom_100.clicked.connect(lambda _=False: self.canvas.toggle_100_percent())

        self.btn_fit = self._make_small_btn(self.canvas.fit_to_view)
        self.btn_reset_params = self._make_small_btn(self._reset_sliders_only)
        self.btn_reset_all = self._make_small_btn(self._revert_full_original)
        self.btn_clear_photo = self._make_small_btn(self._clear_current_photo, danger=True)

        for b in (
            self.btn_split_cmp,
            self.btn_hold_orig,
            self.btn_clip_warn,
            self.btn_zoom_100,
            self.btn_fit,
            self.btn_reset_params,
            self.btn_reset_all,
            self.btn_clear_photo,
        ):
            b_lay.addWidget(b)

        c_lay.addWidget(bot_bar)
        root_lay.addWidget(center_col, 1)

        # ================= 3. Right Live RGB Histogram + 4-Tab Darkroom Inspector (330px) =================
        right_col = QtWidgets.QFrame(self)
        right_col.setFixedWidth(330)
        right_col.setStyleSheet("QFrame { background-color: #181B22; border-left: 1px solid #0E1015; }")
        r_lay = QtWidgets.QVBoxLayout(right_col)
        r_lay.setContentsMargins(8, 8, 8, 8)
        r_lay.setSpacing(6)

        hist_hdr = QtWidgets.QHBoxLayout()
        self.lbl_hist_hdr = self._make_sec_label("LIVE RGB & LUMA HISTOGRAM")
        self.lbl_res_badge = QtWidgets.QLabel("—")
        self.lbl_res_badge.setStyleSheet(
            "color: #89C2FF; background-color: #1D2A3D; border-radius: 3px; padding: 1px 6px; font-family: Consolas; font-size: 9px; border: none;"
        )
        hist_hdr.addWidget(self.lbl_hist_hdr)
        hist_hdr.addStretch(1)
        hist_hdr.addWidget(self.lbl_res_badge)
        r_lay.addLayout(hist_hdr)

        self.hist_widget = RetouchHistogramWidget(right_col)
        r_lay.addWidget(self.hist_widget)

        # Quick Darkroom Action Bar: One-Click Auto Light/WB + 3 Live A/B/C Look Snapshots
        quick_bar = QtWidgets.QHBoxLayout()
        quick_bar.setContentsMargins(0, 0, 0, 0)
        quick_bar.setSpacing(4)

        self.btn_auto_light = QtWidgets.QPushButton("✨ Auto Light")
        self.btn_auto_light.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_auto_light.setStyleSheet(
            "QPushButton { background-color: #1E4D54; color: #E8FFF9; border: 1px solid #3FA8A2; "
            "border-radius: 4px; padding: 4px 7px; font-size: 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #276870; }"
        )
        self.btn_auto_light.clicked.connect(self.auto_balance_light_clicked)
        quick_bar.addWidget(self.btn_auto_light, 2)

        self.btn_snap_save = QtWidgets.QToolButton(right_col)
        self.btn_snap_save.setText("Save ▾")
        self.btn_snap_save.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.btn_snap_save.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_snap_save.setStyleSheet(
            "QToolButton { background-color: #242A37; color: #D8E4F6; border: 1px solid #364156; "
            "border-radius: 4px; padding: 4px 6px; font-size: 10px; font-weight: bold; }"
            "QToolButton:hover { background-color: #2F3748; color: #FFFFFF; }"
            "QToolButton::menu-indicator { image: none; }"
        )
        snap_menu = QtWidgets.QMenu(self.btn_snap_save)
        for slot in ("A", "B", "C"):
            act = snap_menu.addAction(f"Save to Snapshot {slot}")
            act.triggered.connect(lambda _=False, sl=slot: self._save_look_snapshot(sl))
            self._snap_menu_actions[slot] = act
        self.btn_snap_save.setMenu(snap_menu)
        quick_bar.addWidget(self.btn_snap_save)

        for slot in ("A", "B", "C"):
            sb = QtWidgets.QPushButton(slot)
            sb.setFixedWidth(34)
            sb.setCursor(QtCore.Qt.PointingHandCursor)
            sb.clicked.connect(lambda _=False, sl=slot: self._on_snapshot_slot_clicked(sl))
            self._snap_btns[slot] = sb
            quick_bar.addWidget(sb)
        self._refresh_snapshot_buttons()
        r_lay.addLayout(quick_bar)

        self.tabs = QtWidgets.QTabWidget(right_col)
        self.tabs.setStyleSheet(
            "QTabWidget::pane { background-color: #181B22; border: 1px solid #28303F; border-radius: 6px; top: -1px; }"
            "QTabBar::tab { background-color: #13161D; color: #96A5BD; border: 1px solid #262E3D; "
            "padding: 5px 6px; font-size: 10px; font-weight: bold; border-top-left-radius: 5px; border-top-right-radius: 5px; margin-right: 2px; }"
            "QTabBar::tab:selected { background-color: #213654; color: #FFFFFF; border-color: #4899EC; }"
            "QTabBar::tab:hover:!selected { background-color: #1C222E; color: #DCE5F2; }"
        )

        self._build_tab_light_presets()
        self._build_tab_curves()
        self._build_tab_color_grading()
        self._build_tab_hsl()
        self._build_tab_beauty_fx()
        self._build_tab_cutout_mask()

        r_lay.addWidget(self.tabs, 1)
        root_lay.addWidget(right_col)

    def _build_tab_light_presets(self):
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        page = QtWidgets.QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self.lbl_presets_hdr = self._make_sec_label("PRO FILTER PRESETS")
        lay.addWidget(self.lbl_presets_hdr)

        p_grid = QtWidgets.QGridLayout()
        p_grid.setSpacing(4)
        self._preset_btns = {}
        for idx, (pid, zh_n, _en_n) in enumerate(RETOUCH_PRESETS):
            b = QtWidgets.QPushButton(zh_n)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background-color: #212633; color: #D4DDEC; border: 1px solid #313A4C; "
                "border-radius: 4px; padding: 5px 3px; font-size: 9px; font-weight: bold; }"
                "QPushButton:hover { background-color: #2A3242; }"
                "QPushButton:checked { background-color: #244C7A; color: #FFFFFF; border: 1px solid #55AAFF; }"
            )
            b.clicked.connect(lambda _=False, k=pid: self.apply_retouch_preset(k))
            self._preset_btns[pid] = b
            p_grid.addWidget(b, idx // 3, idx % 3)
        lay.addLayout(p_grid)

        # Custom User Saved Presets Row
        up_row = QtWidgets.QHBoxLayout()
        up_row.setSpacing(4)
        self.cmb_user_preset = QtWidgets.QComboBox()
        self.cmb_user_preset.activated.connect(self._on_user_preset_selected)
        self.btn_save_preset = self._make_small_btn(self.save_custom_preset_dialog)
        self.btn_del_preset = self._make_small_btn(self.delete_selected_custom_preset, danger=True)
        up_row.addWidget(self.cmb_user_preset, 1)
        up_row.addWidget(self.btn_save_preset)
        up_row.addWidget(self.btn_del_preset)
        lay.addLayout(up_row)

        lay.addWidget(self._make_hline())

        # 3D .cube Film LUT Import / Export Card
        self.lbl_lut_hdr = self._make_sec_label("3D .CUBE FILM LUT")
        lay.addWidget(self.lbl_lut_hdr)

        lut_btn_row = QtWidgets.QHBoxLayout()
        lut_btn_row.setSpacing(4)
        self.btn_lut_import = self._make_action_btn(self.import_cube_lut_dialog, accent="purple")
        self.btn_lut_export = self._make_small_btn(self.export_cube_lut_dialog)
        self.btn_lut_clear = self._make_small_btn(self.clear_cube_lut, danger=True)
        lut_btn_row.addWidget(self.btn_lut_import, 1)
        lut_btn_row.addWidget(self.btn_lut_export)
        lut_btn_row.addWidget(self.btn_lut_clear)
        lay.addLayout(lut_btn_row)

        self.lbl_lut_name = QtWidgets.QLabel("3D LUT: None")
        self.lbl_lut_name.setStyleSheet("color: #9FB2CE; font-size: 10px; border: none;")
        lay.addWidget(self.lbl_lut_name)

        self.lbl_lut_str, self.sld_lut_str, self.val_lut_str = self._add_param_slider(
            lay, "cube_lut_strength", 0, 150, 100
        )

        lay.addWidget(self._make_hline())

        self.lbl_wb_hdr = self._make_sec_label("WHITE BALANCE & TONE")
        lay.addWidget(self.lbl_wb_hdr)

        self._light_sliders = {}
        specs = [
            ("temp",       -100, 100, 0),
            ("tint",       -100, 100, 0),
            ("exposure",   -200, 200, 0),
            ("contrast",   -100, 100, 0),
            ("highlights", -100, 100, 0),
            ("shadows",    -100, 100, 0),
            ("whites",     -100, 100, 0),
            ("blacks",     -100, 100, 0),
            ("vibrance",   -100, 100, 0),
            ("saturation", -100, 100, 0),
        ]
        for attr, lo, hi, df in specs:
            lbl, sld, v_lbl = self._add_param_slider(lay, attr, lo, hi, df)
            self._light_sliders[attr] = (lbl, sld, v_lbl)

        lay.addStretch(1)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, "Light")

    def _build_tab_curves(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(9, 9, 9, 9)
        lay.setSpacing(7)

        self.lbl_curve_hdr = self._make_sec_label("SPLINE TONE CURVES")
        lay.addWidget(self.lbl_curve_hdr)

        ch_row = QtWidgets.QHBoxLayout()
        ch_row.setSpacing(5)
        ch_specs = [
            ("rgb", "RGB", "#DCE6F7", "#364663"),
            ("r",   "R",   "#FF7D87", "#5C262C"),
            ("g",   "G",   "#68EE9E", "#205437"),
            ("b",   "B",   "#75BCFF", "#21446B"),
        ]
        self._curve_ch_group = QtWidgets.QButtonGroup(self)
        self._curve_ch_group.setExclusive(True)
        for cid, txt, fg, act_bg in ch_specs:
            b = QtWidgets.QPushButton(txt)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ background-color: #1F2430; color: {fg}; border: 1px solid #30394B; "
                f"border-radius: 4px; padding: 4px 8px; font-size: 10px; font-weight: bold; }}"
                f"QPushButton:checked {{ background-color: {act_bg}; color: #FFFFFF; border: 1px solid {fg}; }}"
            )
            b.clicked.connect(lambda _=False, c=cid: self._select_curve_channel(c))
            self._curve_ch_group.addButton(b)
            self._curve_ch_btns[cid] = b
            ch_row.addWidget(b, 1)
        self._curve_ch_btns["rgb"].setChecked(True)
        lay.addLayout(ch_row)

        c_wrap = QtWidgets.QHBoxLayout()
        c_wrap.addStretch(1)
        self.curves_widget = RetouchCurvesWidget(page)
        self.curves_widget.curveChanged.connect(self._on_curve_edited)
        c_wrap.addWidget(self.curves_widget)
        c_wrap.addStretch(1)
        lay.addLayout(c_wrap)

        cp_grid = QtWidgets.QGridLayout()
        cp_grid.setSpacing(5)
        self.btn_curve_s = self._make_small_btn(lambda: self._apply_curve_preset("s"))
        self.btn_curve_matte = self._make_small_btn(lambda: self._apply_curve_preset("matte"))
        self.btn_curve_bright = self._make_small_btn(lambda: self._apply_curve_preset("bright"))
        self.btn_curve_reset = self._make_small_btn(lambda: self._apply_curve_preset("reset"))
        cp_grid.addWidget(self.btn_curve_s, 0, 0)
        cp_grid.addWidget(self.btn_curve_matte, 0, 1)
        cp_grid.addWidget(self.btn_curve_bright, 1, 0)
        cp_grid.addWidget(self.btn_curve_reset, 1, 1)
        lay.addLayout(cp_grid)

        lay.addStretch(1)
        self.tabs.addTab(page, "Curves")

    def _build_tab_color_grading(self):
        """Tab 2: 3-Way Cinema Color Grading Wheels (Shadows / Midtones / Highlights) + PS 9-Band Selective Color CMYK."""
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        page = QtWidgets.QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # 1. 3-Way Color Grading Wheels
        self.lbl_wheels_hdr = self._make_sec_label("3-WAY COLOR GRADING WHEELS")
        lay.addWidget(self.lbl_wheels_hdr)

        w_row = QtWidgets.QHBoxLayout()
        w_row.setSpacing(6)
        for z_id in ("shadows", "midtones", "highlights"):
            col_l = QtWidgets.QVBoxLayout()
            col_l.setSpacing(3)
            t_lbl = QtWidgets.QLabel(z_id)
            t_lbl.setAlignment(QtCore.Qt.AlignCenter)
            t_lbl.setStyleSheet("color: #DCE6F7; font-size: 10px; font-weight: bold; border: none;")
            self._wheel_title_lbls[z_id] = t_lbl
            col_l.addWidget(t_lbl)

            wh = RetouchGradingWheelWidget(zone_id=z_id, wheel_px=86, parent=page)
            wh.wheelChanged.connect(self._on_grading_wheel_changed)
            self._wheel_widgets[z_id] = wh
            col_l.addWidget(wh, 0, QtCore.Qt.AlignHCenter)

            lum_sld = QtWidgets.QSlider(QtCore.Qt.Horizontal)
            lum_sld.setRange(-50, 50)
            lum_sld.setValue(0)
            lum_sld.setFixedWidth(84)
            lum_sld.sliderPressed.connect(self._on_param_slider_pressed)
            lum_sld.valueChanged.connect(lambda v, z=z_id: self._on_wheel_lum_changed(z, v))
            lum_sld.sliderReleased.connect(self._on_param_slider_released)
            lum_val = QtWidgets.QLabel("L 0")
            lum_val.setAlignment(QtCore.Qt.AlignCenter)
            lum_val.setStyleSheet("color: #88C0FF; font-family: Consolas; font-size: 9px; border: none;")
            self._wheel_lum_sliders[z_id] = (lum_sld, lum_val)
            col_l.addWidget(lum_sld, 0, QtCore.Qt.AlignHCenter)
            col_l.addWidget(lum_val)
            w_row.addLayout(col_l, 1)
        lay.addLayout(w_row)

        self._grade_sliders = {}
        for attr, lo, hi, df in (
            ("wheel_balance",  -100, 100, 0),
            ("wheel_blending", 0,    100, 50),
        ):
            lbl, sld, v_lbl = self._add_param_slider(lay, attr, lo, hi, df)
            self._grade_sliders[attr] = (lbl, sld, v_lbl)

        self.btn_wheels_reset = self._make_small_btn(self._reset_color_wheels)
        lay.addWidget(self.btn_wheels_reset)

        lay.addWidget(self._make_hline())

        # 2. Photoshop 9-Band Selective Color (CMYK)
        self.lbl_sel_hdr = self._make_sec_label("PS SELECTIVE COLOR (9-BAND CMYK)")
        lay.addWidget(self.lbl_sel_hdr)

        sb_grid = QtWidgets.QGridLayout()
        sb_grid.setSpacing(4)
        self._sel_band_group = QtWidgets.QButtonGroup(self)
        self._sel_band_group.setExclusive(True)
        for idx, (bid, hex_c, zh_n, _en_n) in enumerate(SELECTIVE_COLOR_BANDS):
            b = QtWidgets.QPushButton(zh_n)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ background-color: #1F2430; color: #E4ECFA; border: 1px solid #323B4D; "
                f"border-left: 4px solid {hex_c}; border-radius: 4px; padding: 4px 3px; font-size: 9px; font-weight: bold; }}"
                f"QPushButton:hover {{ background-color: #283040; }}"
                f"QPushButton:checked {{ background-color: #253B59; color: #FFFFFF; border: 1px solid #59AEFF; border-left: 5px solid {hex_c}; }}"
            )
            b.clicked.connect(lambda _=False, k=bid: self._select_selective_band(k))
            self._sel_band_group.addButton(b)
            self._sel_band_btns[bid] = b
            sb_grid.addWidget(b, idx // 3, idx % 3)
        self._sel_band_btns[self._active_sel_band].setChecked(True)
        lay.addLayout(sb_grid)

        self._sel_cmyk_sliders = []
        cmyk_colors = ("#3AE8E2", "#FF64C4", "#FFE047", "#B8C4D8")
        for ci in range(4):
            hdr = QtWidgets.QHBoxLayout()
            lbl = QtWidgets.QLabel("")
            lbl.setStyleSheet(f"color: {cmyk_colors[ci]}; font-size: 10px; font-weight: bold; border: none;")
            v_lbl = QtWidgets.QLabel("0%")
            v_lbl.setStyleSheet("color: #8AC4FF; font-family: Consolas; font-size: 10px; border: none;")
            hdr.addWidget(lbl)
            hdr.addStretch(1)
            hdr.addWidget(v_lbl)
            lay.addLayout(hdr)

            sld = QtWidgets.QSlider(QtCore.Qt.Horizontal)
            sld.setRange(-100, 100)
            sld.setValue(0)
            sld.sliderPressed.connect(self._on_param_slider_pressed)
            sld.valueChanged.connect(lambda val, idx_c=ci: self._on_selective_cmyk_moved(idx_c, val))
            sld.sliderReleased.connect(self._on_param_slider_released)
            lay.addWidget(sld)
            self._sel_cmyk_sliders.append((lbl, sld, v_lbl))

        self.btn_sel_reset = self._make_small_btn(self._reset_selective_color)
        lay.addWidget(self.btn_sel_reset)

        lay.addStretch(1)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, "Grade")

    def _build_tab_hsl(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(9, 9, 9, 9)
        lay.setSpacing(8)

        self.lbl_hsl_hdr = self._make_sec_label("8-BAND HSL COLOR MIXER")
        lay.addWidget(self.lbl_hsl_hdr)

        b_grid = QtWidgets.QGridLayout()
        b_grid.setSpacing(5)
        self._hsl_group = QtWidgets.QButtonGroup(self)
        self._hsl_group.setExclusive(True)
        for idx, (bid, _deg, hex_c, zh_n, _en_n) in enumerate(HSL_BANDS):
            b = QtWidgets.QPushButton(zh_n)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ background-color: #1F2430; color: #E4ECFA; border: 1px solid #323B4D; "
                f"border-left: 4px solid {hex_c}; border-radius: 4px; padding: 5px 4px; font-size: 10px; font-weight: bold; }}"
                f"QPushButton:hover {{ background-color: #283040; }}"
                f"QPushButton:checked {{ background-color: #253B59; color: #FFFFFF; border: 1px solid {hex_c}; border-left: 5px solid {hex_c}; }}"
            )
            b.clicked.connect(lambda _=False, k=bid: self._select_hsl_band(k))
            self._hsl_group.addButton(b)
            self._hsl_band_btns[bid] = b
            b_grid.addWidget(b, idx // 4, idx % 4)
        self._hsl_band_btns[self._active_hsl_band].setChecked(True)
        lay.addLayout(b_grid)

        lay.addWidget(self._make_hline())

        self.lbl_hsl_hue, self.sld_hsl_hue, self.val_hsl_hue = self._add_hsl_slider(lay, 0)
        self.lbl_hsl_sat, self.sld_hsl_sat, self.val_hsl_sat = self._add_hsl_slider(lay, 1)
        self.lbl_hsl_lum, self.sld_hsl_lum, self.val_hsl_lum = self._add_hsl_slider(lay, 2)

        lay.addSpacing(4)
        self.btn_hsl_reset = self._make_action_btn(self._reset_all_hsl)
        lay.addWidget(self.btn_hsl_reset)

        lay.addStretch(1)
        self.tabs.addTab(page, "HSL")

    def _build_tab_beauty_fx(self):
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        page = QtWidgets.QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(9, 8, 9, 8)
        lay.setSpacing(6)

        self.lbl_portrait_hdr = self._make_sec_label("PORTRAIT QUICK BRUSH PRESETS")
        lay.addWidget(self.lbl_portrait_hdr)

        pb_row = QtWidgets.QHBoxLayout()
        pb_row.setSpacing(4)
        pb_css = (
            "QPushButton { background-color: #213049; color: #E4F0FF; border: 1px solid #3A5A8C; "
            "border-radius: 5px; padding: 5px 3px; font-size: 9px; font-weight: bold; }"
            "QPushButton:hover { background-color: #2B4268; color: #FFFFFF; border-color: #5DAEFF; }"
        )
        self.btn_pbrush_eye = QtWidgets.QPushButton("👁 眼神光提亮")
        self.btn_pbrush_teeth = QtWidgets.QPushButton("🦷 牙齿美白")
        self.btn_pbrush_matte = QtWidgets.QPushButton("✨ 去油光/去眼袋")
        for btn, pid in (
            (self.btn_pbrush_eye, "eye"),
            (self.btn_pbrush_teeth, "teeth"),
            (self.btn_pbrush_matte, "matte"),
        ):
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            btn.setStyleSheet(pb_css)
            btn.clicked.connect(lambda _=False, k=pid: self.activate_portrait_brush_preset(k))
            pb_row.addWidget(btn, 1)
        lay.addLayout(pb_row)

        lay.addWidget(self._make_hline())

        self.lbl_beauty_hdr = self._make_sec_label("SKIN BEAUTY, CLARITY & FILM FX")
        lay.addWidget(self.lbl_beauty_hdr)

        self._fx_sliders = {}
        fx_specs = [
            ("skin_smooth", 0,    100, 0),
            ("skin_even",   0,    100, 0),
            ("anti_shine",  0,    100, 0),
            ("ca_defringe", 0,    100, 0),
            ("clarity",     -100, 100, 0),
            ("dehaze",      -100, 100, 0),
            ("sharpen",     0,    100, 0),
            ("denoise",     0,    100, 0),
            ("bloom",       0,    100, 0),
            ("halation",    0,    100, 0),
            ("vignette",    -100, 100, 0),
            ("grain",       0,    100, 0),
        ]
        for attr, lo, hi, df in fx_specs:
            lbl, sld, v_lbl = self._add_param_slider(lay, attr, lo, hi, df)
            self._fx_sliders[attr] = (lbl, sld, v_lbl)

        lay.addStretch(1)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, "FX")

    def _build_tab_cutout_mask(self):
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        page = QtWidgets.QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # 1. Smart Subject Cutout & Sticker / Studio BG Replacement
        self.lbl_cut_hdr = self._make_sec_label("SMART SUBJECT CUTOUT")
        lay.addWidget(self.lbl_cut_hdr)

        self.lbl_cut_tol, self.sld_cut_tol, self.val_cut_tol = self._add_compact_slider(
            lay, 10, 95, 38, lambda v: self.val_cut_tol.setText(str(v))
        )
        self.lbl_cut_stroke, self.sld_cut_stroke, self.val_cut_stroke = self._add_compact_slider(
            lay, 0, 18, 0, lambda v: self.val_cut_stroke.setText(f"{v} px"), suffix=" px"
        )

        bg_row = QtWidgets.QHBoxLayout()
        self.lbl_cut_bg = QtWidgets.QLabel("Backdrop")
        self.lbl_cut_bg.setStyleSheet("color: #C2CDDF; font-size: 10px; border: none;")
        self.cmb_cut_bg = QtWidgets.QComboBox()
        self._cut_bg_specs = [
            ("transparent", "ret_bg_trans", None),
            ("white",       "ret_bg_white", "#FFFFFF"),
            ("blue",        "ret_bg_blue",  "#5BA8EB"),
            ("gray",        "ret_bg_gray",  "#3B4250"),
            ("pink",        "ret_bg_pink",  "#F7C8DC"),
        ]
        for bid, _k, _col in self._cut_bg_specs:
            self.cmb_cut_bg.addItem(bid, bid)
        bg_row.addWidget(self.lbl_cut_bg)
        bg_row.addWidget(self.cmb_cut_bg, 1)
        lay.addLayout(bg_row)

        self.btn_cut_apply = self._make_action_btn(self.apply_smart_cutout_clicked, accent="teal")
        self.btn_cut_to_pip = self._make_action_btn(self.send_cutout_to_video_pip_clicked, accent="purple")
        lay.addWidget(self.btn_cut_apply)
        lay.addWidget(self.btn_cut_to_pip)

        lay.addWidget(self._make_hline())

        # 2. Multi-Layer Non-Destructive Local Mask Stack (Feature 5)
        self.lbl_mask_hdr = self._make_sec_label("SMART LOCAL MASKS")
        lay.addWidget(self.lbl_mask_hdr)

        ml_btns = QtWidgets.QHBoxLayout()
        ml_btns.setSpacing(4)
        self.btn_mlist_add = self._make_action_btn(self.add_local_mask_layer_clicked, accent="teal")
        self.btn_mlist_toggle = self._make_small_btn(self.toggle_active_mask_layer_enabled)
        self.btn_mlist_del = self._make_small_btn(self.delete_active_mask_layer_clicked, danger=True)
        ml_btns.addWidget(self.btn_mlist_add, 1)
        ml_btns.addWidget(self.btn_mlist_toggle)
        ml_btns.addWidget(self.btn_mlist_del)
        lay.addLayout(ml_btns)

        self.mask_list = QtWidgets.QListWidget(page)
        self.mask_list.setFixedHeight(74)
        self.mask_list.setStyleSheet(
            "QListWidget { background-color: #12161E; color: #DCE6F7; border: 1px solid #2A3346; border-radius: 5px; font-size: 10px; padding: 2px; }"
            "QListWidget::item { padding: 3px 5px; border-radius: 3px; }"
            "QListWidget::item:selected { background-color: #214B75; color: #FFFFFF; font-weight: bold; }"
        )
        self.mask_list.currentRowChanged.connect(self._on_mask_list_row_selected)
        lay.addWidget(self.mask_list)

        m_grid = QtWidgets.QGridLayout()
        m_grid.setSpacing(4)
        self._mask_mode_group = QtWidgets.QButtonGroup(self)
        self._mask_mode_group.setExclusive(True)
        for mid in (0, 5, 1, 2, 3, 4):
            b = QtWidgets.QPushButton(str(mid))
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background-color: #202531; color: #C8D3E6; border: 1px solid #313A4C; "
                "border-radius: 4px; padding: 5px 4px; font-size: 10px; font-weight: bold; }"
                "QPushButton:checked { background-color: #214B75; color: #FFFFFF; border-color: #4EA8FF; }"
            )
            b.clicked.connect(lambda _=False, m=mid: self._set_local_mask_type(m))
            self._mask_mode_group.addButton(b, mid)
            self._mask_mode_btns[mid] = b
        m_grid.addWidget(self._mask_mode_btns[0], 0, 0)
        m_grid.addWidget(self._mask_mode_btns[5], 0, 1)
        m_grid.addWidget(self._mask_mode_btns[1], 1, 0)
        m_grid.addWidget(self._mask_mode_btns[2], 1, 1)
        m_grid.addWidget(self._mask_mode_btns[3], 2, 0)
        m_grid.addWidget(self._mask_mode_btns[4], 2, 1)
        self._mask_mode_btns[0].setChecked(True)
        lay.addLayout(m_grid)

        # Contextual Box 0: Hand-Painted Brush Mask Controls (mask_type == 5)
        self.brush_mask_box = QtWidgets.QFrame(page)
        self.brush_mask_box.setStyleSheet(
            "QFrame { background-color: #1A1622; border: 1px solid #59334B; border-radius: 5px; }"
        )
        bm_lay = QtWidgets.QVBoxLayout(self.brush_mask_box)
        bm_lay.setContentsMargins(6, 6, 6, 6)
        bm_lay.setSpacing(5)
        bm_row = QtWidgets.QHBoxLayout()
        bm_row.setSpacing(4)
        self.btn_mbrush_add = QtWidgets.QPushButton("🖌 Paint")
        self.btn_mbrush_add.setCheckable(True)
        self.btn_mbrush_add.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_mbrush_add.setStyleSheet(
            "QPushButton { background-color: #262030; color: #F5DCE4; border: 1px solid #4A384D; "
            "border-radius: 4px; padding: 4px 6px; font-size: 10px; font-weight: bold; }"
            "QPushButton:checked { background-color: #822640; color: #FFFFFF; border-color: #FF6286; }"
        )
        self.btn_mbrush_add.clicked.connect(lambda _=False: self._set_mask_brush_paint_mode("add"))

        self.btn_mbrush_erase = QtWidgets.QPushButton("⌫ Erase")
        self.btn_mbrush_erase.setCheckable(True)
        self.btn_mbrush_erase.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_mbrush_erase.setStyleSheet(
            "QPushButton { background-color: #202834; color: #D4E8F7; border: 1px solid #354659; "
            "border-radius: 4px; padding: 4px 6px; font-size: 10px; font-weight: bold; }"
            "QPushButton:checked { background-color: #1D576E; color: #FFFFFF; border-color: #5CE1FF; }"
        )
        self.btn_mbrush_erase.clicked.connect(lambda _=False: self._set_mask_brush_paint_mode("erase"))

        self.btn_mbrush_clear = self._make_small_btn(self._clear_hand_brush_mask, danger=True)
        bm_row.addWidget(self.btn_mbrush_add, 1)
        bm_row.addWidget(self.btn_mbrush_erase, 1)
        bm_row.addWidget(self.btn_mbrush_clear)
        bm_lay.addLayout(bm_row)

        self.lbl_mbrush_sz, self.sld_mbrush_sz, self.val_mbrush_sz = self._add_compact_slider(
            bm_lay, 12, 260, 75, self._on_mask_brush_size_changed, suffix=" px"
        )
        self.brush_mask_box.hide()
        lay.addWidget(self.brush_mask_box)

        # Contextual Box A: Luminosity Range Mask Controls (mask_type == 3)
        self.lum_mask_box = QtWidgets.QFrame(page)
        self.lum_mask_box.setStyleSheet(
            "QFrame { background-color: #151A24; border: 1px solid #2C384E; border-radius: 5px; }"
        )
        lm_lay = QtWidgets.QVBoxLayout(self.lum_mask_box)
        lm_lay.setContentsMargins(6, 6, 6, 6)
        lm_lay.setSpacing(4)
        lm_presets = QtWidgets.QHBoxLayout()
        lm_presets.setSpacing(4)
        self.btn_lum_hi = self._make_small_btn(lambda: self._apply_luma_mask_preset(58, 100))
        self.btn_lum_mid = self._make_small_btn(lambda: self._apply_luma_mask_preset(24, 76))
        self.btn_lum_sh = self._make_small_btn(lambda: self._apply_luma_mask_preset(0, 42))
        lm_presets.addWidget(self.btn_lum_hi, 1)
        lm_presets.addWidget(self.btn_lum_mid, 1)
        lm_presets.addWidget(self.btn_lum_sh, 1)
        lm_lay.addLayout(lm_presets)
        self.lum_mask_box.hide()
        lay.addWidget(self.lum_mask_box)

        # Contextual Box B: Smart Eyedropper Color Range Mask Controls (mask_type == 4)
        self.col_mask_box = QtWidgets.QFrame(page)
        self.col_mask_box.setStyleSheet(
            "QFrame { background-color: #151A24; border: 1px solid #2C384E; border-radius: 5px; }"
        )
        cm_lay = QtWidgets.QVBoxLayout(self.col_mask_box)
        cm_lay.setContentsMargins(6, 6, 6, 6)
        cm_lay.setSpacing(5)
        pick_row = QtWidgets.QHBoxLayout()
        pick_row.setSpacing(6)
        self.btn_mask_pick = QtWidgets.QPushButton("🎯 Pick")
        self.btn_mask_pick.setCheckable(True)
        self.btn_mask_pick.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_mask_pick.setStyleSheet(
            "QPushButton { background-color: #21344D; color: #E8F3FF; border: 1px solid #4582C4; "
            "border-radius: 4px; padding: 4px 7px; font-size: 10px; font-weight: bold; }"
            "QPushButton:checked { background-color: #7A4B16; color: #FFF5E0; border-color: #FFB84D; }"
        )
        self.btn_mask_pick.toggled.connect(self._on_mask_eyedropper_toggled)
        self.frm_mask_swatch = QtWidgets.QFrame()
        self.frm_mask_swatch.setFixedSize(30, 22)
        self._update_mask_color_swatch((78, 152, 235))
        pick_row.addWidget(self.btn_mask_pick, 1)
        pick_row.addWidget(self.frm_mask_swatch)
        cm_lay.addLayout(pick_row)
        self.col_mask_box.hide()
        lay.addWidget(self.col_mask_box)

        chk_row = QtWidgets.QHBoxLayout()
        self.chk_mask_show = QtWidgets.QCheckBox("👁 Red Preview")
        self.chk_mask_show.setStyleSheet("color: #FF8DA1; font-size: 10px; font-weight: bold;")
        self.chk_mask_show.toggled.connect(self._on_mask_show_overlay_toggled)
        self.chk_mask_inv = QtWidgets.QCheckBox("Invert")
        self.chk_mask_inv.setStyleSheet("color: #DCE5F4; font-size: 10px;")
        self.chk_mask_inv.toggled.connect(self._on_mask_invert_toggled)
        chk_row.addWidget(self.chk_mask_show)
        chk_row.addWidget(self.chk_mask_inv)
        lay.addLayout(chk_row)

        self._mask_sliders = {}
        # Luminosity range sliders inside lum_mask_box
        for attr, lo, hi, df in (("mask_lum_min", 0, 100, 55), ("mask_lum_max", 0, 100, 100)):
            lbl, sld, v_lbl = self._add_param_slider(lm_lay, attr, lo, hi, df)
            self._mask_sliders[attr] = (lbl, sld, v_lbl)
        # Color tolerance slider inside col_mask_box
        lbl_ct, sld_ct, v_ct = self._add_param_slider(cm_lay, "mask_color_tol", 5, 100, 32)
        self._mask_sliders["mask_color_tol"] = (lbl_ct, sld_ct, v_ct)

        for attr, lo, hi, df in (
            ("mask_feather", 5,    100, 55),
            ("mask_exp",     -200, 200, 0),
            ("mask_cont",    -100, 100, 0),
            ("mask_sat",     -100, 100, 0),
            ("mask_temp",    -100, 100, 0),
            ("mask_hue",     -180, 180, 0),
            ("mask_clarity", -100, 100, 0),
            ("mask_sharpen", 0,    100, 0),
            ("mask_blur",    0,    100, 0),
        ):
            lbl, sld, v_lbl = self._add_param_slider(lay, attr, lo, hi, df)
            self._mask_sliders[attr] = (lbl, sld, v_lbl)

        lay.addStretch(1)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, "Cut/Mask")

    # ---------------- Slider & Button Builders ----------------

    def _make_sec_label(self, txt):
        lbl = QtWidgets.QLabel(txt)
        lbl.setStyleSheet("color: #8CA0BE; font-size: 10px; font-weight: bold; border: none;")
        return lbl

    def _make_hline(self):
        sep = QtWidgets.QFrame()
        sep.setFrameShape(QtWidgets.QFrame.HLine)
        sep.setStyleSheet("background-color: #252C39; max-height: 1px; border: none;")
        return sep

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

    def _add_compact_slider(self, parent_lay, lo, hi, df, slot, suffix=""):
        hdr = QtWidgets.QHBoxLayout()
        lbl = QtWidgets.QLabel("")
        lbl.setStyleSheet("color: #BCC7DA; font-size: 10px; border: none;")
        val = QtWidgets.QLabel(f"{df}{suffix}")
        val.setStyleSheet("color: #8CC4FF; font-family: Consolas; font-size: 10px; border: none;")
        hdr.addWidget(lbl)
        hdr.addStretch(1)
        hdr.addWidget(val)
        parent_lay.addLayout(hdr)

        sld = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        sld.setRange(lo, hi)
        sld.setValue(df)
        sld.valueChanged.connect(slot)
        parent_lay.addWidget(sld)
        return lbl, sld, val

    def _add_param_slider(self, parent_lay, attr_name, lo, hi, df):
        hdr = QtWidgets.QHBoxLayout()
        lbl = QtWidgets.QLabel(attr_name)
        lbl.setStyleSheet("color: #C2CDDF; font-size: 10px; border: none;")
        v_lbl = QtWidgets.QLabel("0")
        v_lbl.setStyleSheet("color: #8AC4FF; font-family: Consolas; font-size: 10px; border: none;")
        hdr.addWidget(lbl)
        hdr.addStretch(1)
        hdr.addWidget(v_lbl)
        parent_lay.addLayout(hdr)

        sld = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        sld.setRange(lo, hi)
        sld.setValue(df)
        sld.sliderPressed.connect(self._on_param_slider_pressed)
        sld.valueChanged.connect(lambda val, a=attr_name: self._on_param_slider_moved(a, val))
        sld.sliderReleased.connect(self._on_param_slider_released)
        parent_lay.addWidget(sld)
        return lbl, sld, v_lbl

    def _add_hsl_slider(self, parent_lay, comp_idx):
        hdr = QtWidgets.QHBoxLayout()
        lbl = QtWidgets.QLabel("")
        lbl.setStyleSheet("color: #C2CDDF; font-size: 10px; border: none;")
        v_lbl = QtWidgets.QLabel("0")
        v_lbl.setStyleSheet("color: #8AC4FF; font-family: Consolas; font-size: 10px; border: none;")
        hdr.addWidget(lbl)
        hdr.addStretch(1)
        hdr.addWidget(v_lbl)
        parent_lay.addLayout(hdr)

        sld = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        sld.setRange(-100, 100)
        sld.setValue(0)
        sld.sliderPressed.connect(self._on_param_slider_pressed)
        sld.valueChanged.connect(lambda val, ci=comp_idx: self._on_hsl_slider_moved(ci, val))
        sld.sliderReleased.connect(self._on_param_slider_released)
        parent_lay.addWidget(sld)
        return lbl, sld, v_lbl

    # ---------------- Interactive Parameter & Tool Slots ----------------

    def select_retouch_tool(self, tool_id):
        if tool_id in self._tool_btns:
            self._tool_btns[tool_id].setChecked(True)
        if self.canvas.mask_paint_mode is not None:
            self._set_mask_brush_paint_mode(None)
        self.canvas.set_tool(tool_id)
        self.lbl_clone_hint.setVisible(tool_id == "clone")
        self.crop_sub_wrap.setVisible(tool_id == "crop")
        self.geom_bar.setVisible(tool_id == "crop")

    def _on_brush_prop_changed(self, *_):
        r = self.sld_b_rad.value()
        st = self.sld_b_str.value()
        self.val_b_rad.setText(f"{r} px")
        self.val_b_str.setText(f"{st}%")
        self.canvas.brush_radius = float(r)
        self.canvas.brush_strength = st / 100.0
        self.canvas.update()

    def _on_param_slider_pressed(self):
        if not self._slider_drag_undo_pushed:
            self.session.push_undo(include_pixels=False)
            self._slider_drag_undo_pushed = True

    def _on_param_slider_released(self):
        self._slider_drag_undo_pushed = False
        self.session.develop(fast_preview=False)

    def _on_param_slider_moved(self, attr_name, val):
        if self._updating_ui:
            return
        if not self._slider_drag_undo_pushed:
            self.session.push_undo(include_pixels=False)
            self._slider_drag_undo_pushed = True

        if attr_name == "exposure":
            fval = val / 100.0
            setattr(self.session.params, "exposure", fval)
            self._light_sliders["exposure"][2].setText(f"{fval:+.2f} EV")
        elif attr_name == "mask_exp":
            fval = val / 100.0
            setattr(self.session.params, "mask_exp", fval)
            self._mask_sliders["mask_exp"][2].setText(f"{fval:+.2f} EV")
        elif attr_name == "cube_lut_strength":
            self.session.params.cube_lut_strength = int(val)
            self.val_lut_str.setText(f"{int(val)}%")
        elif attr_name == "mask_hue":
            self.session.params.mask_hue = int(val)
            self._mask_sliders["mask_hue"][2].setText(f"{int(val):+d}°")
        else:
            setattr(self.session.params, attr_name, int(val))
            if attr_name in self._light_sliders:
                bank = self._light_sliders
            elif attr_name in self._fx_sliders:
                bank = self._fx_sliders
            elif attr_name in self._grade_sliders:
                bank = self._grade_sliders
            else:
                bank = self._mask_sliders
            if attr_name in bank:
                fmt = f"{val:+d}" if bank[attr_name][1].minimum() < 0 else f"{val}"
                bank[attr_name][2].setText(fmt)

        self.session.develop(fast_preview=True)
        if not isinstance(self.sender(), QtWidgets.QAbstractSlider) or not self.sender().isSliderDown():
            self._slider_drag_undo_pushed = False

    def apply_retouch_preset(self, preset_id):
        self.session.push_undo(include_pixels=False)
        self.session.params.apply_preset(preset_id)
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)

    def _select_curve_channel(self, ch_id):
        if ch_id in self._curve_ch_btns:
            self._curve_ch_btns[ch_id].setChecked(True)
        self.curves_widget.set_active_channel(ch_id)

    def _on_curve_edited(self, ch_id, points, is_final):
        if not self._slider_drag_undo_pushed:
            self.session.push_undo(include_pixels=False)
            self._slider_drag_undo_pushed = True
        self.session.params.curves[ch_id] = list(points)
        self.session.develop(fast_preview=not is_final)
        if is_final:
            self._slider_drag_undo_pushed = False

    def _apply_curve_preset(self, mode):
        self.session.push_undo(include_pixels=False)
        ch = self.curves_widget.channel
        if mode == "s":
            pts = [(0.0, 0.0), (0.24, 0.18), (0.76, 0.83), (1.0, 1.0)]
        elif mode == "matte":
            pts = [(0.0, 0.08), (0.28, 0.25), (0.78, 0.82), (1.0, 0.96)]
        elif mode == "bright":
            pts = [(0.0, 0.0), (0.42, 0.54), (1.0, 1.0)]
        else:
            pts = [(0.0, 0.0), (1.0, 1.0)]
        self.session.params.curves[ch] = pts
        self.curves_widget.set_curves_dict(self.session.params.curves)
        self.session.develop(fast_preview=False)

    def _select_hsl_band(self, band_id):
        self._active_hsl_band = band_id
        if band_id in self._hsl_band_btns:
            self._hsl_band_btns[band_id].setChecked(True)
        self._sync_hsl_sliders()

    def _sync_hsl_sliders(self):
        self._updating_ui = True
        try:
            h_v, s_v, l_v = self.session.params.hsl.get(self._active_hsl_band, [0, 0, 0])
            self.sld_hsl_hue.setValue(h_v)
            self.sld_hsl_sat.setValue(s_v)
            self.sld_hsl_lum.setValue(l_v)
            self.val_hsl_hue.setText(f"{h_v:+d}")
            self.val_hsl_sat.setText(f"{s_v:+d}")
            self.val_hsl_lum.setText(f"{l_v:+d}")
        finally:
            self._updating_ui = False

    def _on_hsl_slider_moved(self, comp_idx, val):
        if self._updating_ui:
            return
        if not self._slider_drag_undo_pushed:
            self.session.push_undo(include_pixels=False)
            self._slider_drag_undo_pushed = True
        self.session.params.hsl[self._active_hsl_band][comp_idx] = int(val)
        lbls = (self.val_hsl_hue, self.val_hsl_sat, self.val_hsl_lum)
        lbls[comp_idx].setText(f"{int(val):+d}")
        self.session.develop(fast_preview=True)
        if not isinstance(self.sender(), QtWidgets.QAbstractSlider) or not self.sender().isSliderDown():
            self._slider_drag_undo_pushed = False

    def _reset_all_hsl(self):
        self.session.push_undo(include_pixels=False)
        for b_id, *_ in HSL_BANDS:
            self.session.params.hsl[b_id] = [0, 0, 0]
        self._sync_hsl_sliders()
        self.session.develop(fast_preview=False)

    def _sync_inspector_from_params(self):
        self._updating_ui = True
        try:
            p = self.session.params
            for pid, btn in self._preset_btns.items():
                btn.setChecked(pid == p.preset_id)

            for attr, (_lbl, sld, v_lbl) in self._light_sliders.items():
                if attr == "exposure":
                    iv = int(round(p.exposure * 100))
                    sld.setValue(iv)
                    v_lbl.setText(f"{p.exposure:+.2f} EV")
                else:
                    iv = int(getattr(p, attr))
                    sld.setValue(iv)
                    v_lbl.setText(f"{iv:+d}" if sld.minimum() < 0 else str(iv))

            for attr, (_lbl, sld, v_lbl) in self._fx_sliders.items():
                iv = int(getattr(p, attr))
                sld.setValue(iv)
                v_lbl.setText(f"{iv:+d}" if sld.minimum() < 0 else str(iv))

            # Sync 3D .cube LUT controls
            self.sld_lut_str.setValue(int(p.cube_lut_strength))
            self.val_lut_str.setText(f"{int(p.cube_lut_strength)}%")
            if p.cube_lut_path and os.path.exists(p.cube_lut_path):
                self.lbl_lut_name.setText(f"LUT: {os.path.basename(p.cube_lut_path)}")
            else:
                self.lbl_lut_name.setText(STRINGS[self.lang]["ret_lut_none"])

            # Sync 3-Way Color Grading Wheels & Selective Color
            for z_id, wh in self._wheel_widgets.items():
                hue_d, sat_01, lum_i = p.color_wheels.get(z_id, [0.0, 0.0, 0])
                wh.set_value(hue_d, sat_01)
                lsld, llbl = self._wheel_lum_sliders[z_id]
                lsld.setValue(int(lum_i))
                llbl.setText(f"L {int(lum_i):+d}")
            for attr, (_lbl, sld, v_lbl) in self._grade_sliders.items():
                iv = int(getattr(p, attr))
                sld.setValue(iv)
                v_lbl.setText(f"{iv:+d}" if sld.minimum() < 0 else str(iv))
            self._sync_selective_cmyk_sliders()

            # Sync 5-Mode Smart Local Mask controls
            if p.mask_type in self._mask_mode_btns:
                self._mask_mode_btns[p.mask_type].setChecked(True)
            self.brush_mask_box.setVisible(p.mask_type == 5)
            self.lum_mask_box.setVisible(p.mask_type == 3)
            self.col_mask_box.setVisible(p.mask_type == 4)
            if p.mask_type != 5 and self.canvas.mask_paint_mode is not None:
                self._set_mask_brush_paint_mode(None)
            self._update_mask_color_swatch(p.mask_color_rgb)
            self.chk_mask_show.setChecked(bool(p.mask_show_overlay))
            self.chk_mask_inv.setChecked(bool(p.mask_invert))
            self.btn_clip_warn.setChecked(bool(self.session.show_clipping_warning))
            self.sld_geom_ang.setValue(int(round(p.straighten_deg * 10.0)))
            self.val_geom_ang.setText(f"{p.straighten_deg:+.1f}°")
            self.sld_geom_ph.setValue(int(p.persp_h))
            self.val_geom_ph.setText(f"{int(p.persp_h):+d}")
            self.sld_geom_pv.setValue(int(p.persp_v))
            self.val_geom_pv.setText(f"{int(p.persp_v):+d}")
            self.chk_geom_autocrop.setChecked(bool(p.geom_auto_crop))
            self._refresh_mask_layers_list()
            for attr, (_lbl, sld, v_lbl) in self._mask_sliders.items():
                if attr == "mask_exp":
                    iv = int(round(p.mask_exp * 100))
                    sld.setValue(iv)
                    v_lbl.setText(f"{p.mask_exp:+.2f} EV")
                elif attr == "mask_hue":
                    iv = int(p.mask_hue)
                    sld.setValue(iv)
                    v_lbl.setText(f"{iv:+d}°")
                else:
                    iv = int(getattr(p, attr))
                    sld.setValue(iv)
                    v_lbl.setText(f"{iv:+d}" if sld.minimum() < 0 else str(iv))
            self.canvas.show_mask_overlay = (
                self.tabs.currentIndex() == self.MASK_TAB_INDEX and p.mask_type in (1, 2)
            )
            self._refresh_snapshot_buttons()

            self.curves_widget.set_curves_dict(p.curves)
            self._sync_hsl_sliders()
        finally:
            self._updating_ui = False

    # ---------------- Undo/Redo, Crop, Compare & Workspace Bridge ----------------

    def undo_retouch(self):
        if self.session.undo():
            self._sync_inspector_from_params()

    def redo_retouch(self):
        if self.session.redo():
            self._sync_inspector_from_params()

    def _rotate_photo(self, clockwise):
        self.session.rotate_90(clockwise)
        self.canvas.fit_to_view()

    def _apply_crop(self):
        if self.session.crop_image(self.canvas.current_crop_qrect()):
            self.select_retouch_tool("heal")
            self.canvas.fit_to_view()

    def _toggle_split_compare(self, checked):
        self.canvas.split_compare = bool(checked)
        self.canvas.update()

    def _toggle_clipping_warning(self, checked):
        if self._updating_ui:
            return
        self.session.show_clipping_warning = bool(checked)
        self.session.develop(fast_preview=False)

    def _on_canvas_zoom_changed(self, zoom_val):
        self.btn_zoom_100.blockSignals(True)
        self.btn_zoom_100.setChecked(abs(float(zoom_val) - 1.0) < 0.04)
        self.btn_zoom_100.blockSignals(False)

    def auto_balance_light_clicked(self):
        s = STRINGS[self.lang]
        if not self.session.has_image():
            self.toastRequested.emit(s["toast_ret_empty"])
            return
        if self.session.auto_balance_light_and_wb():
            self._sync_inspector_from_params()
            self.toastRequested.emit(s["toast_auto_light_done"])

    def _refresh_snapshot_buttons(self):
        for slot, btn in self._snap_btns.items():
            filled = self.session.has_snapshot(slot)
            btn.setText(f"{slot}●" if filled else slot)
            if filled:
                btn.setStyleSheet(
                    "QPushButton { background-color: #214066; color: #F5FAFF; border: 1px solid #52A8FF; "
                    "border-radius: 4px; padding: 4px 2px; font-size: 10px; font-weight: bold; }"
                    "QPushButton:hover { background-color: #2B568A; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: #1C212C; color: #7C8BA6; border: 1px solid #2C3446; "
                    "border-radius: 4px; padding: 4px 2px; font-size: 10px; font-weight: bold; }"
                    "QPushButton:hover { background-color: #252C3A; color: #CBD6EA; }"
                )

    def _save_look_snapshot(self, slot):
        s = STRINGS[self.lang]
        if not self.session.has_image():
            self.toastRequested.emit(s["toast_ret_empty"])
            return
        if self.session.save_snapshot(slot):
            self._refresh_snapshot_buttons()
            self.toastRequested.emit(f"{s['toast_snap_saved']}{slot}")

    def _on_snapshot_slot_clicked(self, slot):
        s = STRINGS[self.lang]
        if not self.session.has_image():
            self.toastRequested.emit(s["toast_ret_empty"])
            return
        if self.session.has_snapshot(slot):
            if self.session.load_snapshot(slot):
                self._sync_inspector_from_params()
                self.toastRequested.emit(f"{s['toast_snap_loaded']}{slot}")
        else:
            self._save_look_snapshot(slot)

    def _set_mask_brush_paint_mode(self, mode):
        if mode == "add" and self.canvas.mask_paint_mode == "add":
            mode = None
        elif mode == "erase" and self.canvas.mask_paint_mode == "erase":
            mode = None
        self.btn_mbrush_add.blockSignals(True)
        self.btn_mbrush_erase.blockSignals(True)
        self.btn_mbrush_add.setChecked(mode == "add")
        self.btn_mbrush_erase.setChecked(mode == "erase")
        self.btn_mbrush_add.blockSignals(False)
        self.btn_mbrush_erase.blockSignals(False)
        self.canvas.set_mask_paint_mode(mode)

    def _on_mask_brush_size_changed(self, val):
        self.val_mbrush_sz.setText(f"{int(val)} px")
        self.canvas.mask_brush_radius = float(val)
        self.canvas.update()

    def _clear_hand_brush_mask(self):
        self.session.clear_brush_mask()

    # ---------------- Geometry Straighten/Perspective & Multi-Mask Layer Stack ----------------

    def _on_geom_slider_changed(self, *_):
        if self._updating_ui:
            return
        if not self._slider_drag_undo_pushed:
            self.session.push_undo(include_pixels=False)
            self._slider_drag_undo_pushed = True
        p = self.session.params
        p.straighten_deg = self.sld_geom_ang.value() / 10.0
        p.persp_h = int(self.sld_geom_ph.value())
        p.persp_v = int(self.sld_geom_pv.value())
        self.val_geom_ang.setText(f"{p.straighten_deg:+.1f}°")
        self.val_geom_ph.setText(f"{p.persp_h:+d}")
        self.val_geom_pv.setText(f"{p.persp_v:+d}")
        self.session.develop(fast_preview=True)
        if not isinstance(self.sender(), QtWidgets.QAbstractSlider) or not self.sender().isSliderDown():
            self._slider_drag_undo_pushed = False

    def _on_geom_autocrop_toggled(self, checked):
        if self._updating_ui:
            return
        self.session.push_undo(include_pixels=False)
        self.session.params.geom_auto_crop = bool(checked)
        self.session.develop(fast_preview=False)

    def _reset_geometry(self):
        self.session.push_undo(include_pixels=False)
        p = self.session.params
        p.straighten_deg = 0.0
        p.persp_h = 0
        p.persp_v = 0
        p.geom_auto_crop = True
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)

    def _mask_type_label(self, mtype):
        s = STRINGS[self.lang]
        mapping = {
            1: s["ret_mask_lin"],
            2: s["ret_mask_rad"],
            3: s["ret_mask_lum"],
            4: s["ret_mask_col"],
            5: s["ret_mask_brush"],
        }
        return mapping.get(int(mtype), s["ret_mask_none"])

    def _refresh_mask_layers_list(self):
        self.mask_list.blockSignals(True)
        self.mask_list.clear()
        p = self.session.params
        for idx, lyr in enumerate(p.mask_layers):
            vis = "👁" if lyr.enabled else "○"
            title = lyr.name or self._mask_type_label(lyr.mask_type)
            item = QtWidgets.QListWidgetItem(f"{vis} {idx + 1}. {title}")
            if not lyr.enabled:
                item.setForeground(QtGui.QColor("#6E7B91"))
            self.mask_list.addItem(item)
        if 0 <= p.active_mask_idx < self.mask_list.count():
            self.mask_list.setCurrentRow(p.active_mask_idx)
        self.mask_list.blockSignals(False)

    def add_local_mask_layer_clicked(self, mask_type=5, name=""):
        self.session.push_undo(include_pixels=False, include_mask=True)
        p = self.session.params
        p.sync_active_layer_from_params(brush_mask_img=self.session.brush_mask_img)
        sz = self.session.base_image.size() if self.session.has_image() else None
        lyr = p.add_mask_layer(mask_type=int(mask_type), name=name, img_size=sz)
        self.session.brush_mask_img = lyr.brush_mask_img
        if int(mask_type) == 5:
            p.mask_show_overlay = True
            self._set_mask_brush_paint_mode("add")
        else:
            self._set_mask_brush_paint_mode(None)
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)
        self.canvas.update()
        return lyr

    def toggle_active_mask_layer_enabled(self):
        p = self.session.params
        lyr = p.active_mask_layer()
        if lyr is None:
            return
        self.session.push_undo(include_pixels=False)
        lyr.enabled = not lyr.enabled
        self._refresh_mask_layers_list()
        self.session.develop(fast_preview=False)

    def delete_active_mask_layer_clicked(self):
        p = self.session.params
        if not (0 <= p.active_mask_idx < len(p.mask_layers)):
            return
        self.session.push_undo(include_pixels=False, include_mask=True)
        p.remove_mask_layer(p.active_mask_idx)
        act = p.active_mask_layer()
        if act is not None and not act.brush_mask_img.isNull():
            self.session.brush_mask_img = act.brush_mask_img
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)
        self.canvas.update()

    def _on_mask_list_row_selected(self, row):
        if self._updating_ui or row < 0:
            return
        p = self.session.params
        if row >= len(p.mask_layers) or row == p.active_mask_idx:
            return
        p.sync_active_layer_from_params(brush_mask_img=self.session.brush_mask_img)
        p.active_mask_idx = row
        p.load_active_layer_into_params()
        act = p.active_mask_layer()
        if act is not None:
            if act.brush_mask_img.isNull() and self.session.has_image():
                bm = QtGui.QImage(
                    self.session.base_image.width(), self.session.base_image.height(), QtGui.QImage.Format_Grayscale8
                )
                bm.fill(0)
                act.brush_mask_img = bm
            self.session.brush_mask_img = act.brush_mask_img
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)
        self.canvas.update()

    def _set_hold_original(self, held):
        self.canvas.hold_original = bool(held)
        self.canvas.update()

    def _reset_sliders_only(self):
        self.session.reset_parametric_only()
        self._sync_inspector_from_params()

    def _revert_full_original(self):
        self.session.reset_to_original_import()
        self._sync_inspector_from_params()
        self.canvas.fit_to_view()

    def _clear_current_photo(self):
        self.session.clear_image()
        self._sync_inspector_from_params()

    def activate_portrait_brush_preset(self, preset_key):
        """Creates a dedicated non-destructive hand-painted Brush Mask layer pre-tuned for Eye Sparkle,
        Teeth Whitening, or Anti-Shine / Under-Eye Softening and immediately activates Brush Mask painting."""
        s = STRINGS[self.lang]
        if not self.session.has_image():
            self.toastRequested.emit(s["toast_ret_empty"])
            return
        specs = {
            "eye":   (s["ret_pbrush_eye"],   {"mask_exp": 0.42, "mask_cont": 22, "mask_sat": 12,  "mask_temp": -6,  "mask_clarity": 38, "mask_sharpen": 52, "mask_blur": 0}),
            "teeth": (s["ret_pbrush_teeth"], {"mask_exp": 0.34, "mask_cont": 6,  "mask_sat": -46, "mask_temp": -24, "mask_clarity": 10, "mask_sharpen": 12, "mask_blur": 0}),
            "matte": (s["ret_pbrush_matte"], {"mask_exp": 0.26, "mask_cont": -18,"mask_sat": -10, "mask_temp": 4,   "mask_clarity": -28,"mask_sharpen": 0,  "mask_blur": 14}),
        }
        title, cfg = specs.get(preset_key, specs["eye"])
        lyr = self.add_local_mask_layer_clicked(mask_type=5, name=title)
        if lyr is None:
            return
        p = self.session.params
        for k, v in cfg.items():
            setattr(p, k, v)
        p.sync_active_layer_from_params(brush_mask_img=self.session.brush_mask_img)
        self.tabs.setCurrentIndex(self.MASK_TAB_INDEX)
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)
        self.toastRequested.emit(s["toast_pbrush_ready"] + title)

    def _on_file_dropped(self, path):
        if path and os.path.exists(path):
            from .retouch_engine import load_photo_or_raw_qimage
            qimg, is_raw = load_photo_or_raw_qimage(path)
            if not qimg.isNull():
                self.load_external_image(qimg, os.path.basename(path))
                if is_raw:
                    self.toastRequested.emit(STRINGS[self.lang]["toast_raw_loaded"] + os.path.basename(path))

    def load_external_image(self, qimg, source_label="Canvas"):
        if self.session.load_qimage(qimg, reset_history=False):
            self._sync_inspector_from_params()
            self.canvas.fit_to_view()
            self.toastRequested.emit(STRINGS[self.lang]["toast_ret_imported"] + source_label)

    def open_photo_dialog(self):
        s = STRINGS[self.lang]
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            s["ret_open_photo"],
            os.path.join(os.path.expanduser("~"), "Pictures"),
            "Photos & Camera RAW (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.dng *.cr2 *.nef *.arw *.orf *.raf *.rw2)",
        )
        if path and os.path.exists(path):
            from .retouch_engine import load_photo_or_raw_qimage
            qimg, is_raw = load_photo_or_raw_qimage(path)
            if not qimg.isNull():
                self.load_external_image(qimg, os.path.basename(path))
                if is_raw:
                    self.toastRequested.emit(s["toast_raw_loaded"] + os.path.basename(path))

    def export_photo_dialog(self):
        s = STRINGS[self.lang]
        if not self.session.has_image():
            self.toastRequested.emit(s["toast_ret_empty"])
            return
        dlg = MRExportPhotoDialog(lang=self.lang, default_2x=self.chk_export_2x.isChecked(), parent=self)
        if dlg.exec_() != QtWidgets.QDialog.Accepted:
            return
        opts = dlg.get_options()
        ext_map = {
            "jpg":  (".jpg",  "JPEG High Quality (*.jpg *.jpeg)"),
            "png":  (".png",  "PNG Lossless (*.png)"),
            "webp": (".webp", "WebP Image (*.webp)"),
        }
        def_ext, filt = ext_map.get(opts["fmt"], (".jpg", "JPEG High Quality (*.jpg *.jpeg)"))
        default_p = os.path.join(os.path.expanduser("~"), "Pictures", f"mr_retouched_photo{def_ext}")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, s["ret_export_btn"], default_p, filt)
        if path:
            if not os.path.splitext(path)[1]:
                path += def_ext
            base_out = self.session.develop_full_for_export(upscale_2x=False)
            ok = export_qimage_with_options(
                base_out,
                path,
                quality=opts["quality"],
                max_edge=opts["max_edge"],
                upscale_2x=opts["upscale_2x"],
                frame_style=opts["frame_style"],
                frame_caption=opts["frame_caption"],
                watermark_text=opts["watermark_text"],
                watermark_pos=opts["watermark_pos"],
                watermark_opacity=opts["watermark_opacity"],
            )
            if ok:
                self.toastRequested.emit(s["toast_ret_exported"] + os.path.basename(path))

    def send_back_to_drawing(self):
        if not self.session.has_image():
            self.toastRequested.emit(STRINGS[self.lang]["toast_ret_empty"])
            return
        out = self.session.develop_full_for_export()
        if not out.isNull():
            self.sendRetouchedToDrawing.emit(out, "Retouched_Master")

    def send_to_video_timeline(self):
        if not self.session.has_image():
            self.toastRequested.emit(STRINGS[self.lang]["toast_ret_empty"])
            return
        out = self.session.develop_full_for_export()
        if not out.isNull():
            self.sendRetouchedToVideo.emit(out, "Retouched_Shot")

    # ---------------- 3-Way Wheels, PS Selective Color, .cube 3D LUT, User Presets & Smart Masks ----------------

    def _on_grading_wheel_changed(self, zone_id, hue_deg, sat_01, is_final):
        if self._updating_ui:
            return
        if not self._slider_drag_undo_pushed:
            self.session.push_undo(include_pixels=False)
            self._slider_drag_undo_pushed = True
        cur_lum = self.session.params.color_wheels[zone_id][2]
        self.session.params.color_wheels[zone_id] = [float(hue_deg), float(sat_01), int(cur_lum)]
        self.session.develop(fast_preview=not is_final)
        if is_final:
            self._slider_drag_undo_pushed = False

    def _on_wheel_lum_changed(self, zone_id, val):
        if self._updating_ui:
            return
        if not self._slider_drag_undo_pushed:
            self.session.push_undo(include_pixels=False)
            self._slider_drag_undo_pushed = True
        self.session.params.color_wheels[zone_id][2] = int(val)
        self._wheel_lum_sliders[zone_id][1].setText(f"L {int(val):+d}")
        self.session.develop(fast_preview=True)
        if not isinstance(self.sender(), QtWidgets.QAbstractSlider) or not self.sender().isSliderDown():
            self._slider_drag_undo_pushed = False

    def _reset_color_wheels(self):
        self.session.push_undo(include_pixels=False)
        self.session.params.color_wheels = {
            "shadows":    [210.0, 0.0, 0],
            "midtones":   [32.0,  0.0, 0],
            "highlights": [42.0,  0.0, 0],
        }
        self.session.params.wheel_balance = 0
        self.session.params.wheel_blending = 50
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)

    def _select_selective_band(self, band_id):
        self._active_sel_band = band_id
        if band_id in self._sel_band_btns:
            self._sel_band_btns[band_id].setChecked(True)
        self._updating_ui = True
        try:
            self._sync_selective_cmyk_sliders()
        finally:
            self._updating_ui = False

    def _sync_selective_cmyk_sliders(self):
        vals = self.session.params.selective_color.get(self._active_sel_band, [0, 0, 0, 0])
        for ci in range(4):
            _lbl, sld, v_lbl = self._sel_cmyk_sliders[ci]
            sld.setValue(int(vals[ci]))
            v_lbl.setText(f"{int(vals[ci]):+d}%")

    def _on_selective_cmyk_moved(self, comp_idx, val):
        if self._updating_ui:
            return
        if not self._slider_drag_undo_pushed:
            self.session.push_undo(include_pixels=False)
            self._slider_drag_undo_pushed = True
        self.session.params.selective_color[self._active_sel_band][comp_idx] = int(val)
        self._sel_cmyk_sliders[comp_idx][2].setText(f"{int(val):+d}%")
        self.session.develop(fast_preview=True)
        if not isinstance(self.sender(), QtWidgets.QAbstractSlider) or not self.sender().isSliderDown():
            self._slider_drag_undo_pushed = False

    def _reset_selective_color(self):
        self.session.push_undo(include_pixels=False)
        for bid, *_ in SELECTIVE_COLOR_BANDS:
            self.session.params.selective_color[bid] = [0, 0, 0, 0]
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)

    def _refresh_user_presets_combo(self):
        s = STRINGS[self.lang]
        self._user_presets_cache = load_user_retouch_presets()
        self.cmb_user_preset.blockSignals(True)
        self.cmb_user_preset.clear()
        self.cmb_user_preset.addItem(s["ret_user_preset_ph"], "")
        for item in self._user_presets_cache:
            self.cmb_user_preset.addItem(f"★ {item.get('name', 'Preset')}", item.get("id", ""))
        self.cmb_user_preset.blockSignals(False)

    def _on_user_preset_selected(self, idx):
        pid = self.cmb_user_preset.itemData(idx)
        if not pid:
            return
        for item in self._user_presets_cache:
            if item.get("id") == pid:
                self.session.push_undo(include_pixels=False)
                self.session.params.load_from_dict(item.get("params", {}))
                self._sync_inspector_from_params()
                self.session.develop(fast_preview=False)
                break

    def save_custom_preset_dialog(self):
        s = STRINGS[self.lang]
        dlg = QtWidgets.QInputDialog(self)
        dlg.setWindowTitle(s["ret_save_preset_title"])
        dlg.setLabelText(s["ret_save_preset_prompt"])
        dlg.setTextValue("日系清透青橙" if self.lang == "zh" else "My Cinema Grade")
        dlg.setStyleSheet(
            "QInputDialog { background-color: #1B1F28; color: #E8EFFA; }"
            "QLabel { color: #DCE5F4; font-size: 11px; }"
            "QLineEdit { background-color: #11151C; color: #FFFFFF; border: 1px solid #4484CE; border-radius: 4px; padding: 5px; }"
        )
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            name = dlg.textValue().strip()
            if name:
                entry = save_user_retouch_preset(name, self.session.params)
                self._refresh_user_presets_combo()
                idx = self.cmb_user_preset.findData(entry["id"])
                if idx >= 0:
                    self.cmb_user_preset.setCurrentIndex(idx)
                self.toastRequested.emit(s["toast_preset_saved"] + entry["name"])

    def delete_selected_custom_preset(self):
        pid = self.cmb_user_preset.currentData()
        if pid and delete_user_retouch_preset(pid):
            self._refresh_user_presets_combo()

    def load_cube_lut_path(self, path):
        s = STRINGS[self.lang]
        entry = load_cube_lut_file(path)
        if entry is None:
            return False
        self.session.push_undo(include_pixels=False)
        self.session.params.cube_lut_path = os.path.abspath(path)
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)
        self.toastRequested.emit(f"{s['toast_lut_loaded']}{entry[0]} ({entry[1]}³)")
        return True

    def import_cube_lut_dialog(self):
        s = STRINGS[self.lang]
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            s["ret_lut_import"],
            os.path.expanduser("~"),
            "3D CUBE LUT (*.cube)",
        )
        if path and os.path.exists(path):
            try:
                self.load_cube_lut_path(path)
            except Exception as exc:
                self.toastRequested.emit(str(exc))

    def export_cube_lut_dialog(self):
        s = STRINGS[self.lang]
        default_p = os.path.join(os.path.expanduser("~"), "Pictures", "MR_Custom_Grade.cube")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            s["ret_lut_export"],
            default_p,
            "3D CUBE LUT (*.cube)",
        )
        if path:
            if not path.lower().endswith(".cube"):
                path += ".cube"
            title = os.path.splitext(os.path.basename(path))[0]
            if export_params_as_cube_lut(self.session.params, path, lut_size=17, title=title):
                self.toastRequested.emit(s["toast_lut_exported"] + os.path.basename(path))

    def clear_cube_lut(self):
        if not self.session.params.cube_lut_path:
            return
        self.session.push_undo(include_pixels=False)
        self.session.params.cube_lut_path = ""
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)

    def _update_mask_color_swatch(self, rgb_tuple):
        r, g, b = [max(0, min(255, int(c))) for c in rgb_tuple]
        self.frm_mask_swatch.setStyleSheet(
            f"background-color: rgb({r},{g},{b}); border: 1px solid #DCE6F7; border-radius: 4px;"
        )

    def _on_inspector_tab_changed(self, idx):
        if idx != self.MASK_TAB_INDEX:
            if self.btn_mask_pick.isChecked():
                self.btn_mask_pick.setChecked(False)
            if self.canvas.mask_paint_mode is not None:
                self._set_mask_brush_paint_mode(None)
        self.canvas.show_mask_overlay = (
            idx == self.MASK_TAB_INDEX and self.session.params.mask_type in (1, 2)
        )
        self.canvas.update()

    def _set_local_mask_type(self, mtype):
        if self._updating_ui:
            return
        self.session.push_undo(include_pixels=False)
        p = self.session.params
        mtype_i = int(mtype)
        if mtype_i > 0 and not p.mask_layers:
            sz = self.session.base_image.size() if self.session.has_image() else None
            lyr = p.add_mask_layer(mask_type=mtype_i, name="", img_size=sz)
            self.session.brush_mask_img = lyr.brush_mask_img
        else:
            p.mask_type = mtype_i
            act = p.active_mask_layer()
            if act is not None:
                if mtype_i == 0:
                    act.enabled = False
                else:
                    act.enabled = True
                    act.mask_type = mtype_i
        if mtype_i in self._mask_mode_btns:
            self._mask_mode_btns[mtype_i].setChecked(True)
        if mtype_i == 1:
            p.mask_p0 = (0.50, 0.12)
            p.mask_p1 = (0.50, 0.54)
        elif mtype_i == 2:
            p.mask_p0 = (0.50, 0.46)
            p.mask_p1 = (0.78, 0.74)
        elif mtype_i == 5:
            self.session.ensure_brush_mask()
            p.mask_show_overlay = True
            self.chk_mask_show.blockSignals(True)
            self.chk_mask_show.setChecked(True)
            self.chk_mask_show.blockSignals(False)
            self._set_mask_brush_paint_mode("add")
        if mtype_i != 5 and self.canvas.mask_paint_mode is not None:
            self._set_mask_brush_paint_mode(None)
        if mtype_i != 4 and self.btn_mask_pick.isChecked():
            self.btn_mask_pick.setChecked(False)
        p.sync_active_layer_from_params(brush_mask_img=self.session.brush_mask_img)
        self._refresh_mask_layers_list()
        self.brush_mask_box.setVisible(mtype_i == 5)
        self.lum_mask_box.setVisible(mtype_i == 3)
        self.col_mask_box.setVisible(mtype_i == 4)
        self.canvas.show_mask_overlay = (mtype_i in (1, 2) and self.tabs.currentIndex() == self.MASK_TAB_INDEX)
        self.session.develop(fast_preview=False)
        self.canvas.update()

    def _apply_luma_mask_preset(self, lo_pct, hi_pct):
        self.session.push_undo(include_pixels=False)
        self.session.params.mask_lum_min = int(lo_pct)
        self.session.params.mask_lum_max = int(hi_pct)
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)

    def _on_mask_eyedropper_toggled(self, checked):
        s = STRINGS[self.lang]
        self.btn_mask_pick.setText(s["ret_col_picking"] if checked else s["ret_col_pick"])
        self.canvas.set_mask_eyedropper(checked)

    def _on_canvas_mask_color_sampled(self, r, g, b):
        self.btn_mask_pick.blockSignals(True)
        self.btn_mask_pick.setChecked(False)
        self.btn_mask_pick.setText(STRINGS[self.lang]["ret_col_pick"])
        self.btn_mask_pick.blockSignals(False)

        self.session.push_undo(include_pixels=False)
        self.session.params.mask_type = 4
        self.session.params.mask_color_rgb = (int(r), int(g), int(b))
        self._update_mask_color_swatch((r, g, b))
        self._sync_inspector_from_params()
        self.session.develop(fast_preview=False)
        self.toastRequested.emit(f"{STRINGS[self.lang]['toast_mask_color_picked']}RGB({r}, {g}, {b})")

    def _on_mask_show_overlay_toggled(self, checked):
        if self._updating_ui:
            return
        self.session.params.mask_show_overlay = bool(checked)
        self.session.develop(fast_preview=False)

    def _on_mask_invert_toggled(self, checked):
        if self._updating_ui:
            return
        self.session.push_undo(include_pixels=False)
        self.session.params.mask_invert = bool(checked)
        self.session.develop(fast_preview=False)

    def _on_mask_handles_dragged(self, is_final):
        self.session.develop(fast_preview=not is_final)

    def apply_smart_cutout_clicked(self):
        s = STRINGS[self.lang]
        if not self.session.has_image():
            self.toastRequested.emit(s["toast_ret_empty"])
            return
        bg_id = self.cmb_cut_bg.currentData()
        bg_col = None
        for bid, _k, col in self._cut_bg_specs:
            if bid == bg_id:
                bg_col = col
                break
        if self.session.apply_smart_cutout(
            tolerance=self.sld_cut_tol.value(),
            sticker_stroke_px=self.sld_cut_stroke.value(),
            bg_color=bg_col,
        ):
            self.toastRequested.emit(s["toast_cutout_done"])

    def send_cutout_to_video_pip_clicked(self):
        s = STRINGS[self.lang]
        if not self.session.has_image():
            self.toastRequested.emit(s["toast_ret_empty"])
            return
        # Ensure transparent cutout + current sticker border is applied before sending to V2 PiP
        self.session.apply_smart_cutout(
            tolerance=self.sld_cut_tol.value(),
            sticker_stroke_px=max(4, self.sld_cut_stroke.value()),
            bg_color=None,
        )
        out = self.session.develop_full_for_export()
        if not out.isNull():
            self.sendCutoutToVideoPiP.emit(out, "Cutout_Sticker")

    def start_batch_export(self, files, out_dir, out_ext=".jpg"):
        if not files or not out_dir:
            return None
        self.batch_prog.setRange(0, len(files))
        self.batch_prog.setValue(0)
        self.batch_prog.show()
        self.btn_batch_export.setEnabled(False)

        worker = MRBatchRetouchThread(files, out_dir, self.session.params, out_ext=out_ext, parent=self)
        worker.progressChanged.connect(lambda idx, _tot, _fn: self.batch_prog.setValue(idx))

        def _done(cnt, folder):
            self.batch_prog.hide()
            self.btn_batch_export.setEnabled(True)
            self.toastRequested.emit(f"{STRINGS[self.lang]['toast_batch_done']}{cnt} -> {os.path.basename(folder)}")

        worker.batchFinished.connect(_done)
        self._batch_worker = worker
        worker.start()
        return worker

    def batch_export_dialog(self):
        s = STRINGS[self.lang]
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self,
            s["ret_batch_btn"],
            os.path.join(os.path.expanduser("~"), "Pictures"),
            "Photos & Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not files:
            return
        out_dir = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            s["ret_batch_btn"],
            os.path.dirname(files[0]),
        )
        if not out_dir:
            return
        self.start_batch_export(files, out_dir, out_ext=".jpg")

    # ---------------- Keyboard Shortcuts (Scoped when Retouch Visible) ----------------

    def keyPressEvent(self, event):
        k = event.key()
        if k == QtCore.Qt.Key_J:
            self.select_retouch_tool("heal")
            event.accept()
        elif k == QtCore.Qt.Key_S and not (event.modifiers() & QtCore.Qt.ControlModifier):
            self.select_retouch_tool("clone")
            event.accept()
        elif k == QtCore.Qt.Key_C and not (event.modifiers() & QtCore.Qt.ControlModifier):
            self.select_retouch_tool("crop")
            event.accept()
        elif k == QtCore.Qt.Key_BracketLeft:
            if self.canvas.mask_paint_mode in ("add", "erase"):
                self.sld_mbrush_sz.setValue(max(12, self.sld_mbrush_sz.value() - 10))
            else:
                self.sld_b_rad.setValue(max(4, self.sld_b_rad.value() - 5))
            event.accept()
        elif k == QtCore.Qt.Key_BracketRight:
            if self.canvas.mask_paint_mode in ("add", "erase"):
                self.sld_mbrush_sz.setValue(min(260, self.sld_mbrush_sz.value() + 10))
            else:
                self.sld_b_rad.setValue(min(180, self.sld_b_rad.value() + 5))
            event.accept()
        elif k == QtCore.Qt.Key_Z and not (event.modifiers() & QtCore.Qt.ControlModifier):
            self.canvas.toggle_100_percent()
            event.accept()
        elif k in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and self.canvas.current_tool == "crop":
            self._apply_crop()
            event.accept()
        elif k == QtCore.Qt.Key_Backslash:
            self.btn_split_cmp.toggle()
            event.accept()
        else:
            super().keyPressEvent(event)

    # ---------------- Live Bilingual Retranslation ----------------

    def retranslate(self, lang):
        self.lang = lang
        s = STRINGS[lang]
        is_zh = (lang == "zh")

        self.lbl_src_hdr.setText(s["ret_src_hdr"])
        self.btn_open_photo.setText(s["ret_open_photo"])
        self.btn_from_canvas.setText(s["ret_from_canvas"])
        self.btn_from_layer.setText(s["ret_from_layer"])
        self.btn_to_draw.setText(s["ret_to_draw"])
        self.btn_to_video.setText(s["ret_to_video"])
        self.btn_batch_export.setText(s["ret_batch_btn"])
        self.btn_batch_export.setToolTip(s["ret_batch_tip"])
        self.chk_export_2x.setText(s["ret_export_2x"])
        self.chk_export_2x.setToolTip(s["ret_export_2x_tip"])
        self.btn_export_photo.setText(s["ret_export_btn"])

        self.lbl_tools_hdr.setText(s["ret_tools_hdr"])
        for tid, key in self.TOOL_ITEMS:
            self._tool_btns[tid].setText(s[key])
        self.lbl_b_rad.setText(s["ret_brush_radius"])
        self.lbl_b_str.setText(s["ret_brush_str"])
        self.lbl_clone_hint.setText(s["ret_clone_hint"])

        self.btn_undo.setText(f"↶ {s['undo']}")
        self.btn_redo.setText(f"↷ {s['redo']}")
        self.btn_rot_l.setText(s["ret_rot_l"])
        self.btn_rot_r.setText(s["ret_rot_r"])
        self.btn_flip_h.setText(s["ret_flip_h"])
        self.btn_flip_h.setToolTip(s["ret_flip_h_tip"])
        self.btn_flip_v.setText(s["ret_flip_v"])
        self.btn_flip_v.setToolTip(s["ret_flip_v_tip"])
        self.btn_crop_apply.setText(s["ret_crop_apply"])
        self.btn_crop_cancel.setText(s["ret_crop_cancel"])
        self.btn_split_cmp.setText(s["ret_split_cmp"])
        self.btn_hold_orig.setText(s["ret_hold_orig"])
        self.btn_clip_warn.setText(s["ret_clip_warn"])
        self.btn_clip_warn.setToolTip(s["ret_clip_warn_tip"])
        self.btn_zoom_100.setText(s["ret_zoom_100"])
        self.btn_zoom_100.setToolTip(s["ret_zoom_100_tip"])
        self.btn_fit.setText(s["ret_fit"])
        self.btn_reset_params.setText(s["ret_reset_params"])
        self.btn_reset_params.setToolTip(s["ret_reset_params_tip"])
        self.btn_reset_all.setText(s["ret_reset_all"])
        self.btn_reset_all.setToolTip(s["ret_reset_all_tip"])
        self.btn_clear_photo.setText(s["ret_clear_photo"])

        self.btn_auto_light.setText(s["ret_auto_light"])
        self.btn_auto_light.setToolTip(s["ret_auto_light_tip"])
        self.btn_snap_save.setText(s["ret_snap_save"])
        self.btn_snap_save.setToolTip(s["ret_snap_save_tip"])
        for slot, act in self._snap_menu_actions.items():
            act.setText(f"{s['ret_snap_menu_fmt']}{slot}")
        for slot, btn in self._snap_btns.items():
            btn.setToolTip(s["ret_snap_slot_tip"])

        self.canvas.before_label = s["ret_before_lbl"]
        self.canvas.after_label = s["ret_after_lbl"]
        self.canvas.set_empty_hint(s["ret_empty_hint"])

        self.lbl_hist_hdr.setText(s["ret_hist_hdr"])
        self.tabs.setTabText(0, s["ret_tab_light"])
        self.tabs.setTabText(1, s["ret_tab_curve"])
        self.tabs.setTabText(2, s["ret_tab_grade"])
        self.tabs.setTabText(3, s["ret_tab_hsl"])
        self.tabs.setTabText(4, s["ret_tab_beauty"])
        self.tabs.setTabText(5, s["ret_tab_cutmask"])

        self.lbl_presets_hdr.setText(s["ret_presets_hdr"])
        for pid, zh_n, en_n in RETOUCH_PRESETS:
            if pid in self._preset_btns:
                self._preset_btns[pid].setText(zh_n if is_zh else en_n)
        self.btn_save_preset.setText(s["ret_save_preset"])
        self.btn_del_preset.setText("✕")
        self._refresh_user_presets_combo()

        self.lbl_lut_hdr.setText(s["ret_lut_hdr"])
        self.btn_lut_import.setText(s["ret_lut_import"])
        self.btn_lut_export.setText(s["ret_lut_export"])
        self.btn_lut_clear.setText("✕")
        self.lbl_lut_str.setText(s["ret_lut_str"])
        if not self.session.params.cube_lut_path:
            self.lbl_lut_name.setText(s["ret_lut_none"])

        # Tab 2: 3-Way Color Grading Wheels + PS Selective Color
        self.lbl_wheels_hdr.setText(s["ret_wheels_hdr"])
        self._wheel_title_lbls["shadows"].setText(s["ret_wheel_sh"])
        self._wheel_title_lbls["midtones"].setText(s["ret_wheel_md"])
        self._wheel_title_lbls["highlights"].setText(s["ret_wheel_hi"])
        self._grade_sliders["wheel_balance"][0].setText(s["ret_wheel_bal"])
        self._grade_sliders["wheel_blending"][0].setText(s["ret_wheel_bld"])
        self.btn_wheels_reset.setText(s["ret_wheels_reset"])

        self.lbl_sel_hdr.setText(s["ret_sel_hdr"])
        for bid, _hc, zh_n, en_n in SELECTIVE_COLOR_BANDS:
            if bid in self._sel_band_btns:
                self._sel_band_btns[bid].setText(zh_n if is_zh else en_n)
        for ci, k_sc in enumerate(("ret_sel_c", "ret_sel_m", "ret_sel_y", "ret_sel_k")):
            self._sel_cmyk_sliders[ci][0].setText(s[k_sc])
        self.btn_sel_reset.setText(s["ret_sel_reset"])

        self.lbl_wb_hdr.setText(s["ret_wb_hdr"])
        light_label_map = {
            "temp": "ret_temp",
            "tint": "ret_tint",
            "exposure": "ret_exp",
            "contrast": "ret_cont",
            "highlights": "ret_high",
            "shadows": "ret_shad",
            "whites": "ret_white",
            "blacks": "ret_black",
            "vibrance": "ret_vib",
            "saturation": "ret_sat",
        }
        for attr, k_str in light_label_map.items():
            self._light_sliders[attr][0].setText(s[k_str])

        self.lbl_curve_hdr.setText(s["ret_curve_hdr"])
        self.btn_curve_s.setText(s["ret_curve_s"])
        self.btn_curve_matte.setText(s["ret_curve_matte"])
        self.btn_curve_bright.setText(s["ret_curve_bright"])
        self.btn_curve_reset.setText(s["ret_curve_reset"])

        self.lbl_hsl_hdr.setText(s["ret_hsl_hdr"])
        for bid, _deg, _hc, zh_n, en_n in HSL_BANDS:
            if bid in self._hsl_band_btns:
                self._hsl_band_btns[bid].setText(zh_n if is_zh else en_n)
        self.lbl_hsl_hue.setText(s["ret_hsl_hue"])
        self.lbl_hsl_sat.setText(s["ret_hsl_sat"])
        self.lbl_hsl_lum.setText(s["ret_hsl_lum"])
        self.btn_hsl_reset.setText(s["ret_hsl_reset"])

        self.lbl_portrait_hdr.setText(s["ret_portrait_hdr"])
        self.btn_pbrush_eye.setText(s["ret_pbrush_eye"])
        self.btn_pbrush_teeth.setText(s["ret_pbrush_teeth"])
        self.btn_pbrush_matte.setText(s["ret_pbrush_matte"])
        self.lbl_beauty_hdr.setText(s["ret_beauty_hdr"])
        fx_label_map = {
            "skin_smooth": "ret_skin",
            "skin_even": "ret_skin_even",
            "anti_shine": "ret_anti_shine",
            "ca_defringe": "ret_ca_defringe",
            "clarity": "ret_clarity",
            "dehaze": "ret_dehaze",
            "sharpen": "ret_sharpen",
            "denoise": "ret_denoise",
            "bloom": "ret_bloom",
            "halation": "ret_halation",
            "vignette": "ret_vignette",
            "grain": "ret_grain",
        }
        for attr, k_str in fx_label_map.items():
            self._fx_sliders[attr][0].setText(s[k_str])

        self.lbl_cut_hdr.setText(s["ret_cut_hdr"])
        self.lbl_cut_tol.setText(s["ret_cut_tol"])
        self.lbl_cut_stroke.setText(s["ret_cut_stroke"])
        self.lbl_cut_bg.setText(s["ret_cut_bg"])
        for idx, (_bid, k_str, _col) in enumerate(self._cut_bg_specs):
            if idx < self.cmb_cut_bg.count():
                self.cmb_cut_bg.setItemText(idx, s[k_str])
        self.btn_cut_apply.setText(s["ret_cut_apply"])
        self.btn_cut_to_pip.setText(s["ret_cut_to_pip"])

        self.lbl_mask_hdr.setText(s["ret_mask_hdr"])
        self.btn_mlist_add.setText(s["ret_mlist_add"])
        self.btn_mlist_toggle.setText(s["ret_mlist_toggle"])
        self.btn_mlist_del.setText(s["ret_mlist_del"])
        self._refresh_mask_layers_list()
        self.lbl_geom_ang.setText(s["ret_geom_angle"])
        self.lbl_geom_ph.setText(s["ret_geom_ph"])
        self.lbl_geom_pv.setText(s["ret_geom_pv"])
        self.chk_geom_autocrop.setText(s["ret_geom_autocrop"])
        self.btn_geom_reset.setText(s["ret_geom_reset"])
        self._mask_mode_btns[0].setText(s["ret_mask_none"])
        self._mask_mode_btns[5].setText(s["ret_mask_brush"])
        self._mask_mode_btns[1].setText(s["ret_mask_lin"])
        self._mask_mode_btns[2].setText(s["ret_mask_rad"])
        self._mask_mode_btns[3].setText(s["ret_mask_lum"])
        self._mask_mode_btns[4].setText(s["ret_mask_col"])
        self.btn_mbrush_add.setText(s["ret_mbrush_add"])
        self.btn_mbrush_erase.setText(s["ret_mbrush_erase"])
        self.btn_mbrush_clear.setText(s["ret_mbrush_clear"])
        self.lbl_mbrush_sz.setText(s["ret_mbrush_sz"])
        self.btn_lum_hi.setText(s["ret_lum_hi"])
        self.btn_lum_mid.setText(s["ret_lum_mid"])
        self.btn_lum_sh.setText(s["ret_lum_sh"])
        self.btn_mask_pick.setText(
            s["ret_col_picking"] if self.btn_mask_pick.isChecked() else s["ret_col_pick"]
        )
        self.chk_mask_show.setText(s["ret_mask_show"])
        self.chk_mask_inv.setText(s["ret_mask_inv"])
        mask_label_map = {
            "mask_lum_min": "ret_lum_min",
            "mask_lum_max": "ret_lum_max",
            "mask_color_tol": "ret_col_tol",
            "mask_feather": "ret_mask_feather",
            "mask_exp": "ret_mask_exp",
            "mask_cont": "ret_mask_cont",
            "mask_sat": "ret_mask_sat",
            "mask_temp": "ret_mask_temp",
            "mask_hue": "ret_mask_hue",
            "mask_clarity": "ret_mask_clarity",
            "mask_sharpen": "ret_mask_sharpen",
            "mask_blur": "ret_mask_blur",
        }
        for attr, k_str in mask_label_map.items():
            self._mask_sliders[attr][0].setText(s[k_str])
