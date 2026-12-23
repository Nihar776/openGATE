"""
Coordinate-aware GATE Question Paper Extractor (Pattern 4: 2022-2026 native-text PDFs).

Features:
  - Pure Python (PyMuPDF + Pillow), zero AI required for section/question detection.
  - Verifies General Aptitude (GA) section heading & position explicitly.
  - Strips repeated running headers/footers and organizing-institute watermarks/logos.
  - Extracts question text and separate options (A), (B), (C), (D) across page breaks.
  - Detects both embedded raster diagrams and genuine vector figures (excluding Word
    table border lines) and crops tight, watermark-free, auto-trimmed PNG snapshots.
  - Handles image-based options (A)-(D) by saving individual option image crops.
  - Produces a normalized SHA-256 content hash for GA deduplication (incorporating a
    thumbnail digest when diagrams are present so different puzzles never collide).
"""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import pymupdf
from PIL import Image, ImageChops

# ---------------------------------------------------------------------------
# Regexes
# ---------------------------------------------------------------------------

# Matches a section-range banner like "Q.1 – Q.5 Carry ONE mark Each" or "Q.11 - Q.35"
_RANGE_HEADER_RE = re.compile(
    r"^\s*Q\.\s*\d+\s*(?:[-–—]|to)\s*Q\.\s*\d+\b", re.IGNORECASE
)
_CARRY_MARKS_RE = re.compile(
    r"carry\s+(?:one|two|1|2)\s+marks?\s+each", re.IGNORECASE
)
_GA_HEADING_RE = re.compile(
    r"\bgeneral\s+aptitude\b|\(\s*GA\s*\)", re.IGNORECASE
)
_SECTION_BANNER_RE = re.compile(
    r"^(?:"
    r"general\s+aptitude(?:\s*\(GA\))?"
    r"|Q\.\s*\d+\s*(?:[-–—]|to)\s*Q\.\s*\d+.*"
    r"|[-–—]\s*Q\.\s*\d+\s+carry\s+.*"
    r"|carry\s+(?:one|two|1|2)\s+marks?\s+each.*"
    r"|end\s+of\s+(?:the\s+)?question\s+paper.*"
    r"|for\s+this\s+question,\s*discrepancy.*"
    r"|[A-Z]{2}(?:[- ]?[A-Z0-9]+)?\s*:\s*[A-Za-z &]+(?:Engineering|Technology|Sciences?|Mathematics|Physics|Chemistry|Planning|Statistics|Intelligence|Humanities).*"
    r"|(?:SECTION|PART)\s+[A-Z0-9]+\s*[:\-–].*"
    r"|section\s+[a-z0-9]+(?:\s*[:\-–].*)?"
    r"|Q\.\s*\d+\s*[-–—]\s*Q\.\s*\d+.*"
    r"|GATE\s+202\d\s+.*"
    r")$",
    re.IGNORECASE,
)
_FOOTER_HEADER_RE = re.compile(
    r"^(?:"
    r"page\s+\d+\s+of\s+\d+"
    r"|organi[sz]ing\s+institute\s*:.*"
    r"|GATE\s+202\d\s*$"
    r"|copyright\s*©.*"
    r")$",
    re.IGNORECASE,
)
_Q_START_RE = re.compile(r"^\s*Q\.\s*(\d{1,2})(?:\b|\s|$)(.*)$", re.DOTALL)
_OPT_START_RE = re.compile(r"^\s*\(([A-D])\)(?:\s+(.*)|$)", re.DOTALL)
_INLINE_OPT_SPLIT_RE = re.compile(r"(?:^|\n|\s{2,})\(([A-D])\)\s+")


@dataclass
class PageSpan:
    page_idx: int
    y0: float
    y1: float


@dataclass
class ExtractedQuestion:
    q_no: int
    section: str                        # 'GA' | 'TECHNICAL'
    marks_hint: Optional[int]
    question_text: str
    option_a: Optional[str] = None
    option_b: Optional[str] = None
    option_c: Optional[str] = None
    option_d: Optional[str] = None
    has_diagram: bool = False
    diagram_path: Optional[str] = None
    option_a_img: Optional[str] = None
    option_b_img: Optional[str] = None
    option_c_img: Optional[str] = None
    option_d_img: Optional[str] = None
    page_start: int = 1
    page_end: int = 1
    content_hash: str = ""
    spans: List[PageSpan] = field(default_factory=list)
    # Internal raw layout info for diagram cropping
    _body_imgs: List[Tuple[int, pymupdf.Rect]] = field(default_factory=list)
    _opt_imgs: Dict[str, List[Tuple[int, pymupdf.Rect]]] = field(default_factory=dict)
    _body_draw_rects: List[Tuple[int, pymupdf.Rect]] = field(default_factory=list)
    _opt_positions: List[Tuple[int, str, float]] = field(default_factory=list)  # (page_idx, opt, y0)
    _raw_body_chunks: List[Tuple[int, float, float, str]] = field(default_factory=list)


@dataclass
class PaperParseResult:
    paper_path: Path
    page_count: int
    ga_heading_verified: bool
    actual_ga_position: str             # 'BEGINNING' | 'END' | 'UNKNOWN'
    ga_page_range: Optional[Tuple[int, int]]
    questions: List[ExtractedQuestion]
    warnings: List[str]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _normalize_for_hash(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "")
    s = s.lower()
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-").replace("−", "-")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _clean_text(text: str) -> str:
    if not text:
        return ""
    s = text.replace("\u00a0", " ")
    # Collapse trailing spaces on lines and >2 blank lines
    lines = [ln.rstrip() for ln in s.splitlines()]
    s = "\n".join(lines)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _is_faint_watermark_image(
    doc: pymupdf.Document,
    xref: int,
    smask: int,
    rect: pymupdf.Rect,
    page_rect: pymupdf.Rect,
) -> bool:
    """
    Detect page-specific large background watermarks that may use unique xrefs per page
    (e.g., IIT Roorkee 2025 green/cream shield watermark with a low-alpha smask).
    """
    if rect.width < 180 or rect.height < 180:
        return False
    if rect.width < page_rect.width * 0.35 and rect.height < page_rect.height * 0.30:
        return False
    # Check soft-mask transparency first (catches colored watermarks blended via smask)
    if smask and smask > 0:
        try:
            spix = pymupdf.Pixmap(doc, smask)
            simg = Image.frombytes("L" if spix.n == 1 else "RGB", [spix.width, spix.height], spix.samples).convert("L").resize((64, 64))
            spx = list(simg.get_flattened_data() if hasattr(simg, "get_flattened_data") else simg.getdata())
            mean_alpha = sum(spx) / len(spx)
            if mean_alpha < 90:  # < ~35% average opacity -> faint watermark
                return True
        except Exception:
            pass
    try:
        pix = pymupdf.Pixmap(doc, xref)
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        if pix.n > 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        mode = "RGB" if pix.n == 3 else "L"
        img = Image.frombytes(mode, [pix.width, pix.height], pix.samples)
        gray = img.convert("L").resize((64, 64), Image.Resampling.BILINEAR)
        pixels = list(gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata())
        mean_luma = sum(pixels) / len(pixels)
        dark_ratio = sum(1 for p in pixels if p < 120) / len(pixels)
        return mean_luma >= 210 and dark_ratio < 0.08
    except Exception:
        return False


def _find_watermark_xrefs(doc: pymupdf.Document) -> Set[int]:
    """
    Identify repeated logos/watermarks by:
      1. xref appearing on >= 40% of pages (min 3), OR
      2. identical (width, height, rounded rect) appearing on >= 40% of pages (min 3)
         — catches IIT Roorkee 2025 watermarks that embed a unique xref per page!, OR
      3. large faint/low-alpha background image.
    """
    n_pages = len(doc)
    if n_pages < 2:
        return set()
    xref_counts: Dict[int, int] = {}
    sig_pages: Dict[Tuple[int, int, int, int, int, int], Set[int]] = {}
    sig_to_xrefs: Dict[Tuple[int, int, int, int, int, int], Set[int]] = {}
    sample_info: Dict[int, Tuple[int, pymupdf.Rect, pymupdf.Rect]] = {}

    for pno, page in enumerate(doc):
        pr = page.rect
        imgs = page.get_images(full=False)
        seen_on_page = set()
        for im in imgs:
            xref, smask, iw, ih = im[0], im[1], im[2], im[3]
            if xref in seen_on_page:
                continue
            seen_on_page.add(xref)
            xref_counts[xref] = xref_counts.get(xref, 0) + 1
            rects = page.get_image_rects(xref)
            if rects:
                r = rects[0]
                if xref not in sample_info:
                    sample_info[xref] = (smask, r, pr)
                # Geometric signature (tolerates unique xref per page)
                sig = (iw, ih, round(r.x0 / 4), round(r.y0 / 4), round(r.x1 / 4), round(r.y1 / 4))
                sig_pages.setdefault(sig, set()).add(pno)
                sig_to_xrefs.setdefault(sig, set()).add(xref)

    threshold = max(3, int(n_pages * 0.4))
    wm = {xref for xref, cnt in xref_counts.items() if cnt >= threshold}
    for sig, pages_set in sig_pages.items():
        if len(pages_set) >= threshold:
            wm.update(sig_to_xrefs[sig])
    for xref, (smask, r, pr) in sample_info.items():
        if xref not in wm and _is_faint_watermark_image(doc, xref, smask, r, pr):
            wm.add(xref)
    return wm


def _strip_watermarks_doc(src_path: Path, watermark_xrefs: Set[int]) -> pymupdf.Document:
    """Open an in-memory PDF copy with watermark/logo images deleted for clean cropping."""
    doc = pymupdf.open(str(src_path))
    if watermark_xrefs:
        for page in doc:
            for xref in watermark_xrefs:
                try:
                    page.delete_image(xref)
                except Exception:
                    pass
    return doc


def _trim_whitespace(img: Image.Image, pad: int = 10, bg_thresh: int = 248) -> Image.Image:
    """Auto-trim near-white margins while preserving a small uniform padding."""
    rgb = img.convert("RGB")
    bg = Image.new("RGB", rgb.size, (255, 255, 255))
    diff = ImageChops.difference(rgb, bg)
    # Convert to grayscale and threshold out very light JPEG/antialiasing noise
    gray = diff.convert("L").point(lambda p: 255 if p > (255 - bg_thresh) else 0)
    bbox = gray.getbbox()
    if not bbox:
        return rgb
    x0 = max(0, bbox[0] - pad)
    y0 = max(0, bbox[1] - pad)
    x1 = min(rgb.width, bbox[2] + pad)
    y1 = min(rgb.height, bbox[3] + pad)
    return rgb.crop((x0, y0, x1, y1))


def _render_clip(doc: pymupdf.Document, page_idx: int, rect: pymupdf.Rect, dpi: int = 220) -> Optional[Image.Image]:
    page = doc[page_idx]
    pr = page.rect
    clip = pymupdf.Rect(
        max(pr.x0, rect.x0 - 4),
        max(pr.y0, rect.y0 - 4),
        min(pr.x1, rect.x1 + 4),
        min(pr.y1, rect.y1 + 4),
    )
    if clip.is_empty or clip.width < 8 or clip.height < 8:
        return None
    zoom = dpi / 72.0
    mat = pymupdf.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, clip=clip, alpha=False)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    return _trim_whitespace(img, pad=10)


def _image_thumb_hash(path: Path) -> str:
    """Compact deterministic hash of a cropped diagram thumbnail."""
    try:
        with Image.open(path) as im:
            small = im.convert("L").resize((24, 24), Image.Resampling.BILINEAR)
            return hashlib.sha256(small.tobytes()).hexdigest()[:12]
    except Exception:
        return ""


def _is_light_gray(rgb, min_val: float = 0.70, max_spread: float = 0.08) -> bool:
    if not rgb or len(rgb) != 3:
        return False
    lo, hi = min(rgb), max(rgb)
    return lo >= min_val and (hi - lo) <= max_spread


def _find_watermark_draw_rects(doc: pymupdf.Document) -> Set[Tuple[int, int, int, int]]:
    """Identify vector watermark bounding boxes that repeat identically across >= 3 pages."""
    n_pages = len(doc)
    if n_pages < 3:
        return set()
    counts: Dict[Tuple[int, int, int, int], int] = {}
    for page in doc:
        seen = set()
        for d in page.get_drawings():
            r = d.get("rect")
            if r is None or r.is_empty:
                continue
            key = (round(r.x0), round(r.y0), round(r.x1), round(r.y1))
            if key not in seen:
                seen.add(key)
                counts[key] = counts.get(key, 0) + 1
    threshold = max(3, int(n_pages * 0.4))
    return {k for k, cnt in counts.items() if cnt >= threshold}


def _is_meaningful_vector_drawing(
    d: dict,
    page_rect: pymupdf.Rect,
    watermark_draw_rects: Optional[Set[Tuple[int, int, int, int]]] = None,
) -> bool:
    """
    Filter out Word/PDF table border lines, page frames, repeating watermarks,
    light-gray background "GATE 20XX" text paths, and tiny specks.
    Keep curves, diagonal lines, filled shapes, and compact figure strokes.
    """
    rect = d.get("rect")
    if rect is None or rect.is_empty:
        return False
    # Ignore header/footer bands
    if rect.y1 < 80 or rect.y0 > page_rect.height - 60:
        return False
    # Ignore repeating vector boxes across pages (watermarks, headers, frames)
    if watermark_draw_rects:
        key = (round(rect.x0), round(rect.y0), round(rect.x1), round(rect.y1))
        if key in watermark_draw_rects:
            return False
    # Ignore huge page-spanning borders or full-width horizontal divider rules
    if rect.width > page_rect.width * 0.78 and rect.height < 4:
        return False
    if rect.height > page_rect.height * 0.78 and rect.width < 4:
        return False
    # Ignore tiny specks (e.g. 0.5x0.5 table corner caps)
    if rect.width < 3 and rect.height < 3:
        return False

    fill = d.get("fill")
    stroke = d.get("color")
    # Skip large light-gray vector watermark glyphs (e.g. diagonal "GATE 2024" text)
    if (rect.width > 35 or rect.height > 35) and (
        (_is_light_gray(fill) and stroke is None)
        or (_is_light_gray(stroke) and fill is None)
    ):
        return False

    items = d.get("items") or []
    has_non_white_fill = (
        fill is not None
        and len(fill) == 3
        and not _is_light_gray(fill, min_val=0.95, max_spread=0.05)
    )

    for it in items:
        kind = it[0]
        if kind in ("c", "qu"):  # Bezier curve or quad
            return True
        if kind == "l":  # Line segment — keep if diagonal
            p1, p2 = it[1], it[2]
            dx, dy = abs(p1.x - p2.x), abs(p1.y - p2.y)
            if dx > 2 and dy > 2:
                return True
        if kind == "re":  # Rectangle — keep only if colored fill & moderate size
            if has_non_white_fill and rect.width >= 10 and rect.height >= 10 and rect.width < 350 and rect.height < 300:
                return True
    # Also keep short interior non-diagonal filled shapes that look like bars/tiles
    if has_non_white_fill and 8 <= rect.width <= 300 and 8 <= rect.height <= 300:
        return True
    return False


def _strip_running_noise(text: str) -> str:
    kept: List[str] = []
    for raw_line in text.splitlines():
        ln = raw_line.strip()
        if not ln:
            continue
        if _FOOTER_HEADER_RE.match(ln):
            continue
        if _RANGE_HEADER_RE.match(ln) or _CARRY_MARKS_RE.search(ln):
            continue
        kept.append(ln)
    return "\n".join(kept).strip()


def _split_question_and_options(raw_chunks: List[Tuple[int, float, float, str]]) -> Tuple[str, Dict[str, str]]:
    """
    Split a question's collected text chunks into (question_text, {'A':..., 'B':..., 'C':..., 'D':...}).
    Works whether each option is in its own block, inline with others, or split across blocks.
    """
    # Filter out section banners that might sit at the tail of a question (e.g. Q.10 before CS section)
    cleaned_lines: List[str] = []
    for _, _, _, txt in raw_chunks:
        for line in txt.splitlines():
            ls = line.strip()
            if not ls:
                continue
            if _FOOTER_HEADER_RE.match(ls):
                continue
            if _RANGE_HEADER_RE.match(ls) or _CARRY_MARKS_RE.search(ls):
                continue
            if _SECTION_BANNER_RE.match(ls):
                continue
            cleaned_lines.append(ls)

    if not cleaned_lines:
        return "", {}

    # Walk lines tracking active option; stop at trailing section headers already filtered
    q_lines: List[str] = []
    opts: Dict[str, List[str]] = {}
    cur_opt: Optional[str] = None
    expected_next = ["A", "B", "C", "D"]
    seen_opts: Set[str] = set()

    for ln in cleaned_lines:
        # Handle multiple options on one line like "(A) 1   (B) 2   (C) 3   (D) 4"
        parts = _INLINE_OPT_SPLIT_RE.split(ln)
        if len(parts) > 1:
            # First element is text before first matched option marker
            prefix = parts[0].strip()
            if prefix:
                if cur_opt:
                    opts.setdefault(cur_opt, []).append(prefix)
                else:
                    q_lines.append(prefix)
            idx = 1
            while idx + 1 < len(parts):
                letter = parts[idx].upper()
                val = parts[idx + 1].strip()
                # Only treat as option marker if it follows sensible A->B->C->D order
                if letter in expected_next and letter not in seen_opts:
                    cur_opt = letter
                    seen_opts.add(letter)
                    opts.setdefault(cur_opt, [])
                    if val:
                        opts[cur_opt].append(val)
                else:
                    if cur_opt:
                        opts.setdefault(cur_opt, []).append(f"({letter}) {val}".strip())
                    else:
                        q_lines.append(f"({letter}) {val}".strip())
                idx += 2
            continue

        # Single line starting with (A)/(B)/(C)/(D)
        m = _OPT_START_RE.match(ln)
        if m:
            letter = m.group(1).upper()
            rest = (m.group(2) or "").strip()
            # Guard against body text containing "(A)" out of order before options exist
            if letter in expected_next and letter not in seen_opts:
                # Require A before B/C/D (or if A already seen, accept B/C/D in order)
                if not seen_opts and letter != "A":
                    q_lines.append(ln)
                    continue
                cur_opt = letter
                seen_opts.add(letter)
                opts.setdefault(cur_opt, [])
                if rest:
                    opts[cur_opt].append(rest)
                continue

        if cur_opt:
            opts.setdefault(cur_opt, []).append(ln)
        else:
            q_lines.append(ln)

    q_text = _clean_text("\n".join(q_lines))
    opt_dict = {k: _clean_text("\n".join(v)) for k, v in opts.items()}
    return q_text, opt_dict


def _extract_body_figures(
    page_idx: int,
    q_y_start: float,
    q_y_end: float,
    page_rect: pymupdf.Rect,
    imgs: List[pymupdf.Rect],
    drawings: List[pymupdf.Rect],
    text_blocks: List[Tuple[float, float, float, float, str]],
) -> List[pymupdf.Rect]:
    """
    Cluster genuine figure regions inside [q_y_start, q_y_end] on page_idx.
    Includes nearby tiny labels (like 'P', 'Q', 'R', 'S') when adjacent to images.
    """
    rects = [r for r in imgs if r.y1 > q_y_start - 4 and r.y0 < q_y_end + 4]
    draw_in_band = [r for r in drawings if r.y1 > q_y_start - 4 and r.y0 < q_y_end + 4]

    # Only include vector drawings as a figure if there are >= 3 meaningful drawing primitives
    # (or any image already present) — prevents single Stray curve/bullet from triggering a crop.
    if len(draw_in_band) >= 3:
        rects.extend(draw_in_band)
    elif imgs and draw_in_band:
        rects.extend(draw_in_band)

    if not rects:
        return []

    # Union all rects on this page within the question's body band
    u = pymupdf.Rect(rects[0])
    for r in rects[1:]:
        u |= r

    # If the figure is tiny (< 22x18 pt), check if it's just an inline equation glyph/symbol
    if u.width < 22 and u.height < 18 and len(draw_in_band) < 3:
        return []

    # Expand slightly to include very short diagram labels (e.g. P, Q, R, S, axis labels)
    # that sit within 18pt of the figure box
    for bx0, by0, bx1, by1, btxt in text_blocks:
        if by1 < q_y_start - 2 or by0 > q_y_end + 2:
            continue
        t = btxt.strip()
        if not t or len(t) > 12:
            continue
        if _OPT_START_RE.match(t) or _Q_START_RE.match(t):
            continue
        br = pymupdf.Rect(bx0, by0, bx1, by1)
        expanded = pymupdf.Rect(u.x0 - 14, u.y0 - 14, u.x1 + 14, u.y1 + 22)
        if expanded.intersects(br):
            u |= br

    return [u]


def _save_diagram_crops(
    clean_doc: pymupdf.Document,
    q: ExtractedQuestion,
    out_dir: Path,
    file_prefix: str,
    bank_root: Path,
) -> None:
    """Render tight, watermark-free PNG snapshots for body diagrams and/or image options."""
    out_dir.mkdir(parents=True, exist_ok=True)
    saved_any = False

    # 1. Body diagram(s)
    if q._body_imgs or len(q._body_draw_rects) >= 3:
        # Group by page
        pages_involved = sorted(
            {p for p, _ in q._body_imgs} | {p for p, _ in q._body_draw_rects}
        )
        rendered_parts: List[Image.Image] = []
        for pno in pages_involved:
            pr = clean_doc[pno].rect
            p_imgs = [r for p, r in q._body_imgs if p == pno]
            p_draws = [r for p, r in q._body_draw_rects if p == pno]
            # Span bounds on this page
            span = next((s for s in q.spans if s.page_idx == pno), None)
            y_lo = span.y0 if span else 75
            y_hi = span.y1 if span else pr.height - 60
            # Constrain to body region above first option (A) if option A is on the same page
            opt_a_y = next((y for p, o, y in q._opt_positions if p == pno and o == "A"), None)
            if opt_a_y is not None:
                y_hi = min(y_hi, opt_a_y - 2)
            # Gather text blocks for label expansion
            tblocks = [
                (b[0], b[1], b[2], b[3], b[4])
                for b in clean_doc[pno].get_text("blocks")
                if len(b) >= 5 and b[4].strip()
            ]
            fig_rects = _extract_body_figures(pno, y_lo, y_hi, pr, p_imgs, p_draws, tblocks)
            for fr in fig_rects:
                im = _render_clip(clean_doc, pno, fr, dpi=220)
                if im is not None and im.width >= 20 and im.height >= 16:
                    rendered_parts.append(im)

        if rendered_parts:
            if len(rendered_parts) == 1:
                final_img = rendered_parts[0]
            else:
                # Stitch multi-page diagram vertically with subtle gap
                max_w = max(im.width for im in rendered_parts)
                total_h = sum(im.height for im in rendered_parts) + 12 * (len(rendered_parts) - 1)
                final_img = Image.new("RGB", (max_w, total_h), (255, 255, 255))
                y = 0
                for im in rendered_parts:
                    final_img.paste(im, (0, y))
                    y += im.height + 12
            dest = out_dir / f"{file_prefix}.png"
            final_img.save(dest, optimize=True)
            q.diagram_path = str(dest.relative_to(bank_root).as_posix())
            saved_any = True

    # 2. Image-based options (A)-(D)
    for letter in ("A", "B", "C", "D"):
        rects_for_opt = q._opt_imgs.get(letter, [])
        if not rects_for_opt:
            continue
        # Use union of rects on the option's first page
        pno = rects_for_opt[0][0]
        same_page_rects = [r for p, r in rects_for_opt if p == pno]
        u = pymupdf.Rect(same_page_rects[0])
        for r in same_page_rects[1:]:
            u |= r
        im = _render_clip(clean_doc, pno, u, dpi=220)
        if im is not None and im.width >= 16 and im.height >= 16:
            dest = out_dir / f"{file_prefix}_opt{letter}.png"
            im.save(dest, optimize=True)
            setattr(q, f"option_{letter.lower()}_img", str(dest.relative_to(bank_root).as_posix()))
            saved_any = True

    q.has_diagram = saved_any


def _compute_content_hash(q: ExtractedQuestion, bank_root: Optional[Path] = None) -> str:
    """Normalized SHA-256 hash for GA deduplication (mixes diagram thumbnail hash if present)."""
    parts = [
        _normalize_for_hash(q.question_text),
        _normalize_for_hash(q.option_a or ""),
        _normalize_for_hash(q.option_b or ""),
        _normalize_for_hash(q.option_c or ""),
        _normalize_for_hash(q.option_d or ""),
    ]
    if bank_root is not None:
        for rel in (q.diagram_path, q.option_a_img, q.option_b_img, q.option_c_img, q.option_d_img):
            if rel:
                parts.append(f"IMG:{_image_thumb_hash(bank_root / rel)}")
    payload = "||".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# Main PDF Parser
# ---------------------------------------------------------------------------

def parse_question_paper(
    pdf_path: Path,
    only_ga: bool = False,
    expected_ga_position: str = "BEGINNING",
    crop_diagrams: bool = True,
    diagram_out_dir: Optional[Path] = None,
    bank_root: Optional[Path] = None,
    file_prefix_fn=None,
) -> PaperParseResult:
    """
    Parse a native-text GATE Pattern 4 PDF (2022-2026).

    If `only_ga=True`, stops extracting after the GA section is complete for speed
    when processing ~175 non-CS/DA papers strictly for General Aptitude.
    """
    doc = pymupdf.open(str(pdf_path))
    warnings: List[str] = []
    n_pages = len(doc)

    watermark_xrefs = _find_watermark_xrefs(doc)
    watermark_draw_rects = _find_watermark_draw_rects(doc)

    # First pass: collect ordered text blocks, non-watermark images, and vector drawings per page
    # Also detect exact GA heading location.
    ga_heading_page: Optional[int] = None
    ga_heading_y: Optional[float] = None
    ga_heading_verified = False

    # Flat stream of events: (page_idx, y0, kind, payload)
    # kind in ('text', 'img', 'draw')
    events: List[Tuple[int, float, str, object]] = []
    page_heights: Dict[int, float] = {}

    for pno in range(n_pages):
        page = doc[pno]
        pr = page.rect
        page_heights[pno] = pr.height

        # Text blocks
        blocks = page.get_text("blocks")
        for b in blocks:
            if len(b) < 5 or not b[4] or not b[4].strip():
                continue
            bx0, by0, bx1, by1, btxt = b[0], b[1], b[2], b[3], b[4]
            # Drop top running header & bottom footer bands
            if by1 < 68 or by0 > pr.height - 58:
                continue
            txt_clean = btxt.strip()
            if _FOOTER_HEADER_RE.match(txt_clean):
                continue
            if not ga_heading_verified and _GA_HEADING_RE.search(txt_clean):
                ga_heading_verified = True
                ga_heading_page = pno
                ga_heading_y = by0
            events.append((pno, by0, "text", (bx0, by0, bx1, by1, txt_clean)))

        # Non-watermark images
        for im in page.get_images(full=False):
            xref = im[0]
            if xref in watermark_xrefs:
                continue
            for r in page.get_image_rects(xref):
                # Ignore header/footer logos & tiny 1px spacers
                if r.y1 < 82 or r.y0 > pr.height - 60:
                    continue
                if r.width < 10 or r.height < 10:
                    continue
                events.append((pno, r.y0, "img", r))

        # Meaningful vector drawings (skip border boxes & watermarks)
        for d in page.get_drawings():
            if _is_meaningful_vector_drawing(d, pr, watermark_draw_rects):
                r = d["rect"]
                events.append((pno, r.y0, "draw", r))

    doc.close()

    # Sort events strictly by (page_idx, y0), BUT fix Word PDF export quirk where a
    # standalone left-column label "Q.36" has y0 ~12pt BELOW the first line of its own
    # right-column question body block (e.g. blank leading line in the left cell).
    raw_text_blocks_by_page: Dict[int, List[Tuple[float, float, float, float, str]]] = {}
    for pno, y0, kind, payload in events:
        if kind == "text":
            raw_text_blocks_by_page.setdefault(pno, []).append(payload)

    def _event_sort_key(e):
        pno, y0, kind, payload = e
        if kind == "text":
            bx0, by0, bx1, by1, txt = payload
            mq = _Q_START_RE.match(txt)
            if mq and bx0 < 110 and not (mq.group(2) or "").strip():
                # Look for a right-column non-option body block slightly above by0 (<= 38pt)
                for ox0, oy0, ox1, oy1, otxt in raw_text_blocks_by_page.get(pno, []):
                    if ox0 >= 105 and (by0 - 38.0) <= oy0 < by0 and oy1 >= by0 - 4.0:
                        if not _OPT_START_RE.match(otxt) and not _RANGE_HEADER_RE.match(otxt) and not _CARRY_MARKS_RE.search(otxt):
                            return (pno, oy0 - 0.5, 0)
        kind_order = 0 if kind == "text" else 1
        return (pno, y0, kind_order)

    events.sort(key=_event_sort_key)

    # Second pass: segment questions Q.1 .. Q.65
    # Collect raw graphics per question and route AFTER all text/option anchors are finalized!
    questions: List[ExtractedQuestion] = []
    q_raw_graphics: List[List[Tuple[int, pymupdf.Rect, str]]] = []
    cur_q: Optional[ExtractedQuestion] = None
    cur_graphics: List[Tuple[int, pymupdf.Rect, str]] = []
    cur_marks_hint: Optional[int] = None
    cur_section: str = "GA" if expected_ga_position == "BEGINNING" else "TECHNICAL"
    seen_q_nos: Set[int] = set()
    actual_ga_position = "UNKNOWN"

    def _finalize_current(end_page: int, end_y: float):
        nonlocal cur_q, cur_graphics
        if cur_q is None:
            return
        cur_q.page_end = end_page + 1
        if cur_q.spans and cur_q.spans[-1].page_idx == end_page:
            cur_q.spans[-1].y1 = end_y
        else:
            cur_q.spans.append(PageSpan(end_page, 70.0, end_y))

        q_text, opts = _split_question_and_options(cur_q._raw_body_chunks)
        cur_q.question_text = q_text
        cur_q.option_a = opts.get("A")
        cur_q.option_b = opts.get("B")
        cur_q.option_c = opts.get("C")
        cur_q.option_d = opts.get("D")
        questions.append(cur_q)
        q_raw_graphics.append(cur_graphics)
        cur_q = None
        cur_graphics = []

    def _route_all_graphics(q: ExtractedQuestion, graphics: List[Tuple[int, pymupdf.Rect, str]]):
        # First find earliest option (A) position across pages
        opt_a_anchor: Optional[Tuple[int, float]] = None
        for op, o, oy in sorted(q._opt_positions, key=lambda t: (t[0], t[2])):
            if o == "A":
                opt_a_anchor = (op, oy)
                break

        for pno, r, kind in graphics:
            # Determine if graphic sits in option zone (>= opt A start)
            in_opt_zone = False
            if opt_a_anchor is not None:
                ap, ay = opt_a_anchor
                if pno > ap or (pno == ap and r.y0 >= ay - 14):
                    in_opt_zone = True

            if in_opt_zone and kind == "img":
                opts_on_page = sorted(
                    [(o, oy) for op, o, oy in q._opt_positions if op == pno],
                    key=lambda t: t[1],
                )
                if opts_on_page:
                    # Pick the option whose y0 is closest at/above r.y0 (tolerance 18pt)
                    target_opt = opts_on_page[0][0]
                    for o, oy in opts_on_page:
                        if oy <= r.y0 + 18:
                            target_opt = o
                    q._opt_imgs.setdefault(target_opt, []).append((pno, r))
                    continue
                # If image is on a page strictly after option A without its own label, attach to last seen option
                last_opt = sorted(q._opt_positions, key=lambda t: (t[0], t[2]))[-1][1]
                q._opt_imgs.setdefault(last_opt, []).append((pno, r))
                continue

            if not in_opt_zone:
                if kind == "img":
                    q._body_imgs.append((pno, r))
                elif kind == "draw":
                    q._body_draw_rects.append((pno, r))

    for pno, y0, kind, payload in events:
        if kind == "text":
            bx0, by0, bx1, by1, txt = payload

            # Check for marks hint banners
            if _RANGE_HEADER_RE.match(txt) or _CARRY_MARKS_RE.search(txt):
                m_one = re.search(r"carry\s+(one|two|1|2)\s+mark", txt, re.IGNORECASE)
                if m_one:
                    tok = m_one.group(1).lower()
                    cur_marks_hint = 1 if tok in ("one", "1") else 2
                # Check if range header implies Q.11+ (entering technical section)
                m_rng = re.search(r"Q\.\s*(\d+)\s*(?:[-–—]|to)\s*Q\.\s*(\d+)", txt, re.IGNORECASE)
                if m_rng:
                    r_start = int(m_rng.group(1))
                    if r_start >= 11 and expected_ga_position == "BEGINNING":
                        if only_ga and cur_q is not None and cur_q.section == "GA":
                            _finalize_current(pno, by0)
                            break
                        cur_section = "TECHNICAL"
                    elif r_start >= 56 and expected_ga_position == "END":
                        cur_section = "GA"
                continue

            # Check for explicit General Aptitude heading
            if _GA_HEADING_RE.search(txt) and len(txt) < 80:
                if cur_q is not None and expected_ga_position == "END":
                    _finalize_current(pno, by0)
                cur_section = "GA"
                actual_ga_position = "BEGINNING" if len(seen_q_nos) <= 10 else "END"
                continue

            # Detect question start: "Q.1 ...", ensuring bx0 is near left margin (< 150 pt)
            mq = _Q_START_RE.match(txt)
            if mq and bx0 < 150:
                q_num = int(mq.group(1))
                rest = (mq.group(2) or "").strip()
                if 1 <= q_num <= 65 and q_num not in seen_q_nos:
                    if re.match(r"^[-–—]\s*Q\.", rest):
                        continue
                    if only_ga and expected_ga_position == "BEGINNING" and q_num >= 11 and 10 in seen_q_nos:
                        _finalize_current(pno, by0)
                        break

                    if cur_q is not None:
                        _finalize_current(pno, by0)

                    if expected_ga_position == "BEGINNING":
                        q_sec = "GA" if q_num <= 10 else "TECHNICAL"
                    elif expected_ga_position == "END":
                        q_sec = "GA" if q_num >= 56 else "TECHNICAL"
                    else:
                        q_sec = "TECHNICAL"

                    cur_section = q_sec
                    seen_q_nos.add(q_num)
                    cur_q = ExtractedQuestion(
                        q_no=q_num,
                        section=cur_section,
                        marks_hint=cur_marks_hint,
                        question_text="",
                        page_start=pno + 1,
                        page_end=pno + 1,
                        spans=[PageSpan(pno, by0, by1)],
                    )
                    cur_graphics = []
                    if rest:
                        cur_q._raw_body_chunks.append((pno, by0, by1, rest))
                        mo = _OPT_START_RE.match(rest)
                        if mo:
                            cur_q._opt_positions.append((pno, mo.group(1).upper(), by0))
                    continue

            # Regular text block belonging to current question
            if cur_q is not None:
                if cur_q.spans and cur_q.spans[-1].page_idx == pno:
                    cur_q.spans[-1].y1 = max(cur_q.spans[-1].y1, by1)
                else:
                    cur_q.spans.append(PageSpan(pno, by0, by1))
                for line_offset, raw_line in enumerate(txt.splitlines()):
                    mo = _OPT_START_RE.match(raw_line.strip())
                    if mo:
                        est_y = by0 + line_offset * 12.0
                        cur_q._opt_positions.append((pno, mo.group(1).upper(), est_y))
                cur_q._raw_body_chunks.append((pno, by0, by1, txt))

        elif kind in ("img", "draw"):
            if cur_q is not None:
                if cur_q.spans and cur_q.spans[-1].page_idx == pno:
                    cur_q.spans[-1].y1 = max(cur_q.spans[-1].y1, payload.y1)
                else:
                    cur_q.spans.append(PageSpan(pno, payload.y0, payload.y1))
                cur_graphics.append((pno, payload, kind))

    # Finalize last question
    if cur_q is not None:
        _finalize_current(cur_q.spans[-1].page_idx if cur_q.spans else n_pages - 1, page_heights.get(n_pages - 1, 792))

    # Now route all graphics using finalized option anchors!
    for q, gr in zip(questions, q_raw_graphics):
        _route_all_graphics(q, gr)

    # Determine actual GA position summary
    if ga_heading_verified and ga_heading_page is not None:
        if ga_heading_page <= max(1, int(n_pages * 0.25)):
            actual_ga_position = "BEGINNING"
        elif ga_heading_page >= int(n_pages * 0.65):
            actual_ga_position = "END"
    elif actual_ga_position == "UNKNOWN":
        ga_nums = [q.q_no for q in questions if q.section == "GA"]
        if ga_nums and max(ga_nums) <= 10:
            actual_ga_position = "BEGINNING"
        elif ga_nums and min(ga_nums) >= 56:
            actual_ga_position = "END"

    ga_pages = [q.page_start for q in questions if q.section == "GA"] + [q.page_end for q in questions if q.section == "GA"]
    ga_page_range = (min(ga_pages), max(ga_pages)) if ga_pages else None

    if only_ga:
        questions = [q for q in questions if q.section == "GA"]

    # Validate GA count
    ga_count = sum(1 for q in questions if q.section == "GA")
    if expected_ga_position != "NONE" and ga_count != 10:
        warnings.append(f"Expected 10 GA questions, found {ga_count}")
    if not ga_heading_verified and expected_ga_position != "NONE":
        warnings.append("GA section heading was not explicitly matched in text")

    # Crop diagrams using a watermark-stripped PDF copy (only if any question has candidate graphics)
    if crop_diagrams and diagram_out_dir is not None and bank_root is not None:
        needs_crop = any(
            q._body_imgs or q._opt_imgs or len(q._body_draw_rects) >= 3
            for q in questions
        )
        if needs_crop:
            clean_doc = _strip_watermarks_doc(pdf_path, watermark_xrefs)
            try:
                for q in questions:
                    if not (q._body_imgs or q._opt_imgs or len(q._body_draw_rects) >= 3):
                        continue
                    prefix = file_prefix_fn(q) if file_prefix_fn else f"Q{q.q_no:02d}"
                    _save_diagram_crops(clean_doc, q, diagram_out_dir, prefix, bank_root)
            finally:
                clean_doc.close()

    # Compute normalized SHA-256 hashes (after diagram cropping so diagram hashes are included)
    for q in questions:
        q.content_hash = _compute_content_hash(q, bank_root)

    return PaperParseResult(
        paper_path=pdf_path,
        page_count=n_pages,
        ga_heading_verified=ga_heading_verified,
        actual_ga_position=actual_ga_position,
        ga_page_range=ga_page_range,
        questions=questions,
        warnings=warnings,
    )
