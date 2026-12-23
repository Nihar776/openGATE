# Changelog

All notable milestones, extraction batches, schema updates, and fixes for the **GATE Preparation Platform** master question bank.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Commit hashes refer to `main`.

## [Unreleased]

### Added
- **Official GATE 2027 Syllabi (`syllabus/`)**: downloaded official **CS** (`10` sections), **DA** (`7` sections), and **GA** (`4` sections) PDFs from IIT Madras (`gate2027.iitm.ac.in/exam_papers_and_syllabus`) into `syllabus/raw/`, plus structured JSON (`cs_syllabus.json`, `da_syllabus.json`, `ga_syllabus.json`) and `syllabus/README.md` for Phase 2 topic tagging.
- **Batches D & E — Completed all 20 years (`2007–2026`) of Phase 1!**
  - Visually-verified official `2019` key file `question-extraction/keys_2019_verified.json` (`135/135` exact keys across all `8` GA sets + `2019_CS`, incl. `Set-4 GA Q.4 = Mark to All`, `Set-9 GA Q.10 = B OR D`, `CS Q.12 = C OR D`, `CS Q.42 = 3.7 to 3.8 OR 4.0 to 4.1`).
  - `question-extraction/run_batches_d_e.py` covering `2019` (`26` PDFs / `8` sets), `2011` (`4` native + `17` scanned), `2010` (`21` scanned), and Batch E (`2009_CS` `60` Qs, `2008_CS` `85` Qs, `2007_CS` `85` Qs; `57` non-CS PDFs skipped).
  - Generated `question-bank/batch_de_report.json` and `question-bank/missing_keys_report.json` (`771` questions without official keys in the archive PDFs).
- **Final 20-year DB totals (`2007–2026`):** **`501` paper-sessions** (`533/533` PDFs accounted for), **`3,308` unique Qs** (**`1,880` Technical CS/DA** + **`1,428` unique GA**), **`6,701` appearances**, **`2,537` matched keys** (`1,203` final + `1,334` integrated, `22` MTA), **`771` missing**, `189` body diagrams + `113` option PNGs + `1,479` question snapshots.

### Planned (Phase 2)
- Backfill external official keys for the `771` archive-omitted items listed in `missing_keys_report.json` (`2007–2011`, `2013`, `2017_CS1`).
- Optional local VLM / math-to-LaTeX upgrade over `question-bank/snapshots/` for scanned CS equations.
- Build the GATE preparation & placement web platform on top of `gate_master.db`.

## [2026-12-24] — Batch C (`GATE 2021`) Complete (`04683e1`)

### Added
- **Batch C (`GATE 2021` — completes all of Pattern 4 `2021–2026`!):**
  - Visually-verified official key files `question-extraction/cs_2021_keys.json` (`130/130` for `CS-1` S5 & `CS-2` S6, incl. `GA Q.9 = C OR D` and `CS Q.23 = 819 to 820 OR 205 to 205`) and `question-extraction/keys_2021_verified.json` (`80/80` GA keys + exact paper→session map for all `8` sessions / `30` paper-sessions).
  - `question-extraction/run_batch_c.py` combining fuzzy `Windows.Media.Ocr` anchors with left-margin dark-ink band detection (`x=72..118pt`) to extract crisp full-question snapshots for `CS-1` (`55`), `CS-2` (`55`), and all `8` GA sessions (`80/80`).
  - `2021` totals: **`30` paper-sessions**, **`110/110` CS technical**, exact **`80/80` GA**, **`190/190` verified final keys** (`0` missing, `0` empty text), **`410` appearances** linked across all sibling papers.
- Combined DB totals (**14 years, `430` sessions**): **`2,589` unique Qs** (**`1,485`** Tech + **`1,104`** GA), **`5,696` appearances**, **`2,402` matched keys** (`1,203` final + `1,199` integrated, `21` MTA), **`187` missing**, `189` body diagrams + `113` option PNGs + `769` unique snapshots.

### Planned
- **Batch D** — Pattern 3 scanned papers (`2019`, `2011`, `2010` — `68` PDFs).
- **Batch E** — Patterns 1 & 2 CS only (`2009_CS`, `2008_CS`, `2007_CS`; `57` non-CS PDFs skipped).

## [2026-12-23] — Batch B (`2020, 2017, 2015`) Hybrid Papers (`b42b102`)

### Added
- Batched Windows OCR wrapper (`question-extraction/ocr_extract.py`) calling `win_ocr.ps1` with chunked PowerShell runs and reading-order line sorting.
- Batch B hybrid extractor (`question-extraction/run_batch_b.py`) covering **`2020`, `2017`, `2015`** (`77` PDFs / `85` sessions, `1,169` cropped snapshots OCR'd in `81.9s`):
  - **`2020`**: `55` CS + exact **`80/80` GA**, **`135/135` integrated keys matched** (`0` missing, `2` MTA).
  - **`2017`**: `110` CS (`S1` + `S2`) + `85` unique GA (continuous `1..65`, GA at **END**), `139/195` integrated keys (`55` missing from `2017_CS1`). Removed `30` non-GA rows from multi-section booklets `GG`/`XE`/`XL` and merged `4` OCR duplicates.
  - **`2015`**: `165` CS (all 3 shifts × 55) + `84` unique GA, **`248/249` integrated keys matched** using **deterministic green-checkmark pixel detection** for MCQs + inline `Correct Answer :` text (with next-page wrap fallback) for NATs.
- Combined DB totals (**13 years, `400` sessions**): **`2,399` unique Qs** (**`1,375`** Tech + **`1,024`** GA), **`5,286` appearances**, **`2,212` matched keys** (`1,013` final + `1,199` integrated, `21` MTA), **`187` missing**, `189` body diagrams + `113` option PNGs + `579` unique hybrid question snapshots.

### Fixed
- `question-extraction/win_ocr.ps1`: replaced `StorageFile.GetFileFromPathAsync` (blocked by sandbox ACLs) with `[System.IO.File]::OpenRead()` + `AsRandomAccessStream()`.
- `question-extraction/parse_keys_integrated.py`: added `normalize_to_65` override so `2017` keeps continuous `1..65` numbering (GA `56..65`).
- `run_batch_b.py`: handled split 2-digit `Question Number : 3\n5` (`2017_CS1 Q.35`), next-page wrapped NAT answers (`2015_CS S1 Q.38='5', Q.58='-1'`), and skipped `2017` `GG`/`XE`/`XL` non-GA booklets.

### Planned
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
