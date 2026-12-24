"""
SQLite schema and CSV exporter for the GATE Master Question Bank.

Design:
  - Separate `questions` and `answer_keys` tables (FK on `question_id`) so
    provisional/final/revised/integrated keys can be stored & updated cleanly.
  - `question_appearances` records every (paper, shift, question_no) where a
    question appeared — essential for deduplicated General Aptitude (GA)
    questions shared across papers in the same shift.
  - `v_master_with_answers` view provides a single joined table for querying.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS papers (
    paper_id                TEXT PRIMARY KEY,
    exam_year               INTEGER NOT NULL,
    paper_code              TEXT NOT NULL,
    shift                   TEXT,
    session_no              INTEGER,
    pattern_id              INTEGER NOT NULL,
    expected_questions      INTEGER NOT NULL,
    expected_marks          INTEGER NOT NULL,
    expected_ga_position    TEXT NOT NULL,
    actual_ga_position      TEXT,
    ga_heading_verified     INTEGER NOT NULL DEFAULT 0,
    total_questions_found   INTEGER NOT NULL DEFAULT 0,
    ga_questions_found      INTEGER NOT NULL DEFAULT 0,
    tech_questions_found    INTEGER NOT NULL DEFAULT 0,
    source_qp_pdf           TEXT NOT NULL,
    source_key_pdf          TEXT,
    extraction_status       TEXT NOT NULL,
    notes                   TEXT
);

CREATE TABLE IF NOT EXISTS questions (
    question_id         TEXT PRIMARY KEY,
    section             TEXT NOT NULL CHECK (section IN ('GA', 'TECHNICAL')),
    exam_year           INTEGER NOT NULL,
    paper_code          TEXT NOT NULL,
    shift               TEXT,
    session_no          INTEGER,
    question_no         INTEGER,
    q_type              TEXT CHECK (q_type IN ('MCQ', 'MSQ', 'NAT', 'UNKNOWN')),
    marks               INTEGER,
    question_text       TEXT NOT NULL,
    option_a            TEXT,
    option_b            TEXT,
    option_c            TEXT,
    option_d            TEXT,
    has_diagram         INTEGER NOT NULL DEFAULT 0,
    diagram_path        TEXT,
    option_a_img        TEXT,
    option_b_img        TEXT,
    option_c_img        TEXT,
    option_d_img        TEXT,
    content_hash        TEXT NOT NULL,
    source_pdf          TEXT NOT NULL,
    source_page_start   INTEGER,
    source_page_end     INTEGER,
    appearance_count    INTEGER NOT NULL DEFAULT 1,
    extraction_method   TEXT NOT NULL DEFAULT 'native_text',
    question_snapshot_path TEXT
);

CREATE INDEX IF NOT EXISTS idx_questions_section ON questions(section);
CREATE INDEX IF NOT EXISTS idx_questions_year_paper ON questions(exam_year, paper_code);
CREATE INDEX IF NOT EXISTS idx_questions_hash ON questions(content_hash);

CREATE TABLE IF NOT EXISTS answer_keys (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id         TEXT NOT NULL,
    correct_options     TEXT,         -- JSON array e.g. ["B"] or ["A","C"]; NULL for NAT/MTA
    nat_min             REAL,
    nat_max             REAL,
    nat_ranges_json     TEXT,         -- JSON list of [min,max] pairs for disjoint OR ranges
    is_mta              INTEGER NOT NULL DEFAULT 0,
    key_source          TEXT NOT NULL CHECK (key_source IN ('final', 'integrated', 'provisional', 'missing')),
    key_origin          TEXT CHECK (key_origin IS NULL OR key_origin IN ('iitm_bulk', 'iitm_download', 'ndli', 'community')),
    is_active           INTEGER NOT NULL DEFAULT 1,
    raw_answer_text     TEXT,
    source_key_pdf      TEXT,
    FOREIGN KEY (question_id) REFERENCES questions(question_id) ON DELETE CASCADE,
    UNIQUE(question_id, key_source)
);

CREATE INDEX IF NOT EXISTS idx_answer_keys_qid ON answer_keys(question_id);

CREATE TABLE IF NOT EXISTS question_appearances (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id         TEXT NOT NULL,
    paper_id            TEXT NOT NULL,
    exam_year           INTEGER NOT NULL,
    paper_code          TEXT NOT NULL,
    shift               TEXT,
    session_no          INTEGER,
    question_no         INTEGER NOT NULL,
    marks               INTEGER,
    FOREIGN KEY (question_id) REFERENCES questions(question_id) ON DELETE CASCADE,
    FOREIGN KEY (paper_id) REFERENCES papers(paper_id) ON DELETE CASCADE,
    UNIQUE(paper_id, question_no)
);

CREATE INDEX IF NOT EXISTS idx_appearances_qid ON question_appearances(question_id);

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


def migrate_db(conn: sqlite3.Connection) -> None:
    """Safely add newer optional columns to an existing DB without losing data."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(questions)").fetchall()}
    if "extraction_method" not in cols:
        conn.execute("ALTER TABLE questions ADD COLUMN extraction_method TEXT NOT NULL DEFAULT 'native_text'")
    if "question_snapshot_path" not in cols:
        conn.execute("ALTER TABLE questions ADD COLUMN question_snapshot_path TEXT")
    ak_cols = {r[1] for r in conn.execute("PRAGMA table_info(answer_keys)").fetchall()}
    if "nat_ranges_json" not in ak_cols:
        conn.execute("ALTER TABLE answer_keys ADD COLUMN nat_ranges_json TEXT")
    if "key_origin" not in ak_cols:
        conn.execute(
            "ALTER TABLE answer_keys ADD COLUMN key_origin TEXT "
            "CHECK (key_origin IS NULL OR key_origin IN ('iitm_bulk', 'iitm_download', 'ndli', 'community'))"
        )
    conn.commit()


def init_db(db_path: Path, reset: bool = False) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if reset and db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    migrate_db(conn)
    conn.commit()
    return conn


def _write_query_csv(conn: sqlite3.Connection, query: str, out_path: Path) -> int:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cur = conn.execute(query)
    headers = [d[0] for d in cur.description]
    count = 0
    with out_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for row in cur:
            writer.writerow(list(row))
            count += 1
    return count


def export_all_csvs(conn: sqlite3.Connection, csv_dir: Path) -> dict[str, int]:
    csv_dir.mkdir(parents=True, exist_ok=True)
    exports = {
        "papers.csv": "SELECT * FROM papers ORDER BY exam_year DESC, paper_code, shift",
        "questions_technical.csv": (
            "SELECT * FROM questions WHERE section='TECHNICAL' "
            "ORDER BY exam_year DESC, paper_code, shift, question_no"
        ),
        "questions_ga.csv": (
            "SELECT * FROM questions WHERE section='GA' "
            "ORDER BY exam_year DESC, session_no, question_no, question_id"
        ),
        "questions_all.csv": (
            "SELECT * FROM questions "
            "ORDER BY section, exam_year DESC, paper_code, shift, question_no"
        ),
        "answer_keys.csv": "SELECT * FROM answer_keys ORDER BY question_id",
        "question_appearances.csv": (
            "SELECT * FROM question_appearances "
            "ORDER BY exam_year DESC, paper_code, shift, question_no"
        ),
        "master_with_answers.csv": (
            "SELECT * FROM v_master_with_answers "
            "ORDER BY section, exam_year DESC, paper_code, shift, question_no"
        ),
    }
    counts: dict[str, int] = {}
    for fname, sql in exports.items():
        counts[fname] = _write_query_csv(conn, sql, csv_dir / fname)
    return counts
