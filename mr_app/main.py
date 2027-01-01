import ctypes
import json
import os
import sys
import time
import traceback
from PyQt5 import QtCore, QtGui, QtWidgets
from .canvas_view import MRCanvasView
from .color_wheel import MRColorPanel
from .engine import MRDocument
from .i18n import APP_STYLESHEET, STRINGS
from .ui_panels import (
    MRDrawBottomBar,
    MRLayerControl,
    MRMinimalSplash,
    MRNewCanvasDialog,
    MRShortcutsDialog,
    MRToolRail,
    MRTopBar,
    install_slider_double_click_reset,
    make_mr_badge_pixmap,
)
from .video_engine import MRTimelapseRecorder
from .video_studio_ui import MRVideoStudioWorkspace
from .retouch_engine import NATIVE_DSP
from .retouch_studio_ui import MRRetouchStudioWorkspace
from .async_workers import MRAutoSaveManager
from .manga_tools import (
    MRLayerHSLDialog,
    MRMangaFXDialog,
    MRReferencePinboard,
    MRSlicerExportDialog,
    MRSpeechBubbleDialog,
    apply_layer_hsl_qimage,
    slice_qimage_to_folder,
)


DEFAULT_TOOL_SIZES = {
    "pencil": 7,
    "gpen": 10,
    "eraser": 36,
    "cel": 42,
    "tone": 68,
    "airbrush": 135,
    "blender": 55,
    "liquify": 64,
}


def _prefs_path():
    app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    portable_dir = os.path.join(app_root, "user_data")
    try:
        os.makedirs(portable_dir, exist_ok=True)
        return os.path.join(portable_dir, "mr_studio_prefs.json")
    except OSError:
        return os.path.join(os.path.expanduser("~"), ".mr_studio_prefs.json")


def load_prefs():
    try:
        p = _prefs_path()
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {"lang": "zh"}


def save_prefs(data):
    try:
        with open(_prefs_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


class MRMainWindow(QtWidgets.QMainWindow):
    def __init__(self, app_dir):
        super().__init__()
        self.app_dir = app_dir
        self.prefs = load_prefs()
        self.lang = self.prefs.get("lang", "zh")
        if self.lang not in ("en", "zh"):
            self.lang = "zh"

        self.tool_sizes = dict(DEFAULT_TOOL_SIZES)
        self.document = None
        self._stashed_main_draw_doc = None
        self._active_video_link = None  # dict: {"mode": "draw"|"retouch", "clip_idx": int, "title": str}
        self.timelapse = MRTimelapseRecorder()
        self.autosave = MRAutoSaveManager()
        self.recent_files = [p for p in self.prefs.get("recent_files", []) if isinstance(p, str)]
        self._win32_icons = []

        self.setObjectName("MRRoot")
        self.setStyleSheet(APP_STYLESHEET)
        self.setAcceptDrops(True)
        self._clip_sel_origin = None
        self.resize(1440, 900)
        self._apply_window_icon()

        # Root layout: Top Bar + Stacked Workspace [Page 0: Pure Drawing | Page 1: Video Editing Studio]
        root = QtWidgets.QWidget(self)
        root.setObjectName("MRRoot")
        root_lay = QtWidgets.QVBoxLayout(root)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        self.top_bar = MRTopBar(root)
        root_lay.addWidget(self.top_bar)

        # 3-Module Dynamic Link Round-Trip Banner (shown when editing a Video Clip live inside Draw or Retouch!)
        self.link_banner = QtWidgets.QFrame(root)
        self.link_banner.setFixedHeight(38)
        self.link_banner.setStyleSheet(
            "QFrame { background-color: #1A2F42; border-bottom: 1px solid #3C8CE7; }"
        )
        lb_lay = QtWidgets.QHBoxLayout(self.link_banner)
        lb_lay.setContentsMargins(14, 4, 14, 4)
        lb_lay.setSpacing(8)
        self.lbl_link_banner = QtWidgets.QLabel("")
        self.lbl_link_banner.setStyleSheet("color: #EAF4FF; font-size: 11px; font-weight: bold; border: none;")
        lb_lay.addWidget(self.lbl_link_banner, 1)

        self.btn_link_sync = QtWidgets.QPushButton()
        self.btn_link_sync.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_link_sync.setStyleSheet(
            "QPushButton { background-color: #1E6B5E; color: #FFFFFF; border: 1px solid #49C5B0; "
            "border-radius: 5px; padding: 4px 12px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background-color: #268777; }"
        )
        self.btn_link_sync.clicked.connect(self.commit_dynamic_link_sync)

        self.btn_link_append = QtWidgets.QPushButton()
        self.btn_link_append.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_link_append.setStyleSheet(
            "QPushButton { background-color: #24456E; color: #E8F2FF; border: 1px solid #4A88D9; "
            "border-radius: 5px; padding: 4px 10px; font-size: 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #2E588C; }"
        )
        self.btn_link_append.clicked.connect(self.append_dynamic_link_as_new_clip)

        self.btn_link_cancel = QtWidgets.QPushButton()
        self.btn_link_cancel.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_link_cancel.setStyleSheet(
            "QPushButton { background-color: #36252B; color: #F2CCD2; border: 1px solid #69414B; "
            "border-radius: 5px; padding: 4px 9px; font-size: 10px; }"
            "QPushButton:hover { background-color: #5E2B35; color: #FFFFFF; }"
        )
        self.btn_link_cancel.clicked.connect(self.cancel_dynamic_link)

        lb_lay.addWidget(self.btn_link_sync)
        lb_lay.addWidget(self.btn_link_append)
        lb_lay.addWidget(self.btn_link_cancel)
        self.link_banner.hide()
        root_lay.addWidget(self.link_banner)

        self.workspace_stack = QtWidgets.QStackedWidget(root)

        # Page 0: Pure Drawing & Picture Rendering Workspace (100% undisturbed)
        draw_page = QtWidgets.QWidget(self.workspace_stack)
        work_row = QtWidgets.QHBoxLayout(draw_page)
        work_row.setContentsMargins(0, 0, 0, 0)
        work_row.setSpacing(0)

        self.tool_rail = MRToolRail(draw_page)
        work_row.addWidget(self.tool_rail)

        center_wrap = QtWidgets.QWidget(draw_page)
        center_lay = QtWidgets.QVBoxLayout(center_wrap)
        center_lay.setContentsMargins(0, 0, 0, 0)
        center_lay.setSpacing(0)
        self.canvas = MRCanvasView(center_wrap)
        self.draw_bottom_bar = MRDrawBottomBar(center_wrap)
        center_lay.addWidget(self.canvas, 1)
        center_lay.addWidget(self.draw_bottom_bar)
        work_row.addWidget(center_wrap, 1)

        right_col = QtWidgets.QWidget(draw_page)
        right_col.setFixedWidth(286)
        right_lay = QtWidgets.QVBoxLayout(right_col)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(0)

        self.color_panel = MRColorPanel(right_col)
        self.color_panel.setFixedHeight(258)
        self.layer_control = MRLayerControl(right_col)
        right_lay.addWidget(self.color_panel)
        right_lay.addWidget(self.layer_control, 1)
        work_row.addWidget(right_col)

        # Page 1: Built-in Pro Photo Retouching & Illustration Post-Processing Studio
        self.retouch_studio = MRRetouchStudioWorkspace(self.workspace_stack)

        # Page 2: Built-in Pro Multi-Track Video Editing & Motion Manga Studio
        self.video_studio = MRVideoStudioWorkspace(self.workspace_stack)

        self.workspace_stack.addWidget(draw_page)
        self.workspace_stack.addWidget(self.retouch_studio)
        self.workspace_stack.addWidget(self.video_studio)
        root_lay.addWidget(self.workspace_stack, 1)

        self.toast_lbl = QtWidgets.QLabel(root)
        self.toast_lbl.setStyleSheet(
            "background-color: rgba(24, 30, 42, 236); color: #ECF3FF; "
            "border: 1px solid #3F6FA8; border-radius: 6px; padding: 6px 14px; font-size: 11px; font-weight: bold;"
        )
        self.toast_lbl.hide()
        self._toast_timer = QtCore.QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self.toast_lbl.hide)

        self.setCentralWidget(root)

        self.ref_pinboard = MRReferencePinboard(self)
        self.ref_pinboard.colorPicked.connect(self._on_ref_pin_color_picked)
        self.ref_pinboard.finished.connect(
            lambda _: (
                self.top_bar.btn_ref_pin.blockSignals(True),
                self.top_bar.btn_ref_pin.setChecked(False),
                self.top_bar.btn_ref_pin.blockSignals(False),
            )
        )

        self._autosave_timer = QtCore.QTimer(self)
        self._autosave_timer.setInterval(45000)
        self._autosave_timer.timeout.connect(self._run_silent_autosave)
        self._autosave_timer.start()

        # Spring-Loaded 'E' Temporary Eraser state + Unsaved Close Guard flag
        self._skip_close_prompt = False
        self._e_held_down = False
        self._e_press_ts = 0.0
        self._e_prev_tool = None
        self._e_erased_while_held = False
        self._e_hold_badge_timer = QtCore.QTimer(self)
        self._e_hold_badge_timer.setSingleShot(True)
        self._e_hold_badge_timer.setInterval(210)
        self._e_hold_badge_timer.timeout.connect(self._show_spring_eraser_badge)
        app_inst = QtWidgets.QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self)

        self._wire_signals()
        self._register_shortcuts()
        self.apply_language(self.lang)

        # Create initial ready-to-draw 300 DPI Manga & Rendering canvas immediately
        self._new_default_canvas(1500, 2100)
        self.select_tool("gpen")
        install_slider_double_click_reset(self)

    def _apply_window_icon(self):
        ico_path = os.path.join(self.app_dir, "assets", "MR.ico")
        qicon = QtGui.QIcon(ico_path) if os.path.exists(ico_path) else QtGui.QIcon(make_mr_badge_pixmap(64))
        QtWidgets.QApplication.instance().setWindowIcon(qicon)
        self.setWindowIcon(qicon)

        if os.path.exists(ico_path) and os.name == "nt":
            try:
                hwnd = int(self.winId())
                user32 = ctypes.windll.user32
                h_big = user32.LoadImageW(0, ico_path, 1, 256, 256, 0x0010)
                h_sm = user32.LoadImageW(0, ico_path, 1, 32, 32, 0x0010)
                if h_big:
                    self._win32_icons.append(h_big)
                    user32.SendMessageW(hwnd, 0x0080, 1, h_big)
                if h_sm:
                    self._win32_icons.append(h_sm)
                    user32.SendMessageW(hwnd, 0x0080, 0, h_sm)
            except Exception:
                pass

    def has_unsaved_changes(self):
        draw_dirty = bool(self.document is not None and getattr(self.document, "modified", False))
        ret_dirty = bool(
            self.retouch_studio.session.has_image()
            and getattr(self.retouch_studio.session, "modified", False)
        )
        vid_dirty = bool(
            (self.video_studio.clips or self.video_studio.pip_overlays)
            and getattr(self.video_studio, "modified", False)
        )
        return bool(draw_dirty or ret_dirty or vid_dirty)

    def closeEvent(self, event):
        if not self._skip_close_prompt and self.isVisible() and self.has_unsaved_changes():
            s = STRINGS[self.lang]
            box = QtWidgets.QMessageBox(self)
            box.setWindowTitle(s["close_unsaved_title"])
            box.setText(s["close_unsaved_msg"])
            box.setIcon(QtWidgets.QMessageBox.Question)
            box.setStyleSheet(
                "QMessageBox { background-color: #181C26; color: #E6EEF9; }"
                "QLabel { color: #E6EEF9; font-size: 12px; }"
                "QPushButton { background-color: #252E3E; color: #E6EEF9; border: 1px solid #3D4E6B; "
                "border-radius: 5px; padding: 6px 14px; font-size: 11px; font-weight: bold; min-width: 82px; }"
                "QPushButton:hover { background-color: #324159; color: #FFFFFF; }"
            )
            btn_save = box.addButton(s["close_btn_save"], QtWidgets.QMessageBox.AcceptRole)
            btn_discard = box.addButton(s["close_btn_discard"], QtWidgets.QMessageBox.DestructiveRole)
            btn_cancel = box.addButton(s["close_btn_cancel"], QtWidgets.QMessageBox.RejectRole)
            box.setDefaultButton(btn_save)
            box.exec_()
            clicked = box.clickedButton()
            if clicked == btn_cancel:
                event.ignore()
                return
            if clicked == btn_save:
                self._dispatch_save()
                if self.has_unsaved_changes():
                    event.ignore()
                    return

        # Gracefully stop background QThreads (media pre-warm, video export, batch retouch) before exit
        try:
            self._autosave_timer.stop()
            self._e_hold_badge_timer.stop()
            self.video_studio.shutdown_workers()
            bw = getattr(self.retouch_studio, "_batch_worker", None)
            if bw is not None and bw.isRunning():
                bw.requestInterruption()
                bw.wait(10000)
            self.ref_pinboard.hide()
        except Exception:
            pass
        super().closeEvent(event)

    def show_toast(self, text):
        self.toast_lbl.setText(text)
        self.toast_lbl.adjustSize()
        x = max(12, (self.width() - self.toast_lbl.width()) // 2)
        y = max(12, self.height() - self.toast_lbl.height() - 24)
        self.toast_lbl.move(x, y)
        self.toast_lbl.raise_()
        self.toast_lbl.show()
        self._toast_timer.start(1900)

    def _wire_signals(self):
        self.top_bar.workspaceModeChanged.connect(self.switch_workspace_mode)
        self.top_bar.timelapseToggled.connect(self.set_timelapse_enabled)
        self.top_bar.newClicked.connect(self.prompt_new_canvas)
        self.top_bar.openClicked.connect(self.open_file_dialog)
        self.top_bar.saveClicked.connect(self.save_project_dialog)
        self.top_bar.exportClicked.connect(self.export_image_dialog)
        self.top_bar.exportSliceClicked.connect(self.open_slicer_export_dialog)
        self.top_bar.undoClicked.connect(self.do_undo)
        self.top_bar.redoClicked.connect(self.do_redo)
        self.top_bar.sizeChanged.connect(self.set_brush_size)
        self.top_bar.opacityChanged.connect(self.set_brush_opacity)
        self.top_bar.stabilizerChanged.connect(self.set_stabilizer)
        self.top_bar.mirrorToggled.connect(self.canvas.set_mirror)
        self.top_bar.fitClicked.connect(self.canvas.fit_to_view)
        self.top_bar.refPinToggled.connect(self.toggle_ref_pinboard)
        self.top_bar.recent_menu.aboutToShow.connect(self._populate_recent_menu)
        self.top_bar.pipeToRetouchClicked.connect(self.quick_pipe_draw_to_retouch)
        self.top_bar.pipeToVideoClicked.connect(self.quick_pipe_draw_to_video)
        self.top_bar.shortcutsClicked.connect(self.open_shortcuts_dialog)
        self.top_bar.langToggleClicked.connect(self.toggle_language)

        self.tool_rail.toolSelected.connect(self.select_tool)
        self.tool_rail.mangaFXClicked.connect(self.open_manga_fx_dialog)
        self.tool_rail.resetInkClicked.connect(self.reset_ink_colors)
        self.tool_rail.swapColorClicked.connect(self.swap_colors)

        self.color_panel.colorSelected.connect(self.set_foreground_color)
        self.canvas.colorSampled.connect(self._on_canvas_color_sampled)
        self.canvas.strokeFinished.connect(self._on_stroke_finished)
        self.canvas.speechBubbleRequested.connect(self.open_speech_bubble_at)
        self.canvas.rotationChanged.connect(self.draw_bottom_bar.set_rotation_silent)
        self.canvas.zoomChanged.connect(self.draw_bottom_bar.set_zoom_silent)
        self.canvas.selectionChanged.connect(self.draw_bottom_bar.set_selection_active)

        self.draw_bottom_bar.rotationChanged.connect(self.canvas.set_rotation)
        self.draw_bottom_bar.stepRotationRequested.connect(self.canvas.step_rotation)
        self.draw_bottom_bar.resetRotationRequested.connect(self.canvas.reset_rotation)
        self.draw_bottom_bar.symmetryModeChanged.connect(self.canvas.set_symmetry_mode)
        self.draw_bottom_bar.perspectiveModeChanged.connect(self.canvas.set_perspective_mode)
        self.draw_bottom_bar.expandSelectionClicked.connect(lambda: self._modify_draw_selection(2))
        self.draw_bottom_bar.shrinkSelectionClicked.connect(lambda: self._modify_draw_selection(-2))
        self.draw_bottom_bar.invertSelectionClicked.connect(self._invert_draw_selection)
        self.draw_bottom_bar.deleteSelectionClicked.connect(self._delete_draw_selection)
        self.draw_bottom_bar.clearSelectionClicked.connect(self.canvas.clear_selection)

        self.retouch_studio.requestImportDrawingCanvas.connect(self.send_canvas_to_retouch)
        self.retouch_studio.requestImportActiveLayer.connect(self.send_active_layer_to_retouch)
        self.retouch_studio.sendRetouchedToDrawing.connect(self.receive_retouched_to_drawing)
        self.retouch_studio.sendRetouchedToVideo.connect(self.receive_retouched_to_video)
        self.retouch_studio.sendCutoutToVideoPiP.connect(self.receive_cutout_to_video_pip)
        self.retouch_studio.toastRequested.connect(self.show_toast)

        self.video_studio.requestCurrentCanvasClip.connect(self.send_canvas_to_video)
        self.video_studio.requestLayerBreakdownClips.connect(self.send_layer_breakdown_to_video)
        self.video_studio.requestTimelapseClip.connect(self.send_timelapse_to_video)
        self.video_studio.requestActiveLayerPiP.connect(self.send_active_layer_to_video_pip)
        self.video_studio.sendFrameToDrawing.connect(self.receive_frame_from_video)
        self.video_studio.requestLinkClipToDraw.connect(self.start_link_clip_to_draw)
        self.video_studio.requestLinkClipToRetouch.connect(self.start_link_clip_to_retouch)
        self.video_studio.toastRequested.connect(self.show_toast)

        self.layer_control.addLayerRequested.connect(self.add_layer)
        self.layer_control.extractLineartClicked.connect(self.extract_active_lineart)
        self.layer_control.layerHSLClicked.connect(self.open_layer_hsl_dialog)
        self.layer_control.duplicateClicked.connect(self.duplicate_layer)
        self.layer_control.renameClicked.connect(self.rename_layer)
        self.layer_control.deleteClicked.connect(self.delete_layer)
        self.layer_control.soloToggled.connect(self.toggle_solo_mode)
        self.layer_control.selectDisplayRow.connect(self.select_display_row)
        self.layer_control.toggleVisDisplayRow.connect(self.toggle_vis_display_row)
        self.layer_control.reorderDisplayRow.connect(self.reorder_display_row)
        self.layer_control.blendModeChanged.connect(self.set_layer_blend)
        self.layer_control.alphaLockToggled.connect(self.set_layer_alpha_lock)
        self.layer_control.clipAlphaToggled.connect(self.set_layer_clip_alpha)
        self.layer_control.layerOpacityChanged.connect(self.set_layer_opacity)
        self.layer_control.moveLayer.connect(self.move_layer)
        self.layer_control.mergeDownClicked.connect(self.merge_down)
        self.layer_control.combineVisibleClicked.connect(self.combine_visible)
        self.layer_control.flattenAllClicked.connect(self.flatten_all)

    def _register_shortcuts(self):
        draw_only_binds = [
            ("Ctrl+N", self.prompt_new_canvas),
            ("1", lambda: self.select_tool("pencil")),
            ("2", lambda: self.select_tool("gpen")),
            ("B", lambda: self.select_tool("gpen")),
            ("F", lambda: self.select_tool("fill")),
            ("4", lambda: self.select_tool("cel")),
            ("5", lambda: self.select_tool("airbrush")),
            ("6", lambda: self.select_tool("blender")),
            ("Q", lambda: self.select_tool("liquify")),
            ("G", lambda: self.select_tool("tone")),
            ("T", lambda: self.select_tool("bubble")),
            ("P", lambda: self.select_tool("picker")),
            ("L", lambda: self.select_tool("select")),
            ("W", lambda: self.select_tool("wand")),
            ("Ctrl+U", self.open_layer_hsl_dialog),
            ("Ctrl+D", self.canvas.clear_selection),
            ("Ctrl+Shift+I", self._invert_draw_selection),
            ("Ctrl+T", lambda: self.select_tool("transform")),
            ("D", self.reset_ink_colors),
            ("X", self.swap_colors),
            ("M", lambda: self.top_bar.btn_mirror.toggle()),
            ("[", lambda: self.adjust_brush_size(-3)),
            ("]", lambda: self.adjust_brush_size(3)),
        ]
        for seq, fn in draw_only_binds:
            sc = QtWidgets.QShortcut(QtGui.QKeySequence(seq), self)
            sc.activated.connect(lambda f=fn: f() if self.workspace_stack.currentIndex() == 0 else None)

        dual_binds = [
            ("F1", self.open_shortcuts_dialog),
            ("Ctrl+O", self._dispatch_open),
            ("Ctrl+S", self._dispatch_save),
            ("Ctrl+E", self._dispatch_export),
            ("Ctrl+0", self._dispatch_fit),
            ("Ctrl+Z", self.do_undo),
            ("Ctrl+Y", self.do_redo),
            ("Ctrl+Shift+Z", self.do_redo),
            ("Ctrl+C", self._dispatch_copy),
            ("Ctrl+Shift+C", self._dispatch_copy_merged),
            ("Ctrl+X", self._dispatch_cut),
            ("Ctrl+V", self._dispatch_paste),
        ]
        for seq, fn in dual_binds:
            sc = QtWidgets.QShortcut(QtGui.QKeySequence(seq), self)
            sc.activated.connect(fn)

    def _dispatch_open(self):
        idx = self.workspace_stack.currentIndex()
        if idx == 0:
            self.open_file_dialog()
        elif idx == 1:
            self.retouch_studio.open_photo_dialog()
        else:
            self.video_studio.open_mrv_dialog()

    def _dispatch_save(self):
        idx = self.workspace_stack.currentIndex()
        if idx == 0:
            self.save_project_dialog()
        elif idx == 1:
            self.retouch_studio.export_photo_dialog()
        else:
            self.video_studio.save_mrv_dialog()

    def _dispatch_export(self):
        idx = self.workspace_stack.currentIndex()
        if idx == 0:
            self.export_image_dialog()
        elif idx == 1:
            self.retouch_studio.export_photo_dialog()
        else:
            self.video_studio.export_master_dialog()

    def _dispatch_fit(self):
        idx = self.workspace_stack.currentIndex()
        if idx == 0:
            self.canvas.fit_to_view()
        elif idx == 1:
            self.retouch_studio.canvas.fit_to_view()

    # ---------------- System Clipboard (Ctrl+C / Ctrl+Shift+C / Ctrl+X / Ctrl+V) & Universal Drag-Drop ----------------

    @staticmethod
    def _focused_text_editor():
        fw = QtWidgets.QApplication.focusWidget()
        if isinstance(fw, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
            return fw
        return None

    def _dispatch_copy(self):
        ed = self._focused_text_editor()
        if ed is not None:
            ed.copy()
            return
        idx = self.workspace_stack.currentIndex()
        s = STRINGS[self.lang]
        if idx == 0:
            self.copy_from_drawing(cut=False, merged=False)
        elif idx == 1:
            if self.retouch_studio.session.has_image():
                out = self.retouch_studio.session.develop_full_for_export()
                if not out.isNull():
                    QtWidgets.QApplication.clipboard().setImage(out)
                    self.show_toast(s["toast_clip_copied"])
        else:
            frm = self.video_studio.monitor.current_frame()
            if frm is not None and not frm.isNull():
                QtWidgets.QApplication.clipboard().setImage(frm.copy())
                self.show_toast(s["toast_clip_copied"])

    def _dispatch_copy_merged(self):
        idx = self.workspace_stack.currentIndex()
        if idx == 0:
            self.copy_from_drawing(cut=False, merged=True)
        else:
            self._dispatch_copy()

    def _dispatch_cut(self):
        ed = self._focused_text_editor()
        if ed is not None:
            if not ed.isReadOnly():
                ed.cut()
            return
        if self.workspace_stack.currentIndex() == 0:
            self.copy_from_drawing(cut=True, merged=False)

    def _dispatch_paste(self):
        ed = self._focused_text_editor()
        if ed is not None:
            if not ed.isReadOnly():
                ed.paste()
            return
        qimg = self._read_clipboard_qimage()
        if qimg is None or qimg.isNull():
            return
        idx = self.workspace_stack.currentIndex()
        s = STRINGS[self.lang]
        if idx == 0:
            self.paste_into_drawing(qimg)
        elif idx == 1:
            self.retouch_studio.load_external_image(qimg, "Clipboard_Photo")
            self.show_toast(f"{s['toast_clip_pasted']}{qimg.width()}×{qimg.height()}")
        else:
            clip = self.video_studio.engine.create_clip_from_qimage(qimg, title="Clipboard_Clip", duration=3.0)
            self.video_studio.add_clip(clip)
            self.show_toast(f"{s['toast_clip_pasted']}{clip.title}")

    def copy_from_drawing(self, cut=False, merged=False):
        if self.document is None:
            return QtGui.QImage()
        if self.canvas._tx_active:
            self.canvas.commit_transform()
        self.document.recomposite_all()
        act = self.document.active_layer()
        src_img = self.document.composite_image if merged else (act.image if act is not None else None)
        if src_img is None or src_img.isNull():
            return QtGui.QImage()

        s = STRINGS[self.lang]
        if self.canvas.has_selection():
            br = self.canvas.selection_path.boundingRect().toAlignedRect().intersected(
                QtCore.QRect(0, 0, self.document.width, self.document.height)
            )
            if br.isEmpty():
                return QtGui.QImage()
            clip_img = QtGui.QImage(br.size(), QtGui.QImage.Format_ARGB32_Premultiplied)
            clip_img.fill(QtCore.Qt.transparent)
            p = QtGui.QPainter(clip_img)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setClipPath(self.canvas.selection_path.translated(-br.left(), -br.top()))
            p.drawImage(-br.left(), -br.top(), src_img)
            p.end()
            self._clip_sel_origin = (br.left(), br.top(), br.width(), br.height())
            QtWidgets.QApplication.clipboard().setImage(clip_img)
            if cut and not merged and act is not None and not act.locked:
                self.canvas.delete_selection_pixels()
                self.show_toast(s["toast_clip_cut"])
            else:
                self.show_toast(s["toast_clip_copied"])
            return clip_img

        clip_img = src_img.copy()
        self._clip_sel_origin = (0, 0, clip_img.width(), clip_img.height())
        QtWidgets.QApplication.clipboard().setImage(clip_img)
        if cut and not merged and act is not None and not act.locked and not act.is_paper:
            self.document.push_undo(act)
            act.image.fill(QtCore.Qt.transparent)
            self.document.recomposite_all()
            self._refresh_layers_ui()
            self.show_toast(s["toast_clip_cut"])
        else:
            self.show_toast(s["toast_clip_copied"])
        return clip_img

    @staticmethod
    def _read_clipboard_qimage():
        cb = QtWidgets.QApplication.clipboard()
        if cb is None:
            return QtGui.QImage()
        img = cb.image()
        if img is not None and not img.isNull():
            return img.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
        md = cb.mimeData()
        if md is not None and md.hasUrls():
            from .retouch_engine import load_photo_or_raw_qimage
            for u in md.urls():
                if u.isLocalFile():
                    lp = u.toLocalFile()
                    if lp and os.path.isfile(lp):
                        q, _is_r = load_photo_or_raw_qimage(lp)
                        if not q.isNull():
                            return q.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
        return QtGui.QImage()

    def paste_into_drawing(self, qimg=None):
        if self.document is None:
            return None
        src = qimg if (qimg is not None and not qimg.isNull()) else self._read_clipboard_qimage()
        if src is None or src.isNull():
            return None
        if self.canvas._tx_active:
            self.canvas.commit_transform()
        s = STRINGS[self.lang]
        lyr_name = f"{s['pasted_layer_prefix']}_{len(self.document.layers)}"
        lyr = self.document.add_layer("normal", name=lyr_name)

        draw_img = src
        if (
            self._clip_sel_origin is not None
            and self._clip_sel_origin[2] == src.width()
            and self._clip_sel_origin[3] == src.height()
            and 0 <= self._clip_sel_origin[0] < self.document.width
            and 0 <= self._clip_sel_origin[1] < self.document.height
        ):
            ox, oy = self._clip_sel_origin[0], self._clip_sel_origin[1]
        else:
            if src.width() > self.document.width or src.height() > self.document.height:
                draw_img = src.scaled(
                    self.document.width, self.document.height,
                    QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation,
                )
            ox = (self.document.width - draw_img.width()) // 2
            oy = (self.document.height - draw_img.height()) // 2

        p = QtGui.QPainter(lyr.image)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        p.drawImage(ox, oy, draw_img)
        p.end()
        self.document.recomposite_all()
        self._refresh_layers_ui()
        self.show_toast(s["toast_clip_pasted"] + lyr.name)
        return lyr

    def import_image_as_layer(self, path):
        if self.document is None or not path or not os.path.isfile(path):
            return None
        from .retouch_engine import load_photo_or_raw_qimage
        qimg, _is_raw = load_photo_or_raw_qimage(path)
        if qimg.isNull():
            return None
        base_name = os.path.splitext(os.path.basename(path))[0] or "Image_Layer"
        lyr = self.document.add_layer("normal", name=base_name)
        draw_img = qimg
        if qimg.width() > self.document.width or qimg.height() > self.document.height:
            draw_img = qimg.scaled(
                self.document.width, self.document.height,
                QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation,
            )
        ox = (self.document.width - draw_img.width()) // 2
        oy = (self.document.height - draw_img.height()) // 2
        p = QtGui.QPainter(lyr.image)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        p.drawImage(ox, oy, draw_img)
        p.end()
        self.document.recomposite_all()
        self._refresh_layers_ui()
        return lyr

    def handle_dropped_files(self, paths):
        """Universal file drag-and-drop dispatcher across Drawing, Retouch, and Video Studio."""
        valid = [p for p in (paths or []) if p and os.path.isfile(p)]
        if not valid:
            return 0
        s = STRINGS[self.lang]
        idx = self.workspace_stack.currentIndex()
        vid_only_exts = {".mrv", ".srt", ".mp4", ".mkv", ".mov", ".webm", ".avi", ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}

        if idx == 2:
            return self.video_studio.handle_dropped_files(valid)

        if idx == 1:
            cnt = 0
            for p in valid:
                ext = os.path.splitext(p)[1].lower()
                if ext == ".cube":
                    if self.retouch_studio.load_cube_lut_path(p):
                        cnt += 1
                elif ext in vid_only_exts:
                    self.top_bar._switch_mode_ui("video")
                    cnt += self.video_studio.handle_dropped_files([p])
                else:
                    self.retouch_studio._on_file_dropped(p)
                    cnt += 1
            return cnt

        # Drawing Workspace (idx == 0)
        vid_batch = []
        img_layers_added = 0
        handled = 0
        for p in valid:
            ext = os.path.splitext(p)[1].lower()
            if ext in (".mrp", ".psd"):
                doc = MRDocument.load_file(p)
                self._bind_document(doc)
                self._record_recent_file(p)
                if ext == ".psd":
                    self.show_toast(s["toast_psd_loaded"] + os.path.basename(p))
                handled += 1
            elif ext in vid_only_exts:
                vid_batch.append(p)
            else:
                if self.import_image_as_layer(p) is not None:
                    img_layers_added += 1
                    handled += 1

        if img_layers_added > 0:
            self.show_toast(f"{s['toast_dropped_layers']}{img_layers_added}")
        if vid_batch:
            self.top_bar._switch_mode_ui("video")
            handled += self.video_studio.handle_dropped_files(vid_batch)
        return handled

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if urls and self.handle_dropped_files(urls) > 0:
            event.acceptProposedAction()

    def switch_workspace_mode(self, mode):
        if mode == "retouch":
            self.video_studio.stop_playback_if_running()
            self.workspace_stack.setCurrentIndex(1)
            self.retouch_studio.setFocus()
            self.retouch_studio.canvas.fit_to_view()
        elif mode == "video":
            self.workspace_stack.setCurrentIndex(2)
            self.video_studio.setFocus()
        else:
            self.video_studio.stop_playback_if_running()
            self.workspace_stack.setCurrentIndex(0)

    def set_timelapse_enabled(self, enabled):
        self.timelapse.enabled = bool(enabled)
        if enabled and self.document is not None:
            self.timelapse.record_snapshot(self.document.composite_image)

    def _on_stroke_finished(self):
        if self._e_held_down and self.canvas.current_tool == "eraser":
            self._e_erased_while_held = True
        self._refresh_layers_ui()
        if self.timelapse.enabled and self.document is not None:
            self.timelapse.record_snapshot(self.document.composite_image)

    def open_shortcuts_dialog(self):
        dlg = MRShortcutsDialog(
            lang=self.lang,
            active_tab=self.workspace_stack.currentIndex(),
            parent=self,
        )
        dlg.exec_()

    def _show_spring_eraser_badge(self):
        if self._e_held_down and self._e_prev_tool and self._e_prev_tool != "eraser":
            self.draw_bottom_bar.set_status_badge(STRINGS[self.lang]["spring_eraser_badge"], highlight=True)

    def _on_e_key_press(self):
        if self._e_held_down:
            return
        self._e_held_down = True
        self._e_press_ts = time.perf_counter()
        self._e_prev_tool = self.canvas.current_tool
        self._e_erased_while_held = False
        if self._e_prev_tool != "eraser":
            self.select_tool("eraser")
            self._e_hold_badge_timer.start()

    def _on_e_key_release(self):
        if not self._e_held_down:
            return
        self._e_hold_badge_timer.stop()
        held_sec = time.perf_counter() - self._e_press_ts
        prev = self._e_prev_tool
        erased = self._e_erased_while_held or self.canvas._drawing
        self._e_held_down = False
        self._e_prev_tool = None
        self._e_erased_while_held = False
        if prev and prev != "eraser" and (held_sec >= 0.22 or erased):
            self.select_tool(prev)
        else:
            self._update_draw_status_badge()

    def eventFilter(self, obj, event):
        et = event.type()
        if et in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
            if (
                event.key() == QtCore.Qt.Key_E
                and not event.isAutoRepeat()
                and self.isActiveWindow()
                and self.workspace_stack.currentIndex() == 0
                and QtWidgets.QApplication.activeModalWidget() is None
            ):
                fw = QtWidgets.QApplication.focusWidget()
                if not isinstance(fw, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit, QtWidgets.QAbstractSpinBox)):
                    mods = event.modifiers()
                    if not (mods & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier)):
                        if et == QtCore.QEvent.KeyPress:
                            self._on_e_key_press()
                        else:
                            self._on_e_key_release()
                        return True
        return super().eventFilter(obj, event)

    def quick_pipe_draw_to_retouch(self):
        self.send_canvas_to_retouch()
        self.top_bar._switch_mode_ui("retouch")

    def quick_pipe_draw_to_video(self):
        self.send_canvas_to_video()
        self.top_bar._switch_mode_ui("video")

    # ---------------- 3-Module Closed-Loop Dynamic Link (Video ⇄ Draw ⇄ Retouch) ----------------

    def _refresh_link_banner_text(self):
        if not self._active_video_link:
            self.link_banner.hide()
            return
        s = STRINGS[self.lang]
        info = self._active_video_link
        tmpl = s["link_banner_draw"] if info["mode"] == "draw" else s["link_banner_retouch"]
        self.lbl_link_banner.setText(tmpl.format(idx=info["clip_idx"] + 1, title=info["title"]))
        self.btn_link_sync.setText(s["link_btn_sync"])
        self.btn_link_append.setText(s["link_btn_append"])
        self.btn_link_cancel.setText(s["link_btn_cancel"])
        self.link_banner.show()

    def start_link_clip_to_draw(self, clip_idx, base_frame_qimg, paint_overlay_qimg, clip_title):
        if base_frame_qimg is None or base_frame_qimg.isNull():
            return
        if self._stashed_main_draw_doc is None and self.document is not None:
            self._stashed_main_draw_doc = self.document

        from .engine import MRLayer
        w, h = base_frame_qimg.width(), base_frame_qimg.height()
        linked_doc = MRDocument(w, h, 300)
        base_lyr = MRLayer(w, h, "VideoFrame_Base", locked=True, is_paper=True)
        base_lyr.image = base_frame_qimg.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)

        paint_lyr = MRLayer(w, h, "Clip_Paint_Overlay")
        if paint_overlay_qimg is not None and not paint_overlay_qimg.isNull():
            scaled_p = paint_overlay_qimg.scaled(w, h, QtCore.Qt.IgnoreAspectRatio, QtCore.Qt.SmoothTransformation)
            paint_lyr.image = scaled_p.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)

        fx_glow = MRLayer(w, h, "Clip_Glow_FX", blend_mode="add", opacity=1.0)
        linked_doc.layers = [base_lyr, paint_lyr, fx_glow]
        linked_doc.active_index = 1
        linked_doc.recomposite_all()
        self._bind_document(linked_doc)

        self._active_video_link = {"mode": "draw", "clip_idx": clip_idx, "title": clip_title}
        self._refresh_link_banner_text()
        self.top_bar._switch_mode_ui("draw")
        self.canvas.fit_to_view()

    def start_link_clip_to_retouch(self, clip_idx, raw_frame_qimg, retouch_params, clip_title):
        if raw_frame_qimg is None or raw_frame_qimg.isNull():
            return
        rs = self.retouch_studio
        rs.session.load_qimage(raw_frame_qimg, reset_history=True)
        if retouch_params is not None:
            rs.session.params = retouch_params.clone()
            rs._sync_inspector_from_params()
            rs.session.develop(fast_preview=False)
        self._active_video_link = {"mode": "retouch", "clip_idx": clip_idx, "title": clip_title}
        self._refresh_link_banner_text()
        self.top_bar._switch_mode_ui("retouch")
        rs.canvas.fit_to_view()

    def _extract_linked_draw_transparent_overlay(self):
        if self.document is None or len(self.document.layers) < 2:
            return QtGui.QImage()
        saved_vis = [lyr.visible for lyr in self.document.layers]
        try:
            self.document.layers[0].visible = False
            self.document.recomposite_all()
            overlay = self.document.composite_image.copy()
        finally:
            for i, v in enumerate(saved_vis):
                self.document.layers[i].visible = v
            self.document.recomposite_all()
        return overlay

    def commit_dynamic_link_sync(self):
        if not self._active_video_link:
            return
        info = self._active_video_link
        c_idx = info["clip_idx"]
        title = info["title"]

        if info["mode"] == "draw" and self.document is not None:
            self.document.recomposite_all()
            full_comp = self.document.composite_image.copy()
            trans_overlay = self._extract_linked_draw_transparent_overlay()
            self.video_studio.apply_linked_drawing_to_clip(c_idx, full_comp, trans_overlay)
            if self._stashed_main_draw_doc is not None:
                self._bind_document(self._stashed_main_draw_doc)
                self._stashed_main_draw_doc = None
        elif info["mode"] == "retouch":
            rs = self.retouch_studio
            base_copy = rs.session.base_image.copy()
            params_copy = rs.session.params.clone()
            self.video_studio.apply_linked_retouch_to_clip(c_idx, base_copy, params_copy)

        self._active_video_link = None
        self.link_banner.hide()
        self.top_bar._switch_mode_ui("video")
        self.show_toast(STRINGS[self.lang]["toast_link_synced"] + title)

    def append_dynamic_link_as_new_clip(self):
        if not self._active_video_link:
            return
        info = self._active_video_link
        if info["mode"] == "draw" and self.document is not None:
            self.document.recomposite_all()
            img = self.document.composite_image.copy()
            if self._stashed_main_draw_doc is not None:
                self._bind_document(self._stashed_main_draw_doc)
                self._stashed_main_draw_doc = None
        else:
            img = self.retouch_studio.session.develop_full_for_export()
        clip = self.video_studio.engine.create_clip_from_qimage(img, title=f"Edited_{info['title']}", duration=2.5)
        self.video_studio.add_clip(clip)
        self._active_video_link = None
        self.link_banner.hide()
        self.top_bar._switch_mode_ui("video")
        self.show_toast(STRINGS[self.lang]["toast_clip_added"] + clip.title)

    def cancel_dynamic_link(self):
        if self._active_video_link and self._active_video_link["mode"] == "draw" and self._stashed_main_draw_doc is not None:
            self._bind_document(self._stashed_main_draw_doc)
            self._stashed_main_draw_doc = None
        self._active_video_link = None
        self.link_banner.hide()
        self.top_bar._switch_mode_ui("video")

    def send_canvas_to_retouch(self):
        if self.document is None:
            return
        self.document.recomposite_all()
        self.retouch_studio.load_external_image(self.document.composite_image.copy(), "Manga_Canvas")

    def send_active_layer_to_retouch(self):
        if self.document is None or self.document.active_layer() is None:
            return
        act = self.document.active_layer()
        self.retouch_studio.load_external_image(act.image.copy(), act.name)

    def receive_retouched_to_drawing(self, qimg, name):
        if self.document is None or qimg is None or qimg.isNull():
            return
        lyr = self.document.add_layer("normal", name=name)
        scaled = qimg.scaled(
            self.document.width, self.document.height,
            QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation,
        )
        p = QtGui.QPainter(lyr.image)
        ox = (self.document.width - scaled.width()) // 2
        oy = (self.document.height - scaled.height()) // 2
        p.drawImage(ox, oy, scaled)
        p.end()
        self.document.recomposite_all()
        self._refresh_layers_ui()
        self.top_bar._switch_mode_ui("draw")
        self.show_toast(STRINGS[self.lang]["toast_ret_to_draw"])

    def receive_retouched_to_video(self, qimg, name):
        clip = self.video_studio.engine.create_clip_from_qimage(qimg.copy(), title=name, duration=3.0)
        self.video_studio.add_clip(clip)
        self.top_bar._switch_mode_ui("video")
        self.show_toast(STRINGS[self.lang]["toast_clip_added"] + clip.title)

    def receive_cutout_to_video_pip(self, qimg, name):
        if qimg is None or qimg.isNull():
            return
        import uuid
        out_png = os.path.join(self.video_studio.engine.work_dir(), f"pip_cutout_{uuid.uuid4().hex[:8]}.png")
        qimg.save(out_png, "PNG")
        pip = self.video_studio.engine.probe_pip_media(out_png, start_time=self.video_studio._global_time)
        pip.title = name
        pip.scale_pct = 34
        pip.keyframe_anim = "talk_bounce"
        self.video_studio.add_pip_overlay(pip)
        self.top_bar._switch_mode_ui("video")
        self.show_toast(STRINGS[self.lang]["toast_pip_added"] + name)

    def send_canvas_to_video(self):
        if self.document is None:
            return
        self.document.recomposite_all()
        clip = self.video_studio.engine.create_clip_from_qimage(
            self.document.composite_image.copy(),
            title="Manga_Canvas",
            duration=3.0,
        )
        self.video_studio.add_clip(clip)
        self.show_toast(STRINGS[self.lang]["toast_clip_added"] + clip.title)

    def send_layer_breakdown_to_video(self):
        if self.document is None:
            return
        clips = self.video_studio.engine.create_layer_breakdown_clips(self.document, per_step_sec=1.2)
        if clips:
            self.video_studio.add_clips(clips)
            self.show_toast(f"{STRINGS[self.lang]['toast_clip_added']}{len(clips)} steps")

    def send_timelapse_to_video(self):
        s = STRINGS[self.lang]
        mp4 = self.timelapse.compile_timelapse_mp4(fps=12)
        if not mp4:
            self.show_toast(s["toast_rec_empty"])
            return
        clip = self.video_studio.engine.probe_media(mp4)
        clip.title = "Speedpaint_Timelapse.mp4"
        self.video_studio.add_clip(clip)
        self.show_toast(s["toast_clip_added"] + clip.title)

    def send_active_layer_to_video_pip(self):
        if self.document is None or self.document.active_layer() is None:
            return
        act = self.document.active_layer()
        src = act.image
        # Crop transparent margins around separate drawing layer if non-empty for crisp PiP sticker overlay
        small = src.scaled(300, 300, QtCore.Qt.KeepAspectRatio, QtCore.Qt.FastTransformation)
        sx = src.width() / max(1, small.width())
        sy = src.height() / max(1, small.height())
        min_x, min_y, max_x, max_y = small.width(), small.height(), -1, -1
        for y in range(small.height()):
            for x in range(small.width()):
                if QtGui.qAlpha(small.pixel(x, y)) > 8:
                    if x < min_x:
                        min_x = x
                    if y < min_y:
                        min_y = y
                    if x > max_x:
                        max_x = x
                    if y > max_y:
                        max_y = y
        if max_x >= min_x and max_y >= min_y:
            pad = 16
            rx0 = max(0, int(min_x * sx) - pad)
            ry0 = max(0, int(min_y * sy) - pad)
            rx1 = min(src.width(), int((max_x + 1) * sx) + pad)
            ry1 = min(src.height(), int((max_y + 1) * sy) + pad)
            cutout = src.copy(rx0, ry0, max(2, rx1 - rx0), max(2, ry1 - ry0))
        else:
            cutout = src.copy()

        import uuid
        out_png = os.path.join(self.video_studio.engine.work_dir(), f"pip_layer_{uuid.uuid4().hex[:8]}.png")
        cutout.save(out_png, "PNG")
        pip = self.video_studio.engine.probe_pip_media(out_png, start_time=self.video_studio._global_time)
        pip.title = act.name
        pip.scale_pct = 24
        self.video_studio.add_pip_overlay(pip)
        self.show_toast(STRINGS[self.lang]["toast_pip_added"] + act.name)

    def receive_frame_from_video(self, qimg, name):
        if self.document is None or qimg is None or qimg.isNull():
            return
        lyr = self.document.add_layer("normal", name=name)
        scaled = qimg.scaled(
            self.document.width, self.document.height,
            QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation,
        )
        p = QtGui.QPainter(lyr.image)
        ox = (self.document.width - scaled.width()) // 2
        oy = (self.document.height - scaled.height()) // 2
        p.drawImage(ox, oy, scaled)
        p.end()
        self.document.recomposite_all()
        self._refresh_layers_ui()
        self.top_bar._switch_mode_ui("draw")
        self.show_toast(STRINGS[self.lang]["toast_frame_sent"])

    def toggle_language(self):
        new_lang = "en" if self.lang == "zh" else "zh"
        self.prefs["lang"] = new_lang
        save_prefs(self.prefs)
        self.apply_language(new_lang)

    def apply_language(self, lang):
        self.lang = lang
        s = STRINGS[lang]
        self.setWindowTitle(s["app_title"])
        self.top_bar.retranslate(lang)
        self.tool_rail.retranslate(lang)
        self.draw_bottom_bar.retranslate(lang)
        self.color_panel.retranslate(lang)
        self.layer_control.retranslate(lang)
        self.retouch_studio.retranslate(lang)
        self.video_studio.retranslate(lang)
        self.ref_pinboard.retranslate(lang)
        self._refresh_link_banner_text()
        self._refresh_layers_ui()

    # ---------------- Tools & Colors ----------------

    def select_tool(self, tool_id):
        prev = self.canvas.current_tool
        if prev in self.tool_sizes:
            self.tool_sizes[prev] = int(round(self.canvas.brush_size))

        if tool_id == "fill":
            lasso = (not self.canvas.lasso_fill_mode) if prev == "fill" else False
            self.canvas.set_tool(
                "fill", lasso_fill=lasso, select_lasso=self.canvas.select_lasso_mode, wand_layer=self.canvas.wand_layer_only
            )
            self.tool_rail.set_active_tool(
                "fill", lasso_fill=lasso, select_lasso=self.canvas.select_lasso_mode, wand_layer=self.canvas.wand_layer_only
            )
            self._update_draw_status_badge()
            return

        if tool_id == "select":
            sel_lasso = (not self.canvas.select_lasso_mode) if prev == "select" else False
            self.canvas.set_tool(
                "select", lasso_fill=False, select_lasso=sel_lasso, wand_layer=self.canvas.wand_layer_only
            )
            self.tool_rail.set_active_tool(
                "select", lasso_fill=False, select_lasso=sel_lasso, wand_layer=self.canvas.wand_layer_only
            )
            self._update_draw_status_badge()
            return

        if tool_id == "wand":
            w_layer = (not self.canvas.wand_layer_only) if prev == "wand" else False
            self.canvas.set_tool("wand", lasso_fill=False, select_lasso=self.canvas.select_lasso_mode, wand_layer=w_layer)
            self.tool_rail.set_active_tool("wand", lasso_fill=False, select_lasso=self.canvas.select_lasso_mode, wand_layer=w_layer)
            self._update_draw_status_badge()
            return

        self.canvas.set_tool(
            tool_id, lasso_fill=False, select_lasso=self.canvas.select_lasso_mode, wand_layer=self.canvas.wand_layer_only
        )
        self.tool_rail.set_active_tool(
            tool_id, lasso_fill=False, select_lasso=self.canvas.select_lasso_mode, wand_layer=self.canvas.wand_layer_only
        )
        if tool_id in self.tool_sizes:
            sz = self.tool_sizes[tool_id]
            self.canvas.brush_size = float(sz)
            self.top_bar.set_brush_values_silent(sz, self.canvas.brush_opacity * 100.0)
        self._update_draw_status_badge()

    def _modify_draw_selection(self, delta_px):
        if self.canvas.modify_selection_radius(delta_px):
            key = "toast_sel_expanded" if delta_px > 0 else "toast_sel_shrunk"
            self.show_toast(STRINGS[self.lang][key])

    def _invert_draw_selection(self):
        if self.canvas.invert_selection():
            self.show_toast(STRINGS[self.lang]["toast_sel_inverted"])

    def _delete_draw_selection(self):
        if self.canvas.delete_selection_pixels():
            self.show_toast(STRINGS[self.lang]["toast_sel_cleared"])

    def set_brush_size(self, px):
        self.canvas.brush_size = float(px)
        if self.canvas.current_tool in self.tool_sizes:
            self.tool_sizes[self.canvas.current_tool] = int(px)
        self.canvas.update()

    def adjust_brush_size(self, delta):
        new_px = max(1, min(300, int(round(self.canvas.brush_size)) + delta))
        self.set_brush_size(new_px)
        self.top_bar.set_brush_values_silent(new_px, self.canvas.brush_opacity * 100.0)

    def set_brush_opacity(self, pct):
        self.canvas.brush_opacity = max(0.01, min(1.0, pct / 100.0))

    def set_stabilizer(self, mode_int):
        self.canvas.stabilizer_level = int(mode_int)

    def set_foreground_color(self, qcolor):
        self.canvas.fg_color = QtGui.QColor(qcolor)
        self.tool_rail.set_swatch_colors(self.canvas.fg_color, self.canvas.bg_color)

    def _on_canvas_color_sampled(self, qcolor):
        self.color_panel.set_color(qcolor, emit=False)
        self.tool_rail.set_swatch_colors(self.canvas.fg_color, self.canvas.bg_color)

    def reset_ink_colors(self):
        self.canvas.fg_color = QtGui.QColor("#141518")
        self.canvas.bg_color = QtGui.QColor("#FFFFFF")
        self.color_panel.set_color(self.canvas.fg_color, emit=False)
        self.tool_rail.set_swatch_colors(self.canvas.fg_color, self.canvas.bg_color)

    def swap_colors(self):
        self.canvas.fg_color, self.canvas.bg_color = self.canvas.bg_color, self.canvas.fg_color
        self.color_panel.set_color(self.canvas.fg_color, emit=False)
        self.tool_rail.set_swatch_colors(self.canvas.fg_color, self.canvas.bg_color)

    # ---------------- Document Lifecycle ----------------

    def _bind_document(self, doc):
        if self.document is not None:
            try:
                self.document.layersChanged.disconnect(self._refresh_layers_ui)
            except Exception:
                pass
        self.document = doc
        doc.layersChanged.connect(self._refresh_layers_ui)
        self.canvas.set_document(doc)
        self._refresh_layers_ui()

    def _new_default_canvas(self, w, h):
        s = STRINGS[self.lang]
        labels = {
            "paper": s["default_paper"],
            "base": s["default_base"],
            "shadow": s["default_shadow"],
            "glow": s["default_glow"],
            "ink": s["default_ink"],
        }
        doc = MRDocument.create_default_manga(w, h, labels=labels)
        self._bind_document(doc)

    def prompt_new_canvas(self):
        dlg = MRNewCanvasDialog(lang=self.lang, parent=self)
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            w, h = dlg.selected_dimensions()
            self._new_default_canvas(w, h)

    def open_file_dialog(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            STRINGS[self.lang]["open"],
            os.path.join(os.path.expanduser("~"), "Pictures"),
            "MR / Photoshop / Images (*.mrp *.psd *.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path:
            doc = MRDocument.load_file(path)
            self._bind_document(doc)
            self._record_recent_file(path)
            if path.lower().endswith(".psd"):
                self.show_toast(STRINGS[self.lang]["toast_psd_loaded"] + os.path.basename(path))

    def save_project_dialog(self):
        if self.document is None:
            return
        s = STRINGS[self.lang]
        default_path = self.document.file_path or os.path.join(
            os.path.expanduser("~"), "Pictures", "manga_project.mrp"
        )
        path, flt = QtWidgets.QFileDialog.getSaveFileName(
            self,
            s["save"],
            default_path,
            "MR Layered Project (*.mrp);;Photoshop Layered PSD (*.psd)",
        )
        if path:
            if "*.psd" in flt or path.lower().endswith(".psd"):
                if not path.lower().endswith(".psd"):
                    path += ".psd"
                self.document.export_image(path)
                self._record_recent_file(path)
                self.show_toast(s["toast_psd_saved"] + os.path.basename(path))
            else:
                if not path.lower().endswith(".mrp"):
                    path += ".mrp"
                self.document.save_project(path)
                self._record_recent_file(path)
                self.show_toast(s["toast_saved"] + os.path.basename(path))

    def export_image_dialog(self):
        if self.document is None:
            return
        s = STRINGS[self.lang]
        default_path = os.path.join(os.path.expanduser("~"), "Pictures", "manga_picture.png")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            s["export"],
            default_path,
            "PNG Image (*.png);;JPEG Image (*.jpg *.jpeg);;Photoshop Layered PSD (*.psd)",
        )
        if path:
            if self.document.export_image(path):
                self._refresh_layers_ui()
                key = "toast_psd_saved" if path.lower().endswith(".psd") else "toast_exported"
                self.show_toast(s[key] + os.path.basename(path))

    def open_slicer_export_dialog(self):
        if self.document is None:
            return
        if self.canvas._tx_active:
            self.canvas.commit_transform()
        self.document.recomposite_all()
        dlg = MRSlicerExportDialog(self.document.composite_image.copy(), lang=self.lang, parent=self)
        if dlg.exec_() == QtWidgets.QDialog.Accepted and dlg.exported_paths:
            self.show_toast(f"{STRINGS[self.lang]['toast_sliced_done']}{len(dlg.exported_paths)}")

    def do_undo(self):
        idx = self.workspace_stack.currentIndex()
        if idx == 1:
            self.retouch_studio.undo_retouch()
        elif idx == 2:
            self.video_studio.undo_video()
        elif self.document is not None:
            self.document.undo()

    def do_redo(self):
        idx = self.workspace_stack.currentIndex()
        if idx == 1:
            self.retouch_studio.redo_retouch()
        elif idx == 2:
            self.video_studio.redo_video()
        elif self.document is not None:
            self.document.redo()

    # ---------------- Layer Control & Combining ----------------

    def _update_draw_status_badge(self):
        if self._e_held_down and self._e_prev_tool and self._e_prev_tool != "eraser":
            return
        if self.document is None:
            self.draw_bottom_bar.set_status_badge("", highlight=False)
            return
        s = STRINGS[self.lang]
        t_key = f"tool_{self.canvas.current_tool}"
        if self.canvas.current_tool == "fill" and self.canvas.lasso_fill_mode:
            t_key = "tool_lasso_fill"
        elif self.canvas.current_tool == "select" and self.canvas.select_lasso_mode:
            t_key = "tool_lasso_select"
        elif self.canvas.current_tool == "wand" and self.canvas.wand_layer_only:
            t_key = "tool_wand_layer"
        t_lbl = s.get(t_key, self.canvas.current_tool)
        n_lyr = len(self.document.layers)
        lyr_unit = "层" if self.lang == "zh" else "L"
        self.draw_bottom_bar.set_status_badge(
            f"{self.document.width}×{self.document.height} · {n_lyr}{lyr_unit} · {t_lbl}",
            highlight=False,
        )

    def _refresh_layers_ui(self):
        self.layer_control.populate_from_document(self.document)
        self._update_draw_status_badge()

    def _display_row_to_doc_idx(self, row):
        if self.document is None:
            return -1
        return len(self.document.layers) - 1 - row

    def add_layer(self, role):
        if self.document is None:
            return
        s = STRINGS[self.lang]
        n = len(self.document.layers)
        prefix_map = {
            "normal": s["new_layer_prefix"],
            "ink": s["default_ink"],
            "base": s["default_base"],
            "shadow": s["default_shadow"],
            "glow": s["default_glow"],
        }
        self.document.add_layer(role=role, name=f"{prefix_map.get(role, 'Layer')}_{n}")

    def duplicate_layer(self):
        if self.document is not None:
            self.document.duplicate_active()

    def rename_layer(self):
        if self.document is None or self.document.active_layer() is None:
            return
        act = self.document.active_layer()
        s = STRINGS[self.lang]
        dlg = QtWidgets.QInputDialog(self)
        dlg.setWindowTitle(s["rename_title"])
        dlg.setLabelText(s["rename_label"])
        dlg.setTextValue(act.name)
        dlg.setStyleSheet(
            "QInputDialog { background-color: #1B1E26; color: #E5ECF6; }"
            "QLabel { color: #DCE3F0; font-size: 11px; }"
            "QLineEdit { background-color: #12151B; color: #FFFFFF; border: 1px solid #3F76B5; "
            "border-radius: 4px; padding: 5px; font-size: 12px; }"
            "QPushButton { background-color: #29313F; color: #E5ECF6; border: 1px solid #3D485C; "
            "border-radius: 4px; padding: 5px 12px; }"
        )
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            txt = dlg.textValue().strip()
            if txt:
                act.name = txt
                self._refresh_layers_ui()

    def delete_layer(self):
        if self.document is not None:
            self.document.delete_active()

    def toggle_solo_mode(self, enabled):
        if self.document is None:
            return
        self.document.set_solo_mode(enabled)
        s = STRINGS[self.lang]
        self.show_toast(s["toast_solo_on"] if enabled else s["toast_solo_off"])

    def select_display_row(self, row):
        idx = self._display_row_to_doc_idx(row)
        if self.document is not None and idx >= 0:
            self.document.set_active_index(idx)

    def reorder_display_row(self, src_row, dst_row):
        if self.document is None:
            return
        src_idx = self._display_row_to_doc_idx(src_row)
        dst_idx = self._display_row_to_doc_idx(dst_row)
        if src_idx >= 0 and dst_idx >= 0:
            self.document.reorder_layer(src_idx, dst_idx)

    def toggle_vis_display_row(self, row):
        idx = self._display_row_to_doc_idx(row)
        if self.document is not None and 0 <= idx < len(self.document.layers):
            lyr = self.document.layers[idx]
            lyr.visible = not lyr.visible
            if self.document.solo_active:
                self.document._solo_saved_vis[lyr.uid] = lyr.visible
            self.document.recomposite_all()
            self._refresh_layers_ui()

    def set_layer_blend(self, mode_id):
        if self.document is not None and self.document.active_layer() is not None:
            self.document.active_layer().blend_mode = mode_id
            self.document.recomposite_all()
            self._refresh_layers_ui()

    def set_layer_alpha_lock(self, locked):
        if self.document is not None and self.document.active_layer() is not None:
            self.document.active_layer().alpha_locked = bool(locked)
            self._refresh_layers_ui()

    def set_layer_clip_alpha(self, clip):
        if self.document is not None and self.document.active_layer() is not None:
            self.document.active_layer().clip_alpha = bool(clip)
            self.document.recomposite_all()
            self._refresh_layers_ui()

    def set_layer_opacity(self, pct):
        if self.document is not None and self.document.active_layer() is not None:
            self.document.active_layer().opacity = max(0.0, min(1.0, pct / 100.0))
            self.document.recomposite_all()
            self._refresh_layers_ui()

    def move_layer(self, delta):
        if self.document is not None:
            self.document.move_active(delta)

    def merge_down(self):
        if self.document is not None:
            self.document.merge_down()

    def combine_visible(self):
        if self.document is None:
            return
        s = STRINGS[self.lang]
        lyr = self.document.combine_visible_to_new_layer(s["combined_layer_name"])
        self.show_toast(s["toast_combined"] + lyr.name)

    def flatten_all(self):
        if self.document is None:
            return
        s = STRINGS[self.lang]
        self.document.flatten_all(s["combined_layer_name"])
        self.show_toast(s["toast_flattened"])

    # ---------------- Manga Finishing Suite, Reference Pinboard & Crash-Safe Auto-Save ----------------

    def toggle_ref_pinboard(self, checked):
        if checked:
            self.ref_pinboard.show()
            self.ref_pinboard.raise_()
        else:
            self.ref_pinboard.hide()

    def _on_ref_pin_color_picked(self, qcolor):
        self.set_foreground_color(qcolor)
        self.color_panel.set_color(qcolor, emit=False)

    def _find_editable_bubble_layer_at(self, doc_pt):
        if self.document is None:
            return None
        act = self.document.active_layer()
        if act is not None and act.visible and not act.locked and isinstance(getattr(act, "bubble_meta", None), dict):
            m = act.bubble_meta
            bw = float(m.get("bubble_w", 300)) * 0.62
            bh = float(m.get("bubble_h", 420)) * 0.62
            if abs(doc_pt.x() - float(m.get("cx", 0))) <= bw and abs(doc_pt.y() - float(m.get("cy", 0))) <= bh:
                return act
        for lyr in reversed(self.document.layers):
            if not lyr.visible or lyr.locked or not isinstance(getattr(lyr, "bubble_meta", None), dict):
                continue
            m = lyr.bubble_meta
            bw = float(m.get("bubble_w", 300)) * 0.58
            bh = float(m.get("bubble_h", 420)) * 0.58
            if abs(doc_pt.x() - float(m.get("cx", 0))) <= bw and abs(doc_pt.y() - float(m.get("cy", 0))) <= bh:
                return lyr
        return None

    def open_speech_bubble_at(self, doc_pt):
        if self.document is None:
            return
        edit_lyr = self._find_editable_bubble_layer_at(doc_pt)
        if edit_lyr is not None:
            old_meta = edit_lyr.bubble_meta
            center_pt = QtCore.QPointF(float(old_meta.get("cx", doc_pt.x())), float(old_meta.get("cy", doc_pt.y())))
            dlg = MRSpeechBubbleDialog(
                lang=self.lang,
                default_color=old_meta.get("ink_color", self.canvas.fg_color.name()),
                initial_meta=old_meta,
                parent=self,
            )
            if dlg.exec_() == QtWidgets.QDialog.Accepted:
                self.document.push_undo(edit_lyr)
                edit_lyr.image = dlg.build_for_canvas(self.document.width, self.document.height, center_pt)
                edit_lyr.bubble_meta = dlg.export_bubble_meta(center_pt)
                self.document.set_active_index(self.document.layers.index(edit_lyr))
                self.document.recomposite_all()
                self._refresh_layers_ui()
                self.show_toast(STRINGS[self.lang]["toast_bubble_updated"] + edit_lyr.name)
            return

        dlg = MRSpeechBubbleDialog(
            lang=self.lang,
            default_color=self.canvas.fg_color.name(),
            parent=self,
        )
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            bubble_img = dlg.build_for_canvas(self.document.width, self.document.height, doc_pt)
            lyr_name = "台词气泡_Bubble" if self.lang == "zh" else "Speech_Bubble"
            lyr = self.document.add_layer("ink", name=lyr_name)
            lyr.image = bubble_img
            lyr.bubble_meta = dlg.export_bubble_meta(doc_pt)
            self.document.recomposite_all()
            self._refresh_layers_ui()
            self.show_toast(STRINGS[self.lang]["toast_manga_layer"] + lyr.name)

    def open_layer_hsl_dialog(self):
        if self.document is None:
            return
        if self.canvas._tx_active:
            self.canvas.commit_transform()
        lyr = self.document.active_layer()
        if lyr is None or lyr.locked or lyr.is_paper or not lyr.visible:
            return
        clip_p = self.canvas.selection_path if self.canvas.has_selection() else None
        dlg = MRLayerHSLDialog(self.document, lyr, clip_path=clip_p, lang=self.lang, parent=self)
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            self._refresh_layers_ui()
            self.show_toast(STRINGS[self.lang]["toast_layer_hsl_done"])

    def open_manga_fx_dialog(self):
        if self.document is None:
            return
        dlg = MRMangaFXDialog(
            lang=self.lang,
            ink_color=self.canvas.fg_color.name(),
            parent=self,
        )
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            fx_img = dlg.build_for_canvas(self.document.width, self.document.height)
            fx_id = dlg.cmb_fx.currentData()
            lyr_name = f"MangaFX_{fx_id}"
            lyr = self.document.add_layer("ink", name=lyr_name)
            lyr.image = fx_img
            self.document.recomposite_all()
            self._refresh_layers_ui()
            self.show_toast(STRINGS[self.lang]["toast_manga_layer"] + lyr.name)

    def extract_active_lineart(self):
        if self.document is None:
            return
        if self.document.extract_active_lineart_to_alpha(self.canvas.fg_color):
            self._refresh_layers_ui()
            self.show_toast(STRINGS[self.lang]["toast_lineart_extracted"])

    def _record_recent_file(self, path):
        if not path:
            return
        norm = os.path.abspath(path)
        self.recent_files = [norm] + [p for p in self.recent_files if p != norm]
        self.recent_files = self.recent_files[:8]
        self.prefs["recent_files"] = self.recent_files
        save_prefs(self.prefs)

    def _run_silent_autosave(self):
        try:
            if self.document is not None and self.document.modified:
                was_mod = self.document.modified
                self.autosave.save_canvas_draft(self.document)
                self.document.modified = was_mod
            if self.video_studio.clips:
                self.video_studio.save_mrv_project(self.autosave.video_draft_path)
        except Exception:
            pass

    def _populate_recent_menu(self):
        m = self.top_bar.recent_menu
        m.clear()
        s = STRINGS[self.lang]
        added_any = False

        if self.autosave.has_canvas_draft():
            m.addAction(s["recent_recover_draw"], lambda: self.recover_autosave_draft("canvas"))
            added_any = True
        if self.autosave.has_video_draft():
            m.addAction(s["recent_recover_vid"], lambda: self.recover_autosave_draft("video"))
            added_any = True

        valid_recents = [p for p in self.recent_files if os.path.exists(p)]
        if valid_recents:
            if added_any:
                m.addSeparator()
            for rp in valid_recents:
                lbl = f"{os.path.basename(rp)}  ({os.path.dirname(rp)})"
                m.addAction(lbl, lambda p=rp: self._open_recent_path(p))
            added_any = True

        if not added_any:
            act = m.addAction(s["recent_empty"])
            act.setEnabled(False)

    def _open_recent_path(self, path):
        if not os.path.exists(path):
            return
        ext = os.path.splitext(path)[1].lower()
        if ext == ".mrv":
            if self.video_studio.load_mrv_project(path):
                self.top_bar._switch_mode_ui("video")
                self.show_toast(STRINGS[self.lang]["toast_mrv_loaded"] + os.path.basename(path))
        else:
            doc = MRDocument.load_file(path)
            self._bind_document(doc)
            self.top_bar._switch_mode_ui("draw")

    def recover_autosave_draft(self, kind):
        if kind == "canvas" and self.autosave.has_canvas_draft():
            doc = MRDocument.load_file(self.autosave.canvas_draft_path)
            doc.file_path = None
            self._bind_document(doc)
            self.top_bar._switch_mode_ui("draw")
            self.show_toast(STRINGS[self.lang]["toast_draft_recovered"])
        elif kind == "video" and self.autosave.has_video_draft():
            if self.video_studio.load_mrv_project(self.autosave.video_draft_path):
                self.top_bar._switch_mode_ui("video")
                self.show_toast(STRINGS[self.lang]["toast_draft_recovered"])


# ---------------- Automated End-to-End Self-Test & Visual Verifier ----------------

def _run_automated_verify(win, splash, verify_dir):
    report_path = os.path.join(verify_dir, "mr_standalone_verify.json")
    try:
        os.makedirs(verify_dir, exist_ok=True)

        # 1. Capture live screenshot of the frameless MR startup splash window
        QtWidgets.QApplication.processEvents()
        splash_png = os.path.join(verify_dir, "mr_standalone_splash.png")
        splash.grab().save(splash_png)
        splash.close()

        win.show()
        win.resize(1440, 900)
        win.canvas.fit_to_view()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(60)

        doc = win.document
        be = win.canvas.brush_engine

        # 2. Exercise real drawing & rendering brushes across separate layers!
        # Layer 1 (Base_Color): draw panel sky + character sphere base via Smart Flood Fill + brush
        ink_lyr = doc.layers[4]
        glow_lyr = doc.layers[3]
        shadow_lyr = doc.layers[2]
        base_lyr = doc.layers[1]

        # Draw crisp manga panel frames & character circle with G-Pen on Lineart layer
        p_ink = QtGui.QPainter(ink_lyr.image)
        p_ink.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p_ink.setPen(QtGui.QPen(QtGui.QColor("#141518"), 8))
        p_ink.drawRect(130, 120, 1240, 740)
        p_ink.drawRect(130, 920, 960, 1040)
        p_ink.drawRect(1130, 920, 240, 1040)
        p_ink.drawEllipse(QtCore.QPointF(610, 1440), 250, 250)
        p_ink.setBrush(QtGui.QColor("#FFFFFF"))
        p_ink.setPen(QtGui.QPen(QtGui.QColor("#141518"), 5))
        p_ink.drawEllipse(980, 175, 310, 410)
        p_ink.end()
        doc.recomposite_all()

        # Exercise Smart Anti-Halo Flood Fill inside character circle on Base_Color layer!
        from .engine import smart_flood_fill
        smart_flood_fill(doc.composite_image, base_lyr.image, 610, 1440, QtGui.QColor("#F0CBB8"))
        # Paint gradient sky inside top panel
        p_base = QtGui.QPainter(base_lyr.image)
        sky = QtGui.QLinearGradient(130, 120, 130, 860)
        sky.setColorAt(0.0, QtGui.QColor("#3E629E"))
        sky.setColorAt(1.0, QtGui.QColor("#BDD3F2"))
        p_base.fillRect(134, 124, 1232, 732, QtGui.QBrush(sky))
        p_base.end()

        # Exercise Clip Alpha + Airbrush & Cel-Shade rendering on Shadow_Multiply layer!
        shadow_lyr.clip_alpha = True
        be.stamp_segment(
            "airbrush", shadow_lyr.image,
            QtCore.QPointF(680, 1520), QtCore.QPointF(760, 1600),
            0.9, 1.0, 280.0, 0.95, QtGui.QColor("#7E648E"),
        )
        # Exercise Glow Highlight Airbrush on Glow_Highlight (Add) layer!
        be.stamp_segment(
            "airbrush", glow_lyr.image,
            QtCore.QPointF(490, 1300), QtCore.QPointF(510, 1320),
            1.0, 1.0, 210.0, 0.95, QtGui.QColor("#FFE6B8"),
        )

        # Exercise G-Pen tapered curved lineart strokes inside speech bubble / panel!
        for seg in range(12):
            x0 = 260 + seg * 45
            y0 = 490 + int(35 * __import__("math").sin(seg * 0.45))
            x1 = 260 + (seg + 1) * 45
            y1 = 490 + int(35 * __import__("math").sin((seg + 1) * 0.45))
            pr0 = min(1.0, 0.2 + seg * 0.08)
            pr1 = min(1.0, 0.2 + (seg + 1) * 0.08)
            be.stamp_segment(
                "gpen", ink_lyr.image,
                QtCore.QPointF(x0, y0), QtCore.QPointF(x1, y1),
                pr0, pr1, 14.0, 1.0, QtGui.QColor("#141518"),
            )

        # Exercise + Add Layer separately, draw red emblem, test Solo mode, test Combine Visible, test .mrp Save/Load!
        extra = doc.add_layer("normal", name="Separate_Emblem")
        be.stamp_segment(
            "cel", extra.image,
            QtCore.QPointF(1250, 1260), QtCore.QPointF(1250, 1260),
            1.0, 1.0, 115.0, 1.0, QtGui.QColor("#E24B64"),
        )
        doc.recomposite_all()

        win.toggle_solo_mode(True)
        solo_vis = sum(1 for lyr in doc.layers if lyr.visible)
        win.toggle_solo_mode(False)
        all_vis = sum(1 for lyr in doc.layers if lyr.visible)

        combined = doc.combine_visible_to_new_layer("Combined_Test")
        combined_ok = combined is not None and len(doc.layers) == 7
        doc.undo()  # Test Undo restores cleanly back to 6 layers!
        undo_ok = len(doc.layers) == 6

        mrp_test = os.path.join(verify_dir, "test_project.mrp")
        doc.save_project(mrp_test)
        reloaded = MRDocument.load_file(mrp_test)
        mrp_ok = len(reloaded.layers) == 6

        win._refresh_layers_ui()
        win.toast_lbl.hide()

        # Capture Chinese UI
        win.apply_language("zh")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(60)
        zh_png = os.path.join(verify_dir, "mr_standalone_zh.png")
        win.grab().save(zh_png)

        # Capture English Drawing UI
        win.apply_language("en")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(60)
        en_png = os.path.join(verify_dir, "mr_standalone_en.png")
        win.grab().save(en_png)

        # 2.5 Verify Pro Photo Retouching Studio starts completely empty (zero preloaded test photo!),
        # then test importing from Drawing canvas, Spot Heal, Liquify, Curves, 8-Band HSL, Crop, and Split Compare
        win.apply_language("zh")
        win.top_bar._switch_mode_ui("retouch")
        rs = win.retouch_studio
        started_clean_empty = not rs.session.has_image()
        win.send_canvas_to_retouch()
        rs.canvas.fit_to_view()
        native_dsp_ok = NATIVE_DSP.lib is not None and started_clean_empty

        # Paint a sharp crimson blemish spot at (610, 495) on the demo portrait cheek, then heal it with Spot Heal!
        p_blem = QtGui.QPainter(rs.session.base_image)
        p_blem.setPen(QtCore.Qt.NoPen)
        p_blem.setBrush(QtGui.QColor(215, 22, 35))
        p_blem.drawEllipse(QtCore.QPointF(610, 495), 7, 7)
        p_blem.end()
        before_blem_r = QtGui.QColor(rs.session.base_image.pixel(610, 495)).red()
        before_blem_g = QtGui.QColor(rs.session.base_image.pixel(610, 495)).green()

        rs.session.begin_brush_stroke("heal")
        rs.session.apply_brush_segment("heal", QtCore.QPointF(610, 495), QtCore.QPointF(610, 495), radius=24.0, strength=0.95)
        rs.session.finish_brush_stroke("heal")
        after_heal_c = QtGui.QColor(rs.session.base_image.pixel(610, 495))
        spot_heal_ok = (before_blem_r - before_blem_g > 150) and (after_heal_c.green() > before_blem_g + 80)

        # Exercise Liquify Push (slim right jawline contour) & Liquify Bloat (enlarge right eye on AFTER side) & Dodge highlight
        rs.session.begin_brush_stroke("liq_push")
        rs.session.apply_brush_segment("liq_push", QtCore.QPointF(805, 535), QtCore.QPointF(782, 526), radius=58.0, strength=0.85)
        rs.session.finish_brush_stroke("liq_push")

        rs.session.begin_brush_stroke("liq_bloat")
        rs.session.apply_brush_segment("liq_bloat", QtCore.QPointF(704, 439), QtCore.QPointF(704, 439), radius=46.0, strength=0.72)
        rs.session.finish_brush_stroke("liq_bloat")

        rs.session.begin_brush_stroke("dodge")
        rs.session.apply_brush_segment("dodge", QtCore.QPointF(680, 405), QtCore.QPointF(715, 455), radius=36.0, strength=0.75)
        rs.session.finish_brush_stroke("dodge")

        # Apply Teal & Orange / Porcelain + Custom S-Curve + 8-Band HSL + Bilateral Skin Smooth + Vignette
        rs.apply_retouch_preset("teal_orange")
        rs.session.params.skin_smooth = 48
        rs.session.params.exposure = 0.16
        rs.session.params.vibrance = 26
        rs.session.params.hsl["orange"] = [-3, 18, 24]
        rs.session.params.curves["rgb"] = [(0.0, 0.02), (0.24, 0.19), (0.76, 0.84), (1.0, 0.99)]
        rs._sync_inspector_from_params()
        rs.session.develop(fast_preview=False)
        hist_ok = sum(rs.session.histogram.get("lum", [])) > 1000

        # Test Crop + Undo/Redo non-destructive restoration
        orig_w = rs.session.base_image.width()
        rs.session.crop_image(QtCore.QRect(120, 80, 960, 680))
        crop_applied = rs.session.base_image.width() == 960
        rs.undo_retouch()
        crop_undone = rs.session.base_image.width() == orig_w
        retouch_crop_undo_ok = bool(crop_applied and crop_undone)

        # Turn ON Split Before/After Wipe at 50% center for compelling visual screenshot!
        rs.canvas.fit_to_view()
        rs.btn_split_cmp.setChecked(True)
        rs.canvas.split_ratio = 0.50
        rs.tabs.setCurrentIndex(0)
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(65)
        ret_zh_png = os.path.join(verify_dir, "mr_retouch_studio_zh.png")
        win.grab().save(ret_zh_png)

        # Capture Curves Tab screenshot (Chinese)
        rs.tabs.setCurrentIndex(1)
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        ret_curves_png = os.path.join(verify_dir, "mr_retouch_curves_zh.png")
        win.grab().save(ret_curves_png)

        # Capture 8-Band HSL Tab screenshot (English)
        win.apply_language("en")
        rs.tabs.setCurrentIndex(3)
        win.toast_lbl.hide()
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        ret_en_png = os.path.join(verify_dir, "mr_retouch_studio_en.png")
        win.grab().save(ret_en_png)

        # Verify exporting retouched PNG & sending retouched image back to Drawing layers (then undo to keep doc clean)
        ret_export_png = os.path.join(verify_dir, "mr_retouched_out.png")
        ret_full = rs.session.develop_full_for_export()
        ret_export_ok = ret_full.save(ret_export_png, "PNG") and os.path.getsize(ret_export_png) > 1000
        pre_bridge_layers = len(doc.layers)
        rs.send_back_to_drawing()
        bridge_draw_ok = len(doc.layers) == pre_bridge_layers + 1
        doc.undo()

        # 3. Verify Pro Multi-Track NLE Video Studio:
        #    - Layer-by-Layer Breakdown V1 clips with xfade transitions & Ken Burns motion
        #    - Lumetri/DaVinci color grading + style filter presets + CAS sharpen
        #    - V2 Picture-in-Picture separate drawing layer cutout overlay
        #    - A1/BGM real FFmpeg showwavespic audio waveform + afftdn denoise + R128 loudnorm
        #    - Styled stroked subtitles + .srt import/export + .mrv project save/load + Video Undo/Redo
        win.apply_language("zh")
        win.top_bar._switch_mode_ui("video")
        win.send_layer_breakdown_to_video()

        # Synthesize a real musical chord WAV file to verify FFmpeg showwavespic waveform & BGM mixing
        import math
        import struct
        import wave
        bgm_wav = os.path.join(verify_dir, "mr_test_bgm.wav")
        sr = 22050
        n_samp = int(sr * 6.0)
        buf = bytearray()
        for i in range(n_samp):
            t = i / sr
            env = (0.35 + 0.65 * abs(math.sin(t * 3.2))) * min(1.0, (6.0 - t) / 0.8)
            val = int(
                12000
                * env
                * (0.5 * math.sin(2 * math.pi * 440 * t) + 0.3 * math.sin(2 * math.pi * 554.37 * t) + 0.2 * math.sin(2 * math.pi * 659.25 * t))
            )
            buf.extend(struct.pack("<hh", val, val))
        with wave.open(bgm_wav, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(bytes(buf))

        vs = win.video_studio
        vs.set_bgm_file(bgm_wav)
        waveform_ok = not vs.timeline.canvas.bgm_waveform.isNull()

        if len(vs.clips) >= 3:
            transitions = ["none", "circleopen", "fadewhite", "slideleft", "fade"]
            for idx, c in enumerate(vs.clips):
                c.transition = transitions[idx % len(transitions)] if idx > 0 else "none"
                c.transition_dur = 0.35
            vs.clips[0].fade_in = True
            vs.clips[-1].fade_out = True

            # Apply Porcelain / Anime Vivid + Portrait Skin Smooth + 8-Band HSL + Golden Stroked Subtitle on Clip 2
            target_idx = min(2, len(vs.clips) - 1)
            c_hero = vs.clips[target_idx]
            c_hero.apply_style_preset_values("teal_orange")
            c_hero.skin_smooth = 46
            c_hero.exposure = 0.12
            c_hero.hsl["orange"] = [-3, 20, 24]
            c_hero.subtitle = "剪辑内直接手绘 + 原生人像磨皮调色联动"
            c_hero.sub_color = "#FFD84D"
            c_hero.sub_stroke = 4
            c_hero.sub_size = 34

            # Exercise IN-VIDEO DIRECT DRAWING (paint glowing crimson + golden G-Pen accent directly onto Clip 2 in Video Monitor!)
            vs.select_clip(target_idx)
            paint_img = c_hero.ensure_paint_layer()
            pw, ph = paint_img.width(), paint_img.height()
            for seg in range(10):
                p0 = QtCore.QPointF(pw * (0.18 + seg * 0.06), ph * (0.20 + 0.03 * math.sin(seg * 0.6)))
                p1 = QtCore.QPointF(pw * (0.18 + (seg + 1) * 0.06), ph * (0.20 + 0.03 * math.sin((seg + 1) * 0.6)))
                vs.monitor.brush_engine.stamp_segment(
                    "gpen", paint_img, p0, p1, 0.4 + seg * 0.06, 0.45 + seg * 0.06,
                    18.0, 1.0, QtGui.QColor("#FF4D5E"),
                )
            c_hero.has_paint = True
            c_hero.flush_paint_overlay_png(vs.engine.work_dir())
            in_video_draw_ok = c_hero.has_paint_overlay()

            # Exercise IN-VIDEO DIRECT RETOUCH BRUSH (Liquify Push directly on Clip 2 inside Video Studio!)
            vs._on_in_video_retouch_step(
                "liq_push", QtCore.QPointF(0.55, 0.68), QtCore.QPointF(0.51, 0.66), 0.08, 0.80, True
            )
            vs._on_in_video_retouch_finished()
            in_video_retouch_ok = os.path.exists(c_hero.source_path)

            # Exercise 3-MODULE CLOSED-LOOP DYNAMIC LINK:
            # (a) Video -> Draw -> Sync Back to Video Clip (verifying stashed 6-layer main drawing doc is preserved!)
            vs.select_clip(1)
            vs.link_active_clip_to_drawing()
            link_draw_banner_ok = win.link_banner.isVisible() and win.workspace_stack.currentIndex() == 0
            be.stamp_segment(
                "gpen", win.document.layers[1].image,
                QtCore.QPointF(220, 220), QtCore.QPointF(520, 260),
                0.8, 0.9, 16.0, 1.0, QtGui.QColor("#3CE8FF"),
            )
            win.commit_dynamic_link_sync()
            link_draw_roundtrip_ok = (
                link_draw_banner_ok
                and win.workspace_stack.currentIndex() == 2
                and len(win.document.layers) == 6
            )

            # (b) Video -> Retouch -> Adjust Spline Curve -> Sync Back to Video Clip!
            vs.select_clip(target_idx)
            vs.link_active_clip_to_retouch()
            link_ret_banner_ok = win.link_banner.isVisible() and win.workspace_stack.currentIndex() == 1
            rs.session.params.curves["rgb"] = [(0.0, 0.03), (0.25, 0.20), (0.75, 0.84), (1.0, 0.99)]
            win.commit_dynamic_link_sync()
            link_ret_roundtrip_ok = (
                link_ret_banner_ok
                and win.workspace_stack.currentIndex() == 2
                and vs.clips[target_idx].has_custom_curves()
            )
        else:
            in_video_draw_ok = False
            in_video_retouch_ok = False
            link_draw_roundtrip_ok = False
            link_ret_roundtrip_ok = False

        # Send Separate_Emblem layer directly onto V2 PiP Overlay Track!
        doc.set_active_index(len(doc.layers) - 1)
        vs.seek_global_time(0.6)
        win.send_active_layer_to_video_pip()
        if vs.pip_overlays:
            vs.pip_overlays[0].duration = 4.2
            vs.pip_overlays[0].scale_pct = 20

        # Test Video Undo / Redo on Razor Split
        pre_split_n = len(vs.clips)
        vs.select_clip(0)
        vs.split_at_playhead()
        split_ok = len(vs.clips) == pre_split_n + 1
        vs.undo_video()
        vid_undo_ok = len(vs.clips) == pre_split_n
        vs.redo_video()
        vid_redo_ok = len(vs.clips) == pre_split_n + 1
        vs.undo_video()

        # Test .srt export & import roundtrip
        srt_path = os.path.join(verify_dir, "mr_test_subs.srt")
        srt_exp_ok = vs.export_srt_file(srt_path)
        srt_matched = vs.import_srt_file(srt_path)

        # Test .mrv project save & reload roundtrip
        vs.chk_denoise.setChecked(True)
        vs.chk_loudnorm.setChecked(True)
        mrv_path = os.path.join(verify_dir, "mr_test_project.mrv")
        mrv_save_ok = vs.save_mrv_project(mrv_path)
        mrv_load_ok = vs.load_mrv_project(mrv_path) and len(vs.clips) == pre_split_n and len(vs.pip_overlays) == 1

        # Position playhead inside graded hero clip with V2 PiP active + Safe Grid ON for clean screenshots
        hero_i = min(2, len(vs.clips) - 1)
        vs.select_clip(hero_i)
        vs.seek_global_time(vs._clip_start_time(hero_i) + 0.45)
        vs.btn_safe_grid.setChecked(True)
        win.toast_lbl.hide()

        # Screenshot 1: Chinese In-Video DRAWING Mode + Retouch/Color/HSL Inspector visible!
        vs.set_monitor_canvas_mode("draw")
        vs.tabs.setCurrentIndex(1)
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(65)
        vid_zh_png = os.path.join(verify_dir, "mr_video_studio_zh.png")
        win.grab().save(vid_zh_png)

        # Screenshot 2: Chinese In-Video RETOUCH Mode + Split Before/After Wipe on Video Monitor!
        vs.set_monitor_canvas_mode("retouch")
        vs.btn_vmon_split.setChecked(True)
        vs.monitor.split_ratio = 0.48
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        vid_edit_zh_png = os.path.join(verify_dir, "mr_video_studio_edit_zh.png")
        win.grab().save(vid_edit_zh_png)
        vs.btn_vmon_split.setChecked(False)
        vs.set_monitor_canvas_mode("preview")

        # Screenshot 3: English Pro NLE UI
        win.apply_language("en")
        vs.tabs.setCurrentIndex(1)
        win.toast_lbl.hide()
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        vid_en_png = os.path.join(verify_dir, "mr_video_studio_en.png")
        win.grab().save(vid_en_png)
        win.apply_language("zh")

        # Export full multi-track Pro MP4 (xfade + motion + grading + CAS + V2 PiP + BGM + afftdn + loudnorm)
        out_mp4 = os.path.join(verify_dir, "mr_pro_multitrack_test.mp4")
        out_gif = os.path.join(verify_dir, "mr_breakdown_test.gif")
        for fp in (out_mp4, out_gif):
            if os.path.exists(fp):
                os.remove(fp)

        mp4_ok = vs.engine.export_timeline(
            vs.clips,
            out_mp4,
            pip_overlays=vs.pip_overlays,
            target_w=640,
            target_h=360,
            fps=24,
            bgm_path=bgm_wav,
            bgm_volume=0.75,
            audio_denoise=True,
            audio_loudnorm=True,
        )
        gif_ok = vs.engine.export_timeline(
            vs.clips[:2], out_gif, target_w=480, target_h=270, fps=12
        )
        probed_clip = vs.engine.probe_media(out_mp4)
        probed_clip.trim_in = 0.4
        probed_clip.trim_out = max(1.4, probed_clip.source_duration - 0.4)
        out_trim = os.path.join(verify_dir, "mr_lossless_trim.mp4")
        lossless_ok = vs.engine.lossless_trim_export(probed_clip, out_trim)

        mp4_size_ok = bool(mp4_ok and os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 1000 and probed_clip.has_audio)
        gif_size_ok = bool(gif_ok and os.path.exists(out_gif) and os.path.getsize(out_gif) > 500)
        trim_size_ok = bool(lossless_ok and os.path.exists(out_trim) and os.path.getsize(out_trim) > 500)

        # ================= 4-Suite Pro Upgrade Verification =================
        import shutil as _sh
        from .async_workers import GLOBAL_FRAME_CACHE
        from .manga_tools import render_manga_fx_layer, render_manga_speech_bubble
        extra_tmp = []

        # ---- Suite A: Manga Finishing (halftone brush, lineart extract, speech bubble, focus lines, ref pin) ----
        win.apply_language("zh")
        win.top_bar._switch_mode_ui("draw")
        win.canvas.fit_to_view()
        tone_lyr = doc.add_layer("normal", name="网点_Tone")
        be.stamp_segment(
            "tone", tone_lyr.image,
            QtCore.QPointF(260, 1480), QtCore.QPointF(980, 1720),
            1.0, 1.0, 190.0, 0.45, QtGui.QColor("#141518"),
        )
        c_on = c_off = 0
        for yy in range(1560, 1640, 2):
            for xx in range(580, 660, 2):
                a_px = QtGui.qAlpha(tone_lyr.image.pixel(xx, yy))
                if a_px > 128:
                    c_on += 1
                elif a_px < 20:
                    c_off += 1
        tone_ok = c_on > 20 and c_off > 20

        scan_lyr = doc.add_layer("normal", name="Scan_Lineart")
        p_sc = QtGui.QPainter(scan_lyr.image)
        p_sc.fillRect(0, 0, doc.width, doc.height, QtGui.QColor("#FFFFFF"))
        p_sc.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p_sc.setPen(QtGui.QPen(QtGui.QColor("#101010"), 10))
        p_sc.drawEllipse(QtCore.QPointF(750, 600), 300, 200)
        p_sc.end()
        doc.set_active_index(doc.layers.index(scan_lyr))
        extract_ok = doc.extract_active_lineart_to_alpha(QtGui.QColor("#141518"))
        ext_img = doc.active_layer().image
        lineart_ok = bool(
            extract_ok
            and QtGui.qAlpha(ext_img.pixel(30, 30)) < 10
            and QtGui.qAlpha(ext_img.pixel(1050, 600)) > 200
        )
        doc.active_layer().visible = False  # keep screenshot clean

        bubble_img = render_manga_speech_bubble(
            doc.width, doc.height, QtCore.QPointF(1150, 430),
            bubble_w=300, bubble_h=430, style="oval", tail_dir="bl",
            text="决战\n开始！", vertical_text=True, font_size=44,
        )
        bub_lyr = doc.add_layer("ink", name="台词气泡_Bubble")
        bub_lyr.image = bubble_img
        bubble_ok = (
            QtGui.qAlpha(bubble_img.pixel(1150, 260)) > 240
            and QtGui.qAlpha(bubble_img.pixel(20, 20)) == 0
        )

        fx_img = render_manga_fx_layer(doc.width, doc.height, fx_type="focus", density=150, inner_clear_pct=40)
        edge_cnt = sum(1 for xx in range(0, doc.width, 6) if QtGui.qAlpha(fx_img.pixel(xx, 12)) > 128)
        focus_ok = QtGui.qAlpha(fx_img.pixel(doc.width // 2, int(doc.height * 0.48))) < 10 and edge_cnt > 10
        fx_lyr = doc.add_layer("ink", name="MangaFX_focus")
        fx_lyr.image = fx_img
        fx_lyr.opacity = 0.55
        doc.recomposite_all()
        win._refresh_layers_ui()

        pin = win.ref_pinboard
        pin_started_empty = pin.view._img.isNull()
        ref_q = QtGui.QImage(120, 90, QtGui.QImage.Format_ARGB32)
        ref_q.fill(QtGui.QColor("#3CA0FF"))
        pin.view.set_image(ref_q)
        pin.view.colorPicked.emit(QtGui.QColor.fromRgba(ref_q.pixel(60, 45)))
        ref_pin_ok = pin_started_empty and win.canvas.fg_color.name().upper() == "#3CA0FF"
        pin.view.set_image(QtGui.QImage())
        win.reset_ink_colors()

        win.select_tool("tone")
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(60)
        manga_zh_png = os.path.join(verify_dir, "mr_manga_suite_zh.png")
        win.grab().save(manga_zh_png)
        win.apply_language("en")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        manga_en_png = os.path.join(verify_dir, "mr_manga_suite_en.png")
        win.grab().save(manga_en_png)
        win.apply_language("zh")
        win.select_tool("gpen")

        # Crash-safe auto-save draft + recent menu
        doc.modified = True
        autosave_ok = win.autosave.save_canvas_draft(doc) and win.autosave.has_canvas_draft()
        win._populate_recent_menu()
        recent_menu_ok = len(win.top_bar.recent_menu.actions()) >= 1
        extra_tmp.append(win.autosave.canvas_draft_path)
        extra_tmp.append(win.autosave.video_draft_path)

        # ---- Suite B: Smart Cutout + Sticker Border, Radial Local Mask, Async Batch Export ----
        win.top_bar._switch_mode_ui("retouch")
        rs = win.retouch_studio
        subj = QtGui.QImage(900, 700, QtGui.QImage.Format_ARGB32)
        subj.fill(QtGui.QColor("#A8CFF2"))
        p_s = QtGui.QPainter(subj)
        p_s.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p_s.setPen(QtCore.Qt.NoPen)
        p_s.setBrush(QtGui.QColor("#E8875A"))
        p_s.drawEllipse(QtCore.QPointF(450, 360), 220, 260)
        p_s.setBrush(QtGui.QColor("#FFFFFF"))
        p_s.drawEllipse(QtCore.QPointF(450, 330), 60, 40)
        p_s.end()
        rs.load_external_image(subj, "Cutout_Test")
        rs.sld_cut_tol.setValue(40)
        rs.sld_cut_stroke.setValue(8)
        rs.cmb_cut_bg.setCurrentIndex(0)
        rs.apply_smart_cutout_clicked()
        cb_img = rs.session.base_image
        st_c = QtGui.QColor.fromRgba(cb_img.pixel(675, 360))
        cutout_ok = bool(
            QtGui.qAlpha(cb_img.pixel(10, 10)) == 0
            and QtGui.qAlpha(cb_img.pixel(450, 420)) > 250
            and QtGui.qAlpha(cb_img.pixel(450, 330)) > 250
            and st_c.alpha() > 200 and st_c.red() > 235 and st_c.green() > 235
        )

        rs.tabs.setCurrentIndex(rs.MASK_TAB_INDEX)
        rs._set_local_mask_type(2)
        rs._mask_sliders["mask_exp"][1].setValue(80)
        rs._mask_sliders["mask_sat"][1].setValue(30)
        rs.session.develop(fast_preview=False)
        before_l = QtGui.QColor.fromRgba(rs.session.base_image.pixel(450, 450)).lightness()
        after_l = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(450, 450)).lightness()
        local_mask_ok = after_l > before_l + 10
        rs.canvas.fit_to_view()
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(60)
        ret_cut_zh_png = os.path.join(verify_dir, "mr_retouch_cutmask_zh.png")
        win.grab().save(ret_cut_zh_png)
        win.apply_language("en")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        ret_cut_en_png = os.path.join(verify_dir, "mr_retouch_cutmask_en.png")
        win.grab().save(ret_cut_en_png)
        win.apply_language("zh")

        # ---- Suite B2: 3-Way Color Grading Wheels (1) + Smart Luminosity/Color Masks (3) + PS Selective Color / .cube LUT / User Presets (4) ----
        from .retouch_engine import (
            delete_user_retouch_preset,
            export_params_as_cube_lut,
            save_user_retouch_preset,
        )

        # Build a rich gradient + sky + warm portrait circle test canvas (never saved/left behind!)
        scene = QtGui.QImage(960, 720, QtGui.QImage.Format_ARGB32)
        p_sc2 = QtGui.QPainter(scene)
        p_sc2.setRenderHint(QtGui.QPainter.Antialiasing, True)
        bg_grad = QtGui.QLinearGradient(0, 0, 960, 720)
        bg_grad.setColorAt(0.0, QtGui.QColor(46, 134, 224))   # Crisp blue sky top-left
        bg_grad.setColorAt(0.55, QtGui.QColor(115, 118, 124)) # Neutral midtone gray
        bg_grad.setColorAt(1.0, QtGui.QColor(28, 30, 34))     # Deep dark shadow bottom-right
        p_sc2.fillRect(0, 0, 960, 720, QtGui.QBrush(bg_grad))
        # Bright highlight cloud bar at top-right + warm yellowish portrait sphere in center
        p_sc2.setPen(QtCore.Qt.NoPen)
        p_sc2.setBrush(QtGui.QColor(232, 234, 238))
        p_sc2.drawRoundedRect(620, 44, 280, 120, 40, 40)
        p_sc2.setBrush(QtGui.QColor(236, 198, 122))
        p_sc2.drawEllipse(QtCore.QPointF(480, 390), 175, 195)
        p_sc2.end()

        rs.btn_split_cmp.setChecked(True)
        rs.canvas.split_ratio = 0.46
        rs.load_external_image(scene, "Pro_Grade_Verify")

        # (1) Test 3-Way Color Grading Wheels: Cool Teal Shadows + Warm Amber Highlights
        rs.session.params.reset()
        rs._on_grading_wheel_changed("shadows", 198.0, 0.78, True)
        rs._on_grading_wheel_changed("highlights", 32.0, 0.76, True)
        rs._on_wheel_lum_changed("shadows", -6)
        rs._on_wheel_lum_changed("highlights", 6)
        rs.session.develop(fast_preview=False)
        sh_px = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(900, 680))
        hi_px = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(760, 100))
        wheels_3way_ok = bool((sh_px.blue() > sh_px.red() + 14) and (hi_px.red() > hi_px.blue() + 14))

        # (4a) Test Photoshop 9-Band Selective Color CMYK: remove yellow cast (-80% Yellow on Yellows band)
        before_yel_b = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(480, 390)).blue()
        rs._select_selective_band("yellows")
        rs._sel_cmyk_sliders[2][1].setValue(-80)   # Yellow -80% -> boosts Blue (de-yellows warm skin!)
        rs._sel_cmyk_sliders[0][1].setValue(-18)   # Cyan -18%
        rs.session.develop(fast_preview=False)
        after_yel_b = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(480, 390)).blue()
        selective_color_ok = bool(after_yel_b > before_yel_b + 18)

        # Capture Tab 2 (分级 / Grade: 3-Way Color Wheels + PS Selective Color CMYK) in ZH & EN!
        rs.tabs.setCurrentIndex(2)
        rs._sync_inspector_from_params()
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(60)
        ret_grade_zh_png = os.path.join(verify_dir, "mr_retouch_grading_zh.png")
        win.grab().save(ret_grade_zh_png)
        win.apply_language("en")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        ret_grade_en_png = os.path.join(verify_dir, "mr_retouch_grading_en.png")
        win.grab().save(ret_grade_en_png)
        win.apply_language("zh")

        # (4b) Test exporting current grade to standard 17^3 .cube 3D LUT, resetting params, and loading the .cube 3D LUT!
        cube_test_p = os.path.join(verify_dir, "mr_test_cinema_grade.cube")
        extra_tmp.append(cube_test_p)
        cube_exp_ok = export_params_as_cube_lut(rs.session.params, cube_test_p, lut_size=17, title="MR_Verify_LUT")
        ref_graded_px = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(480, 390))
        rs.session.params.reset()
        rs.session.develop(fast_preview=False)
        ungraded_px = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(480, 390))
        cube_load_ok = rs.load_cube_lut_path(cube_test_p)
        lut_applied_px = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(480, 390))
        cube_lut_ok = bool(
            cube_exp_ok
            and cube_load_ok
            and abs(lut_applied_px.blue() - ref_graded_px.blue()) <= 10
            and abs(lut_applied_px.blue() - ungraded_px.blue()) >= 15
        )

        # (4c) Test Custom User Preset Save -> Apply -> Clean Delete (leaving zero test preset behind)
        rs.apply_retouch_preset("teal_orange")
        saved_entry = save_user_retouch_preset("__MR_Verify_Temp__", rs.session.params)
        rs._refresh_user_presets_combo()
        rs.session.params.reset()
        u_idx = rs.cmb_user_preset.findData(saved_entry["id"])
        if u_idx >= 0:
            rs.cmb_user_preset.setCurrentIndex(u_idx)
            rs._on_user_preset_selected(u_idx)
        user_preset_applied = rs.session.params.has_any_color_wheels() and rs.session.params.contrast == 20
        user_preset_deleted = delete_user_retouch_preset(saved_entry["id"])
        rs._refresh_user_presets_combo()
        user_preset_ok = bool(user_preset_applied and user_preset_deleted)

        # (3a) Test Luminosity Range Mask (mask_type == 3: Highlights 65..100 darkened by -1.2 EV while dark shadows stay unchanged)
        rs.session.params.reset()
        rs.tabs.setCurrentIndex(rs.MASK_TAB_INDEX)
        rs._set_local_mask_type(3)
        rs._apply_luma_mask_preset(68, 100)
        base_hi_l = QtGui.QColor.fromRgba(rs.session.base_image.pixel(760, 100)).lightness()
        base_sh_l = QtGui.QColor.fromRgba(rs.session.base_image.pixel(900, 680)).lightness()
        rs._mask_sliders["mask_exp"][1].setValue(-120)
        rs.session.develop(fast_preview=False)
        lum_hi_l = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(760, 100)).lightness()
        lum_sh_l = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(900, 680)).lightness()
        luma_mask_ok = bool((base_hi_l - lum_hi_l > 35) and abs(base_sh_l - lum_sh_l) <= 3)

        # (3b) Test Smart Eyedropper Color Range Mask (mask_type == 4): sample sky blue (80, 80), shift sky Hue +95°, keep skin untouched!
        rs.session.params.reset()
        sky_rgb = rs.canvas._sample_base_rgb_at(QtCore.QPointF(80, 80))
        rs._on_canvas_mask_color_sampled(*sky_rgb)
        rs._mask_sliders["mask_color_tol"][1].setValue(36)
        rs._mask_sliders["mask_hue"][1].setValue(95)
        rs._mask_sliders["mask_sat"][1].setValue(35)
        rs.session.develop(fast_preview=False)
        sky_before = QtGui.QColor.fromRgba(rs.session.base_image.pixel(80, 80))
        sky_after = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(80, 80))
        skin_before = QtGui.QColor.fromRgba(rs.session.base_image.pixel(480, 390))
        skin_after = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(480, 390))
        color_range_mask_ok = bool(
            abs(sky_after.red() - sky_before.red()) > 45
            and abs(skin_after.red() - skin_before.red()) <= 3
            and abs(skin_after.blue() - skin_before.blue()) <= 3
        )

        # (3c) Test Ruby-Red Mask Selection Preview ON screen vs Clean Export OFF screen!
        rs.chk_mask_show.setChecked(True)
        prev_sky_r = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(80, 80)).red()
        clean_export_img = rs.session.develop_full_for_export()
        exp_sky_r = QtGui.QColor.fromRgba(clean_export_img.pixel(80, 80)).red()
        red_mask_preview_ok = bool(prev_sky_r > 185 and prev_sky_r != exp_sky_r)

        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(60)
        ret_smartmask_zh_png = os.path.join(verify_dir, "mr_retouch_smartmask_zh.png")
        win.grab().save(ret_smartmask_zh_png)
        rs.chk_mask_show.setChecked(False)
        rs.btn_split_cmp.setChecked(False)

        # ---- Suite B3: 4 Real-World Darkroom Upgrades ----
        # (1) Hand-Painted Brush Mask (mask_type=5) + Local Clarity / Sharpen / Bokeh Blur
        # (2) 1:1 (100%) Pixel-Zoom Toggle + Highlight/Shadow Clipping Warning (Preview-Only)
        # (3) 3 Live A/B/C Look Snapshots + One-Click Histogram Auto Light/WB Balance
        # (4) Native C 2x Edge-Directed Lanczos-3 HD Upscale Export
        tex_img = QtGui.QImage(640, 480, QtGui.QImage.Format_ARGB32)
        tex_img.fill(QtGui.QColor(110, 118, 126))
        p_tx = QtGui.QPainter(tex_img)
        # Fine alternating vertical stripes across both halves for sharpen/bokeh verification
        for sx in range(0, 640, 4):
            p_tx.fillRect(sx, 80, 2, 320, QtGui.QColor(156, 162, 168))
        # Pure highlight clipping patch top-left & dead-black patch bottom-left
        p_tx.fillRect(20, 20, 44, 44, QtGui.QColor(255, 255, 255))
        p_tx.fillRect(20, 416, 44, 44, QtGui.QColor(0, 0, 0))
        p_tx.end()

        rs.load_external_image(tex_img, "Darkroom_V5_Verify")
        rs.tabs.setCurrentIndex(rs.MASK_TAB_INDEX)
        rs._set_local_mask_type(5)
        rs.chk_mask_show.setChecked(False)
        rs.session.paint_brush_mask_segment(
            QtCore.QPointF(480, 140), QtCore.QPointF(480, 340), radius=120.0, erase=False, feather=0.45
        )
        rs._mask_sliders["mask_exp"][1].setValue(55)
        rs._mask_sliders["mask_clarity"][1].setValue(50)
        rs._mask_sliders["mask_sharpen"][1].setValue(85)
        rs.session.develop(fast_preview=False)
        b_left = QtGui.QColor.fromRgba(rs.session.base_image.pixel(160, 240))
        d_left = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(160, 240))
        b_right = QtGui.QColor.fromRgba(rs.session.base_image.pixel(480, 240))
        d_right = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(480, 240))
        brush_mask_sharpen_ok = bool(
            abs(d_left.red() - b_left.red()) <= 1
            and (d_right.red() - b_right.red()) > 22
        )

        # Invert brush mask + Local Bokeh Blur on unmasked left half
        rs._mask_sliders["mask_exp"][1].setValue(0)
        rs._mask_sliders["mask_clarity"][1].setValue(0)
        rs._mask_sliders["mask_sharpen"][1].setValue(0)
        rs.chk_mask_inv.setChecked(True)
        rs._mask_sliders["mask_blur"][1].setValue(90)
        rs.session.develop(fast_preview=False)
        left_stripe_diff_before = abs(
            QtGui.QColor.fromRgba(rs.session.base_image.pixel(160, 240)).red()
            - QtGui.QColor.fromRgba(rs.session.base_image.pixel(162, 240)).red()
        )
        left_stripe_diff_after = abs(
            QtGui.QColor.fromRgba(rs.session.developed_image.pixel(160, 240)).red()
            - QtGui.QColor.fromRgba(rs.session.developed_image.pixel(162, 240)).red()
        )
        right_stripe_diff_after = abs(
            QtGui.QColor.fromRgba(rs.session.developed_image.pixel(480, 240)).red()
            - QtGui.QColor.fromRgba(rs.session.developed_image.pixel(482, 240)).red()
        )
        brush_mask_bokeh_ok = bool(
            left_stripe_diff_after < left_stripe_diff_before - 12
            and right_stripe_diff_after >= left_stripe_diff_before - 2
        )
        brush_mask_local_ok = bool(brush_mask_sharpen_ok and brush_mask_bokeh_ok)

        # (2) 1:1 (100%) Pixel-Zoom Toggle + Highlight/Shadow Clipping Warning (Preview-Only)
        rs.session.params.reset()
        rs.session.develop(fast_preview=False)
        rs.canvas.fit_to_view()
        rs.canvas.toggle_100_percent()
        zoom_100_ok = bool(abs(rs.canvas.zoom - 1.0) < 0.01 and rs.btn_zoom_100.isChecked())
        rs.canvas.toggle_100_percent()
        zoom_fit_back_ok = bool(not rs.btn_zoom_100.isChecked())

        rs.btn_clip_warn.setChecked(True)
        cw_hi = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(36, 36))
        cw_lo = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(36, 432))
        clean_no_clip = rs.session.develop_full_for_export(upscale_2x=False)
        ex_hi = QtGui.QColor.fromRgba(clean_no_clip.pixel(36, 36))
        ex_lo = QtGui.QColor.fromRgba(clean_no_clip.pixel(36, 432))
        clip_warn_ok = bool(
            cw_hi.red() == 255 and cw_hi.blue() < 150
            and cw_lo.blue() > 200 and cw_lo.red() < 60
            and ex_hi.red() == 255 and ex_hi.green() == 255 and ex_hi.blue() == 255
            and ex_lo.red() == 0 and ex_lo.green() == 0 and ex_lo.blue() == 0
        )
        rs.btn_clip_warn.setChecked(False)
        zoom_and_clip_ok = bool(zoom_100_ok and zoom_fit_back_ok and clip_warn_ok)

        # (4) Native C 2x Edge-Directed Lanczos-3 HD Upscale Export
        up2_img = rs.session.develop_full_for_export(upscale_2x=True)
        upscale_2x_ok = bool(
            up2_img.width() == 1280
            and up2_img.height() == 960
            and QtGui.QColor.fromRgba(up2_img.pixel(72, 72)).red() > 245
            and QtGui.QColor.fromRgba(up2_img.pixel(72, 864)).blue() < 10
        )

        # (3) Histogram Auto Light/WB Balance + 3 Live A/B/C Look Snapshots
        dark_img = QtGui.QImage(480, 360, QtGui.QImage.Format_ARGB32)
        dark_img.fill(QtGui.QColor(42, 48, 60))
        rs.load_external_image(dark_img, "Dark_AutoLight_Test")
        rs.auto_balance_light_clicked()
        auto_lifted_px = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(240, 180))
        auto_light_ok = bool(
            rs.session.params.exposure > 0.30
            and rs.session.params.shadows >= 12
            and auto_lifted_px.lightness() > 78
        )

        rs.session.params.temp = 26
        rs.session.params.contrast = 22
        rs._save_look_snapshot("A")
        rs.session.params.temp = -34
        rs.session.params.contrast = -12
        rs._save_look_snapshot("B")
        rs._on_snapshot_slot_clicked("A")
        snap_a_ok = bool(rs.session.params.temp == 26 and rs.session.params.contrast == 22)
        rs._on_snapshot_slot_clicked("B")
        snap_b_ok = bool(rs.session.params.temp == -34 and rs.session.params.contrast == -12)
        snaps_and_auto_ok = bool(auto_light_ok and snap_a_ok and snap_b_ok)

        # Capture Bilingual Screenshots of the Upgraded Darkroom UI (Auto Light, Snapshots A/B, Brush Mask, 1:1, Clipping, 2x Export)
        rs.load_external_image(scene, "Darkroom_V5_UI")
        rs.auto_balance_light_clicked()
        rs._save_look_snapshot("A")
        rs.apply_retouch_preset("fuji_chrome")
        rs._save_look_snapshot("B")
        rs.tabs.setCurrentIndex(rs.MASK_TAB_INDEX)
        rs._set_local_mask_type(5)
        rs.session.paint_brush_mask_segment(
            QtCore.QPointF(480, 390), QtCore.QPointF(480, 390), radius=155.0, erase=False, feather=0.55
        )
        rs._mask_sliders["mask_clarity"][1].setValue(38)
        rs._mask_sliders["mask_sharpen"][1].setValue(65)
        rs.chk_export_2x.setChecked(True)
        rs._sync_inspector_from_params()
        rs.session.develop(fast_preview=False)
        rs.canvas.fit_to_view()
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(60)
        ret_brushmask_zh_png = os.path.join(verify_dir, "mr_retouch_brushmask_zh.png")
        win.grab().save(ret_brushmask_zh_png)
        win.apply_language("en")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        ret_brushmask_en_png = os.path.join(verify_dir, "mr_retouch_brushmask_en.png")
        win.grab().save(ret_brushmask_en_png)
        win.apply_language("zh")
        rs.chk_export_2x.setChecked(False)
        rs._set_mask_brush_paint_mode(None)
        rs.chk_mask_show.setChecked(False)

        # ---- Suite B4: 4 New Retouch Pro Features (5: Multi-Mask Layers, 6: Straighten/Persp, 7: Magic Erase, 8: Framed Export) ----
        from .retouch_engine import export_qimage_with_options

        # (5) Multi-Mask Layers: Stack Mask 1 (Brush Mask right half +0.9 EV) + Mask 2 (Luma Highlights -1.2 EV)
        rs.load_external_image(scene, "MultiMask_V6_Verify")
        rs.tabs.setCurrentIndex(rs.MASK_TAB_INDEX)
        rs.add_local_mask_layer_clicked(5)
        rs.chk_mask_show.setChecked(False)
        rs.session.paint_brush_mask_segment(
            QtCore.QPointF(480, 390), QtCore.QPointF(480, 390), radius=140.0, erase=False, feather=0.45
        )
        rs._mask_sliders["mask_exp"][1].setValue(90)
        rs.add_local_mask_layer_clicked(3)
        rs._apply_luma_mask_preset(86, 100)
        rs._mask_sliders["mask_feather"][1].setValue(10)
        rs._mask_sliders["mask_exp"][1].setValue(-120)
        rs.session.develop(fast_preview=False)
        base_sph_l = QtGui.QColor.fromRgba(rs.session.base_image.pixel(480, 390)).lightness()
        base_cld_l = QtGui.QColor.fromRgba(rs.session.base_image.pixel(760, 100)).lightness()
        both_sph_l = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(480, 390)).lightness()
        both_cld_l = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(760, 100)).lightness()
        # Disable Layer 2 and confirm cloud recovers while Layer 1 sphere stays lifted!
        rs.toggle_active_mask_layer_enabled()
        off2_sph_l = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(480, 390)).lightness()
        off2_cld_l = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(760, 100)).lightness()
        multi_mask_ok = bool(
            len(rs.session.params.mask_layers) == 2
            and both_sph_l > base_sph_l + 20
            and both_cld_l < base_cld_l - 30
            and off2_sph_l > base_sph_l + 20
            and abs(off2_cld_l - base_cld_l) <= 4
        )
        rs.toggle_active_mask_layer_enabled()  # re-enable for screenshot

        # (6) Free-Angle Straighten (-45..+45 deg) + H/V Perspective with Auto-Crop (zero black corners)
        rs.select_retouch_tool("crop")
        rs.sld_geom_ang.setValue(85)   # +8.5 deg
        rs.sld_geom_ph.setValue(12)
        rs.sld_geom_pv.setValue(-10)
        rs.session.develop(fast_preview=False)
        c_tl = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(4, 4))
        c_br = QtGui.QColor.fromRgba(rs.session.developed_image.pixel(955, 715))
        straighten_persp_ok = bool(
            (c_tl.blue() > 80)  # Blue sky auto-cropped cleanly with zero black border
            and not (c_br.red() == 14 and c_br.green() == 17 and c_br.blue() == 23)
        )
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        ret_v6_zh_png = os.path.join(verify_dir, "mr_retouch_v6_zh.png")
        win.grab().save(ret_v6_zh_png)
        rs._reset_geometry()
        rs.select_retouch_tool("heal")

        # (7) Magic Object Removal Inpainting: remove red wire bar from uniform blue sky
        inp_img = QtGui.QImage(400, 300, QtGui.QImage.Format_ARGB32)
        inp_img.fill(QtGui.QColor(60, 140, 220))
        p_in = QtGui.QPainter(inp_img)
        p_in.fillRect(140, 138, 120, 16, QtGui.QColor(250, 20, 20))
        p_in.end()
        rs.load_external_image(inp_img, "Inpaint_V6_Verify")
        inp_mask = QtGui.QImage(400, 300, QtGui.QImage.Format_ARGB32_Premultiplied)
        inp_mask.fill(QtGui.QColor(0, 0, 0, 255))
        pm_in = QtGui.QPainter(inp_mask)
        pm_in.fillRect(134, 132, 132, 28, QtGui.QColor(255, 255, 255))
        pm_in.end()
        inp_ran = rs.session.apply_object_removal(inp_mask, iterations=18)
        repaired_px = QtGui.QColor.fromRgba(rs.session.base_image.pixel(200, 146))
        magic_inpaint_ok = bool(inp_ran and repaired_px.blue() > 185 and repaired_px.red() < 95)

        # (8) Framed & Watermarked Social Export (Leica White Frame + Artist Watermark + 800px long edge)
        framed_jpg = os.path.join(verify_dir, "mr_framed_export_test.jpg")
        extra_tmp.append(framed_jpg)
        fr_ok = export_qimage_with_options(
            scene,
            framed_jpg,
            quality=92,
            max_edge=800,
            upscale_2x=False,
            frame_style="leica",
            frame_caption="MR V6 TEST",
            watermark_text="© MR Studio",
            watermark_pos="br",
            watermark_opacity=0.75,
        )
        fr_q = QtGui.QImage(framed_jpg) if fr_ok else QtGui.QImage()
        fr_border_px = QtGui.QColor.fromRgba(fr_q.pixel(5, 5)) if not fr_q.isNull() else QtGui.QColor(0, 0, 0)
        framed_export_ok = bool(
            fr_ok
            and not fr_q.isNull()
            and fr_q.width() > 800
            and fr_border_px.red() > 240 and fr_border_px.green() > 240 and fr_border_px.blue() > 240
        )

        batch_in = []
        for bi, colr in enumerate(("#D98A6A", "#6A9AD9")):
            bq = QtGui.QImage(320, 240, QtGui.QImage.Format_RGB32)
            bq.fill(QtGui.QColor(colr))
            bp = os.path.join(verify_dir, f"mr_batch_src_{bi}.jpg")
            bq.save(bp, "JPG", 92)
            batch_in.append(bp)
            extra_tmp.append(bp)
        batch_out = os.path.join(verify_dir, "mr_batch_out")
        rs.apply_retouch_preset("airy_jp")
        bw_th = rs.start_batch_export(batch_in, batch_out, ".jpg")
        bw_th.wait(30000)
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(30)
        batch_ok = os.path.isdir(batch_out) and len([f for f in os.listdir(batch_out) if f.endswith("_MR.jpg")]) == 2
        _sh.rmtree(batch_out, ignore_errors=True)
        rs.session.clear_image()
        rs._sync_inspector_from_params()
        rs.tabs.setCurrentIndex(0)

        # ---- Suite C: LRU frame cache, Onion-Skin cels, V2 keyframes, async non-blocking export ----
        win.top_bar._switch_mode_ui("video")
        c0 = vs.clips[0]
        vs.engine.extract_frame_qimage(c0.source_path, 0.0, max_w=960)
        lru_ok = GLOBAL_FRAME_CACHE.get(c0.source_path, 0.0, 960) is not None

        vs.select_clip(0)
        vs.set_monitor_canvas_mode("draw")
        vs.btn_onion.setChecked(True)
        c0 = vs.active_clip()
        n_draw = min(5, c0.anim_cel_total())
        for k in range(n_draw):
            vs.go_to_anim_cel(k)
            cel = c0.ensure_anim_cel(vs.monitor.cel_idx)
            cw_, ch_ = cel.width(), cel.height()
            cx_ = cw_ * (0.22 + 0.14 * k)
            cy_ = ch_ * (0.30 + 0.05 * math.sin(k * 1.3))
            vs.monitor.brush_engine.stamp_segment(
                "cel", cel, QtCore.QPointF(cx_, cy_), QtCore.QPointF(cx_ + cw_ * 0.05, cy_ + ch_ * 0.03),
                1.0, 1.0, max(18.0, cw_ * 0.06), 1.0, QtGui.QColor("#FFD84D"),
            )
        vs.go_to_anim_cel(2)
        vs.step_anim_cel(1)
        step_ok = vs.monitor.cel_idx == 3
        vs.step_anim_cel(-1)
        onion_ok = bool(len(c0.anim_cels) >= n_draw and step_ok and vs.monitor.cel_idx == 2 and c0.has_anim_cels())

        if vs.pip_overlays:
            vs.pip_overlays[0].keyframe_anim = "zoom_pop"
            kf2 = vs.pip_overlays[0].clone()
            kf2.uid = "kf2"
            kf2.position = "tl"
            kf2.start_time = 0.3
            kf2.keyframe_anim = "talk_bounce"
            vs.pip_overlays.append(kf2)
        vs.select_pip(0)
        vs.tabs.setCurrentIndex(0)
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(60)
        vid_onion_zh_png = os.path.join(verify_dir, "mr_video_onion_zh.png")
        win.grab().save(vid_onion_zh_png)
        win.apply_language("en")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        vid_onion_en_png = os.path.join(verify_dir, "mr_video_onion_en.png")
        win.grab().save(vid_onion_en_png)
        win.apply_language("zh")

        # ---- Suite C2: 4 New Video NLE Features (1: Sync Audio WAV, 2: Edge Trim/Reorder/Snap, 3: T1 Subtitles & Custom KF, 4: Shared Retouch Preset & .cube LUT) ----
        # (1) Synchronized Audio Preview WAV Mix
        aud_wav = vs.prepare_sync_audio_preview()
        sync_audio_ok = bool(aud_wav and os.path.exists(aud_wav) and os.path.getsize(aud_wav) > 8000)
        if aud_wav:
            extra_tmp.append(aud_wav)

        # (2) Timeline Direct Edge-Trim, V1 Drag-Reorder & Magnetic Snap
        orig_first_uid = vs.clips[0].uid
        orig_dur0 = vs.clips[0].effective_duration
        vs._on_v1_clip_trimmed_on_timeline(0, vs.clips[0].trim_in, max(0.5, vs.clips[0].trim_out - 0.3), True)
        trim_drag_ok = bool(vs.clips[0].effective_duration < orig_dur0 - 0.1)
        if len(vs.clips) >= 2:
            vs._on_v1_clip_reordered_on_timeline(0, 1)
            reorder_ok = bool(vs.clips[1].uid == orig_first_uid)
            vs._on_v1_clip_reordered_on_timeline(1, 0)  # restore original order
        else:
            reorder_ok = False
        snapped_t = vs.timeline.canvas._snap_time(vs.clips[0].effective_duration + 0.03)
        snap_ok = bool(abs(snapped_t - vs.clips[0].effective_duration) < 0.02)
        vs.timeline.canvas._snap_guide_sec = None
        timeline_edit_v6_ok = bool(trim_drag_ok and reorder_ok and snap_ok)

        # (3) Independent T1 Subtitle Track + Custom Start->End V2 Keyframes
        vs.add_t1_subtitle_at_playhead("T1 第一句独立字幕", start_time=0.05, duration=0.95)
        vs.add_t1_subtitle_at_playhead("T1 第二句动态字幕", start_time=1.15, duration=0.95)
        if vs.pip_overlays:
            p_cf = vs.pip_overlays[0]
            p_cf.keyframe_anim = "custom"
            p_cf.kf_start_x, p_cf.kf_start_y = 0.22, 0.62
            p_cf.kf_end_x, p_cf.kf_end_y = 0.78, 0.36
            p_cf.kf_start_scale, p_cf.kf_end_scale = 0.85, 1.15
        vs.select_t1_subtitle(0)

        # (4) Shared Retouch User Preset + .cube 3D LUT inside Video Studio
        vs.select_clip(0)
        cube_v6_p = os.path.join(verify_dir, "mr_vid_v6_test.cube")
        extra_tmp.append(cube_v6_p)
        rp_tmp = rs.session.params.clone()
        rp_tmp.apply_preset("teal_orange")
        export_params_as_cube_lut(rp_tmp, cube_v6_p, lut_size=9, title="MR_Vid_LUT")
        v_lut_ok = vs.load_video_cube_lut_path(cube_v6_p)
        vid_shared_lut_ok = bool(v_lut_ok and vs.clips[0].extra_grade.get("cube_lut_path") == os.path.abspath(cube_v6_p))

        # Capture Bilingual Screenshots of Upgraded Video NLE (4-Track T1/V2/V1/A1 + Shared LUT + T1 Subtitles)
        vs.tabs.setCurrentIndex(1)
        vs._sync_all_views()
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        vid_v6_zh_png = os.path.join(verify_dir, "mr_video_v6_zh.png")
        win.grab().save(vid_v6_zh_png)
        win.apply_language("en")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(55)
        vid_v6_en_png = os.path.join(verify_dir, "mr_video_v6_en.png")
        win.grab().save(vid_v6_en_png)
        win.apply_language("zh")

        # Mrv roundtrip of onion cels + keyframe anim + T1 independent subtitles
        mrv2 = os.path.join(verify_dir, "mr_test_onion.mrv")
        extra_tmp.append(mrv2)
        vs.save_mrv_project(mrv2)
        with open(mrv2, "r", encoding="utf-8") as f_m:
            mrv_d = json.load(f_m)
        mrv_onion_ok = bool(
            len(mrv_d["clips"][0].get("anim_cel_paths", {})) >= n_draw
            and mrv_d["pip_overlays"][0].get("keyframe_anim") == "custom"
            and len(mrv_d.get("subtitle_segments", [])) == 2
        )
        vs._audio_player.close()

        vs.set_monitor_canvas_mode("preview")
        vs.cmb_res.setCurrentIndex(2)
        vs.cmb_fps.setCurrentIndex(0)
        async_mp4 = os.path.join(verify_dir, "mr_async_onion_keyframe.mp4")
        extra_tmp.append(async_mp4)
        if os.path.exists(async_mp4):
            os.remove(async_mp4)
        ex_th = vs._run_export(async_mp4)
        ui_ticks = 0
        while ex_th is not None and ex_th.isRunning() and ui_ticks < 4000:
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(40)
            ui_ticks += 1
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(20)
        async_export_ok = bool(
            ui_ticks > 3 and os.path.exists(async_mp4) and os.path.getsize(async_mp4) > 2000
            and vs.btn_export_master.isEnabled()
        )
        keyframe_pip_ok = bool(vs.engine.last_pip_stage_ok)
        pip_err = getattr(vs.engine, "last_pip_stage_error", "") if not keyframe_pip_ok else ""
        win.toast_lbl.hide()

        # ---------------- Verify Drawing Upgrades (1 & 2): Free Rotation, Symmetry Rulers & Local Selection ----------------
        win.top_bar._switch_mode_ui("draw")
        win.apply_language("zh")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(30)

        # (1A) Canvas Free Rotation + Exact Invertible Coordinate Mapping
        win.canvas.set_rotation(25.0)
        rot_slider_ok = win.draw_bottom_bar.slider_rot.value() == 25
        probe_pt = QtCore.QPointF(420.0, 680.0)
        rt_pt = win.canvas.widget_to_doc(win.canvas.doc_to_widget(probe_pt))
        rot_map_err = abs(rt_pt.x() - probe_pt.x()) + abs(rt_pt.y() - probe_pt.y())
        win.canvas.step_rotation(-15.0)
        rot_step_ok = abs(win.canvas.view_angle_deg - 10.0) < 0.1
        win.canvas.reset_rotation()
        draw_rotation_ok = bool(rot_slider_ok and rot_map_err < 0.5 and rot_step_ok and abs(win.canvas.view_angle_deg) < 0.05)

        # (1B) Symmetry Rulers: Vertical Mirror + 6-Way Radial Mandala across real brush strokes
        import math as _math
        sym_lyr = win.document.add_layer("normal", name="Symmetry_Test")
        win.select_tool("gpen")
        win.canvas.stabilizer_level = 0
        win.set_brush_size(28)
        win.set_brush_opacity(100)
        win.set_foreground_color(QtGui.QColor("#D92B4B"))

        win.draw_bottom_bar.btn_sym_vert.click()
        win.canvas._handle_pointer_press(QtCore.QPointF(320.0, 480.0), 0.9, QtCore.Qt.NoModifier)
        for yy in range(500, 630, 20):
            win.canvas._handle_pointer_move(QtCore.QPointF(320.0, float(yy)), 0.9)
        win.canvas._handle_pointer_release(QtCore.QPointF(320.0, 620.0), 0.9)
        sym_vert_l = QtGui.qAlpha(sym_lyr.image.pixel(320, 560)) > 150
        sym_vert_r = QtGui.qAlpha(sym_lyr.image.pixel(win.document.width - 320, 560)) > 150

        win.draw_bottom_bar.btn_sym_rad6.click()
        win.set_foreground_color(QtGui.QColor("#2F88E8"))
        cx_d = win.document.width * 0.5
        cy_d = win.document.height * 0.5
        win.canvas._handle_pointer_press(QtCore.QPointF(cx_d, cy_d - 280.0), 0.9, QtCore.Qt.NoModifier)
        for dy in range(265, 205, -15):
            win.canvas._handle_pointer_move(QtCore.QPointF(cx_d, cy_d - float(dy)), 0.9)
        win.canvas._handle_pointer_release(QtCore.QPointF(cx_d, cy_d - 210.0), 0.9)
        rad6_hits = 0
        for k in range(6):
            ang = _math.radians(k * 60.0)
            rx = int(round(cx_d + 245.0 * _math.sin(ang)))
            ry = int(round(cy_d - 245.0 * _math.cos(ang)))
            if QtGui.qAlpha(sym_lyr.image.pixel(rx, ry)) > 120:
                rad6_hits += 1
        draw_symmetry_ok = bool(sym_vert_l and sym_vert_r and rad6_hits == 6)

        # (2) Local Selection Tool: Rect Clipping, Localized Selection Transform & Invert+Delete
        win.draw_bottom_bar.btn_sym_off.click()
        sel_lyr = win.document.add_layer("normal", name="Selection_Test")
        sel_path = QtGui.QPainterPath()
        sel_path.addRect(QtCore.QRectF(400.0, 400.0, 300.0, 300.0))
        win.canvas.set_selection_path(sel_path)
        sel_ui_enabled = bool(win.draw_bottom_bar.btn_sel_inv.isEnabled() and win.draw_bottom_bar.btn_sel_del.isEnabled())

        win.select_tool("cel")
        win.set_brush_size(36)
        win.set_brush_opacity(100)
        win.set_foreground_color(QtGui.QColor("#2B7DE9"))
        win.canvas._handle_pointer_press(QtCore.QPointF(220.0, 550.0), 0.95, QtCore.Qt.NoModifier)
        for xx in range(260, 860, 40):
            win.canvas._handle_pointer_move(QtCore.QPointF(float(xx), 550.0), 0.95)
        win.canvas._handle_pointer_release(QtCore.QPointF(850.0, 550.0), 0.95)
        sel_clip_in = QtGui.qAlpha(sel_lyr.image.pixel(550, 550)) > 160
        sel_clip_out_l = QtGui.qAlpha(sel_lyr.image.pixel(250, 550)) == 0
        sel_clip_out_r = QtGui.qAlpha(sel_lyr.image.pixel(800, 550)) == 0

        # Localized Selection Transform: move only pixels inside selection +160px right via real interactive drag
        win.select_tool("transform")
        win.canvas._press_transform(QtCore.QPointF(550.0, 550.0))
        win.canvas._move_transform(QtCore.QPointF(710.0, 550.0))
        win.canvas.commit_transform()
        sel_tx_moved = (
            QtGui.qAlpha(sel_lyr.image.pixel(710, 550)) > 160
            and QtGui.qAlpha(sel_lyr.image.pixel(430, 550)) == 0
            and win.canvas.selection_path.boundingRect().left() > 540.0
        )

        # Invert Selection + Delete Pixels: put a marker outside current selection, invert, delete -> marker gone, inside preserved!
        qp_out = QtGui.QPainter(sel_lyr.image)
        qp_out.fillRect(QtCore.QRect(120, 120, 60, 60), QtGui.QColor("#E03050"))
        qp_out.end()
        win.canvas.invert_selection()
        win.canvas.delete_selection_pixels()
        sel_inv_del_ok = (
            QtGui.qAlpha(sel_lyr.image.pixel(150, 150)) == 0
            and QtGui.qAlpha(sel_lyr.image.pixel(710, 550)) > 160
        )
        draw_selection_ok = bool(sel_ui_enabled and sel_clip_in and sel_clip_out_l and sel_clip_out_r and sel_tx_moved and sel_inv_del_ok)

        # Capture bilingual UI screenshots showcasing rotated canvas + 6-way radial symmetry + active selection marquee
        win.canvas.clear_selection()
        showcase_sel = QtGui.QPainterPath()
        showcase_sel.addRect(QtCore.QRectF(420.0, 380.0, 660.0, 460.0))
        win.canvas.set_selection_path(showcase_sel)
        win.select_tool("select")
        win.draw_bottom_bar.btn_sym_rad6.click()
        win.canvas.set_rotation(12.0)
        win.canvas.fit_to_view()
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(40)
        draw_sym_sel_zh_png = os.path.join(verify_dir, "mr_draw_sym_sel_zh.png")
        win.grab().save(draw_sym_sel_zh_png)

        win.apply_language("en")
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(40)
        draw_sym_sel_en_png = os.path.join(verify_dir, "mr_draw_sym_sel_en.png")
        win.grab().save(draw_sym_sel_en_png)

        win.canvas.reset_rotation()
        win.draw_bottom_bar.btn_sym_off.click()
        win.canvas.clear_selection()

        # ---------------- Verify All 6 v3 Pro Upgrades across Drawing, Retouch & Video ----------------
        # (V3-1) Drawing Perspective Ruler (1-Pt/2-Pt) + Shift Straight-Line Assist
        persp_lyr = win.document.add_layer("normal", name="Persp_Line_Test")
        win.select_tool("gpen")
        win.set_brush_size(24)
        win.set_brush_opacity(100)
        win.set_foreground_color(QtGui.QColor("#E8922A"))
        win.draw_bottom_bar.cmb_persp.setCurrentIndex(2)  # 2-Pt perspective
        p_st = QtCore.QPointF(750.0, 1450.0)
        vp1 = win.canvas.persp_vp1
        # Drag toward VP1 with slight intentional wobble; ruler must lock onto exact VP1 ray!
        dir_x = (vp1.x() - p_st.x()) * 0.45
        dir_y = (vp1.y() - p_st.y()) * 0.45
        win.canvas._handle_pointer_press(p_st, 0.9, QtCore.Qt.NoModifier)
        win.canvas._handle_pointer_move(QtCore.QPointF(p_st.x() + dir_x * 0.4 + 4.0, p_st.y() + dir_y * 0.4 - 3.0), 0.9)
        win.canvas._handle_pointer_move(QtCore.QPointF(p_st.x() + dir_x, p_st.y() + dir_y + 18.0), 0.9)
        locked_ray = win.canvas._persp_locked_dir
        win.canvas._handle_pointer_release(QtCore.QPointF(p_st.x() + dir_x, p_st.y() + dir_y), 0.9)
        # Shift straight horizontal line
        win.draw_bottom_bar.cmb_persp.setCurrentIndex(0)
        win.set_foreground_color(QtGui.QColor("#2F88E8"))
        win.canvas._handle_pointer_press(QtCore.QPointF(260.0, 1650.0), 0.9, QtCore.Qt.ShiftModifier)
        win.canvas._handle_pointer_move(QtCore.QPointF(940.0, 1650.0), 0.9)
        win.canvas._handle_pointer_release(QtCore.QPointF(940.0, 1650.0), 0.9)
        draw_persp_shift_ok = bool(
            locked_ray is not None
            and QtGui.qAlpha(persp_lyr.image.pixel(600, 1650)) > 160
        )

        # (V3-2) Character Color Palettes + Pure-Python Layered Photoshop .PSD Roundtrip
        orig_pals = {k: list(v) for k, v in win.color_panel.palettes.items()}
        orig_pal_active = win.color_panel._active_pal_name
        win.color_panel.create_palette("女主测试", ["#FF6A88", "#2B3A67"])
        win.color_panel.add_current_color_to_palette("#38D6C4")
        win.color_panel.swatch_btns[0].click()
        char_pal_ok = (win.canvas.fg_color.name().upper() == "#38D6C4")
        # Restore original palettes so user_data remains clean
        win.color_panel.palettes = orig_pals
        win.color_panel._active_pal_name = orig_pal_active
        win.color_panel._save_palettes()
        win.color_panel._rebuild_palette_combo()
        win.color_panel._rebuild_swatches()

        psd_test = os.path.join(verify_dir, "mr_layered_test.psd")
        extra_tmp.append(psd_test)
        psd_saved = win.document.export_image(psd_test)
        psd_doc = MRDocument.load_file(psd_test) if psd_saved else None
        psd_roundtrip_ok = bool(
            psd_doc is not None
            and len(psd_doc.layers) == len(win.document.layers)
            and any("线稿" in l.name or "Lineart" in l.name for l in psd_doc.layers)
            and any(l.blend_mode == "multiply" for l in psd_doc.layers)
        )

        # Capture Drawing v3 showcase screenshot (2-Pt Golden/Blue Perspective Guides + Character Palette!)
        win.apply_language("zh")
        win.draw_bottom_bar.cmb_persp.setCurrentIndex(2)
        win.canvas.fit_to_view()
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(40)
        v3_draw_zh_png = os.path.join(verify_dir, "mr_v3_draw_persp_pal_zh.png")
        win.grab().save(v3_draw_zh_png)
        win.apply_language("en")
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(40)
        v3_draw_en_png = os.path.join(verify_dir, "mr_v3_draw_persp_pal_en.png")
        win.grab().save(v3_draw_en_png)
        win.draw_bottom_bar.cmb_persp.setCurrentIndex(0)

        # (V3-3 & V3-4) Retouch Portrait Quick-Retouch + Lens CA Defringe + Camera 16-bit Bayer .DNG RAW Decode
        from .retouch_engine import (
            RetouchParams as _RP,
            apply_retouch_params_to_qimage as _apply_rp,
            load_photo_or_raw_qimage as _load_raw,
            write_bayer16_dng_sample as _write_dng,
        )
        syn_p = QtGui.QImage(240, 240, QtGui.QImage.Format_ARGB32)
        syn_p.fill(QtGui.QColor(245, 250, 255))
        qp_s = QtGui.QPainter(syn_p)
        # Warm skin patch + hot white oil shine spot in center
        qp_s.fillRect(QtCore.QRect(20, 20, 100, 100), QtGui.QColor(218, 166, 134))
        qp_s.fillRect(QtCore.QRect(60, 60, 18, 18), QtGui.QColor(248, 232, 222))
        # Dark backlit silhouette next to bright sky with strong purple CA fringe on the edge
        qp_s.fillRect(QtCore.QRect(140, 30, 70, 140), QtGui.QColor(22, 26, 22))
        qp_s.fillRect(QtCore.QRect(138, 30, 3, 140), QtGui.QColor(232, 42, 232))
        qp_s.end()

        rp_v7 = _RP()
        rp_v7.skin_even = 75
        rp_v7.anti_shine = 85
        rp_v7.ca_defringe = 95
        out_v7 = _apply_rp(syn_p, rp_v7)
        sh_before = QtGui.qRed(syn_p.pixel(68, 68)) + QtGui.qGreen(syn_p.pixel(68, 68)) + QtGui.qBlue(syn_p.pixel(68, 68))
        sh_after = QtGui.qRed(out_v7.pixel(68, 68)) + QtGui.qGreen(out_v7.pixel(68, 68)) + QtGui.qBlue(out_v7.pixel(68, 68))
        ca_px0 = syn_p.pixel(139, 90)
        ca_px1 = out_v7.pixel(139, 90)
        purple_before = min(QtGui.qRed(ca_px0), QtGui.qBlue(ca_px0)) - QtGui.qGreen(ca_px0)
        purple_after = min(QtGui.qRed(ca_px1), QtGui.qBlue(ca_px1)) - QtGui.qGreen(ca_px1)

        dng_sample = os.path.join(verify_dir, "mr_camera_raw_sample.dng")
        extra_tmp.append(dng_sample)
        _write_dng(dng_sample, 256, 192)
        raw_qimg, raw_flag = _load_raw(dng_sample)
        raw_center = raw_qimg.pixel(128, 96) if not raw_qimg.isNull() else 0
        retouch_raw_dng_ok = bool(
            raw_flag and (not raw_qimg.isNull())
            and raw_qimg.width() == 256 and raw_qimg.height() == 192
            and QtGui.qRed(raw_center) > 170 and QtGui.qGreen(raw_center) < 175
        )

        # Test Portrait Quick Brush Preset inside Retouch Studio UI + capture Retouch v3 screenshot
        win.top_bar._switch_mode_ui("retouch")
        win.apply_language("zh")
        rs.load_external_image(raw_qimg, "Camera_RAW.dng")
        rs.tabs.setCurrentIndex(4)  # FX tab showing Portrait Quick Brush Presets + Skin Even + Anti-Shine + CA Defringe
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(30)
        v3_retouch_zh_png = os.path.join(verify_dir, "mr_v3_retouch_portrait_zh.png")
        win.toast_lbl.hide()
        win.grab().save(v3_retouch_zh_png)
        rs.btn_pbrush_eye.click()
        pbrush_ok = bool(
            len(rs.session.params.mask_layers) >= 1
            and rs.session.params.mask_sharpen >= 40
            and rs.canvas.mask_paint_mode == "add"
        )
        retouch_portrait_defringe_ok = bool(
            sh_after < sh_before - 12
            and purple_after < purple_before * 0.45
            and pbrush_ok
        )

        # (V3-5 & V3-6) Video Audio Fades + Musical Beat Detection/Markers + Styled Subtitles (Neon/Anime)
        import struct as _struct, wave as _wave
        beat_wav = os.path.join(verify_dir, "mr_beat_test.wav")
        extra_tmp.append(beat_wav)
        sr_b = 8000
        dur_b = 3.0
        n_b = int(sr_b * dur_b)
        pcm = bytearray(n_b * 2)
        for bi in range(n_b):
            t_b = bi / float(sr_b)
            # Crisp percussive drum hits at 0.5s, 1.1s, 1.7s, 2.3s
            env = 0.0
            for hit in (0.5, 1.1, 1.7, 2.3):
                dt = t_b - hit
                if 0.0 <= dt < 0.08:
                    env = max(env, _math.exp(-dt * 45.0))
            val_b = int(max(-32000, min(32000, 26000.0 * env * _math.sin(2.0 * _math.pi * 160.0 * t_b))))
            _struct.pack_into("<h", pcm, bi * 2, val_b)
        with _wave.open(beat_wav, "wb") as wf_b:
            wf_b.setnchannels(1)
            wf_b.setsampwidth(2)
            wf_b.setframerate(sr_b)
            wf_b.writeframes(bytes(pcm))

        win.top_bar._switch_mode_ui("video")
        win.apply_language("zh")
        vs.set_bgm_file(beat_wav, push_undo=False)
        detected_beats = vs.auto_detect_beats_clicked()
        vs.seek_global_time(1.42)
        vs.toggle_beat_marker_at_playhead()
        vs.seek_global_time(0.40)  # Move playhead away so _snap_time proves snapping strictly to beat marker 1.42!
        snap_hit = vs.timeline.canvas._snap_time(1.45)
        if vs.clips:
            vs.clips[0].audio_fade_in = 0.35
            vs.clips[0].audio_fade_out = 0.45
        vs.spin_bgm_fi.setValue(0.3)
        vs.spin_bgm_fo.setValue(0.6)
        fade_wav = vs.prepare_sync_audio_preview()
        if fade_wav:
            extra_tmp.append(fade_wav)
        video_audio_fade_ok = bool(fade_wav and os.path.exists(fade_wav) and os.path.getsize(fade_wav) > 2000)

        # Test Styled Subtitle Template ("neon") on T1 segment + capture Video v3 screenshot
        if not vs.subtitle_segments:
            vs.add_t1_subtitle_at_playhead(text="霓虹赛博花字测试！", start_time=0.2, duration=2.4)
        vs.select_t1_subtitle(0)
        vs.tabs.setCurrentIndex(2)  # Titles tab showing Caption Style dropdown!
        vs.cmb_sub_style.setCurrentIndex(2)  # neon
        vs.seek_global_time(0.55)
        t1_neon_png = vs.engine.render_t1_subtitle_png(vs.subtitle_segments[0], 640, 360)
        if t1_neon_png:
            extra_tmp.append(t1_neon_png)
        video_beats_styled_sub_ok = bool(
            len(detected_beats) >= 2
            and abs(snap_hit - 1.42) < 0.03
            and vs.subtitle_segments[0].sub_style == "neon"
            and t1_neon_png is not None and os.path.exists(t1_neon_png)
        )
        win.toast_lbl.hide()
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(40)
        v3_video_zh_png = os.path.join(verify_dir, "mr_v3_video_beats_sub_zh.png")
        win.grab().save(v3_video_zh_png)
        vs._audio_player.close()

        # ---------------- Verify All 7 Performance & Ergonomic Upgrades (v4) ----------------
        win._skip_close_prompt = True

        # (P1) Multi-Core Parallel Win32 Threadpool Native C DSP v8
        ncpu_workers = (
            int(NATIVE_DSP.lib.mr_get_parallel_worker_count())
            if (NATIVE_DSP.lib is not None and hasattr(NATIVE_DSP.lib, "mr_get_parallel_worker_count"))
            else 0
        )
        mc_test_img = QtGui.QImage(640, 480, QtGui.QImage.Format_ARGB32)
        mc_test_img.fill(QtGui.QColor(128, 146, 178))
        mc_rp = _RP()
        mc_rp.exposure = 0.25
        mc_rp.skin_smooth = 40
        mc_rp.clarity = 28
        mc_rp.sharpen = 35
        mc_rp.color_wheels["shadows"] = [205.0, 0.22, -2]
        mc_out = _apply_rp(mc_test_img, mc_rp)
        from .retouch_engine import upscale_qimage_2x_hd as _up2x
        mc_up = _up2x(mc_test_img.scaled(180, 120), detail_boost=0.5)
        perf_c_multicore_ok = bool(
            ncpu_workers >= 1 and not mc_out.isNull() and mc_up.width() == 360 and mc_up.height() == 240
        )

        # (P2) Copy-on-Write (COW) Single-Layer Delta Undo in Drawing Engine
        cow_doc = MRDocument.create_default_manga(1500, 2100)
        for _ci in range(5):
            cow_doc.add_layer("normal", name=f"Extra_{_ci}")
        cow_doc._undo_stack.clear()
        untouched_key_before = cow_doc.layers[1].image.cacheKey()
        act_l = cow_doc.active_layer()
        px_before = act_l.image.pixel(400, 400)
        cow_doc.push_undo(act_l)
        # Untouched layer inside undo snapshot MUST share exact Qt5 implicit COW pixel buffer!
        snap_layers = cow_doc._undo_stack[-1][0]
        cow_shared_ok = (snap_layers[1].image.cacheKey() == untouched_key_before)
        qp_cow = QtGui.QPainter(act_l.image)
        qp_cow.fillRect(QtCore.QRect(380, 380, 50, 50), QtGui.QColor("#E63956"))
        qp_cow.end()
        px_painted = act_l.image.pixel(400, 400)
        cow_doc.undo()
        px_undone = cow_doc.active_layer().image.pixel(400, 400)
        cow_doc.redo()
        px_redone = cow_doc.active_layer().image.pixel(400, 400)
        perf_cow_undo_ok = bool(
            cow_shared_ok and px_undone == px_before and px_redone == px_painted and px_painted != px_before
        )

        # (P3) 60 FPS Dirty-ROI Retouch Brush Mask Painting + Coalesced Timer
        rs.load_external_image(mc_test_img, "ROI_Mask_Bench.png")
        rs.session.params.mask_type = 5
        rs.session.paint_brush_mask_segment(
            QtCore.QPointF(200.0, 200.0), QtCore.QPointF(260.0, 200.0),
            radius=28.0, erase=False, feather=0.5, coalesce_preview=True,
        )
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(12)
        roi_in = QtGui.qGray(rs.session.brush_mask_img.pixel(230, 200))
        roi_out = QtGui.qGray(rs.session.brush_mask_img.pixel(30, 30))
        perf_roi_mask_ok = bool(roi_in > 180 and roi_out == 0)

        # (P4) Video Async Scrub Worker + Silent Background Audio Mix Pre-Warmer
        vs.set_bgm_file(beat_wav, push_undo=False)
        vs._audio_cache_sig = None
        vs._audio_cache_wav = None
        vs._start_silent_audio_prewarm()
        aw_ticks = 0
        while vs._audio_warm_thread is not None and vs._audio_warm_thread.isRunning() and aw_ticks < 200:
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(25)
            aw_ticks += 1
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(15)
        if vs._audio_cache_wav:
            extra_tmp.append(vs._audio_cache_wav)
        perf_video_async_ok = bool(
            vs._audio_cache_wav is not None
            and os.path.exists(vs._audio_cache_wav)
            and vs._scrub_worker is not None
        )

        # (U5) Double-Click Any Slider to Reset to Default + Bilingual F1 Shortcuts Dialog
        exp_sld = rs._light_sliders["exposure"][1]
        exp_sld.setValue(120)
        dbl_ev = QtGui.QMouseEvent(
            QtCore.QEvent.MouseButtonDblClick,
            QtCore.QPointF(10.0, 6.0),
            QtCore.Qt.LeftButton,
            QtCore.Qt.LeftButton,
            QtCore.Qt.NoModifier,
        )
        QtWidgets.QApplication.sendEvent(exp_sld, dbl_ev)
        sc_dlg_zh = MRShortcutsDialog(lang="zh", active_tab=0, parent=win)
        sc_dlg_en = MRShortcutsDialog(lang="en", active_tab=2, parent=win)
        # Capture fresh Shortcuts Cheat-Sheet + TopBar '?' button & Draw status badge screenshot!
        win.top_bar._switch_mode_ui("draw")
        win.apply_language("zh")
        sc_dlg_zh.show()
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(30)
        v4_shortcuts_zh_png = os.path.join(verify_dir, "mr_v4_shortcuts_zh.png")
        sc_dlg_zh.grab().save(v4_shortcuts_zh_png)
        sc_dlg_zh.close()
        sc_dlg_en.close()
        v4_draw_bar_zh_png = os.path.join(verify_dir, "mr_v4_draw_status_zh.png")
        win.grab().save(v4_draw_bar_zh_png)
        ux_slider_and_f1_ok = bool(exp_sld.value() == 0 and abs(rs.session.params.exposure) < 1e-4)

        # (U6) Spring-Loaded Temporary 'E' Eraser + Live Canvas Status Info Badge
        win.select_tool("gpen")
        win._on_e_key_press()
        switched_to_eraser = (win.canvas.current_tool == "eraser")
        win._e_erased_while_held = True
        win._on_e_key_release()
        sprang_back_to_gpen = (win.canvas.current_tool == "gpen")
        # Quick tap E without holding/erasing stays on Eraser!
        win._on_e_key_press()
        win._on_e_key_release()
        quick_tap_stays_eraser = (win.canvas.current_tool == "eraser")
        win.select_tool("gpen")
        badge_has_res = ("1500×2100" in win.draw_bottom_bar.lbl_status_info.text())
        ux_spring_eraser_ok = bool(switched_to_eraser and sprang_back_to_gpen and quick_tap_stays_eraser and badge_has_res)

        # (U7) Unsaved Creative Work Close Protection Detection
        win.document.modified = False
        rs.session.modified = False
        vs.modified = False
        clean_guard = (not win.has_unsaved_changes())
        win.document.modified = True
        dirty_guard = win.has_unsaved_changes()
        win.document.modified = False
        ux_close_guard_ok = bool(clean_guard and dirty_guard)

        # ==============================================================================================
        # v5 Everyday Muscle-Memory & Creative Workflow Suite Verification (Clipboard, Drag-Drop,
        # Ctrl+T 360° Free Rotation + In-Canvas C Liquify + Layer Drag-Reorder, Video Direct PiP/Sub Drag,
        # and Social/Webtoon Presets + Multi-Grid/Webtoon Slicer Export!)
        # ==============================================================================================

        # (W1) System Clipboard Interoperability (Ctrl+C / Ctrl+Shift+C / Ctrl+X / Ctrl+V across Draw, Retouch, Video)
        win.top_bar._switch_mode_ui("draw")
        win._new_default_canvas(900, 1200)
        act_c = win.document.active_layer()
        p_cb = QtGui.QPainter(act_c.image)
        p_cb.fillRect(200, 220, 140, 120, QtGui.QColor("#E63956"))
        p_cb.end()
        win.document.recomposite_all()
        sel_cb = QtGui.QPainterPath()
        sel_cb.addRect(200.0, 220.0, 140.0, 120.0)
        win.canvas.set_selection_path(sel_cb)

        cut_img = win.copy_from_drawing(cut=True, merged=False)
        cut_cleared_ok = (QtGui.qAlpha(act_c.image.pixel(260, 270)) == 0)
        win.canvas.clear_selection()
        pasted_lyr = win.paste_into_drawing()
        pasted_in_place_ok = (
            pasted_lyr is not None
            and QtGui.QColor.fromRgba(pasted_lyr.image.pixel(260, 270)).red() > 200
            and QtGui.qAlpha(pasted_lyr.image.pixel(50, 50)) == 0
        )
        merged_cb_img = win.copy_from_drawing(cut=False, merged=True)
        merged_cb_ok = (not merged_cb_img.isNull() and merged_cb_img.width() == 900 and merged_cb_img.height() == 1200)

        # Paste into Retouch & Video from system clipboard
        win.top_bar._switch_mode_ui("retouch")
        win._dispatch_paste()
        ret_cb_paste_ok = (rs.session.has_image() and rs.session.base_image.width() == 900)
        win._dispatch_copy()
        win.top_bar._switch_mode_ui("video")
        pre_v_cnt = len(vs.clips)
        win._dispatch_paste()
        vid_cb_paste_ok = (len(vs.clips) == pre_v_cnt + 1)
        workflow_clipboard_ok = bool(
            not cut_img.isNull()
            and cut_cleared_ok
            and pasted_in_place_ok
            and merged_cb_ok
            and ret_cb_paste_ok
            and vid_cb_paste_ok
        )

        # (W2) Universal File Drag-and-Drop (Drawing image layer drop + Video media/BGM/SRT drop)
        drop_png = os.path.join(verify_dir, "_tmp_drop_sticker.png")
        extra_tmp.append(drop_png)
        d_img = QtGui.QImage(320, 240, QtGui.QImage.Format_ARGB32_Premultiplied)
        d_img.fill(QtGui.QColor("#29A8FF"))
        d_img.save(drop_png, "PNG")

        win.top_bar._switch_mode_ui("draw")
        n_before_drop = len(win.document.layers)
        dropped_draw_cnt = win.handle_dropped_files([drop_png])
        draw_drop_ok = (dropped_draw_cnt == 1 and len(win.document.layers) == n_before_drop + 1)
        win.do_undo()
        draw_drop_undo_ok = (len(win.document.layers) == n_before_drop)

        win.top_bar._switch_mode_ui("video")
        v_before_drop = len(vs.clips)
        dropped_vid_cnt = win.handle_dropped_files([drop_png, bgm_wav, srt_path])
        vid_drop_ok = (dropped_vid_cnt >= 2 and len(vs.clips) == v_before_drop + 1 and vs.bgm_path == bgm_wav)
        workflow_drag_drop_ok = bool(draw_drop_ok and draw_drop_undo_ok and vid_drop_ok)

        # (W3) Drawing Ctrl+T 360° Free Rotation Handle + In-Canvas Native C Liquify Push ('Q') + Layer Drag-Reorder
        win.top_bar._switch_mode_ui("draw")
        win.apply_language("zh")
        win._new_default_canvas(1500, 2100)
        win.canvas.fit_to_view()
        tx_lyr = win.document.active_layer()
        p_tx = QtGui.QPainter(tx_lyr.image)
        p_tx.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p_tx.setPen(QtCore.Qt.NoPen)
        p_tx.setBrush(QtGui.QColor("#2068D8"))
        p_tx.drawRoundedRect(QtCore.QRectF(450.0, 860.0, 600.0, 180.0), 22.0, 22.0)
        p_tx.setBrush(QtGui.QColor("#FFD452"))
        p_tx.drawEllipse(QtCore.QPointF(540.0, 950.0), 46.0, 46.0)
        p_tx.end()
        win.document.recomposite_all()

        win.select_tool("transform")
        win.canvas._tx_angle_deg = 28.0
        win.canvas._render_active_transform_preview(tx_lyr)
        win.toast_lbl.hide()
        v5_draw_tx_zh_png = os.path.join(verify_dir, "mr_v5_draw_tx_rot_zh.png")
        v5_draw_tx_en_png = os.path.join(verify_dir, "mr_v5_draw_tx_rot_en.png")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(30)
        win.grab().save(v5_draw_tx_zh_png)
        win.apply_language("en")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(30)
        win.grab().save(v5_draw_tx_en_png)
        win.apply_language("zh")

        win.canvas.commit_transform()
        # At +28 deg around center (750, 950), right end (980, 950) rotates down toward y ~ 950 + 230*sin(28°) ≈ 1058!
        rot_pixel_moved_ok = (QtGui.qAlpha(tx_lyr.image.pixel(950, 1055)) > 140)
        win.do_undo()
        undone_tx_img = win.document.active_layer().image
        rot_undo_ok = (QtGui.qAlpha(undone_tx_img.pixel(950, 1055)) == 0 and QtGui.qAlpha(undone_tx_img.pixel(950, 950)) > 200)

        # Native C 4-channel Liquify Push on transparent ink layer
        liq_lyr = win.document.add_layer("ink", name="Liquify_Ink_Test")
        p_lq = QtGui.QPainter(liq_lyr.image)
        p_lq.fillRect(600, 680, 300, 26, QtGui.QColor("#141518"))
        p_lq.end()
        win.document.recomposite_all()
        win.select_tool("liquify")
        win.set_brush_size(140)
        win.canvas._apply_liquify_segment(liq_lyr, QtCore.QPointF(750.0, 690.0), QtCore.QPointF(750.0, 770.0))
        # Center of horizontal line at x=750 (originally y=680..705) was pushed downward into y=720..774 with crisp alpha!
        liq_pushed_alpha = max(QtGui.qAlpha(liq_lyr.image.pixel(750, yy)) for yy in range(720, 775))
        liq_vacated_alpha = QtGui.qAlpha(liq_lyr.image.pixel(750, 684))
        liquify_4ch_ok = (liq_pushed_alpha > 120 and liq_vacated_alpha < 80)

        # Layer Drag-and-Drop Reordering (move top display row 0 down to display row 2, keeping Paper at doc index 0)
        top_uid_before = win.document.layers[-1].uid
        paper_uid = win.document.layers[0].uid
        win.reorder_display_row(0, 2)
        layer_drag_reorder_ok = (
            win.document.layers[0].uid == paper_uid
            and win.document.layers[-3].uid == top_uid_before
        )
        draw_tx_liq_reorder_ok = bool(rot_pixel_moved_ok and rot_undo_ok and liquify_4ch_ok and layer_drag_reorder_ok)

        # (W4) Video Monitor Direct Mouse Drag & Corner Resize of V2 PiP Stickers and Subtitles
        win.top_bar._switch_mode_ui("video")
        vs.set_monitor_canvas_mode("preview")
        vs.clear_timeline()
        v_clip = vs.engine.create_clip_from_qimage(d_img, title="Monitor_Drag_Base", duration=3.0)
        vs.add_clip(v_clip)
        pip_m = vs.engine.probe_pip_media(drop_png, start_time=0.0)
        pip_m.scale_pct = 28
        vs.add_pip_overlay(pip_m)
        t1_m = vs.add_t1_subtitle_at_playhead(text="可直接拖拽的字幕台词", start_time=0.0, duration=3.0)
        vs._global_time = 0.4
        vs._sync_all_views()
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
        vs.monitor.repaint()

        vid_direct_manip_ok = False
        if vs.monitor._drawn_pips and vs.monitor._drawn_subs:
            _p_obj, p_rect = vs.monitor._drawn_pips[-1]
            dest_r = vs.monitor._last_dest
            # 1) Drag PiP body to upper-left quadrant
            p_center = p_rect.center().toPoint()
            p_target = QtCore.QPoint(int(dest_r.left() + dest_r.width() * 0.28), int(dest_r.top() + dest_r.height() * 0.32))
            QtWidgets.QApplication.sendEvent(
                vs.monitor,
                QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, p_center, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier),
            )
            QtWidgets.QApplication.sendEvent(
                vs.monitor,
                QtGui.QMouseEvent(QtCore.QEvent.MouseMove, p_target, QtCore.Qt.NoButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier),
            )
            QtWidgets.QApplication.sendEvent(
                vs.monitor,
                QtGui.QMouseEvent(QtCore.QEvent.MouseButtonRelease, p_target, QtCore.Qt.LeftButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier),
            )
            vs.monitor.repaint()
            # 2) Drag PiP bottom-right corner grip to resize larger
            _p_obj2, p_rect2 = vs.monitor._drawn_pips[-1]
            br_pt = p_rect2.bottomRight().toPoint()
            br_out = QtCore.QPoint(br_pt.x() + int(dest_r.width() * 0.12), br_pt.y() + int(dest_r.height() * 0.10))
            QtWidgets.QApplication.sendEvent(
                vs.monitor,
                QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, br_pt, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier),
            )
            QtWidgets.QApplication.sendEvent(
                vs.monitor,
                QtGui.QMouseEvent(QtCore.QEvent.MouseMove, br_out, QtCore.Qt.NoButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier),
            )
            QtWidgets.QApplication.sendEvent(
                vs.monitor,
                QtGui.QMouseEvent(QtCore.QEvent.MouseButtonRelease, br_out, QtCore.Qt.LeftButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier),
            )
            vs.monitor.repaint()
            # 3) Drag T1 Subtitle pill to upper third
            _s_obj, s_rect = vs.monitor._drawn_subs[-1]
            s_center = s_rect.center().toPoint()
            s_target = QtCore.QPoint(int(dest_r.left() + dest_r.width() * 0.60), int(dest_r.top() + dest_r.height() * 0.24))
            QtWidgets.QApplication.sendEvent(
                vs.monitor,
                QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, s_center, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier),
            )
            QtWidgets.QApplication.sendEvent(
                vs.monitor,
                QtGui.QMouseEvent(QtCore.QEvent.MouseMove, s_target, QtCore.Qt.NoButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier),
            )
            QtWidgets.QApplication.sendEvent(
                vs.monitor,
                QtGui.QMouseEvent(QtCore.QEvent.MouseButtonRelease, s_target, QtCore.Qt.LeftButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier),
            )
            sub_png_custom = vs.engine.render_t1_subtitle_png(t1_m, 640, 360)
            if sub_png_custom:
                extra_tmp.append(sub_png_custom)
            vid_direct_manip_ok = bool(
                pip_m.custom_x is not None
                and abs(pip_m.custom_x - 0.28) < 0.08
                and pip_m.scale_pct > 32
                and t1_m.sub_custom_y is not None
                and abs(t1_m.sub_custom_y - 0.24) < 0.08
                and sub_png_custom
                and os.path.exists(sub_png_custom)
            )

        # (W5) Social / Webtoon Canvas Presets + 3x3 9-Grid & Webtoon Long-Strip Slicer Export
        win.top_bar._switch_mode_ui("draw")
        new_dlg = MRNewCanvasDialog(lang="zh", parent=win)
        # Index 3 = Xiaohongshu 1620x2160, Index 4 = Webtoon 1080x3840
        new_dlg.radios[3][0].setChecked(True)
        xhs_wh = new_dlg.selected_dimensions()
        new_dlg.radios[4][0].setChecked(True)
        wt_wh = new_dlg.selected_dimensions()
        new_dlg.spin_w.setValue(1440)
        new_dlg.spin_h.setValue(2560)
        custom_wh = new_dlg.selected_dimensions()
        new_dlg.close()

        slice_dlg = MRSlicerExportDialog(win.document.composite_image.copy(), lang="zh", parent=win)
        slice_dlg.show()
        v5_slicer_zh_png = os.path.join(verify_dir, "mr_v5_slicer_newcanvas_zh.png")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(30)
        slice_dlg.grab().save(v5_slicer_zh_png)
        slice_dlg.close()

        slice_tmp_dir = os.path.join(verify_dir, "_tmp_slices_v5")
        grid9_files = slice_qimage_to_folder(win.document.composite_image, slice_tmp_dir, prefix="grid9", mode="grid_3x3", fmt="PNG")
        wt_src = QtGui.QImage(1080, 3840, QtGui.QImage.Format_RGB32)
        wt_src.fill(QtGui.QColor("#F4F7FC"))
        wt_files = slice_qimage_to_folder(wt_src, slice_tmp_dir, prefix="webtoon", mode="webtoon_v", slice_height=1600, fmt="JPG")
        grid9_area = sum(QtGui.QImage(fp).width() * QtGui.QImage(fp).height() for fp in grid9_files)
        wt_heights = [QtGui.QImage(fp).height() for fp in wt_files]
        slicer_presets_ok = bool(
            xhs_wh == (1620, 2160)
            and wt_wh == (1080, 3840)
            and custom_wh == (1440, 2560)
            and len(grid9_files) == 9
            and grid9_area == (win.document.width * win.document.height)
            and len(wt_files) == 3
            and sum(wt_heights) == 3840
        )
        for fp in (*grid9_files, *wt_files):
            try:
                if os.path.exists(fp):
                    os.remove(fp)
            except OSError:
                pass
        try:
            if os.path.isdir(slice_tmp_dir):
                os.rmdir(slice_tmp_dir)
        except OSError:
            pass
        win.document.modified = False
        rs.session.modified = False
        vs.modified = False

        # ==============================================================================================
        # v6 Pro Creative Ceiling Suite Verification (Magic Wand + Expand/Shrink, Re-Editable Vector
        # Speech Bubbles + System Fonts, Live Ctrl+U Layer HSL/Colorize, Multi-Core C Bloom & Halation,
        # and Video Frosted-Glass Blur Aspect Backdrop + BGM Voice Auto-Ducking!)
        # ==============================================================================================

        # (V6-1) Magic Wand Smart Selection ('W', Composite Visible Reference) + Expand (+2px) / Shrink (-2px)
        win.top_bar._switch_mode_ui("draw")
        win.apply_language("zh")
        win._new_default_canvas(1500, 2100)
        win.canvas.fit_to_view()
        ink_l = win.document.layers[-1]  # Lineart layer on top
        p_w = QtGui.QPainter(ink_l.image)
        p_w.setPen(QtGui.QPen(QtGui.QColor("#141518"), 12.0, QtCore.Qt.SolidLine, QtCore.Qt.SquareCap, QtCore.Qt.MiterJoin))
        p_w.setBrush(QtCore.Qt.NoBrush)
        p_w.drawRect(360, 420, 520, 440)
        p_w.end()
        win.document.recomposite_all()

        # Switch active layer to Base_Color below Lineart and run composite-referencing Magic Wand inside frame!
        win.document.set_active_index(1)
        win.select_tool("wand")
        wand_hit = win.canvas.magic_wand_select_at(620, 640)
        br_w0 = win.canvas.selection_path.boundingRect()
        wand_bounded_ok = (
            wand_hit
            and win.canvas.has_selection()
            and 350 <= br_w0.left() <= 380
            and 860 <= br_w0.right() <= 895
            and not win.canvas.selection_path.contains(QtCore.QPointF(80.0, 80.0))
        )
        win.canvas.modify_selection_radius(2)
        br_exp = win.canvas.selection_path.boundingRect()
        win.canvas.modify_selection_radius(-4)
        br_shr = win.canvas.selection_path.boundingRect()
        wand_expand_shrink_ok = bool(
            wand_bounded_ok
            and br_exp.width() >= br_w0.width() + 3.0
            and br_shr.width() <= br_exp.width() - 6.0
        )

        # (V6-2) Re-Editable Non-Destructive Vector Speech Bubble + System Fonts + .mrp Metadata Persistence
        b_pt = QtCore.QPointF(1080.0, 520.0)
        b_dlg1 = MRSpeechBubbleDialog(lang="zh", default_color="#141518", parent=win)
        b_dlg1.edit_text.setPlainText("初版台词\n可重编辑")
        b_dlg1.cmb_font.setCurrentFont(QtGui.QFont("SimHei"))
        b_lyr = win.document.add_layer("ink", name="台词气泡_Editable")
        b_lyr.image = b_dlg1.build_for_canvas(win.document.width, win.document.height, b_pt)
        b_lyr.bubble_meta = b_dlg1.export_bubble_meta(b_pt)
        b_dlg1.close()
        win.document.recomposite_all()

        mrp_bubble_tmp = os.path.join(verify_dir, "_tmp_editable_bubble.mrp")
        extra_tmp.append(mrp_bubble_tmp)
        win.document.save_project(mrp_bubble_tmp)
        reloaded_b_doc = MRDocument.load_file(mrp_bubble_tmp)
        win._bind_document(reloaded_b_doc)
        found_b_lyr = win._find_editable_bubble_layer_at(b_pt)
        editable_bubble_ok = False
        if found_b_lyr is not None and isinstance(found_b_lyr.bubble_meta, dict):
            b_dlg2 = MRSpeechBubbleDialog(lang="zh", initial_meta=found_b_lyr.bubble_meta, parent=win)
            prefill_ok = ("初版台词" in b_dlg2.edit_text.toPlainText())
            b_dlg2.edit_text.setPlainText("决战开幕！\n无损改字")
            b_dlg2.cmb_style.setCurrentIndex(1)  # Action Shout Burst
            win.document.push_undo(found_b_lyr)
            found_b_lyr.image = b_dlg2.build_for_canvas(win.document.width, win.document.height, b_pt)
            found_b_lyr.bubble_meta = b_dlg2.export_bubble_meta(b_pt)
            b_dlg2.close()
            win.document.recomposite_all()
            editable_bubble_ok = bool(
                prefill_ok
                and found_b_lyr.bubble_meta.get("style") == "shout"
                and "无损改字" in found_b_lyr.bubble_meta.get("text", "")
            )

        # (V6-3) Live Ctrl+U Layer Hue / Saturation / Lightness / Colorize (Multi-Core C + COW Undo)
        win.document.set_active_index(1)
        win.canvas.wand_layer_only = False
        win.tool_rail.set_active_tool("wand", wand_layer=False)
        win.canvas.magic_wand_select_at(620, 640)
        base_hsl_lyr = win.document.active_layer()
        p_fill_w = QtGui.QPainter(base_hsl_lyr.image)
        p_fill_w.fillPath(win.canvas.selection_path, QtGui.QColor("#E02838"))
        p_fill_w.end()
        win.document.recomposite_all()
        win.canvas.clear_selection()

        hsl_dlg = MRLayerHSLDialog(win.document, base_hsl_lyr, lang="zh", parent=win)
        hsl_dlg.sld_hue.setValue(125)
        hsl_dlg.sld_sat.setValue(15)
        live_c = QtGui.QColor.fromRgba(base_hsl_lyr.image.pixel(620, 640))
        live_shifted_green = (live_c.green() > 150 and live_c.red() < 90)

        # Capture bilingual Drawing v6 UI screenshots showing Magic Wand, 扩边+2/缩边-2, 💬 Bubble badge & Ctrl+U live preview
        win.canvas.magic_wand_select_at(620, 640)
        win.toast_lbl.hide()
        hsl_dlg.show()
        v6_draw_zh_png = os.path.join(verify_dir, "mr_v6_draw_wand_hsl_zh.png")
        v6_draw_en_png = os.path.join(verify_dir, "mr_v6_draw_wand_hsl_en.png")
        v6_ctrl_u_png = os.path.join(verify_dir, "mr_v6_ctrl_u_hsl_zh.png")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(30)
        win.grab().save(v6_draw_zh_png)
        hsl_dlg.grab().save(v6_ctrl_u_png)
        hsl_dlg.commit_and_accept()

        win.apply_language("en")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(30)
        win.grab().save(v6_draw_en_png)
        win.apply_language("zh")

        win.do_undo()
        undone_c = QtGui.QColor.fromRgba(win.document.active_layer().image.pixel(620, 640))
        hsl_undo_red = (undone_c.red() > 180 and undone_c.green() < 80)
        win.do_redo()
        redone_c = QtGui.QColor.fromRgba(win.document.active_layer().image.pixel(620, 640))

        # Test Colorize monochrome tinting on dark lineart pixel
        ink_sample = QtGui.QImage(64, 64, QtGui.QImage.Format_ARGB32_Premultiplied)
        ink_sample.fill(QtGui.QColor(48, 48, 48, 255))
        tinted_ink = apply_layer_hsl_qimage(ink_sample, hue_deg=212.0, sat_pct=40, lum_pct=15, colorize=True)
        tc = QtGui.QColor.fromRgba(tinted_ink.pixel(32, 32))
        colorize_blue_ok = (tc.blue() > tc.red() + 35)
        ctrl_u_hsl_ok = bool(live_shifted_green and hsl_undo_red and redone_c.green() > 150 and colorize_blue_ok)

        # (V6-4) Multi-Core Native C Dreamy Bloom (Pro-Mist Glow) & Analog Film Red Halation in Retouch
        bh_src = QtGui.QImage(320, 240, QtGui.QImage.Format_ARGB32)
        bh_src.fill(QtGui.QColor(16, 20, 28))
        p_bh = QtGui.QPainter(bh_src)
        p_bh.fillRect(130, 90, 60, 60, QtGui.QColor(252, 252, 252))
        p_bh.end()
        rp_bh = _RP()
        rp_bh.bloom = 72
        rp_bh.halation = 85
        bh_out = _apply_rp(bh_src, rp_bh)
        rim_px = QtGui.QColor.fromRgba(bh_out.pixel(123, 120))
        far_px = QtGui.QColor.fromRgba(bh_out.pixel(12, 12))
        bloom_halation_ok = bool(
            rim_px.red() > 52
            and rim_px.red() > rim_px.blue() + 10
            and far_px.red() < 32
        )

        # (V6-5) Video Frosted-Glass Blur Aspect Backdrop + BGM Voice Auto-Ducking (sidechaincompress)
        win.top_bar._switch_mode_ui("video")
        vs.clear_timeline()
        # Vertical 600x900 colorful manga poster rendered into 16:9 (640x360) with Frosted-Glass Blur Backdrop!
        v_poster = QtGui.QImage(600, 900, QtGui.QImage.Format_RGB32)
        v_poster.fill(QtGui.QColor("#228BE6"))
        p_vp = QtGui.QPainter(v_poster)
        p_vp.fillRect(40, 80, 520, 740, QtGui.QColor("#FF922B"))
        p_vp.end()
        c_poster = vs.engine.create_clip_from_qimage(v_poster, title="Vertical_Manga_Art", duration=1.4)
        c_poster.motion = "zoom_in"
        vs.add_clip(c_poster)
        vs.cmb_res.setCurrentIndex(1)  # 1920x1080 (16:9)
        vs.cmb_bg_fill.setCurrentIndex(1)  # Frosted-Glass Blur Backdrop
        vs.chk_bgm_duck.setChecked(True)
        vs.tabs.setCurrentIndex(3)  # Audio & Export tab
        vs._sync_all_views()
        win.toast_lbl.hide()
        v6_vid_zh_png = os.path.join(verify_dir, "mr_v6_video_blur_duck_zh.png")
        for _ in range(3):
            QtWidgets.QApplication.processEvents()
            QtCore.QThread.msleep(30)
        win.grab().save(v6_vid_zh_png)

        blur_mp4 = os.path.join(verify_dir, "_tmp_frosted_blur_16x9.mp4")
        extra_tmp.append(blur_mp4)
        blur_exp_ok = vs.engine.export_timeline(
            [c_poster], blur_mp4, target_w=640, target_h=360, fps=24, bitrate="3M", bg_fill="blur"
        )
        wing_colored_ok = False
        if blur_exp_ok and os.path.exists(blur_mp4):
            efrm = vs.engine.extract_frame_qimage(blur_mp4, 0.4, max_w=640)
            if not efrm.isNull():
                w_col = QtGui.QColor.fromRgba(efrm.pixel(42, efrm.height() // 2))
                # Left frosted sidebar wing (outside center vertical poster) must carry warm/blue blurred glow, NOT #10131A black!
                wing_colored_ok = (max(w_col.red(), w_col.green(), w_col.blue()) > 55)

        # Synthesize a real 1.8s talking-voice video clip + BGM and test sidechaincompress Auto-Ducking!
        voice_wav = os.path.join(verify_dir, "_tmp_voice_burst.wav")
        voice_mp4 = os.path.join(verify_dir, "_tmp_voice_clip.mp4")
        duck_out_mp4 = os.path.join(verify_dir, "_tmp_ducked_master.mp4")
        extra_tmp.extend([voice_wav, voice_mp4, duck_out_mp4])
        sr_v = 22050
        n_v = int(sr_v * 1.8)
        vpcm = bytearray(n_v * 2)
        for vi in range(n_v):
            tv = vi / float(sr_v)
            amp = 24000.0 if (0.45 <= tv <= 1.35) else 0.0
            _struct.pack_into("<h", vpcm, vi * 2, int(amp * _math.sin(2.0 * _math.pi * 440.0 * tv)))
        with _wave.open(voice_wav, "wb") as wfv:
            wfv.setnchannels(1)
            wfv.setsampwidth(2)
            wfv.setframerate(sr_v)
            wfv.writeframes(bytes(vpcm))
        from .video_engine import CREATE_NO_WINDOW as _CNW, FFMPEG_BIN as _FFB
        import subprocess as _subp
        _subp.run(
            [
                _FFB, "-y", "-loop", "1", "-t", "1.8", "-i", drop_png,
                "-i", voice_wav, "-vf", "scale=320:240,format=yuv420p",
                "-c:v", "libopenh264", "-c:a", "aac", "-shortest", voice_mp4,
            ],
            capture_output=True, creationflags=_CNW, check=True,
        )
        v_voice_clip = vs.engine.probe_media(voice_mp4)
        vs.add_clip(v_voice_clip)
        duck_prev_wav = vs.engine.build_preview_audio_wav(
            [v_voice_clip], bgm_path=bgm_wav, bgm_volume=0.85, bgm_auto_duck=True
        )
        if duck_prev_wav:
            extra_tmp.append(duck_prev_wav)
        duck_exp_ok = vs.engine.export_timeline(
            [v_voice_clip], duck_out_mp4, target_w=320, target_h=240, fps=24,
            bgm_path=bgm_wav, bgm_volume=0.85, bgm_auto_duck=True, bg_fill="blur",
        )
        vid_blur_and_duck_ok = bool(
            blur_exp_ok
            and wing_colored_ok
            and duck_prev_wav
            and os.path.exists(duck_prev_wav)
            and os.path.getsize(duck_prev_wav) > 30000
            and duck_exp_ok
            and os.path.exists(duck_out_mp4)
            and os.path.getsize(duck_out_mp4) > 4000
        )

        win.document.modified = False
        rs.session.modified = False
        vs.modified = False

        # Clean up temporary test media files automatically so zero test media clutter remains!
        rs.session.clear_image()
        for tmp_f in (out_mp4, out_gif, out_trim, bgm_wav, srt_path, mrv_path, mrp_test, ret_export_png, *extra_tmp):
            try:
                if os.path.exists(tmp_f):
                    os.remove(tmp_f)
            except OSError:
                pass

        # Audit EVERY loaded DLL in this live MR.exe process via Win32 PSAPI to guarantee 100% standalone portability!
        loaded_dlls = []
        krita_dlls_loaded = []
        try:
            k32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi.EnumProcessModules.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
            psapi.EnumProcessModules.restype = ctypes.c_int
            psapi.GetModuleFileNameExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
            psapi.GetModuleFileNameExW.restype = ctypes.c_uint32
            hproc = k32.GetCurrentProcess()
            arr = (ctypes.c_void_p * 512)()
            needed_b = ctypes.c_uint32(0)
            if psapi.EnumProcessModules(hproc, ctypes.byref(arr), ctypes.sizeof(arr), ctypes.byref(needed_b)):
                cnt_m = min(512, needed_b.value // ctypes.sizeof(ctypes.c_void_p))
                buf = ctypes.create_unicode_buffer(1024)
                for mi in range(cnt_m):
                    if psapi.GetModuleFileNameExW(hproc, ctypes.c_void_p(arr[mi]), buf, 1024):
                        mp = buf.value
                        loaded_dlls.append(mp)
                        if "krita" in mp.lower():
                            krita_dlls_loaded.append(mp)
        except Exception:
            pass
        app_root_norm = os.path.normcase(os.path.abspath(win.app_dir))
        py_in_bundle = any("python313.dll" in m.lower() and os.path.normcase(m).startswith(app_root_norm) for m in loaded_dlls)
        qt_in_bundle = any("qt5core.dll" in m.lower() and os.path.normcase(m).startswith(app_root_norm) for m in loaded_dlls)
        dsp_in_bundle = any("mr_retouch_dsp_v8.dll" in m.lower() and os.path.normcase(m).startswith(app_root_norm) for m in loaded_dlls)
        from .video_engine import FFMPEG_BIN, FFPROBE_BIN
        ffmpeg_in_bundle = (
            os.path.normcase(os.path.abspath(FFMPEG_BIN)).startswith(app_root_norm)
            and os.path.normcase(os.path.abspath(FFPROBE_BIN)).startswith(app_root_norm)
            and os.path.exists(FFMPEG_BIN)
            and os.path.exists(FFPROBE_BIN)
        )
        standalone_portable_ok = bool(
            len(krita_dlls_loaded) == 0
            and py_in_bundle
            and qt_in_bundle
            and dsp_in_bundle
            and ffmpeg_in_bundle
        )

        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "ok": True,
                    "exe_process": os.path.basename(sys.executable),
                    "krita_loaded": "krita" in sys.modules,
                    "standalone_zero_krita_dlls_ok": standalone_portable_ok,
                    "krita_dlls_loaded": krita_dlls_loaded,
                    "runtime_py_bundled": py_in_bundle,
                    "runtime_qt_bundled": qt_in_bundle,
                    "runtime_dsp_v8_bundled": dsp_in_bundle,
                    "runtime_dsp_parallel_workers": ncpu_workers,
                    "runtime_ffmpeg_bundled": ffmpeg_in_bundle,
                    "solo_vis": solo_vis,
                    "all_vis": all_vis,
                    "combined_ok": combined_ok,
                    "undo_ok": undo_ok,
                    "mrp_roundtrip_ok": mrp_ok,
                    "native_retouch_dsp_loaded": native_dsp_ok,
                    "retouch_spot_heal_ok": spot_heal_ok,
                    "retouch_histogram_ok": hist_ok,
                    "retouch_crop_undo_ok": retouch_crop_undo_ok,
                    "retouch_export_ok": ret_export_ok,
                    "retouch_to_draw_bridge_ok": bridge_draw_ok,
                    "in_video_draw_ok": in_video_draw_ok,
                    "in_video_retouch_ok": in_video_retouch_ok,
                    "dynamic_link_draw_roundtrip_ok": link_draw_roundtrip_ok,
                    "dynamic_link_retouch_roundtrip_ok": link_ret_roundtrip_ok,
                    "retouch_ui_zh_saved": os.path.exists(ret_zh_png),
                    "retouch_curves_saved": os.path.exists(ret_curves_png),
                    "retouch_ui_en_saved": os.path.exists(ret_en_png),
                    "video_clips_count": len(vs.clips),
                    "pip_overlays_count": len(vs.pip_overlays),
                    "waveform_generated": waveform_ok,
                    "video_split_undo_redo_ok": bool(split_ok and vid_undo_ok and vid_redo_ok),
                    "srt_roundtrip_ok": bool(srt_exp_ok and srt_matched >= 1),
                    "mrv_roundtrip_ok": bool(mrv_save_ok and mrv_load_ok),
                    "mp4_pro_multitrack_ok": mp4_size_ok,
                    "gif_export_ok": gif_size_ok,
                    "lossless_trim_ok": trim_size_ok,
                    "splash_saved": os.path.exists(splash_png),
                    "zh_saved": os.path.exists(zh_png),
                    "en_saved": os.path.exists(en_png),
                    "video_ui_zh_saved": os.path.exists(vid_zh_png),
                    "video_ui_edit_saved": os.path.exists(vid_edit_zh_png),
                    "video_ui_en_saved": os.path.exists(vid_en_png),
                    "manga_halftone_tone_brush_ok": tone_ok,
                    "manga_lineart_extract_ok": lineart_ok,
                    "manga_speech_bubble_ok": bubble_ok,
                    "manga_focus_lines_ok": focus_ok,
                    "ref_pinboard_empty_and_eyedropper_ok": ref_pin_ok,
                    "autosave_draft_ok": bool(autosave_ok),
                    "recent_menu_ok": recent_menu_ok,
                    "retouch_smart_cutout_sticker_ok": cutout_ok,
                    "retouch_radial_local_mask_ok": local_mask_ok,
                    "retouch_3way_color_wheels_ok": wheels_3way_ok,
                    "retouch_ps_selective_color_ok": selective_color_ok,
                    "retouch_cube_3d_lut_roundtrip_ok": cube_lut_ok,
                    "retouch_user_preset_save_load_del_ok": user_preset_ok,
                    "retouch_luminosity_range_mask_ok": luma_mask_ok,
                    "retouch_eyedropper_color_range_mask_ok": color_range_mask_ok,
                    "retouch_red_mask_preview_clean_export_ok": red_mask_preview_ok,
                    "retouch_brush_mask_local_sharpen_bokeh_ok": brush_mask_local_ok,
                    "retouch_100pct_zoom_and_clipping_warn_ok": zoom_and_clip_ok,
                    "retouch_snapshots_and_auto_light_ok": snaps_and_auto_ok,
                    "retouch_2x_hd_upscale_ok": upscale_2x_ok,
                    "retouch_multi_mask_layers_ok": multi_mask_ok,
                    "retouch_straighten_perspective_ok": straighten_persp_ok,
                    "retouch_magic_object_inpaint_ok": magic_inpaint_ok,
                    "retouch_framed_watermark_export_ok": framed_export_ok,
                    "video_sync_audio_preview_wav_ok": sync_audio_ok,
                    "video_timeline_edge_trim_reorder_ok": timeline_edit_v6_ok,
                    "video_t1_subtitles_and_custom_kf_ok": mrv_onion_ok,
                    "video_shared_retouch_preset_and_lut_ok": vid_shared_lut_ok,
                    "v6_screenshots_saved": os.path.exists(ret_v6_zh_png) and os.path.exists(vid_v6_zh_png) and os.path.exists(vid_v6_en_png),
                    "retouch_brushmask_screenshots_saved": os.path.exists(ret_brushmask_zh_png) and os.path.exists(ret_brushmask_en_png),
                    "retouch_grading_screenshots_saved": os.path.exists(ret_grade_zh_png) and os.path.exists(ret_grade_en_png),
                    "retouch_smartmask_screenshot_saved": os.path.exists(ret_smartmask_zh_png),
                    "retouch_async_batch_export_ok": batch_ok,
                    "video_lru_frame_cache_ok": lru_ok,
                    "video_onion_skin_cels_ok": onion_ok,
                    "video_mrv_onion_keyframe_roundtrip_ok": mrv_onion_ok,
                    "video_async_nonblocking_export_ok": async_export_ok,
                    "video_async_ui_ticks": ui_ticks,
                    "video_keyframe_pip_stage_ok": keyframe_pip_ok,
                    "video_keyframe_pip_error": pip_err,
                    "manga_ui_zh_saved": os.path.exists(manga_zh_png),
                    "manga_ui_en_saved": os.path.exists(manga_en_png),
                    "retouch_cutmask_saved": os.path.exists(ret_cut_zh_png) and os.path.exists(ret_cut_en_png),
                    "video_onion_saved": os.path.exists(vid_onion_zh_png) and os.path.exists(vid_onion_en_png),
                    "draw_canvas_rotation_ok": draw_rotation_ok,
                    "draw_symmetry_rulers_ok": draw_symmetry_ok,
                    "draw_selection_clip_invert_transform_ok": draw_selection_ok,
                    "draw_sym_sel_screenshots_saved": os.path.exists(draw_sym_sel_zh_png) and os.path.exists(draw_sym_sel_en_png),
                    "draw_perspective_and_shift_line_ok": draw_persp_shift_ok,
                    "draw_char_palette_and_psd_roundtrip_ok": bool(char_pal_ok and psd_roundtrip_ok),
                    "retouch_portrait_quick_and_defringe_ok": retouch_portrait_defringe_ok,
                    "retouch_camera_raw_dng_decode_ok": retouch_raw_dng_ok,
                    "video_audio_fade_speed_reverse_ok": video_audio_fade_ok,
                    "video_beats_and_styled_subtitles_ok": video_beats_styled_sub_ok,
                    "v3_screenshots_saved": (
                        os.path.exists(v3_draw_zh_png)
                        and os.path.exists(v3_draw_en_png)
                        and os.path.exists(v3_retouch_zh_png)
                        and os.path.exists(v3_video_zh_png)
                    ),
                    "perf_c_multicore_dsp_v8_ok": perf_c_multicore_ok,
                    "perf_cow_delta_undo_ok": perf_cow_undo_ok,
                    "perf_retouch_60fps_roi_mask_ok": perf_roi_mask_ok,
                    "perf_video_async_scrub_and_prewarm_ok": perf_video_async_ok,
                    "ux_slider_dblclick_reset_and_f1_ok": ux_slider_and_f1_ok,
                    "ux_spring_loaded_eraser_ok": ux_spring_eraser_ok,
                    "ux_unsaved_close_guard_ok": ux_close_guard_ok,
                    "v4_shortcuts_screenshot_saved": os.path.exists(v4_shortcuts_zh_png),
                    "workflow_clipboard_copy_cut_paste_ok": workflow_clipboard_ok,
                    "workflow_drag_drop_draw_and_video_ok": workflow_drag_drop_ok,
                    "draw_transform_rotate_liquify_layer_drag_ok": draw_tx_liq_reorder_ok,
                    "video_monitor_direct_pip_and_sub_drag_ok": vid_direct_manip_ok,
                    "export_social_presets_and_grid_webtoon_slicer_ok": slicer_presets_ok,
                    "v5_screenshots_saved": (
                        os.path.exists(v5_draw_tx_zh_png)
                        and os.path.exists(v5_draw_tx_en_png)
                        and os.path.exists(v5_slicer_zh_png)
                    ),
                    "draw_magic_wand_and_expand_shrink_ok": wand_expand_shrink_ok,
                    "draw_editable_vector_bubble_and_fonts_ok": editable_bubble_ok,
                    "draw_ctrl_u_live_layer_hsl_colorize_ok": ctrl_u_hsl_ok,
                    "retouch_c_bloom_and_halation_ok": bloom_halation_ok,
                    "video_frosted_blur_backdrop_and_bgm_ducking_ok": vid_blur_and_duck_ok,
                    "v6_pro_screenshots_saved": (
                        os.path.exists(v6_draw_zh_png)
                        and os.path.exists(v6_draw_en_png)
                        and os.path.exists(v6_vid_zh_png)
                    ),
                },
                f,
                indent=2,
            )
        win.close()
        QtCore.QTimer.singleShot(50, QtWidgets.QApplication.instance().quit)
    except Exception as e:
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump({"ok": False, "error": str(e), "traceback": traceback.format_exc()}, f, indent=2)
        QtWidgets.QApplication.instance().quit()


def _run_retouch_job(win, splash, job_path):
    """Drives MR's real Retouch Studio & native C v3 DSP from a JSON recipe, exporting full-res output & split compare."""
    report_path = job_path + ".result.json"
    try:
        with open(job_path, "r", encoding="utf-8") as f:
            job = json.load(f)
        splash.close()
        win.show()
        win.resize(1440, 900)
        win.apply_language("zh")
        win.top_bar._switch_mode_ui("retouch")
        rs = win.retouch_studio

        in_img = QtGui.QImage(job["input_path"])
        if in_img.isNull():
            raise RuntimeError(f"Failed to load input image: {job['input_path']}")
        rs.load_external_image(in_img, os.path.basename(job["input_path"]))

        # Optional local retouch strokes (e.g., Spot Heal stray specks)
        for st in job.get("brush_strokes", []):
            tool = st["tool"]
            p0 = QtCore.QPointF(*st["p0"])
            p1 = QtCore.QPointF(*st["p1"])
            rs.session.begin_brush_stroke(tool)
            rs.session.apply_brush_segment(
                tool, p0, p1, radius=float(st.get("radius", 32.0)), strength=float(st.get("strength", 0.92))
            )
            rs.session.finish_brush_stroke(tool)

        # Apply full parametric recipe (Light, Curves, 3-Way Wheels, PS Selective Color, HSL, FX, Local Mask)
        p = rs.session.params
        p.load_from_dict(job.get("params", {}))
        for m_attr in (
            "mask_type", "mask_p0", "mask_p1", "mask_lum_min", "mask_lum_max",
            "mask_color_rgb", "mask_color_tol", "mask_feather", "mask_invert",
            "mask_exp", "mask_cont", "mask_sat", "mask_temp", "mask_hue",
            "mask_clarity", "mask_sharpen", "mask_blur",
        ):
            if m_attr in job.get("params", {}):
                val = job["params"][m_attr]
                setattr(p, m_attr, tuple(val) if isinstance(val, list) else val)

        rs._sync_inspector_from_params()
        rs.session.develop(fast_preview=False)

        # Export full-resolution lossless PNG & 98% JPG
        full_out = rs.session.develop_full_for_export()
        out_png = job.get("output_png")
        out_jpg = job.get("output_jpg")
        if out_png:
            os.makedirs(os.path.dirname(out_png), exist_ok=True)
            full_out.save(out_png, "PNG")
        if out_jpg:
            os.makedirs(os.path.dirname(out_jpg), exist_ok=True)
            rgb = QtGui.QImage(full_out.size(), QtGui.QImage.Format_RGB32)
            rgb.fill(QtGui.QColor(255, 255, 255))
            qp = QtGui.QPainter(rgb)
            qp.drawImage(0, 0, full_out)
            qp.end()
            rgb.save(out_jpg, "JPG", 98)

        # Optionally save reusable custom preset & .cube 3D LUT
        if job.get("save_preset_name"):
            from .retouch_engine import save_user_retouch_preset
            save_user_retouch_preset(job["save_preset_name"], p)
            rs._refresh_user_presets_combo()
        if job.get("output_cube"):
            from .retouch_engine import export_params_as_cube_lut
            export_params_as_cube_lut(p, job["output_cube"], lut_size=17, title=job.get("cube_title", "MR_Autumn_Maple"))

        # Capture live MR Retouch Studio Split Before/After UI screenshot
        if job.get("ui_screenshot"):
            rs.tabs.setCurrentIndex(int(job.get("screenshot_tab", 2)))
            rs.btn_split_cmp.setChecked(True)
            rs.canvas.split_ratio = 0.48
            rs.canvas.fit_to_view()
            win.toast_lbl.hide()
            for _ in range(4):
                QtWidgets.QApplication.processEvents()
                QtCore.QThread.msleep(60)
            win.grab().save(job["ui_screenshot"])

        with open(report_path, "w", encoding="utf-8") as f:
            json.dump({
                "ok": True,
                "width": full_out.width(),
                "height": full_out.height(),
                "output_png": out_png,
                "output_jpg": out_jpg,
                "output_cube": job.get("output_cube"),
                "ui_screenshot": job.get("ui_screenshot"),
            }, f, indent=2, ensure_ascii=False)
        win.close()
        QtCore.QTimer.singleShot(50, QtWidgets.QApplication.instance().quit)
    except Exception as exc:
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump({"ok": False, "error": str(exc), "traceback": traceback.format_exc()}, f, indent=2)
        QtWidgets.QApplication.instance().quit()


def run(app_dir=None, argv=None):
    argv = argv if argv is not None else sys.argv
    if app_dir is None:
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MR.MangaRenderStudio.2.0")
        except Exception:
            pass

    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)

    app = QtWidgets.QApplication(argv)
    app.setStyle("Fusion")
    ui_font = QtGui.QFont("Microsoft YaHei UI", 9)
    ui_font.setStyleStrategy(QtGui.QFont.PreferAntialias)
    app.setFont(ui_font)
    app.setApplicationName("MR")
    app.setApplicationDisplayName("MR")

    splash = MRMinimalSplash()
    splash.show()
    app.processEvents()

    win = MRMainWindow(app_dir)

    verify_dir = None
    retouch_job = None
    open_file_arg = None
    for a in argv[1:]:
        if a.startswith("--verify="):
            verify_dir = a.split("=", 1)[1]
        elif a.startswith("--retouch-job="):
            retouch_job = a.split("=", 1)[1]
        elif not a.startswith("-") and os.path.exists(a):
            open_file_arg = a

    if open_file_arg:
        try:
            win._bind_document(MRDocument.load_file(open_file_arg))
        except Exception:
            pass

    if verify_dir:
        win._skip_close_prompt = True
        QtCore.QTimer.singleShot(250, lambda: _run_automated_verify(win, splash, verify_dir))
    elif retouch_job:
        win._skip_close_prompt = True
        QtCore.QTimer.singleShot(200, lambda: _run_retouch_job(win, splash, retouch_job))
    else:
        def _reveal():
            win.show()
            win.raise_()
            win.activateWindow()
            win.canvas.fit_to_view()

        QtCore.QTimer.singleShot(680, lambda: splash.fade_and_close(on_done=_reveal))

    return app.exec_()
