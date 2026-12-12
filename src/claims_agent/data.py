"""
Loads the synthetic CSV files into validated, in-memory objects.

``ClaimsStore`` is a tiny in-memory repository. The rest of the code asks it for claims, members
or procedures instead of reading files, so the storage could become a database later without
changing the rules, tools or agent.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from .models import Claim, Member, Procedure, Provider

ModelT = TypeVar("ModelT", bound=BaseModel)


def read_csv(path: Path, model: type[ModelT]) -> list[ModelT]:
    """Read a CSV file into validated models.

    Blank cells become ``None`` so optional fields work naturally.

    Raises:
        ValueError: a row fails validation; the message names the file and row number.
    """
    records: list[ModelT] = []
    with path.open(newline="", encoding="utf-8") as handle:
        # Row 1 is the header, so the first data row is row 2 - matching what a spreadsheet shows.
        for row_number, row in enumerate(csv.DictReader(handle), start=2):
            cleaned = {key: (value.strip() or None) for key, value in row.items()}
            try:
                records.append(model.model_validate(cleaned))
            except ValidationError as exc:
                raise ValueError(f"{path.name} row {row_number}: {exc}") from exc
    return records


@dataclass
class ClaimsStore:
    """All reference data and claims, indexed by id."""

    members: dict[str, Member]
    providers: dict[str, Provider]
    procedures: dict[str, Procedure]
    claims: dict[str, Claim]  # keeps file order

    def claim(self, claim_id: str) -> Claim:
        """Return one claim.

        Raises:
            LookupError: unknown claim id (reported back to the agent, not a crash).
        """
        claim = self.claims.get(claim_id.upper())
        if claim is None:
            raise LookupError(f"Claim {claim_id} was not found.")
        return claim

    @cached_property
    def claims_by_key(self) -> dict[tuple[object, ...], list[str]]:
        """Claim ids grouped by ``Claim.duplicate_key``.

        Built once (O(n)) so each duplicate check is an O(1) dictionary lookup instead of a scan
        over every claim. The store is read-only, so the cache never goes stale.
        """
        index: defaultdict[tuple[object, ...], list[str]] = defaultdict(list)
        for claim in self.claims.values():
            index[claim.duplicate_key].append(claim.claim_id)
        return dict(index)


def load_store(data_dir: Path) -> ClaimsStore:
    """Load every CSV file in ``data_dir`` into a ``ClaimsStore``."""
    return ClaimsStore(
        members={m.member_id: m for m in read_csv(data_dir / "members.csv", Member)},
        providers={p.provider_id: p for p in read_csv(data_dir / "providers.csv", Provider)},
        procedures={p.code: p for p in read_csv(data_dir / "procedures.csv", Procedure)},
        claims={c.claim_id: c for c in read_csv(data_dir / "claims.csv", Claim)},
    )
