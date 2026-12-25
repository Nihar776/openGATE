# Engineering Devlog — GATE Preparation Platform

Chronological working notebook for decisions, discoveries, bugs caught, verified metrics, and next steps. Pair with [CHANGELOG.md](../CHANGELOG.md) and machine reports under `question-bank/`.

## Project Goal
Build a master PYQ bank (`question-bank/`) for GATE preparation + placement readiness:
- **Technical questions:** **CS** and **DA** only.
- **General Aptitude (GA) questions:** from **all** papers, deduplicated across same-shift papers.
- Separate `questions` and `answer_keys` tables (MCQ, MSQ, NAT, MTA), with tight watermark-free PNG crops linked via `diagram_path` and `option_a_img`–`option_d_img`.

---

## Current Status Snapshot — **Phase 1 COMPLETE (`2007–2026`, 20 Years!)**

- **Extracted years (20 / 20):** Every single official year **`2007–2026`** complete!
- **PDFs progress (`533 / 533` QPs accounted for):** `476` active processed (`187` Phase 1 + `112` Batch A + `77` Batch B + `29` Batch C + `68` Batch D + `3` Batch E) · **`0` remaining** · `57` skipped (`2007–2009` non-CS, no GA)
- **Combined DB (`question-bank/gate_master.db`):** `501` sessions · **`3,062` unique Qs** (`1,880` Tech + `1,182` GA) · **`6,706` appearances**
- **Question types:** `MCQ: 1,840` · `MSQ: 204` · `NAT: 529` · `UNKNOWN: 489` *(missing-key questions)*
- **Extraction methods:** `native_text: 1,777` · `hybrid: 569` · `ocr: 712` · `manual_verified: 4`
- **Media:** `183` body diagrams + `113` option PNGs + `1,479` full-question snapshots (`question_snapshot_path`)
- **Answer keys:** **`2,573` matched** (`1,195` final + `1,378` integrated; `21` MTA) · **`489` missing** (tracked in `question-bank/missing_keys_report.json`; `14` full years at `0` missing!)
- **Key provenance (`key_origin`):** `iitm_bulk: 1,313` · `iitm_download: 1,195` · `ndli: 65` · `community: 0` · `NULL: 489` (missing)
- **Integrity checks:** `0` empty texts w/o snapshot (`4` w/ snapshot) · `0` orphan appearances · `0` keyed non-MTA MCQ/MSQ missing `correct_options` · `0` keyed non-MTA NAT missing `nat_ranges_json`

| Year | Sessions | Tech | GA | Total | Final | Integrated | Missing | MTA |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026 | 38 | 165 | 80 | 245 | 245 | 0 | 0 | 0 |
| 2025 | 38 | 165 | 80 | 245 | 245 | 0 | 0 | 1 |
| 2024 | 38 | 165 | 80 | 245 | 245 | 0 | 0 | 4 |
| 2023 | 36 | 55 | 80 | 135 | 135 | 0 | 0 | 2 |
| 2022 | 37 | 55 | 80 | 135 | 135 | 0 | 0 | 2 |
| 2021 | 30 | 110 | 80 | 190 | 190 | 0 | 0 | 0 |
| 2020 | 27 | 55 | 80 | 135 | 0 | 135 | 0 | 2 |
| 2019 | 26 | 55 | 80 | 135 | 0 | 135 | 0 | 1 |
| 2018 | 25 | 55 | 80 | 135 | 0 | 135 | 0 | 3 |
| 2017 | 25 | 110 | 78 | 188 | 0 | 188 | 0 | 0 |
| 2016 | 30 | 110 | 80 | 190 | 0 | 190 | 0 | 0 |
| 2015 | 30 | 165 | 81 | 246 | 0 | 246 | 0 | 0 |
| 2014 | 34 | 165 | 90 | 255 | 0 | 255 | 0 | 0 |
| 2013 | 21 | 55 | 40 | 95 | 0 | 0 | 95 | 0 |
| 2012 | 21 | 55 | 39 | 94 | 0 | 94 | 0 | 6 |
| 2011 | 21 | 55 | 24 | 79 | 0 | 0 | 79 | 0 |
| 2010 | 21 | 55 | 30 | 85 | 0 | 0 | 85 | 0 |
| 2009 | 1 | 60 | 0 | 60 | 0 | 0 | 60 | 0 |
| 2008 | 1 | 85 | 0 | 85 | 0 | 0 | 85 | 0 |
| 2007 | 1 | 85 | 0 | 85 | 0 | 0 | 85 | 0 |

---

## Batching Criteria (How Years Were Grouped)

Batches were grouped by **PDF format, answer-key layout, and extraction difficulty** (cleanest & highest-value first → oldest & trickiest last), *not* chronologically:

| Batch | Years | Basis / Grouping Criteria |
| :--- | :--- | :--- |
| **Phase 1** | `2022–2026` | **Newest & cleanest:** true native-text PDFs + separate modern official answer key PDFs (Pattern 4, `0%` OCR). |
| **Batch A** | `2012, 2013, 2014, 2016, 2018` | **True native-text PDFs** with integrated key tables (our audit found all 112 PDFs had embedded text — zero OCR needed). |
| **Batch B** | `2020, 2017, 2015` | **Hybrid / image-wrapped PDFs:** question anchors & keys were embedded text, while question bodies were crisp pasted images (needed snapshots + batched OCR; `2015` also embedded green-checkmark icons for MCQs). |
| **Batch C** | `2021` | **Fully scanned Pattern 4** with separate answer key PDFs — isolated to finish all of Pattern 4 (`2021–2026`) cleanly. |
| **Batch D** | `2019, 2011, 2010` | **Fully scanned Pattern 3** (`65` Qs, `100` marks, **with GA** — `2019` at beginning with keys; `2010–2011` at **END** without keys). |
| **Batch E** | `2009, 2008, 2007` | **Fully scanned legacy Patterns 1 & 2** (**no GA**, different counts: `60` Qs in `2009`, `85` Qs in `2007–2008`) — only the `3` CS PDFs processed; `57` non-CS PDFs skipped. |

Rationale:
1. Lock in the **newest, highest-value, cleanest years first** (`2021–2026`).
2. Avoid wasting OCR time on years that actually contained embedded text (`2012–2018`).
3. Build and test each layer incrementally (native parser → integrated keys → snapshots/OCR) and reuse it on harder scans.

---

## Remaining Work Checklist

- [x] **Phase 0:** Download & organize `2007–2026` QPs (533 PDFs) + `2021–2026` separate keys (201 PDFs) (`723fe30`)
- [x] **Phase 1 (`2022–2026`):** Extract all 187 native-text Pattern 4 papers (`723fe30`, polished in `adfb545` & `12b6e99`)
- [x] **OCR Pilot:** Evaluated `rapidocr-onnxruntime` (blocked) vs `Windows.Media.Ocr` (working) (`adfb545`)
- [x] **Batch A (`2012, 2013, 2014, 2016, 2018`):** Extract 112 native-text PDFs / 131 sessions (`12b6e99`)
- [x] **Batch B (`2020, 2017, 2015` — 77 PDFs):** Hybrid / image-wrapped papers extracted via `ocr_extract.py` + `run_batch_b.py` (`2020`: `80/80` GA & `135/135` keys; `2017`: `110` CS + `85` GA, `GG`/`XE`/`XL` cleaned; `2015`: `165` CS + `84` GA, `248/249` keys via green-checkmark + inline NAT)
- [x] **Batch C (`2021` — 29 PDFs):** Completed Pattern 4 (`2021–2026`)! Visually verified `CS_2021_key.pdf` (`130/130`) + all `8` GA sessions (`80/80`); `run_batch_c.py` extracted `110` CS + `80` GA (`190/190` final keys, `0` missing)
- [x] **Batch D (`2019, 2011, 2010` — 68 PDFs):** `2019` (`8` GA sets + `2019_CS`, `135/135` visually-verified keys!), `2011` (`55` CS + `109` unique GA, `4` native + `17` scanned), `2010` (`55` CS + `135` unique GA)
- [x] **Batch E (`2009, 2008, 2007` CS only — 3 PDFs):** `2009_CS` (`60/60`), `2008_CS` (`85/85`), `2007_CS` (`85/85`) — `57` non-CS PDFs skipped (no GA)
- [x] **Missing-keys inventory:** Generated `question-bank/missing_keys_report.json` (`771` items across archive-omitted papers)
- [x] **Syllabi fetched (`a921263`):** Official GATE 2027 **CS**, **DA**, and **GA** PDFs + structured JSON under `syllabus/`
- [x] **NDLI Official Key Backfill (`73` keys):** Recovered `2017_CS1` (`55` Tech + `1` GA), `2018_CE1` (`10` GA, incl. `Q.4 = Marks to All`), `2014_CY` (`1` GA), `2012_BT/CE/IN` (`5` GA), and local `2015_EC S3 Q.6` (`A`, page-wrap fix) via `keys_ndli_verified.json` + `backfill_ndli_keys.py`. **`14` full years now at `0` missing (`2026–2014` + `2012`)!**
- [x] **Full Bank Deduplication & `2022` `S6`/`S8` Key Fix (`dedupe_and_fix_bank.py`):** Merged `241` duplicate GA rows, deleted `3` bogus header/footer rows, and fixed `2022` `CE_S2`/`XE` (`S6`) & `ME_S2` (`S8`) keys (`2022` is now an exact `10/10` per session `1–8`!).
- [x] **Bonus Cleanup & `2016 S3` Recovery (`fix_bonus_audit.py`):** Merged `6` leftover GA dupes (`2016`: `4`, `2011`: `2` → `24`) and recovered `2016 S3` (`GA Set-3`) `Q.6–Q.9` from image-only p. 23 of `EC2016.pdf` + Venn diagram PNG (`2016` is now a true `10/10` per session `1–8`!). Missing keys: **`489`**.
- [ ] **Phase 1 (Remaining) — Backfill `489` missing answer keys:** Strictly the 6 years absent from both IIT archive and NDLI (`2013`, `2011`, `2010`, `2009`, `2008`, `2007`): **`395` CS Technical** (`2007_CS` `85`, `2008_CS` `85`, `2009_CS` `60`, `2010_CS` `55`, `2011_CS` `55`, `2013_CS` `55`) + **`94` unique GA** (`2010` `30`, `2011` `24`, `2013` `40`).
- [ ] **Phase 2 — Categorize, Cluster & Grade Questions (Next After Missing Keys):**
  1. Map every question to official syllabus **section** and **topic** using `syllabus/cs_syllabus.json`, `syllabus/da_syllabus.json`, and `syllabus/ga_syllabus.json` (hybrid Python rules + LLM/VLM for ambiguous or snapshot-only Qs).
  2. Identify and assign **difficulty** (e.g., `easy`, `medium`, `hard`, plus numeric rank/score for sorting).
  3. Add new columns/tables cleanly (`syllabus_section` — *note: avoid colliding with existing `questions.section` which holds `'GA' | 'TECHNICAL'`* — plus `topic`, `difficulty`, and optional `difficulty_score`, `tag_confidence`, `tag_source`, or a normalized `question_topics` table for cross-paper `CS` ↔ `DA` overlap tags).
  4. Sort/export clustered question views and CSVs by `(syllabus_section, topic, difficulty)`.
- [ ] **Phase 3 (Later / Optional):** Local VLM / math-to-LaTeX upgrade over `question-bank/snapshots/` for scanned CS formulas; normalized `question_assets` table if moving media to S3/CDN; build prep & placement web platform

---

## Architecture Decisions (Mini-ADRs)

### ADR-001: Separate `answer_keys` table linked via `question_id`
- **Context:** GATE publishes separate official answer keys (`2021–2026`), provisional/final revisions, and multi-answer MSQ/disjoint NAT ranges.
- **Decision:** Store `questions` and `answer_keys` separately with `UNIQUE(question_id, key_source)` and `is_active`, plus convenience view `v_master_with_answers`.
- **Consequences:** Keys can be added/revised cleanly without rewriting questions; `missing` keys are represented explicitly rather than guessed.

### ADR-002: `Windows.Media.Ocr` (`win_ocr.ps1`) instead of `rapidocr-onnxruntime`
- **Context:** `rapidocr-onnxruntime` was installed to process scanned PDFs, but importing `numpy` failed under Windows Application Control (`_multiarray_umath.pyd` blocked).
- **Decision:** Do not bypass OS policy. Use built-in, Microsoft-signed `Windows.Media.Ocr` (`en-GB`) via `question-extraction/win_ocr.ps1` (~0.3–1 s/page, line & word bounding boxes, zero extra DLLs).
- **Consequences:** Fast, 100% offline, policy-compliant. Weak on complex math notation (handled by ADR-003) and occasionally drops single-char table cells at 240 DPI (mitigated with 300–350 DPI + preprocessing on scanned keys).

### ADR-003: Hybrid OCR + rule-based Python + PNG fallback snapshots (no local LLM)
- **Context:** Scanned math/CS equations lose subscripts, fractions, and symbols under any plain OCR engine.
- **Decision:** Keep structural parsing 100% deterministic rule-based Python fed by OCR bounding boxes, and save tight original PNG snapshots (`question_snapshot_path`) for math/diagram-heavy scanned questions.
- **Consequences:** Zero hallucinated digits/signs and fast CPU runs. Editable LaTeX remains an optional Phase 2 upgrade strictly for selected CS questions.

### ADR-004: Geometric-signature watermark removal only (no single-page alpha heuristic)
- **Context:** IIT Roorkee `2025` PDFs embed the background shield watermark with a unique `xref` per page. An initial `mean_alpha < 90` soft-mask rule also matched single-page transparent-background line-art diagrams (e.g., `2026_CS1 Q.7` had `smask_mean=54.3`).
- **Decision:** Identify watermarks strictly by repeating `xref` **or** repeating `(iw, ih, rounded rect)` across `>= 40%` of pages (min 3).
- **Consequences:** Removes all 18 bogus `DA2025` watermark option crops with zero false positives on real line-art diagrams.

### ADR-005: `nat_ranges_json` alongside `nat_min` / `nat_max`
- **Context:** `TECH_GATE2023_CS_Q30` has a disjoint official key (`2 to 2 OR 4 to 4`) and `2020_CS` has wrapped `OR` ranges (`13.3 to 13.3 OR 13.5 to 13.5`).
- **Decision:** Store `nat_ranges_json` as a JSON list of `[min, max]` pairs (`[[2.0, 2.0], [4.0, 4.0]]`), keeping `nat_min`/`nat_max` populated for single-range NATs.

### ADR-006: Skip `2007–2009` non-CS & GA-only OCR for `2010–2021` non-CS
- **Context:** `2007–2009` have no GA section (Patterns 1 & 2); `2010–2021` non-CS papers are only needed for GA.
- **Decision:** Skip all 57 `2007–2009` non-CS PDFs and OCR only GA pages (`END` for `2010–2013`, `BEGINNING` for `2014–2021`) on non-CS papers.

---

## Known Edge Cases & Audit Notes

- **`BM2024.pdf`**: genuinely omits GA in the official PDF (starts at `Q.11`). Session GA is captured from sibling papers.
- **`2022` GA count = `88` (vs `80`)**: 8 diagram/spatial-puzzle rows from `CE_S2`/`ME_S2` remain unmerged because `CE_2022_key.pdf`/`ME_2022_key.pdf` report only one shift's session number, and cross-session fuzzy text merging is restricted to text-only Qs.
- **`2012–2014` `XE`/`XL` PDFs**: omit GA in those multi-section booklets (warnings logged in `batch_a_report.json`); session GA is captured from sibling papers.
- **`2016_EC_S2` / `2016_ME_S3`**: reported 6/10 GA Qs in `batch_a_report.json`; sibling papers cover the full sessions, leaving `2016` at 82 unique GA (`2` unmerged).
- **`2014` GA count = `91` (vs `90`, 9 sets × 10)**: 1 extra unmerged GA item logged.
- **Missing official keys in archive PDFs**: `2013` (all 21 PDFs, 0/21 text/image key tables), `2018` (`CE1`, `CY`, `GG`, `IN`), `2007_CS`, `2009_CS`, `2010_CS`. Note `2012_CS` Booklet A genuinely has `6` official `Marks to All` rows.
- **`2012–2020` CS embedded-text audit (2026-12-23):**
  - True native text: `2012` (21/21), `2013` (21/21, 4-booklet A/B/C/D), `2014` (22/22, multi-session), `2016` (23/23, multi-session), `2018` (25/25) — **done in Batch A**.
  - Hybrid / image-wrapped: `2020` (26 hybrid + 1 native, **27/27 text key hints!**), `2017` (28 image-wrapped, 20 key hints), `2015` (22 image-wrapped, inline `Correct Answer :`).
  - Scanned: `2021` (27 scanned, 1 hybrid, 1 native; keys: `9` native / `18` scanned), `2019` (26/26 scanned), `2011` (`17` scanned / `4` native; `2011_CS` scanned), `2010` (21/21 scanned), `2007–2009` (all scanned).
- **Schema & Media Contract:** `papers`, `questions`, `answer_keys`, `question_appearances`, and `v_master_with_answers` exported to 7 CSVs under `question-bank/csv/` (`papers.csv`, `questions_technical.csv`, `questions_ga.csv`, `questions_all.csv`, `answer_keys.csv`, `question_appearances.csv`, `master_with_answers.csv`). Frontend renders `diagram_path` and `option_a_img`–`option_d_img` directly (paths relative to `question-bank/`); deduplicated GA Qs share one canonical PNG via `question_appearances`.
- **Git hygiene:** `question-extraction/__pycache__/` is kept unstaged (`.gitignore` still contains only `CS/*` and `DA/*`).

---

## Session Log

### 2026-12-24 — NDLI Official Key Backfill (`73` Keys Recovered!)
- Inspected authenticated NDLI portal (`ndl.gov.in/cd_document/gate/gate/root`): downloaded `2017_cs1_2017.pdf` (29 pp., native key table pp. 28–29) and verified official keys for `2018_CE1`, `2014_CY`, and `2012_BT/CE/IN`. Confirmed `2013` and `2007–2011` lack keys on NDLI too.
- Verified `EC2015.pdf` p. 55 green checkmark (`1. A`) for the page-wrapped `2015_EC S3 GA Q.6`.
- Wrote `keys_ndli_verified.json` + `backfill_ndli_keys.py`, updated `gate_master.db`, re-exported all 7 CSVs, and regenerated `missing_keys_report.json`.
- **DB totals:** `2,610` matched keys (`1,203` final + `1,407` integrated, `23` MTA) · **`698` missing** (`0` missing across **14 full years**: `2026–2014` + `2012`) · `bad_mcq=0, bad_nat=0`.

### 2026-12-24 — Batches D & E Complete (**All 20 Years `2007–2026` Done!**)
- Pushed `04683e1` (Batch C, `GATE 2021`) to `github` (`Nihar776/openGATE`).
- Visually verified all `135/135` official `GATE 2019` keys (`2019_CS` pp. 17–19 + contact sheet of all 7 non-CS GA sets) into `keys_2019_verified.json`.
- Built & ran `run_batches_d_e.py` (4m20s total): extracted `2019` (`135/135`, `0` missing), `2011` (`55` CS + `109` GA), `2010` (`55` CS + `135` GA), and Batch E (`2009_CS` `60/60`, `2008_CS` `85/85`, `2007_CS` `85/85`).
- Visually spot-checked `2019_CS_TECHNICAL_Q52.png` (Unix inode NAT, `[[3.7,3.8],[4.0,4.1]]`) and `2007_CS_TECHNICAL_Q85.png` (19-year-old scan, razor sharp).
- Generated `missing_keys_report.json` (`771` items) and updated all CSVs & docs. **Final totals: `501` sessions, `3,308` unique Qs (`1,880` Tech + `1,428` GA), `6,701` appearances, `2,537` matched keys.**

### 2026-12-24 — Batch C (`GATE 2021`) Complete
- Pushed `b42b102` + `c0100dd` (`.gitignore` fix for `__pycache__/`, `*.pyc`) to `github` (`Nihar776/openGATE`).
- Discovered hard 1-bit binarization hurt `Windows.Media.Ocr` (prefers anti-aliased RGB) and single-digit cells inside thick grid lines in `2021` scanned key tables get skipped.
- Visually read and verified all 6 pages of `CS_2021_key.pdf` + 2 contact sheets of the 17 scanned `2021` GA key tables + word-coord extraction from the 9 native `2021` keys → saved zero-error `cs_2021_keys.json` (`130/130`) and `keys_2021_verified.json` (`80/80`, Sessions `1–8`).
- Built `run_batch_c.py`: fixed `CS-1`/`CS-2` GA→TECH split (`p12`/`p55`), recovered `Q.4` misread as `(2.4` via fuzzy regex + dark-ink left-margin band detector.
- Spot-checked rendered snapshots `2021_CS_S1_TECHNICAL_Q33.png` (disjoint NAT `[[819,820],[205,205]]`) and `2021_CS_S2_TECHNICAL_Q65.png` (DAG `[[929,929]]`) — razor sharp.
- Updated DB totals: **`430` sessions**, **`2,589` unique Qs** (**`1,485`** Tech + **`1,104`** GA), **`5,696` appearances**, **`2,402` matched keys** (`187` missing).

### 2026-12-23 — Batch B (`2020, 2017, 2015`) Hybrid Extraction
- Built `ocr_extract.py` batched wrapper around `win_ocr.ps1`; fixed `win_ocr.ps1` sandbox ACL error by switching from `StorageFile.GetFileFromPathAsync` to `[System.IO.File]::OpenRead()` + `AsRandomAccessStream()`.
- Built `run_batch_b.py`: cropped **1,169 snapshots** across **85 sessions** (`77` PDFs) and OCR'd all 1,169 in **`81.9s`** (~70 ms/image).
- Discovered **`2015`** PDFs embed green checkmark icons on correct MCQ options (`green=379, red=0` vs `green=0, red=413-460`) and inline `Correct Answer :` text on NATs → **`248/249` keys matched** (incl. **195/195** across all 3 CS shifts!).
- Discovered **`2017`** uses continuous `1..65` with GA at **END** (`56..65`), and multi-section booklets `GG`/`XE`/`XL` number technical Qs through `56..65` — removed those 30 non-GA rows and merged 4 OCR duplicates.
- Updated DB totals: **`400` sessions**, **`2,399` unique Qs** (**`1,375`** Tech + **`1,024`** GA), **`5,286` appearances**, **`2,212` matched keys** (`187` missing).

### 2026-12-23 — Batch A Extraction & Diagram Fix (`12b6e99`)
- Reviewed `GATE PYQ Extraction And Organization` transcript and committed pending Step 1 changes as `adfb545`.
- Audited all 346 `2007–2021` PDFs — discovered `2012–2018` are native text (161/161) and `2020` has native text answer keys (27/27).
- Diagnosed `2026`/`2023` GA `80 → 79` dip: transparent-background diagram `2026_CS1 Q.7` had `smask_mean=54.3`, triggering the `mean_alpha < 90` check. Removed that rule, rebuilt `2022–2026` (`80/80` restored, 19 diagrams restored, `18` bogus `DA2025` watermark crops still removed).
- Built `parse_keys_integrated.py` and `run_batch_a.py`; dry-run verified all 8 CS segments (`65/65`, `0` empty, `0` missing) and `only_ga=True` on `2012`/`2013`.
- Fixed 3 issues found on first Batch A pass: same-session diagram-safe GA dedup (`Q.10` dupes), `'Marks to All'` MCQ `is_mta=1` (`2018` `AE`/`EE`), and `Q.60` block-line reorder (`2012` `AE`/`AR`).
- Final combined verification: **1,820 unique Qs**, **0 empty texts**, **0 missing MCQ/MSQ options**, **0 missing NAT ranges**. Committed as `12b6e99`.
- Added `CHANGELOG.md` and `docs/DEVLOG.md`.

### 2026-12-21 — Step 1 Polish & OCR Pilot (`adfb545`)
- Added `.gitattributes`, `nat_ranges_json`, `38pt` label-snap fix (`2025_CS2 Q.56`), and geometric-signature watermark detection (`DA2025`).
- Tested `rapidocr-onnxruntime` (blocked by Windows Application Control on `_multiarray_umath.pyd`).
- Created and piloted `question-extraction/win_ocr.ps1` (`Windows.Media.Ocr`) on `2021_CS`, `CS_2021_key`, `2010_CS`, `2009_CS`, `2007_CS`.

### 2026-12-20 — Phase 0 & Phase 1 `2022–2026` (`723fe30`)
- Downloaded & extracted all official GATE PYPs (`2007–2026`) and separate answer keys (`2021–2026`); removed `pyps/_zips/`.
- Built pure-Python PyMuPDF pipeline (`patterns.py`, `schema.py`, `parse_keys.py`, `parse_questions.py`, `run_phase1.py`).
- Extracted 187 native-text Pattern 4 papers (`2022–2026`): 605 Tech + 408 GA, 1,013/1,013 keys matched.
