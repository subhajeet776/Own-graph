"""Validated source-independent canonical data models for OwnGraph.

All relationship types use an explicit ``source_entity_id -> target_entity_id``
orientation documented in :data:`RELATIONSHIP_DIRECTION_DOCS`.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

_NAMESPACE_OWNGRAPH = uuid.UUID("7f3c8e2a-4c3e-4b6b-9c88-2a1d6f10a901")
_LEI_RE = re.compile(r"^[A-Z0-9]{20}$")
_LEI_PREFIX_RE = re.compile(r"^[A-Z0-9]{18}$")
_QID_RE = re.compile(r"^Q[1-9][0-9]*$")


class LeiFormatError(ValueError):
    """Raised when an LEI fails ISO 17442 20-character alphanumeric syntax."""


class LeiChecksumError(ValueError):
    """Raised when a syntactically valid LEI fails ISO 17442 MOD 97-10 checksum."""


def _lei_to_numeric_string(lei: str) -> str:
    return "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in lei)


def compute_lei_check_digits(prefix_18: str) -> str:
    """Compute ISO 17442 MOD 97-10 two-digit check digits for an 18-char LEI prefix."""
    cleaned = (prefix_18 or "").strip().upper()
    if not _LEI_PREFIX_RE.fullmatch(cleaned):
        raise LeiFormatError(f"Invalid 18-char LEI prefix: {prefix_18!r}")
    numeric = _lei_to_numeric_string(cleaned + "00")
    remainder = int(numeric) % 97
    check = 98 - remainder
    return f"{check:02d}"


def validate_lei_detailed(lei: str) -> tuple[bool, str]:
    """Validate LEI format and ISO 17442 MOD 97-10 checksum, returning ``(ok, code)``."""
    if not isinstance(lei, str) or not _LEI_RE.fullmatch(lei):
        return False, "INVALID_LEI_FORMAT"
    if int(_lei_to_numeric_string(lei)) % 97 != 1:
        return False, "INVALID_LEI_CHECKSUM"
    return True, "OK"


def validate_lei(lei: str) -> None:
    """Validate LEI syntax and ISO 17442 MOD 97-10 checksum, raising distinct errors."""
    ok, code = validate_lei_detailed(lei)
    if not ok:
        if code == "INVALID_LEI_FORMAT":
            raise LeiFormatError(f"Invalid LEI format (expected 20 uppercase alphanumerics): {lei!r}")
        raise LeiChecksumError(f"Invalid LEI checksum (failed ISO 17442 MOD 97-10): {lei!r}")


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ISO-8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_stable_id(prefix: str, *parts: str) -> str:
    """Generate a deterministic, LEI-independent stable identifier."""
    joined = "|".join(p.strip() for p in parts)
    if not joined:
        raise ValueError("Cannot derive stable ID from empty parts.")
    uid = uuid.uuid5(_NAMESPACE_OWNGRAPH, f"{prefix}:{joined}")
    return f"{prefix}_{uid.hex[:16]}"


class EntityType(str, Enum):
    LEGAL_ENTITY = "LEGAL_ENTITY"
    BRANCH = "BRANCH"
    BRAND = "BRAND"
    OTHER_ORGANIZATION = "OTHER_ORGANIZATION"


class IdentifierScheme(str, Enum):
    LEI = "LEI"
    CIN = "CIN"
    WIKIDATA_QID = "WIKIDATA_QID"
    REG_AUTHORITY_ID = "REG_AUTHORITY_ID"
    OTHER = "OTHER"


class AliasType(str, Enum):
    LEGAL_NAME = "LEGAL_NAME"
    OTHER_NAME = "OTHER_NAME"
    TRANSLITERATED_NAME = "TRANSLITERATED_NAME"
    WIKIDATA_LABEL = "WIKIDATA_LABEL"
    WIKIDATA_ALIAS = "WIKIDATA_ALIAS"
    TRADING_NAME = "TRADING_NAME"


class RelationshipType(str, Enum):
    DIRECT_ACCOUNTING_PARENT = "DIRECT_ACCOUNTING_PARENT"
    ULTIMATE_ACCOUNTING_PARENT = "ULTIMATE_ACCOUNTING_PARENT"
    BRANCH_OF = "BRANCH_OF"
    SUBSIDIARY_OF = "SUBSIDIARY_OF"
    OWNED_BY = "OWNED_BY"
    BRAND_OWNED_BY = "BRAND_OWNED_BY"
    INVESTED_IN = "INVESTED_IN"
    AFFILIATED_WITH = "AFFILIATED_WITH"


class VerificationStatus(str, Enum):
    CORROBORATED = "CORROBORATED"
    PARTIALLY_CORROBORATED = "PARTIALLY_CORROBORATED"
    ENTITY_SUPPLIED_ONLY = "ENTITY_SUPPLIED_ONLY"
    REFERENCED_SECONDARY = "REFERENCED_SECONDARY"
    UNREFERENCED = "UNREFERENCED"


RELATIONSHIP_DIRECTION_DOCS: dict[RelationshipType, str] = {
    RelationshipType.DIRECT_ACCOUNTING_PARENT: "source (child) -> target (direct accounting consolidating parent)",
    RelationshipType.ULTIMATE_ACCOUNTING_PARENT: "source (child) -> target (ultimate accounting consolidating parent)",
    RelationshipType.BRANCH_OF: "source (branch) -> target (head-office legal entity)",
    RelationshipType.SUBSIDIARY_OF: "source (subsidiary) -> target (parent organization)",
    RelationshipType.OWNED_BY: "source (owned entity) -> target (owner entity)",
    RelationshipType.BRAND_OWNED_BY: "source (brand) -> target (owning organization)",
    RelationshipType.INVESTED_IN: "source (investor) -> target (investee)",
    RelationshipType.AFFILIATED_WITH: "source <-> target (symmetric affiliation; ordered deterministically)",
}


def _require_non_empty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Field '{field_name}' must be a non-empty string.")
    return value.strip()


@dataclass
class Entity:
    """Canonical organization, branch, or brand node independent of LEI."""

    entity_id: str
    canonical_name: str
    entity_type: EntityType
    jurisdiction: str | None = None
    country: str | None = None
    entity_status: str | None = None
    registration_status: str | None = None
    legal_form: str | None = None
    industry: str | None = None
    official_website: str | None = None
    created_at_utc: str = field(default_factory=utc_now_iso)
    updated_at_utc: str = field(default_factory=utc_now_iso)

    def __post_init__(self) -> None:
        self.entity_id = _require_non_empty(self.entity_id, "entity_id")
        self.canonical_name = _require_non_empty(self.canonical_name, "canonical_name")
        if not isinstance(self.entity_type, EntityType):
            self.entity_type = EntityType(self.entity_type)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["entity_type"] = self.entity_type.value
        return data


@dataclass
class EntityIdentifier:
    """External registry or source identifier attached to an Entity."""

    identifier_id: str
    entity_id: str
    scheme: IdentifierScheme
    value: str
    authority: str | None = None
    is_primary: bool = False
    evidence_ids: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.identifier_id = _require_non_empty(self.identifier_id, "identifier_id")
        self.entity_id = _require_non_empty(self.entity_id, "entity_id")
        self.value = _require_non_empty(self.value, "value")
        if not isinstance(self.scheme, IdentifierScheme):
            self.scheme = IdentifierScheme(self.scheme)
        if self.scheme == IdentifierScheme.LEI:
            validate_lei(self.value)
        if self.scheme == IdentifierScheme.WIKIDATA_QID and not _QID_RE.fullmatch(self.value):
            raise ValueError(f"Invalid Wikidata QID format: {self.value!r}")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["scheme"] = self.scheme.value
        return data


@dataclass
class EntityAlias:
    """Alternative or localized name associated with an Entity."""

    alias_id: str
    entity_id: str
    alias_name: str
    normalized_name: str
    alias_type: AliasType
    language: str | None = None
    source_system: str = "GLEIF"

    def __post_init__(self) -> None:
        self.alias_id = _require_non_empty(self.alias_id, "alias_id")
        self.entity_id = _require_non_empty(self.entity_id, "entity_id")
        self.alias_name = _require_non_empty(self.alias_name, "alias_name")
        self.normalized_name = _require_non_empty(self.normalized_name, "normalized_name")
        if not isinstance(self.alias_type, AliasType):
            self.alias_type = AliasType(self.alias_type)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["alias_type"] = self.alias_type.value
        return data


@dataclass
class Relationship:
    """Directed canonical relationship edge between two Entity nodes."""

    relationship_id: str
    source_entity_id: str
    target_entity_id: str
    relationship_type: RelationshipType
    relationship_basis: str
    relationship_status: str
    retrieval_timestamp: str
    registration_status: str | None = None
    ownership_percentage: float | None = None
    validity_start: str | None = None
    validity_end: str | None = None
    accounting_period_start: str | None = None
    accounting_period_end: str | None = None
    evidence_ids: list[str] = field(default_factory=list)
    verification_status: VerificationStatus = VerificationStatus.ENTITY_SUPPLIED_ONLY

    def __post_init__(self) -> None:
        self.relationship_id = _require_non_empty(self.relationship_id, "relationship_id")
        self.source_entity_id = _require_non_empty(self.source_entity_id, "source_entity_id")
        self.target_entity_id = _require_non_empty(self.target_entity_id, "target_entity_id")
        self.relationship_basis = _require_non_empty(self.relationship_basis, "relationship_basis")
        self.relationship_status = _require_non_empty(self.relationship_status, "relationship_status")
        self.retrieval_timestamp = _require_non_empty(self.retrieval_timestamp, "retrieval_timestamp")
        if not isinstance(self.relationship_type, RelationshipType):
            self.relationship_type = RelationshipType(self.relationship_type)
        if not isinstance(self.verification_status, VerificationStatus):
            self.verification_status = VerificationStatus(self.verification_status)
        if self.source_entity_id == self.target_entity_id:
            raise ValueError("Self-referential relationship is invalid.")
        if self.ownership_percentage is not None:
            if not (0.0 <= float(self.ownership_percentage) <= 100.0):
                raise ValueError(f"ownership_percentage out of range [0, 100]: {self.ownership_percentage}")
            self.ownership_percentage = float(self.ownership_percentage)
        if not self.evidence_ids:
            raise ValueError("Relationship must reference at least one SourceEvidence identifier.")

    def add_evidence(self, evidence_id: str) -> None:
        """Attach an additional SourceEvidence ID without duplicating entries."""
        eid = _require_non_empty(evidence_id, "evidence_id")
        if eid not in self.evidence_ids:
            self.evidence_ids.append(eid)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["relationship_type"] = self.relationship_type.value
        data["verification_status"] = self.verification_status.value
        return data


@dataclass
class SourceEvidence:
    """Immutable provenance record backing one or more canonical entities/edges."""

    evidence_id: str
    source_system: str
    source_record_id: str
    source_url: str
    ingestion_run_id: str
    retrieval_timestamp: str
    corroboration_level: str | None = None
    corroboration_documents: str | None = None
    statement_rank: str | None = None
    qualifiers: dict[str, Any] = field(default_factory=dict)
    references: list[dict[str, Any]] = field(default_factory=list)
    raw_payload_path: str | None = None
    notes: str | None = None

    def __post_init__(self) -> None:
        self.evidence_id = _require_non_empty(self.evidence_id, "evidence_id")
        self.source_system = _require_non_empty(self.source_system, "source_system")
        self.source_record_id = _require_non_empty(self.source_record_id, "source_record_id")
        self.source_url = _require_non_empty(self.source_url, "source_url")
        self.ingestion_run_id = _require_non_empty(self.ingestion_run_id, "ingestion_run_id")
        self.retrieval_timestamp = _require_non_empty(self.retrieval_timestamp, "retrieval_timestamp")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReportingException:
    """Isolated record of a Level 2 reporting exception (never a graph edge)."""

    exception_id: str
    entity_id: str
    source_category: str
    source_reason: str
    source_url: str
    ingestion_run_id: str
    retrieval_timestamp: str
    lei: str | None = None
    reference: str | None = None
    notes: str | None = None

    def __post_init__(self) -> None:
        self.exception_id = _require_non_empty(self.exception_id, "exception_id")
        self.entity_id = _require_non_empty(self.entity_id, "entity_id")
        self.source_category = _require_non_empty(self.source_category, "source_category")
        self.source_reason = _require_non_empty(self.source_reason, "source_reason")
        self.source_url = _require_non_empty(self.source_url, "source_url")
        self.ingestion_run_id = _require_non_empty(self.ingestion_run_id, "ingestion_run_id")
        self.retrieval_timestamp = _require_non_empty(self.retrieval_timestamp, "retrieval_timestamp")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class IngestionRun:
    """Reproducible metadata and execution counters for an ingestion run."""

    run_id: str
    source_system: str
    started_at_utc: str = field(default_factory=utc_now_iso)
    finished_at_utc: str | None = None
    parameters: dict[str, Any] = field(default_factory=dict)
    requests_attempted: int = 0
    requests_succeeded: int = 0
    cache_hits: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    records_ingested: dict[str, int] = field(default_factory=dict)
    status: str = "RUNNING"

    def __post_init__(self) -> None:
        self.run_id = _require_non_empty(self.run_id, "run_id")
        self.source_system = _require_non_empty(self.source_system, "source_system")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RelationshipObservation:
    """Immutable, append-only historical observation of a logical Relationship."""

    observation_id: str
    relationship_id: str
    source_record_id: str
    source_status: str
    retrieval_timestamp: str
    ingestion_run_id: str
    accounting_period_start: str | None = None
    accounting_period_end: str | None = None
    validity_start: str | None = None
    validity_end: str | None = None
    ownership_percentage: float | None = None
    evidence_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_non_empty(self.observation_id, "observation_id")
        _require_non_empty(self.relationship_id, "relationship_id")
        _require_non_empty(self.source_record_id, "source_record_id")
        _require_non_empty(self.source_status, "source_status")
        _require_non_empty(self.retrieval_timestamp, "retrieval_timestamp")
        _require_non_empty(self.ingestion_run_id, "ingestion_run_id")
        if self.ownership_percentage is not None and not (0.0 <= float(self.ownership_percentage) <= 100.0):
            raise ValueError(f"ownership_percentage out of range [0, 100]: {self.ownership_percentage}")
        if not self.evidence_ids:
            raise ValueError("RelationshipObservation must reference at least one SourceEvidence ID.")

    @classmethod
    def make_id(
        cls,
        relationship_id: str,
        source_record_id: str,
        source_status: str,
        retrieval_timestamp: str,
        accounting_period_start: str | None = None,
        accounting_period_end: str | None = None,
        validity_start: str | None = None,
        validity_end: str | None = None,
        ownership_percentage: float | None = None,
    ) -> str:
        """Derive deterministic observation_id from semantic observation attributes."""
        return make_stable_id(
            "obs",
            relationship_id,
            source_record_id,
            source_status,
            retrieval_timestamp,
            accounting_period_start or "",
            accounting_period_end or "",
            validity_start or "",
            validity_end or "",
            "" if ownership_percentage is None else f"{float(ownership_percentage):.4f}",
        )

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["evidence_ids"] = list(self.evidence_ids)
        return d


@dataclass(frozen=True)
class CandidateObservation:
    """Typed secondary-source candidate observation kept separate from corporate edges.

    Used for Wikidata P749/P355/P127 statements whose organizational meaning
    (conglomerate brand vs legal subsidiary) or corroboration is unverified.
    """

    candidate_id: str
    source_system: str
    source_property: str
    subject_id: str
    target_id: str
    target_label: str
    proposed_relationship_type: str
    statement_rank: str
    promotion_status: str
    retrieval_timestamp: str
    source_url: str
    qualifiers: dict[str, Any] = field(default_factory=dict)
    references: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        _require_non_empty(self.candidate_id, "candidate_id")
        _require_non_empty(self.source_system, "source_system")
        _require_non_empty(self.source_property, "source_property")
        _require_non_empty(self.subject_id, "subject_id")
        _require_non_empty(self.target_id, "target_id")
        _require_non_empty(self.promotion_status, "promotion_status")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EntityRedirect:
    """Immutable identity-mapping redirect when separate entities are later confirmed identical."""

    redirect_id: str
    from_entity_id: str
    to_entity_id: str
    reason: str
    created_at_utc: str = field(default_factory=utc_now_iso)
    evidence_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_non_empty(self.redirect_id, "redirect_id")
        _require_non_empty(self.from_entity_id, "from_entity_id")
        _require_non_empty(self.to_entity_id, "to_entity_id")
        _require_non_empty(self.reason, "reason")
        if self.from_entity_id == self.to_entity_id:
            raise ValueError("Self-redirect is invalid.")

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["evidence_ids"] = list(self.evidence_ids)
        return d
