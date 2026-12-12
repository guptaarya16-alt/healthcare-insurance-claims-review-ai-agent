"""Shared pytest fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from claims_agent.data import ClaimsStore, load_store

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture(scope="session")
def sample_store() -> ClaimsStore:
    """The synthetic sample data shipped in data/ (read-only, so one copy is shared)."""
    return load_store(DATA_DIR)
