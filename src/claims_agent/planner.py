"""
Offline planner: deterministic keyword rules that imitate an LLM choosing tools.

It lets the project run end to end without an API key. On every turn it reads the question and
what the tools have returned so far, then either requests the next tool call or writes the final
answer from tool outputs. Answers are filled-in templates, so every number comes from a tool.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from .llm import Observation, RuleBasedLLM

CLAIM_ID = re.compile(r"\bCLM-\d{4}\b", re.IGNORECASE)
RULE_ID = re.compile(r"\bR\d{2}\b", re.IGNORECASE)
ROUTE_WORDS = re.compile(r"\b(route|assign|send|move)\b", re.IGNORECASE)
PENDING_WORDS = re.compile(
    r"\b(pending|which|backlog|attention|queues?|summary|summari[sz]e)\b", re.IGNORECASE
)

HELP = (
    "I can review a claim ('Review claim CLM-1004'), summarize pending claims ('Which pending "
    "claims need attention?'), explain a rule ('What does rule R04 check?') and route a claim "
    "to a work queue after human approval ('Review CLM-1002 and route it')."
)

Decision = tuple[str, dict[str, Any]] | str


class OfflinePlanner(RuleBasedLLM):
    """Keyword-based planner for the claims domain."""

    def next_step(self, question: str, history: list[Observation]) -> Decision:
        claim_ids = _unique(match.upper() for match in CLAIM_ID.findall(question))
        if claim_ids:
            return _claims_flow(question, claim_ids, history)
        rule_ids = _unique(match.upper() for match in RULE_ID.findall(question))
        if rule_ids:
            for rule_id in rule_ids:
                if _find(history, "explain_rule", rule_id=rule_id) is None:
                    return "explain_rule", {"rule_id": rule_id}
            return _rules_answer(history)
        if PENDING_WORDS.search(question):
            if _find(history, "review_pending_claims") is None:
                return "review_pending_claims", {"limit": 5}
            return _pending_answer(history)
        return HELP


def _claims_flow(question: str, claim_ids: list[str], history: list[Observation]) -> Decision:
    """Review each claim; then, if asked, route each successfully reviewed claim."""
    for claim_id in claim_ids:
        if _find(history, "review_claim", claim_id=claim_id) is None:
            return "review_claim", {"claim_id": claim_id}
    if ROUTE_WORDS.search(question):
        for claim_id in claim_ids:
            review = _find(history, "review_claim", claim_id=claim_id)
            already_routed = _find(history, "route_claim", claim_id=claim_id) is not None
            if review is not None and review.status == "ok" and not already_routed:
                rule_ids = ", ".join(f["rule_id"] for f in review.output["findings"]) or "none"
                note = f"Pre-review recommendation (rules fired: {rule_ids})."
                queue = review.output["recommended_queue"]
                return "route_claim", {"claim_id": claim_id, "queue": queue, "note": note}
    return _claims_answer(claim_ids, history)


def _claims_answer(claim_ids: list[str], history: list[Observation]) -> str:
    lines: list[str] = []
    for claim_id in claim_ids:
        review = _find(history, "review_claim", claim_id=claim_id)
        if review is None or review.status != "ok":
            lines.append(f"{claim_id}: {review.output if review else 'not reviewed'}")
            continue
        findings = review.output["findings"]
        queue = review.output["recommended_queue"]
        lines.append(f"{claim_id}: {len(findings)} finding(s); recommended queue: {queue}.")
        for f in findings:
            lines.append(
                f"  - [{f['severity'].upper()}] {f['rule_id']} {f['title']}: {f['message']}"
            )
        route = _find(history, "route_claim", claim_id=claim_id)
        if route is not None and route.status == "ok":
            lines.append(
                f"  Routed to {route.output['queue']} (saved to {route.output['saved_to']})."
            )
        elif route is not None and route.status == "rejected":
            lines.append("  Routing was NOT done: it needs human approval.")
        elif route is not None:
            lines.append(f"  Routing failed: {route.output}")
    lines.append("Findings come from deterministic policy rules; an analyst makes the decision.")
    return "\n".join(lines)


def _pending_answer(history: list[Observation]) -> str:
    result = _find(history, "review_pending_claims")
    if result is None or result.status != "ok":
        return f"Could not review pending claims: {result.output if result else 'no result'}"
    summary = result.output
    queues = ", ".join(f"{queue}: {count}" for queue, count in summary["by_queue"].items())
    lines = [f"Reviewed {summary['reviewed']} pending claims ({queues}).", "Most urgent:"]
    for claim in summary["needs_attention"]:
        rules = ", ".join(claim["rule_ids"])
        lines.append(
            f"  - {claim['claim_id']} [{claim['highest_severity']}] -> "
            f"{claim['recommended_queue']} (rules {rules})"
        )
    return "\n".join(lines)


def _rules_answer(history: list[Observation]) -> str:
    lines = []
    for obs in history:
        if obs.tool != "explain_rule":
            continue
        if obs.status == "ok":
            out = obs.output
            lines.append(f"{out['rule_id']} - {out['title']} ({out['severity']}): {out['policy']}")
        else:
            lines.append(str(obs.output))
    return "\n".join(lines)


def _find(history: list[Observation], tool: str, **arguments: Any) -> Observation | None:
    """Return the latest observation of ``tool`` whose arguments include ``arguments``."""
    for obs in reversed(history):
        if obs.tool == tool and all(obs.arguments.get(k) == v for k, v in arguments.items()):
            return obs
    return None


def _unique(items: Iterable[str]) -> list[str]:
    """De-duplicate while keeping the original order."""
    return list(dict.fromkeys(items))
