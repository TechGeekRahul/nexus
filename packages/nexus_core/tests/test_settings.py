"""Settings load from the environment and stay covered by .env.example."""

from pathlib import Path

import pytest

from nexus_core.config import Settings

ROOT = Path(__file__).resolve().parents[3]


def test_settings_read_prefixed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_ENV", "test")
    monkeypatch.setenv("NEXUS_DEMO_REPO", "pallets/flask")
    monkeypatch.setenv("NEXUS_OTEL_ENABLED", "true")
    settings = Settings(_env_file=None)
    assert settings.env == "test"
    assert settings.demo_repo == "pallets/flask"
    assert settings.otel_enabled is True
    assert "nexus_dev_password" not in repr(settings.neo4j_password)


def test_env_example_covers_every_setting() -> None:
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    declared: set[str] = set()
    for line in example.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        declared.add(stripped.split("=", 1)[0])
    expected = {f"NEXUS_{name.upper()}" for name in Settings.model_fields}
    assert expected <= declared


def test_model_aliases_have_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.llm_fast_model
    assert settings.llm_smart_model
    assert settings.llm_embed_model
    assert settings.llm_rerank_model
