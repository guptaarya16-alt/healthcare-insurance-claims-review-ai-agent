"""Unit tests for the policy rules (one focused test per rule) plus routing and ordering."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest

from claims_agent.data import ClaimsStore
from claims_agent.models import Claim, Finding, Member, Procedure, Provider, Queue, Severity
from claims_agent.rules import (
    RULES,
    TIMELY_FILING_DAYS,
    recommend_queue,
    review_claim,
    review_pending,
    rule,
)

SERVICE_DATE = date(2026, 10, 1)


def make_claim(**overrides: Any) -> Claim:
    """A claim that passes every rule unless a test overrides a field."""
    values: dict[str, Any] = {
        "claim_id": "CLM-0001",
        "member_id": "M-1",
        "provider_id": "PRV-1",
        "service_date": SERVICE_DATE,
        "submitted_date": SERVICE_DATE + timedelta(days=5),
        "procedure_code": "PRC-MRI",
        "diagnosis_code": "M25.561",
        "billed_amount": Decimal("1000.00"),
        "prior_auth_number": "PA-1",
        "status": "pending",
    }
    values.update(overrides)
    return Claim(**values)


def make_store(*claims: Claim) -> ClaimsStore:
    """A tiny store with one member, two providers and one procedure."""
    return ClaimsStore(
        members={
            "M-1": Member(
                member_id="M-1",
                plan_id="PPO",
                coverage_start=date(2026, 1, 1),
                coverage_end=date(2027, 12, 31),
            )
        },
        providers={
            "PRV-1": Provider(provider_id="PRV-1", specialty="radiology", in_network=True),
            "PRV-OON": Provider(provider_id="PRV-OON", specialty="radiology", in_network=False),
        },
        procedures={
            "PRC-MRI": Procedure(
                code="PRC-MRI",
                description="MRI of the knee",
                typical_amount=Decimal("1000.00"),
                requires_prior_auth=True,
                allowed_dx_prefixes=("M", "S"),
            )
        },
        claims={claim.claim_id: claim for claim in claims},
    )


def fired(claim: Claim) -> list[str]:
    """Rule ids that fire for ``claim`` in a store containing only that claim."""
    return [finding.rule_id for finding in review_claim(claim, make_store(claim)).findings]


def test_clean_claim_has_no_findings_and_is_ready() -> None:
    claim = make_claim()
    review = review_claim(claim, make_store(claim))
    assert review.findings == []
    assert review.highest_severity is None
    assert review.recommended_queue is Queue.READY_FOR_ADJUDICATION


@pytest.mark.parametrize("field", ["provider_id", "procedure_code", "diagnosis_code"])
def test_r01_missing_required_field(field: str) -> None:
    assert "R01" in fired(make_claim(**{field: None}))


def test_r01_unknown_provider_and_procedure_are_both_reported() -> None:
    claim = make_claim(provider_id="PRV-404", procedure_code="PRC-404")
    findings = review_claim(claim, make_store(claim)).findings
    assert [f.rule_id for f in findings] == ["R01", "R01"]


def test_r02_service_outside_coverage() -> None:
    claim = make_claim(service_date=date(2025, 12, 31), submitted_date=date(2026, 1, 5))
    assert fired(claim) == ["R02"]


def test_r02_unknown_member() -> None:
    assert fired(make_claim(member_id="M-404")) == ["R02"]


@pytest.mark.parametrize(
    ("lag_days", "expected"),
    [(TIMELY_FILING_DAYS, []), (TIMELY_FILING_DAYS + 1, ["R03"]), (-1, ["R03"])],
)
def test_r03_timely_filing_boundaries(lag_days: int, expected: list[str]) -> None:
    claim = make_claim(submitted_date=SERVICE_DATE + timedelta(days=lag_days))
    assert fired(claim) == expected


def test_r04_prior_authorization_missing() -> None:
    assert fired(make_claim(prior_auth_number=None)) == ["R04"]


@pytest.mark.parametrize(("diagnosis", "expected"), [("J45.909", ["R05"]), ("m25.561", [])])
def test_r05_diagnosis_must_match_procedure(diagnosis: str, expected: list[str]) -> None:
    assert fired(make_claim(diagnosis_code=diagnosis)) == expected


def test_r06_only_the_later_duplicate_is_flagged() -> None:
    first = make_claim(claim_id="CLM-0001")
    second = make_claim(claim_id="CLM-0002")
    store = make_store(first, second)
    assert review_claim(first, store).findings == []
    finding = review_claim(second, store).findings[0]
    assert finding.rule_id == "R06"
    assert finding.evidence == {"original_claim_id": "CLM-0001"}


@pytest.mark.parametrize(("billed", "expected"), [("3000.00", []), ("3000.01", ["R07"])])
def test_r07_billed_outlier_boundary(billed: str, expected: list[str]) -> None:
    assert fired(make_claim(billed_amount=Decimal(billed))) == expected


def test_r08_out_of_network_is_informational_only() -> None:
    claim = make_claim(provider_id="PRV-OON")
    review = review_claim(claim, make_store(claim))
    assert [f.rule_id for f in review.findings] == ["R08"]
    assert review.highest_severity is Severity.LOW
    assert review.recommended_queue is Queue.READY_FOR_ADJUDICATION


def finding(rule_id: str) -> Finding:
    return Finding(rule_id=rule_id, title="t", severity=Severity.LOW, message="m", evidence={})


@pytest.mark.parametrize(
    ("rule_ids", "queue"),
    [
        (["R01", "R06"], Queue.DUPLICATE_REVIEW),
        (["R04", "R03"], Queue.ELIGIBILITY_REVIEW),
        (["R05", "R04"], Queue.REQUEST_INFORMATION),
        (["R07"], Queue.CLINICAL_REVIEW),
        (["R08"], Queue.READY_FOR_ADJUDICATION),
    ],
)
def test_routing_priority(rule_ids: list[str], queue: Queue) -> None:
    assert recommend_queue([finding(rule_id) for rule_id in rule_ids]) is queue


def test_rule_registry_is_complete_and_rejects_duplicates() -> None:
    assert list(RULES) == [f"R0{n}" for n in range(1, 9)]
    with pytest.raises(ValueError, match="Duplicate"):
        rule("R01", "duplicate", Severity.LOW, "policy")(lambda claim, store: [])


# --- The planted issues in data/claims.csv --------------------------------------------------

EXPECTED = {
    "CLM-1001": ("ready_for_adjudication", []),
    "CLM-1002": ("request_information", ["R04"]),
    "CLM-1003": ("duplicate_review", ["R06"]),
    "CLM-1004": ("request_information", ["R04", "R05", "R07"]),
    "CLM-1005": ("eligibility_review", ["R02"]),
    "CLM-1006": ("eligibility_review", ["R03"]),
    "CLM-1007": ("request_information", ["R01"]),
    "CLM-1008": ("ready_for_adjudication", ["R08"]),
    "CLM-1009": ("ready_for_adjudication", []),
    "CLM-1010": ("ready_for_adjudication", []),
    "CLM-1011": ("ready_for_adjudication", []),
    "CLM-1012": ("request_information", ["R01"]),
    "CLM-1013": ("eligibility_review", ["R03"]),
    "CLM-1015": ("clinical_review", ["R05", "R07"]),
}


@pytest.mark.parametrize(("claim_id", "expected"), EXPECTED.items())
def test_sample_data_findings(
    sample_store: ClaimsStore, claim_id: str, expected: tuple[str, list[str]]
) -> None:
    review = review_claim(sample_store.claim(claim_id), sample_store)
    assert (review.recommended_queue, [f.rule_id for f in review.findings]) == expected


def test_review_pending_orders_most_urgent_first(sample_store: ClaimsStore) -> None:
    order = [review.claim_id for review in review_pending(sample_store)]
    assert len(order) == 14  # CLM-1014 is already adjudicated
    assert order[:9] == [
        "CLM-1003", "CLM-1005", "CLM-1006", "CLM-1007", "CLM-1012", "CLM-1013",  # high
        "CLM-1004", "CLM-1015", "CLM-1002",  # medium, most findings first
    ]  # fmt: skip
