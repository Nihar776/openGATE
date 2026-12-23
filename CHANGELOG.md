# Changelog

All notable milestones, extraction batches, schema updates, and fixes for the **GATE Preparation Platform** master question bank.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Commit hashes refer to `main`.

## [Unreleased]

### Added
- `CHANGELOG.md` and `docs/DEVLOG.md` (with mini-ADR decisions, edge cases, and Batches B–E checklist).

### Planned
- **Batch B** — Hybrid / image-wrapped papers (`2020`, `2017`, `2015`).
- **Batch C** — Pattern 4 scanned papers (`2021`, plus `9` native / `18` scanned answer keys).
- **Batch D** — Pattern 3 scanned papers (`2019`, `2011`, `2010`).
- **Batch E** — Patterns 1 & 2 CS only (`2009_CS`, `2008_CS`, `2007_CS`; 57 non-CS PDFs skipped).

## [2026-12-23] — Batch A (`2012–2018`) & Diagram Restoration (`12b6e99`)

### Added
- Integrated answer key parser (`question-extraction/parse_keys_integrated.py`) supporting `2018`/`2017_CS2`/`2020` tabular keys, `2016` colon NAT ranges (`11.0 : 11.0`), `2014` 2-column compact tables, and `2012` multi-code (`Code : A/B/C/D`) + online 2-column keys.
- Batch A native-text extraction runner (`question-extraction/run_batch_a.py`) handling multi-session merged PDFs (`2014`, `2016`), Booklet A selection for `2013` A/B/C/D booklets, continuous `Q.1–65` numbering (`2012`/`2013`), and same-session diagram-safe GA deduplication.
- Non-destructive `migrate_db()` helper in `question-extraction/schema.py` adding `extraction_method` and `question_snapshot_path` to `questions`.
- Machine report `question-bank/batch_a_report.json` and updated `question-bank/README.md`.
- Extracted **112 PDFs / 131 sessions** (`2012, 2013, 2014, 2016, 2018`): **440 CS technical Qs** (`8 × 55`), **367 unique GA Qs** (`1,242` raw), **677 integrated keys matched** (`130` missing, mostly `2013`).
- Combined DB totals: **318 sessions**, **1,820 unique Qs** (**1,045** Tech + **775** GA), **4,147 appearances**, **189 body diagrams + 113 option images**.

### Fixed
- **Transparent-background diagram restoration (`2022–2026`)**: removed the overly aggressive `mean_alpha < 90` soft-mask watermark heuristic in `question-extraction/parse_questions.py` that misclassified line-art PNGs (e.g., `2026_CS1 Q.7`, `smask_mean=54.3`). Keeps all 18 bogus `DA2025` watermark option crops removed while restoring 19 real diagrams and exact **80/80** GA counts for `2026` and `2023`.
- Flagged `'Marks to All'` MCQ keys (`2018` `AE`/`EE`) as `is_mta=1` in `parse_keys_integrated.py`.
- Fixed PyMuPDF block-merge quirk where a standalone `Q.60` label appeared below its stem in `2012` (`AE`/`AR`), bringing empty `question_text` rows to **0**.
- Fixed `only_ga=True` early-stop guard for continuous `Q.1–65` papers (`2012`/`2013`, where GA is at the end).

## [2026-12-23] — Step 1 Polish & Windows OCR Helper (`adfb545`)

### Added
- `.gitattributes` marking `*.pdf`, `*.db`, `*.png`, `*.jpg`, `*.jpeg`, `*.zip` as `binary`.
- `question-extraction/win_ocr.ps1` batch OCR helper using built-in Microsoft-signed `Windows.Media.Ocr` (`en-GB`, line + word bounding boxes).
- `nat_ranges_json` column on `answer_keys` and `v_master_with_answers` to store disjoint `OR` NAT ranges (e.g., `TECH_GATE2023_CS_Q30`: `[[2.0, 2.0], [4.0, 4.0]]`).

### Fixed
- Geometric-signature watermark detection `(iw, ih, rounded rect)` in `parse_questions.py` removing IIT Roorkee 2025 per-page unique-xref watermark crops (all 18 bogus `DA2025` option images eliminated).
- Raised right-column `Q.N` label-snapping threshold (`22pt → 38pt`) to recover `2025_CS2 Q.56`.

### Removed
- *(Superseded in `12b6e99`)* Soft-mask low-alpha watermark check initially caused `2026`/`2023` GA counts to dip `80 → 79` before being removed in `12b6e99`.

## [2026-12-20] — Phase 0 Downloads & Phase 1 Extraction `2022–2026` (`723fe30`)

### Added
- **Phase 0 (`pyps/`)**: `download_pyps.py`, `manifest.json`, `README.md`; downloaded & extracted **533 official QP PDFs (`2007–2026`)** from 35 bulk ZIPs and **201 separate official Answer Key PDFs (`2021–2026`)**. Deleted `pyps/_zips/` (~1.08 GB) after extraction.
- **Phase 1 (`question-extraction/` → `question-bank/`)**: `patterns.py` (4 exam patterns across `2007–2026`), `schema.py`, `parse_keys.py`, `parse_questions.py`, `run_phase1.py`.
- Extracted all **187 native-text Pattern 4 papers (`2022–2026`)**: **605 technical Qs** (`CS` `2022–2026` + `DA` `2024–2026`), **408 unique GA Qs** (`1,860` raw, `2,465` appearances), **1,013/1,013** final keys matched (`11` MTA), exported to `gate_master.db` + 7 CSVs + `extraction_report.json`.
