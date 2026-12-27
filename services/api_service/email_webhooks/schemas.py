"""
Pydantic model for the e-mail webhook body (docs/CONTRACTS.md, "Context agent", Routes).

Validation happens at the boundary, so the rest of the code can trust the shape. E-mail
text is written by strangers: it is cleaned and cut here, not rejected, because the
customer cannot fix a subject that is "too long" and would never get an answer.
"""

from email.utils import parseaddr
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

MAX_STORED_SUBJECT_CHARACTERS = 500
# About five pages. The agent only needs the message, not a long quoted thread below it.
MAX_STORED_BODY_CHARACTERS = 10_000
# Above this the whole webhook is refused: no real e-mail text is this long.
MAX_ACCEPTED_BODY_CHARACTERS = 1_000_000


def normalise_address(value: str) -> str:
    """'Alice <Alice@Example.com>' -> 'alice@example.com' (how we store and compare addresses)."""
    address = parseaddr(value)[1].strip().lower()
    local_part, separator, domain = address.rpartition("@")
    if not separator or not local_part or not domain:
        raise ValueError("not an e-mail address")
    return address


def remove_nul_characters(value: str) -> str:
    """Postgres cannot store NUL; without this, one such e-mail would fail and be retried for ever."""
    return value.replace("\x00", "")


def clean_subject(value: str) -> str:
    return remove_nul_characters(value).strip()[:MAX_STORED_SUBJECT_CHARACTERS]


def clean_body(value: str) -> str:
    return remove_nul_characters(value).strip()[:MAX_STORED_BODY_CHARACTERS]


EmailAddress = Annotated[
    str,
    Field(min_length=3, max_length=1000),
    AfterValidator(remove_nul_characters),
    AfterValidator(normalise_address),
]


class EmailWebhook(BaseModel):
    """One received e-mail. Unknown extra fields are ignored."""

    model_config = ConfigDict(populate_by_name=True)

    event_id: Annotated[str, Field(min_length=1, max_length=200), AfterValidator(remove_nul_characters)]
    to_address: EmailAddress = Field(alias="to")
    from_address: EmailAddress = Field(alias="from")  # can be forged: never proof of who wrote it
    subject: Annotated[str, AfterValidator(clean_subject)] = ""
    text: Annotated[str, Field(max_length=MAX_ACCEPTED_BODY_CHARACTERS), AfterValidator(clean_body)] = ""
    received_at: AwareDatetime  # a time zone is required, otherwise "newest first" would be a guess
