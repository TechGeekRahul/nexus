"""Write a placeholder eval report.

Labelled datasets and quality gates are not wired up yet. The command exits 0
and does not read thresholds.
"""

from datetime import UTC, datetime
from pathlib import Path

REPORTS = Path(__file__).resolve().parent / "reports"


def write_report(directory: Path, now: datetime) -> Path:
    """Write one markdown report and return its path."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{now.strftime('%Y%m%dT%H%M%SZ')}.md"
    path.write_text(
        "\n".join(
            [
                "# Eval report",
                "",
                f"Generated at {now.isoformat()}",
                "",
                "No labelled datasets are wired up yet. This command does not enforce thresholds.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def main() -> None:
    write_report(REPORTS, datetime.now(UTC))


if __name__ == "__main__":
    main()
