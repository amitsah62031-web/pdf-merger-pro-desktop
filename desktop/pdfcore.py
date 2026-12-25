"""Core PDF logic for PDF Merger Pro (desktop)."""
import io
import os
import numpy as np
import pymupdf
from PIL import Image

# level -> (low, high, dark-edge threshold or 0 to skip)
LEVELS = {
    "Light": (0, 235, 0),
    "Medium": (60, 215, 90),
    "Strong": (90, 190, 130),
}


class PdfError(Exception):
    pass


def _rasterize_into(out, src, dpi=150):
    """Last resort for damaged PDFs: copy every page as an image so nothing is lost."""
    for page in src:
        r = page.rect
        pix = page.get_pixmap(dpi=dpi)
        newp = out.new_page(-1, width=r.width, height=r.height)
        newp.insert_image(newp.rect, pixmap=pix)


def _add_file(out, src):
    """Append all pages of src to out. Returns 'ok', 'repaired' or 'image'."""
    start = out.page_count
    attempts = (
        lambda: out.insert_pdf(src),
        lambda: out.insert_pdf(src, links=False, annots=False),
        lambda: out.insert_pdf(pymupdf.open("pdf", src.tobytes(garbage=4, clean=True, deflate=True)),
                               links=False, annots=False),
    )
    for n, attempt in enumerate(attempts):
        try:
            attempt()
            return "ok" if n == 0 else "repaired"
        except Exception:
            if out.page_count > start:
                out.delete_pages(start, out.page_count - 1)
    _rasterize_into(out, src)
    return "image"


def merge_pdfs(paths, blank_for_odd=True, progress=None):
    """Merge PDFs in order. Odd-page PDFs get one blank white page at the end.
    Returns (document, notes) where notes lists files that needed repair."""
    out = pymupdf.open()
    notes = []
    for i, p in enumerate(paths):
        name = os.path.basename(p)
        try:
            src = pymupdf.open(p)
        except Exception as e:
            raise PdfError(f"Cannot open {name}: {e}")
        with src:
            if src.needs_pass:
                raise PdfError(f"This PDF is password protected: {name}")
            n = src.page_count
            if n == 0:
                continue
            try:
                result = _add_file(out, src)
            except Exception as e:
                raise PdfError(f"Could not read {name}: {e}")
            if result != "ok":
                notes.append(f"{name} ({'saved as images' if result == 'image' else 'repaired'})")
            if blank_for_odd and n % 2 == 1:
                r = src[n - 1].rect
                out.new_page(-1, width=r.width, height=r.height)
        if progress:
            progress((i + 1) / len(paths))
    return out, notes


def _trim_dark_edges(v, gray, thr):
    """Whiten dark scanner borders that touch the page edge. Interior content is never touched."""
    h, w = gray.shape
    if thr <= 0:
        return
    rows = slice(int(h * 0.1), int(h * 0.9))
    cols = slice(int(w * 0.1), int(w * 0.9))
    col_mean = gray[rows, :].mean(axis=0)
    row_mean = gray[:, cols].mean(axis=1)
    margin = 8
    max_w, max_h = int(w * 0.10), int(h * 0.10)
    i = 0
    while i < max_w and col_mean[i] < thr:
        i += 1
    if i:
        v[:, :min(w, i + margin)] = 255
    i = 0
    while i < max_w and col_mean[w - 1 - i] < thr:
        i += 1
    if i:
        v[:, max(0, w - i - margin):] = 255
    i = 0
    while i < max_h and row_mean[i] < thr:
        i += 1
    if i:
        v[:min(h, i + margin), :] = 255
    i = 0
    while i < max_h and row_mean[h - 1 - i] < thr:
        i += 1
    if i:
        v[max(0, h - i - margin):, :] = 255


def clean_gray(gray, level):
    """Remove dark shadows, gray paper tint and edge borders. gray: uint8 HxW. Returns uint8 HxW."""
    lo, hi, edge_thr = LEVELS[level]
    h, w = gray.shape
    B = 32
    ph, pw = (-h) % B, (-w) % B
    padded = np.pad(gray, ((0, ph), (0, pw)), mode="edge")
    bh, bw = padded.shape[0] // B, padded.shape[1] // B
    bg = padded.reshape(bh, B, bw, B).max(axis=(1, 3)).astype(np.float32)
    bg_full = np.asarray(
        Image.fromarray(bg, mode="F").resize((bw * B, bh * B), Image.BILINEAR), dtype=np.float32
    )[:h, :w]
    norm = np.minimum(255.0, gray.astype(np.float32) * 255.0 / np.maximum(bg_full, 1.0))
    v = np.clip((norm - lo) * 255.0 / (hi - lo), 0, 255)
    _trim_dark_edges(v, gray, edge_thr)
    return v.astype(np.uint8)


def clean_doc(src, level, progress=None):
    """Return a new document whose pages are cleaned images of src's pages."""
    out = pymupdf.open()
    total = src.page_count
    for i in range(total):
        page = src[i]
        r = page.rect
        scale = min(200.0 / 72.0, 2400.0 / max(r.width, r.height))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
        gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        img = Image.fromarray(clean_gray(gray, level), mode="L")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        newp = out.new_page(-1, width=r.width, height=r.height)
        newp.insert_image(newp.rect, stream=buf.getvalue())
        if progress:
            progress((i + 1) / total)
    return out


def add_page_numbers(doc, size=12):
    """White box with the page number at the visual top-right corner of every page."""
    m, pad = 24.0, 5.0
    for i, page in enumerate(doc):
        text = str(i + 1)
        w = pymupdf.get_text_length(text, fontname="hebo", fontsize=size)
        vr = page.rect  # visual (rotated) coordinates
        box = pymupdf.Rect(vr.x1 - m - w - pad, vr.y0 + m - pad,
                           vr.x1 - m + pad, vr.y0 + m + size + pad - 1)
        base = pymupdf.Point(vr.x1 - m - w, vr.y0 + m + size * 0.85)
        dm = page.derotation_matrix
        page.draw_rect(box * dm, color=(0.6, 0.6, 0.6), fill=(1, 1, 1), width=0.5)
        page.insert_text(base * dm, text, fontsize=size, fontname="hebo",
                         color=(0, 0, 0), rotate=page.rotation)


def build(paths, out_path, carbon_level=None, blank_for_odd=True, numbers=False, progress=None):
    """Full pipeline. carbon_level=None -> plain merge."""
    def stage(a, b):
        return (lambda f: progress(a + (b - a) * f)) if progress else None
    doc, notes = merge_pdfs(paths, blank_for_odd, stage(0.0, 0.3 if carbon_level else 0.8))
    if carbon_level:
        cleaned = clean_doc(doc, carbon_level, stage(0.3, 0.9))
        doc.close()
        doc = cleaned
    if numbers:
        add_page_numbers(doc)
    if progress:
        progress(0.95)
    doc.save(out_path, garbage=3, deflate=True)
    doc.close()
    if progress:
        progress(1.0)
    return notes
