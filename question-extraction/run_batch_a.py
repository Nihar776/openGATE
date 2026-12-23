"""
Batch A Extraction Runner — True Native-Text GATE Papers (2012, 2013, 2014, 2016, 2018).

Pure Python / PyMuPDF (zero ML / zero OCR):
  - Handles single-session PDFs (2012, 2018, online 2013/2014/2016)
  - Splits multi-session merged PDFs (2014 SET-1..9, 2016 Set-1..8 / CE1+CE2 / CS1+CS2)
  - Takes Booklet A only for 2013 multi-booklet A/B/C/D PDFs (CS, EC, EE, IN, ME)
  - Extracts ALL 55 technical Qs for CS + ALL 10 GA Qs for every paper/session
  - Matches integrated answer keys via parse_keys_integrated.py (or marks key_source='missing'
    when the official PDF omits keys, e.g. 2013)
  - Crops tight watermark-free PNG diagrams & option images
  - Deduplicates GA across papers in the same year using SHA-256 hash + text-only fuzzy overlap
  - Writes safely into question-bank/gate_master.db (replacing ONLY Batch A years) and re-exports CSVs
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import pymupdf
from PIL import Image, ImageChops

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parent
sys.path.insert(0, str(THIS_DIR))

from parse_keys import KeyEntry
from parse_keys_integrated import find_key_page_indices, parse_integrated_keys_for_pages
from parse_questions import _find_watermark_xrefs, _strip_watermarks_doc
from patterns import get_expected_ga_position, get_pattern_for_year
from schema import export_all_csvs, init_db, migrate_db

BATCH_A_YEARS = (2018, 2016, 2014, 2013, 2012)
QP_ROOT = REPO_ROOT / "pyps" / "question_papers"
OUT_ROOT = REPO_ROOT / "question-bank"
DB_PATH = OUT_ROOT / "gate_master.db"
CSV_DIR = OUT_ROOT / "csv"
DIAGRAM_ROOT = OUT_ROOT / "diagrams"
REPORT_PATH = OUT_ROOT / "batch_a_report.json"

_DASH_MAP = str.maketrans({
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2212": "-",
    "\xa0": " ",
})

_HEADER_FOOTER_RE = re.compile(
    r"^(?:"
    r"GATE\s+20\d{2}\b.*|"
    r"201[23]\s+.*|"
    r"(?:GA|CS|AE|AG|AR|BM|BT|CE|CH|CY|EC|EE|ES|EY|GG|IN|MA|ME|MN|MT|NM|PE|PH|PI|ST|TF|XE|XL)(?:[-\s]?(?:[A-D]|\(\d\)|\d|Set[-\s]*\d))?\s+\d{1,2}\s*/\s*\d{1,2}\s*$|"
    r"GA_AN_Online\s+\d+/\d+|"
    r"\d{1,2}\s*/\s*\d{1,2}\s*$|"
    r"Page\s+\d+\s+of\s+\d+.*|"
    r"END\s+OF\s+(?:THE\s+)?QUESTION\s+PAPER.*|"
    r"Space\s+for\s+Rough\s+Work.*|"
    r"Organis(?:ing|ing)\s+Institute.*|"
    r"SET\s*[-–]?\s*\d+\s*$"
    r")$",
    re.IGNORECASE,
)
_RANGE_HDR_RE = re.compile(
    r"^(?:Q\.?\s*\d{1,2}\s*[-–to]+\s*Q?\.?\s*\d{1,2}\b.*carry\b.*|"
    r"Common\s+Data\s+(?:for\s+)?Questions?\b.*|"
    r"Statement\s+for\s+Linked\s+Answer\s+Questions?\b.*|"
    r"Linked\s+Answer\s+Questions?\b.*)",
    re.IGNORECASE,
)
_GA_HDR_RE = re.compile(r"(?:General\s+Aptitude\s*\(GA\)\s*Questions|General\s+Aptitude\s*[-–:]?\s*(?:GA)?|^\s*GA\s*$)", re.IGNORECASE)
_Q_START_RE = re.compile(r"^\s*Q\.?\s*(\d{1,2})(?:\s*[\.\):\-]\s*|\s+|$)(.*)$", re.DOTALL)
_OPT_INLINE_RE = re.compile(r"(?:^|(?<=\s))\(([A-D])\)\s+")


def _norm_text(s: str) -> str:
    s = (s or "").translate(_DASH_MAP)
    s = s.replace("\r", "")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def _is_noise_line(line: str, y0: float, y1: float, page_h: float) -> bool:
    s = line.strip()
    if not s:
        return True
    if _HEADER_FOOTER_RE.match(s):
        return True
    # Running header/footer strip in top/bottom 5.5% margins
    if y1 < page_h * 0.055 and ("GATE" in s.upper() or "201" in s or "/" in s or "SET" in s.upper()):
        return True
    if y0 > page_h * 0.935 and (re.match(r"^[\d\s/A-Za-z\-()]+$", s) and len(s) < 40):
        return True
    if re.match(r"^Q\.?\s*\d{1,2}\s*[-–]\s*Q\.?\s*\d{1,2}\s+carry", s, re.I):
        return True
    if re.match(r"^(?:GA|CS|AE|AG|AR|BT|CE|CH|CY|EC|EE|GG|IN|MA|ME|MN|MT|PE|PH|PI|TF|XE|XL)\s*[-–]?\s*[A-D]?\s*\d{1,2}/\d{1,2}$", s, re.I):
        return True
    return False


def _trim_pil(img: Image.Image, pad: int = 6) -> Image.Image:
    rgb = img.convert("RGB")
    bg = Image.new("RGB", rgb.size, (255, 255, 255))
    diff = ImageChops.difference(rgb, bg)
    bbox = diff.getbbox()
    if not bbox:
        return rgb
    x0 = max(0, bbox[0] - pad)
    y0 = max(0, bbox[1] - pad)
    x1 = min(rgb.width, bbox[2] + pad)
    y1 = min(rgb.height, bbox[3] + pad)
    return rgb.crop((x0, y0, x1, y1))


def _img_thumb_sig(path: Optional[Path]) -> str:
    if not path or not path.exists():
        return ""
    try:
        im = Image.open(path).convert("L").resize((16, 16), Image.Resampling.BILINEAR)
        buf = bytes(im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata())
        return hashlib.sha1(buf).hexdigest()[:12]
    except Exception:
        return ""


def _compute_hash(q_text: str, opts: Dict[str, str], diag_sig: str) -> str:
    canon = " ".join(re.findall(r"[a-z0-9]+", (q_text or "").lower()))
    opt_s = "|".join(" ".join(re.findall(r"[a-z0-9]+", (opts.get(k, "") or "").lower())) for k in ("A", "B", "C", "D"))
    payload = f"{canon}||{opt_s}||{diag_sig}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass
class Segment:
    year: int
    paper_code: str
    shift: Optional[str]
    ga_set_no: Optional[int]
    page_start: int  # 0-based inclusive
    page_end: int    # 0-based exclusive
    key_pages: List[int] = field(default_factory=list)
    booklet_code: str = "A"
    note: str = ""


def _detect_ga_set_no(text: str) -> Optional[int]:
    m = re.search(r"(?:GA\s*Set|SET)\s*[-–]?\s*(\d{1,2})\b", text, re.I)
    return int(m.group(1)) if m else None


def split_pdf_into_segments(doc: pymupdf.Document, year: int, paper_code: str) -> List[Segment]:
    """Split a PDF into logical single-session segments (0-based [start, end))."""
    n = len(doc)
    if n == 0:
        return []

    if year == 2013:
        # Multi-booklet A/B/C/D: take booklet A only (stop before booklet B starts)
        start = 0
        end = n
        found_a = False
        b_pat = re.compile(rf"\b{re.escape(paper_code)}\s*[-–]\s*B\b")
        a_pat = re.compile(rf"\b{re.escape(paper_code)}\s*[-–]\s*A\b")
        for i in range(n):
            head = "\n".join(doc[i].get_text("text").splitlines()[:5])
            if not found_a and a_pat.search(head):
                found_a = True
                start = i
            elif found_a and b_pat.search(head):
                end = i
                break
        if found_a and end > start:
            return [Segment(year=year, paper_code=paper_code, shift=None, ga_set_no=None,
                            page_start=start, page_end=end, note="Booklet A only")]
        return [Segment(year=year, paper_code=paper_code, shift=None, ga_set_no=None, page_start=0, page_end=n)]

    if year in (2012, 2018):
        kp = find_key_page_indices(doc, (0, n), year)
        ga_txt = "\n".join(doc[i].get_text("text") for i in range(min(4, n)))
        gs = _detect_ga_set_no(ga_txt)
        return [Segment(year=year, paper_code=paper_code, shift=None, ga_set_no=gs,
                        page_start=0, page_end=n, key_pages=kp)]

    if year == 2014:
        # Split on "Key / Range" pages — each session ends right on its key page
        key_ends: List[int] = []
        for i in range(n):
            if re.search(r"Key\s*/\s*Range", _norm_text(doc[i].get_text("text")), re.I):
                key_ends.append(i)
        if not key_ends:
            return [Segment(year=year, paper_code=paper_code, shift=None, ga_set_no=None, page_start=0, page_end=n)]
        segs: List[Segment] = []
        prev = 0
        for idx, ke in enumerate(key_ends, 1):
            end = ke + 1
            seg_txt = "\n".join(doc[p].get_text("text") for p in range(prev, min(end, prev + 8)))
            gs = _detect_ga_set_no(seg_txt)
            shift = f"S{idx}" if len(key_ends) > 1 else None
            segs.append(Segment(year=year, paper_code=paper_code, shift=shift, ga_set_no=gs,
                                page_start=prev, page_end=end, key_pages=[ke]))
            prev = end
        return segs

    if year == 2016:
        # Split on pages starting a new "General Aptitude [-–] GA Set-X" after a key page
        starts: List[int] = [0]
        saw_key_since_start = False
        for i in range(n):
            t = _norm_text(doc[i].get_text("text"))
            if re.search(r"Q\.?\s*No\.?\s+Type\s+Section", t, re.I):
                saw_key_since_start = True
            elif saw_key_since_start and re.search(r"General\s+Aptitude\s*[-–:]?\s*GA\s*Set", t, re.I):
                starts.append(i)
                saw_key_since_start = False
        segs = []
        for idx, s in enumerate(starts):
            e = starts[idx + 1] if idx + 1 < len(starts) else n
            kp = find_key_page_indices(doc, (s, e), year)
            ga_txt = "\n".join(doc[p].get_text("text") for p in range(s, min(e, s + 3)))
            gs = _detect_ga_set_no(ga_txt)
            shift = f"S{idx + 1}" if len(starts) > 1 else None
            segs.append(Segment(year=year, paper_code=paper_code, shift=shift, ga_set_no=gs,
                                page_start=s, page_end=e, key_pages=kp))
        return segs

    return [Segment(year=year, paper_code=paper_code, shift=None, ga_set_no=None, page_start=0, page_end=n)]


@dataclass
class ExtractedQ:
    q_no: int            # Normalized 1..65 (for 2014/2016/2018: GA=1..10, TECH=11..65)
    raw_q_no: int        # Original printed number in PDF
    section: str         # 'GA' or 'TECHNICAL'
    question_text: str
    option_a: str
    option_b: str
    option_c: str
    option_d: str
    marks: Optional[int]
    page_start: int      # 1-based page in source PDF
    page_end: int
    diagram_path: Optional[str] = None
    option_imgs: Dict[str, str] = field(default_factory=dict)
    has_diagram: bool = False
    content_hash: str = ""


def _split_question_and_options(full_text: str) -> Tuple[str, Dict[str, str]]:
    """Split question stem from (A), (B), (C), (D) options cleanly (handles stacked and same-line)."""
    txt = _norm_text(full_text)
    matches = list(_OPT_INLINE_RE.finditer(txt))
    # Keep the FIRST in-order sequence A -> B -> C -> D near the end
    seq: List[re.Match] = []
    target_idx = 0
    letters = ("A", "B", "C", "D")
    # Search backwards? Actually forward greedy matching of A, B, C, D after stem
    # Prefer the LAST occurrence of (A) that is followed by (B), (C), (D) in order
    candidates_a = [m for m in matches if m.group(1) == "A"]
    best_seq: List[re.Match] = []
    for ma in reversed(candidates_a):
        cur = [ma]
        pos = ma.end()
        ok = True
        for want in ("B", "C", "D"):
            nxt = None
            for m in matches:
                if m.start() >= pos and m.group(1) == want:
                    nxt = m
                    break
            if nxt is None:
                ok = False
                break
            cur.append(nxt)
            pos = nxt.end()
        if ok:
            best_seq = cur
            break

    opts = {"A": "", "B": "", "C": "", "D": ""}
    if not best_seq:
        return txt, opts

    stem = txt[: best_seq[0].start()].strip()
    for i, letter in enumerate(letters):
        s_pos = best_seq[i].end()
        e_pos = best_seq[i + 1].start() if i + 1 < 4 else len(txt)
        opts[letter] = _norm_text(txt[s_pos:e_pos])
    return stem, opts


def parse_segment_questions(
    src_doc: pymupdf.Document,
    seg: Segment,
    paper_id: str,
    only_ga: bool,
    crop_diagrams: bool = True,
) -> Tuple[List[ExtractedQ], bool, str]:
    """Parse questions and diagrams from a segment [seg.page_start, seg.page_end)."""
    key_page_set = set(seg.key_pages)
    q_pages = [p for p in range(seg.page_start, seg.page_end) if p not in key_page_set]
    if not q_pages:
        return [], False, "NONE"

    # Build a clean slice doc for watermark detection across this segment
    wm_xrefs = _find_watermark_xrefs(src_doc) if len(src_doc) >= 2 else set()
    clean_doc = src_doc
    if wm_xrefs:
        try:
            clean_doc = _strip_watermarks_doc(Path(src_doc.name), wm_xrefs)
        except Exception:
            clean_doc = src_doc

    is_continuous_65 = seg.year in (2012, 2013)
    ga_heading_seen = False
    # Current section state while scanning pages
    cur_section = "TECHNICAL" if is_continuous_65 else "GA"
    in_instructions = False
    seen_tech_restart = False
    last_raw_qno = 0
    seen_ga_count = 0

    # Collect ordered events (page_idx, y0, kind, payload)
    # kind='text' -> (x0, y0, x1, y1, text)
    # kind='img'  -> (x0, y0, x1, y1, xref)
    events: List[Tuple[int, float, str, tuple]] = []
    for pno in q_pages:
        pg = src_doc[pno]
        ph = pg.rect.height
        pw = pg.rect.width
        raw_text = pg.get_text("text")
        # Skip pure instruction pages (e.g. "General Instructions during Examination")
        if re.search(r"General\s+Instructions(?:\s+during\s+Examination)?", raw_text, re.I) and not re.search(r"(?m)^\s*Q\.?\s*1\b", raw_text):
            continue
        if len(raw_text.strip()) < 25 and not pg.get_images(full=False):
            continue

        for b in pg.get_text("blocks"):
            x0, y0, x1, y1, btxt, _bno, btype = b
            if btype != 0:
                continue
            cleaned_lines = [ln for ln in (_norm_text(btxt)).splitlines() if not _is_noise_line(ln, y0, y1, ph)]
            txt = "\n".join(cleaned_lines).strip()
            if not txt:
                continue
            events.append((pno, y0, "text", (x0, y0, x1, y1, txt)))

        if crop_diagrams:
            for im in pg.get_images(full=False):
                xref = im[0]
                if xref in wm_xrefs:
                    continue
                for r in pg.get_image_rects(xref):
                    # Skip tiny icons / full-page backgrounds / header logos
                    if r.width < 28 or r.height < 20:
                        continue
                    if r.width > pw * 0.92 and r.height > ph * 0.85:
                        continue
                    if r.y1 < ph * 0.06 or r.y0 > ph * 0.94:
                        continue
                    events.append((pno, r.y0, "img", (r.x0, r.y0, r.x1, r.y1, xref)))

    # Sort events by page, then y0 — snapping standalone left-column "Q.N" labels upward
    # when Word places the body block up to 38pt ABOVE its label (e.g. 2014_CS_S2 Q.5, 2025_CS2 Q.56).
    raw_text_by_page: Dict[int, List[Tuple[float, float, float, float, str]]] = defaultdict(list)
    for pno, _y0, kind, payload in events:
        if kind == "text":
            raw_text_by_page[pno].append(payload)

    def _evt_key(e):
        pno, y0, kind, payload = e
        if kind == "text":
            bx0, by0, bx1, by1, btxt = payload
            mq = _Q_START_RE.match(btxt)
            if mq and bx0 < 110 and not (mq.group(2) or "").strip():
                for ox0, oy0, ox1, oy1, otxt in raw_text_by_page.get(pno, []):
                    if ox0 >= bx1 - 4.0 and (by0 - 38.0) <= oy0 < by0 and oy1 >= by0 - 4.0:
                        if not _OPT_INLINE_RE.match(otxt) and not _RANGE_HDR_RE.match(otxt):
                            return (pno, oy0 - 0.5, 0, ox0)
            return (pno, y0, 0, bx0)
        return (pno, y0, 1, payload[0])

    events.sort(key=_evt_key)

    # Walk events and build raw question records
    records: List[dict] = []
    cur: Optional[dict] = None
    pending_ctx: List[str] = []  # e.g. Common Data / Linked Answer statements

    def _flush():
        nonlocal cur
        if cur is not None:
            records.append(cur)
            cur = None

    for pno, y0, kind, payload in events:
        if kind == "img":
            if cur is not None:
                cur["imgs"].append((pno, payload[0], payload[1], payload[2], payload[3]))
            continue

        x0, _y0, x1, y1, txt = payload
        # Check section switch headings
        if re.search(r"General\s+Aptitude\s*(?:\(GA\)\s*Questions|[-–:]\s*GA|\(GA\))", txt, re.I):
            _flush()
            ga_heading_seen = True
            cur_section = "GA"
            last_raw_qno = 0
            pending_ctx = []
            continue
        if re.match(r"^\s*GA\s*$", txt):
            ga_heading_seen = True
            if not is_continuous_65 and cur_section != "GA":
                _flush()
                cur_section = "GA"
            continue

        # Range/marks header -> detect section restart for 2014/2016/2018!
        if re.search(r"Q\.?\s*1\s*[-–]\s*Q\.?\s*25\s+carry", txt, re.I):
            _flush()
            cur_section = "TECHNICAL"
            seen_tech_restart = True
            last_raw_qno = 0
            pending_ctx = []
            continue
        if re.search(r"Q\.?\s*26\s*[-–]\s*Q\.?\s*55\s+carry", txt, re.I):
            _flush()
            cur_section = "TECHNICAL"
            continue
        if re.search(r"Q\.?\s*(?:1|56)\s*[-–]\s*Q\.?\s*(?:5|60)\s+carry", txt, re.I):
            if "56" in txt:
                _flush()
                ga_heading_seen = True
                cur_section = "GA"
            continue
        if re.search(r"Q\.?\s*(?:6|61)\s*[-–]\s*Q\.?\s*(?:10|65)\s+carry", txt, re.I):
            continue

        # Preserve Common Data / Linked Answer preamble for upcoming question(s)
        if re.match(r"^(?:Common\s+Data|Statement\s+for\s+Linked\s+Answer)", txt, re.I):
            _flush()
            pending_ctx = [txt]
            continue

        # Split block into lines in case multiple Qs appear in a single text block.
        # Fix PyMuPDF block merge quirk (e.g. AE2012 Q.60) where a standalone "Q.60" line
        # sits AFTER the question stem inside the same block.
        lines = txt.splitlines()
        if len(lines) >= 2 and not _Q_START_RE.match(lines[0]):
            for li_idx, ln_s in enumerate(lines[1:], 1):
                if re.match(r"^Q\.?\s*\d{1,2}\s*$", ln_s.strip()):
                    lines = [ln_s] + lines[:li_idx] + lines[li_idx + 1:]
                    break
        for li, line in enumerate(lines):
            # Ignore stray page markers inside multi-line blocks
            mq = _Q_START_RE.match(line)
            if mq and x0 < 150:
                qnum = int(mq.group(1))
                rest = (mq.group(2) or "").strip()
                # Guard against false positives like "Q.1 – Q.5" or "Q.10 carry" or "Q.5 above"
                if rest and re.match(r"^(?:[-–]|to\b|and\b|carry\b|belong\b|above\b|below\b|is\b|of\b)", rest, re.I):
                    if cur is not None:
                        cur["lines"].append(line)
                    continue
                if 1 <= qnum <= 65:
                    # For non-continuous papers (2014/2016/2018), detect GA->TECH transition
                    if not is_continuous_65:
                        if cur_section == "GA" and qnum == 1 and last_raw_qno >= 8:
                            cur_section = "TECHNICAL"
                            seen_tech_restart = True
                            last_raw_qno = 0
                        # Early stop if only_ga and we entered TECHNICAL!
                        if only_ga and cur_section == "TECHNICAL":
                            _flush()
                            break
                    else:
                        # Continuous 2012/2013
                        if qnum >= 56:
                            cur_section = "GA"
                            ga_heading_seen = True
                        else:
                            cur_section = "TECHNICAL"

                    # Avoid duplicate re-trigger on same question number within same section
                    if cur is not None and cur["raw_qno"] == qnum and cur["section"] == cur_section:
                        if rest:
                            cur["lines"].append(rest)
                        continue

                    # Ignore out-of-order tiny numbers inside question bodies (e.g. "Q. 1" reference)
                    if last_raw_qno > 0 and qnum < last_raw_qno - 1 and not (qnum == 1 and cur_section == "TECHNICAL"):
                        if cur is not None:
                            cur["lines"].append(line)
                        continue

                    _flush()
                    if is_continuous_65:
                        norm_qno = qnum
                        marks = 1 if (1 <= qnum <= 25 or 56 <= qnum <= 60) else 2
                    else:
                        norm_qno = qnum if cur_section == "GA" else (qnum + 10)
                        if cur_section == "GA":
                            marks = 1 if qnum <= 5 else 2
                        else:
                            marks = 1 if qnum <= 25 else 2

                    cur = {
                        "raw_qno": qnum,
                        "q_no": norm_qno,
                        "section": cur_section,
                        "marks": marks,
                        "lines": (pending_ctx + ([rest] if rest else [])),
                        "imgs": [],
                        "p_start": pno + 1,
                        "p_end": pno + 1,
                        "y_start": y0,
                    }
                    # Clear pending_ctx only for non-common-data after 1 use? Keep for next linked Q!
                    if pending_ctx and not re.search(r"(?:Common\s+Data|Linked\s+Answer)", pending_ctx[0], re.I):
                        pending_ctx = []
                    last_raw_qno = qnum
                    continue

            if cur is not None:
                if cur["section"] == "TECHNICAL" and only_ga:
                    continue
                cur["lines"].append(line)
                cur["p_end"] = pno + 1
            elif pending_ctx and not re.match(r"^(?:Q\.\s*\d)", line):
                pending_ctx.append(line)

        if only_ga and not is_continuous_65 and cur_section == "TECHNICAL" and (seen_tech_restart or seen_ga_count >= 10):
            break

    _flush()

    # Build ExtractedQ objects & crop diagrams
    out: List[ExtractedQ] = []
    seen_norm: Set[int] = set()
    for rec in records:
        if only_ga and rec["section"] != "GA":
            continue
        if rec["q_no"] in seen_norm:
            continue
        seen_norm.add(rec["q_no"])

        full_text = "\n".join(rec["lines"]).strip()
        stem, opts = _split_question_and_options(full_text)

        diag_rel: Optional[str] = None
        diag_abs: Optional[Path] = None
        if crop_diagrams and rec["imgs"]:
            # Group imgs on same page into a tight bounding box crop
            by_page: Dict[int, List[Tuple[float, float, float, float]]] = defaultdict(list)
            for ipno, ix0, iy0, ix1, iy1 in rec["imgs"]:
                by_page[ipno].append((ix0, iy0, ix1, iy1))
            first_p = sorted(by_page.keys())[0]
            boxes = by_page[first_p]
            u = pymupdf.Rect(
                min(b[0] for b in boxes) - 4,
                min(b[1] for b in boxes) - 4,
                max(b[2] for b in boxes) + 4,
                max(b[3] for b in boxes) + 4,
            )
            pg = clean_doc[first_p]
            u = u & pg.rect
            if u.width >= 20 and u.height >= 16:
                subdir = "technical" if seg.paper_code == "CS" else "ga"
                folder = f"{seg.paper_code}_{seg.shift}" if seg.shift else seg.paper_code
                fname = f"{paper_id.replace('GATE', '')}_{rec['section']}_Q{rec['q_no']:02d}.png"
                out_dir = DIAGRAM_ROOT / subdir / str(seg.year) / folder
                out_dir.mkdir(parents=True, exist_ok=True)
                diag_abs = out_dir / fname
                pix = pg.get_pixmap(clip=u, dpi=180, alpha=False)
                pil = Image.open(io.BytesIO(pix.tobytes("png")))
                pil = _trim_pil(pil)
                pil.save(str(diag_abs))
                diag_rel = diag_abs.relative_to(OUT_ROOT).as_posix()

        dsig = _img_thumb_sig(diag_abs)
        chash = _compute_hash(stem, opts, dsig)

        out.append(ExtractedQ(
            q_no=rec["q_no"],
            raw_q_no=rec["raw_qno"],
            section=rec["section"],
            question_text=stem,
            option_a=opts["A"],
            option_b=opts["B"],
            option_c=opts["C"],
            option_d=opts["D"],
            marks=rec["marks"],
            page_start=rec["p_start"],
            page_end=rec["p_end"],
            diagram_path=diag_rel,
            has_diagram=bool(diag_rel),
            content_hash=chash,
        ))

    if clean_doc is not src_doc:
        try:
            clean_doc.close()
        except Exception:
            pass

    actual_ga_pos = "END" if is_continuous_65 else "BEGINNING"
    return out, ga_heading_seen, actual_ga_pos


def discover_batch_a_pdfs() -> List[Tuple[int, str, Path]]:
    items: List[Tuple[int, str, Path]] = []
    for pdf in sorted(QP_ROOT.rglob("*.pdf")):
        m = re.search(r"(2012|2013|2014|2016|2018)", pdf.stem)
        if not m:
            continue
        yr = int(m.group(1))
        code = pdf.parent.name.upper()
        items.append((yr, code, pdf))
    # Sort: year DESC, CS first inside each year (so CS owns canonical GA PNGs)
    items.sort(key=lambda t: (-t[0], 0 if t[1] == "CS" else 1, t[1], t[2].name))
    return items


def _dedup_suffix(qid_counts: Dict[str, int], base: str) -> str:
    if base not in qid_counts:
        qid_counts[base] = 1
        return base
    qid_counts[base] += 1
    return f"{base}_{qid_counts[base]}"


def main() -> int:
    t0 = time.time()
    conn = init_db(DB_PATH, reset=False)
    migrate_db(conn)

    # Clear ONLY Batch A years so 2022-2026 remains 100% untouched
    placeholders = ",".join("?" for _ in BATCH_A_YEARS)
    conn.execute(f"DELETE FROM question_appearances WHERE exam_year IN ({placeholders})", BATCH_A_YEARS)
    conn.execute(f"DELETE FROM answer_keys WHERE question_id IN (SELECT question_id FROM questions WHERE exam_year IN ({placeholders}))", BATCH_A_YEARS)
    conn.execute(f"DELETE FROM questions WHERE exam_year IN ({placeholders})", BATCH_A_YEARS)
    conn.execute(f"DELETE FROM papers WHERE exam_year IN ({placeholders})", BATCH_A_YEARS)
    conn.commit()

    pdfs = discover_batch_a_pdfs()
    print(f"Found {len(pdfs)} Batch A PDFs across {BATCH_A_YEARS}")

    stats = {
        "pdfs_processed": 0,
        "segments_processed": 0,
        "tech_extracted": 0,
        "ga_raw_seen": 0,
        "ga_unique_stored": 0,
        "ga_duplicates_skipped": 0,
        "ga_fuzzy_merged": 0,
        "diagrams_saved": 0,
        "keys_matched": 0,
        "keys_missing": 0,
        "mta_count": 0,
    }
    ga_by_year: Dict[int, int] = defaultdict(int)
    tech_by_paper: Dict[str, int] = {}
    warnings: List[dict] = []
    # Track exact (year, session_no, q_no) -> qid for deterministic same-shift GA merges
    # (safe even when has_diagram=1 because it is the exact same official exam session!)
    ga_session_slot: Dict[Tuple[int, int, int], str] = {}
    ga_hash_to_qid: Dict[Tuple[int, str], str] = {}
    ga_year_qno_pool: Dict[Tuple[int, int], List[str]] = defaultdict(list)
    used_paper_ids: Dict[str, int] = {}

    for yr, code, pdf_path in pdfs:
        rel_pdf = pdf_path.relative_to(REPO_ROOT).as_posix()
        try:
            doc = pymupdf.open(pdf_path)
        except Exception as e:
            warnings.append({"pdf": rel_pdf, "error": str(e)})
            continue

        segs = split_pdf_into_segments(doc, yr, code)
        stats["pdfs_processed"] += 1
        pat = get_pattern_for_year(yr)
        exp_ga_pos = get_expected_ga_position(yr) or "NONE"
        only_ga = (code != "CS")

        for seg_idx, seg in enumerate(segs):
            stats["segments_processed"] += 1
            # Build unique paper_id (handles CE1/CE2 files AND multi-session merged PDFs)
            shift = seg.shift
            if not shift:
                m_sh = re.search(r"([12])$", pdf_path.stem)
                if m_sh and code in ("CE", "CS", "EC", "EE", "ME", "GG", "XE", "XL"):
                    shift = f"S{m_sh.group(1)}"
            base_pid = f"GATE{yr}_{code}_{shift}" if shift else f"GATE{yr}_{code}"
            paper_id = _dedup_suffix(used_paper_ids, base_pid)

            qs, ga_ok, actual_ga_pos = parse_segment_questions(
                doc, seg, paper_id=paper_id, only_ga=only_ga, crop_diagrams=True
            )
            key_entries: List[KeyEntry] = []
            if seg.key_pages:
                key_entries = parse_integrated_keys_for_pages(
                    doc, seg.key_pages, yr, rel_pdf, booklet_code=seg.booklet_code
                )
            key_map: Dict[int, KeyEntry] = {k.q_no: k for k in key_entries}

            ga_qs = [q for q in qs if q.section == "GA"]
            tech_qs = [q for q in qs if q.section == "TECHNICAL"]

            if len(ga_qs) != 10:
                warnings.append({"paper_id": paper_id, "pdf": rel_pdf, "warning": f"Expected 10 GA Qs, found {len(ga_qs)}"})
            if not only_ga and len(tech_qs) != 55:
                warnings.append({"paper_id": paper_id, "pdf": rel_pdf, "warning": f"Expected 55 TECH Qs, found {len(tech_qs)}"})

            status = "ok" if (len(ga_qs) == 10 and (only_ga or len(tech_qs) == 55)) else "partial"
            conn.execute(
                """
                INSERT INTO papers (
                    paper_id, exam_year, paper_code, shift, session_no, pattern_id,
                    expected_questions, expected_marks, expected_ga_position, actual_ga_position,
                    ga_heading_verified, total_questions_found, ga_questions_found, tech_questions_found,
                    source_qp_pdf, source_key_pdf, extraction_status, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    paper_id, yr, code, shift, seg.ga_set_no, pat.pattern_id,
                    pat.expected_questions, pat.expected_marks, exp_ga_pos, actual_ga_pos,
                    1 if ga_ok else 0, len(qs), len(ga_qs), len(tech_qs),
                    rel_pdf, rel_pdf if key_entries else None, status,
                    seg.note or f"Batch A native-text; pages {seg.page_start+1}-{seg.page_end}",
                ),
            )

            for q in qs:
                ke = key_map.get(q.q_no)
                if q.section == "TECHNICAL":
                    qid = f"TECH_{paper_id}_Q{q.q_no:02d}"
                    q_type = ke.q_type if ke else "UNKNOWN"
                    marks = ke.marks if (ke and ke.marks) else q.marks
                    conn.execute(
                        """
                        INSERT INTO questions (
                            question_id, section, exam_year, paper_code, shift, session_no,
                            question_no, q_type, marks, question_text, option_a, option_b, option_c, option_d,
                            has_diagram, diagram_path, option_a_img, option_b_img, option_c_img, option_d_img,
                            content_hash, source_pdf, source_page_start, source_page_end, appearance_count,
                            extraction_method, question_snapshot_path
                        ) VALUES (?, 'TECHNICAL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, ?, ?, ?, ?, 1, 'native_text', NULL)
                        """,
                        (
                            qid, yr, code, shift, seg.ga_set_no,
                            q.q_no, q_type, marks, q.question_text,
                            q.option_a, q.option_b, q.option_c, q.option_d,
                            1 if q.has_diagram else 0, q.diagram_path,
                            q.content_hash, rel_pdf, q.page_start, q.page_end,
                        ),
                    )
                    if q.diagram_path:
                        stats["diagrams_saved"] += 1
                    stats["tech_extracted"] += 1
                    tech_by_paper[paper_id] = tech_by_paper.get(paper_id, 0) + 1
                    _insert_key(conn, qid, ke, rel_pdf, stats)
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO question_appearances
                            (question_id, paper_id, exam_year, paper_code, shift, session_no, question_no, marks)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (qid, paper_id, yr, code, shift, seg.ga_set_no, q.q_no, marks),
                    )
                else:
                    stats["ga_raw_seen"] += 1
                    hkey = (yr, q.content_hash)
                    dedup_qid = ga_hash_to_qid.get(hkey)

                    # Secondary check: exact SAME (year, session_no, q_no) slot (>= 0.80 Jaccard,
                    # safe even with diagrams — fixes Q.10 dupes where sibling PDFs embed slightly
                    # different diagram resolutions/headers!)
                    if dedup_qid is None and seg.ga_set_no is not None:
                        skey = (yr, seg.ga_set_no, q.q_no)
                        if skey in ga_session_slot:
                            cand = ga_session_slot[skey]
                            row = conn.execute(
                                "SELECT question_text FROM questions WHERE question_id=?", (cand,)
                            ).fetchone()
                            if row:
                                t1 = set(re.findall(r"[a-z0-9]+", (row["question_text"] or "").lower()))
                                t2 = set(re.findall(r"[a-z0-9]+", (q.question_text or "").lower()))
                                if t1 and t2 and (len(t1 & t2) / len(t1 | t2)) >= 0.80:
                                    dedup_qid = cand
                                    ga_hash_to_qid[hkey] = cand
                                    stats["ga_fuzzy_merged"] += 1

                    # Tertiary check: fuzzy text-only dedup within same (year, q_no)
                    if dedup_qid is None and not q.has_diagram:
                        t2 = set(re.findall(r"[a-z0-9]+", (q.question_text or "").lower()))
                        if len(t2) >= 5:
                            for cand in ga_year_qno_pool.get((yr, q.q_no), []):
                                row = conn.execute(
                                    "SELECT question_text, has_diagram FROM questions WHERE question_id=?", (cand,)
                                ).fetchone()
                                if not row or row["has_diagram"]:
                                    continue
                                t1 = set(re.findall(r"[a-z0-9]+", (row["question_text"] or "").lower()))
                                if t1 and (len(t1 & t2) / len(t1 | t2)) >= 0.85:
                                    dedup_qid = cand
                                    ga_hash_to_qid[hkey] = cand
                                    stats["ga_fuzzy_merged"] += 1
                                    break

                    marks = ke.marks if (ke and ke.marks) else q.marks
                    if dedup_qid is not None:
                        stats["ga_duplicates_skipped"] += 1
                        conn.execute(
                            "UPDATE questions SET appearance_count = appearance_count + 1 WHERE question_id=?",
                            (dedup_qid,),
                        )
                        # Backfill integrated key if existing row is missing its key and this sibling has one!
                        if ke is not None:
                            cur_k = conn.execute(
                                "SELECT key_source FROM answer_keys WHERE question_id=? AND is_active=1",
                                (dedup_qid,),
                            ).fetchone()
                            if cur_k and cur_k["key_source"] == "missing":
                                conn.execute("DELETE FROM answer_keys WHERE question_id=?", (dedup_qid,))
                                conn.execute("UPDATE questions SET q_type=? WHERE question_id=?", (ke.q_type, dedup_qid))
                                _insert_key(conn, dedup_qid, ke, rel_pdf, stats, adjust_missing=True)
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO question_appearances
                                (question_id, paper_id, exam_year, paper_code, shift, session_no, question_no, marks)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (dedup_qid, paper_id, yr, code, shift, seg.ga_set_no, q.q_no, marks),
                        )
                    else:
                        stag = f"S{seg.ga_set_no}" if seg.ga_set_no else (shift or code)
                        qid = f"GA_{yr}_{stag}_{q.content_hash[:8].upper()}"
                        # Guard rare hash prefix collision
                        if conn.execute("SELECT 1 FROM questions WHERE question_id=?", (qid,)).fetchone():
                            qid = f"GA_{yr}_{code}_Q{q.q_no:02d}_{q.content_hash[:6].upper()}"
                        q_type = ke.q_type if ke else "UNKNOWN"
                        conn.execute(
                            """
                            INSERT INTO questions (
                                question_id, section, exam_year, paper_code, shift, session_no,
                                question_no, q_type, marks, question_text, option_a, option_b, option_c, option_d,
                                has_diagram, diagram_path, option_a_img, option_b_img, option_c_img, option_d_img,
                                content_hash, source_pdf, source_page_start, source_page_end, appearance_count,
                                extraction_method, question_snapshot_path
                            ) VALUES (?, 'GA', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, ?, ?, ?, ?, 1, 'native_text', NULL)
                            """,
                            (
                                qid, yr, code, shift, seg.ga_set_no,
                                q.q_no, q_type, marks, q.question_text,
                                q.option_a, q.option_b, q.option_c, q.option_d,
                                1 if q.has_diagram else 0, q.diagram_path,
                                q.content_hash, rel_pdf, q.page_start, q.page_end,
                            ),
                        )
                        if q.diagram_path:
                            stats["diagrams_saved"] += 1
                        ga_hash_to_qid[hkey] = qid
                        if seg.ga_set_no is not None:
                            ga_session_slot.setdefault((yr, seg.ga_set_no, q.q_no), qid)
                        ga_year_qno_pool[(yr, q.q_no)].append(qid)
                        stats["ga_unique_stored"] += 1
                        ga_by_year[yr] += 1
                        _insert_key(conn, qid, ke, rel_pdf, stats)
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO question_appearances
                                (question_id, paper_id, exam_year, paper_code, shift, session_no, question_no, marks)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (qid, paper_id, yr, code, shift, seg.ga_set_no, q.q_no, marks),
                        )

            if stats["segments_processed"] % 20 == 0 or not only_ga:
                print(
                    f"  [{stats['segments_processed']:3d}] {paper_id:18s} | GA={len(ga_qs):2d} TECH={len(tech_qs):2d} | keys={len(key_entries):2d} | uniq_GA={stats['ga_unique_stored']}"
                )

        doc.close()

    conn.commit()
    csv_counts = export_all_csvs(conn, CSV_DIR)

    # Full DB totals after merge
    db_totals = {
        "papers": conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0],
        "questions_total": conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0],
        "questions_technical": conn.execute("SELECT COUNT(*) FROM questions WHERE section='TECHNICAL'").fetchone()[0],
        "questions_ga": conn.execute("SELECT COUNT(*) FROM questions WHERE section='GA'").fetchone()[0],
        "keys_integrated": conn.execute("SELECT COUNT(*) FROM answer_keys WHERE key_source='integrated'").fetchone()[0],
        "keys_final": conn.execute("SELECT COUNT(*) FROM answer_keys WHERE key_source='final'").fetchone()[0],
        "keys_missing": conn.execute("SELECT COUNT(*) FROM answer_keys WHERE key_source='missing'").fetchone()[0],
    }
    conn.close()

    elapsed = round(time.time() - t0, 2)
    report = {
        "years_extracted": list(BATCH_A_YEARS),
        "elapsed_seconds": elapsed,
        "stats": stats,
        "ga_unique_by_year": {str(k): ga_by_year[k] for k in sorted(ga_by_year, reverse=True)},
        "technical_by_paper": tech_by_paper,
        "warnings_count": len(warnings),
        "warnings": warnings[:50],
        "db_totals_after_merge": db_totals,
        "csv_row_counts": csv_counts,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("\n=== BATCH A EXTRACTION SUMMARY ===")
    print(f"Elapsed:                {elapsed}s")
    print(f"PDFs / Segments:        {stats['pdfs_processed']} / {stats['segments_processed']}")
    print(f"Technical (CS):         {stats['tech_extracted']} -> {tech_by_paper}")
    print(f"GA raw -> unique:       {stats['ga_raw_seen']} -> {stats['ga_unique_stored']} (dup={stats['ga_duplicates_skipped']}, fuzzy={stats['ga_fuzzy_merged']})")
    print(f"GA unique by year:      {report['ga_unique_by_year']}")
    print(f"Diagrams saved:         {stats['diagrams_saved']}")
    print(f"Keys matched / missing: {stats['keys_matched']} / {stats['keys_missing']} (MTA: {stats['mta_count']})")
    print(f"Warnings:               {len(warnings)}")
    print(f"Combined DB totals:     {db_totals}")
    return 0


def _insert_key(
    conn, qid: str, ke: Optional[KeyEntry], rel_pdf: str, stats: dict, adjust_missing: bool = False
) -> None:
    if ke is not None:
        if adjust_missing:
            stats["keys_missing"] = max(0, stats["keys_missing"] - 1)
        stats["keys_matched"] += 1
        if ke.is_mta:
            stats["mta_count"] += 1
        conn.execute(
            """
            INSERT OR REPLACE INTO answer_keys
                (question_id, correct_options, nat_min, nat_max, nat_ranges_json, is_mta, key_source, is_active, raw_answer_text, source_key_pdf)
            VALUES (?, ?, ?, ?, ?, ?, 'integrated', 1, ?, ?)
            """,
            (
                qid, ke.correct_options_json, ke.nat_min, ke.nat_max,
                ke.nat_ranges_json, 1 if ke.is_mta else 0, ke.raw_answer, rel_pdf,
            ),
        )
    else:
        stats["keys_missing"] += 1
        conn.execute(
            """
            INSERT OR REPLACE INTO answer_keys
                (question_id, correct_options, nat_min, nat_max, nat_ranges_json, is_mta, key_source, is_active, raw_answer_text, source_key_pdf)
            VALUES (?, NULL, NULL, NULL, NULL, 0, 'missing', 1, NULL, ?)
            """,
            (qid, rel_pdf),
        )


if __name__ == "__main__":
    raise SystemExit(main())
