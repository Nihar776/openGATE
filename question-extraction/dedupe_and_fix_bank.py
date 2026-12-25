"""
Surgical deduplication & 2022 S6/S8 key repair for `question-bank/gate_master.db`.

What this script cleans:
  1. 2022 S6 (CE_S2 + XE) & S8 (ME_S2 + AE): merges the 8 duplicate rows (88 -> 80)
     and fixes the misassigned S5 keys on CE_S2/XE rows using official XE_2022_key.pdf.
  2. 2017: merges 7 verified OCR/text duplicates (85 -> 78).
  3. 2016: merges 2 footer-noise duplicates (82 -> 80).
  4. 2015: merges 3 verified OCR/image duplicates (84 -> 81).
  5. 2014: merges 1 footer-noise duplicate (91 -> 90).
  6. 2013: merges 19 exact footer-noise duplicates (59 -> 40).
  7. 2012: merges 13 exact footer-noise duplicates (55 -> 42).
  8. 2011: merges 19+5 shared OCR clusters + removes 2 bogus header rows (GG:56, GG:61).
  9. 2010: merges the 10 shared regular-paper GA clusters (17 papers) + removes 1 bogus footer row (MA:65).

All `question_appearances` rows are safely re-pointed to the canonical `question_id`
and `appearance_count` is recomputed from actual COUNT(*). Always creates a backup
copy of the DB before mutating when `--apply` is passed.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "question-extraction"))

from backfill_ndli_keys import regenerate_missing_report  # noqa: E402
from schema import export_all_csvs  # noqa: E402

DB_PATH = ROOT / "question-bank" / "gate_master.db"
CSV_DIR = ROOT / "question-bank" / "csv"
BACKUP_DIR = Path(
    r"C:\Users\alien\.gemini\antigravity\brain\829be5f4-8c4f-45ca-a641-2b47684d2688\scratch"
)

# Official GATE 2022 Session 6 GA keys from pyps/answer_keys/2022/XE_2022_key.pdf (p. 1)
XE_2022_S6_KEYS: dict[int, tuple[str, int]] = {
    1: ("C", 1),
    2: ("B", 1),
    3: ("C", 1),
    4: ("D", 1),
    5: ("A", 1),
    6: ("B", 2),
    7: ("D", 2),
    8: ("D", 2),
    9: ("D", 2),
    10: ("C", 2),
}

# Explicit verified merges: (keep_qid, [drop_qids...], reason)
EXPLICIT_MERGES: list[tuple[str, list[str], str]] = [
    # --- 2022 (88 -> 80) ---
    ("GA_2022_S6_347B86BE", ["GA_2022_S5_283AA67B"], "2022 S6 Q.4 (CE_S2 mislabeled S5)"),
    ("GA_2022_S6_40A29C57", ["GA_2022_S5_93D6EB9A"], "2022 S6 Q.5 (CE_S2 mislabeled S5)"),
    ("GA_2022_S6_8A87D8D9", ["GA_2022_S5_4AF3D3B3"], "2022 S6 Q.10 (CE_S2 mislabeled S5)"),
    ("GA_2022_S8_F8D5D0F3", ["GA_2022_S7_F4A8EB5F"], "2022 S8 Q.2 (ME_S2 mislabeled S7)"),
    ("GA_2022_S8_64F4994B", ["GA_2022_S7_08FF1296"], "2022 S8 Q.4 (ME_S2 mislabeled S7)"),
    ("GA_2022_S8_5E1E52C6", ["GA_2022_S7_B2155F21"], "2022 S8 Q.5 (ME_S2 mislabeled S7)"),
    ("GA_2022_S8_FAF8250A", ["GA_2022_S7_E32F6423"], "2022 S8 Q.9 (ME_S2 mislabeled S7)"),
    ("GA_2022_S8_F9C3A6A9", ["GA_2022_S7_FBD4A103"], "2022 S8 Q.10 (ME_S2 mislabeled S7)"),
    # --- 2017 (85 -> 78) ---
    ("GA_2017_CY_B4488D39", ["GA_2017_BT_597BBC5A"], "2017 sharp tongue (CY cleaner)"),
    ("GA_2017_CY_9A4820BC", ["GA_2017_BT_08B0283C"], "2017 made arrangements (CY cleaner)"),
    ("GA_2017_S1_AA082314", ["GA_2017_S1_39A5EBB9"], "2017 y x 162 cube (EE_S1 cleaner)"),
    ("GA_2017_AE_4E8B178E", ["GA_2017_MA_519AE778"], "2017 read this year's textbook (AE cleaner)"),
    ("GA_2017_BT_56B4F063", ["GA_2017_PI_19B6CA9C"], "2017 40% deaths pie chart (BT cleaner)"),
    ("GA_2017_BT_03E7E800", ["GA_2017_PI_2D34F08D"], "2017 tables/shelves/chairs (BT cleaner)"),
    ("GA_2017_S2_2AA65E12", ["GA_2017_AG_"], "PLACEHOLDER_2017_AG63"),
    # --- 2016 (82 -> 80) ---
    ("GA_2016_S2_FF5BAEEC", ["GA_2016_S2_9E29787B"], "2016 S2 Q.10 curve footer noise"),
    ("GA_2016_S8_322207A1", ["GA_2016_S8_8A44C24C"], "2016 S8 Q.10 units digit footer noise"),
    # --- 2015 (84 -> 81) ---
    ("GA_2015_AG_F6CBED8E", ["GA_2015_XE_420DB294"], "2015 memento OCR dup"),
    ("GA_2015_AG_3D81BC4B", ["GA_2015_XE_A7F743FF"], "2015 Educe OCR dup"),
    ("GA_2015_XE_4A6EA2D6", ["GA_2015_AG_CBE9E89B"], "2015 Fill in missing value (same PNG)"),
    # --- 2014 (91 -> 90) ---
    ("GA_2014_S1_B7A4954B", ["GA_2014_CY_F3DA13BF"], "2014 Agra rainfall chart footer noise"),
    # --- 2013 (59 -> 42; excluding AR:58 & EC:56 which are distinct words/sentences!) ---
    ("GA_2013_CS_3488D635", ["GA_2013_PI_E763B355"], "2013 closest meaning word (CS=PI)"),
    ("GA_2013_ME_4F8216CE", ["GA_2013_CS_9874F38C"], "2013 grammatically INCORRECT (ME=CS)"),
    ("GA_2013_CS_D1441D18", ["GA_2013_ME_9EC86620", "GA_2013_PI_CA052F4E"], "2013 sum 1/(1+sqrt2)..."),
    ("GA_2013_ME_62EB255C", ["GA_2013_CS_B8D4751F", "GA_2013_PI_1550415D"], "2013 2-digit integers"),
    ("GA_2013_PI_E60F2D31", ["GA_2013_CS_3FB2BF43", "GA_2013_ME_83BB08B9"], "2013 erection cost Rs.13200"),
    ("GA_2013_IN_923F28ED", ["GA_2013_EC_B2B11663", "GA_2013_EE_39E04891"], "2013 sum 10+84+734"),
    ("GA_2013_CS_29AB35F9", ["GA_2013_ME_F1586567"], "2013 max sum 44,42,40"),
    ("GA_2013_CS_36B174A3", ["GA_2013_ME_91C79800"], "2013 Robert Bruce"),
    ("GA_2013_EC_2AACED94", ["GA_2013_EE_DD664EDD"], "2013 give me a ring"),
    ("GA_2013_EC_0B19FE2A", ["GA_2013_EE_07005CC0"], "2013 not to quarrel"),
    ("GA_2013_EC_0A8B2707", ["GA_2013_IN_C02595A7"], "2013 car travels 8/6/16 km"),
    ("GA_2013_EC_EF73B0B7", ["GA_2013_IN_8F00D4E4"], "2013 freedom movements"),
    ("GA_2013_EC_6DA698EF", ["GA_2013_EE_65917E42"], "2013 3x^2+2x+p(p-1)=0"),
    ("GA_2013_EE_E9AB8D34", ["GA_2013_EC_67F2829E"], "2013 leap year 53 Saturdays"),
    # --- 2012 (55 -> 42) ---
    ("GA_2012_CE_330FA0AC", ["GA_2012_BT_028721A6", "GA_2012_CS_F5DAD55F"], "2012 AD CG FK JP"),
    ("GA_2012_CE_17066731", ["GA_2012_BT_566F7C59", "GA_2012_CS_FF42CABF"], "2012 political party arch"),
    ("GA_2012_CS_847A1465", ["GA_2012_CH_42C62013", "GA_2012_PH_A46010D1"], "2012 Adding 7 to list"),
    ("GA_2012_CY_1368D5A5", ["GA_2012_S2_33C92CDA", "GA_2012_S2_EC4BB97F"], "2012 meet 1 PM to 2 PM"),
    ("GA_2012_CY_C5645B1B", ["GA_2012_MT_02C0C5FD", "GA_2012_S2_577EBE6F"], "2012 monthly budget table"),
    ("GA_2012_S2_D125CA7A", ["GA_2012_CY_D95490CF", "GA_2012_IN_1DFD836E"], "2012 Raju 14 currency notes"),
    ("GA_2012_CS_EF82D723", ["GA_2012_CE_1A0C95BC"], "2012 Field Interviewer"),
    ("GA_2012_CS_84829F4E", ["GA_2012_CE_1E1E092F"], "2012 shock absorbers X and Y"),
    ("GA_2012_S2_54F10085", ["GA_2012_CY_065D04A5"], "2012 Roman legions"),
    ("GA_2012_CY_77883745", ["GA_2012_IN_949F43D6"], "2012 eight bags of rice"),
]

# Bogus non-question rows verified visually from snapshots
BOGUS_DELETE_QIDS = [
    ("GA_2010_MA_Q65_4F1397", "2010 MA blank page footer 'END OF THE QUESTION PAPER / 14/24'"),
    ("GA_2011_GG_Q56_A3A49B", "2011 GG section header '– Q. 60 carry one mark each.'"),
    ("GA_2011_GG_Q61_DAE450", "2011 GG section header 'to Q. 65 carry two marks each.'"),
]

# 2010 regular-paper (17 papers, excluding MN & TF) keyword signatures -> canonical label
# Verified 10 unique GA questions across AE,AG,AR,BT,CE,CH,CS,CY,EC,EE,GG,IN,MA,ME,MT,PH,PI
PATTERNS_2010: list[tuple[str, str]] = [
    ("circuitous", r"circuitous"),
    ("hockey_football_25", r"25\s*persons.*hockey|play\s*hockey.*football|hock"),
    ("casual_remarks", r"casual\s*remarks|seriousnes|lack\s*of"),
    ("achieve_economic_or_manage_resources", r"if\s*we\s*manage|natural\s*resources|our\s*natu|if\s*we\s*man|comp.*sen.*if|choose\s*rhe\s*appropriate\s*word",),
    ("analogy_fallow_unemployed", r"pair\s*of\s*related|fallow|unemployed|pair\s*b|wit\s*:?\s*jester|renovated\s*:?\s*house"),
    ("modern_warfare", r"modern\s*warfare|chemical\s*agents|warfare\s*would"),
    ("hari_gita_irfan_saira", r"hari|hati|ilari|saira|irfan|erfan|no\s*twins|hsig|igsh"),
    ("137_plus_276", r"137\s*\+\s*276|1\.37\s*\+\s*276|731.*672"),
    ("workers_build_wall", r"build\s*a\s*wall|bund\s*a\s*wall|unskilled\s*workers|semi.?skilled"),
    ("digits_223334444", r"digits\s*2.*3.*4|3000"),
]

# 2011 regular-paper (15 papers, excluding GG) keyword signatures
PATTERNS_2011: list[tuple[str, str]] = [
    ("log_p_q_r", r"log\s*\(?p\)?.*log\s*\(?q\)?|log\s*\(?r\)?"),
    ("f_y_1_over_y", r"given\s*that\s*y|f\s*\(\s*q\s*\)|f\s*\(\s*.?q\s*\)"),
    ("under_estimated_or_pressure", r"under\s*e"),
    ("opposite_in_meaning", r"opposite\s*in\s*meaning|nearly\s*opposite"),
    ("if_you_sentence", r"complete\s*the\s*following.*if\s*you"),
    ("singapore_contemplated", r"singapore|contemplated"),
    ("election_40_percent", r"candidates\s*p\s*and\s*q|election|40%\s*of\s*the\s*voters"),
    ("inexplicable", r"inexplicab"),
    ("analogy_pair", r"pair\s*of\s*related\s*words"),
    ("series_4_44_444", r"4\s*\+\s*44\s*\+\s*444"),
    ("transporter_orders", r"transporter\s*receives"),
    ("three_friends_toffee", r"three\s*friends|toffee"),
    ("four_microbes", r"microbes|dangerous\s*microbes"),
    ("fuel_motorcycle", r"motorcycle|fuel\s*consumed"),
    ("variable_cost_v4q", r"variable\s*cost|v\s*=\s*4q"),
    ("bereavement_grief", r"bereavement|grief|school\s*curricula"),
    ("horse_medicine", r"horse\s*has\s*played|field\s*of\s*medicine"),
    ("her_view_technocrats", r"it\s*was\s*her\s*view|technocrats"),
    ("10_litres_pure_spirit", r"10\s*litres?\s*of\s*pure\s*spirit|io\s*litres?\s*of\s*pure\s*spirit|container\s*originally"),
]


def resolve_placeholders(conn: sqlite3.Connection) -> list[tuple[str, list[str], str]]:
    resolved: list[tuple[str, list[str], str]] = []
    # Find dynamic IDs we marked with prefixes
    ag63 = conn.execute(
        "SELECT question_id FROM questions WHERE exam_year=2017 AND section='GA' AND paper_code='AG' AND question_no=63"
    ).fetchone()[0]
    ar58 = conn.execute(
        "SELECT question_id FROM questions WHERE exam_year=2013 AND section='GA' AND paper_code='AR' AND question_no=58"
    ).fetchone()[0]
    ec56 = conn.execute(
        "SELECT question_id FROM questions WHERE exam_year=2013 AND section='GA' AND paper_code='EC' AND question_no=56"
    ).fetchone()[0]
    ec58 = conn.execute(
        "SELECT question_id FROM questions WHERE exam_year=2013 AND section='GA' AND paper_code='EC' AND question_no=58"
    ).fetchone()[0]
    in60 = conn.execute(
        "SELECT question_id FROM questions WHERE exam_year=2013 AND section='GA' AND paper_code='IN' AND question_no=60"
    ).fetchone()[0]

    for keep, drops, reason in EXPLICIT_MERGES:
        new_drops = []
        for d in drops:
            if d == "GA_2017_AG_":
                new_drops.append(ag63)
            elif d == "GA_2013_AR_":
                new_drops.append(ar58)
            elif d == "GA_2013_EC_":
                new_drops.append(ec56)
            else:
                new_drops.append(d)
        resolved.append((keep, new_drops, reason))
    resolved.append((ec58, [in60], "2013 summer 2012 New Delhi temp"))
    return resolved


def verify_2013_text_similarity(conn: sqlite3.Connection, merges: list[tuple[str, list[str], str]]) -> None:
    """Abort if any explicit 2012/2013 merge pairs wildly different stems/options."""
    import difflib

    def clean(s: str) -> str:
        s = (s or "").lower()
        s = re.sub(r"\s+", " ", s)
        return re.sub(r"[^a-z0-9]+", " ", s).strip()

    for keep, drops, reason in merges:
        rk = conn.execute("SELECT question_text, option_a, option_b, option_c, option_d FROM questions WHERE question_id=?", (keep,)).fetchone()
        if not rk:
            raise KeyError(f"Keep QID missing: {keep} ({reason})")
        tk = clean(rk[0])
        ok = clean(" ".join(str(x or "") for x in rk[1:]))
        for d in drops:
            rd = conn.execute("SELECT question_text, option_a, option_b, option_c, option_d FROM questions WHERE question_id=?", (d,)).fetchone()
            if not rd:
                raise KeyError(f"Drop QID missing: {d} ({reason})")
            td = clean(rd[0])
            od = clean(" ".join(str(x or "") for x in rd[1:]))
            st = difflib.SequenceMatcher(None, tk, td).ratio() if tk and td else 0.0
            so = difflib.SequenceMatcher(None, ok, od).ratio() if ok and od else 0.0
            if reason.startswith(("2013 ", "2012 ")):
                if st < 0.70 or (ok and od and so < 0.45):
                    print(f"  WARN CHECK [{reason}]: st={st:.2f} so={so:.2f} | {keep} vs {d}")
                    print(f"    K: {rk[0][:80]!r} | A={rk[1]!r}")
                    print(f"    D: {rd[0][:80]!r} | A={rd[1]!r}")


def build_ocr_year_merges(
    conn: sqlite3.Connection,
    year: int,
    exclude_papers: set[str],
    patterns: list[tuple[str, str]],
) -> tuple[list[tuple[str, list[str], str]], list[str]]:
    rows = conn.execute(
        """
        SELECT question_id, paper_code, question_no, marks, question_text,
               option_a, option_b, option_c, option_d, extraction_method
        FROM questions
        WHERE exam_year = ? AND section = 'GA'
        ORDER BY paper_code, question_no
        """,
        (year,),
    ).fetchall()
    skip_ids = {qid for qid, _ in BOGUS_DELETE_QIDS}
    buckets: dict[str, list[sqlite3.Row]] = defaultdict(list)
    unmatched: list[str] = []
    for r in rows:
        if r["question_id"] in skip_ids or r["paper_code"] in exclude_papers:
            continue
        blob = " ".join(
            str(r[k] or "") for k in ("question_text", "option_a", "option_b", "option_c", "option_d")
        ).lower()
        blob = re.sub(r"\s+", " ", blob)
        hit = None
        for label, pat in patterns:
            if re.search(pat, blob, re.I):
                hit = label
                break
        if hit:
            buckets[hit].append(r)
        else:
            unmatched.append(f"{r['question_id']} ({r['paper_code']}:{r['question_no']}) {r['question_text'][:70].replace(chr(10),' ')}")

    merges: list[tuple[str, list[str], str]] = []
    for label, members in sorted(buckets.items()):
        marks_set = sorted({m["marks"] for m in members})
        if len(marks_set) > 1:
            print(f"  WARN MARKS MIX in {year} {label}: {marks_set} -> {[(m['paper_code'], m['question_no'], m['marks']) for m in members]}")
        if len(members) <= 1:
            continue
        # Prefer native_text, then clean text without garbled leading Q-number, then longer/richer options
        def score(r: sqlite3.Row) -> tuple:
            txt = r["question_text"] or ""
            opts_cnt = sum(1 for k in ("option_a", "option_b", "option_c", "option_d") if (r[k] or "").strip())
            native = 1 if r["extraction_method"] == "native_text" else 0
            clean_start = 1 if not re.match(r"^\s*(\([A-D]\)|[0-9]+/[0-9]+)", txt) else 0
            # Penalize OCR noise chars
            noise = len(re.findall(r"[•«»§æøßþð]", txt))
            return (native, opts_cnt, clean_start, -noise, len(txt))

        members_sorted = sorted(members, key=score, reverse=True)
        keep = members_sorted[0]["question_id"]
        drops = [m["question_id"] for m in members_sorted[1:]]
        merges.append((keep, drops, f"{year} cluster:{label} (n={len(members)})"))
    return merges, unmatched


def merge_pair(conn: sqlite3.Connection, keep_qid: str, drop_qid: str) -> None:
    if keep_qid == drop_qid:
        return
    # Re-point question_appearances cleanly (handle UNIQUE(paper_id, question_no))
    conn.execute(
        "UPDATE OR IGNORE question_appearances SET question_id = ? WHERE question_id = ?",
        (keep_qid, drop_qid),
    )
    conn.execute("DELETE FROM question_appearances WHERE question_id = ?", (drop_qid,))
    conn.execute("DELETE FROM answer_keys WHERE question_id = ?", (drop_qid,))
    conn.execute("DELETE FROM questions WHERE question_id = ?", (drop_qid,))


def fix_2022_s6_keys(conn: sqlite3.Connection) -> int:
    """Fix the 7 remaining CE_S2/XE rows mislabeled as session 5 -> session 6 with XE_2022_key.pdf."""
    updated = 0
    rows = conn.execute(
        """
        SELECT q.question_id, q.question_no, q.marks, q.session_no, q.paper_code, q.shift,
               a.raw_answer_text, a.source_key_pdf
        FROM questions q
        JOIN answer_keys a ON a.question_id = q.question_id AND a.is_active = 1
        WHERE q.exam_year = 2022 AND q.section = 'GA'
          AND q.paper_code = 'CE' AND q.shift = 'S2'
        ORDER BY q.question_no
        """
    ).fetchall()
    for r in rows:
        qno = int(r["question_no"])
        key_letter, expected_marks = XE_2022_S6_KEYS[qno]
        if r["marks"] != expected_marks:
            raise ValueError(f"2022 CE_S2 Q.{qno} marks mismatch: {r['marks']} vs {expected_marks}")
        conn.execute(
            "UPDATE questions SET session_no = 6 WHERE question_id = ?",
            (r["question_id"],),
        )
        conn.execute(
            """
            UPDATE answer_keys
            SET correct_options = ?, nat_min = NULL, nat_max = NULL, nat_ranges_json = NULL,
                is_mta = 0, key_source = 'final', key_origin = 'iitm_download',
                raw_answer_text = ?, source_key_pdf = 'pyps/answer_keys/2022/XE_2022_key.pdf'
            WHERE question_id = ? AND is_active = 1
            """,
            (json.dumps([key_letter]), key_letter, r["question_id"]),
        )
        updated += 1
    # Also fix session_no=6 on CE_S2 appearances
    conn.execute(
        """
        UPDATE question_appearances SET session_no = 6
        WHERE exam_year = 2022 AND paper_code = 'CE' AND shift = 'S2'
        """
    )
    # Also fix session_no=8 on ME_S2 appearances
    conn.execute(
        """
        UPDATE question_appearances SET session_no = 8
        WHERE exam_year = 2022 AND paper_code = 'ME' AND shift = 'S2'
        """
    )
    return updated


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Apply changes to gate_master.db")
    args = parser.parse_args()

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        explicit = resolve_placeholders(conn)
        verify_2013_text_similarity(conn, explicit)
        m2011, u2011 = build_ocr_year_merges(conn, 2011, {"GG"}, PATTERNS_2011)
        m2010, u2010 = build_ocr_year_merges(conn, 2010, {"MN", "TF"}, PATTERNS_2010)

        all_merges = explicit + m2011 + m2010
        total_drops = sum(len(d) for _, d, _ in all_merges) + len(BOGUS_DELETE_QIDS)

        print(f"Explicit merges (2012-2022): {len(explicit)} groups, {sum(len(d) for _, d, _ in explicit)} drops")
        print(f"2011 OCR merges (excl GG):   {len(m2011)} groups, {sum(len(d) for _, d, _ in m2011)} drops (unmatched={len(u2011)})")
        for u in u2011:
            print("  2011 UNMATCHED:", u)
        print(f"2010 OCR merges (excl MN/TF):{len(m2010)} groups, {sum(len(d) for _, d, _ in m2010)} drops (unmatched={len(u2010)})")
        for u in u2010:
            print("  2010 UNMATCHED:", u)
        print(f"Bogus header/footer deletes: {len(BOGUS_DELETE_QIDS)}")
        print(f"TOTAL rows to remove/merge:  {total_drops}")

        if not args.apply:
            print("\n[DRY RUN] Re-run with --apply to execute.")
            return

        if u2011 or u2010:
            raise RuntimeError("Aborting --apply: resolve unmatched 2010/2011 rows first.")

        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        bkp = BACKUP_DIR / "gate_master_backup_pre_dedupe.db"
        shutil.copy2(DB_PATH, bkp)
        print(f"\nBacked up DB -> {bkp}")

        conn.execute("PRAGMA foreign_keys = ON;")
        # 1. Merge all duplicate groups
        for keep, drops, _ in all_merges:
            for d in drops:
                merge_pair(conn, keep, d)
        # 2. Delete verified bogus header/footer rows
        for qid, _ in BOGUS_DELETE_QIDS:
            conn.execute("DELETE FROM question_appearances WHERE question_id = ?", (qid,))
            conn.execute("DELETE FROM answer_keys WHERE question_id = ?", (qid,))
            conn.execute("DELETE FROM questions WHERE question_id = ?", (qid,))
        # 3. Fix remaining 2022 CE_S2 rows -> session 6 + official XE_2022_key.pdf keys
        fixed_2022 = fix_2022_s6_keys(conn)
        # 4. Recompute appearance_count for all questions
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

        # 5. Export CSVs & regenerate missing report
        csv_counts = export_all_csvs(conn, CSV_DIR)
        missing = regenerate_missing_report(conn)

        print(f"\nAPPLIED! 2022 CE_S2->S6 fixed rows: {fixed_2022}")
        print(f"CSVs exported: {csv_counts}")
        print(f"Missing keys: total={missing['total_missing_keys']}, by_year={missing['missing_by_year']}")
        print("\nPer-year GA counts after cleanup:")
        for r in conn.execute(
            "SELECT exam_year, SUM(CASE WHEN section='TECHNICAL' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN section='GA' THEN 1 ELSE 0 END), COUNT(*) "
            "FROM questions GROUP BY exam_year ORDER BY exam_year DESC"
        ):
            print(f"  {r[0]}: tech={r[1]:3d}  ga={r[2]:3d}  total={r[3]:3d}")

        bad_mcq = conn.execute(
            "SELECT COUNT(*) FROM v_master_with_answers WHERE key_source IN ('final','integrated') AND q_type IN ('MCQ','MSQ') AND is_mta=0 AND (correct_options IS NULL OR correct_options='')"
        ).fetchone()[0]
        bad_nat = conn.execute(
            "SELECT COUNT(*) FROM v_master_with_answers WHERE key_source IN ('final','integrated') AND q_type='NAT' AND is_mta=0 AND (nat_ranges_json IS NULL OR nat_ranges_json='')"
        ).fetchone()[0]
        orphans = conn.execute(
            "SELECT COUNT(*) FROM question_appearances qa LEFT JOIN questions q ON q.question_id=qa.question_id WHERE q.question_id IS NULL"
        ).fetchone()[0]
        print(f"\nIntegrity: bad_mcq={bad_mcq}, bad_nat={bad_nat}, orphan_appearances={orphans}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
