"""Deterministic identity resolution baseline for OwnGraph."""

from .matcher import (
    CandidateMatch,
    EntityCandidate,
    ResolutionQuery,
    ResolutionResult,
    ResolutionStatus,
    normalize_name_ampersand,
    normalize_name_unicode,
    resolve_entity,
)

__all__ = [
    "CandidateMatch",
    "EntityCandidate",
    "ResolutionQuery",
    "ResolutionResult",
    "ResolutionStatus",
    "normalize_name_ampersand",
    "normalize_name_unicode",
    "resolve_entity",
]
