from collections import OrderedDict
import os
import tempfile
import threading
from PyQt5 import QtCore, QtGui


class MRFrameLRUCache:
    """Thread-safe RAM LRU cache for decoded video frames & images so timeline scrubbing runs in <0.01ms."""

    def __init__(self, max_entries=160):
        self.max_entries = int(max_entries)
        self._cache = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _make_key(path, timestamp_sec, max_w):
        try:
            mt = round(os.path.getmtime(path), 2)
        except OSError:
            mt = 0.0
        # Quantize video timestamps to 0.08s (~12.5fps scrub grid) for high hit rate
        q_t = round(float(timestamp_sec) * 12.5) / 12.5
        return (path, mt, q_t, int(max_w or 0))

    def get(self, path, timestamp_sec, max_w):
        key = self._make_key(path, timestamp_sec, max_w)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        return None

    def put(self, path, timestamp_sec, max_w, qimg):
        if qimg is None or qimg.isNull():
            return
        key = self._make_key(path, timestamp_sec, max_w)
        stored = qimg.copy()
        with self._lock:
            self._cache[key] = stored
            self._cache.move_to_end(key)
            while len(self._cache) > self.max_entries:
                self._cache.popitem(last=False)

    def invalidate_path(self, path):
        with self._lock:
            stale = [k for k in self._cache if k[0] == path]
            for k in stale:
                self._cache.pop(k, None)

    def clear(self):
        with self._lock:
            self._cache.clear()


GLOBAL_FRAME_CACHE = MRFrameLRUCache(max_entries=180)


class MRClipPrewarmThread(QtCore.QThread):
    """Background worker that silently pre-decodes scrub frames & audio waveform upon video import."""

    waveformReady = QtCore.pyqtSignal(str, QtGui.QImage)  # (clip_uid, waveform_qimg)

    def __init__(self, engine, clips, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.tasks = [
            (c.uid, c.source_path, c.is_image, c.source_duration, c.has_audio)
            for c in clips
        ]

    def run(self):
        for uid, path, is_img, dur, has_aud in self.tasks:
            if self.isInterruptionRequested() or not os.path.exists(path):
                return
            if has_aud:
                wf = self.engine.generate_audio_waveform_qimage(path, width=360, height=36, color="#49D8FF")
                if not wf.isNull():
                    self.waveformReady.emit(uid, wf)
            if is_img:
                self.engine.extract_frame_qimage(path, 0.0, max_w=960)
            else:
                # Pre-cache 10 evenly spaced scrub frames across the clip
                steps = min(10, max(3, int(dur * 2)))
                for i in range(steps):
                    if self.isInterruptionRequested():
                        return
                    t = (dur * i) / max(1, steps - 1)
                    self.engine.extract_frame_qimage(path, min(max(0.0, dur - 0.05), t), max_w=960)


class MRLatestScrubFrameWorker(QtCore.QThread):
    """Single-slot debounced async video frame decoder: always decodes ONLY the latest scrubbed
    timestamp (automatically dropping stale intermediate drag positions) so timeline dragging stays 60 FPS."""

    frameDecoded = QtCore.pyqtSignal(str, float, QtGui.QImage)

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self._cond = threading.Condition()
        self._pending = None  # (source_path, timestamp_sec, max_w)
        self._stop = False

    def request_frame(self, source_path, timestamp_sec, max_w=960):
        with self._cond:
            self._pending = (source_path, float(timestamp_sec), int(max_w))
            self._cond.notify()
        if not self.isRunning():
            self._stop = False
            self.start()

    def stop_worker(self):
        with self._cond:
            self._stop = True
            self._pending = None
            self._cond.notify_all()
        if self.isRunning():
            self.wait(3000)

    def run(self):
        while True:
            with self._cond:
                while not self._stop and self._pending is None:
                    self._cond.wait(timeout=0.5)
                if self._stop:
                    return
                task = self._pending
                self._pending = None
            if task is None:
                continue
            path, ts, mw = task
            if not path or not os.path.exists(path):
                continue
            qimg = self.engine.extract_frame_qimage(path, ts, max_w=mw)
            if qimg is not None and not qimg.isNull():
                self.frameDecoded.emit(path, ts, qimg)


class MRAudioPreviewWarmThread(QtCore.QThread):
    """Background pre-mixer for synchronized preview WAV so clicking Play starts in 0ms."""

    previewWavReady = QtCore.pyqtSignal(object, str)

    def __init__(self, engine, sig, clips, bgm_path, bgm_vol, bgm_fi, bgm_fo, bgm_auto_duck=False, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.sig = sig
        self.clips = [c.clone() for c in clips]
        self.bgm_path = bgm_path
        self.bgm_vol = float(bgm_vol)
        self.bgm_fi = float(bgm_fi)
        self.bgm_fo = float(bgm_fo)
        self.bgm_auto_duck = bool(bgm_auto_duck)

    def run(self):
        if self.isInterruptionRequested():
            return
        wav = self.engine.build_preview_audio_wav(
            self.clips, self.bgm_path, self.bgm_vol,
            bgm_fade_in=self.bgm_fi, bgm_fade_out=self.bgm_fo,
            bgm_auto_duck=self.bgm_auto_duck,
        )
        if wav and os.path.exists(wav) and not self.isInterruptionRequested():
            self.previewWavReady.emit(self.sig, wav)


class MRVideoExportThread(QtCore.QThread):
    """Non-blocking background video rendering worker so the user can keep drawing while exporting HD/4K MP4."""

    progressChanged = QtCore.pyqtSignal(int)
    exportFinished = QtCore.pyqtSignal(bool, str, str)  # (success, output_path, error_msg)

    def __init__(
        self,
        engine,
        clips,
        pip_overlays,
        output_path,
        target_w,
        target_h,
        fps,
        bitrate,
        bgm_path,
        bgm_volume,
        audio_denoise,
        audio_loudnorm,
        subtitle_segments=None,
        bgm_fade_in=0.0,
        bgm_fade_out=1.2,
        bgm_auto_duck=False,
        bg_fill="black",
        parent=None,
    ):
        super().__init__(parent)
        self.engine = engine
        # Deep-clone clip, PiP & T1 subtitle models on main thread so background render is 100% thread-isolated
        self.clips = [c.clone() for c in clips]
        self.pip_overlays = [p.clone() for p in (pip_overlays or [])]
        self.subtitle_segments = [s.clone() for s in (subtitle_segments or [])]
        self.output_path = output_path
        self.target_w = target_w
        self.target_h = target_h
        self.fps = fps
        self.bitrate = bitrate
        self.bgm_path = bgm_path
        self.bgm_volume = bgm_volume
        self.bgm_fade_in = float(bgm_fade_in)
        self.bgm_fade_out = float(bgm_fade_out)
        self.audio_denoise = audio_denoise
        self.audio_loudnorm = audio_loudnorm
        self.bgm_auto_duck = bool(bgm_auto_duck)
        self.bg_fill = bg_fill or "black"

    def run(self):
        try:
            ok = self.engine.export_timeline(
                self.clips,
                self.output_path,
                pip_overlays=self.pip_overlays,
                subtitle_segments=self.subtitle_segments,
                target_w=self.target_w,
                target_h=self.target_h,
                fps=self.fps,
                bitrate=self.bitrate,
                bgm_path=self.bgm_path,
                bgm_volume=self.bgm_volume,
                bgm_fade_in=self.bgm_fade_in,
                bgm_fade_out=self.bgm_fade_out,
                audio_denoise=self.audio_denoise,
                audio_loudnorm=self.audio_loudnorm,
                bgm_auto_duck=self.bgm_auto_duck,
                bg_fill=self.bg_fill,
                progress_cb=lambda pct: self.progressChanged.emit(int(pct)),
            )
            self.exportFinished.emit(bool(ok), self.output_path, "")
        except Exception as exc:
            self.exportFinished.emit(False, self.output_path, str(exc))


class MRBatchRetouchThread(QtCore.QThread):
    """Background multi-photo batch processor applying current RetouchParams (Preset, Curves, HSL, Beauty) to N files."""

    progressChanged = QtCore.pyqtSignal(int, int, str)  # (done_idx, total, current_filename)
    batchFinished = QtCore.pyqtSignal(int, str)         # (succeeded_count, out_folder)

    def __init__(self, file_paths, out_dir, retouch_params, out_ext=".jpg", parent=None):
        super().__init__(parent)
        self.file_paths = list(file_paths)
        self.out_dir = out_dir
        self.params = retouch_params.clone()
        self.out_ext = out_ext.lower()

    def run(self):
        from .retouch_engine import apply_retouch_params_to_qimage
        os.makedirs(self.out_dir, exist_ok=True)
        total = len(self.file_paths)
        done_ok = 0
        for idx, src_p in enumerate(self.file_paths):
            if self.isInterruptionRequested():
                break
            base_name = os.path.splitext(os.path.basename(src_p))[0]
            self.progressChanged.emit(idx + 1, total, os.path.basename(src_p))
            qimg = QtGui.QImage(src_p)
            if qimg.isNull():
                continue
            out_img = apply_retouch_params_to_qimage(qimg, self.params)
            dst_p = os.path.join(self.out_dir, f"{base_name}_MR{self.out_ext}")
            if self.out_ext in (".jpg", ".jpeg"):
                rgb = QtGui.QImage(out_img.size(), QtGui.QImage.Format_RGB32)
                rgb.fill(QtGui.QColor(255, 255, 255))
                p = QtGui.QPainter(rgb)
                p.drawImage(0, 0, out_img)
                p.end()
                if rgb.save(dst_p, "JPG", 95):
                    done_ok += 1
            elif self.out_ext == ".webp":
                if out_img.save(dst_p, "WEBP", 95):
                    done_ok += 1
            else:
                if out_img.save(dst_p, "PNG"):
                    done_ok += 1
        self.batchFinished.emit(done_ok, self.out_dir)


class MRAutoSaveManager:
    """Manages periodic silent draft auto-saving (.mrp & .mrv) and recent file history."""

    def __init__(self):
        self.autosave_dir = os.path.join(tempfile.gettempdir(), "mr_studio_autosave")
        os.makedirs(self.autosave_dir, exist_ok=True)

    @property
    def canvas_draft_path(self):
        return os.path.join(self.autosave_dir, "autosave_drawing_draft.mrp")

    @property
    def video_draft_path(self):
        return os.path.join(self.autosave_dir, "autosave_video_draft.mrv")

    def has_canvas_draft(self):
        return os.path.exists(self.canvas_draft_path) and os.path.getsize(self.canvas_draft_path) > 256

    def has_video_draft(self):
        return os.path.exists(self.video_draft_path) and os.path.getsize(self.video_draft_path) > 64

    def save_canvas_draft(self, mr_doc):
        if mr_doc is None or not mr_doc.modified:
            return False
        prev_path = mr_doc.file_path
        ok = mr_doc.save_project(self.canvas_draft_path)
        mr_doc.file_path = prev_path
        return ok
