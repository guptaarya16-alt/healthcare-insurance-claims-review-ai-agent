"""
Deterministic policy rules for claim pre-review - the core business logic.

Design
------
Each rule is a small function registered with the ``@rule`` decorator. Adding a policy means
adding one function; ``review_claim`` runs them all. Rules stay independent, can be unit tested
one at a time and are easy to explain to non-engineers ("rule R04 checks prior authorization").

The LLM never decides whether a rule passes. It calls these functions through tools and explains
the results, so the same claim always gets the same findings.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from .data import ClaimsStore
from .models import Claim, ClaimReview, Finding, Queue, Severity

TIMELY_FILING_DAYS = 180  # claims must be submitted within this many days of service
BILLED_OUTLIER_MULTIPLE = Decimal("3")  # billed > 3x the typical amount needs a pricing review

#: A check returns zero or more ``(message, evidence)`` pairs. An empty list means "pass".
Issue = tuple[str, dict[str, str]]
CheckFunction = Callable[[Claim, ClaimsStore], list[Issue]]


@dataclass(frozen=True)
class Rule:
    """Metadata plus the check function of one policy rule."""

    rule_id: str
    title: str
    severity: Severity
    policy: str
    check: CheckFunction


#: Registry filled by the ``@rule`` decorator, in definition order.
RULES: dict[str, Rule] = {}


def rule(
    rule_id: str, title: str, severity: Severity, policy: str
) -> Callable[[CheckFunction], CheckFunction]:
    """Decorator that registers a check function as a policy rule."""

    def register(check: CheckFunction) -> CheckFunction:
        if rule_id in RULES:
            raise ValueError(f"Duplicate rule id {rule_id}")
        RULES[rule_id] = Rule(rule_id, title, severity, policy, check)
        return check

    return register


@rule(
    "R01",
    "Required fields",
    Severity.HIGH,
    "A claim needs a known provider, a known procedure code and a diagnosis code.",
)
def required_fields(claim: Claim, store: ClaimsStore) -> list[Issue]:
    issues: list[Issue] = []
    fields = ("provider_id", "procedure_code", "diagnosis_code")
    missing = [name for name in fields if getattr(claim, name) is None]
    if missing:
        text = ", ".join(missing)
        issues.append((f"Missing required field(s): {text}.", {"missing": text}))
    if claim.provider_id and claim.provider_id not in store.providers:
        message = f"Provider {claim.provider_id} is not in the provider directory."
        issues.append((message, {"provider_id": claim.provider_id}))
    if claim.procedure_code and claim.procedure_code not in store.procedures:
        message = f"Procedure code {claim.procedure_code} is not in the fee schedule."
        issues.append((message, {"procedure_code": claim.procedure_code}))
    return issues


@rule(
    "R02",
    "Member eligibility",
    Severity.HIGH,
    "The member must have active coverage on the date of service.",
)
def eligibility(claim: Claim, store: ClaimsStore) -> list[Issue]:
    member = store.members.get(claim.member_id)
    if member is None:
        message = f"Member {claim.member_id} is not in the eligibility file."
        return [(message, {"member_id": claim.member_id})]
    if member.is_covered_on(claim.service_date):
        return []
    end = member.coverage_end.isoformat() if member.coverage_end else "open"
    period = f"{member.coverage_start.isoformat()} to {end}"
    message = f"Service date {claim.service_date} is outside the coverage period {period}."
    return [(message, {"service_date": claim.service_date.isoformat(), "coverage": period})]


@rule(
    "R03",
    "Timely filing",
    Severity.HIGH,
    f"A claim must be submitted on or after the service date and within {TIMELY_FILING_DAYS} days.",
)
def timely_filing(claim: Claim, store: ClaimsStore) -> list[Issue]:
    lag_days = (claim.submitted_date - claim.service_date).days
    evidence = {
        "service_date": claim.service_date.isoformat(),
        "submitted_date": claim.submitted_date.isoformat(),
    }
    if lag_days < 0:
        return [
            ("Service date is after the submission date (likely a data-entry error).", evidence)
        ]
    if lag_days > TIMELY_FILING_DAYS:
        message = f"Submitted {lag_days} days after service; the limit is {TIMELY_FILING_DAYS}."
        return [(message, {**evidence, "days_late": str(lag_days - TIMELY_FILING_DAYS)})]
    return []


@rule(
    "R04",
    "Prior authorization",
    Severity.MEDIUM,
    "Procedures marked as requiring prior authorization must carry an authorization number.",
)
def prior_authorization(claim: Claim, store: ClaimsStore) -> list[Issue]:
    procedure = store.procedures.get(claim.procedure_code or "")
    if procedure and procedure.requires_prior_auth and not claim.prior_auth_number:
        message = (
            f"{procedure.code} ({procedure.description}) requires prior authorization, "
            "but the claim has no authorization number."
        )
        return [(message, {"procedure_code": procedure.code})]
    return []


@rule(
    "R05",
    "Diagnosis supports procedure",
    Severity.MEDIUM,
    "The diagnosis code must belong to a diagnosis group accepted for the procedure.",
)
def diagnosis_match(claim: Claim, store: ClaimsStore) -> list[Issue]:
    procedure = store.procedures.get(claim.procedure_code or "")
    if procedure is None or claim.diagnosis_code is None or not procedure.allowed_dx_prefixes:
        return []  # nothing to compare (missing data is R01's job)
    if claim.diagnosis_code.upper().startswith(procedure.allowed_dx_prefixes):
        return []
    accepted = ", ".join(procedure.allowed_dx_prefixes)
    message = (
        f"Diagnosis {claim.diagnosis_code} is not in the accepted groups ({accepted}) "
        f"for {procedure.code} ({procedure.description})."
    )
    return [(message, {"diagnosis_code": claim.diagnosis_code, "accepted_prefixes": accepted})]


@rule(
    "R06",
    "Duplicate claim",
    Severity.HIGH,
    "The same member, provider, procedure and service date must not be billed twice.",
)
def duplicate_claim(claim: Claim, store: ClaimsStore) -> list[Issue]:
    # Only claims that came earlier count as originals, so the first claim is never flagged.
    earlier = [cid for cid in store.claims_by_key[claim.duplicate_key] if cid < claim.claim_id]
    if not earlier:
        return []
    message = f"Possible duplicate of {earlier[0]} (same member, provider, procedure and date)."
    return [(message, {"original_claim_id": earlier[0]})]


@rule(
    "R07",
    "Billed amount outlier",
    Severity.MEDIUM,
    f"A billed amount above {BILLED_OUTLIER_MULTIPLE}x the typical amount needs a pricing review.",
)
def billed_amount_outlier(claim: Claim, store: ClaimsStore) -> list[Issue]:
    procedure = store.procedures.get(claim.procedure_code or "")
    if procedure is None:
        return []
    ratio = claim.billed_amount / procedure.typical_amount
    if ratio <= BILLED_OUTLIER_MULTIPLE:
        return []
    message = (
        f"Billed ${claim.billed_amount} is {ratio:.1f}x the typical "
        f"${procedure.typical_amount} for {procedure.code}."
    )
    evidence = {
        "billed_amount": str(claim.billed_amount),
        "typical_amount": str(procedure.typical_amount),
    }
    return [(message, evidence)]


@rule(
    "R08",
    "Out-of-network provider",
    Severity.LOW,
    "Out-of-network claims are priced with out-of-network benefits (informational).",
)
def out_of_network(claim: Claim, store: ClaimsStore) -> list[Issue]:
    provider = store.providers.get(claim.provider_id or "")
    if provider is None or provider.in_network:
        return []
    message = f"Provider {provider.provider_id} is out of network."
    return [(message, {"provider_id": provider.provider_id})]


#: Routing policy, checked top to bottom: the first queue whose rules fired wins.
ROUTING: list[tuple[Queue, frozenset[str]]] = [
    (Queue.DUPLICATE_REVIEW, frozenset({"R06"})),
    (Queue.ELIGIBILITY_REVIEW, frozenset({"R02", "R03"})),
    (Queue.REQUEST_INFORMATION, frozenset({"R01", "R04"})),
    (Queue.CLINICAL_REVIEW, frozenset({"R05", "R07"})),
]


def recommend_queue(findings: list[Finding]) -> Queue:
    """Pick a work queue. No findings, or only informational ones (R08), means ready."""
    fired = {finding.rule_id for finding in findings}
    for queue, rule_ids in ROUTING:
        if fired & rule_ids:
            return queue
    return Queue.READY_FOR_ADJUDICATION


def review_claim(claim: Claim, store: ClaimsStore) -> ClaimReview:
    """Run every registered rule against one claim. O(number of rules)."""
    findings = [
        Finding(
            rule_id=r.rule_id,
            title=r.title,
            severity=r.severity,
            message=message,
            evidence=evidence,
        )
        for r in RULES.values()
        for message, evidence in r.check(claim, store)
    ]
    return ClaimReview(
        claim_id=claim.claim_id, findings=findings, recommended_queue=recommend_queue(findings)
    )


def attention_order(review: ClaimReview) -> tuple[int, int, str]:
    """Sort key: most severe first, then most findings, then claim id (stable, deterministic)."""
    top = review.highest_severity
    return (-(top.rank if top else 0), -len(review.findings), review.claim_id)


def review_pending(store: ClaimsStore) -> list[ClaimReview]:
    """Review every pending claim, most urgent first."""
    reviews = [review_claim(c, store) for c in store.claims.values() if c.status == "pending"]
    return sorted(reviews, key=attention_order)
