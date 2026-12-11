"""Human review of claims that block a render.

The planner marks a claim `human_review` when it cannot ground it (an unverified dish name, a
brand fact nothing can verify yet); the validator then refuses to render. A person clears the
claim by approving it in the review flow. The approval is NOT written into the claim (Claude
produces claims and must never be able to approve one): it is stored beside the timeline in
`validation_report["claim_approvals"][<claim index>]` as
`{digest, by, by_name, at, note}` where `digest` fingerprints the claim's content. Editing the
claim (or changing it behind the API) changes the digest, so a stale approval never applies.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

APPROVALS_KEY = "claim_approvals"
CONCEPT_REVIEW_KEY = "concept_review"


def claim_digest(claim: Mapping[str, Any]) -> str:
    """Fingerprint of what a person approved: the claim's text, kind, dish and evidence."""
    evidence = [
        {"kind": str(item.get("kind")), "ref": str(item.get("ref"))}
        for item in claim.get("evidence") or []
        if isinstance(item, Mapping)
    ]
    canonical = {
        "text": claim.get("text"),
        "kind": claim.get("kind"),
        "dish_name": claim.get("dish_name"),
        "evidence": sorted(evidence, key=lambda e: (e["kind"], e["ref"])),
        "human_review": bool(claim.get("human_review")),
    }
    blob = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def stored_approvals(report: Mapping[str, Any] | None) -> dict[int, dict[str, Any]]:
    raw = (report or {}).get(APPROVALS_KEY)
    approvals: dict[int, dict[str, Any]] = {}
    if isinstance(raw, Mapping):
        for key, value in raw.items():
            if isinstance(value, Mapping) and str(key).isdigit():
                approvals[int(key)] = dict(value)
    return approvals


def approved_indices(
    claims: Sequence[Mapping[str, Any]], report: Mapping[str, Any] | None
) -> frozenset[int]:
    """Indices of claims whose current content matches a stored approval."""
    approvals = stored_approvals(report)
    return frozenset(
        index
        for index, claim in enumerate(claims)
        if index in approvals and approvals[index].get("digest") == claim_digest(claim)
    )


def concept_needs_review(report: Mapping[str, Any] | None) -> bool:
    """The planner flagged the whole concept (`concept_human_review`); nobody cleared it yet."""
    data = report or {}
    return bool(data.get("concept_human_review")) and not data.get(CONCEPT_REVIEW_KEY)
