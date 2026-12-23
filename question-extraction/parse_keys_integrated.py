"""
Integrated Answer Key parser for GATE 2012-2020 PDFs (pure Python / PyMuPDF).

Supports all 5 native-text integrated key table layouts discovered in the archive:
  1. 2018 / 2017_CS2 / 2020 style: `Q.No. [Session] Type Section Key/Range Marks`
     (NAT uses `to` / Unicode dash / `OR` / `MTA`)
  2. 2016 style: `Q. No Type Section Key Marks`
     (NAT uses colon syntax like `11.0 : 11.0` or `-11.0 : -11.0`)
  3. 2014 style: 2-column compact table `Section Q.No Key/Range Marks`
     (NAT uses `to` with possible Unicode hyphen `‐` U+2010)
  4. 2012 multi-code booklet style: `Paper Question no. Code : A Code : B Code : C Code : D`
     (extracts `Code : A` to match the A-booklet printed in the PDF)
  5. 2012 online 2-column style: `Paper Question no. Key`

Note on question numbering:
  - 2014-2020 keys number GA as 1..10 and technical as 1..55.
    Returned KeyEntry keeps `section_raw` ('GA' vs 'CS'/'AE'/...) and `q_no` normalized
    to paper coordinates (GA -> 1..10, TECH -> 11..65) when `normalize_to_65=True`.
  - 2012 keys number everything continuously 1..65 (TECH 1..55, GA 56..65).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pymupdf

from parse_keys import KeyEntry, parse_answer_value, parse_nat_ranges

# Normalize all Unicode hyphens/minuses/nbsp to ASCII
_DASH_MAP = str.maketrans({
    "\u2010": "-",  # hyphen
    "\u2011": "-",  # non-breaking hyphen
    "\u2012": "-",  # figure dash
    "\u2013": "-",  # en dash
    "\u2014": "-",  # em dash
    "\u2212": "-",  # minus sign
    "\xa0": " ",    # nbsp
})


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").translate(_DASH_MAP)).strip()


def _parse_nat_any(raw: str) -> Tuple[Optional[List[str]], Optional[float], Optional[float], bool, Optional[List[List[float]]]]:
    """Parse NAT string handling `to`, `:`, `OR`, `MTA`, and Unicode minus."""
    s = _norm(raw)
    if not s:
        return None, None, None, False, None
    up = s.upper()
    if "MTA" in up or "MARKS TO ALL" in up or "DROP" in up:
        return None, None, None, True, None

    # Convert `11.0 : 11.0` -> `11.0 to 11.0` so existing parsers handle it identically
    s_conv = re.sub(r"([-+]?\d+(?:\.\d+)?)\s*:\s*([-+]?\d+(?:\.\d+)?)", r"\1 to \2", s)
    opts, nmin, nmax, mta = parse_answer_value("NAT", s_conv)
    nranges = parse_nat_ranges(s_conv)
    return opts, nmin, nmax, mta, nranges


def _make_entry(
    q_no: int,
    q_type: str,
    section_raw: str,
    raw_answer: str,
    marks: Optional[int],
    source_key_pdf: str,
    session_no: Optional[int] = None,
    normalize_to_65: bool = False,
) -> KeyEntry:
    sec = section_raw.strip().upper()
    qt = q_type.strip().upper()
    if qt not in ("MCQ", "MSQ", "NAT"):
        qt = "NAT" if (":" in raw_answer or " to " in raw_answer.lower() or re.search(r"^\s*[-+]?\d", raw_answer)) else "MCQ"
    raw_norm = _norm(raw_answer)

    if qt == "NAT":
        opts, nmin, nmax, mta, nranges = _parse_nat_any(raw_norm)
    elif "MTA" in raw_norm.upper() or "MARKS TO ALL" in raw_norm.upper() or "DROP" in raw_norm.upper():
        opts, nmin, nmax, mta, nranges = None, None, None, True, None
    else:
        # Handle MCQ keys that say `A or B` or `A;B`
        raw_clean = re.sub(r"\s+or\s+", ";", raw_norm, flags=re.IGNORECASE)
        opts, nmin, nmax, mta = parse_answer_value(qt, raw_clean)
        nranges = None

    final_qno = q_no
    if normalize_to_65 and sec != "GA" and not sec.startswith("GA") and 1 <= q_no <= 55:
        final_qno = q_no + 10

    return KeyEntry(
        q_no=final_qno,
        session_no=session_no,
        q_type=qt,
        section_raw=sec,
        raw_answer=raw_norm,
        correct_options=opts,
        nat_min=nmin,
        nat_max=nmax,
        is_mta=mta,
        marks=marks,
        source_key_pdf=source_key_pdf,
        nat_ranges=nranges,
    )


def _page_lines(page: pymupdf.Page) -> List[str]:
    raw = page.get_text("text")
    return [_norm(ln) for ln in raw.splitlines() if _norm(ln)]


def _extract_2018_2016_2020_from_text(
    text: str, source_key_pdf: str, normalize_to_65: bool = True
) -> List[KeyEntry]:
    """Parse `Q.No. [Session] Type Section Key/Range Marks` (line-per-cell OR single-line)."""
    entries: List[KeyEntry] = []
    lines = [_norm(ln) for ln in text.splitlines() if _norm(ln)]

    # 1. Try single-line rows first (including optional Session column for 2020)
    re_with_sess = re.compile(
        r"^(\d{1,2})\s+(\d{1,2})\s+(MCQ|MSQ|NAT)\s+([A-Z][A-Z0-9\-]*)\s+(.+?)\s+([12])$"
    )
    re_no_sess = re.compile(
        r"^(\d{1,2})\s+(MCQ|MSQ|NAT)\s+([A-Z][A-Z0-9\-]*)\s+(.+?)\s+([12])$"
    )
    for ln in lines:
        m = re_with_sess.match(ln)
        if m:
            entries.append(_make_entry(
                q_no=int(m.group(1)), session_no=int(m.group(2)), q_type=m.group(3),
                section_raw=m.group(4), raw_answer=m.group(5), marks=int(m.group(6)),
                source_key_pdf=source_key_pdf, normalize_to_65=normalize_to_65,
            ))
            continue
        m2 = re_no_sess.match(ln)
        if m2:
            entries.append(_make_entry(
                q_no=int(m2.group(1)), q_type=m2.group(2), section_raw=m2.group(3),
                raw_answer=m2.group(4), marks=int(m2.group(5)),
                source_key_pdf=source_key_pdf, normalize_to_65=normalize_to_65,
            ))
    if len(entries) >= 10:
        return entries

    # 2. Vertical cell-per-line stream (PyMuPDF default on 2016/2018/2020 PDFs)
    entries = []
    i = 0
    n = len(lines)
    while i < n:
        # 7-token wrapped row: QNo, Session, Type, Section, Key_part1, Key_part2, Marks (e.g. 2020 wrapped OR range)
        if (
            i + 6 < n
            and lines[i].isdigit() and 1 <= int(lines[i]) <= 65
            and lines[i + 1].isdigit() and 1 <= int(lines[i + 1]) <= 12
            and lines[i + 2].upper() in ("MCQ", "MSQ", "NAT")
            and re.match(r"^[A-Z][A-Z0-9\-]{0,7}$", lines[i + 3].upper())
            and lines[i + 5] not in ("1", "2")
            and lines[i + 6] in ("1", "2")
        ):
            entries.append(_make_entry(
                q_no=int(lines[i]), session_no=int(lines[i + 1]), q_type=lines[i + 2],
                section_raw=lines[i + 3], raw_answer=f"{lines[i + 4]} {lines[i + 5]}",
                marks=int(lines[i + 6]), source_key_pdf=source_key_pdf, normalize_to_65=normalize_to_65,
            ))
            i += 7
            continue
        # 6-token row: QNo, Session, Type, Section, Key, Marks (2020)
        if (
            i + 5 < n
            and lines[i].isdigit() and 1 <= int(lines[i]) <= 65
            and lines[i + 1].isdigit() and 1 <= int(lines[i + 1]) <= 12
            and lines[i + 2].upper() in ("MCQ", "MSQ", "NAT")
            and re.match(r"^[A-Z][A-Z0-9\-]{0,7}$", lines[i + 3].upper())
            and lines[i + 5] in ("1", "2")
        ):
            entries.append(_make_entry(
                q_no=int(lines[i]), session_no=int(lines[i + 1]), q_type=lines[i + 2],
                section_raw=lines[i + 3], raw_answer=lines[i + 4], marks=int(lines[i + 5]),
                source_key_pdf=source_key_pdf, normalize_to_65=normalize_to_65,
            ))
            i += 6
            continue
        # 5-token row: QNo, Type, Section, Key, Marks (2016/2017/2018)
        if (
            i + 4 < n
            and lines[i].isdigit() and 1 <= int(lines[i]) <= 65
            and lines[i + 1].upper() in ("MCQ", "MSQ", "NAT")
            and re.match(r"^[A-Z][A-Z0-9\-]{0,7}$", lines[i + 2].upper())
            and lines[i + 4] in ("1", "2")
        ):
            entries.append(_make_entry(
                q_no=int(lines[i]), q_type=lines[i + 1], section_raw=lines[i + 2],
                raw_answer=lines[i + 3], marks=int(lines[i + 4]),
                source_key_pdf=source_key_pdf, normalize_to_65=normalize_to_65,
            ))
            i += 5
            continue
        i += 1
    return entries


def _extract_2014_from_text(
    text: str, source_key_pdf: str, normalize_to_65: bool = True
) -> List[KeyEntry]:
    """Parse 2014 compact 2-column table: `Section Q.No Key/Range Marks`."""
    entries: List[KeyEntry] = []
    lines = [_norm(ln) for ln in text.splitlines() if _norm(ln)]

    # Single-line pairs (possibly 2 entries per line)
    row_re = re.compile(
        r"^(GA|[A-Z]{2,3}(?:-[12])?)\s+(\d{1,2})\s+([A-D](?:\s*[,;/]\s*[A-D])*|MTA|Marks\s+to\s+All|[-+]?\d+(?:\.\d+)?(?:\s*(?:to|:)\s*[-+]?\d+(?:\.\d+)?)?(?:\s+OR\s+[-+]?\d+(?:\.\d+)?\s*(?:to|:)\s*[-+]?\d+(?:\.\d+)?)*)\s+([12])$",
        re.IGNORECASE,
    )
    for ln in lines:
        m = row_re.match(ln)
        if m:
            sec, qno, raw_ans, marks = m.group(1), int(m.group(2)), m.group(3), int(m.group(4))
            qt = "MCQ" if re.match(r"^[A-D]$", raw_ans.strip(), re.I) else (
                "NAT" if re.search(r"\d", raw_ans) else "MCQ"
            )
            entries.append(_make_entry(
                q_no=qno, q_type=qt, section_raw=sec, raw_answer=raw_ans,
                marks=marks, source_key_pdf=source_key_pdf, normalize_to_65=normalize_to_65,
            ))
    if len(entries) >= 10:
        return entries

    # Vertical 4-token stream: Section, QNo, Key/Range, Marks
    entries = []
    i = 0
    n = len(lines)
    while i + 3 < n:
        sec = lines[i].upper()
        if (
            re.match(r"^(GA|[A-Z]{2,3}(?:-[12])?)$", sec)
            and lines[i + 1].isdigit() and 1 <= int(lines[i + 1]) <= 65
            and lines[i + 3] in ("1", "2")
        ):
            raw_ans = lines[i + 2]
            if re.match(r"^(?:[A-D](?:\s*[,;/]\s*[A-D])*|MTA|Marks\s+to\s+All|[-+]?\d.*)$", raw_ans, re.I):
                qt = "MCQ" if re.match(r"^[A-D]$", raw_ans.strip(), re.I) else (
                    "NAT" if re.search(r"\d", raw_ans) else "MCQ"
                )
                entries.append(_make_entry(
                    q_no=int(lines[i + 1]), q_type=qt, section_raw=sec, raw_answer=raw_ans,
                    marks=int(lines[i + 3]), source_key_pdf=source_key_pdf, normalize_to_65=normalize_to_65,
                ))
                i += 4
                continue
        i += 1
    return entries


def _extract_2012_from_text(
    text: str, source_key_pdf: str, booklet_code: str = "A"
) -> List[KeyEntry]:
    """
    Parse 2012 key tables:
      - Multi-code: Paper, QNo, Code A, Code B, Code C, Code D
      - Online 2-col: Paper, QNo, Key
    2012 uses continuous numbering Q.1..Q.65 (GA is Q.56..Q.65).
    """
    lines = [_norm(ln) for ln in text.splitlines() if _norm(ln)]
    code_idx = {"A": 0, "B": 1, "C": 2, "D": 3}.get(booklet_code.upper(), 0)
    is_multicode = bool(re.search(r"Code\s*:\s*A", text, re.I) and re.search(r"Code\s*:\s*B", text, re.I))
    entries: List[KeyEntry] = []

    if is_multicode:
        # Vertical 6-token stream: Paper, QNo, A, B, C, D
        i = 0
        n = len(lines)
        while i + 5 < n:
            if (
                re.match(r"^[A-Z]{2,3}$", lines[i].upper())
                and lines[i + 1].isdigit() and 1 <= int(lines[i + 1]) <= 65
                and all(re.match(r"^(?:[A-D]|MTA|X|\*|MARKS.*)$", lines[i + 2 + k].upper()) for k in range(4))
            ):
                qno = int(lines[i + 1])
                raw_ans = lines[i + 2 + code_idx].upper()
                if raw_ans in ("X", "*") or "MARKS" in raw_ans:
                    raw_ans = "MTA"
                sec = "GA" if 56 <= qno <= 65 else lines[i].upper()
                marks = 1 if (1 <= qno <= 25 or 56 <= qno <= 60) else 2
                entries.append(_make_entry(
                    q_no=qno, q_type="MCQ", section_raw=sec, raw_answer=raw_ans,
                    marks=marks, source_key_pdf=source_key_pdf, normalize_to_65=False,
                ))
                i += 6
                continue
            i += 1
        return entries

    # Online 2-column format: Paper, QNo, Key
    i = 0
    n = len(lines)
    while i + 2 < n:
        if (
            re.match(r"^[A-Z]{2,3}$", lines[i].upper())
            and lines[i + 1].isdigit() and 1 <= int(lines[i + 1]) <= 65
            and re.match(r"^(?:[A-D]|MTA|Marks\s+to\s+All|X|\*|[-+]?\d+(?:\.\d+)?(?:\s*(?:to|:)\s*[-+]?\d+(?:\.\d+)?)?)$", lines[i + 2], re.I)
        ):
            qno = int(lines[i + 1])
            raw_ans = lines[i + 2].upper()
            if raw_ans in ("X", "*") or "MARKS" in raw_ans:
                raw_ans = "MTA"
            sec = "GA" if 56 <= qno <= 65 else lines[i].upper()
            qt = "NAT" if re.search(r"\d", raw_ans) else "MCQ"
            marks = 1 if (1 <= qno <= 25 or 56 <= qno <= 60) else 2
            entries.append(_make_entry(
                q_no=qno, q_type=qt, section_raw=sec, raw_answer=raw_ans,
                marks=marks, source_key_pdf=source_key_pdf, normalize_to_65=False,
            ))
            i += 3
            continue
        i += 1
    return entries


def parse_integrated_keys_for_pages(
    doc: pymupdf.Document,
    page_indices: List[int],
    year: int,
    source_key_pdf: str,
    booklet_code: str = "A",
    normalize_to_65: Optional[bool] = None,
) -> List[KeyEntry]:
    """Extract integrated answer key entries from a slice of pages in a PDF document."""
    text = "\n".join(doc[i].get_text("text") for i in page_indices if 0 <= i < len(doc))
    if not text.strip():
        return []
    if year == 2012:
        return _extract_2012_from_text(text, source_key_pdf, booklet_code=booklet_code)
    norm_65 = (year != 2017) if normalize_to_65 is None else normalize_to_65
    if year == 2014:
        return _extract_2014_from_text(text, source_key_pdf, normalize_to_65=norm_65)
    # 2016, 2017, 2018, 2020 (and fallback for others)
    entries = _extract_2018_2016_2020_from_text(text, source_key_pdf, normalize_to_65=norm_65)
    if not entries:
        entries = _extract_2014_from_text(text, source_key_pdf, normalize_to_65=norm_65)
    return entries


def find_key_page_indices(doc: pymupdf.Document, page_range: Tuple[int, int], year: int) -> List[int]:
    """Return 0-based page indices inside [start, end) that hold integrated answer keys."""
    start, end = page_range
    hits: List[int] = []
    if year == 2012:
        pat = re.compile(r"(?:Paper\s+Question\s*no\.|Code\s*:\s*A)", re.I)
    elif year == 2014:
        pat = re.compile(r"Key\s*/\s*Range", re.I)
    else:
        pat = re.compile(r"(?:Q\.?\s*No\.?\s+(?:Session\s+)?Type\s+Section|Answer\s*Key\s*-)", re.I)

    for i in range(max(0, start), min(len(doc), end)):
        t = _norm(doc[i].get_text("text"))
        if pat.search(t):
            # Include this page and following contiguous pages until blank or end of slice
            for j in range(i, min(len(doc), end)):
                jt = _norm(doc[j].get_text("text"))
                if j > i and len(jt) < 30:
                    break
                if j not in hits:
                    hits.append(j)
            break
    return hits


if __name__ == "__main__":
    # Quick self-test on reference PDFs
    tests = [
        ("pyps/question_papers/CS/2018_CS.pdf", 2018, (0, 26)),
        ("pyps/question_papers/CS/2016_CS.pdf", 2016, (0, 22)),
        ("pyps/question_papers/CS/2016_CS.pdf", 2016, (22, 45)),
        ("pyps/question_papers/CS/2014_CS.pdf", 2014, (0, 22)),
        ("pyps/question_papers/CS/2014_CS.pdf", 2014, (22, 45)),
        ("pyps/question_papers/CS/2014_CS.pdf", 2014, (45, 67)),
        ("pyps/question_papers/CS/2012_CS.pdf", 2012, (0, 19)),
        ("pyps/question_papers/AE/AE2012.pdf", 2012, (0, 10)),
        ("pyps/question_papers/CS/2020_CS.pdf", 2020, (0, 18)),
    ]
    for path, yr, rng in tests:
        d = pymupdf.open(path)
        kp = find_key_page_indices(d, rng, yr)
        entries = parse_integrated_keys_for_pages(d, kp, yr, path)
        ga_n = sum(1 for e in entries if e.q_no <= 10 and yr >= 2014 or (yr <= 2013 and 56 <= e.q_no <= 65))
        mta_n = sum(1 for e in entries if e.is_mta)
        nat_n = sum(1 for e in entries if e.q_type == "NAT")
        print(f"{Path(path).name:12s} {yr} {str(rng):8s} | key_pages={[p+1 for p in kp]} | total={len(entries):2d} | GA={ga_n:2d} | NAT={nat_n:2d} | MTA={mta_n}")
        d.close()
