#!/usr/bin/env python3
"""
Phase 1 Orchestrator: Build the GATE Master Question Bank (Pattern 4: 2022-2026 native-text PDFs).

Extracts:
  1. TECHNICAL questions from CS (2022-2026) and DA (2024-2026) papers.
  2. GENERAL APTITUDE (GA) questions from ALL native-text 2022-2026 papers across all
     disciplines, deduplicated via SHA-256 content hash (plus same-year/same-session merge
     when verified against official answer keys). Tracks every paper/shift appearance in
     `question_appearances`.
  3. Separate `answer_keys` table matched from official 2022-2026 Answer Key PDFs.
  4. Tight, watermark-free diagram PNG crops under `question-bank/diagrams/`.
  5. Both SQLite (`question-bank/gate_master.db`) and CSV exports (`question-bank/csv/`).
  6. Inventory of scanned PDFs (2007-2021) awaiting OCR in `extraction_report.json`.

Usage:
    python question-extraction/run_phase1.py
    python question-extraction/run_phase1.py --only-cs-da
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))

from parse_keys import KeyEntry, find_key_pdf, parse_answer_key_pdf
from parse_questions import ExtractedQuestion, parse_question_paper
from patterns import get_expected_ga_position, get_pattern_for_year
from schema import export_all_csvs, init_db

REPO_ROOT = Path(__file__).resolve().parent.parent
QPS_ROOT = REPO_ROOT / "pyps" / "question_papers"
KEYS_ROOT = REPO_ROOT / "pyps" / "answer_keys"
BANK_ROOT = REPO_ROOT / "question-bank"
DB_PATH = BANK_ROOT / "gate_master.db"
CSV_DIR = BANK_ROOT / "csv"
DIAG_DIR = BANK_ROOT / "diagrams"
REPORT_PATH = BANK_ROOT / "extraction_report.json"

TECH_TARGET_PAPERS = {"CS", "DA"}


def parse_paper_meta(pdf_path: Path) -> Tuple[Optional[int], str, Optional[str]]:
    """Infer (exam_year, paper_code, shift) from path like CS/2026_CS1.pdf or XH-C1/XH-C1-2025.pdf."""
    paper_folder = pdf_path.parent.name.upper()
    stem = pdf_path.stem.upper()

    m_yr = re.search(r"(20(?:0[7-9]|1[0-9]|2[0-6]))", stem)
    year = int(m_yr.group(1)) if m_yr else None

    shift: Optional[str] = None
    # Patterns: 2026_CS1, 2024_CE2, 2023_GG1, ME2022_1, ME2022_2
    m_s1 = re.search(rf"{paper_folder}[-_]?([12])(?:\b|$)", stem)
    if m_s1 and not paper_folder.startswith("XH"):
        shift = f"S{m_s1.group(1)}"
    elif re.search(r"_([12])$", stem):
        shift = f"S{re.search(r'_([12])$', stem).group(1)}"

    return year, paper_folder, shift


def is_text_pdf(pdf_path: Path, min_chars: int = 100) -> bool:
    doc = pymupdf.open(str(pdf_path))
    try:
        chars = sum(len(doc[i].get_text().strip()) for i in range(min(3, len(doc))))
        return chars >= min_chars
    finally:
        doc.close()


def match_key_entry(
    entries: List[KeyEntry],
    paper_code: str,
    shift: Optional[str],
    section: str,
    q_no: int,
) -> Optional[KeyEntry]:
    """Find best matching KeyEntry for (paper_code, shift, section, q_no)."""
    if not entries:
        return None
    cands = [e for e in entries if e.q_no == q_no]
    if not cands:
        return None

    if section == "GA":
        ga_cands = [e for e in cands if e.section_raw == "GA"]
        if ga_cands:
            return ga_cands[0]
        return cands[0]

    # Technical matching (handle CS vs CS-1 vs CS1, CE-2, XH-C1, etc.)
    norm_code = re.sub(r"[^A-Z0-9]", "", paper_code.upper())
    norm_shift_num = re.sub(r"[^0-9]", "", shift or "")
    target_variants = {norm_code}
    if norm_shift_num:
        target_variants.add(f"{norm_code}{norm_shift_num}")

    for e in cands:
        esec = re.sub(r"[^A-Z0-9]", "", e.section_raw.upper())
        if esec in target_variants:
            return e
    # Non-GA fallback
    tech_cands = [e for e in cands if e.section_raw != "GA"]
    if tech_cands:
        return tech_cands[0]
    return cands[0]


def infer_session_no(entries: List[KeyEntry], paper_code: str, shift: Optional[str]) -> Optional[int]:
    if not entries:
        return None
    # Prefer GA entry session number if unique
    ga_sessions = {e.session_no for e in entries if e.section_raw == "GA" and e.session_no is not None}
    if len(ga_sessions) == 1:
        return next(iter(ga_sessions))
    # Else match technical section
    norm_code = re.sub(r"[^A-Z0-9]", "", paper_code.upper())
    s_num = re.sub(r"[^0-9]", "", shift or "")
    variants = {norm_code, f"{norm_code}{s_num}"} if s_num else {norm_code}
    for e in entries:
        if re.sub(r"[^A-Z0-9]", "", e.section_raw.upper()) in variants and e.session_no is not None:
            return e.session_no
    all_sessions = sorted({e.session_no for e in entries if e.session_no is not None})
    return all_sessions[0] if all_sessions else None


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 1 extraction (Pattern 4: 2022-2026).")
    parser.add_argument("--only-cs-da", action="store_true", help="Only process CS and DA papers (debug/fast).")
    parser.add_argument("--years", nargs="+", type=int, default=[2026, 2025, 2024, 2023, 2022], help="Years to extract.")
    args = parser.parse_args()

    t0 = time.time()
    target_years = set(args.years)

    # Fresh DB & diagrams output for deterministic rebuild
    if DIAG_DIR.exists():
        shutil.rmtree(DIAG_DIR)
    DIAG_DIR.mkdir(parents=True, exist_ok=True)
    conn = init_db(DB_PATH, reset=True)

    # Cache parsed key PDFs so merged keys (e.g. XH_2023_key.pdf) are parsed only once
    key_cache: Dict[Path, List[KeyEntry]] = {}

    def get_keys(kp: Optional[Path]) -> List[KeyEntry]:
        if kp is None:
            return []
        if kp not in key_cache:
            key_cache[kp] = parse_answer_key_pdf(kp)
        return key_cache[kp]

    # Track GA deduplication: content_hash -> question_id
    ga_hash_to_qid: Dict[str, str] = {}
    # Also track (year, session_no, q_no) -> question_id for exact same-shift GA merges
    # AND (year, q_no) -> list[question_id] for fuzzy cross-shift GA merges (catches
    # cases like 2022 CE_S2 == XE and ME_S2 == AE where merged key PDFs only report 1 session!)
    ga_session_slot: Dict[Tuple[int, int, int], str] = {}
    ga_year_qno_pool: Dict[Tuple[int, int], List[str]] = defaultdict(list)

    all_pdfs = sorted(QPS_ROOT.rglob("*.pdf"))
    pending_ocr: List[Dict] = []
    papers_processed = 0
    warnings_log: List[Dict] = []

    stats = {
        "tech_extracted": 0,
        "ga_raw_seen": 0,
        "ga_unique_stored": 0,
        "ga_duplicates_skipped": 0,
        "ga_merged_by_session_slot": 0,
        "diagrams_saved": 0,
        "option_images_saved": 0,
        "keys_matched": 0,
        "keys_missing": 0,
        "mta_count": 0,
    }

    # Process CS & DA first so canonical GA question IDs prefer CS/DA if shared
    def _sort_key(p: Path):
        yr, code, shift = parse_paper_meta(p)
        priority = 0 if code in TECH_TARGET_PAPERS else 1
        return (priority, -(yr or 0), code, shift or "", p.name)

    all_pdfs.sort(key=_sort_key)

    for pdf_path in all_pdfs:
        year, paper_code, shift = parse_paper_meta(pdf_path)
        if year is None:
            warnings_log.append({"pdf": str(pdf_path), "issue": "Could not infer year"})
            continue

        pattern = get_pattern_for_year(year)
        exp_ga_pos = get_expected_ga_position(year) or "NONE"
        rel_qp = str(pdf_path.relative_to(REPO_ROOT).as_posix())

        # Defer non-target years & scanned PDFs to pending OCR inventory
        if year not in target_years:
            pending_ocr.append(
                {
                    "year": year,
                    "paper_code": paper_code,
                    "shift": shift,
                    "pattern_id": pattern.pattern_id,
                    "expected_ga_position": exp_ga_pos,
                    "reason": "year_outside_current_run",
                    "source_pdf": rel_qp,
                }
            )
            continue

        if args.only_cs_da and paper_code not in TECH_TARGET_PAPERS:
            continue

        if not is_text_pdf(pdf_path):
            pending_ocr.append(
                {
                    "year": year,
                    "paper_code": paper_code,
                    "shift": shift,
                    "pattern_id": pattern.pattern_id,
                    "expected_ga_position": exp_ga_pos,
                    "reason": "scanned_image_pdf_needs_ocr",
                    "source_pdf": rel_qp,
                }
            )
            continue

        is_tech_target = paper_code in TECH_TARGET_PAPERS
        paper_id = f"GATE{year}_{paper_code}{f'_{shift}' if shift else ''}"
        # Handle rare duplicate filename in same folder (e.g. 2022_CE.pdf vs 2022_CE1.pdf)
        existing = conn.execute("SELECT 1 FROM papers WHERE paper_id=?", (paper_id,)).fetchone()
        if existing:
            paper_id = f"{paper_id}_{pdf_path.stem}"

        key_pdf = find_key_pdf(KEYS_ROOT, year, paper_code, shift)
        key_entries = get_keys(key_pdf)
        rel_key = str(key_pdf.relative_to(REPO_ROOT).as_posix()) if key_pdf else None
        session_no = infer_session_no(key_entries, paper_code, shift)

        # Diagram output directory
        sub_label = f"{paper_code}_{shift}" if shift else paper_code
        diag_out = DIAG_DIR / ("technical" if is_tech_target else "ga") / str(year) / sub_label

        def _prefix_fn(q: ExtractedQuestion, _yr=year, _code=paper_code, _sh=shift):
            sh = f"_{_sh}" if _sh else ""
            return f"{_yr}_{_code}{sh}_{q.section}_Q{q.q_no:02d}"

        try:
            res = parse_question_paper(
                pdf_path,
                only_ga=not is_tech_target,
                expected_ga_position=exp_ga_pos,
                crop_diagrams=True,
                diagram_out_dir=diag_out,
                bank_root=BANK_ROOT,
                file_prefix_fn=_prefix_fn,
            )
        except Exception as exc:  # noqa: BLE001
            warnings_log.append({"pdf": rel_qp, "issue": f"Parse error: {exc}"})
            print(f"  [ERROR] {rel_qp}: {exc}", flush=True)
            continue

        if res.warnings:
            warnings_log.append({"pdf": rel_qp, "warnings": res.warnings})

        ga_found = sum(1 for q in res.questions if q.section == "GA")
        tech_found = sum(1 for q in res.questions if q.section == "TECHNICAL")
        status = "OK" if not res.warnings else "OK_WITH_WARNINGS"

        conn.execute(
            """
            INSERT INTO papers (
                paper_id, exam_year, paper_code, shift, session_no,
                pattern_id, expected_questions, expected_marks,
                expected_ga_position, actual_ga_position, ga_heading_verified,
                total_questions_found, ga_questions_found, tech_questions_found,
                source_qp_pdf, source_key_pdf, extraction_status, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                paper_id,
                year,
                paper_code,
                shift,
                session_no,
                pattern.pattern_id,
                pattern.expected_questions,
                pattern.expected_marks,
                exp_ga_pos,
                res.actual_ga_position,
                1 if res.ga_heading_verified else 0,
                len(res.questions),
                ga_found,
                tech_found,
                rel_qp,
                rel_key,
                status,
                "; ".join(res.warnings) if res.warnings else None,
            ),
        )

        for q in res.questions:
            ke = match_key_entry(key_entries, paper_code, shift, q.section, q.q_no)
            marks = ke.marks if (ke and ke.marks is not None) else q.marks_hint
            q_type = ke.q_type if ke else "UNKNOWN"

            if q.section == "GA":
                stats["ga_raw_seen"] += 1
                dedup_qid = ga_hash_to_qid.get(q.content_hash)

                # Secondary check: same (year, session_no, q_no) slot (>= 0.80 Jaccard)
                if dedup_qid is None and session_no is not None:
                    slot_key = (year, session_no, q.q_no)
                    if slot_key in ga_session_slot:
                        existing_qid = ga_session_slot[slot_key]
                        row = conn.execute(
                            "SELECT question_text FROM questions WHERE question_id=?", (existing_qid,)
                        ).fetchone()
                        if row:
                            t1 = set(re.findall(r"[a-z0-9]+", (row["question_text"] or "").lower()))
                            t2 = set(re.findall(r"[a-z0-9]+", (q.question_text or "").lower()))
                            if t1 and t2:
                                jaccard = len(t1 & t2) / len(t1 | t2)
                                if jaccard >= 0.80:
                                    dedup_qid = existing_qid
                                    ga_hash_to_qid[q.content_hash] = existing_qid
                                    stats["ga_merged_by_session_slot"] += 1

                # Tertiary check: same (year, q_no) with high token overlap (>= 0.85 Jaccard)
                # ONLY for text-only questions (never merge diagram/spatial puzzles across
                # different sessions that share similar wording like "paper folded along...").
                if dedup_qid is None and not q.has_diagram:
                    t2 = set(re.findall(r"[a-z0-9]+", (q.question_text or "").lower()))
                    if len(t2) >= 5:
                        for existing_qid in ga_year_qno_pool.get((year, q.q_no), []):
                            row = conn.execute(
                                "SELECT question_text, has_diagram FROM questions WHERE question_id=?", (existing_qid,)
                            ).fetchone()
                            if not row or row["has_diagram"]:
                                continue
                            t1 = set(re.findall(r"[a-z0-9]+", (row["question_text"] or "").lower()))
                            if t1 and (len(t1 & t2) / len(t1 | t2)) >= 0.85:
                                dedup_qid = existing_qid
                                ga_hash_to_qid[q.content_hash] = existing_qid
                                stats["ga_merged_by_session_slot"] += 1
                                break

                if dedup_qid is not None:
                    # Duplicate GA question — record appearance, bump counter, clean duplicate cropped PNGs
                    stats["ga_duplicates_skipped"] += 1
                    conn.execute(
                        "UPDATE questions SET appearance_count = appearance_count + 1 WHERE question_id=?",
                        (dedup_qid,),
                    )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO question_appearances
                            (question_id, paper_id, exam_year, paper_code, shift, session_no, question_no, marks)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (dedup_qid, paper_id, year, paper_code, shift, session_no, q.q_no, marks),
                    )
                    # Remove redundant diagram PNGs written for this duplicate
                    for rel_img in (q.diagram_path, q.option_a_img, q.option_b_img, q.option_c_img, q.option_d_img):
                        if rel_img:
                            fp = BANK_ROOT / rel_img
                            if fp.exists():
                                fp.unlink()
                    continue

                qid = f"GA_{year}_S{session_no if session_no is not None else 'X'}_{q.content_hash[:8].upper()}"
                if conn.execute("SELECT 1 FROM questions WHERE question_id=?", (qid,)).fetchone():
                    qid = f"{qid}_{q.q_no:02d}"
                ga_hash_to_qid[q.content_hash] = qid
                if session_no is not None:
                    ga_session_slot.setdefault((year, session_no, q.q_no), qid)
                ga_year_qno_pool[(year, q.q_no)].append(qid)
                stats["ga_unique_stored"] += 1
            else:
                qid = f"TECH_{paper_id}_Q{q.q_no:02d}"
                stats["tech_extracted"] += 1

            # Count saved images
            if q.diagram_path:
                stats["diagrams_saved"] += 1
            for opt_im in (q.option_a_img, q.option_b_img, q.option_c_img, q.option_d_img):
                if opt_im:
                    stats["option_images_saved"] += 1

            conn.execute(
                """
                INSERT INTO questions (
                    question_id, section, exam_year, paper_code, shift, session_no,
                    question_no, q_type, marks, question_text,
                    option_a, option_b, option_c, option_d,
                    has_diagram, diagram_path,
                    option_a_img, option_b_img, option_c_img, option_d_img,
                    content_hash, source_pdf, source_page_start, source_page_end, appearance_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    qid,
                    q.section,
                    year,
                    paper_code,
                    shift,
                    session_no,
                    q.q_no,
                    q_type,
                    marks,
                    q.question_text,
                    q.option_a,
                    q.option_b,
                    q.option_c,
                    q.option_d,
                    1 if q.has_diagram else 0,
                    q.diagram_path,
                    q.option_a_img,
                    q.option_b_img,
                    q.option_c_img,
                    q.option_d_img,
                    q.content_hash,
                    rel_qp,
                    q.page_start,
                    q.page_end,
                ),
            )

            conn.execute(
                """
                INSERT OR IGNORE INTO question_appearances
                    (question_id, paper_id, exam_year, paper_code, shift, session_no, question_no, marks)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (qid, paper_id, year, paper_code, shift, session_no, q.q_no, marks),
            )

            if ke is not None:
                stats["keys_matched"] += 1
                if ke.is_mta:
                    stats["mta_count"] += 1
                conn.execute(
                    """
                    INSERT OR REPLACE INTO answer_keys
                        (question_id, correct_options, nat_min, nat_max, nat_ranges_json, is_mta, key_source, is_active, raw_answer_text, source_key_pdf)
                    VALUES (?, ?, ?, ?, ?, ?, 'final', 1, ?, ?)
                    """,
                    (
                        qid,
                        ke.correct_options_json,
                        ke.nat_min,
                        ke.nat_max,
                        ke.nat_ranges_json,
                        1 if ke.is_mta else 0,
                        ke.raw_answer,
                        rel_key,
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
                    (qid, rel_key),
                )

        papers_processed += 1
        if is_tech_target or papers_processed % 25 == 0:
            print(
                f"  [{papers_processed:>3}] {paper_id:20s} | sess={str(session_no):>2} | GA={ga_found:>2} TECH={tech_found:>2} | "
                f"unique_GA={stats['ga_unique_stored']} dup_GA={stats['ga_duplicates_skipped']}",
                flush=True,
            )

    conn.commit()

    # Remove empty diagram subdirectories left after duplicate PNG cleanup
    for d in sorted(DIAG_DIR.rglob("*"), reverse=True):
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()

    # Export all CSVs
    csv_counts = export_all_csvs(conn, CSV_DIR)

    # Breakdown summaries from DB
    ga_by_year = {
        str(r["exam_year"]): r["cnt"]
        for r in conn.execute("SELECT exam_year, COUNT(*) as cnt FROM questions WHERE section='GA' GROUP BY exam_year ORDER BY exam_year DESC")
    }
    tech_by_paper = {
        (f"{r['exam_year']}_{r['paper_code']}_{r['shift']}" if r["shift"] else f"{r['exam_year']}_{r['paper_code']}"): r["cnt"]
        for r in conn.execute(
            "SELECT exam_year, paper_code, shift, COUNT(*) as cnt FROM questions WHERE section='TECHNICAL' "
            "GROUP BY exam_year, paper_code, shift ORDER BY exam_year DESC, paper_code, shift"
        )
    }
    type_counts = {
        r["q_type"]: r["cnt"]
        for r in conn.execute("SELECT q_type, COUNT(*) as cnt FROM questions GROUP BY q_type")
    }
    conn.close()

    # Count pending OCR by year/pattern
    ocr_by_year: Dict[str, int] = defaultdict(int)
    for item in pending_ocr:
        ocr_by_year[str(item["year"])] += 1

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": round(time.time() - t0, 2),
        "years_extracted": sorted(target_years, reverse=True),
        "papers_processed": papers_processed,
        "stats": stats,
        "question_type_counts": type_counts,
        "ga_unique_by_year": ga_by_year,
        "technical_by_paper": tech_by_paper,
        "csv_row_counts": csv_counts,
        "warnings_count": len(warnings_log),
        "warnings": warnings_log[:100],
        "pending_ocr_total": len(pending_ocr),
        "pending_ocr_by_year": dict(sorted(ocr_by_year.items(), reverse=True)),
        "pending_ocr_sample": pending_ocr[:30],
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("\n=== PHASE 1 EXTRACTION SUMMARY ===")
    print(f"Elapsed:                {report['elapsed_seconds']}s")
    print(f"Papers processed:       {papers_processed}")
    print(f"Technical (CS/DA):      {stats['tech_extracted']}")
    print(f"GA raw seen:            {stats['ga_raw_seen']}")
    print(f"GA unique stored:       {stats['ga_unique_stored']} (by year: {ga_by_year})")
    print(f"GA duplicates skipped:  {stats['ga_duplicates_skipped']} (session-slot merged: {stats['ga_merged_by_session_slot']})")
    print(f"Diagrams saved:         {stats['diagrams_saved']} body + {stats['option_images_saved']} option images")
    print(f"Keys matched / missing: {stats['keys_matched']} / {stats['keys_missing']} (MTA: {stats['mta_count']})")
    print(f"Type breakdown:         {type_counts}")
    print(f"Warnings:               {len(warnings_log)}")
    print(f"Pending OCR PDFs:       {len(pending_ocr)} (2021 + 2007-2020)")
    print(f"DB:                     {DB_PATH}")
    print(f"CSVs:                   {CSV_DIR} -> {csv_counts}")
    print(f"Report:                 {REPORT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
