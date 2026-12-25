"""
Fix the 6 leftover GA duplicates (4 in 2016, 2 in 2011) and recover the 4 missing
2016 S3 (GA Set-3) questions (Q.6-Q.9) from the image-only page p.23 of EC2016.pdf.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "question-extraction"))

from backfill_ndli_keys import regenerate_missing_report  # noqa: E402
from dedupe_and_fix_bank import merge_pair  # noqa: E402
from schema import export_all_csvs  # noqa: E402

DB_PATH = ROOT / "question-bank" / "gate_master.db"
CSV_DIR = ROOT / "question-bank" / "csv"
EC2016_PDF = ROOT / "pyps" / "question_papers" / "EC" / "EC2016.pdf"
DIAG_PATH = ROOT / "question-bank" / "diagrams" / "ga" / "2016" / "EC_S2" / "2016_EC_S2_GA_Q06.png"
BACKUP_DIR = Path(
    r"C:\Users\alien\.gemini\antigravity\brain\829be5f4-8c4f-45ca-a641-2b47684d2688\scratch"
)


def content_hash(text: str, opts: tuple[str, str, str, str]) -> str:
    norm = re.sub(r"[^a-z0-9]+", " ", (text + " " + " ".join(opts)).lower()).strip()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def crop_q6_venn_diagram() -> str:
    """Crop the Venn diagram for 2016 GA Set-3 Q.6 tightly from EC2016.pdf p.23."""
    DIAG_PATH.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(EC2016_PDF))
    try:
        page = doc[22]  # 0-indexed page 23
        pr = page.rect
        # Rectangular box containing the Venn diagram sits in top-middle ~ x:36%-69%, y:9%-30%
        clip = pymupdf.Rect(pr.width * 0.365, pr.height * 0.092, pr.width * 0.688, pr.height * 0.295)
        pix = page.get_pixmap(dpi=250, clip=clip, alpha=False)
        pix.save(str(DIAG_PATH))
        print(f"Saved Venn diagram -> {DIAG_PATH} ({pix.width}x{pix.height})")
    finally:
        doc.close()
    return "diagrams/ga/2016/EC_S2/2016_EC_S2_GA_Q06.png"


def pick_cleaner(conn: sqlite3.Connection, qid_a: str, qid_b: str) -> tuple[str, str]:
    def score(qid: str) -> tuple:
        r = conn.execute(
            "SELECT question_text, option_a, option_b, option_c, option_d FROM questions WHERE question_id=?",
            (qid,),
        ).fetchone()
        txt = r[0] or ""
        opts = sum(1 for x in r[1:] if (x or "").strip())
        noise = len(re.findall(r"[•«»§æøßþð]", txt))
        return (opts, -noise, len(txt))

    return (qid_a, qid_b) if score(qid_a) >= score(qid_b) else (qid_b, qid_a)


def main() -> None:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    bkp = BACKUP_DIR / "gate_master_backup_pre_bonus.db"
    shutil.copy2(DB_PATH, bkp)
    print(f"Backed up DB -> {bkp}")

    rel_diag = crop_q6_venn_diagram()

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON;")

        # 1. Merge 4 leftover 2016 GA duplicates
        merges = [
            ("GA_2016_S2_FF5BAEEC", "GA_2016_S2_D20C253C"),
            ("GA_2016_S2_FF5BAEEC", "GA_2016_S2_2DAD34DA"),
            ("GA_2016_S4_A14A3A5B", "GA_2016_S4_CE3D8672"),
            ("GA_2016_S8_75990EAC", "GA_2016_S8_322207A1"),
        ]
        # 2. Merge 2 leftover 2011 GA duplicates (picking cleaner copy)
        merges.append(pick_cleaner(conn, "GA_2011_AG_Q65_335883", "GA_2011_CY_Q61_C20AA4"))
        merges.append(pick_cleaner(conn, "GA_2011_AR_Q65_690035", "GA_2011_CS_Q61_A74BA9"))

        for keep, drop in merges:
            exists = conn.execute("SELECT 1 FROM questions WHERE question_id=?", (drop,)).fetchone()
            if exists:
                print(f"Merging {drop} -> {keep}")
                merge_pair(conn, keep, drop)

        # 3. Insert the 4 recovered 2016 S3 (GA Set-3) questions (Q.6..Q.9)
        recovered = [
            (
                6,
                "The Venn diagram shows the preference of the student population for leisure activities.\n\nFrom the data given, the number of students who like to read books or play sports is ______.",
                ("44", "51", "79", "108"),
                "D",
                1,
                rel_diag,
            ),
            (
                7,
                "Social science disciplines were in existence in an amorphous form until the colonial period when they were institutionalized. In varying degrees, they were intended to further the colonial interest. In the time of globalization and the economic rise of postcolonial countries like India, conventional ways of knowledge production have become obsolete.\n\nWhich of the following can be logically inferred from the above statements?\n\n(i) Social science disciplines have become obsolete.\n(ii) Social science disciplines had a pre-colonial origin.\n(iii) Social science disciplines always promote colonialism.\n(iv) Social science must maintain disciplinary boundaries.",
                ("(ii) only", "(i) and (iii) only", "(ii) and (iv) only", "(iii) and (iv) only"),
                "A",
                0,
                None,
            ),
            (
                8,
                "Two and a quarter hours back, when seen in a mirror, the reflection of a wall clock without number markings seemed to show 1:30. What is the actual current time shown by the clock?",
                ("8:15", "11:15", "12:15", "12:45"),
                "D",
                0,
                None,
            ),
            (
                9,
                "M and N start from the same location. M travels 10 km East and then 10 km North-East. N travels 5 km South and then 4 km South-East. What is the shortest distance (in km) between M and N at the end of their travel?",
                ("18.60", "22.50", "20.61", "25.00"),
                "C",
                0,
                None,
            ),
        ]

        for qno, qtext, opts, key_letter, has_diag, diag_path in recovered:
            ch = content_hash(qtext, opts)
            qid = f"GA_2016_S3_{ch[:8].upper()}"
            conn.execute(
                """
                INSERT OR REPLACE INTO questions (
                    question_id, section, exam_year, paper_code, shift, session_no, question_no,
                    q_type, marks, question_text, option_a, option_b, option_c, option_d,
                    has_diagram, diagram_path, option_a_img, option_b_img, option_c_img, option_d_img,
                    content_hash, source_pdf, source_page_start, source_page_end,
                    appearance_count, extraction_method, question_snapshot_path
                ) VALUES (?, 'GA', 2016, 'EC', 'S2', 3, ?, 'MCQ', 2, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, ?, 'pyps/question_papers/EC/EC2016.pdf', 23, 23, 2, 'manual_verified', NULL)
                """,
                (qid, qno, qtext, opts[0], opts[1], opts[2], opts[3], has_diag, diag_path, ch),
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO answer_keys (
                    question_id, correct_options, nat_min, nat_max, nat_ranges_json,
                    is_mta, key_source, key_origin, is_active, raw_answer_text, source_key_pdf
                ) VALUES (?, ?, NULL, NULL, NULL, 0, 'integrated', 'iitm_bulk', 1, ?, 'pyps/question_papers/EC/EC2016.pdf')
                """,
                (qid, json.dumps([key_letter]), key_letter),
            )
            for pid, pcode, sh in [("GATE2016_EC_S2", "EC", "S2"), ("GATE2016_ME_S3", "ME", "S3")]:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO question_appearances (
                        question_id, paper_id, exam_year, paper_code, shift, session_no, question_no, marks
                    ) VALUES (?, ?, 2016, ?, ?, 3, ?, 2)
                    """,
                    (qid, pid, pcode, sh, qno),
                )
            print(f"Inserted {qid} (2016 S3 Q.{qno}, key={key_letter}, diag={has_diag})")

        # 4. Update papers table counts for GATE2016_EC_S2 and GATE2016_ME_S3
        for pid in ("GATE2016_EC_S2", "GATE2016_ME_S3"):
            ga_cnt = conn.execute(
                "SELECT COUNT(*) FROM question_appearances qa JOIN questions q ON q.question_id=qa.question_id WHERE qa.paper_id=? AND q.section='GA'",
                (pid,),
            ).fetchone()[0]
            tot_cnt = conn.execute(
                "SELECT COUNT(*) FROM question_appearances WHERE paper_id=?",
                (pid,),
            ).fetchone()[0]
            conn.execute(
                "UPDATE papers SET ga_questions_found=?, total_questions_found=? WHERE paper_id=?",
                (ga_cnt, tot_cnt, pid),
            )

        # 5. Recompute appearance_count for all questions
        conn.execute(
            """
            UPDATE questions
            SET appearance_count = COALESCE(
                (SELECT COUNT(*) FROM question_appearances qa WHERE qa.question_id = questions.question_id),
                0
            )
            """
        )
        conn.commit()

        # 6. Export CSVs & regenerate missing report
        csv_counts = export_all_csvs(conn, CSV_DIR)
        missing = regenerate_missing_report(conn)

        print("\n=== VERIFICATION ===")
        print("2016 GA per session:", conn.execute("SELECT session_no, COUNT(*) FROM questions WHERE exam_year=2016 AND section='GA' GROUP BY session_no ORDER BY session_no").fetchall())
        print("2011 GA count:", conn.execute("SELECT COUNT(*) FROM questions WHERE exam_year=2011 AND section='GA'").fetchone()[0])
        print("Totals: Qs=", conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0],
              "Tech=", conn.execute("SELECT COUNT(*) FROM questions WHERE section='TECHNICAL'").fetchone()[0],
              "GA=", conn.execute("SELECT COUNT(*) FROM questions WHERE section='GA'").fetchone()[0],
              "Appearances=", conn.execute("SELECT COUNT(*) FROM question_appearances").fetchone()[0])
        print("Key source:", conn.execute("SELECT key_source, COUNT(*) FROM answer_keys WHERE is_active=1 GROUP BY key_source ORDER BY key_source").fetchall())
        print("Key origin:", conn.execute("SELECT COALESCE(key_origin,'NULL'), COUNT(*) FROM answer_keys WHERE is_active=1 GROUP BY key_origin ORDER BY 1").fetchall())
        print("Q types:", conn.execute("SELECT q_type, COUNT(*) FROM questions GROUP BY q_type ORDER BY q_type").fetchall())
        print("Extraction methods:", conn.execute("SELECT extraction_method, COUNT(*) FROM questions GROUP BY extraction_method ORDER BY extraction_method").fetchall())
        print("Missing keys:", missing["total_missing_keys"], missing["missing_by_year"])
        print("CSVs:", csv_counts)
        bad_mcq = conn.execute("SELECT COUNT(*) FROM v_master_with_answers WHERE key_source IN ('final','integrated') AND q_type IN ('MCQ','MSQ') AND is_mta=0 AND (correct_options IS NULL OR correct_options='')").fetchone()[0]
        bad_nat = conn.execute("SELECT COUNT(*) FROM v_master_with_answers WHERE key_source IN ('final','integrated') AND q_type='NAT' AND is_mta=0 AND (nat_ranges_json IS NULL OR nat_ranges_json='')").fetchone()[0]
        orphans = conn.execute("SELECT COUNT(*) FROM question_appearances qa LEFT JOIN questions q ON q.question_id=qa.question_id WHERE q.question_id IS NULL").fetchone()[0]
        print(f"Integrity: bad_mcq={bad_mcq}, bad_nat={bad_nat}, orphan_appearances={orphans}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
