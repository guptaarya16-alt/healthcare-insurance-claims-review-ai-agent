"""Tests for data loading and the agent tools."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from claims_agent.agent import Tool
from claims_agent.data import ClaimsStore, read_csv
from claims_agent.models import Claim, Queue
from claims_agent.tools import (
    ClaimInput,
    ListClaimsInput,
    PendingInput,
    RouteInput,
    RuleInput,
    build_tools,
)


@pytest.fixture
def tools(sample_store: ClaimsStore, tmp_path: Path) -> dict[str, Tool]:
    return {tool.name: tool for tool in build_tools(sample_store, tmp_path / "outbox")}


def test_sample_data_loads_with_correct_types(sample_store: ClaimsStore) -> None:
    claim = sample_store.claim("clm-1004")  # lookups are case-insensitive
    assert claim.billed_amount == Decimal("4800.00")
    assert claim.prior_auth_number is None  # blank CSV cell -> None
    assert sample_store.procedures["PRC-210"].allowed_dx_prefixes == ("M", "S")
    assert len(sample_store.claims) == 15


def test_invalid_csv_row_names_file_and_row(tmp_path: Path) -> None:
    path = tmp_path / "claims.csv"
    path.write_text("claim_id,member_id\nBAD,M-1\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"claims\.csv row 2"):
        read_csv(path, Claim)


def test_every_tool_exposes_an_openai_function_schema(tools: dict[str, Tool]) -> None:
    for tool in tools.values():
        schema = tool.schema()
        assert schema["type"] == "function"
        assert schema["function"]["parameters"]["type"] == "object"
    assert [name for name, tool in tools.items() if tool.requires_approval] == ["route_claim"]


def test_list_claims_filters_by_status(tools: dict[str, Tool]) -> None:
    assert len(tools["list_claims"].handler(ListClaimsInput())) == 14
    assert len(tools["list_claims"].handler(ListClaimsInput(status="all"))) == 15


def test_review_pending_claims_summary(tools: dict[str, Tool]) -> None:
    summary = tools["review_pending_claims"].handler(PendingInput(limit=3))
    assert summary["reviewed"] == 14
    assert summary["by_queue"] == {
        "ready_for_adjudication": 5,
        "request_information": 4,
        "eligibility_review": 3,
        "duplicate_review": 1,
        "clinical_review": 1,
    }
    assert [c["claim_id"] for c in summary["needs_attention"]] == [
        "CLM-1003",
        "CLM-1005",
        "CLM-1006",
    ]


def test_unknown_ids_raise_lookup_errors(tools: dict[str, Tool]) -> None:
    with pytest.raises(LookupError, match="CLM-9999"):
        tools["get_claim"].handler(ClaimInput(claim_id="CLM-9999"))
    with pytest.raises(LookupError, match="R99"):
        tools["explain_rule"].handler(RuleInput(rule_id="R99"))


def test_route_claim_writes_an_audit_file(tools: dict[str, Tool], tmp_path: Path) -> None:
    args = RouteInput(claim_id="CLM-1002", queue=Queue.REQUEST_INFORMATION, note="Need auth")
    result = tools["route_claim"].handler(args)
    saved = json.loads((tmp_path / "outbox" / "route-CLM-1002.json").read_text(encoding="utf-8"))
    assert saved["queue"] == saved["recommended_queue"] == "request_information"
    assert result["saved_to"].endswith("route-CLM-1002.json")
