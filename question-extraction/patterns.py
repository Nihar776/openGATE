"""
GATE Examination Pattern Registry (2007-2026) & GA Section Position Rules.

Reference papers:
  - Pattern 1 (2007-2008): GATE 2007 — 85 Qs, 150 marks, 3 hrs, no GA
  - Pattern 2 (2009):      GATE 2009 — 60 Qs, 100 marks, 3 hrs, no GA
  - Pattern 3 (2010-2020): GATE 2010 — 65 Qs, 100 marks, 3 hrs, GA 10 Qs / 15 marks, MCQ & NAT
  - Pattern 4 (2021-2026): GATE 2021 — 65 Qs, 100 marks, 3 hrs, GA 10 Qs / 15 marks, MCQ, MSQ & NAT

GA Position Rule (2010 onwards):
  - 2010-2013: END of the paper (generally Q.56-Q.65)
  - 2014-2026: BEGINNING of the paper (generally Q.1-Q.10)
Always verify section headings and paper structure before relying on position.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class GatePattern:
    pattern_id: int
    name: str
    year_start: int
    year_end: int
    reference_paper: str
    expected_questions: int
    expected_marks: int
    duration_hours: int
    has_ga: bool
    ga_questions: int
    ga_marks: int
    allowed_types: Tuple[str, ...]


PATTERNS: Tuple[GatePattern, ...] = (
    GatePattern(
        pattern_id=1,
        name="Pattern 1 (2007-2008)",
        year_start=2007,
        year_end=2008,
        reference_paper="CS/2007_CS.pdf",
        expected_questions=85,
        expected_marks=150,
        duration_hours=3,
        has_ga=False,
        ga_questions=0,
        ga_marks=0,
        allowed_types=("MCQ",),
    ),
    GatePattern(
        pattern_id=2,
        name="Pattern 2 (2009)",
        year_start=2009,
        year_end=2009,
        reference_paper="CS/2009_CS.pdf",
        expected_questions=60,
        expected_marks=100,
        duration_hours=3,
        has_ga=False,
        ga_questions=0,
        ga_marks=0,
        allowed_types=("MCQ",),
    ),
    GatePattern(
        pattern_id=3,
        name="Pattern 3 (2010-2020)",
        year_start=2010,
        year_end=2020,
        reference_paper="CS/2010_CS.pdf",
        expected_questions=65,
        expected_marks=100,
        duration_hours=3,
        has_ga=True,
        ga_questions=10,
        ga_marks=15,
        allowed_types=("MCQ", "NAT"),
    ),
    GatePattern(
        pattern_id=4,
        name="Pattern 4 (2021-2026)",
        year_start=2021,
        year_end=2026,
        reference_paper="CS/2021_CS.pdf",
        expected_questions=65,
        expected_marks=100,
        duration_hours=3,
        has_ga=True,
        ga_questions=10,
        ga_marks=15,
        allowed_types=("MCQ", "MSQ", "NAT"),
    ),
)


def get_pattern_for_year(year: int) -> GatePattern:
    for p in PATTERNS:
        if p.year_start <= year <= p.year_end:
            return p
    raise ValueError(f"No GATE pattern defined for year {year}")


def get_expected_ga_position(year: int) -> Optional[str]:
    """Return 'NONE', 'END' (2010-2013), or 'BEGINNING' (2014-2026)."""
    if year < 2010:
        return "NONE"
    if 2010 <= year <= 2013:
        return "END"
    return "BEGINNING"


def get_expected_ga_range(year: int) -> Optional[Tuple[int, int]]:
    """Return expected GA question number range (inclusive)."""
    if year < 2010:
        return None
    if 2010 <= year <= 2013:
        return (56, 65)
    return (1, 10)
