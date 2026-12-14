"""Load login accounts from Postgres, and create the deployment administrator once."""

import uuid

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.sql import Select

from nexus_core.auth.accounts import Account, parse_principals
from nexus_core.auth.passwords import dummy_hash, hash_password, verify_password
from nexus_core.config import Settings
from nexus_core.db.models import LoginAccount, Org, Person
from nexus_core.db.session import create_session_factory


class PostgresDirectory:
    """Reads `login_accounts`. The password hash is not part of the account."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._factory = create_session_factory(engine)

    async def authenticate(self, email: str, password: str) -> Account | None:
        async with self._factory() as session:
            pair = (
                await session.execute(
                    _account_statement().where(LoginAccount.email == _email(email))
                )
            ).first()
        if pair is None:
            verify_password(password, dummy_hash())
            return None
        login, person = pair[0], pair[1]
        if not verify_password(password, login.password_hash):
            return None
        return _account(login, person)

    async def get(self, person_id: uuid.UUID) -> Account | None:
        async with self._factory() as session:
            pair = (
                await session.execute(
                    _account_statement().where(LoginAccount.person_id == person_id)
                )
            ).first()
        if pair is None:
            return None
        return _account(pair[0], pair[1])


async def ensure_admin(engine: AsyncEngine, settings: Settings) -> None:
    """Insert the administrator when the email is new. An existing email is left as it is."""
    email = settings.admin_email.strip().lower()
    password = settings.admin_password.get_secret_value()
    principals = parse_principals(settings.admin_principals)
    if not email or not password or not principals or not _usable_email(email):
        return
    password_hash = hash_password(password)
    del password
    factory = create_session_factory(engine)
    async with factory() as session:
        existing = (
            await session.scalars(select(LoginAccount.person_id).where(LoginAccount.email == email))
        ).first()
        if existing is not None:
            return
        org = (await session.scalars(select(Org).limit(1))).first()
        org_id = uuid.uuid4() if org is None else org.id
        if org is None:
            await session.execute(insert(Org).values(id=org_id, name="NEXUS"))
        person_id = uuid.uuid4()
        await session.execute(
            insert(Person).values(
                id=person_id,
                org_id=org_id,
                display_name=email,
                primary_email=email,
            )
        )
        await session.execute(
            insert(LoginAccount).values(
                person_id=person_id,
                org_id=org_id,
                email=email,
                password_hash=password_hash,
                principals=list(principals),
            )
        )
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()


def _account_statement() -> Select[LoginAccount, Person]:
    return select(LoginAccount, Person).join(Person, Person.id == LoginAccount.person_id)


def _account(login: LoginAccount, person: Person) -> Account:
    principals = tuple(item.strip() for item in login.principals if item.strip())
    return Account(
        person_id=login.person_id,
        org_id=login.org_id,
        email=login.email,
        display_name=person.display_name,
        principals=principals,
    )


def _email(value: str) -> str:
    return value.strip().lower()


def _usable_email(email: str) -> bool:
    return "@" in email and len(email) <= 200 and all(ord(char) >= 32 for char in email)
