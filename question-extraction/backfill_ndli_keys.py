"""
Backfill 73 verified official answer keys recovered from NDLI (2017_CS1, 2018_CE1,
2014_CY, 2012_BT/CE/IN) and the local EC2015.pdf page-wrap fix (S3 GA Q.6).

Updates `question-bank/gate_master.db`, re-exports all 7 CSVs, and regenerates
`question-bank/missing_keys_report.json`.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "question-extraction"))

from schema import export_all_csvs, migrate_db  # noqa: E402

DB_PATH = ROOT / "question-bank" / "gate_master.db"
CSV_DIR = ROOT / "question-bank" / "csv"
KEYS_JSON = ROOT / "question-extraction" / "keys_ndli_verified.json"
MISSING_REPORT = ROOT / "question-bank" / "missing_keys_report.json"


def apply_keys(conn: sqlite3.Connection) -> int:
    payload = json.loads(KEYS_JSON.read_text(encoding="utf-8"))
    keys = payload["keys"]
    applied = 0
    for item in keys:
        qid = item["question_id"]
        row = conn.execute(
            "SELECT question_id, marks, q_type FROM questions WHERE question_id = ?",
            (qid,),
        ).fetchone()
        if row is None:
            raise KeyError(f"Question not found in DB: {qid}")
        if row["marks"] != item["marks"]:
            raise ValueError(
                f"Marks mismatch for {qid}: db={row['marks']} vs key={item['marks']}"
            )

        q_type = item["q_type"]
        correct_opts = (
            json.dumps(item["correct_options"])
            if item.get("correct_options") is not None
            else None
        )
        nat_min = item.get("nat_min")
        nat_max = item.get("nat_max")
        nat_ranges = (
            json.dumps(item["nat_ranges"])
            if item.get("nat_ranges") is not None
            else None
        )
        is_mta = int(item.get("is_mta", 0))
        raw_text = item["raw_answer_text"]
        src_pdf = item["source_key_pdf"]
        key_origin = "ndli" if src_pdf.startswith("https://www.ndl.gov.in/") else "iitm_bulk"

        conn.execute(
            "UPDATE questions SET q_type = ? WHERE question_id = ?",
            (q_type, qid),
        )
        conn.execute(
            "DELETE FROM answer_keys WHERE question_id = ? AND key_source = 'missing'",
            (qid,),
        )
        conn.execute(
            "UPDATE answer_keys SET is_active = 0 WHERE question_id = ?",
            (qid,),
        )
        conn.execute(
            """
            INSERT INTO answer_keys (
                question_id, correct_options, nat_min, nat_max, nat_ranges_json,
                is_mta, key_source, key_origin, is_active, raw_answer_text, source_key_pdf
            )
            VALUES (?, ?, ?, ?, ?, ?, 'integrated', ?, 1, ?, ?)
            ON CONFLICT(question_id, key_source) DO UPDATE SET
                correct_options = excluded.correct_options,
                nat_min = excluded.nat_min,
                nat_max = excluded.nat_max,
                nat_ranges_json = excluded.nat_ranges_json,
                is_mta = excluded.is_mta,
                key_origin = excluded.key_origin,
                is_active = 1,
                raw_answer_text = excluded.raw_answer_text,
                source_key_pdf = excluded.source_key_pdf
            """,
            (qid, correct_opts, nat_min, nat_max, nat_ranges, is_mta, key_origin, raw_text, src_pdf),
        )
        applied += 1
    conn.commit()
    return applied


def regenerate_missing_report(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        """
        SELECT
            q.exam_year,
            q.section,
            q.paper_code,
            q.shift,
            COUNT(*) AS missing_count,
            GROUP_CONCAT(DISTINCT q.source_pdf) AS source_pdfs
        FROM questions q
        LEFT JOIN answer_keys a
            ON a.question_id = q.question_id AND a.is_active = 1
        WHERE a.question_id IS NULL OR a.key_source = 'missing'
        GROUP BY q.exam_year, q.section, q.paper_code, q.shift
        ORDER BY q.exam_year DESC, q.section, q.paper_code, q.shift
        """
    ).fetchall()

    by_year: dict[str, int] = {}
    details = []
    total = 0
    for r in rows:
        cnt = int(r["missing_count"])
        total += cnt
        yr = str(r["exam_year"])
        by_year[yr] = by_year.get(yr, 0) + cnt
        details.append(
            {
                "exam_year": r["exam_year"],
                "section": r["section"],
                "paper_code": r["paper_code"],
                "shift": r["shift"],
                "missing_count": cnt,
                "source_pdfs": r["source_pdfs"],
            }
        )

    report = {
        "total_missing_keys": total,
        "missing_by_year": by_year,
        "details": details,
    }
    MISSING_REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def populate_key_origins(conn: sqlite3.Connection) -> dict[str, int]:
    """Ensure every answer_keys row has an accurate key_origin provenance tag."""
    conn.execute(
        """
        UPDATE answer_keys
        SET key_origin = CASE
            WHEN key_source = 'missing' THEN NULL
            WHEN source_key_pdf LIKE 'https://www.ndl.gov.in/%' THEN 'ndli'
            WHEN source_key_pdf LIKE 'pyps/answer_keys/%' THEN 'iitm_download'
            WHEN source_key_pdf LIKE 'pyps/question_papers/%' THEN 'iitm_bulk'
            ELSE key_origin
        END
        """
    )
    conn.commit()
    rows = conn.execute(
        "SELECT COALESCE(key_origin, 'NULL'), COUNT(*) FROM answer_keys WHERE is_active = 1 GROUP BY key_origin ORDER BY 1"
    ).fetchall()
    return {r[0]: int(r[1]) for r in rows}


def main() -> None:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        migrate_db(conn)
        # Refresh view so v_master_with_answers exposes key_origin
        conn.executescript(
            """
            DROP VIEW IF EXISTS v_master_with_answers;
            CREATE VIEW v_master_with_answers AS
            SELECT
                q.question_id,
                q.section,
                q.exam_year,
                q.paper_code,
                q.shift,
                q.session_no,
                q.question_no,
                q.q_type,
                q.marks,
                q.question_text,
                q.option_a,
                q.option_b,
                q.option_c,
                q.option_d,
                q.has_diagram,
                q.diagram_path,
                q.option_a_img,
                q.option_b_img,
                q.option_c_img,
                q.option_d_img,
                a.correct_options,
                a.nat_min,
                a.nat_max,
                a.nat_ranges_json,
                a.is_mta,
                a.raw_answer_text,
                a.key_source,
                a.key_origin,
                q.appearance_count,
                q.content_hash,
                q.source_pdf,
                a.source_key_pdf
            FROM questions q
            LEFT JOIN answer_keys a
                ON a.question_id = q.question_id AND a.is_active = 1;
            """
        )
        applied = apply_keys(conn)
        origins = populate_key_origins(conn)
        csv_counts = export_all_csvs(conn, CSV_DIR)
        missing = regenerate_missing_report(conn)

        totals = conn.execute(
            """
            SELECT
                COUNT(*) AS total_q,
                SUM(CASE WHEN key_source = 'final' THEN 1 ELSE 0 END) AS final_k,
                SUM(CASE WHEN key_source = 'integrated' THEN 1 ELSE 0 END) AS integ_k,
                SUM(CASE WHEN key_source = 'missing' OR key_source IS NULL THEN 1 ELSE 0 END) AS miss_k,
                SUM(CASE WHEN is_mta = 1 THEN 1 ELSE 0 END) AS mta_k
            FROM v_master_with_answers
            """
        ).fetchone()
        qtypes = dict(
            conn.execute(
                "SELECT q_type, COUNT(*) FROM questions GROUP BY q_type ORDER BY q_type"
            ).fetchall()
        )
        bad_mcq = conn.execute(
            """
            SELECT COUNT(*) FROM v_master_with_answers
            WHERE key_source IN ('final','integrated')
              AND q_type IN ('MCQ','MSQ') AND is_mta = 0
              AND (correct_options IS NULL OR correct_options = '')
            """
        ).fetchone()[0]
        bad_nat = conn.execute(
            """
            SELECT COUNT(*) FROM v_master_with_answers
            WHERE key_source IN ('final','integrated')
              AND q_type = 'NAT' AND is_mta = 0
              AND (nat_ranges_json IS NULL OR nat_ranges_json = '')
            """
        ).fetchone()[0]

        print(f"Applied NDLI/verified keys: {applied}")
        print(f"Key origins: {origins}")
        print(f"DB totals: {dict(totals)}")
        print(f"Q types:   {qtypes}")
        print(f"Integrity: bad_mcq={bad_mcq}, bad_nat={bad_nat}")
        print(f"Missing by year: {missing['missing_by_year']} (total={missing['total_missing_keys']})")
        print(f"CSVs exported: {csv_counts}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
