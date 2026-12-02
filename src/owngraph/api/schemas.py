"""Typed Pydantic v2 response schemas for the OwnGraph read-only API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class HealthResponse(BaseModel):
    status: str
    database: str
    detail: str | None = None


class StatsResponse(BaseModel):
    node_counts_by_label: dict[str, int]
    corporate_relationship_counts_by_type: dict[str, int]
    metadata_link_counts_by_type: dict[str, int]
    total_entities: int
    total_corporate_relationships: int
    total_reporting_exceptions: int


class IdentifierSummary(BaseModel):
    scheme: str
    value: str
    authority: str | None = None


class IdentifierDetail(IdentifierSummary):
    identifier_id: str
    is_primary: bool = False


class AliasDetail(BaseModel):
    alias_id: str
    alias_name: str
    alias_type: str
    language: str | None = None
    source_system: str


class ReportingExceptionDetail(BaseModel):
    exception_id: str
    source_category: str
    source_reason: str
    reference: str | None = None
    source_url: str
    retrieval_timestamp: str


class EntitySearchHit(BaseModel):
    entity_id: str
    canonical_name: str
    entity_type: str | None = None
    jurisdiction: str | None = None
    country: str | None = None
    entity_status: str | None = None
    registration_status: str | None = None
    match_reason: str
    identifiers: list[IdentifierSummary] = Field(default_factory=list)


class EntitySearchResponse(BaseModel):
    query: str
    total: int
    limit: int
    offset: int
    ambiguous: bool
    ambiguity_reason: str = "NONE"
    items: list[EntitySearchHit]


class EntityProfileResponse(BaseModel):
    entity_id: str
    canonical_name: str
    entity_type: str | None = None
    jurisdiction: str | None = None
    country: str | None = None
    entity_status: str | None = None
    registration_status: str | None = None
    legal_form: str | None = None
    industry: str | None = None
    official_website: str | None = None
    created_at_utc: str | None = None
    updated_at_utc: str | None = None
    identifiers: list[IdentifierDetail] = Field(default_factory=list)
    aliases: list[AliasDetail] = Field(default_factory=list)
    reporting_exceptions: list[ReportingExceptionDetail] = Field(default_factory=list)


class CorporateEdgeResponse(BaseModel):
    relationship_id: str
    relationship_type: str
    source_entity_id: str
    source_entity_name: str
    target_entity_id: str
    target_entity_name: str
    relationship_basis: str | None = None
    relationship_status: str | None = None
    registration_status: str | None = None
    verification_status: str | None = None
    ownership_percentage: float | None = None
    ownership_percentage_display: str = "unknown"
    validity_start: str | None = None
    validity_end: str | None = None
    accounting_period_start: str | None = None
    accounting_period_end: str | None = None
    retrieval_timestamp: str | None = None
    evidence_count: int = 0


class EntityRelationshipsResponse(BaseModel):
    entity_id: str
    total: int
    limit: int
    offset: int
    items: list[CorporateEdgeResponse]


class GraphNodeResponse(BaseModel):
    entity_id: str
    canonical_name: str
    entity_type: str | None = None
    jurisdiction: str | None = None
    country: str | None = None
    entity_status: str | None = None
    registration_status: str | None = None


class CorporateGraphResponse(BaseModel):
    center_entity_id: str
    depth: int
    max_nodes: int
    max_edges: int
    node_count: int
    edge_count: int
    truncated: bool = False
    nodes_truncated: bool = False
    edges_truncated: bool = False
    nodes: list[GraphNodeResponse]
    edges: list[CorporateEdgeResponse]


class ObservationDetail(BaseModel):
    observation_id: str
    source_record_id: str
    source_status: str
    retrieval_timestamp: str
    ingestion_run_id: str
    accounting_period_start: str | None = None
    accounting_period_end: str | None = None
    validity_start: str | None = None
    validity_end: str | None = None
    ownership_percentage: float | None = None


class EvidenceDetail(BaseModel):
    evidence_id: str
    source_system: str
    source_record_id: str
    source_url: str
    ingestion_run_id: str
    retrieval_timestamp: str
    corroboration_level: str | None = None
    corroboration_documents: str | None = None
    notes: str | None = None


class RelationshipEvidenceResponse(BaseModel):
    relationship: CorporateEdgeResponse
    observations: list[ObservationDetail]
    evidence: list[EvidenceDetail]
