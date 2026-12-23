"""
Parser for official GATE Answer Key PDFs (2022-2026 native-text PDFs).

Handles:
  - Single-paper keys (e.g. CS_1_2026_key.pdf, DA_2024_key.pdf)
  - Merged multi-shift keys (e.g. CS_2022_key.pdf, CE_2022_key.pdf, ME_2022_key.pdf)
  - Merged multi-section keys (e.g. XH_2023_key.pdf, XL_2022_key.pdf, XE_2022_key.pdf)
  - MCQ (single option), MSQ (comma or semicolon separated), NAT (single or range),
    and MTA (Marks to All).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pdfplumber
import pymupdf


@dataclass
class KeyEntry:
    q_no: int
    session_no: Optional[int]
    q_type: str             # MCQ | MSQ | NAT | UNKNOWN
    section_raw: str        # GA | CS | CS-1 | DA | CE-2 | XH-C1 | ...
    raw_answer: str
    correct_options: Optional[List[str]]
    nat_min: Optional[float]
    nat_max: Optional[float]
    is_mta: bool
    marks: Optional[int]
    source_key_pdf: str
    nat_ranges: Optional[List[List[float]]] = None

    @property
    def correct_options_json(self) -> Optional[str]:
        if not self.correct_options:
            return None
        return json.dumps(self.correct_options)

    @property
    def nat_ranges_json(self) -> Optional[str]:
        if self.nat_ranges:
            return json.dumps(self.nat_ranges)
        if self.nat_min is not None and self.nat_max is not None:
            return json.dumps([[self.nat_min, self.nat_max]])
        return None


def parse_nat_ranges(raw: str) -> Optional[List[List[float]]]:
    """Parse single or disjoint OR NAT ranges like '2 to 2 OR 4 to 4' into [[2.0,2.0],[4.0,4.0]]."""
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s or "MTA" in s.upper():
        return None
    parts = re.split(r"\s+OR\s+", s, flags=re.IGNORECASE)
    ranges: List[List[float]] = []
    for part in parts:
        part = part.strip()
        m = re.match(r"^([-+]?\d+(?:\.\d+)?)\s*(?:to|TO|–|—)\s*([-+]?\d+(?:\.\d+)?)$", part)
        if m:
            lo, hi = float(m.group(1)), float(m.group(2))
            if lo > hi:
                lo, hi = hi, lo
            ranges.append([lo, hi])
            continue
        m2 = re.match(r"^([-+]?\d+(?:\.\d+)?)\s+-\s+([-+]?\d+(?:\.\d+)?)$", part)
        if m2:
            lo, hi = float(m2.group(1)), float(m2.group(2))
            if lo > hi:
                lo, hi = hi, lo
            ranges.append([lo, hi])
            continue
        nums = _NUM_RE.findall(part)
        if len(nums) == 1:
            v = float(nums[0])
            ranges.append([v, v])
    return ranges or None


_LINE_RE = re.compile(
    r"^\s*(\d{1,2})\s+"                          # Q. No.
    r"(\d{1,2})\s+"                              # Session
    r"(MCQ|MSQ|NAT)\s+"                          # Q. Type
    r"([A-Za-z0-9\-/]+)\s+"                      # Section
    r"(.+?)\s+"                                  # Key/Range
    r"([12])\s*$"                                # Mark (1 or 2)
)

_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def parse_answer_value(q_type: str, raw: str) -> Tuple[Optional[List[str]], Optional[float], Optional[float], bool]:
    """Parse Key/Range string into (correct_options, nat_min, nat_max, is_mta)."""
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s:
        return None, None, None, False
    if "MTA" in s.upper():
        return None, None, None, True

    qt = q_type.upper()
    if qt in ("MCQ", "MSQ"):
        opts = re.findall(r"\b([A-D])\b", s.upper())
        # Deduplicate while preserving order
        seen = []
        for o in opts:
            if o not in seen:
                seen.append(o)
        return (seen or None), None, None, False

    if qt == "NAT":
        # Common formats: "1.2 to 1.4", "1.2 - 1.4", "5", "0.5 OR 1.5"
        m = re.match(r"^\s*([-+]?\d+(?:\.\d+)?)\s*(?:to|TO|–|—)\s*([-+]?\d+(?:\.\d+)?)\s*$", s)
        if m:
            lo, hi = float(m.group(1)), float(m.group(2))
            if lo > hi:
                lo, hi = hi, lo
            return None, lo, hi, False
        # Handle "x - y" only when separator has spaces (avoid negative sign)
        m2 = re.match(r"^\s*([-+]?\d+(?:\.\d+)?)\s+-\s+([-+]?\d+(?:\.\d+)?)\s*$", s)
        if m2:
            lo, hi = float(m2.group(1)), float(m2.group(2))
            if lo > hi:
                lo, hi = hi, lo
            return None, lo, hi, False
        nums = _NUM_RE.findall(s)
        if len(nums) == 1:
            val = float(nums[0])
            return None, val, val, False
        if len(nums) >= 2 and "OR" not in s.upper():
            lo, hi = float(nums[0]), float(nums[1])
            if lo > hi:
                lo, hi = hi, lo
            return None, lo, hi, False
        return None, None, None, False

    return None, None, None, False


def _parse_rows_from_tables(pdf_path: Path) -> List[KeyEntry]:
    entries: List[KeyEntry] = []
    rel = str(pdf_path.as_posix())
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables() or []
            for tbl in tables:
                for row in tbl:
                    if not row:
                        continue
                    cells = [re.sub(r"\s+", " ", (c or "").strip()) for c in row]
                    # Skip empty or header rows
                    if len(cells) < 5 or not cells[0].isdigit():
                        continue
                    q_no = int(cells[0])
                    if not (1 <= q_no <= 65):
                        continue

                    # Standard 6-column layout: Q.No | Session | Type | Section | Key/Range | Marks
                    if len(cells) >= 6:
                        sess = int(cells[1]) if cells[1].isdigit() else None
                        q_type = cells[2].upper()
                        if q_type not in ("MCQ", "MSQ", "NAT"):
                            continue
                        sec = cells[3].upper().strip()
                        raw_ans = cells[4].strip()
                        marks = int(cells[5]) if cells[5].isdigit() else None
                    else:
                        # 5-column layout (missing session)
                        sess = None
                        q_type = cells[1].upper()
                        if q_type not in ("MCQ", "MSQ", "NAT"):
                            continue
                        sec = cells[2].upper().strip()
                        raw_ans = cells[3].strip()
                        marks = int(cells[4]) if cells[4].isdigit() else None

                    opts, nmin, nmax, mta = parse_answer_value(q_type, raw_ans)
                    nranges = parse_nat_ranges(raw_ans) if q_type == "NAT" and not mta else None
                    entries.append(
                        KeyEntry(
                            q_no=q_no,
                            session_no=sess,
                            q_type=q_type,
                            section_raw=sec,
                            raw_answer=raw_ans,
                            correct_options=opts,
                            nat_min=nmin,
                            nat_max=nmax,
                            is_mta=mta,
                            marks=marks,
                            source_key_pdf=rel,
                            nat_ranges=nranges,
                        )
                    )
    return entries


def _parse_rows_from_text(pdf_path: Path) -> List[KeyEntry]:
    """Fallback parser using line-by-line PyMuPDF text (handles borderless tables)."""
    entries: List[KeyEntry] = []
    rel = str(pdf_path.as_posix())
    doc = pymupdf.open(str(pdf_path))
    try:
        for page in doc:
            lines = [ln.strip() for ln in page.get_text("text").splitlines() if ln.strip()]
            i = 0
            while i < len(lines):
                ln = lines[i]
                # Try single-line match first
                m = _LINE_RE.match(ln)
                if m:
                    q_no = int(m.group(1))
                    sess = int(m.group(2))
                    q_type = m.group(3).upper()
                    sec = m.group(4).upper()
                    raw_ans = m.group(5).strip()
                    marks = int(m.group(6))
                    opts, nmin, nmax, mta = parse_answer_value(q_type, raw_ans)
                    nranges = parse_nat_ranges(raw_ans) if q_type == "NAT" and not mta else None
                    entries.append(
                        KeyEntry(
                            q_no=q_no,
                            session_no=sess,
                            q_type=q_type,
                            section_raw=sec,
                            raw_answer=raw_ans,
                            correct_options=opts,
                            nat_min=nmin,
                            nat_max=nmax,
                            is_mta=mta,
                            marks=marks,
                            source_key_pdf=rel,
                            nat_ranges=nranges,
                        )
                    )
                    i += 1
                    continue

                # Try 6-consecutive-lines cell layout (common in PyMuPDF output)
                if (
                    i + 5 < len(lines)
                    and lines[i].isdigit()
                    and 1 <= int(lines[i]) <= 65
                    and lines[i + 1].isdigit()
                    and lines[i + 2].upper() in ("MCQ", "MSQ", "NAT")
                    and lines[i + 5] in ("1", "2")
                ):
                    q_no = int(lines[i])
                    sess = int(lines[i + 1])
                    q_type = lines[i + 2].upper()
                    sec = lines[i + 3].upper()
                    raw_ans = lines[i + 4].strip()
                    marks = int(lines[i + 5])
                    opts, nmin, nmax, mta = parse_answer_value(q_type, raw_ans)
                    nranges = parse_nat_ranges(raw_ans) if q_type == "NAT" and not mta else None
                    entries.append(
                        KeyEntry(
                            q_no=q_no,
                            session_no=sess,
                            q_type=q_type,
                            section_raw=sec,
                            raw_answer=raw_ans,
                            correct_options=opts,
                            nat_min=nmin,
                            nat_max=nmax,
                            is_mta=mta,
                            marks=marks,
                            source_key_pdf=rel,
                            nat_ranges=nranges,
                        )
                    )
                    i += 6
                    continue
                i += 1
    finally:
        doc.close()
    return entries


def parse_answer_key_pdf(pdf_path: Path) -> List[KeyEntry]:
    """Parse an official GATE answer key PDF into a list of KeyEntry rows."""
    entries = _parse_rows_from_tables(pdf_path)
    # If table extraction missed lots of rows or returned nothing, try text fallback
    if len(entries) < 10:
        fallback = _parse_rows_from_text(pdf_path)
        if len(fallback) > len(entries):
            entries = fallback
    return entries


def group_keys_by_session(entries: List[KeyEntry]) -> Dict[Optional[int], Dict[int, KeyEntry]]:
    """Group entries into {session_no: {q_no: KeyEntry}}."""
    grouped: Dict[Optional[int], Dict[int, KeyEntry]] = {}
    for e in entries:
        grouped.setdefault(e.session_no, {})[e.q_no] = e
    return grouped


def find_key_pdf(keys_root: Path, year: int, paper_code: str, shift: Optional[str]) -> Optional[Path]:
    """Locate the matching official answer key PDF for (year, paper_code, shift)."""
    yr_dir = keys_root / str(year)
    if not yr_dir.exists():
        return None

    code = paper_code.upper().replace("-", "_")
    candidates = []
    if shift:
        s_num = re.sub(r"[^0-9]", "", shift)
        if s_num:
            candidates.append(f"{code}_{s_num}_{year}_key.pdf")
        candidates.append(f"{code}_{shift}_{year}_key.pdf")
    candidates.append(f"{code}_{year}_key.pdf")
    # For XH-C1..C6 merged in 2022/2023 -> XH_2023_key.pdf
    base = code.split("_")[0]
    candidates.append(f"{base}_{year}_key.pdf")

    for name in candidates:
        p = yr_dir / name
        if p.exists():
            return p
    return None
