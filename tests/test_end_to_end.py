"""End-to-end tests: offline planner + real tools + agent loop + CLI, over the sample data."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from claims_agent.agent import AgentResult
from claims_agent.cli import build_agent, main
from claims_agent.planner import OfflinePlanner


def run(question: str, outbox: Path, approve: bool = False) -> AgentResult:
    agent = build_agent(OfflinePlanner(), approver=lambda name, args: approve, outbox=outbox)
    return agent.run(question)


def test_pending_summary(tmp_path: Path) -> None:
    result = run("Which pending claims need attention?", tmp_path)
    assert [step.tool for step in result.steps] == ["review_pending_claims"]
    assert "Reviewed 14 pending claims" in result.answer
    assert "CLM-1003 [high] -> duplicate_review" in result.answer


def test_review_and_route_with_approval(tmp_path: Path) -> None:
    result = run("Review claim CLM-1004 and route it.", tmp_path, approve=True)
    assert [(s.tool, s.status) for s in result.steps] == [
        ("review_claim", "ok"),
        ("route_claim", "ok"),
    ]
    assert (tmp_path / "route-CLM-1004.json").exists()
    for rule_id in ("R04", "R05", "R07"):
        assert rule_id in result.answer
    assert "Routed to request_information" in result.answer


def test_routing_is_blocked_without_approval(tmp_path: Path) -> None:
    result = run("Review claim CLM-1004 and route it.", tmp_path, approve=False)
    assert result.steps[-1].status == "rejected"
    assert "needs human approval" in result.answer
    assert not (tmp_path / "route-CLM-1004.json").exists()


def test_unknown_claim_is_reported_not_invented(tmp_path: Path) -> None:
    result = run("Review claim CLM-9999", tmp_path)
    assert result.steps[0].status == "error"
    assert "CLM-9999 was not found" in result.answer


def test_rule_explanation(tmp_path: Path) -> None:
    assert "R06 - Duplicate claim" in run("What does rule R06 check?", tmp_path).answer


def test_unrecognised_question_gets_help_without_tool_calls(tmp_path: Path) -> None:
    result = run("Tell me a joke", tmp_path)
    assert result.steps == []
    assert result.answer.startswith("I can review a claim")


@pytest.fixture
def no_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate a non-interactive run so approvals are denied instead of prompting."""
    monkeypatch.setattr("sys.stdin", io.StringIO())


@pytest.mark.usefixtures("no_terminal")
def test_cli_ask_prints_trace_and_answer(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert main(["--outbox", str(tmp_path), "ask", "Review claim CLM-1002"]) == 0
    out = capsys.readouterr().out
    assert "step 1: review_claim" in out
    assert "R04" in out


@pytest.mark.usefixtures("no_terminal")
def test_cli_demo_runs_every_question(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["--outbox", str(tmp_path), "demo"]) == 0
    assert capsys.readouterr().out.count("Question:") == 3


def test_cli_openai_mode_requires_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="OPENAI_API_KEY"):
        main(["--llm", "openai", "ask", "hi"])
