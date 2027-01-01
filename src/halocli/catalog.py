"""Offline discovery for ``halocli catalog`` and the MCP discovery tools.

Registry hits and the full catalog share one resource shape. OpenAPI hits
keep their own operation shape and fill only the remaining search slots.
"""

from __future__ import annotations

import sys
from typing import Any

from halocli.resources import RESOURCES, HaloResource, ResourceOperation

DEFAULT_SEARCH_LIMIT = 10
MAX_SEARCH_LIMIT = 50


def resource_catalog() -> list[dict[str, Any]]:
    """Describe all first-class resources in declaration order."""
    return [_resource_entry(resource) for resource in RESOURCES]


def search_catalog(query: str, limit: int = DEFAULT_SEARCH_LIMIT) -> list[dict[str, Any]]:
    """Rank registry matches first, then fill any remaining slots from the vendored spec."""
    bounded = max(1, min(int(limit), MAX_SEARCH_LIMIT))
    results = _search_registry(query, bounded)
    remaining = bounded - len(results)
    if not remaining:
        return results

    try:
        from halocli.schema import search_operations
    except ImportError:
        return results

    try:
        matches = search_operations(query, limit=remaining)
    except Exception as exc:
        # Preserve the existing stderr diagnostic on both surfaces.
        print(f"halocli-mcp: schema search failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    else:
        results.extend({**match, "source": "openapi"} for match in matches[:remaining])
    return results


def _capability_summary(resource: HaloResource) -> str:
    read = "list/get" if resource.supports_get else "list"
    # Some resources only write through nested operations, such as reports clone.
    op_writes = sorted({op.name for op in resource.operations if op.write})
    if resource.supports_write:
        write = []
        if resource.supports_create:
            write.append("create")
        if resource.supports_update:
            write.append("update")
        if resource.supports_delete:
            write.append("delete")
        write.extend(op_writes)
        return f"{read} via GET; {'/'.join(write)} via POST/PUT/PATCH/DELETE (apply:true)"
    if op_writes:
        return f"{read} via GET; {'/'.join(op_writes)} via POST (apply:true)"
    return f"{read} via GET; writes only via raw with apply:true"


def _verbs(resource: HaloResource) -> list[str]:
    # Every collection supports GET. supports_get only gates the item route.
    verbs = ["GET"]
    if resource.supports_write:
        verbs.append("POST")
    if resource.supports_delete:
        verbs.append("DELETE")
    # Declared operations may use methods the write metadata does not (reports
    # clone is a POST on a resource with no create/update endpoints).
    for op in resource.operations:
        method = op.method.upper()
        if method not in verbs:
            verbs.append(method)
    return verbs


def _resource_entry(resource: HaloResource) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name": resource.name,
        "endpoint": resource.endpoint,
        "aliases": list(resource.aliases),
        "table_fields": list(resource.table_fields),
        "capabilities": _capability_summary(resource),
        "verbs": _verbs(resource),
        # A method and path can identify several commands with different write
        # semantics (reports sql and clone both use POST /Report).
        "operations": [
            {"name": op.name, "method": op.method, "path": op.path, "write": op.write}
            for op in resource.operations
        ],
    }
    if resource.required_delete_params:
        entry["required_delete_params"] = list(resource.required_delete_params)
    return entry


def _op_specific_segments(resource: HaloResource, operation: ResourceOperation) -> list[str]:
    """Operation path segments after stripping the resource endpoint's own prefix.

    ``/Invoice/{id}/void`` on the ``invoices`` resource (endpoint ``/Invoice``) yields
    ``['{id}', 'void']`` so operation scoring reflects op-specific routes instead of
    re-scoring the endpoint the resource already matched on.
    """
    segments = [segment for segment in operation.path.lower().split("/") if segment]
    base = [segment for segment in resource.endpoint.lower().split("/") if segment]
    if segments[: len(base)] == base:
        return segments[len(base) :]
    return segments


def _score_operations(
    resource: HaloResource, terms: list[tuple[str, str]]
) -> tuple[int, list[str]]:
    """Count the strongest match per term and operation, retaining matched names in order."""
    total = 0
    matched: list[str] = []
    for operation in resource.operations:
        name = operation.name.lower()
        segments = _op_specific_segments(resource, operation)
        summary = operation.summary.lower()
        points = 0
        for term, stem in terms:
            if name == term or name == stem:
                points += 70
            elif name.startswith(stem):
                points += 50
            elif stem in name:
                points += 40
            elif term in segments or stem in segments:
                points += 35
            elif any(stem in segment for segment in segments):
                points += 25
            elif stem in summary:
                points += 10
        if points:
            total += points
            matched.append(operation.name)
    return total, matched


def _score_resource(resource: HaloResource, terms: list[tuple[str, str]]) -> int:
    name = resource.name.lower()
    endpoint = resource.endpoint.lower()
    aliases = [alias.lower() for alias in resource.aliases]
    fields = [field.lower() for field in resource.table_fields]
    # The displayed capability text also contributes to the public score.
    summary = _capability_summary(resource).lower()
    score = 0
    for term, stem in terms:
        if name == term:
            score += 100
        elif stem in name:
            score += 60
        if term in aliases:
            score += 80
        elif any(term in alias or alias in term for alias in aliases):
            score += 40
        if stem in endpoint:
            score += 30
        if any(term in field for field in fields):
            score += 20
        if term in summary:
            score += 10
    return score


def _search_registry(query: str, limit: int) -> list[dict[str, Any]]:
    # Keep both spellings. Only some fields accept a trailing-s stem.
    normalized = query.strip().lower()
    terms = [
        (term, term[:-1] if term.endswith("s") and len(term) > 3 else term)
        for term in normalized.split()
    ]
    if not terms:
        return []
    scored: list[tuple[int, HaloResource, list[str]]] = []
    for resource in RESOURCES:
        op_points, matched_ops = _score_operations(resource, terms)
        score = _score_resource(resource, terms) + op_points
        if score:
            scored.append((score, resource, matched_ops))

    def rank(hit: tuple[int, HaloResource, list[str]]) -> tuple[bool, int, str]:
        # Prefer a complete identifier before applying the limit. Keep the public
        # score for fuzzy ranking, including multi-term queries like "events mine".
        score, resource, _ = hit
        identifiers = (*resource.command_names, resource.endpoint)
        exact = any(normalized == key.lower() for key in identifiers)
        return not exact, -score, resource.name

    scored.sort(key=rank)

    results = []
    for score, resource, matched_ops in scored[:limit]:
        entry = _resource_entry(resource)
        entry["score"] = score
        entry["source"] = "registry"
        if matched_ops:
            entry["matched_operations"] = matched_ops
        results.append(entry)
    return results
