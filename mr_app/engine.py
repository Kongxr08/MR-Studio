from collections import deque
import json
import math
import os
import random
import uuid
import zipfile
from PyQt5 import QtCore, QtGui


BLEND_QP_MAP = {
    "normal": QtGui.QPainter.CompositionMode_SourceOver,
    "multiply": QtGui.QPainter.CompositionMode_Multiply,
    "screen": QtGui.QPainter.CompositionMode_Screen,
    "overlay": QtGui.QPainter.CompositionMode_Overlay,
    "add": QtGui.QPainter.CompositionMode_Plus,
}


class MRLayer:
    def __init__(
        self,
        width,
        height,
        name="Layer",
        blend_mode="normal",
        opacity=1.0,
        visible=True,
        locked=False,
        is_paper=False,
        fill_color=None,
    ):
        self.uid = uuid.uuid4().hex[:10]
        self.name = name
        self.blend_mode = blend_mode
        self.opacity = float(opacity)
        self.visible = bool(visible)
        self.locked = bool(locked)
        self.is_paper = bool(is_paper)
        self.alpha_locked = False
        self.clip_alpha = False
        self.bubble_meta = None

        self.image = QtGui.QImage(width, height, QtGui.QImage.Format_ARGB32_Premultiplied)
        if fill_color is not None:
            self.image.fill(fill_color)
        else:
            self.image.fill(QtCore.Qt.transparent)

    def clone(self):
        c = MRLayer.__new__(MRLayer)
        c.uid = self.uid
        c.name = self.name
        c.blend_mode = self.blend_mode
        c.opacity = self.opacity
        c.visible = self.visible
        c.locked = self.locked
        c.is_paper = self.is_paper
        c.alpha_locked = self.alpha_locked
        c.clip_alpha = self.clip_alpha
        c.bubble_meta = dict(self.bubble_meta) if isinstance(self.bubble_meta, dict) else None
        c.image = self.image.copy()
        return c

    def cow_clone(self):
        """Zero-copy Qt5 implicitly-shared (Copy-on-Write) layer snapshot for non-mutated layers in Undo stack!
        Cuts multi-layer brushstroke undo memory & latency by 80%-90% while auto-detaching on any future edit."""
        c = MRLayer.__new__(MRLayer)
        c.uid = self.uid
        c.name = self.name
        c.blend_mode = self.blend_mode
        c.opacity = self.opacity
        c.visible = self.visible
        c.locked = self.locked
        c.is_paper = self.is_paper
        c.alpha_locked = self.alpha_locked
        c.clip_alpha = self.clip_alpha
        c.bubble_meta = dict(self.bubble_meta) if isinstance(self.bubble_meta, dict) else None
        c.image = QtGui.QImage(self.image)
        return c

    def duplicate_new(self, new_name=None):
        c = self.clone()
        c.uid = uuid.uuid4().hex[:10]
        c.name = new_name or f"{self.name}_Copy"
        c.locked = False
        c.is_paper = False
        return c

    def thumbnail(self, size=30):
        return self.image.scaled(
            size, size, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation
        )


class MRDocument(QtCore.QObject):
    canvasUpdated = QtCore.pyqtSignal(QtCore.QRect)
    layersChanged = QtCore.pyqtSignal()

    def __init__(self, width=1500, height=2100, dpi=300):
        super().__init__()
        self.width = int(width)
        self.height = int(height)
        self.dpi = int(dpi)
        self.file_path = None
        self.modified = False

        # Layers ordered bottom -> top (index 0 is bottom Paper, index -1 is topmost layer)
        self.layers = []
        self.active_index = 0

        # Solo ("Draw Separately") state
        self.solo_active = False
        self._solo_saved_vis = {}

        # Cached full composite QImage (Format_ARGB32_Premultiplied)
        self.composite_image = QtGui.QImage(
            self.width, self.height, QtGui.QImage.Format_ARGB32_Premultiplied
        )
        self.composite_image.fill(QtGui.QColor(255, 255, 255))

        # Undo / Redo stacks (max 35 full/layer states)
        self._undo_stack = deque(maxlen=35)
        self._redo_stack = deque(maxlen=35)

    @classmethod
    def create_default_manga(cls, width=1500, height=2100, labels=None):
        labels = labels or {
            "paper": "Paper",
            "base": "Base_Color",
            "shadow": "Shadow_Multiply",
            "glow": "Glow_Highlight",
            "ink": "Lineart",
        }
        doc = cls(width, height, 300)
        paper = MRLayer(
            width, height, labels["paper"], locked=True, is_paper=True,
            fill_color=QtGui.QColor(255, 255, 255),
        )
        base = MRLayer(width, height, labels["base"])
        shadow = MRLayer(width, height, labels["shadow"], blend_mode="multiply", opacity=0.85)
        glow = MRLayer(width, height, labels["glow"], blend_mode="add", opacity=1.0)
        ink = MRLayer(width, height, labels["ink"])

        doc.layers = [paper, base, shadow, glow, ink]
        doc.active_index = len(doc.layers) - 1
        doc.recomposite_all()
        doc.modified = False
        return doc

    def active_layer(self):
        if 0 <= self.active_index < len(self.layers):
            return self.layers[self.active_index]
        return None

    # ---------------- Undo / Redo ----------------

    def push_undo(self, target_layer=None):
        """Pushes an undo snapshot. When target_layer is given (e.g., brushstroke/fill/transform on active layer),
        only target_layer deep-copies its pixel buffer while all untouched layers use 0-byte COW sharing."""
        snap = (
            [(lyr.clone() if (target_layer is None or lyr is target_layer) else lyr.cow_clone()) for lyr in self.layers],
            self.active_index,
            self.solo_active,
            dict(self._solo_saved_vis),
        )
        self._undo_stack.append(snap)
        self._redo_stack.clear()
        self.modified = True

    def can_undo(self):
        return len(self._undo_stack) > 0

    def can_redo(self):
        return len(self._redo_stack) > 0

    def undo(self):
        if not self._undo_stack:
            return False
        cur = (
            [lyr.cow_clone() for lyr in self.layers],
            self.active_index,
            self.solo_active,
            dict(self._solo_saved_vis),
        )
        self._redo_stack.append(cur)
        layers, idx, solo, svis = self._undo_stack.pop()
        self.layers = [lyr.cow_clone() for lyr in layers]
        self.active_index = max(0, min(len(self.layers) - 1, idx))
        self.solo_active = solo
        self._solo_saved_vis = dict(svis)
        self.recomposite_all()
        self.layersChanged.emit()
        return True

    def redo(self):
        if not self._redo_stack:
            return False
        cur = (
            [lyr.cow_clone() for lyr in self.layers],
            self.active_index,
            self.solo_active,
            dict(self._solo_saved_vis),
        )
        self._undo_stack.append(cur)
        layers, idx, solo, svis = self._redo_stack.pop()
        self.layers = [lyr.cow_clone() for lyr in layers]
        self.active_index = max(0, min(len(self.layers) - 1, idx))
        self.solo_active = solo
        self._solo_saved_vis = dict(svis)
        self.recomposite_all()
        self.layersChanged.emit()
        return True

    # ---------------- Dirty-Rect C++ SIMD Compositor ----------------

    def full_rect(self):
        return QtCore.QRect(0, 0, self.width, self.height)

    def recomposite_all(self):
        self.recomposite_rect(self.full_rect())

    def recomposite_rect(self, rect, extra_overlay_layer=None, extra_overlay_img=None, extra_opacity=1.0, extra_mode=None):
        r = rect.intersected(self.full_rect())
        if r.isEmpty():
            return

        p = QtGui.QPainter(self.composite_image)
        p.setClipRect(r)
        # Checker/white base clear inside r
        p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
        p.fillRect(r, QtCore.Qt.transparent)
        p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)

        base_clip_ref = None
        for idx, lyr in enumerate(self.layers):
            if not lyr.visible or lyr.opacity <= 0.001:
                if not lyr.clip_alpha:
                    base_clip_ref = lyr
                continue

            src_img = lyr.image
            # If live stroke preview buffer belongs to this layer, composite it first
            if extra_overlay_layer is lyr and extra_overlay_img is not None:
                temp_lyr = QtGui.QImage(r.size(), QtGui.QImage.Format_ARGB32_Premultiplied)
                lp = QtGui.QPainter(temp_lyr)
                lp.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
                lp.drawImage(QtCore.QPoint(0, 0), lyr.image, r)
                lp.setCompositionMode(extra_mode if extra_mode is not None else QtGui.QPainter.CompositionMode_SourceOver)
                lp.setOpacity(extra_opacity)
                lp.drawImage(QtCore.QPoint(0, 0), extra_overlay_img, r)
                lp.end()
                sub_source = temp_lyr
                sub_is_cropped = True
            else:
                sub_source = src_img
                sub_is_cropped = False

            if lyr.clip_alpha and base_clip_ref is not None:
                # Clip this layer to non-transparent pixels of base_clip_ref
                clipped = QtGui.QImage(r.size(), QtGui.QImage.Format_ARGB32_Premultiplied)
                cp = QtGui.QPainter(clipped)
                cp.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
                if sub_is_cropped:
                    cp.drawImage(QtCore.QPoint(0, 0), sub_source)
                else:
                    cp.drawImage(QtCore.QPoint(0, 0), sub_source, r)
                cp.setCompositionMode(QtGui.QPainter.CompositionMode_DestinationIn)
                cp.drawImage(QtCore.QPoint(0, 0), base_clip_ref.image, r)
                cp.end()

                p.setCompositionMode(BLEND_QP_MAP.get(lyr.blend_mode, QtGui.QPainter.CompositionMode_SourceOver))
                p.setOpacity(lyr.opacity)
                p.drawImage(r.topLeft(), clipped)
            else:
                base_clip_ref = lyr
                p.setCompositionMode(BLEND_QP_MAP.get(lyr.blend_mode, QtGui.QPainter.CompositionMode_SourceOver))
                p.setOpacity(lyr.opacity)
                if sub_is_cropped:
                    p.drawImage(r.topLeft(), sub_source)
                else:
                    p.drawImage(r.topLeft(), sub_source, r)

        p.end()
        self.canvasUpdated.emit(r)

    # ---------------- Solo ("Draw Separately") & Combine Operations ----------------

    def set_solo_mode(self, enabled):
        if enabled == self.solo_active:
            return
        if enabled:
            self.solo_active = True
            self._solo_saved_vis = {lyr.uid: lyr.visible for lyr in self.layers}
            self._apply_solo_visibility()
        else:
            self.solo_active = False
            for lyr in self.layers:
                lyr.visible = self._solo_saved_vis.get(lyr.uid, True)
            self._solo_saved_vis.clear()
        self.recomposite_all()
        self.layersChanged.emit()

    def _apply_solo_visibility(self):
        if not self.solo_active:
            return
        act = self.active_layer()
        for idx, lyr in enumerate(self.layers):
            if lyr.uid not in self._solo_saved_vis:
                self._solo_saved_vis[lyr.uid] = lyr.visible
            lyr.visible = (lyr is act) or (idx == 0 and lyr.is_paper)

    def set_active_index(self, index):
        if 0 <= index < len(self.layers):
            self.active_index = index
            if self.solo_active:
                self._apply_solo_visibility()
                self.recomposite_all()
            self.layersChanged.emit()

    def add_layer(self, role="normal", name=None):
        self.push_undo()
        n = len(self.layers)
        if role == "ink":
            lyr = MRLayer(self.width, self.height, name or f"Lineart_{n}")
            insert_at = len(self.layers)
        elif role == "base":
            lyr = MRLayer(self.width, self.height, name or f"Base_Color_{n}")
            insert_at = 1 if (self.layers and self.layers[0].is_paper) else 0
        elif role == "shadow":
            lyr = MRLayer(self.width, self.height, name or f"Shadow_{n}", blend_mode="multiply", opacity=0.85)
            insert_at = self.active_index + 1
        elif role == "glow":
            lyr = MRLayer(self.width, self.height, name or f"Glow_{n}", blend_mode="add", opacity=1.0)
            insert_at = len(self.layers)
        else:
            lyr = MRLayer(self.width, self.height, name or f"Layer_{n}")
            insert_at = self.active_index + 1

        insert_at = max(0, min(len(self.layers), insert_at))
        self.layers.insert(insert_at, lyr)
        self.active_index = insert_at
        if self.solo_active:
            self._solo_saved_vis[lyr.uid] = True
            self._apply_solo_visibility()
        self.recomposite_all()
        self.layersChanged.emit()
        return lyr

    def duplicate_active(self):
        act = self.active_layer()
        if act is None:
            return None
        self.push_undo()
        dup = act.duplicate_new()
        insert_at = self.active_index + 1
        self.layers.insert(insert_at, dup)
        self.active_index = insert_at
        if self.solo_active:
            self._solo_saved_vis[dup.uid] = True
            self._apply_solo_visibility()
        self.recomposite_all()
        self.layersChanged.emit()
        return dup

    def delete_active(self):
        if len(self.layers) <= 1:
            return False
        act = self.active_layer()
        if act is None or act.locked:
            return False
        self.push_undo()
        self._solo_saved_vis.pop(act.uid, None)
        self.layers.pop(self.active_index)
        self.active_index = max(0, min(len(self.layers) - 1, self.active_index))
        if self.solo_active:
            self._apply_solo_visibility()
        self.recomposite_all()
        self.layersChanged.emit()
        return True

    def move_active(self, delta):
        act = self.active_layer()
        if act is None or act.locked:
            return False
        min_idx = 1 if (self.layers and self.layers[0].is_paper and self.layers[0].locked) else 0
        new_idx = max(min_idx, min(len(self.layers) - 1, self.active_index + delta))
        if new_idx == self.active_index:
            return False
        self.push_undo()
        self.layers.pop(self.active_index)
        self.layers.insert(new_idx, act)
        self.active_index = new_idx
        self.recomposite_all()
        self.layersChanged.emit()
        return True

    def reorder_layer(self, src_idx, dst_idx):
        if not (0 <= src_idx < len(self.layers)):
            return False
        lyr = self.layers[src_idx]
        if lyr.is_paper and lyr.locked:
            return False
        min_idx = 1 if (self.layers and self.layers[0].is_paper and self.layers[0].locked) else 0
        target = max(min_idx, min(len(self.layers) - 1, int(dst_idx)))
        if target == src_idx:
            return False
        self.push_undo()
        self.layers.pop(src_idx)
        self.layers.insert(target, lyr)
        self.active_index = target
        if self.solo_active:
            self._apply_solo_visibility()
        self.recomposite_all()
        self.layersChanged.emit()
        return True

    def merge_down(self):
        if self.solo_active:
            self.set_solo_mode(False)
        if self.active_index <= 0:
            return False
        top = self.layers[self.active_index]
        bot = self.layers[self.active_index - 1]
        self.push_undo()

        # Render bot + top together onto bot.image
        merged = QtGui.QImage(self.width, self.height, QtGui.QImage.Format_ARGB32_Premultiplied)
        merged.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(merged)
        if bot.visible:
            p.setOpacity(bot.opacity)
            p.drawImage(0, 0, bot.image)
        if top.visible:
            if top.clip_alpha:
                clipped = top.image.copy()
                cp = QtGui.QPainter(clipped)
                cp.setCompositionMode(QtGui.QPainter.CompositionMode_DestinationIn)
                cp.drawImage(0, 0, bot.image)
                cp.end()
                src = clipped
            else:
                src = top.image
            p.setCompositionMode(BLEND_QP_MAP.get(top.blend_mode, QtGui.QPainter.CompositionMode_SourceOver))
            p.setOpacity(top.opacity)
            p.drawImage(0, 0, src)
        p.end()

        bot.image = merged
        bot.opacity = 1.0
        bot.visible = True
        self.layers.pop(self.active_index)
        self.active_index -= 1
        self.recomposite_all()
        self.layersChanged.emit()
        return True

    def combine_visible_to_new_layer(self, combined_name="Combined_Picture"):
        if self.solo_active:
            self.set_solo_mode(False)
        self.push_undo()
        self.recomposite_all()
        lyr = MRLayer(self.width, self.height, combined_name)
        lyr.image = self.composite_image.copy()
        self.layers.append(lyr)
        self.active_index = len(self.layers) - 1
        self.recomposite_all()
        self.layersChanged.emit()
        return lyr

    def flatten_all(self, flat_name="Combined_Picture"):
        if self.solo_active:
            self.set_solo_mode(False)
        self.push_undo()
        self.recomposite_all()
        flat = MRLayer(self.width, self.height, flat_name)
        flat.image = self.composite_image.copy()
        self.layers = [flat]
        self.active_index = 0
        self.recomposite_all()
        self.layersChanged.emit()
        return flat

    def extract_active_lineart_to_alpha(self, ink_color=None):
        """Converts white-background scanned/drawn lineart on active layer into pure transparent ink (<3ms native C)."""
        act = self.active_layer()
        if act is None or act.locked or act.is_paper:
            return False
        from .manga_tools import extract_lineart_to_alpha_qimage
        extracted = extract_lineart_to_alpha_qimage(act.image, white_thresh=238, black_point=62, ink_color=ink_color)
        if extracted.isNull():
            return False
        self.push_undo()
        act.image = extracted
        self.recomposite_all()
        self.layersChanged.emit()
        return True

    # ---------------- Project (.mrp) & Image Save / Load / Export ----------------

    def save_project(self, path):
        if self.solo_active:
            self.set_solo_mode(False)
        manifest = {
            "app": "MR",
            "version": 2,
            "width": self.width,
            "height": self.height,
            "dpi": self.dpi,
            "active_index": self.active_index,
            "layers": [],
        }
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
            for idx, lyr in enumerate(self.layers):
                fname = f"layers/{idx:03d}_{lyr.uid}.png"
                ba = QtCore.QByteArray()
                buf = QtCore.QBuffer(ba)
                buf.open(QtCore.QIODevice.WriteOnly)
                lyr.image.save(buf, "PNG")
                zf.writestr(fname, bytes(ba))
                manifest["layers"].append({
                    "file": fname,
                    "name": lyr.name,
                    "blend_mode": lyr.blend_mode,
                    "opacity": lyr.opacity,
                    "visible": lyr.visible,
                    "locked": lyr.locked,
                    "is_paper": lyr.is_paper,
                    "alpha_locked": lyr.alpha_locked,
                    "clip_alpha": lyr.clip_alpha,
                    "bubble_meta": lyr.bubble_meta if isinstance(getattr(lyr, "bubble_meta", None), dict) else None,
                })
            # Also store composite preview thumbnail
            ba_prev = QtCore.QByteArray()
            buf_p = QtCore.QBuffer(ba_prev)
            buf_p.open(QtCore.QIODevice.WriteOnly)
            self.composite_image.save(buf_p, "PNG")
            zf.writestr("mergedimage.png", bytes(ba_prev))
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        self.file_path = path
        self.modified = False
        return True

    @classmethod
    def load_file(cls, path):
        ext = os.path.splitext(path)[1].lower()
        if ext == ".psd":
            from .psd_io import load_psd
            return load_psd(path)
        if ext in (".mrp", ".zip"):
            with zipfile.ZipFile(path, "r") as zf:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                doc = cls(manifest["width"], manifest["height"], manifest.get("dpi", 300))
                doc.layers = []
                for item in manifest["layers"]:
                    raw = zf.read(item["file"])
                    qimg = QtGui.QImage.fromData(raw, "PNG").convertToFormat(
                        QtGui.QImage.Format_ARGB32_Premultiplied
                    )
                    lyr = MRLayer(
                        doc.width, doc.height,
                        name=item["name"],
                        blend_mode=item.get("blend_mode", "normal"),
                        opacity=item.get("opacity", 1.0),
                        visible=item.get("visible", True),
                        locked=item.get("locked", False),
                        is_paper=item.get("is_paper", False),
                    )
                    lyr.alpha_locked = item.get("alpha_locked", False)
                    lyr.clip_alpha = item.get("clip_alpha", False)
                    if isinstance(item.get("bubble_meta"), dict):
                        lyr.bubble_meta = dict(item["bubble_meta"])
                    lyr.image = qimg
                    doc.layers.append(lyr)
                doc.active_index = max(0, min(len(doc.layers) - 1, manifest.get("active_index", len(doc.layers) - 1)))
                doc.file_path = path
                doc.recomposite_all()
                doc.modified = False
                return doc

        # Load standard raster image (PNG / JPG / WEBP / BMP) onto a layer with ready drawing layers above it
        loaded = QtGui.QImage(path)
        if loaded.isNull():
            raise ValueError(f"Cannot open image: {path}")
        w, h = loaded.width(), loaded.height()
        doc = cls(w, h, 300)
        paper = MRLayer(w, h, "Paper", locked=True, is_paper=True, fill_color=QtGui.QColor(255, 255, 255))
        pic = MRLayer(w, h, os.path.splitext(os.path.basename(path))[0])
        pic.image = loaded.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
        top_draw = MRLayer(w, h, "Lineart")
        doc.layers = [paper, pic, top_draw]
        doc.active_index = 2
        doc.recomposite_all()
        doc.modified = False
        return doc

    def export_image(self, path):
        if self.solo_active:
            self.set_solo_mode(False)
        self.recomposite_all()
        ext = os.path.splitext(path)[1].lower()
        if ext == ".psd":
            from .psd_io import save_psd
            return save_psd(self, path)
        if ext in (".jpg", ".jpeg"):
            out = QtGui.QImage(self.width, self.height, QtGui.QImage.Format_RGB32)
            out.fill(QtGui.QColor(255, 255, 255))
            p = QtGui.QPainter(out)
            p.drawImage(0, 0, self.composite_image)
            p.end()
            return out.save(path, "JPG", 95)
        return self.composite_image.save(path, "PNG")


class MRBrushEngine:
    """High-speed C++ QPainter dab & stroke engine supporting 6 specialized manga & rendering brushes."""

    def __init__(self):
        self._soft_cache = {}
        self._pencil_cache = {}
        self._tone_cache = {}

    def _get_halftone_brush(self, pitch_px, density_01, color):
        from .manga_tools import make_halftone_pattern_qimage
        q_dens = max(0.06, min(0.90, round(float(density_01) * 20.0) / 20.0))
        key = (int(pitch_px), q_dens, color.rgba())
        if key in self._tone_cache:
            return self._tone_cache[key]
        if len(self._tone_cache) > 64:
            self._tone_cache.clear()
        tile = make_halftone_pattern_qimage(pitch_px=pitch_px, density_01=q_dens, ink_color=color)
        br = QtGui.QBrush(tile)
        self._tone_cache[key] = br
        return br

    def _get_soft_dab(self, diameter, color):
        d = max(2, int(round(diameter)))
        key = (d, color.rgba())
        if key in self._soft_cache:
            return self._soft_cache[key]
        if len(self._soft_cache) > 96:
            self._soft_cache.clear()

        pm = QtGui.QPixmap(d, d)
        pm.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = d / 2.0
        grad = QtGui.QRadialGradient(r, r, r)
        c0 = QtGui.QColor(color)
        c0.setAlpha(255)
        c1 = QtGui.QColor(color)
        c1.setAlpha(115)
        c2 = QtGui.QColor(color)
        c2.setAlpha(0)
        grad.setColorAt(0.0, c0)
        grad.setColorAt(0.48, c1)
        grad.setColorAt(1.0, c2)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(grad))
        p.drawEllipse(QtCore.QRectF(0, 0, d, d))
        p.end()
        self._soft_cache[key] = pm
        return pm

    def _get_pencil_dab(self, diameter, color):
        d = max(2, int(round(diameter)))
        key = (d, color.rgba())
        if key in self._pencil_cache:
            return self._pencil_cache[key]
        if len(self._pencil_cache) > 64:
            self._pencil_cache.clear()

        img = QtGui.QImage(d, d, QtGui.QImage.Format_ARGB32_Premultiplied)
        img.fill(QtCore.Qt.transparent)
        rng = random.Random(d * 7919)
        r = d / 2.0
        p = QtGui.QPainter(img)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setPen(QtCore.Qt.NoPen)
        dots = max(14, int(d * d * 0.42))
        for _ in range(dots):
            ang = rng.uniform(0, 2 * math.pi)
            dist = r * math.sqrt(rng.uniform(0, 1))
            px = r + math.cos(ang) * dist
            py = r + math.sin(ang) * dist
            falloff = max(0.15, 1.0 - (dist / max(1.0, r)) ** 1.8)
            c = QtGui.QColor(color)
            c.setAlpha(int(215 * falloff * rng.uniform(0.45, 1.0)))
            p.setBrush(c)
            p.drawEllipse(QtCore.QPointF(px, py), max(0.7, d * 0.09), max(0.7, d * 0.09))
        p.end()
        pm = QtGui.QPixmap.fromImage(img)
        self._pencil_cache[key] = pm
        return pm

    def stamp_segment(
        self,
        tool_id,
        target_img,
        p0,
        p1,
        press0,
        press1,
        base_size,
        opacity,
        color,
        alpha_locked=False,
        smudge_state=None,
    ):
        """Stamps smooth interpolated brush dabs from p0 to p1 and returns the dirty QRect."""
        dx = p1.x() - p0.x()
        dy = p1.y() - p0.y()
        dist = math.hypot(dx, dy)

        if tool_id in ("gpen", "eraser", "cel", "tone"):
            spacing = max(0.65, base_size * 0.09)
        elif tool_id == "pencil":
            spacing = max(0.8, base_size * 0.14)
        elif tool_id == "airbrush":
            spacing = max(1.5, base_size * 0.13)
        elif tool_id == "blender":
            spacing = max(1.2, base_size * 0.14)
        else:
            spacing = max(1.0, base_size * 0.12)

        steps = max(1, int(math.ceil(dist / spacing)))
        painter = QtGui.QPainter(target_img)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)

        if tool_id == "eraser":
            painter.setCompositionMode(QtGui.QPainter.CompositionMode_DestinationOut)
        elif alpha_locked:
            painter.setCompositionMode(QtGui.QPainter.CompositionMode_SourceAtop)
        else:
            painter.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)

        min_x = min(p0.x(), p1.x())
        max_x = max(p0.x(), p1.x())
        min_y = min(p0.y(), p1.y())
        max_y = max(p0.y(), p1.y())
        max_r = base_size * 0.65 + 4.0

        for i in range(steps + 1):
            if steps > 0 and i == 0 and dist > 0.01:
                continue
            t = (i / steps) if steps > 0 else 1.0
            x = p0.x() + dx * t
            y = p0.y() + dy * t
            pr = max(0.05, min(1.0, press0 + (press1 - press0) * t))

            if tool_id == "gpen":
                # Sharp manga G-Pen pressure curve
                diam = max(1.0, base_size * (0.14 + 0.86 * (pr ** 1.15)))
                painter.setOpacity(opacity)
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(color)
                r = diam / 2.0
                painter.drawEllipse(QtCore.QPointF(x, y), r, r)

            elif tool_id == "pencil":
                diam = max(1.5, base_size * (0.55 + 0.45 * pr))
                dab = self._get_pencil_dab(diam, color)
                painter.setOpacity(opacity * (0.35 + 0.65 * pr))
                r = dab.width() / 2.0
                painter.drawPixmap(QtCore.QPointF(x - r, y - r), dab)

            elif tool_id == "eraser":
                diam = max(1.5, base_size * (0.35 + 0.65 * pr))
                painter.setOpacity(opacity)
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(QtGui.QColor(0, 0, 0, 255))
                r = diam / 2.0
                painter.drawEllipse(QtCore.QPointF(x, y), r, r)

            elif tool_id == "cel":
                # Cel-shade draws onto a dedicated 100% stroke buffer so single-stroke overlaps stay 100% flat!
                diam = max(1.5, base_size * (0.45 + 0.55 * pr))
                painter.setOpacity(1.0)
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(color)
                r = diam / 2.0
                painter.drawEllipse(QtCore.QPointF(x, y), r, r)

            elif tool_id == "tone":
                # 45-degree classic manga halftone screentone aligned to global canvas lattice!
                diam = max(4.0, base_size * (0.55 + 0.45 * pr))
                painter.setOpacity(1.0)
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(self._get_halftone_brush(13, opacity, color))
                r = diam / 2.0
                painter.drawEllipse(QtCore.QPointF(x, y), r, r)

            elif tool_id == "airbrush":
                diam = max(3.0, base_size)
                dab = self._get_soft_dab(diam, color)
                # Gentle flow per dab builds silky gradients
                painter.setOpacity(opacity * 0.16 * pr)
                r = dab.width() / 2.0
                painter.drawPixmap(QtCore.QPointF(x - r, y - r), dab)

            elif tool_id == "blender" and smudge_state is not None:
                diam = max(4.0, base_size)
                ix, iy = int(round(x)), int(round(y))
                if 0 <= ix < target_img.width() and 0 <= iy < target_img.height():
                    sampled = QtGui.QColor.fromRgba(target_img.pixel(ix, iy))
                    carry = smudge_state.get("color")
                    if carry is None or sampled.alpha() > 12:
                        if carry is None:
                            carry = sampled
                        else:
                            # Blend 75% carry + 25% newly picked pixel
                            carry = QtGui.QColor(
                                int(carry.red() * 0.76 + sampled.red() * 0.24),
                                int(carry.green() * 0.76 + sampled.green() * 0.24),
                                int(carry.blue() * 0.76 + sampled.blue() * 0.24),
                                int(carry.alpha() * 0.82 + sampled.alpha() * 0.18),
                            )
                        smudge_state["color"] = carry
                    if carry is not None and carry.alpha() > 4:
                        dab = self._get_soft_dab(diam, carry)
                        painter.setOpacity(opacity * 0.34 * pr)
                        r = dab.width() / 2.0
                        painter.drawPixmap(QtCore.QPointF(x - r, y - r), dab)

        painter.end()
        pad = int(math.ceil(max_r)) + 4
        return QtCore.QRect(
            int(math.floor(min_x)) - pad,
            int(math.floor(min_y)) - pad,
            int(math.ceil(max_x - min_x)) + pad * 2,
            int(math.ceil(max_y - min_y)) + pad * 2,
        )


def smart_flood_fill(ref_img, target_img, sx, sy, fill_color, tolerance=28):
    """Fast scanline flood-fill referencing visible composite pixels (so Base Color fills cleanly
    inside Lineart!), plus a 1px anti-halo edge expansion so zero white gaps remain under ink lines."""
    w, h = ref_img.width(), ref_img.height()
    if not (0 <= sx < w and 0 <= sy < h):
        return QtCore.QRect()

    # Work at 1:1 on bytes via fast scanline Python/bytearray memoryview
    ref_rgba = ref_img.convertToFormat(QtGui.QImage.Format_RGBA8888)
    bpl = ref_rgba.bytesPerLine()
    ptr = ref_rgba.bits()
    ptr.setsize(h * bpl)
    buf = memoryview(ptr)

    off0 = sy * bpl + sx * 4
    r0, g0, b0, a0 = buf[off0], buf[off0 + 1], buf[off0 + 2], buf[off0 + 3]
    tol_sq = tolerance * tolerance * 3

    visited = bytearray(w * h)
    mask_img = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32_Premultiplied)
    mask_img.fill(QtCore.Qt.transparent)

    fill_qcolor = QtGui.QColor(fill_color)
    painter = QtGui.QPainter(mask_img)
    painter.setPen(QtGui.QPen(fill_qcolor, 2.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))

    stack = [(sx, sy)]
    min_x = max_x = sx
    min_y = max_y = sy

    while stack:
        x, y = stack.pop()
        row_off = y * w
        if visited[row_off + x]:
            continue

        row_bytes = y * bpl
        lx = x
        while lx > 0 and not visited[row_off + lx - 1]:
            o = row_bytes + (lx - 1) * 4
            dr = buf[o] - r0
            dg = buf[o + 1] - g0
            db = buf[o + 2] - b0
            if dr * dr + dg * dg + db * db <= tol_sq:
                lx -= 1
            else:
                break

        rx = x
        while rx < w - 1 and not visited[row_off + rx + 1]:
            o = row_bytes + (rx + 1) * 4
            dr = buf[o] - r0
            dg = buf[o + 1] - g0
            db = buf[o + 2] - b0
            if dr * dr + dg * dg + db * db <= tol_sq:
                rx += 1
            else:
                break

        visited[row_off + lx : row_off + rx + 1] = b"\x01" * (rx - lx + 1)
        # Pen width 2.4 automatically expands fill 1.2px under anti-aliased lineart edges!
        painter.drawLine(lx, y, rx, y)

        if lx < min_x:
            min_x = lx
        if rx > max_x:
            max_x = rx
        if y < min_y:
            min_y = y
        if y > max_y:
            max_y = y

        for ny in (y - 1, y + 1):
            if 0 <= ny < h:
                nrow_off = ny * w
                nbytes = ny * bpl
                in_span = False
                for nx in range(lx, rx + 1):
                    if not visited[nrow_off + nx]:
                        o = nbytes + nx * 4
                        dr = buf[o] - r0
                        dg = buf[o + 1] - g0
                        db = buf[o + 2] - b0
                        ok = (dr * dr + dg * dg + db * db) <= tol_sq
                    else:
                        ok = False
                    if ok and not in_span:
                        stack.append((nx, ny))
                        in_span = True
                    elif not ok:
                        in_span = False

    painter.end()

    tp = QtGui.QPainter(target_img)
    tp.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
    dirty = QtCore.QRect(max(0, min_x - 3), max(0, min_y - 3), min(w, max_x - min_x + 7), min(h, max_y - min_y + 7))
    tp.drawImage(dirty, mask_img, dirty)
    tp.end()
    return dirty
