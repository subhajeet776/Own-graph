"""Idempotent Neo4j 5 Community Edition constraints and indexes."""

from __future__ import annotations

from neo4j import Driver

from owngraph.models import RelationshipType

CONSTRAINT_STATEMENTS: list[str] = [
    "CREATE CONSTRAINT uniq_entity_id IF NOT EXISTS FOR (e:Entity) REQUIRE e.entity_id IS UNIQUE",
    "CREATE CONSTRAINT uniq_identifier_id IF NOT EXISTS FOR (i:EntityIdentifier) REQUIRE i.identifier_id IS UNIQUE",
    "CREATE CONSTRAINT uniq_alias_id IF NOT EXISTS FOR (a:EntityAlias) REQUIRE a.alias_id IS UNIQUE",
    "CREATE CONSTRAINT uniq_observation_id IF NOT EXISTS FOR (o:RelationshipObservation) REQUIRE o.observation_id IS UNIQUE",
    "CREATE CONSTRAINT uniq_evidence_id IF NOT EXISTS FOR (ev:SourceEvidence) REQUIRE ev.evidence_id IS UNIQUE",
    "CREATE CONSTRAINT uniq_run_id IF NOT EXISTS FOR (r:IngestionRun) REQUIRE r.run_id IS UNIQUE",
    "CREATE CONSTRAINT uniq_exception_id IF NOT EXISTS FOR (ex:ReportingException) REQUIRE ex.exception_id IS UNIQUE",
]

INDEX_STATEMENTS: list[str] = [
    "CREATE INDEX idx_entity_canonical_name IF NOT EXISTS FOR (e:Entity) ON (e.canonical_name)",
    "CREATE INDEX idx_entity_normalized_name IF NOT EXISTS FOR (e:Entity) ON (e.normalized_name)",
    "CREATE INDEX idx_entity_type IF NOT EXISTS FOR (e:Entity) ON (e.entity_type)",
    "CREATE INDEX idx_alias_normalized_name IF NOT EXISTS FOR (a:EntityAlias) ON (a.normalized_name)",
    "CREATE INDEX idx_identifier_scheme_value IF NOT EXISTS FOR (i:EntityIdentifier) ON (i.scheme, i.value)",
    "CREATE INDEX idx_identifier_value IF NOT EXISTS FOR (i:EntityIdentifier) ON (i.value)",
    "CREATE INDEX idx_observation_relationship_id IF NOT EXISTS FOR (o:RelationshipObservation) ON (o.relationship_id)",
] + [
    f"CREATE INDEX idx_rel_{rt.value.lower()}_id IF NOT EXISTS FOR ()-[r:{rt.value}]-() ON (r.relationship_id)"
    for rt in RelationshipType
]


def apply_schema(driver: Driver, database: str = "neo4j") -> dict[str, int]:
    """Create all Community Edition constraints and indexes idempotently."""
    constraints_applied = 0
    indexes_applied = 0
    with driver.session(database=database) as session:
        for stmt in CONSTRAINT_STATEMENTS:
            session.run(stmt).consume()
            constraints_applied += 1
        for stmt in INDEX_STATEMENTS:
            session.run(stmt).consume()
            indexes_applied += 1
    return {
        "constraints_applied": constraints_applied,
        "indexes_applied": indexes_applied,
    }
