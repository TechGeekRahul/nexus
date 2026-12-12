"""Database helpers and Alembic migrations."""


def escape_alembic_url(url: str) -> str:
    """Escape ``%`` so Alembic's ConfigParser does not interpolate the URL."""
    return url.replace("%", "%%")
