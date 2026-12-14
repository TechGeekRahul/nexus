"""Accounts the API can load. Permissions come from the row, not the cookie."""

import uuid
from dataclasses import dataclass
from typing import Protocol

from nexus_core.auth.passwords import dummy_hash, verify_password


@dataclass(frozen=True, slots=True)
class Account:
    person_id: uuid.UUID
    org_id: uuid.UUID
    email: str
    display_name: str
    principals: tuple[str, ...]


class AccountDirectory(Protocol):
    async def authenticate(self, email: str, password: str) -> Account | None: ...

    async def get(self, person_id: uuid.UUID) -> Account | None: ...


class MemoryDirectory:
    """Accounts kept in the test process. Nothing is written to Postgres."""

    def __init__(self, accounts: tuple[tuple[Account, str], ...]) -> None:
        self._by_email = {
            account.email: (account, password_hash) for account, password_hash in accounts
        }
        self._by_id = {account.person_id: account for account, _password_hash in accounts}

    async def authenticate(self, email: str, password: str) -> Account | None:
        found = self._by_email.get(_email(email))
        if found is None:
            verify_password(password, dummy_hash())
            return None
        account, password_hash = found
        if not verify_password(password, password_hash):
            return None
        return account

    async def get(self, person_id: uuid.UUID) -> Account | None:
        return self._by_id.get(person_id)


def parse_principals(value: str) -> tuple[str, ...]:
    """Split a comma-separated ACL list. Blank and control-bearing entries are dropped."""
    found: list[str] = []
    for item in value.split(","):
        cleaned = item.strip()
        if not cleaned or len(cleaned) > 200 or any(ord(char) < 32 for char in cleaned):
            continue
        if cleaned not in found:
            found.append(cleaned)
    return tuple(found)


def _email(value: str) -> str:
    return value.strip().lower()
