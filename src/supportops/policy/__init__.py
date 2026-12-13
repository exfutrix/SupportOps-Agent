"""Local policy corpus retrieval and return-window eligibility."""

from supportops.policy.eligibility import (
    NO_REASON_DAYS,
    QUALITY_DAYS,
    evaluate_return_eligibility,
    infer_reason_type,
)
from supportops.policy.retrieve import search_policy_sections

__all__ = [
    "NO_REASON_DAYS",
    "QUALITY_DAYS",
    "evaluate_return_eligibility",
    "infer_reason_type",
    "search_policy_sections",
]
