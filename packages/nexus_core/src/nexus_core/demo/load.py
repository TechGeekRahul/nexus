"""Load the frozen sample project and a Slack export that cites it."""

import json
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from nexus_core.connectors.documents import SourceAuthor, SourceDocument
from nexus_core.connectors.slack.mapping import document_from_slack_message
from nexus_core.db.enums import DocumentKind

CANONICAL_REPO = "nexus-demo/billing"
_MAX_FILE_BYTES = 2_000_000
_MAX_FILES = 500
_MAX_TOTAL_BYTES = 20_000_000
_ROOT_FILES = frozenset({"channels.json", "users.json"})


@dataclass(frozen=True)
class DemoCorpus:
    """GitHub-shaped sample documents and the Slack thread that cites them."""

    repo: str
    github: tuple[SourceDocument, ...]
    slack: tuple[SourceDocument, ...]


def load_demo_corpus(repo: str | None = None, root: Path | None = None) -> DemoCorpus:
    """Load the checked-in corpus. The same files produce the same documents."""
    chosen = _repo(repo)
    directory = demo_root() if root is None else root
    project = _read_text(directory / "project.json")
    files = _directory_files(directory / "slack")
    return _corpus(chosen, project, files)


def _read_text(path: Path) -> str:
    if not path.is_file():
        raise ValueError("demo corpus is invalid")
    data = path.read_bytes()
    if len(data) > _MAX_FILE_BYTES:
        raise ValueError("demo corpus is invalid")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("demo corpus is invalid") from None


def documents_from_slack_export(payload: bytes) -> tuple[SourceDocument, ...]:
    """Map a Slack workspace export ZIP onto source documents."""
    files = _zip_files(payload)
    return _slack_documents(CANONICAL_REPO, files)


def demo_root() -> Path:
    """The ``deploy/demo`` directory in this checkout."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "deploy" / "demo"
        if (candidate / "project.json").is_file():
            return candidate
    raise ValueError("demo corpus is not available")


def _corpus(repo: str, project_text: str, files: dict[str, str]) -> DemoCorpus:
    rewritten = project_text.replace(CANONICAL_REPO, repo)
    slack_files = {name: text.replace(CANONICAL_REPO, repo) for name, text in files.items()}
    return DemoCorpus(
        repo=repo,
        github=_project_documents(repo, rewritten),
        slack=_slack_documents(repo, slack_files),
    )


def _repo(value: str | None) -> str:
    if value is None:
        from nexus_core.config import get_settings

        configured = get_settings().demo_repo.strip()
        value = configured or CANONICAL_REPO
    owner, separator, name = value.partition("/")
    if not separator or "/" in name or not _token(owner) or not _token(name):
        raise ValueError("demo repo is invalid")
    return value


def _project_documents(repo: str, text: str) -> tuple[SourceDocument, ...]:
    payload = _object(text)
    rows = payload.get("documents")
    if not isinstance(rows, list) or not rows:
        raise ValueError("demo corpus is invalid")
    return tuple(_project_document(repo, row) for row in rows)


def _project_document(repo: str, row: object) -> SourceDocument:
    if not isinstance(row, dict):
        raise ValueError("demo corpus is invalid")
    kind = _kind(row.get("kind"))
    number = _number(row.get("number"))
    created_at = _time(row.get("created_at"))
    updated_at = _time(row.get("updated_at"))
    author_id = row.get("author_id")
    handle = row.get("author_handle")
    if not isinstance(author_id, str) or not author_id:
        raise ValueError("demo corpus is invalid")
    author = SourceAuthor(
        source="github",
        external_id=author_id,
        handle=handle if isinstance(handle, str) and handle else None,
    )
    if kind is DocumentKind.ISSUE:
        external_id = f"issue:{number}"
        metadata: dict[str, object] = {"number": number}
        url = f"https://github.com/{repo}/issues/{number}"
        title = _required_text(row.get("title"))
    elif kind is DocumentKind.PR:
        external_id = f"pr:{number}"
        metadata = {"number": number}
        url = f"https://github.com/{repo}/pull/{number}"
        title = _required_text(row.get("title"))
    elif kind is DocumentKind.PR_REVIEW:
        review_id = _number(row.get("review_id"))
        external_id = f"pr_review:{review_id}"
        metadata = {"pull_number": number}
        url = f"https://github.com/{repo}/pull/{number}"
        title = None
    else:
        raise ValueError("demo corpus is invalid")
    body = row.get("body")
    if not isinstance(body, str) or not body:
        raise ValueError("demo corpus is invalid")
    return SourceDocument(
        external_id=external_id,
        kind=kind,
        title=title,
        body=body,
        url=url,
        author=author,
        created_at=created_at,
        updated_at=updated_at,
        acl_principals=(f"github:repo:{repo}",),
        metadata=metadata,
    )


def _slack_documents(repo: str, files: dict[str, str]) -> tuple[SourceDocument, ...]:
    del repo
    channels = _channel_map(files)
    found: list[SourceDocument] = []
    for name in sorted(files):
        folder, separator, filename = name.partition("/")
        if not separator or not filename.endswith(".json"):
            continue
        channel = channels.get(folder)
        if channel is None:
            continue
        rows = _array(files[name])
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("slack export is invalid")
            document = document_from_slack_message(row, channel=channel)
            if document is not None:
                found.append(document)
    if not found:
        raise ValueError("slack export is invalid")
    return tuple(found)


def _directory_files(root: Path) -> dict[str, str]:
    if not root.is_dir():
        raise ValueError("slack export is invalid")
    files: dict[str, str] = {}
    total = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if _unsafe_name(relative):
            raise ValueError("slack export is invalid")
        if not _safe_name(relative):
            continue
        data = path.read_bytes()
        total += len(data)
        if len(data) > _MAX_FILE_BYTES or total > _MAX_TOTAL_BYTES or len(files) >= _MAX_FILES:
            raise ValueError("slack export is invalid")
        files[relative] = _decode(data)
    return files


def _zip_files(payload: bytes) -> dict[str, str]:
    if len(payload) > _MAX_TOTAL_BYTES:
        raise ValueError("slack export is invalid")
    try:
        archive = ZipFile(BytesIO(payload))
    except Exception:
        raise ValueError("slack export is invalid") from None
    files: dict[str, str] = {}
    total = 0
    with archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if info.is_dir():
                continue
            if _unsafe_name(name):
                raise ValueError("slack export is invalid")
            if not _safe_name(name):
                continue
            if len(files) >= _MAX_FILES or info.file_size > _MAX_FILE_BYTES:
                raise ValueError("slack export is invalid")
            data = archive.read(info)
            total += len(data)
            if total > _MAX_TOTAL_BYTES:
                raise ValueError("slack export is invalid")
            files[name] = _decode(data)
    return files


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("slack export is invalid") from None


def _unsafe_name(name: str) -> bool:
    if not name or name.startswith("/"):
        return True
    return any(part in {"", ".", ".."} for part in name.split("/"))


def _safe_name(name: str) -> bool:
    parts = name.split("/")
    if len(parts) == 1:
        return name in _ROOT_FILES
    if len(parts) != 2:
        return False
    folder, filename = parts
    stem = filename.removesuffix(".json")
    return filename.endswith(".json") and _token(folder) and _token(stem)


def _object(text: str) -> dict[str, object]:
    try:
        decoded: object = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError("demo corpus is invalid") from None
    if isinstance(decoded, list):
        return {"channels": decoded}
    if not isinstance(decoded, dict):
        raise ValueError("demo corpus is invalid")
    return {str(key): value for key, value in decoded.items()}


def _array(text: str) -> list[object]:
    try:
        decoded: object = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError("slack export is invalid") from None
    if not isinstance(decoded, list):
        raise ValueError("slack export is invalid")
    return decoded


def _channel_map(files: dict[str, str]) -> dict[str, str]:
    try:
        payload = _object(files.get("channels.json", ""))
    except ValueError:
        raise ValueError("slack export is invalid") from None
    rows = payload.get("channels")
    if not isinstance(rows, list) or not rows:
        raise ValueError("slack export is invalid")
    found: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("slack export is invalid")
        name = row.get("name")
        channel_id = row.get("id")
        if not isinstance(name, str) or not isinstance(channel_id, str):
            raise ValueError("slack export is invalid")
        if not _token(name) or not channel_id.isalnum():
            raise ValueError("slack export is invalid")
        found[name] = channel_id
    return found


def _kind(value: object) -> DocumentKind:
    if value == "issue":
        return DocumentKind.ISSUE
    if value == "pr":
        return DocumentKind.PR
    if value == "pr_review":
        return DocumentKind.PR_REVIEW
    raise ValueError("demo corpus is invalid")


def _number(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("demo corpus is invalid")
    return value


def _time(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("demo corpus is invalid")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("demo corpus is invalid") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("demo corpus is invalid")
    return parsed


def _required_text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("demo corpus is invalid")
    return value


def _token(value: str) -> bool:
    if not value or not value.isascii():
        return False
    return value.replace(".", "").replace("_", "").replace("-", "").isalnum()
