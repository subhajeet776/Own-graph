"""Deterministic, interpretable entity resolution baseline.

Never merges two records with distinct LEIs solely because their names match,
and preserves ambiguous candidates and identifier conflicts explicitly.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import Enum


class ResolutionStatus(str, Enum):
    MATCHED = "MATCHED"
    AMBIGUOUS = "AMBIGUOUS"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"


def normalize_name_unicode(name: str) -> str:
    """Apply NFKC Unicode normalization, whitespace collapsing, and casefolding."""
    nfkc = unicodedata.normalize("NFKC", name or "")
    return re.sub(r"\s+", " ", nfkc.strip()).casefold()


def normalize_name_ampersand(name: str) -> str:
    """Apply controlled '&' -> 'and' normalization on top of Unicode normalization."""
    nfkc = unicodedata.normalize("NFKC", name or "")
    replaced = re.sub(r"\s*&\s*", " and ", nfkc)
    return normalize_name_unicode(replaced)


def name_similarity(a: str, b: str) -> float:
    """Compute a deterministic similarity score in [0.0, 1.0] on normalized names."""
    na = normalize_name_ampersand(a)
    nb = normalize_name_ampersand(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq_ratio = SequenceMatcher(None, na, nb).ratio()
    tokens_a = set(na.split())
    tokens_b = set(nb.split())
    jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b) if (tokens_a | tokens_b) else 0.0
    return round(0.6 * seq_ratio + 0.4 * jaccard, 4)


@dataclass(frozen=True)
class ResolutionQuery:
    """Input query with optional hard disambiguation constraints."""

    legal_name: str
    lei: str | None = None
    registration_authority: str | None = None
    registration_id: str | None = None
    jurisdiction: str | None = None
    entity_category: str | None = None  # e.g., "GENERAL" or "BRANCH"
    min_similarity: float = 0.82


@dataclass(frozen=True)
class EntityCandidate:
    """Normalized candidate record evaluated during resolution."""

    entity_id: str
    legal_name: str
    lei: str | None = None
    registration_authority: str | None = None
    registration_id: str | None = None
    jurisdiction: str | None = None
    entity_category: str | None = None
    aliases: tuple[str, ...] = ()


@dataclass
class CandidateMatch:
    """Scored candidate with human-readable match and conflict reasons.

    Note: ``score`` is a deterministic heuristic ranking score in ``[0.0, 1.0]``
    derived from rule-based matching tiers and string similarity; it is NOT a
    calibrated probability or trained ML model output.
    """

    candidate: EntityCandidate
    score: float
    match_tier: str
    reasons: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    excluded_by_constraint: bool = False


@dataclass
class ResolutionResult:
    """Outcome of deterministic resolution."""

    query: ResolutionQuery
    status: ResolutionStatus
    selected: CandidateMatch | None
    candidates: list[CandidateMatch] = field(default_factory=list)
    notes: str = ""


def _clean_opt(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _check_identifier_conflicts(query: ResolutionQuery, cand: EntityCandidate) -> list[str]:
    """Detect explicit mismatches on supplied LEI or registration identifiers."""
    conflicts: list[str] = []
    q_lei = _clean_opt(query.lei)
    c_lei = _clean_opt(cand.lei)
    q_reg = _clean_opt(query.registration_id)
    c_reg = _clean_opt(cand.registration_id)
    q_auth = _clean_opt(query.registration_authority)
    c_auth = _clean_opt(cand.registration_authority)

    if q_lei and c_lei and q_lei.upper() != c_lei.upper():
        conflicts.append(f"LEI mismatch: query={q_lei} vs candidate={c_lei}")
    if q_reg and c_reg:
        same_auth = (q_auth is None or c_auth is None or q_auth.upper() == c_auth.upper())
        if same_auth and q_reg.upper() != c_reg.upper():
            conflicts.append(f"Registration ID mismatch: query={q_reg} vs candidate={c_reg}")
    return conflicts


def resolve_entity(
    query: ResolutionQuery,
    pool: list[EntityCandidate],
) -> ResolutionResult:
    """Deterministically resolve a query against an entity candidate pool."""
    q_lei = _clean_opt(query.lei)
    q_reg = _clean_opt(query.registration_id)
    q_auth = _clean_opt(query.registration_authority)
    q_jur = _clean_opt(query.jurisdiction)
    q_cat = _clean_opt(query.entity_category)
    q_uni = normalize_name_unicode(query.legal_name)
    q_amp = normalize_name_ampersand(query.legal_name)

    scored: list[CandidateMatch] = []

    for cand in pool:
        reasons: list[str] = []
        conflicts = _check_identifier_conflicts(query, cand)
        excluded = False

        # Check explicit hard constraints (jurisdiction / entity_category).
        if q_jur and _clean_opt(cand.jurisdiction):
            if cand.jurisdiction.strip().upper() != q_jur.upper():
                excluded = True
                reasons.append(f"Excluded by jurisdiction filter ({cand.jurisdiction} != {q_jur})")
        elif q_jur and not _clean_opt(cand.jurisdiction):
            excluded = True
            reasons.append(f"Excluded by jurisdiction filter (missing != {q_jur})")

        if q_cat and _clean_opt(cand.entity_category):
            if cand.entity_category.strip().upper() != q_cat.upper():
                excluded = True
                reasons.append(f"Excluded by category filter ({cand.entity_category} != {q_cat})")
        elif q_cat and not _clean_opt(cand.entity_category):
            excluded = True
            reasons.append(f"Excluded by category filter (missing != {q_cat})")

        c_lei = _clean_opt(cand.lei)
        c_reg = _clean_opt(cand.registration_id)
        c_auth = _clean_opt(cand.registration_authority)
        c_uni = normalize_name_unicode(cand.legal_name)
        c_amp = normalize_name_ampersand(cand.legal_name)

        alias_hit = any(normalize_name_ampersand(a) == q_amp for a in cand.aliases if a)
        sim = name_similarity(query.legal_name, cand.legal_name)

        # Tiered scoring (interpretable weights, no ML).
        tier = "NO_MATCH"
        score = 0.0

        if q_lei and c_lei and q_lei.upper() == c_lei.upper():
            tier = "EXACT_LEI"
            score = 1.0
            reasons.append("Exact LEI match")
        elif q_reg and c_reg and q_reg.upper() == c_reg.upper() and (
            q_auth is None or c_auth is None or q_auth.upper() == c_auth.upper()
        ):
            tier = "EXACT_REGISTRATION_ID"
            score = 0.96
            reasons.append(f"Exact registration ID match ({c_auth or 'UNKNOWN'}:{c_reg})")
        elif q_uni and c_uni == q_uni:
            tier = "EXACT_UNICODE_NAME"
            score = 0.92
            reasons.append("Exact Unicode/case-insensitive legal-name match")
        elif q_amp and c_amp == q_amp:
            tier = "NORMALIZED_AMPERSAND_NAME"
            score = 0.90
            reasons.append("Matched after controlled '&' -> 'and' normalization")
        elif alias_hit:
            tier = "EXACT_ALIAS"
            score = 0.85
            reasons.append("Matched normalized entity alias")
        elif sim >= query.min_similarity:
            tier = "NAME_SIMILARITY"
            score = round(0.75 * sim, 4)
            reasons.append(f"Legal-name similarity={sim:.4f}")

        if tier == "NO_MATCH" and not conflicts:
            continue

        if tier != "NO_MATCH":
            if q_jur and _clean_opt(cand.jurisdiction) and cand.jurisdiction.strip().upper() == q_jur.upper():
                reasons.append(f"Jurisdiction={q_jur}")
            if q_cat and _clean_opt(cand.entity_category) and cand.entity_category.strip().upper() == q_cat.upper():
                reasons.append(f"Category={q_cat}")
            if not c_reg:
                reasons.append("Missing registration_id on candidate")

        scored.append(
            CandidateMatch(
                candidate=cand,
                score=score,
                match_tier=tier,
                reasons=reasons,
                conflicts=conflicts,
                excluded_by_constraint=excluded,
            )
        )

    # Check if an identifier match had a direct conflict with another supplied identifier.
    id_matches_with_conflict = [
        m for m in scored if m.match_tier in ("EXACT_LEI", "EXACT_REGISTRATION_ID") and m.conflicts
    ]
    if id_matches_with_conflict:
        return ResolutionResult(
            query=query,
            status=ResolutionStatus.CONFLICT,
            selected=None,
            candidates=scored,
            notes="Identifier conflict detected between supplied identifiers and candidate record.",
        )

    eligible = [m for m in scored if not m.excluded_by_constraint and m.match_tier != "NO_MATCH"]
    eligible.sort(key=lambda m: (m.score, m.candidate.entity_id), reverse=True)

    if not eligible:
        return ResolutionResult(
            query=query,
            status=ResolutionStatus.NOT_FOUND,
            selected=None,
            candidates=scored,
            notes="No eligible candidate met matching thresholds and constraints.",
        )

    top = eligible[0]
    if top.match_tier == "EXACT_LEI":
        if len(eligible) > 1 and eligible[1].match_tier == "EXACT_LEI":
            return ResolutionResult(
                query=query,
                status=ResolutionStatus.CONFLICT,
                selected=None,
                candidates=eligible,
                notes="Multiple records share the same LEI.",
            )
        return ResolutionResult(
            query=query,
            status=ResolutionStatus.MATCHED,
            selected=top,
            candidates=scored,
            notes="Resolved uniquely via exact LEI.",
        )

    if top.match_tier == "EXACT_REGISTRATION_ID":
        tied = [m for m in eligible if m.match_tier == "EXACT_REGISTRATION_ID"]
        distinct_leis = {m.candidate.lei for m in tied if m.candidate.lei}
        if len(tied) > 1 or len(distinct_leis) > 1:
            return ResolutionResult(
                query=query,
                status=ResolutionStatus.AMBIGUOUS,
                selected=None,
                candidates=scored,
                notes="Multiple candidates matched the same registration identifier.",
            )
        return ResolutionResult(
            query=query,
            status=ResolutionStatus.MATCHED,
            selected=top,
            candidates=scored,
            notes="Resolved uniquely via registration authority and identifier.",
        )

    # Name-based matches: never merge distinct LEIs solely on name match.
    top_tier_matches = [m for m in eligible if m.match_tier == top.match_tier and abs(m.score - top.score) < 1e-6]
    if len(top_tier_matches) == 1 and top.match_tier in (
        "EXACT_UNICODE_NAME",
        "NORMALIZED_AMPERSAND_NAME",
        "EXACT_ALIAS",
    ):
        return ResolutionResult(
            query=query,
            status=ResolutionStatus.MATCHED,
            selected=top,
            candidates=scored,
            notes=f"Resolved uniquely via {top.match_tier}.",
        )

    return ResolutionResult(
        query=query,
        status=ResolutionStatus.AMBIGUOUS,
        selected=None,
        candidates=scored,
        notes=(
            f"Ambiguous resolution: {len(eligible)} eligible candidate(s) "
            f"(top tier={top.match_tier}); manual or constraint disambiguation required."
        ),
    )
