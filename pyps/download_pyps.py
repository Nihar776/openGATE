#!/usr/bin/env python3
"""
Phase 0: GATE PYP Bulk Downloader & Organizer
---------------------------------------------
Scrapes https://gate2027.iitm.ac.in/download to:
  1. Discover the official Google Drive bulk download folder (2007-2026 QPs as ZIPs)
     and download all paper-wise ZIP archives into pyps/_zips/.
  2. Discover and download ONLY the separate official Answer Key PDFs for 2021-2026
     into pyps/answer_keys/<year>/ (skips individual 2021-2026 QP PDFs because they
     are already included in the bulk download).
  3. Safely extract all ZIP archives into pyps/question_papers/<PAPER>/ with flat,
     consistent folder nesting.
  4. Write pyps/manifest.json recording source URLs, sizes, SHA-256 hashes, and status.

Note: 2007-2020 question papers contain integrated answer keys inside the same PDF.
      2021-2026 answer keys are separate PDFs under pyps/answer_keys/<year>/.

Usage:
    python download_pyps.py                  # Full download + extract
    python download_pyps.py --dry-run        # Preview everything without downloading
    python download_pyps.py --only-keys      # Only download 2021-2026 answer keys
    python download_pyps.py --only-zips      # Only download bulk ZIPs (+ extract)
    python download_pyps.py --only-extract   # Only extract already-downloaded ZIPs
    python download_pyps.py --papers CS DA   # Download/extract only specific paper ZIPs
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

SOURCE_PAGE = "https://gate2027.iitm.ac.in/download"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    )
}

BASE_DIR = Path(__file__).resolve().parent
ZIPS_DIR = BASE_DIR / "_zips"
QPS_DIR = BASE_DIR / "question_papers"
KEYS_DIR = BASE_DIR / "answer_keys"
MANIFEST_PATH = BASE_DIR / "manifest.json"


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


def is_valid_pdf(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < 100:
        return False
    with path.open("rb") as f:
        return f.read(5) == b"%PDF-"


def is_valid_zip(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < 100:
        return False
    try:
        with zipfile.ZipFile(path, "r") as zf:
            return len(zf.namelist()) > 0
    except zipfile.BadZipFile:
        return False


def sanitize_code(label: str) -> str:
    """Normalize a paper code label like 'CS-1', 'XH-C1', 'AE' -> safe filename stem."""
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", label.strip().upper()).strip("_")
    return cleaned or "UNKNOWN"


def scrape_download_page(page_url: str = SOURCE_PAGE) -> Tuple[Optional[str], List[Dict]]:
    """Return (gdrive_folder_url, list_of_answer_key_entries)."""
    resp = requests.get(page_url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    gdrive_url: Optional[str] = None
    answer_keys: List[Dict] = []
    seen_urls = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        abs_url = urljoin(page_url, href)

        # Bulk download Google Drive folder link
        if "drive.google.com/drive/folders/" in abs_url and gdrive_url is None:
            gdrive_url = abs_url
            continue

        # Only separate answer keys (2021-2026); skip individual 2021-2026 QPs
        if "static/doc/download/" not in href or not href.lower().endswith(".pdf"):
            continue
        if not any(tok in href.lower() for tok in ("key", "answer")):
            continue
        if abs_url in seen_urls:
            continue
        seen_urls.add(abs_url)

        m = re.search(r"(202[1-9])", href)
        year = m.group(1) if m else "unknown"
        label = a.get_text(" ", strip=True)
        orig_name = Path(href).name
        code = sanitize_code(label) if label else sanitize_code(Path(orig_name).stem)

        target_name = f"{code}_{year}_key.pdf"
        answer_keys.append(
            {
                "year": year,
                "label": label or code,
                "paper_code": code,
                "original_filename": orig_name,
                "url": abs_url,
                "dest": str((KEYS_DIR / year / target_name).relative_to(BASE_DIR)),
            }
        )

    # Sort nicely by year desc, then paper_code
    answer_keys.sort(key=lambda x: (-int(x["year"]) if x["year"].isdigit() else 0, x["paper_code"]))
    return gdrive_url, answer_keys


def scrape_gdrive_folder(folder_url: str) -> List[Dict]:
    """Extract (zip_name, file_id) entries from a public Google Drive folder page."""
    resp = requests.get(folder_url, headers=HEADERS, timeout=45)
    resp.raise_for_status()
    text = resp.text.replace(r"\x22", '"').replace(r"\x5b", "[").replace(r"\x5d", "]")

    matches = re.findall(r'\["([a-zA-Z0-9_-]{25,45})",\["[^"]+"\],"([A-Za-z0-9_-]+\.zip)"', text)
    seen: Dict[str, str] = {}
    for fid, name in matches:
        seen[name] = fid

    items = []
    for name in sorted(seen):
        fid = seen[name]
        paper = Path(name).stem
        items.append(
            {
                "paper": paper,
                "filename": name,
                "file_id": fid,
                "url": f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t",
                "dest": str((ZIPS_DIR / name).relative_to(BASE_DIR)),
            }
        )
    return items


def download_stream(
    url: str,
    dest: Path,
    validator,
    retries: int = 4,
    timeout: int = 120,
    is_gdrive: bool = False,
) -> Tuple[bool, str]:
    """Download URL to dest atomically using a .part file with retries."""
    if dest.exists() and validator(dest):
        return True, "skipped (already exists)"

    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    last_err = ""

    for attempt in range(1, retries + 1):
        session = requests.Session()
        session.headers.update(HEADERS)
        try:
            with session.get(url, stream=True, timeout=timeout, allow_redirects=True) as r:
                r.raise_for_status()

                # Handle Google Drive HTML virus-scan confirmation page if ever returned
                ctype = r.headers.get("Content-Type", "").lower()
                if is_gdrive and "text/html" in ctype:
                    html = r.text
                    soup = BeautifulSoup(html, "html.parser")
                    form = soup.find("form", id="download-form")
                    if form and form.get("action"):
                        action = form["action"]
                        params = {
                            inp["name"]: inp.get("value", "")
                            for inp in form.find_all("input", attrs={"name": True})
                        }
                        r.close()
                        with session.get(action, params=params, stream=True, timeout=timeout) as r2:
                            r2.raise_for_status()
                            with part.open("wb") as f:
                                for chunk in r2.iter_content(chunk_size=1024 * 64):
                                    if chunk:
                                        f.write(chunk)
                    else:
                        raise RuntimeError(f"Unexpected HTML response from Drive (size={len(html)})")
                else:
                    with part.open("wb") as f:
                        for chunk in r.iter_content(chunk_size=1024 * 64):
                            if chunk:
                                f.write(chunk)

            if not validator(part):
                raise RuntimeError("Downloaded file failed integrity/magic-byte check")

            os.replace(part, dest)
            return True, "downloaded"
        except Exception as exc:  # noqa: BLE001
            last_err = f"attempt {attempt}/{retries}: {exc}"
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass
            if attempt < retries:
                time.sleep(min(2 ** attempt, 10))
        finally:
            session.close()

    return False, f"FAILED ({last_err})"


def safe_extract_zip(zip_path: Path, output_root: Path) -> List[str]:
    """
    Safely extract zip_path into output_root/<PAPER>/.
    Strips redundant leading '<PAPER>/' directory inside the ZIP if present.
    Ignores __MACOSX metadata and directory entries.
    """
    paper = zip_path.stem
    paper_dir = output_root / paper
    paper_dir.mkdir(parents=True, exist_ok=True)
    paper_dir_resolved = paper_dir.resolve()
    extracted: List[str] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename.replace("\\", "/")
            if raw_name.startswith("__MACOSX/") or "/__MACOSX/" in raw_name:
                continue
            if Path(raw_name).name.startswith("._"):
                continue

            parts = [p for p in Path(raw_name).parts if p not in ("", ".")]
            if not parts:
                continue
            if any(p == ".." for p in parts):
                raise ValueError(f"Unsafe path in zip {zip_path.name}: {raw_name}")

            # Strip redundant single leading folder matching paper name (e.g. DA/DA2024.pdf -> DA2024.pdf)
            if len(parts) > 1 and parts[0].upper() == paper.upper():
                rel_parts = parts[1:]
            else:
                rel_parts = parts

            target = (paper_dir / Path(*rel_parts)).resolve()
            if not str(target).startswith(str(paper_dir_resolved)):
                raise ValueError(f"Zip-slip blocked for {zip_path.name}: {raw_name}")

            target.parent.mkdir(parents=True, exist_ok=True)
            # Only overwrite if missing or size differs
            if not target.exists() or target.stat().st_size != info.file_size:
                with zf.open(info, "r") as src, target.open("wb") as dst:
                    while chunk := src.read(1024 * 64):
                        dst.write(chunk)
            extracted.append(str(target.relative_to(BASE_DIR)))

    return sorted(extracted)


def run_downloads(items: List[Dict], validator, workers: int, is_gdrive: bool, label: str) -> List[Dict]:
    total = len(items)
    if total == 0:
        print(f"[{label}] Nothing to download.")
        return items

    print(f"[{label}] Starting {total} file(s) with {workers} worker(s)...")
    done = 0
    ok_count = 0
    fail_count = 0

    def _task(entry: Dict):
        dest = BASE_DIR / entry["dest"]
        ok, status = download_stream(
            entry["url"], dest, validator, is_gdrive=is_gdrive
        )
        size = dest.stat().st_size if ok and dest.exists() else 0
        digest = sha256_file(dest) if ok and dest.exists() else None
        entry["status"] = status
        entry["ok"] = ok
        entry["size_bytes"] = size
        entry["sha256"] = digest
        return entry

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_task, it): it for it in items}
        for fut in as_completed(futures):
            entry = fut.result()
            done += 1
            if entry["ok"]:
                ok_count += 1
                if done % 10 == 0 or done == total or "downloaded" in entry["status"]:
                    mb = entry["size_bytes"] / (1024 * 1024)
                    print(f"  [{done:>3}/{total}] {entry['dest']} ({mb:.2f} MB) - {entry['status']}", flush=True)
            else:
                fail_count += 1
                print(f"  [{done:>3}/{total}] {entry['dest']} - {entry['status']}", flush=True)

    print(f"[{label}] Done: {ok_count} OK, {fail_count} failed.")
    return items


def main() -> int:
    parser = argparse.ArgumentParser(description="Download & organize GATE PYPs (Phase 0).")
    parser.add_argument("--dry-run", action="store_true", help="List files to download without downloading.")
    parser.add_argument("--only-keys", action="store_true", help="Only download 2021-2026 answer keys.")
    parser.add_argument("--only-zips", action="store_true", help="Only download bulk ZIPs and extract them.")
    parser.add_argument("--only-extract", action="store_true", help="Only extract already-downloaded ZIPs.")
    parser.add_argument("--no-extract", action="store_true", help="Download ZIPs without extracting.")
    parser.add_argument("--papers", nargs="+", help="Restrict bulk ZIPs/extraction to specific paper codes (e.g. CS DA).")
    parser.add_argument("--workers-drive", type=int, default=4, help="Parallel workers for Google Drive ZIPs.")
    parser.add_argument("--workers-keys", type=int, default=8, help="Parallel workers for IITM answer key PDFs.")
    args = parser.parse_args()

    paper_filter = {p.upper() for p in args.papers} if args.papers else None
    do_keys = not args.only_zips and not args.only_extract
    do_zips = not args.only_keys and not args.only_extract
    do_extract = (not args.only_keys and not args.no_extract) or args.only_extract

    manifest: Dict = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_page": SOURCE_PAGE,
        "gdrive_folder": None,
        "bulk_zips": [],
        "answer_keys": [],
        "extracted_files_count": 0,
        "extracted_by_paper": {},
    }

    gdrive_url: Optional[str] = None
    answer_keys: List[Dict] = []
    bulk_zips: List[Dict] = []

    if do_keys or do_zips:
        print(f"Scraping {SOURCE_PAGE} ...")
        gdrive_url, answer_keys = scrape_download_page(SOURCE_PAGE)
        manifest["gdrive_folder"] = gdrive_url
        print(f"  Found Google Drive bulk folder: {gdrive_url}")
        print(f"  Found {len(answer_keys)} separate answer key PDFs (2021-2026).")

    if do_zips:
        if not gdrive_url:
            print("ERROR: Could not locate Google Drive bulk download folder link!", file=sys.stderr)
            return 1
        print(f"Listing Google Drive bulk folder ...")
        bulk_zips = scrape_gdrive_folder(gdrive_url)
        if paper_filter:
            bulk_zips = [z for z in bulk_zips if z["paper"].upper() in paper_filter]
        print(f"  Found {len(bulk_zips)} ZIP archive(s) to fetch.")

    if args.dry_run:
        if do_zips:
            print("\n[DRY RUN] Bulk ZIPs:")
            for z in bulk_zips:
                print(f"  {z['filename']:12s} -> {z['dest']} ({z['file_id']})")
        if do_keys:
            print(f"\n[DRY RUN] Answer Keys ({len(answer_keys)}):")
            by_yr: Dict[str, int] = {}
            for k in answer_keys:
                by_yr[k["year"]] = by_yr.get(k["year"], 0) + 1
            for yr in sorted(by_yr, reverse=True):
                print(f"  {yr}: {by_yr[yr]} PDFs")
        return 0

    exit_code = 0

    if do_keys:
        answer_keys = run_downloads(answer_keys, is_valid_pdf, args.workers_keys, False, "KEYS 2021-2026")
        manifest["answer_keys"] = answer_keys
        if any(not k.get("ok") for k in answer_keys):
            exit_code = 1

    if do_zips:
        bulk_zips = run_downloads(bulk_zips, is_valid_zip, args.workers_drive, True, "BULK ZIPS")
        manifest["bulk_zips"] = bulk_zips
        if any(not z.get("ok") for z in bulk_zips):
            exit_code = 1

    if do_extract:
        zip_files = sorted(ZIPS_DIR.glob("*.zip")) if ZIPS_DIR.exists() else []
        if paper_filter:
            zip_files = [zp for zp in zip_files if zp.stem.upper() in paper_filter]
        print(f"[EXTRACT] Extracting {len(zip_files)} ZIP archive(s) into {QPS_DIR} ...")
        total_extracted = 0
        for zp in zip_files:
            if not is_valid_zip(zp):
                print(f"  SKIP invalid zip: {zp.name}")
                exit_code = 1
                continue
            files = safe_extract_zip(zp, QPS_DIR)
            manifest["extracted_by_paper"][zp.stem] = len(files)
            total_extracted += len(files)
            print(f"  Extracted {zp.name:12s} -> {len(files):>3} file(s)", flush=True)
        manifest["extracted_files_count"] = total_extracted
        print(f"[EXTRACT] Done: {total_extracted} total files in {QPS_DIR}.")

    # Preserve previous manifest sections when running partial flags
    if MANIFEST_PATH.exists():
        try:
            old = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            if not do_keys and old.get("answer_keys"):
                manifest["answer_keys"] = old["answer_keys"]
            if not do_zips and old.get("bulk_zips"):
                manifest["bulk_zips"] = old["bulk_zips"]
            if not manifest.get("gdrive_folder") and old.get("gdrive_folder"):
                manifest["gdrive_folder"] = old["gdrive_folder"]
            if not do_extract and old.get("extracted_by_paper"):
                manifest["extracted_by_paper"] = old["extracted_by_paper"]
                manifest["extracted_files_count"] = old.get("extracted_files_count", 0)
        except Exception:  # noqa: BLE001
            pass

    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Manifest saved to {MANIFEST_PATH}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
