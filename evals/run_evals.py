"""Grade labelled questions and fail when a score drops under its threshold."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

from evals.scorecard import Scorecard, grade, load_questions, load_thresholds, passes, render_report

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "datasets" / "qa.jsonl"
THRESHOLDS = ROOT / "thresholds.yaml"
REPORTS = ROOT / "reports"


def write_report(
    directory: Path,
    now: datetime,
    card: Scorecard,
    thresholds: dict[str, float],
) -> Path:
    """Write one markdown scorecard and return its path."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{now.strftime('%Y%m%dT%H%M%SZ')}.md"
    path.write_text(render_report(now, card, thresholds), encoding="utf-8")
    return path


def main() -> int:
    cases = load_questions(DATA)
    thresholds = load_thresholds(THRESHOLDS)
    card = asyncio.run(grade(cases))
    write_report(REPORTS, datetime.now(UTC), card, thresholds)
    if not passes(card, thresholds):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
