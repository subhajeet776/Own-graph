#!/usr/bin/env python3
"""OwnGraph Task 001: GLEIF API v1 Data Source Proof of Concept.

Searches the official GLEIF API (https://api.gleif.org/api/v1) for a target set
of corporate organizations, follows documented JSON:API relationship and
reporting-exception links, saves raw responses for auditability, normalizes
entities and relationships into CSV files, and emits an empirical summary.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import time
import unittest
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import quote_plus

import requests

API_BASE_URL = "https://api.gleif.org/api/v1"
LEI_RECORDS_URL = f"{API_BASE_URL}/lei-records"
DEFAULT_PAGE_SIZE = 20
DEFAULT_TIMEOUT = (10.0, 30.0)
MAX_RETRIES = 3

# GLEIF documents a public limit of 60 requests/minute per user/IP.
# Stay comfortably below it using both minimum spacing and a 60s sliding window.
MAX_REQUESTS_PER_MINUTE = 45
MIN_REQUEST_INTERVAL_SEC = 1.15

TARGET_COMPANIES: list[str] = [
    "Tata Sons Private Limited",
    "Tata Consultancy Services Limited",
    "Reliance Industries Limited",
    "Adani Enterprises Limited",
    "Mahindra & Mahindra Limited",
    "ITC Limited",
    "Infosys Limited",
    "HCL Technologies Limited",
    "Bajaj Finance Limited",
    "Godrej Industries Limited",
]

ENTITY_CSV_FIELDS: list[str] = [
    "lei",
    "legal_name",
    "legal_name_language",
    "other_names",
    "transliterated_other_names",
    "registration_authority_id",
    "registration_authority_entity_id",
    "jurisdiction",
    "legal_address_country",
    "headquarters_address_country",
    "entity_category",
    "entity_status",
    "legal_form_id",
    "registration_status",
    "initial_registration_date",
    "last_update_date",
    "next_renewal_date",
    "managing_lou",
    "direct_parent_lei",
    "direct_parent_exception_reason",
    "ultimate_parent_lei",
    "ultimate_parent_exception_reason",
    "direct_children_count",
    "discovery_role",
    "matched_search_query",
    "source_api_url",
    "retrieved_at_utc",
]

RELATIONSHIP_CSV_FIELDS: list[str] = [
    "record_kind",
    "record_id",
    "relationship_link_type",
    "relationship_type",
    "relationship_basis",
    "ownership_percentage_confirmed",
    "start_node_lei",
    "start_node_name",
    "end_node_lei",
    "end_node_name",
    "relationship_status",
    "exception_category",
    "exception_reason",
    "exception_reference",
    "corroboration_level",
    "corroboration_documents",
    "relationship_period_start",
    "accounting_period_start",
    "accounting_period_end",
    "valid_from",
    "valid_to",
    "registration_status",
    "last_update_date",
    "source_api_url",
    "retrieved_at_utc",
]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_basic(name: str) -> str:
    """Casefold and collapse internal whitespace for legal-name comparison."""
    return re.sub(r"\s+", " ", (name or "").strip()).casefold()


def normalize_ampersand(name: str) -> str:
    """Normalize '&' to 'and' in addition to basic case/whitespace normalization."""
    replaced = re.sub(r"\s*&\s*", " and ", name or "")
    return normalize_basic(replaced)


def safe_slug(text: str, max_len: int = 48) -> str:
    """Create a filesystem-safe slug with a short hash suffix for uniqueness."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
    prefix = cleaned[:max_len] if cleaned else "item"
    return f"{prefix}_{digest}"


def _str_or_empty(value: Any) -> str:
    """Convert None to empty string while preserving non-None scalar values."""
    if value is None:
        return ""
    return str(value)


def _extract_other_names(items: Any) -> str:
    """Serialize GLEIF otherNames or transliteratedOtherNames list cleanly."""
    if not items:
        return ""
    names: list[str] = []
    for entry in items:
        if isinstance(entry, dict):
            name = (entry.get("name") or "").strip()
            name_type = (entry.get("type") or "").strip()
            if name:
                names.append(f"{name} ({name_type})" if name_type else name)
        elif isinstance(entry, str) and entry.strip():
            names.append(entry.strip())
    return "; ".join(names)


@dataclass
class ApiErrorRecord:
    """Structured record of an unsuccessful or retried API request."""

    url: str
    context: str
    error_type: str
    status_code: int | None
    message: str
    attempt: int
    timestamp_utc: str


@dataclass
class SearchResolution:
    """Outcome of searching GLEIF for a single target company name."""

    query: str
    status: str  # "matched" | "ambiguous" | "not_found" | "error"
    match_type: str  # "exact_legal_name" | "normalized_ampersand" | "other_name" | "partial_only" | "none"
    total_api_results: int
    pages_fetched: int
    candidate_leis: list[str] = field(default_factory=list)
    candidate_summaries: list[dict[str, Any]] = field(default_factory=list)
    notes: str = ""


class GleifClient:
    """Rate-limited, fault-tolerant HTTP client for the GLEIF JSON:API."""

    def __init__(
        self,
        raw_dir: Path,
        session: requests.Session | None = None,
        min_interval_sec: float = MIN_REQUEST_INTERVAL_SEC,
        max_per_minute: int = MAX_REQUESTS_PER_MINUTE,
        timeout: tuple[float, float] = DEFAULT_TIMEOUT,
        max_retries: int = MAX_RETRIES,
    ) -> None:
        self.raw_dir = raw_dir
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/vnd.api+json",
                "User-Agent": "OwnGraph-GLEIF-POC/1.0 (+https://api.gleif.org/api/v1)",
            }
        )
        self.min_interval_sec = min_interval_sec
        self.max_per_minute = max_per_minute
        self.timeout = timeout
        self.max_retries = max_retries
        self._request_timestamps: deque[float] = deque()
        self._last_request_monotonic: float | None = None
        self.manifest: list[dict[str, Any]] = []
        self.errors: list[ApiErrorRecord] = []
        self.total_requests_attempted = 0
        self.total_requests_succeeded = 0
        self._raw_counter = 0

    def _pace_request(self) -> None:
        """Enforce both minimum spacing and 60s sliding-window rate limits."""
        now = time.monotonic()
        if self._last_request_monotonic is not None and self.min_interval_sec > 0:
            elapsed = now - self._last_request_monotonic
            if elapsed < self.min_interval_sec:
                time.sleep(self.min_interval_sec - elapsed)
                now = time.monotonic()

        while self._request_timestamps and (now - self._request_timestamps[0]) >= 60.0:
            self._request_timestamps.popleft()

        if len(self._request_timestamps) >= self.max_per_minute:
            wait_sec = 60.0 - (now - self._request_timestamps[0]) + 0.1
            if wait_sec > 0:
                time.sleep(wait_sec)
            now = time.monotonic()
            while self._request_timestamps and (now - self._request_timestamps[0]) >= 60.0:
                self._request_timestamps.popleft()

        self._request_timestamps.append(now)
        self._last_request_monotonic = now

    def _save_raw(self, payload: Any, context: str, url: str, status_code: int, retrieved_at: str) -> str:
        """Persist raw JSON payload verbatim and append an entry to the manifest."""
        self._raw_counter += 1
        filename = f"{self._raw_counter:03d}_{safe_slug(context)}.json"
        out_path = self.raw_dir / filename
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        self.manifest.append(
            {
                "filename": filename,
                "context": context,
                "url": url,
                "status_code": status_code,
                "retrieved_at_utc": retrieved_at,
            }
        )
        return filename

    def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        context: str = "gleif_request",
    ) -> tuple[dict[str, Any] | None, str, str]:
        """Perform a GET request with retries, rate-limit handling, and raw logging.

        Returns (parsed_json_or_none, resolved_url, retrieved_at_utc).
        """
        last_url = url
        if params:
            # Build readable canonical URL matching requests encoding
            req = requests.Request("GET", url, params=params).prepare()
            last_url = req.url or url

        for attempt in range(1, self.max_retries + 1):
            self._pace_request()
            self.total_requests_attempted += 1
            retrieved_at = utc_now_iso()
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
                last_url = resp.url or last_url
                status = resp.status_code

                if status == 200:
                    try:
                        payload = resp.json()
                    except ValueError as exc:
                        self.errors.append(
                            ApiErrorRecord(
                                url=last_url,
                                context=context,
                                error_type="JSONDecodeError",
                                status_code=status,
                                message=str(exc),
                                attempt=attempt,
                                timestamp_utc=retrieved_at,
                            )
                        )
                        return None, last_url, retrieved_at

                    self.total_requests_succeeded += 1
                    self._save_raw(payload, context, last_url, status, retrieved_at)
                    return payload, last_url, retrieved_at

                if status == 404:
                    # Missing record is valid diagnostic state; do not retry blindly.
                    self.errors.append(
                        ApiErrorRecord(
                            url=last_url,
                            context=context,
                            error_type="HTTPNotFound",
                            status_code=status,
                            message="Resource not found (404)",
                            attempt=attempt,
                            timestamp_utc=retrieved_at,
                        )
                    )
                    return None, last_url, retrieved_at

                if status == 429 or status >= 500:
                    retry_after_raw = resp.headers.get("Retry-After")
                    wait_sec = min(2.0 ** attempt, 30.0)
                    if retry_after_raw:
                        try:
                            wait_sec = max(float(retry_after_raw), 1.0)
                        except ValueError:
                            pass
                    self.errors.append(
                        ApiErrorRecord(
                            url=last_url,
                            context=context,
                            error_type="HTTPRateLimit" if status == 429 else "HTTPServerError",
                            status_code=status,
                            message=f"HTTP {status}; retry wait={wait_sec:.1f}s",
                            attempt=attempt,
                            timestamp_utc=retrieved_at,
                        )
                    )
                    if attempt < self.max_retries:
                        time.sleep(wait_sec)
                        continue
                    return None, last_url, retrieved_at

                # Other 4xx client errors: log and stop retrying
                self.errors.append(
                    ApiErrorRecord(
                        url=last_url,
                        context=context,
                        error_type="HTTPClientError",
                        status_code=status,
                        message=resp.text[:300],
                        attempt=attempt,
                        timestamp_utc=retrieved_at,
                    )
                )
                return None, last_url, retrieved_at

            except (requests.Timeout, requests.ConnectionError, requests.RequestException) as exc:
                self.errors.append(
                    ApiErrorRecord(
                        url=last_url,
                        context=context,
                        error_type=type(exc).__name__,
                        status_code=None,
                        message=str(exc),
                        attempt=attempt,
                        timestamp_utc=retrieved_at,
                    )
                )
                if attempt < self.max_retries:
                    time.sleep(min(2.0 ** attempt, 15.0))
                    continue
                return None, last_url, retrieved_at

        return None, last_url, utc_now_iso()

    def fetch_paginated(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        context: str = "paginated",
    ) -> tuple[list[tuple[dict[str, Any], str, str]], int, int | None, bool]:
        """Follow documented JSON:API `links.next` pagination links.

        Returns (items_with_source, pages_fetched, reported_total, had_error)
        where each item is (resource_dict, page_url, retrieved_at_utc).
        """
        items: list[tuple[dict[str, Any], str, str]] = []
        visited_urls: set[str] = set()
        next_url: str | None = url
        next_params = dict(params) if params else None
        page_num = 0
        reported_total: int | None = None
        had_error = False

        while next_url:
            if next_url in visited_urls and page_num > 0:
                break
            visited_urls.add(next_url)
            page_num += 1

            payload, resolved_url, retrieved_at = self.get_json(
                next_url,
                params=next_params,
                context=f"{context}_p{page_num}",
            )
            # Only pass query params on page 1; subsequent links.next URLs already encode query params.
            next_params = None

            if payload is None:
                had_error = True
                break

            if reported_total is None:
                pagination_meta = (payload.get("meta") or {}).get("pagination") or {}
                if "total" in pagination_meta:
                    reported_total = pagination_meta.get("total")

            data = payload.get("data")
            if isinstance(data, list):
                for obj in data:
                    items.append((obj, resolved_url, retrieved_at))
            elif isinstance(data, dict):
                items.append((data, resolved_url, retrieved_at))

            links = payload.get("links") or {}
            candidate_next = links.get("next")
            if candidate_next and candidate_next not in visited_urls:
                next_url = candidate_next
            else:
                next_url = None

        return items, page_num, reported_total, had_error


def classify_search_matches(
    query: str,
    records_with_meta: list[tuple[dict[str, Any], str, str]],
    pages_fetched: int,
    reported_total: int | None,
    had_error: bool,
) -> tuple[SearchResolution, list[tuple[dict[str, Any], str, str]]]:
    """Classify GLEIF search results without silently picking among ambiguous matches."""
    if had_error and not records_with_meta:
        return (
            SearchResolution(
                query=query,
                status="error",
                match_type="none",
                total_api_results=0,
                pages_fetched=pages_fetched,
                notes="API request failed before any search results could be retrieved.",
            ),
            [],
        )

    q_basic = normalize_basic(query)
    q_amp = normalize_ampersand(query)

    exact_matches: list[tuple[dict[str, Any], str, str]] = []
    amp_matches: list[tuple[dict[str, Any], str, str]] = []
    other_matches: list[tuple[dict[str, Any], str, str]] = []

    for item in records_with_meta:
        rec = item[0]
        ent = (rec.get("attributes") or {}).get("entity") or {}
        legal_name = ((ent.get("legalName") or {}).get("name")) or ""
        if normalize_basic(legal_name) == q_basic:
            exact_matches.append(item)
        elif normalize_ampersand(legal_name) == q_amp:
            amp_matches.append(item)
        else:
            alt_pool = (ent.get("otherNames") or []) + (ent.get("transliteratedOtherNames") or [])
            alt_names = [
                (x.get("name") or "") if isinstance(x, dict) else str(x)
                for x in alt_pool
            ]
            if any(normalize_ampersand(alt) == q_amp for alt in alt_names):
                other_matches.append(item)

    total_count = reported_total if reported_total is not None else len(records_with_meta)

    def _summarize(items: list[tuple[dict[str, Any], str, str]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for rec, _, _ in items:
            ent = (rec.get("attributes") or {}).get("entity") or {}
            out.append(
                {
                    "lei": rec.get("id"),
                    "legal_name": ((ent.get("legalName") or {}).get("name")) or "",
                    "category": ent.get("category"),
                    "status": ent.get("status"),
                    "country": (ent.get("legalAddress") or {}).get("country"),
                }
            )
        return out

    if len(exact_matches) == 1:
        return (
            SearchResolution(
                query=query,
                status="matched",
                match_type="exact_legal_name",
                total_api_results=total_count,
                pages_fetched=pages_fetched,
                candidate_leis=[exact_matches[0][0]["id"]],
                candidate_summaries=_summarize(exact_matches),
                notes="Single unambiguous case-insensitive legalName match.",
            ),
            exact_matches,
        )

    if len(exact_matches) > 1:
        return (
            SearchResolution(
                query=query,
                status="ambiguous",
                match_type="exact_legal_name",
                total_api_results=total_count,
                pages_fetched=pages_fetched,
                candidate_leis=[x[0]["id"] for x in exact_matches],
                candidate_summaries=_summarize(exact_matches),
                notes=(
                    f"Ambiguous: {len(exact_matches)} LEI records share the exact legalName "
                    f"'{query}'. Not silently selecting one."
                ),
            ),
            exact_matches,
        )

    if len(amp_matches) == 1:
        return (
            SearchResolution(
                query=query,
                status="matched",
                match_type="normalized_ampersand",
                total_api_results=total_count,
                pages_fetched=pages_fetched,
                candidate_leis=[amp_matches[0][0]["id"]],
                candidate_summaries=_summarize(amp_matches),
                notes="Single match after '&' -> 'and' legal-name normalization.",
            ),
            amp_matches,
        )

    if len(amp_matches) > 1:
        return (
            SearchResolution(
                query=query,
                status="ambiguous",
                match_type="normalized_ampersand",
                total_api_results=total_count,
                pages_fetched=pages_fetched,
                candidate_leis=[x[0]["id"] for x in amp_matches],
                candidate_summaries=_summarize(amp_matches),
                notes=f"Ambiguous: {len(amp_matches)} matches after '&' -> 'and' normalization.",
            ),
            amp_matches,
        )

    if len(other_matches) == 1:
        return (
            SearchResolution(
                query=query,
                status="matched",
                match_type="other_name",
                total_api_results=total_count,
                pages_fetched=pages_fetched,
                candidate_leis=[other_matches[0][0]["id"]],
                candidate_summaries=_summarize(other_matches),
                notes="Single match via GLEIF otherNames/transliteratedOtherNames.",
            ),
            other_matches,
        )

    if len(other_matches) > 1:
        return (
            SearchResolution(
                query=query,
                status="ambiguous",
                match_type="other_name",
                total_api_results=total_count,
                pages_fetched=pages_fetched,
                candidate_leis=[x[0]["id"] for x in other_matches],
                candidate_summaries=_summarize(other_matches),
                notes=f"Ambiguous: {len(other_matches)} matches in otherNames.",
            ),
            other_matches,
        )

    if records_with_meta:
        return (
            SearchResolution(
                query=query,
                status="ambiguous",
                match_type="partial_only",
                total_api_results=total_count,
                pages_fetched=pages_fetched,
                candidate_leis=[x[0]["id"] for x in records_with_meta],
                candidate_summaries=_summarize(records_with_meta[:10]),
                notes="Only partial/substring matches returned; no exact or normalized name match.",
            ),
            [],
        )

    return (
        SearchResolution(
            query=query,
            status="not_found",
            match_type="none",
            total_api_results=0,
            pages_fetched=pages_fetched,
            notes="GLEIF returned zero matching LEI records.",
        ),
        [],
    )


def _infer_relationship_basis(rel_type: str, link_type: str) -> str:
    """Distinguish accounting consolidation from branch or exception records."""
    if "CONSOLIDATED" in rel_type:
        return "ACCOUNTING_CONSOLIDATION"
    if "BRANCH" in rel_type or link_type == "head-office":
        return "BRANCH_RELATIONSHIP"
    return "GLEIF_LEVEL2_RELATIONSHIP"


def build_relationship_row(
    rel_record: dict[str, Any],
    link_type: str,
    source_url: str,
    retrieved_at: str,
    entities_by_lei: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Normalize a GLEIF relationship-records object into a flat CSV row."""
    attrs = rel_record.get("attributes") or {}
    rel = attrs.get("relationship") or {}
    reg = attrs.get("registration") or {}
    start_id = _str_or_empty((rel.get("startNode") or {}).get("id"))
    end_id = _str_or_empty((rel.get("endNode") or {}).get("id"))
    rel_type = _str_or_empty(rel.get("type"))

    rel_period_start = ""
    acct_period_start = ""
    acct_period_end = ""
    for period in rel.get("periods") or []:
        if not isinstance(period, dict):
            continue
        ptype = period.get("type")
        if ptype == "RELATIONSHIP_PERIOD" and not rel_period_start:
            rel_period_start = _str_or_empty(period.get("startDate"))
        elif ptype == "ACCOUNTING_PERIOD" and not acct_period_start:
            acct_period_start = _str_or_empty(period.get("startDate"))
            acct_period_end = _str_or_empty(period.get("endDate"))

    def _entity_name(lei: str) -> str:
        rec = entities_by_lei.get(lei)
        if not rec:
            return ""
        return _str_or_empty((((rec.get("attributes") or {}).get("entity") or {}).get("legalName") or {}).get("name"))

    return {
        "record_kind": "relationship",
        "record_id": _str_or_empty(rel_record.get("id")),
        "relationship_link_type": link_type,
        "relationship_type": rel_type,
        "relationship_basis": _infer_relationship_basis(rel_type, link_type),
        # GLEIF Level 2 records report accounting consolidation, not equity %.
        "ownership_percentage_confirmed": "",
        "start_node_lei": start_id,
        "start_node_name": _entity_name(start_id),
        "end_node_lei": end_id,
        "end_node_name": _entity_name(end_id),
        "relationship_status": _str_or_empty(rel.get("status")),
        "exception_category": "",
        "exception_reason": "",
        "exception_reference": "",
        "corroboration_level": _str_or_empty(reg.get("corroborationLevel")),
        "corroboration_documents": _str_or_empty(reg.get("corroborationDocuments")),
        "relationship_period_start": rel_period_start,
        "accounting_period_start": acct_period_start,
        "accounting_period_end": acct_period_end,
        "valid_from": _str_or_empty(attrs.get("validFrom")),
        "valid_to": _str_or_empty(attrs.get("validTo")),
        "registration_status": _str_or_empty(reg.get("status")),
        "last_update_date": _str_or_empty(reg.get("lastUpdateDate")),
        "source_api_url": source_url,
        "retrieved_at_utc": retrieved_at,
    }


def build_exception_row(
    exc_record: dict[str, Any],
    link_type: str,
    source_url: str,
    retrieved_at: str,
    entities_by_lei: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Normalize a GLEIF reporting-exceptions object into a flat CSV row."""
    attrs = exc_record.get("attributes") or {}
    lei = _str_or_empty(attrs.get("lei"))
    entity_name = ""
    if lei in entities_by_lei:
        entity_name = _str_or_empty(
            (((entities_by_lei[lei].get("attributes") or {}).get("entity") or {}).get("legalName") or {}).get("name")
        )
    category = _str_or_empty(attrs.get("category"))
    return {
        "record_kind": "reporting_exception",
        "record_id": _str_or_empty(exc_record.get("id")),
        "relationship_link_type": link_type,
        "relationship_type": category,
        "relationship_basis": "REPORTING_EXCEPTION",
        "ownership_percentage_confirmed": "",
        "start_node_lei": lei,
        "start_node_name": entity_name,
        "end_node_lei": "",
        "end_node_name": "",
        "relationship_status": "EXCEPTION",
        "exception_category": category,
        "exception_reason": _str_or_empty(attrs.get("reason")),
        "exception_reference": _str_or_empty(attrs.get("reference")),
        "corroboration_level": "",
        "corroboration_documents": "",
        "relationship_period_start": "",
        "accounting_period_start": "",
        "accounting_period_end": "",
        "valid_from": _str_or_empty(attrs.get("validFrom")),
        "valid_to": _str_or_empty(attrs.get("validTo")),
        "registration_status": "",
        "last_update_date": "",
        "source_api_url": source_url,
        "retrieved_at_utc": retrieved_at,
    }


def build_entity_row(
    lei_record: dict[str, Any],
    meta: dict[str, Any],
) -> dict[str, str]:
    """Normalize a GLEIF lei-records object into a flat CSV row."""
    attrs = lei_record.get("attributes") or {}
    ent = attrs.get("entity") or {}
    reg = attrs.get("registration") or {}
    legal_name_obj = ent.get("legalName") or {}
    reg_at = ent.get("registeredAt") or {}
    legal_addr = ent.get("legalAddress") or {}
    hq_addr = ent.get("headquartersAddress") or {}
    legal_form = ent.get("legalForm") or {}

    children_count = meta.get("direct_children_count")
    return {
        "lei": _str_or_empty(lei_record.get("id") or attrs.get("lei")),
        "legal_name": _str_or_empty(legal_name_obj.get("name")),
        "legal_name_language": _str_or_empty(legal_name_obj.get("language")),
        "other_names": _extract_other_names(ent.get("otherNames")),
        "transliterated_other_names": _extract_other_names(ent.get("transliteratedOtherNames")),
        "registration_authority_id": _str_or_empty(reg_at.get("id")),
        "registration_authority_entity_id": _str_or_empty(ent.get("registeredAs")),
        "jurisdiction": _str_or_empty(ent.get("jurisdiction")),
        "legal_address_country": _str_or_empty(legal_addr.get("country")),
        "headquarters_address_country": _str_or_empty(hq_addr.get("country")),
        "entity_category": _str_or_empty(ent.get("category")),
        "entity_status": _str_or_empty(ent.get("status")),
        "legal_form_id": _str_or_empty(legal_form.get("id")),
        "registration_status": _str_or_empty(reg.get("status")),
        "initial_registration_date": _str_or_empty(reg.get("initialRegistrationDate")),
        "last_update_date": _str_or_empty(reg.get("lastUpdateDate")),
        "next_renewal_date": _str_or_empty(reg.get("nextRenewalDate")),
        "managing_lou": _str_or_empty(reg.get("managingLou")),
        "direct_parent_lei": _str_or_empty(meta.get("direct_parent_lei")),
        "direct_parent_exception_reason": _str_or_empty(meta.get("direct_parent_exception_reason")),
        "ultimate_parent_lei": _str_or_empty(meta.get("ultimate_parent_lei")),
        "ultimate_parent_exception_reason": _str_or_empty(meta.get("ultimate_parent_exception_reason")),
        "direct_children_count": "" if children_count is None else str(children_count),
        "discovery_role": _str_or_empty(meta.get("discovery_role")),
        "matched_search_query": _str_or_empty(meta.get("matched_search_query")),
        "source_api_url": _str_or_empty(meta.get("source_api_url")),
        "retrieved_at_utc": _str_or_empty(meta.get("retrieved_at_utc")),
    }


def _register_entity(
    entities_by_lei: dict[str, dict[str, Any]],
    entity_meta: dict[str, dict[str, Any]],
    record: dict[str, Any],
    source_url: str,
    retrieved_at: str,
    role: str,
    matched_query: str = "",
) -> str:
    """Store an entity record if new, or enrich its role if promoted to a primary match."""
    lei = record["id"]
    if lei not in entities_by_lei:
        entities_by_lei[lei] = record
        entity_meta[lei] = {
            "discovery_role": role,
            "matched_search_query": matched_query,
            "source_api_url": source_url,
            "retrieved_at_utc": retrieved_at,
            "direct_parent_lei": "",
            "direct_parent_exception_reason": "",
            "ultimate_parent_lei": "",
            "ultimate_parent_exception_reason": "",
            "direct_children_count": None,
        }
    else:
        existing_role = entity_meta[lei]["discovery_role"]
        if role in ("target_matched", "ambiguous_candidate") and existing_role not in ("target_matched", "ambiguous_candidate"):
            entity_meta[lei]["discovery_role"] = role
        if matched_query and not entity_meta[lei]["matched_search_query"]:
            entity_meta[lei]["matched_search_query"] = matched_query
    return lei


def _inspect_entity_relationships(
    client: GleifClient,
    lei: str,
    entities_by_lei: dict[str, dict[str, Any]],
    entity_meta: dict[str, dict[str, Any]],
    raw_relationships: list[tuple[dict[str, Any], str, str, str]],
    raw_exceptions: list[tuple[dict[str, Any], str, str, str]],
    stats_counters: dict[str, int],
) -> None:
    """Follow documented Level 2 relationship & reporting-exception links for one LEI."""
    record = entities_by_lei[lei]
    rels = record.get("relationships") or {}

    for rel_key in ("direct-parent", "ultimate-parent"):
        rel_obj = rels.get(rel_key) or {}
        links = rel_obj.get("links") or {}
        if not links:
            stats_counters["missing_or_exception_records"] += 1
            continue

        rel_rec_url = links.get("relationship-record")
        if rel_rec_url:
            payload, resolved_url, retrieved_at = client.get_json(
                rel_rec_url, context=f"{rel_key}_rel_{lei}"
            )
            if payload and isinstance(payload.get("data"), dict):
                rel_data = payload["data"]
                raw_relationships.append((rel_data, rel_key, resolved_url, retrieved_at))
                end_lei = (((rel_data.get("attributes") or {}).get("relationship") or {}).get("endNode") or {}).get("id")
                if rel_key == "direct-parent":
                    stats_counters["direct_parent_relationships"] += 1
                    entity_meta[lei]["direct_parent_lei"] = end_lei or ""
                else:
                    stats_counters["ultimate_parent_relationships"] += 1
                    entity_meta[lei]["ultimate_parent_lei"] = end_lei or ""

        parent_lei_url = links.get("lei-record")
        if parent_lei_url:
            parent_lei_hint = parent_lei_url.rstrip("/").split("/")[-1]
            # Only fetch parent LEI record if not already cached (except when URL isn't simple LEI path)
            if parent_lei_hint not in entities_by_lei:
                p_payload, p_url, p_ts = client.get_json(
                    parent_lei_url, context=f"{rel_key}_entity_{lei}"
                )
                if p_payload and isinstance(p_payload.get("data"), dict):
                    p_rec = p_payload["data"]
                    role = "related_direct_parent" if rel_key == "direct-parent" else "related_ultimate_parent"
                    _register_entity(entities_by_lei, entity_meta, p_rec, p_url, p_ts, role)

        exc_url = links.get("reporting-exception")
        if exc_url:
            e_payload, e_url, e_ts = client.get_json(
                exc_url, context=f"{rel_key}_exception_{lei}"
            )
            if e_payload and isinstance(e_payload.get("data"), dict):
                exc_data = e_payload["data"]
                exc_link_type = f"{rel_key}-reporting-exception"
                raw_exceptions.append((exc_data, exc_link_type, e_url, e_ts))
                stats_counters["missing_or_exception_records"] += 1
                reason = ((exc_data.get("attributes") or {}).get("reason")) or ""
                if rel_key == "direct-parent":
                    entity_meta[lei]["direct_parent_exception_reason"] = reason
                else:
                    entity_meta[lei]["ultimate_parent_exception_reason"] = reason

    # Follow documented direct-children links (both relationship-records and related LEI records).
    children_links = (rels.get("direct-children") or {}).get("links") or {}
    child_rel_url = children_links.get("relationship-records")
    child_entities_url = children_links.get("related")
    child_count = 0

    if child_rel_url:
        child_rel_items, _, _, _ = client.fetch_paginated(
            child_rel_url, context=f"direct_child_rels_{lei}"
        )
        for c_rel, c_url, c_ts in child_rel_items:
            raw_relationships.append((c_rel, "direct-children", c_url, c_ts))
            child_count += 1
        stats_counters["child_relationships"] += child_count

    if child_entities_url and child_count > 0:
        child_ent_items, _, _, _ = client.fetch_paginated(
            child_entities_url, context=f"direct_child_entities_{lei}"
        )
        for c_ent, ce_url, ce_ts in child_ent_items:
            _register_entity(entities_by_lei, entity_meta, c_ent, ce_url, ce_ts, "related_child")

    if "direct-children" in rels:
        entity_meta[lei]["direct_children_count"] = child_count

    # For BRANCH entities, follow documented head-office links without confusing with accounting parent.
    head_office_links = (rels.get("head-office") or {}).get("links") or {}
    ho_rel_url = head_office_links.get("relationship-record")
    ho_ent_url = head_office_links.get("lei-record")
    if ho_rel_url:
        ho_payload, ho_url, ho_ts = client.get_json(ho_rel_url, context=f"head_office_rel_{lei}")
        if ho_payload and isinstance(ho_payload.get("data"), dict):
            raw_relationships.append((ho_payload["data"], "head-office", ho_url, ho_ts))
            stats_counters["head_office_relationships"] += 1
    if ho_ent_url:
        ho_lei_hint = ho_ent_url.rstrip("/").split("/")[-1]
        if ho_lei_hint not in entities_by_lei:
            hoe_payload, hoe_url, hoe_ts = client.get_json(ho_ent_url, context=f"head_office_entity_{lei}")
            if hoe_payload and isinstance(hoe_payload.get("data"), dict):
                _register_entity(entities_by_lei, entity_meta, hoe_payload["data"], hoe_url, hoe_ts, "related_head_office")


def run_probe(
    companies: list[str],
    samples_dir: Path,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """Execute the full GLEIF API proof-of-concept probe and write CSV/JSON artifacts."""
    start_monotonic = time.monotonic()
    started_at_utc = utc_now_iso()

    raw_dir = samples_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    # Clean stale raw JSON files from prior runs so output directory reflects this exact run.
    for old_file in raw_dir.glob("*.json"):
        old_file.unlink()

    client = GleifClient(raw_dir=raw_dir)
    entities_by_lei: dict[str, dict[str, Any]] = {}
    entity_meta: dict[str, dict[str, Any]] = {}
    raw_relationships: list[tuple[dict[str, Any], str, str, str]] = []
    raw_exceptions: list[tuple[dict[str, Any], str, str, str]] = []
    resolutions: list[SearchResolution] = []
    inspected_leis: set[str] = set()

    stats_counters = {
        "direct_parent_relationships": 0,
        "ultimate_parent_relationships": 0,
        "child_relationships": 0,
        "head_office_relationships": 0,
        "missing_or_exception_records": 0,
    }

    for company in companies:
        records_with_meta, pages_fetched, reported_total, had_error = client.fetch_paginated(
            LEI_RECORDS_URL,
            params={"filter[entity.legalName]": company, "page[size]": page_size},
            context=f"search_{company}",
        )
        resolution, candidates = classify_search_matches(
            company, records_with_meta, pages_fetched, reported_total, had_error
        )
        resolutions.append(resolution)

        role = "target_matched" if resolution.status == "matched" else "ambiguous_candidate"
        for rec, src_url, ts in candidates:
            lei = _register_entity(
                entities_by_lei, entity_meta, rec, src_url, ts, role=role, matched_query=company
            )
            if lei not in inspected_leis:
                inspected_leis.add(lei)
                _inspect_entity_relationships(
                    client=client,
                    lei=lei,
                    entities_by_lei=entities_by_lei,
                    entity_meta=entity_meta,
                    raw_relationships=raw_relationships,
                    raw_exceptions=raw_exceptions,
                    stats_counters=stats_counters,
                )

    # Write raw manifest
    (raw_dir / "manifest.json").write_text(
        json.dumps(client.manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # Normalize & write entities.csv
    entities_csv_path = samples_dir / "entities.csv"
    with entities_csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=ENTITY_CSV_FIELDS)
        writer.writeheader()
        for lei in sorted(entities_by_lei.keys()):
            writer.writerow(build_entity_row(entities_by_lei[lei], entity_meta[lei]))

    # Deduplicate relationship records by GLEIF record ID while preserving exception rows.
    seen_rel_ids: set[str] = set()
    rel_rows: list[dict[str, str]] = []
    for rel_rec, link_type, src_url, ts in raw_relationships:
        rel_id = _str_or_empty(rel_rec.get("id"))
        if rel_id and rel_id in seen_rel_ids:
            continue
        if rel_id:
            seen_rel_ids.add(rel_id)
        rel_rows.append(build_relationship_row(rel_rec, link_type, src_url, ts, entities_by_lei))

    seen_exc_ids: set[str] = set()
    for exc_rec, link_type, src_url, ts in raw_exceptions:
        exc_id = _str_or_empty(exc_rec.get("id"))
        if exc_id and exc_id in seen_exc_ids:
            continue
        if exc_id:
            seen_exc_ids.add(exc_id)
        rel_rows.append(build_exception_row(exc_rec, link_type, src_url, ts, entities_by_lei))

    relationships_csv_path = samples_dir / "relationships.csv"
    with relationships_csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=RELATIONSHIP_CSV_FIELDS)
        writer.writeheader()
        for row in rel_rows:
            writer.writerow(row)

    elapsed_sec = round(time.monotonic() - start_monotonic, 2)
    finished_at_utc = utc_now_iso()

    matched_count = sum(1 for r in resolutions if r.status == "matched")
    ambiguous_count = sum(1 for r in resolutions if r.status == "ambiguous")
    not_found_count = sum(1 for r in resolutions if r.status == "not_found")
    error_search_count = sum(1 for r in resolutions if r.status == "error")

    summary: dict[str, Any] = {
        "started_at_utc": started_at_utc,
        "finished_at_utc": finished_at_utc,
        "execution_time_seconds": elapsed_sec,
        "api_base_url": API_BASE_URL,
        "companies_searched": len(companies),
        "successful_unambiguous_matches": matched_count,
        "ambiguous_matches": ambiguous_count,
        "not_found_matches": not_found_count,
        "errored_searches": error_search_count,
        "unique_entities_retrieved": len(entities_by_lei),
        "direct_parent_relationships_retrieved": stats_counters["direct_parent_relationships"],
        "ultimate_parent_relationships_retrieved": stats_counters["ultimate_parent_relationships"],
        "child_relationships_retrieved": stats_counters["child_relationships"],
        "head_office_relationships_retrieved": stats_counters["head_office_relationships"],
        "unique_relationship_records_written": sum(1 for r in rel_rows if r["record_kind"] == "relationship"),
        "reporting_exception_records_written": sum(1 for r in rel_rows if r["record_kind"] == "reporting_exception"),
        "missing_or_exception_records": stats_counters["missing_or_exception_records"],
        "total_http_requests_attempted": client.total_requests_attempted,
        "total_http_requests_succeeded": client.total_requests_succeeded,
        "api_errors_encountered": [
            {
                "url": e.url,
                "context": e.context,
                "error_type": e.error_type,
                "status_code": e.status_code,
                "message": e.message,
                "attempt": e.attempt,
                "timestamp_utc": e.timestamp_utc,
            }
            for e in client.errors
        ],
        "search_resolutions": [
            {
                "query": r.query,
                "status": r.status,
                "match_type": r.match_type,
                "total_api_results": r.total_api_results,
                "pages_fetched": r.pages_fetched,
                "candidate_leis": r.candidate_leis,
                "candidate_summaries": r.candidate_summaries,
                "notes": r.notes,
            }
            for r in resolutions
        ],
    }

    (samples_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return summary


# ---------------------------------------------------------------------------
# Deterministic offline unit tests (--self-test)
# ---------------------------------------------------------------------------


class TestGleifProbe(unittest.TestCase):
    """Offline unit tests covering matching, pagination, retries, and CSV schema."""

    @staticmethod
    def _make_record(lei: str, name: str, category: str = "GENERAL", country: str = "IN") -> dict[str, Any]:
        return {
            "type": "lei-records",
            "id": lei,
            "attributes": {
                "lei": lei,
                "entity": {
                    "legalName": {"name": name, "language": "en"},
                    "otherNames": [],
                    "transliteratedOtherNames": [],
                    "registeredAt": {"id": "RA000394"},
                    "registeredAs": "L123",
                    "jurisdiction": country,
                    "legalAddress": {"country": country},
                    "headquartersAddress": {"country": country},
                    "category": category,
                    "status": "ACTIVE",
                    "legalForm": {"id": "8888"},
                },
                "registration": {
                    "status": "ISSUED",
                    "initialRegistrationDate": "2020-01-01T00:00:00Z",
                    "lastUpdateDate": "2026-01-01T00:00:00Z",
                    "nextRenewalDate": "2027-01-01T00:00:00Z",
                    "managingLou": "335800FVH4MOKZS9VH40",
                },
            },
            "relationships": {},
        }

    def test_unambiguous_and_ampersand_matching(self) -> None:
        rec = self._make_record("3358003B573EV4KB4Z02", "MAHINDRA AND MAHINDRA LIMITED")
        other = self._make_record("3358004E2XAMX9DYZM69", "MAHINDRA AND MAHINDRA FINANCIAL SERVICES LIMITED")
        res, cands = classify_search_matches(
            "Mahindra & Mahindra Limited",
            [(rec, "http://u", "2026-01-01T00:00:00Z"), (other, "http://u", "2026-01-01T00:00:00Z")],
            pages_fetched=4,
            reported_total=80,
            had_error=False,
        )
        self.assertEqual(res.status, "matched")
        self.assertEqual(res.match_type, "normalized_ampersand")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0][0]["id"], "3358003B573EV4KB4Z02")

    def test_ambiguous_exact_matches_not_silently_selected(self) -> None:
        r_in = self._make_record("335800ZJKU9GPQRE2U66", "TATA CONSULTANCY SERVICES LIMITED", "GENERAL", "IN")
        r_no = self._make_record("254900C9EP3HFDT6EN57", "Tata Consultancy Services Limited", "BRANCH", "NO")
        res, cands = classify_search_matches(
            "Tata Consultancy Services Limited",
            [(r_no, "http://u", "t"), (r_in, "http://u", "t")],
            pages_fetched=1,
            reported_total=8,
            had_error=False,
        )
        self.assertEqual(res.status, "ambiguous")
        self.assertEqual(len(cands), 2)
        self.assertEqual(set(res.candidate_leis), {"335800ZJKU9GPQRE2U66", "254900C9EP3HFDT6EN57"})

    def test_pagination_and_429_retry(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            raw_dir = Path(tmp) / "raw"
            mock_session = MagicMock()
            mock_session.headers = {}

            resp_429 = MagicMock(status_code=429, headers={"Retry-After": "0"}, url="https://api.gleif.org/p1")
            resp_p1 = MagicMock(
                status_code=200,
                headers={},
                url="https://api.gleif.org/p1",
                json=lambda: {
                    "meta": {"pagination": {"total": 2}},
                    "links": {"next": "https://api.gleif.org/p2"},
                    "data": [self._make_record("LEI1", "A")],
                },
            )
            resp_p2 = MagicMock(
                status_code=200,
                headers={},
                url="https://api.gleif.org/p2",
                json=lambda: {
                    "meta": {"pagination": {"total": 2}},
                    "links": {"next": None},
                    "data": [self._make_record("LEI2", "B")],
                },
            )
            mock_session.get.side_effect = [resp_429, resp_p1, resp_p2]

            with patch("time.sleep", return_value=None):
                client = GleifClient(raw_dir=raw_dir, session=mock_session, min_interval_sec=0.0)
                items, pages, total, err = client.fetch_paginated("https://api.gleif.org/p1", context="test")

            self.assertFalse(err)
            self.assertEqual(pages, 2)
            self.assertEqual(total, 2)
            self.assertEqual([x[0]["id"] for x in items], ["LEI1", "LEI2"])
            self.assertEqual(len(client.errors), 1)
            self.assertEqual(client.errors[0].status_code, 429)

    def test_relationship_row_preserves_missing_ownership_pct(self) -> None:
        rel_rec = {
            "id": "REL1",
            "attributes": {
                "validFrom": "2026-01-01T00:00:00Z",
                "validTo": None,
                "relationship": {
                    "startNode": {"id": "CHILD"},
                    "endNode": {"id": "PARENT"},
                    "type": "IS_DIRECTLY_CONSOLIDATED_BY",
                    "status": "ACTIVE",
                    "periods": [{"type": "ACCOUNTING_PERIOD", "startDate": "2024-04-01", "endDate": "2025-03-31"}],
                },
                "registration": {"corroborationLevel": "FULLY_CORROBORATED", "status": "PUBLISHED"},
            },
        }
        row = build_relationship_row(
            rel_rec, "direct-parent", "https://api.gleif.org/rel", "2026-12-01T20:00:00Z", {}
        )
        self.assertEqual(row["relationship_basis"], "ACCOUNTING_CONSOLIDATION")
        self.assertEqual(row["ownership_percentage_confirmed"], "")
        self.assertEqual(row["source_api_url"], "https://api.gleif.org/rel")


def main() -> int:
    parser = argparse.ArgumentParser(description="OwnGraph Task 001 GLEIF API Probe")
    parser.add_argument(
        "--samples-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "samples",
        help="Directory where raw/, entities.csv, relationships.csv, and summary.json are written.",
    )
    parser.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE, help="GLEIF search page[size]")
    parser.add_argument("--self-test", action="store_true", help="Run offline unit tests and exit.")
    args = parser.parse_args()

    if args.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestGleifProbe)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1

    summary = run_probe(TARGET_COMPANIES, samples_dir=args.samples_dir, page_size=args.page_size)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
