"""Minimal read-only FastAPI service for OwnGraph."""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from contextlib import asynccontextmanager
from typing import AsyncIterator, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from neo4j import Driver
from neo4j.exceptions import Neo4jError, ServiceUnavailable

from owngraph.database import Neo4jSettings, check_connectivity, create_driver
from owngraph.models import RelationshipType
from owngraph.repositories import InvalidQueryError, Neo4jGraphRepository

from .schemas import (
    CorporateGraphResponse,
    EntityProfileResponse,
    EntityRelationshipsResponse,
    EntitySearchResponse,
    ErrorDetail,
    ErrorResponse,
    HealthResponse,
    RelationshipEvidenceResponse,
    StatsResponse,
)

logger = logging.getLogger(__name__)


def _parse_cors_origins() -> list[str]:
    raw = os.environ.get("OWNGRAPH_CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def create_app(settings: Neo4jSettings | None = None) -> FastAPI:
    """Create the read-only FastAPI application with Neo4j driver lifecycle."""
    resolved_settings = settings or Neo4jSettings.from_env()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        driver: Driver = create_driver(resolved_settings)
        application.state.neo4j_settings = resolved_settings
        application.state.neo4j_driver = driver
        try:
            yield
        finally:
            driver.close()

    application = FastAPI(
        title="OwnGraph Read-Only API",
        version="0.3.0",
        description="Read-only corporate intelligence knowledge graph query API.",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=_parse_cors_origins(),
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["Accept", "Content-Type"],
    )

    @application.exception_handler(HTTPException)
    async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        code_map = {
            404: "NOT_FOUND",
            422: "VALIDATION_ERROR",
            503: "SERVICE_UNAVAILABLE",
        }
        code = code_map.get(exc.status_code, "HTTP_ERROR")
        body = ErrorResponse(error=ErrorDetail(code=code, message=str(exc.detail)))
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @application.exception_handler(InvalidQueryError)
    async def invalid_query_handler(_: Request, exc: InvalidQueryError) -> JSONResponse:
        body = ErrorResponse(error=ErrorDetail(code="VALIDATION_ERROR", message=str(exc)))
        return JSONResponse(status_code=422, content=body.model_dump())

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled internal error in OwnGraph API: %s", type(exc).__name__)
        body = ErrorResponse(error=ErrorDetail(code="INTERNAL_SERVER_ERROR", message="Internal server error."))
        return JSONResponse(status_code=500, content=body.model_dump())

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        msg = "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors())
        body = ErrorResponse(error=ErrorDetail(code="VALIDATION_ERROR", message=msg))
        return JSONResponse(status_code=422, content=body.model_dump())

    @application.exception_handler(ServiceUnavailable)
    @application.exception_handler(OSError)
    async def db_unavailable_handler(_: Request, __: Exception) -> JSONResponse:
        body = ErrorResponse(error=ErrorDetail(code="DATABASE_UNAVAILABLE", message="Database connection failed."))
        return JSONResponse(status_code=503, content=body.model_dump())

    @application.exception_handler(Neo4jError)
    async def neo4j_error_handler(_: Request, exc: Neo4jError) -> JSONResponse:
        logger.error("Neo4j query error: %s", exc.code)
        body = ErrorResponse(error=ErrorDetail(code="DATABASE_ERROR", message="Database query could not be completed."))
        return JSONResponse(status_code=503, content=body.model_dump())

    def get_repo(request: Request) -> Neo4jGraphRepository:
        driver: Driver = request.app.state.neo4j_driver
        db_name: str = request.app.state.neo4j_settings.database
        return Neo4jGraphRepository(driver=driver, database=db_name)

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    def health(request: Request) -> JSONResponse | HealthResponse:
        driver: Driver = request.app.state.neo4j_driver
        db_name: str = request.app.state.neo4j_settings.database
        ok, err_detail = check_connectivity(driver, database=db_name)
        if not ok:
            payload = HealthResponse(status="degraded", database="unavailable", detail=err_detail)
            return JSONResponse(status_code=503, content=payload.model_dump())
        return HealthResponse(status="ok", database="connected")

    @application.get("/api/v1/stats", response_model=StatsResponse, tags=["stats"])
    def get_stats(repo: Neo4jGraphRepository = Depends(get_repo)) -> StatsResponse:
        return StatsResponse(**repo.get_database_stats())

    @application.get("/api/v1/entities/search", response_model=EntitySearchResponse, tags=["entities"])
    def search_entities(
        q: str = Query(..., min_length=1, max_length=200, description="Name, alias, LEI, CIN, or Wikidata QID"),
        jurisdiction: str | None = Query(None, min_length=2, max_length=10),
        entity_type: str | None = Query(None, min_length=2, max_length=32),
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0, le=10000),
        repo: Neo4jGraphRepository = Depends(get_repo),
    ) -> EntitySearchResponse:
        cleaned_q = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", q)).strip()
        if not cleaned_q:
            raise HTTPException(
                status_code=422,
                detail="query.q: Search query must not be empty or whitespace-only.",
            )
        return EntitySearchResponse(
            **repo.search_entities(
                query=cleaned_q,
                jurisdiction=jurisdiction,
                entity_type=entity_type,
                limit=limit,
                offset=offset,
            )
        )

    @application.get("/api/v1/entities/{entity_id}", response_model=EntityProfileResponse, tags=["entities"])
    def get_entity(entity_id: str, repo: Neo4jGraphRepository = Depends(get_repo)) -> EntityProfileResponse:
        profile = repo.get_entity_profile(entity_id)
        if profile is None:
            raise HTTPException(status_code=404, detail=f"Entity '{entity_id}' not found.")
        return EntityProfileResponse(**profile)

    @application.get(
        "/api/v1/entities/{entity_id}/relationships",
        response_model=EntityRelationshipsResponse,
        tags=["relationships"],
    )
    def get_entity_relationships(
        entity_id: str,
        relationship_type: RelationshipType | None = Query(None),
        direction: Literal["all", "outgoing", "incoming"] = Query("all"),
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0, le=10000),
        repo: Neo4jGraphRepository = Depends(get_repo),
    ) -> EntityRelationshipsResponse:
        res = repo.get_entity_relationships(
            entity_id=entity_id,
            relationship_type=relationship_type.value if relationship_type else None,
            direction=direction,
            limit=limit,
            offset=offset,
        )
        if res is None:
            raise HTTPException(status_code=404, detail=f"Entity '{entity_id}' not found.")
        return EntityRelationshipsResponse(**res)

    @application.get(
        "/api/v1/entities/{entity_id}/graph",
        response_model=CorporateGraphResponse,
        tags=["graph"],
    )
    def get_entity_graph(
        entity_id: str,
        depth: int = Query(1, ge=1, le=2),
        max_nodes: int = Query(100, ge=1, le=200),
        max_edges: int = Query(200, ge=1, le=500),
        repo: Neo4jGraphRepository = Depends(get_repo),
    ) -> CorporateGraphResponse:
        res = repo.get_corporate_neighborhood(
            entity_id=entity_id,
            depth=depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
        )
        if res is None:
            raise HTTPException(status_code=404, detail=f"Entity '{entity_id}' not found.")
        return CorporateGraphResponse(**res)

    @application.get(
        "/api/v1/relationships/{relationship_id}/evidence",
        response_model=RelationshipEvidenceResponse,
        tags=["evidence"],
    )
    def get_relationship_evidence(
        relationship_id: str,
        repo: Neo4jGraphRepository = Depends(get_repo),
    ) -> RelationshipEvidenceResponse:
        res = repo.get_relationship_evidence(relationship_id)
        if res is None:
            raise HTTPException(status_code=404, detail=f"Relationship '{relationship_id}' not found.")
        return RelationshipEvidenceResponse(**res)

    return application


app = create_app()
