"""Parameterized, read-only Neo4j repository for OwnGraph corporate intelligence."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from neo4j import Driver, Query

from owngraph.database.importer import query_database_counts
from owngraph.models import RelationshipType
from owngraph.resolution import normalize_name_ampersand

CORPORATE_REL_UNION = "|".join(rt.value for rt in RelationshipType)
DEFAULT_MAX_PAGE_SIZE = 100
DEFAULT_MAX_GRAPH_NODES = 100
DEFAULT_MAX_GRAPH_EDGES = 200
DEFAULT_QUERY_TIMEOUT = 10.0


class InvalidQueryError(ValueError):
    """Raised when a client-supplied query parameter fails validation."""


def _clamp_pagination(limit: int, offset: int, max_limit: int = DEFAULT_MAX_PAGE_SIZE) -> tuple[int, int]:
    safe_limit = max(1, min(int(limit), max_limit))
    safe_offset = max(0, int(offset))
    return safe_limit, safe_offset


def _format_edge(rel_props: dict[str, Any], rel_type: str, src_id: str, src_name: str, dst_id: str, dst_name: str) -> dict[str, Any]:
    pct = rel_props.get("ownership_percentage")
    return {
        "relationship_id": rel_props.get("relationship_id"),
        "relationship_type": rel_type,
        "source_entity_id": src_id,
        "source_entity_name": src_name,
        "target_entity_id": dst_id,
        "target_entity_name": dst_name,
        "relationship_basis": rel_props.get("relationship_basis"),
        "relationship_status": rel_props.get("relationship_status"),
        "registration_status": rel_props.get("registration_status"),
        "verification_status": rel_props.get("verification_status"),
        "ownership_percentage": pct,
        "ownership_percentage_display": "unknown" if pct is None else f"{pct}%",
        "validity_start": rel_props.get("validity_start"),
        "validity_end": rel_props.get("validity_end"),
        "accounting_period_start": rel_props.get("accounting_period_start"),
        "accounting_period_end": rel_props.get("accounting_period_end"),
        "retrieval_timestamp": rel_props.get("retrieval_timestamp"),
        "evidence_count": rel_props.get("evidence_count", len(rel_props.get("evidence_ids") or [])),
    }


class Neo4jGraphRepository:
    """Read-only parameterized Cypher repository backed by Neo4j."""

    def __init__(self, driver: Driver, database: str = "neo4j", query_timeout: float = DEFAULT_QUERY_TIMEOUT) -> None:
        self.driver = driver
        self.database = database
        self.query_timeout = query_timeout

    def get_database_stats(self) -> dict[str, Any]:
        node_counts, corp_counts, meta_counts = query_database_counts(self.driver, self.database)
        return {
            "node_counts_by_label": node_counts,
            "corporate_relationship_counts_by_type": corp_counts,
            "metadata_link_counts_by_type": meta_counts,
            "total_entities": node_counts.get("Entity", 0),
            "total_corporate_relationships": sum(corp_counts.values()),
            "total_reporting_exceptions": node_counts.get("ReportingException", 0),
        }

    def search_entities(
        self,
        query: str,
        jurisdiction: str | None = None,
        entity_type: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        cleaned = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", query or "")).strip()
        if not cleaned:
            raise InvalidQueryError("Search query must be non-empty.")
        norm_q = normalize_name_ampersand(cleaned)
        upper_q = cleaned.upper()
        safe_limit, safe_offset = _clamp_pagination(limit, offset)
        jur_filter = jurisdiction.strip().upper() if jurisdiction and jurisdiction.strip() else None
        type_filter = entity_type.strip().upper() if entity_type and entity_type.strip() else None

        cypher = """
        MATCH (e:Entity)
        WHERE ($jurisdiction IS NULL OR toUpper(coalesce(e.jurisdiction, '')) = $jurisdiction)
          AND ($entity_type IS NULL OR toUpper(coalesce(e.entity_type, '')) = $entity_type)
        OPTIONAL MATCH (e)-[:HAS_IDENTIFIER]->(i:EntityIdentifier)
        OPTIONAL MATCH (e)-[:HAS_ALIAS]->(a:EntityAlias)
        WITH e,
             collect(DISTINCT {scheme: i.scheme, value: i.value, authority: i.authority}) AS identifiers,
             any(x IN collect(DISTINCT toUpper(i.value)) WHERE x = $upper_q) AS exact_id_hit,
             (e.normalized_name = $norm_q) AS exact_name_hit,
             any(an IN collect(DISTINCT a.normalized_name) WHERE an = $norm_q) AS exact_alias_hit,
             (e.normalized_name CONTAINS $norm_q OR any(an IN collect(DISTINCT a.normalized_name) WHERE an CONTAINS $norm_q)) AS partial_hit
        WHERE exact_id_hit OR exact_name_hit OR exact_alias_hit OR partial_hit
        WITH e, identifiers,
             CASE
               WHEN exact_id_hit THEN 'EXACT_IDENTIFIER'
               WHEN exact_name_hit THEN 'EXACT_NORMALIZED_NAME'
               WHEN exact_alias_hit THEN 'EXACT_ALIAS'
               ELSE 'PARTIAL_NAME'
             END AS match_reason,
             CASE
               WHEN exact_id_hit THEN 1
               WHEN exact_name_hit THEN 2
               WHEN exact_alias_hit THEN 3
               ELSE 4
             END AS rank_order
        ORDER BY rank_order ASC, e.canonical_name ASC, e.entity_id ASC
        WITH collect({
          entity_id: e.entity_id,
          canonical_name: e.canonical_name,
          entity_type: e.entity_type,
          jurisdiction: e.jurisdiction,
          country: e.country,
          entity_status: e.entity_status,
          registration_status: e.registration_status,
          match_reason: match_reason,
          identifiers: [id IN identifiers WHERE id.value IS NOT NULL]
        }) AS all_items
        RETURN size(all_items) AS total,
               size([x IN all_items WHERE x.match_reason = 'EXACT_IDENTIFIER']) AS exact_id_count,
               size([x IN all_items WHERE x.match_reason IN ['EXACT_NORMALIZED_NAME', 'EXACT_ALIAS']]) AS exact_name_or_alias_count,
               all_items[$offset .. $offset + $limit] AS items
        """
        with self.driver.session(database=self.database) as session:
            rec = session.run(
                Query(cypher, timeout=self.query_timeout),
                norm_q=norm_q,
                upper_q=upper_q,
                jurisdiction=jur_filter,
                entity_type=type_filter,
                offset=safe_offset,
                limit=safe_limit,
            ).single()

        total = int(rec["total"]) if rec else 0
        exact_id_count = int(rec.get("exact_id_count", 0)) if rec else 0
        exact_name_or_alias_count = int(rec.get("exact_name_or_alias_count", 0)) if rec else 0
        items = list(rec["items"]) if rec and rec["items"] else []

        # Compute pagination-independent ambiguity from the complete matched candidate set.
        if exact_id_count == 1:
            ambiguous = False
            ambiguity_reason = "UNIQUE_EXACT_IDENTIFIER"
        elif exact_id_count > 1:
            ambiguous = True
            ambiguity_reason = "MULTIPLE_EXACT_IDENTIFIER_MATCHES"
        elif exact_name_or_alias_count == 1:
            ambiguous = False
            ambiguity_reason = "UNIQUE_EXACT_NAME_OR_ALIAS"
        elif exact_name_or_alias_count > 1:
            ambiguous = True
            ambiguity_reason = "MULTIPLE_EXACT_NAME_OR_ALIAS_MATCHES"
        elif total == 0:
            ambiguous = False
            ambiguity_reason = "NO_MATCHES"
        else:
            ambiguous = False
            ambiguity_reason = "BROAD_PARTIAL_MATCHES"

        return {
            "query": cleaned,
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "ambiguous": ambiguous,
            "ambiguity_reason": ambiguity_reason,
            "items": items,
        }

    def get_entity_profile(self, entity_id: str) -> dict[str, Any] | None:
        cypher = """
        MATCH (e:Entity {entity_id: $entity_id})
        OPTIONAL MATCH (e)-[:HAS_IDENTIFIER]->(i:EntityIdentifier)
        OPTIONAL MATCH (e)-[:HAS_ALIAS]->(a:EntityAlias)
        OPTIONAL MATCH (e)-[:HAS_REPORTING_EXCEPTION]->(ex:ReportingException)
        RETURN e,
               collect(DISTINCT {
                 identifier_id: i.identifier_id,
                 scheme: i.scheme,
                 value: i.value,
                 authority: i.authority,
                 is_primary: i.is_primary
               }) AS identifiers,
               collect(DISTINCT {
                 alias_id: a.alias_id,
                 alias_name: a.alias_name,
                 alias_type: a.alias_type,
                 language: a.language,
                 source_system: a.source_system
               }) AS aliases,
               collect(DISTINCT {
                 exception_id: ex.exception_id,
                 source_category: ex.source_category,
                 source_reason: ex.source_reason,
                 reference: ex.reference,
                 source_url: ex.source_url,
                 retrieval_timestamp: ex.retrieval_timestamp
               }) AS reporting_exceptions
        """
        with self.driver.session(database=self.database) as session:
            rec = session.run(cypher, entity_id=entity_id).single()
        if not rec or not rec["e"]:
            return None
        e = dict(rec["e"])
        return {
            "entity_id": e["entity_id"],
            "canonical_name": e["canonical_name"],
            "entity_type": e.get("entity_type"),
            "jurisdiction": e.get("jurisdiction"),
            "country": e.get("country"),
            "entity_status": e.get("entity_status"),
            "registration_status": e.get("registration_status"),
            "legal_form": e.get("legal_form"),
            "industry": e.get("industry"),
            "official_website": e.get("official_website"),
            "created_at_utc": e.get("created_at_utc"),
            "updated_at_utc": e.get("updated_at_utc"),
            "identifiers": [x for x in rec["identifiers"] if x.get("identifier_id")],
            "aliases": [x for x in rec["aliases"] if x.get("alias_id")],
            "reporting_exceptions": [x for x in rec["reporting_exceptions"] if x.get("exception_id")],
        }

    def get_entity_relationships(
        self,
        entity_id: str,
        relationship_type: str | None = None,
        direction: str = "all",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any] | None:
        safe_limit, safe_offset = _clamp_pagination(limit, offset)
        if relationship_type is not None:
            # Validate strictly against closed RelationshipType enum.
            rt = RelationshipType(relationship_type)
            rel_filter = rt.value
        else:
            rel_filter = CORPORATE_REL_UNION

        if direction not in ("all", "outgoing", "incoming"):
            raise InvalidQueryError("direction must be 'all', 'outgoing', or 'incoming'.")

        with self.driver.session(database=self.database) as session:
            exists = session.run("MATCH (e:Entity {entity_id: $id}) RETURN e.entity_id AS id", id=entity_id).single()
            if not exists:
                return None

            if direction == "outgoing":
                pattern = f"MATCH (src:Entity {{entity_id: $entity_id}})-[r:{rel_filter}]->(dst:Entity)"
            elif direction == "incoming":
                pattern = f"MATCH (src:Entity)-[r:{rel_filter}]->(dst:Entity {{entity_id: $entity_id}})"
            else:
                pattern = (
                    f"MATCH (e:Entity {{entity_id: $entity_id}})-[r:{rel_filter}]-(other:Entity) "
                    "WITH startNode(r) AS src, endNode(r) AS dst, r"
                )

            cypher = f"""
            {pattern}
            WITH DISTINCT r, src, dst
            ORDER BY type(r) ASC, r.relationship_id ASC
            WITH collect({{
              props: properties(r),
              rel_type: type(r),
              src_id: src.entity_id,
              src_name: src.canonical_name,
              dst_id: dst.entity_id,
              dst_name: dst.canonical_name
            }}) AS all_edges
            RETURN size(all_edges) AS total,
                   all_edges[$offset .. $offset + $limit] AS items
            """
            rec = session.run(cypher, entity_id=entity_id, offset=safe_offset, limit=safe_limit).single()

        total = int(rec["total"]) if rec else 0
        raw_items = list(rec["items"]) if rec and rec["items"] else []
        items = [
            _format_edge(it["props"], it["rel_type"], it["src_id"], it["src_name"], it["dst_id"], it["dst_name"])
            for it in raw_items
        ]
        return {
            "entity_id": entity_id,
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "items": items,
        }

    def get_direct_parents(self, entity_id: str, limit: int = 50, offset: int = 0) -> dict[str, Any] | None:
        return self.get_entity_relationships(
            entity_id, relationship_type=RelationshipType.DIRECT_ACCOUNTING_PARENT.value, direction="outgoing", limit=limit, offset=offset
        )

    def get_ultimate_parents(self, entity_id: str, limit: int = 50, offset: int = 0) -> dict[str, Any] | None:
        return self.get_entity_relationships(
            entity_id, relationship_type=RelationshipType.ULTIMATE_ACCOUNTING_PARENT.value, direction="outgoing", limit=limit, offset=offset
        )

    def get_direct_children(self, entity_id: str, limit: int = 50, offset: int = 0) -> dict[str, Any] | None:
        return self.get_entity_relationships(
            entity_id, relationship_type=RelationshipType.DIRECT_ACCOUNTING_PARENT.value, direction="incoming", limit=limit, offset=offset
        )

    def get_branch_relationships(self, entity_id: str, limit: int = 50, offset: int = 0) -> dict[str, Any] | None:
        return self.get_entity_relationships(
            entity_id, relationship_type=RelationshipType.BRANCH_OF.value, direction="all", limit=limit, offset=offset
        )

    def get_reporting_exceptions(self, entity_id: str) -> list[dict[str, Any]] | None:
        profile = self.get_entity_profile(entity_id)
        if profile is None:
            return None
        return profile["reporting_exceptions"]

    def get_relationship_evidence(self, relationship_id: str) -> dict[str, Any] | None:
        cypher = f"""
        MATCH (src:Entity)-[r:{CORPORATE_REL_UNION} {{relationship_id: $relationship_id}}]->(dst:Entity)
        OPTIONAL MATCH (o:RelationshipObservation {{relationship_id: $relationship_id}})
        OPTIONAL MATCH (o)-[:SUPPORTED_BY]->(ev:SourceEvidence)
        RETURN r, type(r) AS rel_type,
               src.entity_id AS src_id, src.canonical_name AS src_name,
               dst.entity_id AS dst_id, dst.canonical_name AS dst_name,
               collect(DISTINCT {{
                 observation_id: o.observation_id,
                 source_record_id: o.source_record_id,
                 source_status: o.source_status,
                 retrieval_timestamp: o.retrieval_timestamp,
                 ingestion_run_id: o.ingestion_run_id,
                 accounting_period_start: o.accounting_period_start,
                 accounting_period_end: o.accounting_period_end,
                 validity_start: o.validity_start,
                 validity_end: o.validity_end,
                 ownership_percentage: o.ownership_percentage
               }}) AS observations,
               collect(DISTINCT {{
                 evidence_id: ev.evidence_id,
                 source_system: ev.source_system,
                 source_record_id: ev.source_record_id,
                 source_url: ev.source_url,
                 ingestion_run_id: ev.ingestion_run_id,
                 retrieval_timestamp: ev.retrieval_timestamp,
                 corroboration_level: ev.corroboration_level,
                 corroboration_documents: ev.corroboration_documents,
                 notes: ev.notes
               }}) AS evidence
        """
        with self.driver.session(database=self.database) as session:
            rec = session.run(cypher, relationship_id=relationship_id).single()
        if not rec or not rec["r"]:
            return None
        edge = _format_edge(
            dict(rec["r"]), rec["rel_type"], rec["src_id"], rec["src_name"], rec["dst_id"], rec["dst_name"]
        )
        observations = sorted(
            [o for o in rec["observations"] if o.get("observation_id")],
            key=lambda x: (x.get("retrieval_timestamp") or "", x.get("observation_id") or ""),
        )
        evidence = sorted(
            [ev for ev in rec["evidence"] if ev.get("evidence_id")],
            key=lambda x: (x.get("retrieval_timestamp") or "", x.get("evidence_id") or ""),
        )
        return {
            "relationship": edge,
            "observations": observations,
            "evidence": evidence,
        }

    def get_corporate_neighborhood(
        self,
        entity_id: str,
        depth: int = 1,
        max_nodes: int = DEFAULT_MAX_GRAPH_NODES,
        max_edges: int = DEFAULT_MAX_GRAPH_EDGES,
    ) -> dict[str, Any] | None:
        if depth not in (1, 2):
            raise InvalidQueryError("depth must be 1 or 2.")
        safe_nodes = max(1, min(int(max_nodes), 200))
        safe_edges = max(1, min(int(max_edges), 500))

        root_cypher = """
        MATCH (n:Entity {entity_id: $entity_id})
        RETURN {
          entity_id: n.entity_id,
          canonical_name: n.canonical_name,
          entity_type: n.entity_type,
          jurisdiction: n.jurisdiction,
          country: n.country,
          entity_status: n.entity_status,
          registration_status: n.registration_status
        } AS node
        """
        # Build explicit Cypher strings cleanly.
        hop_cypher = f"""
        MATCH (u:Entity)-[:{CORPORATE_REL_UNION}]-(v:Entity)
        WHERE u.entity_id IN $frontier
          AND NOT v.entity_id IN $visited
        WITH DISTINCT v
        ORDER BY v.entity_id ASC
        LIMIT $limit_plus_one
        RETURN {{
          entity_id: v.entity_id,
          canonical_name: v.canonical_name,
          entity_type: v.entity_type,
          jurisdiction: v.jurisdiction,
          country: v.country,
          entity_status: v.entity_status,
          registration_status: v.registration_status
        }} AS node
        """
        edges_cypher = f"""
        MATCH (src:Entity)-[r:{CORPORATE_REL_UNION}]->(dst:Entity)
        WHERE src.entity_id IN $selected_ids
          AND dst.entity_id IN $selected_ids
        WITH r, src, dst
        ORDER BY type(r) ASC, r.relationship_id ASC
        LIMIT $limit_plus_one
        RETURN properties(r) AS props,
               type(r) AS rel_type,
               src.entity_id AS src_id,
               src.canonical_name AS src_name,
               dst.entity_id AS dst_id,
               dst.canonical_name AS dst_name
        """

        nodes_truncated = False
        edges_truncated = False

        with self.driver.session(database=self.database) as session:
            root_rec = session.run(Query(root_cypher, timeout=self.query_timeout), entity_id=entity_id).single()
            if not root_rec or not root_rec["node"]:
                return None

            root_node = dict(root_rec["node"])
            selected_by_id: dict[str, dict[str, Any]] = {entity_id: root_node}
            frontier: list[str] = [entity_id]

            for _ in range(depth):
                if not frontier:
                    break
                remaining = safe_nodes - len(selected_by_id)
                if remaining <= 0:
                    # Check if any unvisited corporate neighbor exists beyond max_nodes.
                    probe = session.run(
                        Query(hop_cypher, timeout=self.query_timeout),
                        frontier=frontier,
                        visited=list(selected_by_id.keys()),
                        limit_plus_one=1,
                    ).single()
                    if probe:
                        nodes_truncated = True
                        edges_truncated = True
                    break

                hop_rows = list(
                    session.run(
                        Query(hop_cypher, timeout=self.query_timeout),
                        frontier=frontier,
                        visited=list(selected_by_id.keys()),
                        limit_plus_one=remaining + 1,
                    )
                )
                if len(hop_rows) > remaining:
                    nodes_truncated = True
                    hop_rows = hop_rows[:remaining]

                next_frontier: list[str] = []
                for row in hop_rows:
                    node_dict = dict(row["node"])
                    nid = node_dict["entity_id"]
                    if nid not in selected_by_id:
                        selected_by_id[nid] = node_dict
                        next_frontier.append(nid)
                frontier = next_frontier

            if safe_nodes == 1:
                edges: list[dict[str, Any]] = []
            else:
                edge_rows = list(
                    session.run(
                        Query(edges_cypher, timeout=self.query_timeout),
                        selected_ids=list(selected_by_id.keys()),
                        limit_plus_one=safe_edges + 1,
                    )
                )
                if len(edge_rows) > safe_edges:
                    edges_truncated = True
                    edge_rows = edge_rows[:safe_edges]
                edges = [
                    _format_edge(
                        row["props"],
                        row["rel_type"],
                        row["src_id"],
                        row["src_name"],
                        row["dst_id"],
                        row["dst_name"],
                    )
                    for row in edge_rows
                ]

        nodes = sorted(selected_by_id.values(), key=lambda x: x["entity_id"])
        return {
            "center_entity_id": entity_id,
            "depth": depth,
            "max_nodes": safe_nodes,
            "max_edges": safe_edges,
            "node_count": len(nodes),
            "edge_count": len(edges),
            "truncated": nodes_truncated or edges_truncated,
            "nodes_truncated": nodes_truncated,
            "edges_truncated": edges_truncated,
            "nodes": nodes,
            "edges": edges,
        }
