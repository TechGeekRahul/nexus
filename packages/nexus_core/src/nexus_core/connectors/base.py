"""The interface every source connector implements."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from pydantic import BaseModel, ConfigDict, field_validator

from nexus_core.connectors.documents import SourceDocument, SyncedDocument


class InvalidWebhookSignature(Exception):
    """The delivery has no signature, or the signature does not match."""


class WebhookDelivery(BaseModel):
    """The raw webhook body and headers, before any parsing."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    body: bytes
    headers: dict[str, str]

    @field_validator("headers")
    @classmethod
    def _lowercase_header_names(cls, value: dict[str, str]) -> dict[str, str]:
        return {name.lower(): header for name, header in value.items()}


class BaseConnector(ABC):
    """Backfill, incremental sync, and verified webhooks, all as source documents."""

    @abstractmethod
    def backfill(self) -> AsyncIterator[SyncedDocument]:
        """Yield every document, with the cursor to store after each one is saved."""

    @abstractmethod
    def incremental(self, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        """Yield documents after ``cursor``. ``None`` means nothing has been stored yet."""

    @abstractmethod
    def handle_webhook(self, delivery: WebhookDelivery) -> tuple[SourceDocument, ...]:
        """Verify the signature, then return the documents this delivery changes.

        Raise ``InvalidWebhookSignature`` before reading the body as content when
        the signature is missing or wrong.
        """
