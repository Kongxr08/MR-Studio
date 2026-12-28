"""Pure-Python Standards-Compliant Adobe Photoshop (.psd) Layered Reader & Writer.

Supports Version 1 RGB/RGBA 8-bit PSD files with:
- Full multi-layer import & export (preserve each layer's RGBA pixels, blend mode, opacity, visibility)
- Unicode layer names via 'luni' Additional Layer Information tagged blocks (full CJK/Chinese support)
- Both Raw (compression=0) and PackBits RLE (compression=1) channel decoding + fast PackBits RLE encoding
- Flattened composite fallback when opening single-layer/flattened PSD files
"""

import io
import os
import struct
from PyQt5 import QtCore, QtGui


_MR_TO_PSD_BLEND = {
    "normal":   b"norm",
    "multiply": b"mul ",
    "screen":   b"scrn",
    "overlay":  b"over",
    "add":      b"lddg",
}

_PSD_TO_MR_BLEND = {
    b"norm": "normal",
    b"mul ": "multiply",
    b"scrn": "screen",
    b"over": "overlay",
    b"lddg": "add",
    b"lite": "screen",
    b"sLit": "overlay",
}


def _packbits_encode(row_bytes):
    """Adobe PackBits RLE encoder for a single scanline."""
    n = len(row_bytes)
    out = bytearray()
    i = 0
    while i < n:
        # Check for run of identical bytes (min length 3)
        run_len = 1
        while i + run_len < n and run_len < 128 and row_bytes[i + run_len] == row_bytes[i]:
            run_len += 1
        if run_len >= 3:
            out.append((257 - run_len) & 0xFF)
            out.append(row_bytes[i])
            i += run_len
        else:
            lit_start = i
            lit_len = 0
            while i < n and lit_len < 128:
                if i + 2 < n and row_bytes[i] == row_bytes[i + 1] == row_bytes[i + 2]:
                    break
                i += 1
                lit_len += 1
            out.append(lit_len - 1)
            out.extend(row_bytes[lit_start : lit_start + lit_len])
    return bytes(out)


def _packbits_decode(data, pos, expected_len):
    """Adobe PackBits RLE decoder for one scanline."""
    out = bytearray()
    n = len(data)
    while len(out) < expected_len and pos < n:
        hdr = data[pos]
        pos += 1
        if hdr < 128:
            cnt = hdr + 1
            out.extend(data[pos : pos + cnt])
            pos += cnt
        elif hdr > 128:
            cnt = 257 - hdr
            if pos < n:
                out.extend(bytes([data[pos]]) * cnt)
                pos += 1
        # hdr == 128 is no-op
    if len(out) < expected_len:
        out.extend(b"\x00" * (expected_len - len(out)))
    return bytes(out[:expected_len]), pos


def _encode_channel_rle(plane_bytes, w, h):
    """Encodes a W*H single-channel byte buffer as PSD PackBits RLE (compression=1)."""
    counts = []
    rows = []
    for y in range(h):
        enc = _packbits_encode(plane_bytes[y * w : (y + 1) * w])
        counts.append(len(enc))
        rows.append(enc)
    hdr = struct.pack(f">H{h}H", 1, *counts)
    return hdr + b"".join(rows)


def _qimage_to_rgba_planes(qimg):
    """Extracts unpremultiplied (r, g, b, a) byte planes of length W*H from a QImage."""
    rgba = qimg.convertToFormat(QtGui.QImage.Format_RGBA8888)
    w, h = rgba.width(), rgba.height()
    bpl = rgba.bytesPerLine()
    ptr = rgba.bits()
    ptr.setsize(h * bpl)
    raw = bytes(ptr)
    if bpl == w * 4:
        buf = raw
    else:
        buf = b"".join(raw[y * bpl : y * bpl + w * 4] for y in range(h))
    return buf[0::4], buf[1::4], buf[2::4], buf[3::4]


def _rgba_planes_to_qimage(w, h, r_b, g_b, b_b, a_b):
    """Rebuilds a Format_ARGB32_Premultiplied QImage from separate R, G, B, A byte planes."""
    npix = w * h
    inter = bytearray(npix * 4)
    inter[0::4] = r_b[:npix]
    inter[1::4] = g_b[:npix]
    inter[2::4] = b_b[:npix]
    inter[3::4] = a_b[:npix] if a_b is not None else (b"\xff" * npix)
    q = QtGui.QImage(bytes(inter), w, h, w * 4, QtGui.QImage.Format_RGBA8888)
    return q.copy().convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)


def save_psd(doc, out_path):
    """Writes an MRDocument as a standard multi-layer 8-bit RGBA Photoshop .psd file."""
    w, h = int(doc.width), int(doc.height)
    doc.recomposite_all()

    layer_records = []
    layer_channels_blobs = []

    for lyr in doc.layers:
        r_p, g_p, b_p, a_p = _qimage_to_rgba_planes(lyr.image)
        ch_pairs = [
            (-1, _encode_channel_rle(a_p, w, h)),
            (0,  _encode_channel_rle(r_p, w, h)),
            (1,  _encode_channel_rle(g_p, w, h)),
            (2,  _encode_channel_rle(b_p, w, h)),
        ]
        # Layer record
        rec = bytearray()
        rec.extend(struct.pack(">iiii", 0, 0, h, w))  # top, left, bottom, right
        rec.extend(struct.pack(">H", len(ch_pairs)))
        for ch_id, blob in ch_pairs:
            rec.extend(struct.pack(">hI", ch_id, len(blob)))
        blend_key = _MR_TO_PSD_BLEND.get(lyr.blend_mode, b"norm")
        opacity_u8 = max(0, min(255, int(round(lyr.opacity * 255.0))))
        clipping = 1 if getattr(lyr, "clip_alpha", False) else 0
        flags = 0 if lyr.visible else 2  # bit 1 = hidden
        rec.extend(b"8BIM")
        rec.extend(blend_key)
        rec.extend(struct.pack(">BBBB", opacity_u8, clipping, flags, 0))

        # Extra data field: mask(4)=0, blending ranges(4)=0, Pascal name (padded to 4), 'luni' Unicode name block
        extra = bytearray()
        extra.extend(struct.pack(">II", 0, 0))
        ascii_name = lyr.name.encode("ascii", errors="replace")[:250] or b"Layer"
        pname = bytes([len(ascii_name)]) + ascii_name
        while len(pname) % 4 != 0:
            pname += b"\x00"
        extra.extend(pname)

        # Unicode layer name tagged block ('8BIM' + 'luni')
        u16 = lyr.name.encode("utf-16-be")
        luni_data = struct.pack(">I", len(lyr.name)) + u16
        if len(luni_data) % 2 != 0:
            luni_data += b"\x00"
        extra.extend(b"8BIMluni")
        extra.extend(struct.pack(">I", len(luni_data)))
        extra.extend(luni_data)

        rec.extend(struct.pack(">I", len(extra)))
        rec.extend(extra)

        layer_records.append(bytes(rec))
        layer_channels_blobs.append(b"".join(blob for _, blob in ch_pairs))

    # Build Layer Info block
    layer_info = bytearray()
    layer_info.extend(struct.pack(">h", len(doc.layers)))
    for r in layer_records:
        layer_info.extend(r)
    for b in layer_channels_blobs:
        layer_info.extend(b)
    if len(layer_info) % 2 != 0:
        layer_info.append(0)

    # Layer and Mask Information Section
    lm_section = bytearray()
    lm_section.extend(struct.pack(">I", len(layer_info)))
    lm_section.extend(layer_info)
    lm_section.extend(struct.pack(">I", 0))  # Global layer mask info = empty

    # Composite Image Data (RGB + A, PackBits RLE compression=1)
    cr, cg, cb, ca = _qimage_to_rgba_planes(doc.composite_image)
    comp_counts = []
    comp_rows = []
    for plane in (cr, cg, cb, ca):
        for y in range(h):
            enc = _packbits_encode(plane[y * w : (y + 1) * w])
            comp_counts.append(len(enc))
            comp_rows.append(enc)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as f:
        # 1. File Header (26 bytes): 8BPS, version=1, reserved=6*0, channels=4, height, width, depth=8, mode=3(RGB)
        f.write(struct.pack(">4sH6sHIIHH", b"8BPS", 1, b"\x00" * 6, 4, h, w, 8, 3))
        # 2. Color Mode Data (empty)
        f.write(struct.pack(">I", 0))
        # 3. Image Resources (empty)
        f.write(struct.pack(">I", 0))
        # 4. Layer and Mask Info
        f.write(struct.pack(">I", len(lm_section)))
        f.write(lm_section)
        # 5. Merged Composite Image Data
        f.write(struct.pack(">H", 1))
        f.write(struct.pack(f">{len(comp_counts)}H", *comp_counts))
        for rr in comp_rows:
            f.write(rr)
    return os.path.exists(out_path)


def _decode_channel_data(data, pos, comp, w, h, total_len):
    """Decodes one PSD channel (Raw=0 or PackBits RLE=1) into a W*H byte array."""
    npix = w * h
    if w <= 0 or h <= 0:
        return b""
    if comp == 0:
        raw = data[pos : pos + npix]
        if len(raw) < npix:
            raw += b"\x00" * (npix - len(raw))
        return raw
    if comp == 1:
        # Skip h * 2 byte row-length table, then decode h scanlines
        cpos = pos + h * 2
        out = bytearray()
        for _ in range(h):
            row, cpos = _packbits_decode(data, cpos, w)
            out.extend(row)
        return bytes(out[:npix])
    raise ValueError(f"Unsupported PSD channel compression: {comp}")


def load_psd(path):
    """Loads a Photoshop .psd file into an MRDocument with all layers preserved."""
    from .engine import MRDocument, MRLayer

    with open(path, "rb") as f:
        data = f.read()

    if len(data) < 26 or data[:4] != b"8BPS":
        raise ValueError("Not a valid PSD file (missing 8BPS header)")

    version, _, channels, doc_h, doc_w, depth, color_mode = struct.unpack_from(">H6sHIIHH", data, 4)
    if version != 1 or depth != 8 or color_mode != 3:
        raise ValueError(f"Unsupported PSD format (v={version}, depth={depth}, mode={color_mode}); requires 8-bit RGB PSD")

    pos = 26
    # Color Mode Data
    cm_len = struct.unpack_from(">I", data, pos)[0]
    pos += 4 + cm_len
    # Image Resources
    ir_len = struct.unpack_from(">I", data, pos)[0]
    pos += 4 + ir_len
    # Layer and Mask Information
    lm_len = struct.unpack_from(">I", data, pos)[0]
    pos += 4
    lm_end = pos + lm_len

    parsed_layers = []
    if lm_len > 4:
        li_len = struct.unpack_from(">I", data, pos)[0]
        pos += 4
        if li_len > 0:
            raw_count = struct.unpack_from(">h", data, pos)[0]
            pos += 2
            layer_cnt = abs(raw_count)
            metas = []
            for idx in range(layer_cnt):
                top, left, bottom, right = struct.unpack_from(">iiii", data, pos)
                pos += 16
                ch_num = struct.unpack_from(">H", data, pos)[0]
                pos += 2
                ch_infos = []
                for _ in range(ch_num):
                    cid, clen = struct.unpack_from(">hI", data, pos)
                    pos += 6
                    ch_infos.append((cid, clen))
                sig = data[pos : pos + 4]
                blend_k = data[pos + 4 : pos + 8]
                opacity_u8, clipping, flags, _ = struct.unpack_from(">BBBB", data, pos + 8)
                pos += 12
                extra_len = struct.unpack_from(">I", data, pos)[0]
                pos += 4
                extra_end = pos + extra_len

                # Parse extra data: mask, blend ranges, Pascal name, tagged blocks ('luni')
                ep = pos
                mask_sz = struct.unpack_from(">I", data, ep)[0]
                ep += 4 + mask_sz
                br_sz = struct.unpack_from(">I", data, ep)[0]
                ep += 4 + br_sz
                nlen = data[ep]
                pname = data[ep + 1 : ep + 1 + nlen].decode("latin1", errors="replace")
                ep += 1 + nlen
                rem = (1 + nlen) % 4
                if rem:
                    ep += 4 - rem
                uni_name = None
                while ep + 12 <= extra_end:
                    tsig = data[ep : ep + 4]
                    if tsig not in (b"8BIM", b"8B64"):
                        break
                    tkey = data[ep + 4 : ep + 8]
                    tlen = struct.unpack_from(">I", data, ep + 8)[0]
                    ep += 12
                    if tkey == b"luni" and tlen >= 4:
                        ucnt = struct.unpack_from(">I", data, ep)[0]
                        uni_name = data[ep + 4 : ep + 4 + ucnt * 2].decode("utf-16-be", errors="replace").rstrip("\x00")
                    ep += tlen + (tlen % 2)
                pos = extra_end

                metas.append({
                    "rect": (left, top, right, bottom),
                    "channels": ch_infos,
                    "blend": _PSD_TO_MR_BLEND.get(blend_k, "normal"),
                    "opacity": opacity_u8 / 255.0,
                    "clip_alpha": bool(clipping),
                    "visible": not bool(flags & 2),
                    "name": uni_name or pname or f"Layer_{idx + 1}",
                })

            for meta in metas:
                l, t, r, b = meta["rect"]
                lw = max(0, r - l)
                lh = max(0, b - t)
                planes = {}
                for cid, clen in meta["channels"]:
                    if clen >= 2 and pos + clen <= len(data):
                        comp = struct.unpack_from(">H", data, pos)[0]
                        planes[cid] = _decode_channel_data(data, pos + 2, comp, lw, lh, clen - 2)
                    pos += clen
                lyr = MRLayer(
                    doc_w, doc_h,
                    name=meta["name"],
                    blend_mode=meta["blend"],
                    opacity=meta["opacity"],
                    visible=meta["visible"],
                )
                lyr.clip_alpha = meta["clip_alpha"]
                if lw > 0 and lh > 0 and 0 in planes and 1 in planes and 2 in planes:
                    patch = _rgba_planes_to_qimage(lw, lh, planes[0], planes[1], planes[2], planes.get(-1))
                    qp = QtGui.QPainter(lyr.image)
                    qp.drawImage(l, t, patch)
                    qp.end()
                parsed_layers.append(lyr)

    doc = MRDocument(doc_w, doc_h, 300)
    if parsed_layers:
        doc.layers = parsed_layers
        doc.active_index = len(parsed_layers) - 1
    else:
        # Fallback to merged composite image
        pos = lm_end
        comp = struct.unpack_from(">H", data, pos)[0]
        pos += 2
        c_planes = []
        if comp == 0:
            step = doc_w * doc_h
            for ci in range(min(4, channels)):
                c_planes.append(data[pos + ci * step : pos + (ci + 1) * step])
        elif comp == 1:
            cpos = pos + channels * doc_h * 2
            for _ in range(min(4, channels)):
                buf = bytearray()
                for _y in range(doc_h):
                    row, cpos = _packbits_decode(data, cpos, doc_w)
                    buf.extend(row)
                c_planes.append(bytes(buf[: doc_w * doc_h]))
        paper = MRLayer(doc_w, doc_h, "Paper", locked=True, is_paper=True, fill_color=QtGui.QColor(255, 255, 255))
        pic = MRLayer(doc_w, doc_h, os.path.splitext(os.path.basename(path))[0])
        if len(c_planes) >= 3:
            pic.image = _rgba_planes_to_qimage(
                doc_w, doc_h, c_planes[0], c_planes[1], c_planes[2], c_planes[3] if len(c_planes) >= 4 else None
            )
        doc.layers = [paper, pic]
        doc.active_index = 1

    doc.file_path = path
    doc.recomposite_all()
    doc.modified = False
    return doc
