"""
Domain models for claim pre-review.

Every row loaded from the CSV files is validated by one of these Pydantic models, so the rest of
the code can trust its types (dates are ``date``, money is ``Decimal``) instead of re-checking
strings everywhere. All data is synthetic: members and providers are opaque ids, not people.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator


class Record(BaseModel):
    """Base for loaded records: immutable, and unknown CSV columns are rejected."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Member(Record):
    """A health-plan member and their coverage period."""

    member_id: str
    plan_id: str
    coverage_start: date
    coverage_end: date | None = None  # None = coverage is still active

    def is_covered_on(self, day: date) -> bool:
        """True when ``day`` falls inside the coverage period (both ends inclusive)."""
        return self.coverage_start <= day and (
            self.coverage_end is None or day <= self.coverage_end
        )


class Provider(Record):
    """A billing provider (clinic or practice)."""

    provider_id: str
    specialty: str
    in_network: bool


class Procedure(Record):
    """Fee-schedule entry. Codes and descriptions are invented for this sample."""

    code: str
    description: str
    typical_amount: Decimal = Field(gt=0)
    requires_prior_auth: bool
    allowed_dx_prefixes: tuple[str, ...] = ()  # empty = any diagnosis is acceptable

    @field_validator("allowed_dx_prefixes", mode="before")
    @classmethod
    def _split_prefixes(cls, value: object) -> object:
        """The CSV stores the list as ``"M;S"``; convert it to ``("M", "S")``."""
        if value is None:
            return ()
        if isinstance(value, str):
            return tuple(part.strip().upper() for part in value.split(";") if part.strip())
        return value


class Claim(Record):
    """A medical claim submitted by a provider."""

    claim_id: str = Field(pattern=r"^CLM-\d{4}$")
    member_id: str
    provider_id: str | None = None
    service_date: date
    submitted_date: date
    procedure_code: str | None = None
    diagnosis_code: str | None = None  # ICD-10-CM code, e.g. "M25.561"
    billed_amount: Decimal = Field(gt=0)  # Decimal, not float: money must not round
    prior_auth_number: str | None = None
    status: Literal["pending", "adjudicated"]

    @property
    def duplicate_key(self) -> tuple[str, str | None, str | None, date]:
        """The fields that identify the same service billed twice."""
        return (self.member_id, self.provider_id, self.procedure_code, self.service_date)


class Severity(StrEnum):
    """How serious a finding is."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

    @property
    def rank(self) -> int:
        """Numeric order for sorting: high > medium > low."""
        return {"high": 3, "medium": 2, "low": 1}[self.value]


class Queue(StrEnum):
    """Work queues a claim can be routed to."""

    DUPLICATE_REVIEW = "duplicate_review"
    ELIGIBILITY_REVIEW = "eligibility_review"
    REQUEST_INFORMATION = "request_information"
    CLINICAL_REVIEW = "clinical_review"
    READY_FOR_ADJUDICATION = "ready_for_adjudication"


class Finding(BaseModel):
    """One rule violation, with the evidence that triggered it."""

    rule_id: str
    title: str
    severity: Severity
    message: str
    evidence: dict[str, str]


class ClaimReview(BaseModel):
    """The result of running every rule against one claim."""

    claim_id: str
    findings: list[Finding]
    recommended_queue: Queue

    @computed_field  # included in model_dump(), so tools return it automatically
    @property
    def highest_severity(self) -> Severity | None:
        """The most serious finding, or None for a clean claim."""
        return max((f.severity for f in self.findings), key=lambda s: s.rank, default=None)
