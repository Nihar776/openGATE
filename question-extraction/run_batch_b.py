"""
Batch B Extraction Runner — Hybrid / Image-Wrapped GATE Papers (2020, 2017, 2015).

Strategy (100% offline, zero cloud API, zero LLM hallucination):
  - Native PyMuPDF reads structural question anchors, question types, marks, and native keys:
      * 2020: `Q.No. N` + `(A)`..`(D)` + embedded crisp images + native text key table (w/ session #)
      * 2017: `Question Number : N  Correct : M  Wrong : W` + 1 full-Q PNG + native text key (18/28)
              (note: 2017 uses continuous 1..65 with TECH 1..55 FIRST and GA 56..65 at END!)
      * 2015: `Question Number : N  Question Type : MCQ|NAT` + crisp stem PNG +
              100% deterministic GREEN-CHECKMARK pixel detection for MCQs +
              native `Correct Answer : <val>` text for NATs! (Multi-session PDFs split cleanly.)
  - Batched Windows OCR (`ocr_extract.py` -> `win_ocr.ps1`) reads text from cropped question
    snapshots to populate searchable `question_text` and enable GA deduplication.
  - Every question retains its tight, watermark-free PNG snapshot in `question_snapshot_path`
    (and `diagram_path` is left NULL unless needed, avoiding duplicate UI rendering; wait:
     `has_diagram=1` whenever a snapshot exists so UIs know to render the image cleanly!).
  - Replaces ONLY Batch B years (2020, 2017, 2015) in `question-bank/gate_master.db` and
    re-exports all 7 CSVs.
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

from ocr_extract import ocr_images_batch
from parse_keys import KeyEntry, parse_answer_value, parse_nat_ranges
from parse_keys_integrated import find_key_page_indices, parse_integrated_keys_for_pages
from parse_questions import _find_watermark_xrefs, _strip_watermarks_doc
from patterns import get_pattern_for_year
from schema import export_all_csvs, init_db, migrate_db

BATCH_B_YEARS = (2020, 2017, 2015)
QP_ROOT = REPO_ROOT / "pyps" / "question_papers"
OUT_ROOT = REPO_ROOT / "question-bank"
DB_PATH = OUT_ROOT / "gate_master.db"
CSV_DIR = OUT_ROOT / "csv"
SNAP_ROOT = OUT_ROOT / "snapshots"
REPORT_PATH = OUT_ROOT / "batch_b_report.json"

_OPT_RE = re.compile(r"(?:^|\n)\s*\(([A-D])\)\s*")


def _trim_pil(img: Image.Image, pad: int = 6) -> Image.Image:
    rgb = img.convert("RGB")
    bg = Image.new("RGB", rgb.size, (255, 255, 255))
    diff = ImageChops.difference(rgb, bg)
    bbox = diff.getbbox()
    if not bbox:
        return rgb
    return rgb.crop((
        max(0, bbox[0] - pad),
        max(0, bbox[1] - pad),
        min(rgb.width, bbox[2] + pad),
        min(rgb.height, bbox[3] + pad),
    ))


def _stitch_vertical(images: List[Image.Image], gap: int = 6) -> Image.Image:
    if not images:
        return Image.new("RGB", (10, 10), (255, 255, 255))
    if len(images) == 1:
        return images[0]
    w = max(im.width for im in images)
    h = sum(im.height for im in images) + gap * (len(images) - 1)
    canvas = Image.new("RGB", (w, h), (255, 255, 255))
    y = 0
    for im in images:
        canvas.paste(im.convert("RGB"), (0, y))
        y += im.height + gap
    return canvas


def _img_thumb_sig(path: Optional[Path]) -> str:
    if not path or not path.exists():
        return ""
    try:
        im = Image.open(path).convert("L").resize((24, 12), Image.Resampling.BILINEAR)
        buf = bytes(im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata())
        return hashlib.sha1(buf).hexdigest()[:12]
    except Exception:
        return ""


def _compute_hash(q_text: str, opt_dict: Dict[str, str], snap_sig: str) -> str:
    canon = " ".join(re.findall(r"[a-z0-9]+", (q_text or "").lower()))
    if len(canon) >= 25:
        opts_s = "|".join(" ".join(re.findall(r"[a-z0-9]+", (opt_dict.get(k, "") or "").lower())) for k in ("A", "B", "C", "D"))
        return hashlib.sha256(f"{canon}||{opts_s}".encode("utf-8")).hexdigest()[:16]
    return hashlib.sha256(f"{canon}||{snap_sig}".encode("utf-8")).hexdigest()[:16]


def _split_ocr_options(ocr_text: str) -> Tuple[str, Dict[str, str]]:
    """Best-effort split of OCR'd snapshot text into (stem, {A,B,C,D})."""
    txt = (ocr_text or "").strip()
    opts = {"A": "", "B": "", "C": "", "D": ""}
    # Find last in-order (A) .. (B) .. (C) .. (D)
    pat = re.compile(r"(?:^|[\s\n])\(([A-D])\)[\s\.]*")
    ms = list(pat.finditer(txt))
    cands_a = [m for m in ms if m.group(1) == "A"]
    best: List[re.Match] = []
    for ma in reversed(cands_a):
        cur = [ma]
        pos = ma.end()
        ok = True
        for want in ("B", "C", "D"):
            nxt = next((m for m in ms if m.start() >= pos and m.group(1) == want), None)
            if not nxt:
                ok = False
                break
            cur.append(nxt)
            pos = nxt.end()
        if ok:
            best = cur
            break
    if not best:
        return txt, opts
    stem = txt[: best[0].start()].strip()
    for i, let in enumerate(("A", "B", "C", "D")):
        s = best[i].end()
        e = best[i + 1].start() if i + 1 < 4 else len(txt)
        opts[let] = txt[s:e].strip()
    return stem, opts


def _render_clip(page: pymupdf.Page, rect: pymupdf.Rect, dpi: int = 180) -> Optional[Image.Image]:
    r = rect & page.rect
    if r.width < 18 or r.height < 12:
        return None
    pix = page.get_pixmap(clip=r, dpi=dpi, alpha=False)
    return _trim_pil(Image.open(io.BytesIO(pix.tobytes("png"))), pad=4)


def _snap_path(year: int, paper_id: str, section: str, q_no: int) -> Tuple[Path, str]:
    subdir = "technical" if ("_CS" in paper_id) else "ga"
    out_dir = SNAP_ROOT / subdir / str(year) / paper_id.replace(f"GATE{year}_", "")
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"{paper_id.replace('GATE', '')}_{section}_Q{q_no:02d}.png"
    return p, p.relative_to(OUT_ROOT).as_posix()


@dataclass
class RawSnapQ:
    q_no: int
    raw_q_no: int
    section: str
    marks: Optional[int]
    q_type_hint: Optional[str]
    page_start: int
    page_end: int
    snap_abs: Path
    snap_rel: str
    inline_key: Optional[KeyEntry] = None
    ocr_text: str = ""
    stem: str = ""
    opts: Dict[str, str] = field(default_factory=lambda: {"A": "", "B": "", "C": "", "D": ""})
    content_hash: str = ""


# ---------------------------------------------------------------------------
# 2020 EXTRACTOR (Q.No. N + (A)-(D) labels + embedded images + native keys)
# ---------------------------------------------------------------------------
def extract_2020_paper(
    doc: pymupdf.Document,
    paper_id: str,
    rel_pdf: str,
    only_ga: bool,
) -> Tuple[List[RawSnapQ], Dict[int, KeyEntry], Optional[int]]:
    n = len(doc)
    key_pages = find_key_page_indices(doc, (0, n), 2020)
    keys = parse_integrated_keys_for_pages(doc, key_pages, 2020, rel_pdf, normalize_to_65=True)
    key_map = {k.q_no: k for k in keys}
    sess_no = next((k.session_no for k in keys if k.session_no is not None), None)
    key_set = set(key_pages)

    wm_xrefs = _find_watermark_xrefs(doc)
    # Find all `Q.No. N` anchors in reading order across non-key pages
    anchors: List[Tuple[int, float, int]] = []  # (pno, y0, raw_qno)
    for pno in range(n):
        if pno in key_set:
            continue
        pg = doc[pno]
        for b in pg.get_text("blocks"):
            if b[6] != 0:
                continue
            m = re.match(r"^\s*Q\.?\s*No\.?\s*(\d{1,2})\s*$", b[4].strip(), re.I)
            if m:
                anchors.append((pno, b[1], int(m.group(1))))

    out: List[RawSnapQ] = []
    cur_sec = "GA"
    last_raw = 0
    seen_q: Set[int] = set()
    for idx, (pno, y0, raw_q) in enumerate(anchors):
        if cur_sec == "GA" and raw_q == 1 and last_raw >= 8:
            cur_sec = "TECHNICAL"
        if only_ga and cur_sec == "TECHNICAL":
            break
        q_no = raw_q if cur_sec == "GA" else (raw_q + 10)
        if q_no in seen_q:
            continue
        seen_q.add(q_no)
        last_raw = raw_q

        if idx + 1 < len(anchors):
            epno, ey0, _ = anchors[idx + 1]
        else:
            epno = (min(key_set) - 1) if key_set else (n - 1)
            ey0 = doc[epno].rect.height - 25

        # Collect clipped regions across [pno..epno]
        crops: List[Image.Image] = []
        for cp in range(pno, epno + 1):
            cpg = doc[cp]
            top = (y0 - 4) if cp == pno else 20.0
            bot = (ey0 - 4) if cp == epno else (cpg.rect.height - 25.0)
            # Exclude copyright footer / headers if any
            if bot - top < 12:
                continue
            # Restrict x to content area (ignore page margins, keep (A)-(D) labels + images!)
            clip = pymupdf.Rect(42.0, top, min(cpg.rect.width - 20.0, 560.0), bot)
            im = _render_clip(cpg, clip, dpi=180)
            if im and im.height >= 12:
                crops.append(im)

        if not crops:
            continue
        snap_abs, snap_rel = _snap_path(2020, paper_id, cur_sec, q_no)
        _stitch_vertical(crops, gap=4).save(str(snap_abs))
        ke = key_map.get(q_no)
        marks = ke.marks if (ke and ke.marks) else (1 if (raw_q <= 5 if cur_sec == "GA" else raw_q <= 25) else 2)
        out.append(RawSnapQ(
            q_no=q_no, raw_q_no=raw_q, section=cur_sec, marks=marks,
            q_type_hint=ke.q_type if ke else None,
            page_start=pno + 1, page_end=epno + 1,
            snap_abs=snap_abs, snap_rel=snap_rel,
        ))
    return out, key_map, sess_no


# ---------------------------------------------------------------------------
# 2017 EXTRACTOR (Question Number : N + Correct : M + 1 PNG/Q + native key)
# ---------------------------------------------------------------------------
def extract_2017_paper(
    doc: pymupdf.Document,
    paper_id: str,
    rel_pdf: str,
    only_ga: bool,
) -> Tuple[List[RawSnapQ], Dict[int, KeyEntry], Optional[int]]:
    n = len(doc)
    key_pages = find_key_page_indices(doc, (0, n), 2017)
    keys = parse_integrated_keys_for_pages(doc, key_pages, 2017, rel_pdf, normalize_to_65=False)
    key_map = {k.q_no: k for k in keys}
    key_set = set(key_pages)

    wm_xrefs = _find_watermark_xrefs(doc)
    clean_doc = doc
    if wm_xrefs:
        try:
            clean_doc = _strip_watermarks_doc(Path(doc.name), wm_xrefs)
        except Exception:
            clean_doc = doc

    # Find all `Question Number : N  Correct : M` anchors (continuous 1..65, GA is 56..65!)
    # Note: 2017 PDFs occasionally split 2-digit numbers across a newline (e.g. `3\n             5`)
    anchors: List[Tuple[int, float, float, int, int]] = []  # (pno, y0, y1, q_no, marks)
    qn_re = re.compile(r"Question\s+Number\s*:\s*(\d(?:\s*\d)?)(?:.*?Correct\s*:\s*(\d))?", re.S | re.I)
    for pno in range(n):
        if pno in key_set:
            continue
        pg = doc[pno]
        for b in pg.get_text("blocks"):
            if b[6] != 0:
                continue
            m = qn_re.search(b[4])
            if m:
                qno = int(re.sub(r"\s+", "", m.group(1)))
                mk = int(m.group(2)) if m.group(2) else (1 if (qno <= 25 or 56 <= qno <= 60) else 2)
                if 1 <= qno <= 65:
                    anchors.append((pno, b[1], b[3], qno, mk))
    # Sort strictly top-to-bottom (2017 PDFs list blocks in reverse y order on page!)
    anchors.sort(key=lambda t: (t[0], t[1]))

    out: List[RawSnapQ] = []
    seen_q: Set[int] = set()
    for idx, (pno, y0, y1, qno, marks) in enumerate(anchors):
        sec = "GA" if qno >= 56 else "TECHNICAL"
        if only_ga and sec != "GA":
            continue
        if qno in seen_q:
            continue
        seen_q.add(qno)

        if idx + 1 < len(anchors):
            epno, ey0, _, _, _ = anchors[idx + 1]
        else:
            epno = (min(key_set) - 1) if key_set else (n - 1)
            ey0 = doc[epno].rect.height - 20

        # Render from clean_doc (watermark-free!)
        crops: List[Image.Image] = []
        for cp in range(pno, min(epno, pno + 1) + 1):
            cpg = clean_doc[cp]
            top = (y1 + 2) if cp == pno else 15.0
            bot = (ey0 - 4) if cp == epno else (cpg.rect.height - 15.0)
            if bot - top < 16:
                continue
            clip = pymupdf.Rect(8.0, top, cpg.rect.width - 8.0, bot)
            im = _render_clip(cpg, clip, dpi=180)
            if im and im.height >= 12:
                crops.append(im)

        if not crops:
            continue
        snap_abs, snap_rel = _snap_path(2017, paper_id, sec, qno)
        _stitch_vertical(crops, gap=4).save(str(snap_abs))
        ke = key_map.get(qno)
        out.append(RawSnapQ(
            q_no=qno, raw_q_no=qno, section=sec, marks=ke.marks if (ke and ke.marks) else marks,
            q_type_hint=ke.q_type if ke else None,
            page_start=pno + 1, page_end=epno + 1,
            snap_abs=snap_abs, snap_rel=snap_rel,
        ))

    if clean_doc is not doc:
        try:
            clean_doc.close()
        except Exception:
            pass
    return out, key_map, None


# ---------------------------------------------------------------------------
# 2015 EXTRACTOR (multi-session + green-checkmark MCQ + inline NAT text!)
# ---------------------------------------------------------------------------
def _detect_2015_mcq_answer(page: pymupdf.Page, opt_y_top: float, opt_y_bot: float) -> Optional[str]:
    """Detect which of A/B/C/D has the green checkmark icon under `Options :`."""
    h = opt_y_bot - opt_y_top
    if h < 40:
        return None
    # Sample 4 horizontal bands below `Options :` (each row is ~19.1pt tall)
    row_h = min(20.0, max(16.0, h / 4.2))
    best_let = None
    best_score = 0
    for i, let in enumerate(("A", "B", "C", "D")):
        y0 = opt_y_top + i * row_h
        y1 = y0 + row_h
        if y1 > page.rect.height:
            break
        clip = pymupdf.Rect(10.0, y0, 120.0, y1)
        pix = page.get_pixmap(clip=clip, dpi=120, alpha=False)
        im = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        px = list(im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata())
        green = sum(1 for r, g, b in px if g > 105 and g > r + 25 and g > b + 20)
        if green > best_score and green >= 40:
            best_score = green
            best_let = let
    return best_let


def split_2015_sessions(doc: pymupdf.Document) -> List[Tuple[int, int, str]]:
    """Split multi-session 2015 PDFs on `Question Paper Name:` pages."""
    starts: List[Tuple[int, str]] = []
    for i, pg in enumerate(doc):
        t = pg.get_text("text")
        if "Question Paper Name" in t:
            m = re.search(r"Question Paper Name\s*:\s*([^\n]+)", t)
            label = m.group(1).strip() if m else f"Session {len(starts)+1}"
            starts.append((i, label))
    if not starts:
        return [(0, len(doc), "")]
    out: List[Tuple[int, int, str]] = []
    for idx, (s, lbl) in enumerate(starts):
        e = starts[idx + 1][0] if idx + 1 < len(starts) else len(doc)
        out.append((s, e, lbl))
    return out


def extract_2015_session(
    doc: pymupdf.Document,
    p_start: int,
    p_end: int,
    paper_id: str,
    rel_pdf: str,
    only_ga: bool,
) -> Tuple[List[RawSnapQ], Dict[int, KeyEntry]]:
    """Extract one 2015 session [p_start, p_end) with green-tick MCQ + inline NAT keys."""
    events: List[Tuple[int, float, float, str, str]] = []  # (pno, y0, y1, kind, text)
    qh_re = re.compile(r"Question\s+Number\s*:\s*(\d{1,2})\s+Question\s+Type\s*:\s*(MCQ|NAT)", re.I)
    for pno in range(p_start, p_end):
        pg = doc[pno]
        for b in pg.get_text("blocks"):
            if b[6] != 0:
                continue
            t = b[4].strip()
            if not t:
                continue
            if qh_re.search(t):
                events.append((pno, b[1], b[3], "q", t))
            elif re.match(r"^Options\s*:?\s*$", t, re.I):
                events.append((pno, b[1], b[3], "opt", t))
            elif re.search(r"Correct\s+Answer\s*:", t, re.I):
                events.append((pno, b[1], b[3], "ans", t))
    events.sort(key=lambda e: (e[0], e[1]))

    q_idxs = [i for i, e in enumerate(events) if e[3] == "q"]
    out: List[RawSnapQ] = []
    key_map: Dict[int, KeyEntry] = {}
    seen_q: Set[int] = set()

    for qi_pos, ei in enumerate(q_idxs):
        pno, y0, y1, _, qtxt = events[ei]
        m = qh_re.search(qtxt)
        if not m:
            continue
        qno = int(m.group(1))
        qtype = m.group(2).upper()
        # 2015 continuous 1..65: GA is 1..10, TECH is 11..65
        sec = "GA" if qno <= 10 else "TECHNICAL"
        if only_ga and sec != "GA":
            break
        if qno in seen_q:
            continue
        seen_q.add(qno)

        next_ei = q_idxs[qi_pos + 1] if qi_pos + 1 < len(q_idxs) else len(events)
        sub = events[ei + 1 : next_ei]
        opt_evt = next((e for e in sub if e[3] == "opt"), None)
        ans_evt = next((e for e in sub if e[3] == "ans"), None)

        # Stem ends right at `Options :` (MCQ) or `Correct Answer :` (NAT)
        end_evt = opt_evt or ans_evt
        if end_evt:
            epno, ey0 = end_evt[0], end_evt[1]
        elif next_ei < len(events):
            epno, ey0 = events[next_ei][0], events[next_ei][1]
        else:
            epno, ey0 = p_end - 1, doc[p_end - 1].rect.height - 20

        crops: List[Image.Image] = []
        for cp in range(pno, min(epno, pno + 1) + 1):
            cpg = doc[cp]
            top = (y1 + 1) if cp == pno else 10.0
            bot = (ey0 - 1) if cp == epno else (cpg.rect.height - 10.0)
            if bot - top < 14:
                continue
            clip = pymupdf.Rect(8.0, top, cpg.rect.width - 8.0, bot)
            im = _render_clip(cpg, clip, dpi=180)
            if im and im.height >= 12:
                crops.append(im)

        if not crops:
            continue
        snap_abs, snap_rel = _snap_path(2015, paper_id, sec, qno)
        _stitch_vertical(crops, gap=4).save(str(snap_abs))

        marks = 1 if (qno <= 5 or 11 <= qno <= 35) else 2
        ke: Optional[KeyEntry] = None
        if qtype == "MCQ" and opt_evt:
            opno, _, oy1 = opt_evt[0], opt_evt[1], opt_evt[2]
            ob = (doc[opno].rect.height - 10)
            # Limit bottom to next event on same page
            if next_ei < len(events) and events[next_ei][0] == opno:
                ob = min(ob, events[next_ei][1])
            ans_let = _detect_2015_mcq_answer(doc[opno], oy1, ob)
            if not ans_let and opno + 1 < p_end:
                # Options wrapped to next page (rare!)
                ans_let = _detect_2015_mcq_answer(doc[opno + 1], 10.0, 120.0)
            if ans_let:
                ke = KeyEntry(
                    q_no=qno, session_no=None, q_type="MCQ", section_raw=sec,
                    raw_answer=ans_let, correct_options=[ans_let], nat_min=None, nat_max=None,
                    is_mta=False, marks=marks, source_key_pdf=rel_pdf, nat_ranges=None,
                )
        elif qtype == "NAT" and ans_evt:
            raw_a = re.sub(r"^.*?Correct\s+Answer\s*:\s*", "", ans_evt[4], flags=re.I | re.S).strip()
            raw_a = re.sub(r"\s+", " ", raw_a)
            if not raw_a and ans_evt[0] + 1 < p_end:
                # Answer value wrapped onto top of next page (e.g. 2015_CS S1 Q.38='5', Q.58='-1')
                nxt_blocks = sorted(
                    (b for b in doc[ans_evt[0] + 1].get_text("blocks") if b[6] == 0 and b[4].strip()),
                    key=lambda b: b[1],
                )
                for nb in nxt_blocks[:2]:
                    nt = nb[4].strip()
                    if re.search(r"Question\s+Number", nt, re.I):
                        break
                    raw_a = re.sub(r"\s+", " ", nt)
                    if raw_a:
                        break
            opts, nmin, nmax, mta = parse_answer_value("NAT", raw_a)
            nranges = parse_nat_ranges(raw_a) if not mta else None
            if mta or nmin is not None or nranges:
                ke = KeyEntry(
                    q_no=qno, session_no=None, q_type="NAT", section_raw=sec,
                    raw_answer=raw_a, correct_options=opts, nat_min=nmin, nat_max=nmax,
                    is_mta=mta, marks=marks, source_key_pdf=rel_pdf, nat_ranges=nranges,
                )
        if ke:
            key_map[qno] = ke

        out.append(RawSnapQ(
            q_no=qno, raw_q_no=qno, section=sec, marks=marks,
            q_type_hint=qtype, page_start=pno + 1, page_end=epno + 1,
            snap_abs=snap_abs, snap_rel=snap_rel, inline_key=ke,
        ))
    return out, key_map


def discover_batch_b_pdfs() -> List[Tuple[int, str, Path]]:
    items: List[Tuple[int, str, Path]] = []
    for pdf in sorted(QP_ROOT.rglob("*.pdf")):
        m = re.search(r"(2020|2017|2015)", pdf.stem)
        if not m:
            continue
        yr = int(m.group(1))
        code = pdf.parent.name.upper()
        items.append((yr, code, pdf))
    items.sort(key=lambda t: (-t[0], 0 if t[1] == "CS" else 1, t[1], t[2].name))
    return items


def _unique_pid(used: Dict[str, int], base: str) -> str:
    if base not in used:
        used[base] = 1
        return base
    used[base] += 1
    return f"{base}_{used[base]}"


def _insert_key(conn, qid: str, ke: Optional[KeyEntry], rel_pdf: str, stats: dict, adjust_missing: bool = False) -> None:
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
            (qid, ke.correct_options_json, ke.nat_min, ke.nat_max, ke.nat_ranges_json,
             1 if ke.is_mta else 0, ke.raw_answer, rel_pdf),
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


def main() -> int:
    t0 = time.time()
    conn = init_db(DB_PATH, reset=False)
    migrate_db(conn)

    # Clear ONLY Batch B years (2020, 2017, 2015)
    ph = ",".join("?" for _ in BATCH_B_YEARS)
    conn.execute(f"DELETE FROM question_appearances WHERE exam_year IN ({ph})", BATCH_B_YEARS)
    conn.execute(f"DELETE FROM answer_keys WHERE question_id IN (SELECT question_id FROM questions WHERE exam_year IN ({ph}))", BATCH_B_YEARS)
    conn.execute(f"DELETE FROM questions WHERE exam_year IN ({ph})", BATCH_B_YEARS)
    conn.execute(f"DELETE FROM papers WHERE exam_year IN ({ph})", BATCH_B_YEARS)
    conn.commit()

    pdfs = discover_batch_b_pdfs()
    print(f"Found {len(pdfs)} Batch B PDFs across {BATCH_B_YEARS}")

    # Phase 1: Crop snapshots & collect keys (fast PyMuPDF pass)
    # List of (paper_meta, qs, key_map)
    pending_papers = []
    all_snap_paths: List[Path] = []
    used_pids: Dict[str, int] = {}
    warnings: List[dict] = []

    for yr, code, pdf_path in pdfs:
        # In 2017, multi-section booklets GG/XE/XL number technical sections through Q.56..65
        # (not GA!), so skip them when extracting GA-only to prevent non-GA pollution.
        if yr == 2017 and code in ("GG", "XE", "XL"):
            continue
        rel_pdf = pdf_path.relative_to(REPO_ROOT).as_posix()
        only_ga = (code != "CS")
        doc = pymupdf.open(pdf_path)

        if yr == 2020:
            base = f"GATE{yr}_{code}"
            pid = _unique_pid(used_pids, base)
            qs, kmap, sess = extract_2020_paper(doc, pid, rel_pdf, only_ga=only_ga)
            pending_papers.append(((pid, yr, code, None, sess, rel_pdf, "BEGINNING", "2020 hybrid"), qs, kmap))
        elif yr == 2017:
            m_sh = re.search(r"_([12])$|([12])$", pdf_path.stem)
            sh = f"S{m_sh.group(1) or m_sh.group(2)}" if (m_sh and code in ("CE", "CS", "EC", "EE", "ME")) else None
            base = f"GATE{yr}_{code}_{sh}" if sh else f"GATE{yr}_{code}"
            pid = _unique_pid(used_pids, base)
            qs, kmap, sess = extract_2017_paper(doc, pid, rel_pdf, only_ga=only_ga)
            pending_papers.append(((pid, yr, code, sh, sess, rel_pdf, "END", "2017 image-wrapped"), qs, kmap))
        else:  # 2015
            sessions = split_2015_sessions(doc)
            for s_idx, (ps, pe, lbl) in enumerate(sessions, 1):
                sh = f"S{s_idx}" if len(sessions) > 1 else None
                base = f"GATE{yr}_{code}_{sh}" if sh else f"GATE{yr}_{code}"
                pid = _unique_pid(used_pids, base)
                qs, kmap = extract_2015_session(doc, ps, pe, pid, rel_pdf, only_ga=only_ga)
                pending_papers.append(((pid, yr, code, sh, s_idx if len(sessions) > 1 else None, rel_pdf, "BEGINNING", lbl[:60]), qs, kmap))
        doc.close()

    for meta, qs, _ in pending_papers:
        for q in qs:
            all_snap_paths.append(q.snap_abs)
    print(f"Cropped {len(all_snap_paths)} question snapshots across {len(pending_papers)} sessions. Running batched Windows OCR...")

    # Phase 2: ONE batched Windows OCR pass across ALL cropped snapshots
    t_ocr = time.time()
    ocr_map = ocr_images_batch(all_snap_paths, chunk_size=100)
    print(f"Windows OCR completed in {time.time() - t_ocr:.1f}s for {len(ocr_map)} snapshots.")

    # Phase 3: Populate DB with GA dedup + keys
    stats = {
        "pdfs_processed": len(pdfs),
        "sessions_processed": len(pending_papers),
        "tech_extracted": 0,
        "ga_raw_seen": 0,
        "ga_unique_stored": 0,
        "ga_duplicates_skipped": 0,
        "ga_fuzzy_merged": 0,
        "snapshots_saved": len(all_snap_paths),
        "keys_matched": 0,
        "keys_missing": 0,
        "mta_count": 0,
    }
    ga_by_year: Dict[int, int] = defaultdict(int)
    tech_by_paper: Dict[str, int] = {}
    ga_hash_to_qid: Dict[Tuple[int, str], str] = {}
    ga_session_slot: Dict[Tuple[int, int, int], str] = {}
    ga_year_qno_pool: Dict[Tuple[int, int], List[str]] = defaultdict(list)

    for (pid, yr, code, sh, sess, rel_pdf, actual_ga_pos, note), qs, kmap in pending_papers:
        pat = get_pattern_for_year(yr)
        ga_qs = [q for q in qs if q.section == "GA"]
        tech_qs = [q for q in qs if q.section == "TECHNICAL"]
        only_ga = (code != "CS")

        if len(ga_qs) != 10:
            warnings.append({"paper_id": pid, "pdf": rel_pdf, "warning": f"Expected 10 GA Qs, found {len(ga_qs)}"})
        if not only_ga and len(tech_qs) != 55:
            warnings.append({"paper_id": pid, "pdf": rel_pdf, "warning": f"Expected 55 TECH Qs, found {len(tech_qs)}"})

        status = "ok" if (len(ga_qs) == 10 and (only_ga or len(tech_qs) == 55)) else "partial"
        conn.execute(
            """
            INSERT INTO papers (
                paper_id, exam_year, paper_code, shift, session_no, pattern_id,
                expected_questions, expected_marks, expected_ga_position, actual_ga_position,
                ga_heading_verified, total_questions_found, ga_questions_found, tech_questions_found,
                source_qp_pdf, source_key_pdf, extraction_status, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid, yr, code, sh, sess, pat.pattern_id,
                pat.expected_questions, pat.expected_marks, actual_ga_pos, actual_ga_pos,
                len(qs), len(ga_qs), len(tech_qs),
                rel_pdf, rel_pdf if kmap else None, status, note,
            ),
        )

        for q in qs:
            ocr_res = ocr_map.get(str(q.snap_abs), {})
            q.ocr_text = (ocr_res.get("text") or "").strip()
            q.stem, q.opts = _split_ocr_options(q.ocr_text)
            q.content_hash = _compute_hash(q.stem, q.opts, _img_thumb_sig(q.snap_abs))
            ke = q.inline_key or kmap.get(q.q_no)
            q_type = (ke.q_type if ke else None) or q.q_type_hint or "UNKNOWN"
            marks = (ke.marks if (ke and ke.marks) else q.marks)

            if q.section == "TECHNICAL":
                qid = f"TECH_{pid}_Q{q.q_no:02d}"
                conn.execute(
                    """
                    INSERT INTO questions (
                        question_id, section, exam_year, paper_code, shift, session_no,
                        question_no, q_type, marks, question_text, option_a, option_b, option_c, option_d,
                        has_diagram, diagram_path, option_a_img, option_b_img, option_c_img, option_d_img,
                        content_hash, source_pdf, source_page_start, source_page_end, appearance_count,
                        extraction_method, question_snapshot_path
                    ) VALUES (?, 'TECHNICAL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, NULL, NULL, NULL, NULL, NULL, ?, ?, ?, ?, 1, 'hybrid', ?)
                    """,
                    (
                        qid, yr, code, sh, sess, q.q_no, q_type, marks,
                        q.stem or q.ocr_text, q.opts["A"], q.opts["B"], q.opts["C"], q.opts["D"],
                        q.content_hash, rel_pdf, q.page_start, q.page_end, q.snap_rel,
                    ),
                )
                stats["tech_extracted"] += 1
                tech_by_paper[pid] = tech_by_paper.get(pid, 0) + 1
                _insert_key(conn, qid, ke, rel_pdf, stats)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO question_appearances
                        (question_id, paper_id, exam_year, paper_code, shift, session_no, question_no, marks)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (qid, pid, yr, code, sh, sess, q.q_no, marks),
                )
            else:
                stats["ga_raw_seen"] += 1
                hkey = (yr, q.content_hash)
                dedup_qid = ga_hash_to_qid.get(hkey)

                # For 2020 (where key table has official session_no), exact same-session slot match
                if dedup_qid is None and yr == 2020 and sess is not None:
                    skey = (yr, sess, q.q_no)
                    if skey in ga_session_slot:
                        cand = ga_session_slot[skey]
                        row = conn.execute("SELECT question_text FROM questions WHERE question_id=?", (cand,)).fetchone()
                        if row:
                            t1 = set(re.findall(r"[a-z0-9]+", (row["question_text"] or "").lower()))
                            t2 = set(re.findall(r"[a-z0-9]+", (q.stem or q.ocr_text).lower()))
                            if t1 and t2 and (len(t1 & t2) / len(t1 | t2)) >= 0.70:
                                dedup_qid = cand
                                ga_hash_to_qid[hkey] = cand
                                stats["ga_fuzzy_merged"] += 1

                # Cross-paper OCR fuzzy dedup within same (year, q_no) — handles OCR noise & diagram numbers
                if dedup_qid is None:
                    t2 = set(re.findall(r"[a-z0-9]+", (q.stem or q.ocr_text).lower()))
                    thresh = 0.72 if len(t2) >= 12 else 0.82
                    if len(t2) >= 6:
                        for cand in ga_year_qno_pool.get((yr, q.q_no), []):
                            row = conn.execute("SELECT question_text FROM questions WHERE question_id=?", (cand,)).fetchone()
                            if not row:
                                continue
                            t1 = set(re.findall(r"[a-z0-9]+", (row["question_text"] or "").lower()))
                            if t1 and (len(t1 & t2) / len(t1 | t2)) >= thresh:
                                dedup_qid = cand
                                ga_hash_to_qid[hkey] = cand
                                stats["ga_fuzzy_merged"] += 1
                                break

                if dedup_qid is not None:
                    stats["ga_duplicates_skipped"] += 1
                    conn.execute("UPDATE questions SET appearance_count = appearance_count + 1 WHERE question_id=?", (dedup_qid,))
                    if ke is not None:
                        ck = conn.execute("SELECT key_source FROM answer_keys WHERE question_id=? AND is_active=1", (dedup_qid,)).fetchone()
                        if ck and ck["key_source"] == "missing":
                            conn.execute("DELETE FROM answer_keys WHERE question_id=?", (dedup_qid,))
                            conn.execute("UPDATE questions SET q_type=? WHERE question_id=?", (q_type, dedup_qid))
                            _insert_key(conn, dedup_qid, ke, rel_pdf, stats, adjust_missing=True)
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO question_appearances
                            (question_id, paper_id, exam_year, paper_code, shift, session_no, question_no, marks)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (dedup_qid, pid, yr, code, sh, sess, q.q_no, marks),
                    )
                else:
                    stag = f"S{sess}" if sess else (sh or code)
                    qid = f"GA_{yr}_{stag}_{q.content_hash[:8].upper()}"
                    if conn.execute("SELECT 1 FROM questions WHERE question_id=?", (qid,)).fetchone():
                        qid = f"GA_{yr}_{code}_Q{q.q_no:02d}_{q.content_hash[:6].upper()}"
                    conn.execute(
                        """
                        INSERT INTO questions (
                            question_id, section, exam_year, paper_code, shift, session_no,
                            question_no, q_type, marks, question_text, option_a, option_b, option_c, option_d,
                            has_diagram, diagram_path, option_a_img, option_b_img, option_c_img, option_d_img,
                            content_hash, source_pdf, source_page_start, source_page_end, appearance_count,
                            extraction_method, question_snapshot_path
                        ) VALUES (?, 'GA', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, NULL, NULL, NULL, NULL, NULL, ?, ?, ?, ?, 1, 'hybrid', ?)
                        """,
                        (
                            qid, yr, code, sh, sess, q.q_no, q_type, marks,
                            q.stem or q.ocr_text, q.opts["A"], q.opts["B"], q.opts["C"], q.opts["D"],
                            q.content_hash, rel_pdf, q.page_start, q.page_end, q.snap_rel,
                        ),
                    )
                    ga_hash_to_qid[hkey] = qid
                    if yr == 2020 and sess is not None:
                        ga_session_slot.setdefault((yr, sess, q.q_no), qid)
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
                        (qid, pid, yr, code, sh, sess, q.q_no, marks),
                    )

    conn.commit()
    csv_counts = export_all_csvs(conn, CSV_DIR)

    db_totals = {
        "papers": conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0],
        "questions_total": conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0],
        "questions_technical": conn.execute("SELECT COUNT(*) FROM questions WHERE section='TECHNICAL'").fetchone()[0],
        "questions_ga": conn.execute("SELECT COUNT(*) FROM questions WHERE section='GA'").fetchone()[0],
        "keys_final": conn.execute("SELECT COUNT(*) FROM answer_keys WHERE key_source='final'").fetchone()[0],
        "keys_integrated": conn.execute("SELECT COUNT(*) FROM answer_keys WHERE key_source='integrated'").fetchone()[0],
        "keys_missing": conn.execute("SELECT COUNT(*) FROM answer_keys WHERE key_source='missing'").fetchone()[0],
    }
    conn.close()

    elapsed = round(time.time() - t0, 2)
    report = {
        "years_extracted": list(BATCH_B_YEARS),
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

    print("\n=== BATCH B EXTRACTION SUMMARY ===")
    print(f"Elapsed:                {elapsed}s")
    print(f"PDFs / Sessions:        {stats['pdfs_processed']} / {stats['sessions_processed']}")
    print(f"Technical (CS):         {stats['tech_extracted']} -> {tech_by_paper}")
    print(f"GA raw -> unique:       {stats['ga_raw_seen']} -> {stats['ga_unique_stored']} (dup={stats['ga_duplicates_skipped']}, fuzzy={stats['ga_fuzzy_merged']})")
    print(f"GA unique by year:      {report['ga_unique_by_year']}")
    print(f"Snapshots saved:        {stats['snapshots_saved']}")
    print(f"Keys matched / missing: {stats['keys_matched']} / {stats['keys_missing']} (MTA: {stats['mta_count']})")
    print(f"Warnings:               {len(warnings)}")
    print(f"Combined DB totals:     {db_totals}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
