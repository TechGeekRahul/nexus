"""Signed-in pages. Fakes stand in for Postgres and the model."""

import uuid

from fastapi.testclient import TestClient

from nexus_api.main import create_app
from nexus_core.actions.read import PendingAction
from nexus_core.agents import AskResult
from nexus_core.auth import Account, MemoryDirectory, hash_password
from nexus_core.retrieval.decisions import DecisionHit

_PASSWORD = "correct horse"
_QUESTION = "UNIQUE-QUESTION"
_POISON = "pwned-body"


def test_login_sets_an_httponly_cookie_and_me_reads_the_account() -> None:
    account = _account()
    with _client(account) as client:
        response = client.post(
            "/auth/login",
            json={"email": "Ada@Example.com", "password": _PASSWORD},
        )
        assert response.status_code == 200
        assert response.json()["email"] == "ada@example.com"
        assert response.json()["principals"] == ["github:repo:acme/billing"]
        assert _PASSWORD not in response.text
        assert "scrypt" not in response.text
        header = response.headers["set-cookie"].lower()
        assert "httponly" in header
        assert "samesite=lax" in header
        me = client.get("/auth/me")
        assert me.status_code == 200
        assert me.json()["display_name"] == "Ada"
        logged_out = client.post("/auth/logout")
        assert logged_out.status_code == 204
        assert client.get("/auth/me").status_code == 401


def test_wrong_password_and_foreign_origin_do_not_echo_the_secret() -> None:
    account = _account()
    with _client(account) as client:
        wrong = client.post(
            "/auth/login",
            json={"email": "ada@example.com", "password": "wrong password"},
        )
        assert wrong.status_code == 401
        assert "wrong password" not in wrong.text
    guard = _Guard()
    app = create_app()
    app.state.accounts = guard
    with TestClient(app) as client:
        foreign = client.post(
            "/auth/login",
            headers={"origin": "https://evil.example"},
            json={"email": "ada@example.com", "password": "secret-password"},
        )
        assert foreign.status_code == 403
        assert "secret-password" not in foreign.text
        assert guard.called is False


def test_anonymous_ask_does_not_echo_the_question() -> None:
    with _client(_account()) as client:
        response = client.post("/ask", json={"question": _QUESTION})
        assert response.status_code == 401
        assert _QUESTION not in response.text
        assert client.get("/decisions").status_code == 401
        assert client.get("/actions").status_code == 401


def test_ask_uses_the_account_principals() -> None:
    account = _account()
    recorder = _Answerer()
    with _client(account, answerer=recorder) as client:
        _sign_in(client)
        extra = client.post("/ask", json={"question": "Why?", "principals": ["org:*"]})
        assert extra.status_code == 422
        assert recorder.principals == ()
        assert "org:*" not in extra.text
        answered = client.post("/ask", json={"question": "Why retry?"})
        assert answered.status_code == 200
        assert answered.json()["answer"] == "because the review said so"
        assert recorder.principals == account.principals
        assert recorder.question == "Why retry?"


def test_approval_cannot_replace_the_stored_text() -> None:
    account = _account()
    decider = _Decider()
    with _client(account, decider=decider) as client:
        _sign_in(client)
        action_id = uuid.uuid4()
        poisoned = client.post(
            f"/actions/{action_id}/decision",
            json={"approved": True, "body": _POISON},
        )
        assert poisoned.status_code == 422
        assert decider.approved == []
        assert _POISON not in poisoned.text
        rejected = client.post(
            f"/actions/{action_id}/decision",
            json={"approved": False},
        )
        assert rejected.status_code == 200
        assert rejected.json()["summary"] == "stored comment"
        assert rejected.json()["status"] == "rejected"
        assert decider.approved == [False]


def test_decisions_come_from_the_account() -> None:
    account = _account()
    with _client(account, decisions=_Lister()) as client:
        _sign_in(client)
        response = client.get("/decisions")
        assert response.status_code == 200
        body = response.json()
        assert body[0]["statement"] == "Retry billing three times."
        assert body[0]["quote"] == "We will retry billing three times."


def _client(account: Account, **state: object) -> TestClient:
    app = create_app()
    app.state.accounts = MemoryDirectory(((account, hash_password(_PASSWORD)),))
    for name, value in state.items():
        setattr(app.state, name, value)
    return TestClient(app)


def _sign_in(client: TestClient) -> None:
    response = client.post(
        "/auth/login",
        json={"email": account_email(), "password": _PASSWORD},
    )
    assert response.status_code == 200


def account_email() -> str:
    return "ada@example.com"


def _account() -> Account:
    return Account(
        person_id=uuid.uuid4(),
        org_id=uuid.uuid4(),
        email=account_email(),
        display_name="Ada",
        principals=("github:repo:acme/billing",),
    )


class _Guard:
    def __init__(self) -> None:
        self.called = False

    async def authenticate(self, email: str, password: str) -> Account | None:
        self.called = True
        raise AssertionError(password)

    async def get(self, person_id: uuid.UUID) -> Account | None:
        self.called = True
        raise AssertionError(person_id)


class _Answerer:
    def __init__(self) -> None:
        self.principals: tuple[str, ...] = ()
        self.question = ""

    async def answer(self, question: str, account: Account) -> AskResult:
        self.question = question
        self.principals = account.principals
        return AskResult(answer="because the review said so", citations=())


class _Decider:
    def __init__(self) -> None:
        self.approved: list[bool] = []

    async def pending(self, account: Account) -> list[PendingAction]:
        return []

    async def decide(
        self,
        account: Account,
        action_id: uuid.UUID,
        approved: bool,
    ) -> PendingAction:
        self.approved.append(approved)
        return PendingAction(
            action_id=action_id,
            action_type="github_pr_comment",
            target="github:pr:acme/billing#4",
            status="rejected",
            summary="stored comment",
        )


class _Lister:
    async def visible(self, account: Account) -> list[DecisionHit]:
        assert account.principals == ("github:repo:acme/billing",)
        return [
            DecisionHit(
                decision_id=uuid.uuid4(),
                statement="Retry billing three times.",
                status="accepted",
                quote="We will retry billing three times.",
                url="https://example.com/review",
                title="Retry policy",
            )
        ]
