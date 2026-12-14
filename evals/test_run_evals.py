"""The labelled-question scorecard fails when citation quality drops."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from evals.run_evals import DATA, THRESHOLDS, write_report
from evals.scorecard import grade, load_questions, load_thresholds, passes, score_answers
from nexus_core.agents.schema import INSUFFICIENT, AskResult


async def test_labelled_questions_meet_the_thresholds() -> None:
    cases = load_questions(DATA)
    thresholds = load_thresholds(THRESHOLDS)
    card = await grade(cases)
    assert card.questions == 4
    assert card.citation_accuracy == 1.0
    assert card.abstention_accuracy == 1.0
    assert passes(card, thresholds)


def test_a_dropped_citation_fails_the_gate() -> None:
    cases = load_questions(DATA)
    thresholds = load_thresholds(THRESHOLDS)
    missed = AskResult(answer=INSUFFICIENT, citations=())
    card = score_answers(cases, tuple(missed for _case in cases))
    assert card.citation_accuracy == 0.0
    assert card.abstention_accuracy == 1.0
    assert not passes(card, thresholds)


async def test_the_report_records_a_passing_score(tmp_path: Path) -> None:
    now = datetime(2026, 12, 14, 9, 15, tzinfo=UTC)
    cases = load_questions(DATA)
    thresholds = load_thresholds(THRESHOLDS)
    card = await grade(cases)
    path = write_report(tmp_path, now, card, thresholds)
    text = path.read_text(encoding="utf-8")
    assert path.name == "20261214T091500Z.md"
    assert "citation_accuracy" in text
    assert "abstention_accuracy" in text
    assert text.endswith("pass\n")


def test_a_bad_label_does_not_echo_its_text(tmp_path: Path) -> None:
    path = tmp_path / "qa.jsonl"
    path.write_text(
        '{"id":"bad","question":"UNIQUEBODY","quote":"only a quote"}\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="labelled question is invalid") as caught:
        load_questions(path)
    assert "UNIQUEBODY" not in str(caught.value)
