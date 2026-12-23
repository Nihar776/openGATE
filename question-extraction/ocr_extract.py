"""
Batched Windows OCR wrapper around `question-extraction/win_ocr.ps1`.

Uses Microsoft-signed built-in `Windows.Media.Ocr` (offline, zero extra DLLs).
Sends a list of image paths in a single PowerShell invocation (chunked to keep
memory/JSON reasonable) and returns structured text + line/word bounding boxes.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List

THIS_DIR = Path(__file__).resolve().parent
WIN_OCR_PS1 = THIS_DIR / "win_ocr.ps1"


def ocr_images_batch(
    image_paths: List[Path | str],
    chunk_size: int = 80,
) -> Dict[str, dict]:
    """
    Run Windows OCR over a list of image files.
    Returns mapping: str(original_path) -> {"width": int, "height": int, "lines": [...], "text": str}
    Lines are sorted top-to-bottom, left-to-right (bucketed by 10px y-band).
    """
    if not image_paths:
        return {}

    paths_str = [str(Path(p).resolve()) for p in image_paths]
    key_map = {str(Path(p).resolve()): str(p) for p in image_paths}
    out: Dict[str, dict] = {}

    with tempfile.TemporaryDirectory(prefix="gate_winocr_") as tmp:
        tmp_dir = Path(tmp)
        for ci in range(0, len(paths_str), chunk_size):
            chunk = paths_str[ci : ci + chunk_size]
            in_json = tmp_dir / f"in_{ci}.json"
            out_json = tmp_dir / f"out_{ci}.json"
            in_json.write_text(json.dumps(chunk), encoding="utf-8")

            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(WIN_OCR_PS1),
                    "-InputJson",
                    str(in_json),
                    "-OutputJson",
                    str(out_json),
                ],
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"win_ocr.ps1 failed (rc={proc.returncode}): {proc.stderr or proc.stdout}"
                )

            raw = out_json.read_text(encoding="utf-8-sig").strip()
            data = json.loads(raw) if raw else []
            # ConvertTo-Json emits a dict (not list) when there is only 1 item
            if isinstance(data, dict):
                data = [data]

            for item in data:
                lines = item.get("lines") or []
                lines_sorted = sorted(
                    lines, key=lambda ln: (round((ln.get("y0") or 0) / 10) * 10, ln.get("x0") or 0)
                )
                joined = "\n".join(
                    (ln.get("text") or "").strip()
                    for ln in lines_sorted
                    if (ln.get("text") or "").strip()
                )
                img_key = item.get("image") or ""
                orig = key_map.get(img_key, img_key)
                out[orig] = {
                    "width": item.get("width", 0),
                    "height": item.get("height", 0),
                    "lines": lines_sorted,
                    "text": joined,
                }
    return out
