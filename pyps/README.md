# GATE Previous Year Papers (`pyps/`)

Official GATE Previous Year Papers (2007–2026) and separate Answer Keys (2021–2026) downloaded from:
- Official download page: https://gate2027.iitm.ac.in/download
- Bulk archive (2007–2026 QPs): linked Google Drive folder discovered dynamically by `download_pyps.py`

## Structure

```text
pyps/
├── download_pyps.py        # Resumable scraper, downloader, and ZIP extractor
├── manifest.json           # Generated inventory (URLs, sizes, SHA-256 hashes, status)
├── _zips/                  # Raw paper-wise ZIP archives (AE.zip ... XL.zip)
├── question_papers/        # Extracted PDFs grouped by paper code (2007–2026)
│   ├── AE/
│   ├── CS/
│   ├── DA/
│   └── ...
└── answer_keys/            # Separate official answer keys (2021–2026)
    ├── 2021/
    ├── 2022/
    ├── 2023/
    ├── 2024/
    ├── 2025/
    └── 2026/
```

## Notes on Answer Keys
- **2007–2020**: Answer keys are integrated inside each question paper PDF under `question_papers/<PAPER>/`.
- **2021–2026**: Answer keys are separate official PDFs under `answer_keys/<YEAR>/`. Individual 2021–2026 question paper PDFs are **not** re-downloaded from the HTML page because they are already included inside the bulk ZIP archives.

## Usage

```powershell
# Full run (downloads 2021-2026 answer keys + all 2007-2026 bulk ZIPs + extracts everything)
python pyps/download_pyps.py

# Preview without downloading
python pyps/download_pyps.py --dry-run

# Run parts independently
python pyps/download_pyps.py --only-keys
python pyps/download_pyps.py --only-zips
python pyps/download_pyps.py --only-extract

# Fetch only specific papers (e.g., CS and DA)
python pyps/download_pyps.py --papers CS DA
```
