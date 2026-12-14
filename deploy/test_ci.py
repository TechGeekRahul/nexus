"""CI runs the same lint, type, and test commands as the Makefile."""

from pathlib import Path
from typing import Any

import yaml

CI = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"


def _runs(job: dict[str, Any]) -> str:
    commands: list[str] = []
    for step in job["steps"]:
        if isinstance(step, dict) and "run" in step:
            commands.append(str(step["run"]))
    return "\n".join(commands)


def test_ci_checks_python_and_web_on_pull_requests() -> None:
    text = CI.read_text(encoding="utf-8")
    assert "pull_request:" in text
    assert "branches: [main]" in text
    assert "docker compose" not in text
    assert 'version: "0.11.16"' in text
    assert 'python-version: "3.12"' in text
    assert 'node-version: "22"' in text

    loaded = yaml.safe_load(text)
    jobs = loaded["jobs"]
    python_commands = _runs(jobs["python"])
    assert "uv sync --frozen --group dev" in python_commands
    assert "uv run ruff check ." in python_commands
    assert "uv run ruff format --check ." in python_commands
    assert "uv run mypy" in python_commands
    assert "uv run pytest" in python_commands
    assert "uv run python -m evals.run_evals" in python_commands

    web_commands = _runs(jobs["web"])
    assert "npm ci" in web_commands
    assert "npm run lint" in web_commands
    assert "npm run typecheck" in web_commands
    assert "npm test" in web_commands
