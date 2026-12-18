"""Integration policy shared by trusted writers and the read API."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict


class IntegrationNotFoundError(LookupError):
    pass


class DuplicateIntegrationError(ValueError):
    pass


class InvalidTransitionError(ValueError):
    pass


class Status(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    ERROR = "error"
    DISCONNECTED = "disconnected"


class ProviderMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    account_type: Literal["User", "Organization"] | None = None


def provider_name(value: str) -> str:
    if value != "github":
        raise ValueError("Unsupported provider")
    return value


_TRANSITIONS = {
    Status.PENDING: {Status.ACTIVE, Status.ERROR, Status.DISCONNECTED},
    Status.ACTIVE: {Status.ERROR, Status.DISCONNECTED},
    Status.ERROR: {Status.PENDING, Status.DISCONNECTED},
    Status.DISCONNECTED: {Status.PENDING},
}


def validate_transition(
    current: str, target: Status, *, verified: bool = False
) -> None:
    if target not in _TRANSITIONS[Status(current)] or (
        target == Status.ACTIVE and not verified
    ):
        raise InvalidTransitionError("Invalid integration transition")


def metadata_for_storage(data: dict[str, object] | None) -> dict[str, str]:
    return ProviderMetadata.model_validate({} if data is None else data).model_dump(
        exclude_none=True
    )
