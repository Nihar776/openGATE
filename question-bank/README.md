# GATE Master Question Bank (`question-bank/`)

Complete **20-year (`2007–2026`)** structured PYQ bank built by:
- `question-extraction/run_phase1.py` (`2022–2026`, native text + final keys)
- `question-extraction/run_batch_c.py` (`2021`, scanned OCR + snapshots + visually-verified final keys)
- `question-extraction/run_batch_b.py` (`2020, 2017, 2015`, hybrid image-wrapped + Windows OCR + snapshots)
- `question-extraction/run_batch_a.py` (`2012, 2013, 2014, 2016, 2018`, native text + integrated keys)
- `question-extraction/run_batches_d_e.py` (`2019` verified keys, `2011, 2010` GA+CS, `2009, 2008, 2007` CS only)

- `question-extraction/backfill_ndli_keys.py` + `keys_ndli_verified.json` (backfilled `73` official keys for `2017_CS1`, `2018_CE1`, `2015_EC S3`, `2014_CY`, `2012_BT/CE/IN`)
- `question-extraction/dedupe_and_fix_bank.py` (merged `241` duplicate GA rows across `2010–2022`, deleted `3` bogus header/footer rows, and repaired `2022` `S6` `CE_S2`/`XE` & `S8` `ME_S2` official keys)
- `question-extraction/fix_bonus_audit.py` (merged `6` leftover GA dupes in `2016`/`2011` and recovered `2016` `S3` `GA Set-3` `Q.6–Q.9` from image-only p. 23 of `EC2016.pdf` + tight Venn diagram PNG)

## Final Coverage — **Phase 1 Complete & Deduplicated (All 20 Years, `2007–2026`)**
- **533 / 533 official QP PDFs accounted for** (`476` active processed → **`501` paper-sessions** + `57` non-CS `2007–2009` skipped, no GA)
- **3,062 unique questions:**
  - **1,880 Technical** (**CS `2007–2026`** + **DA `2024–2026`**)
  - **1,182 unique General Aptitude (GA)** (`2010–2026` across all disciplines)
- **6,706 question appearances** recorded in `question_appearances`
- **Question types:** `MCQ: 1,840` · `MSQ: 204` · `NAT: 529` · `UNKNOWN: 489` *(missing-key questions)*
- **Extraction methods:** `native_text: 1,777` · `hybrid: 569` · `ocr: 712` · `manual_verified: 4`
- **Answer keys:** **`2,573` matched** (`1,195` final + `1,378` integrated; `21` MTA) · **`489` missing** (tracked in `missing_keys_report.json`)
  - **Provenance (`key_origin`):** `iitm_bulk: 1,313` (`2012–2020` Drive ZIPs) · `iitm_download: 1,195` (`2021–2026` IITM website PDFs) · `ndli: 65` · `community: 0` · `NULL: 489` (missing)
  - **100% key match (`0` missing)** on **14 full years**: `2026, 2025, 2024, 2023, 2022, 2021, 2020, 2019, 2018, 2017, 2016, 2015, 2014, 2012`
- **Media:** **`189` body diagrams** + **`113` option PNGs** + **`1,479` full-question snapshots** (`question_snapshot_path`)
- **Integrity checks:** `0` empty texts without snapshot · `0` orphan appearances · `0` non-MTA MCQ/MSQ missing `correct_options` (when keyed) · `0` non-MTA NAT missing `nat_ranges_json` (when keyed)

| Year | Sessions | Tech (CS/DA) | Unique GA | Total Qs | Final Keys | Integrated Keys | Missing Keys | MTA |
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

## Layout
```text
question-bank/
├── gate_master.db              # SQLite DB (papers, questions, answer_keys, question_appearances, v_master_with_answers)
├── extraction_report.json      # 2022–2026 Phase 1 stats
├── batch_a_report.json         # Batch A (2012, 2013, 2014, 2016, 2018)
├── batch_b_report.json         # Batch B (2020, 2017, 2015)
├── batch_c_report.json         # Batch C (2021)
├── batch_de_report.json        # Batches D & E (2019, 2011, 2010, 2007–2009 CS)
├── missing_keys_report.json    # Inventory of 771 questions lacking keys in archive PDFs
├── csv/                        # 7 CSV exports (papers, technical, ga, all, answer_keys, appearances, master_with_answers)
├── diagrams/                   # Tight watermark-free body diagrams & option PNGs
└── snapshots/                  # Full-question PNG snapshots for scanned/hybrid years
```
