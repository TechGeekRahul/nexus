"""The eval command records that quality gates are not wired up yet."""

from datetime import UTC, datetime
from pathlib import Path

from evals.run_evals import write_report


def test_write_report_creates_markdown(tmp_path: Path) -> None:
    now = datetime(2026, 12, 12, 9, 15, tzinfo=UTC)
    path = write_report(tmp_path, now)
    assert path.name == "20261212T091500Z.md"
    text = path.read_text(encoding="utf-8")
    assert "No labelled datasets" in text
    assert "does not enforce thresholds" in text
