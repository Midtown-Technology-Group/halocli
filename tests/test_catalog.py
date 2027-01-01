"""Shared offline catalog behavior, independent of CLI rendering and MCP transport."""

from __future__ import annotations

import sys

import pytest

from halocli import schema
from halocli.catalog import resource_catalog, search_catalog


def test_every_catalog_identifier_finds_its_resource_with_one_slot() -> None:
    """A copied name, alias or endpoint must survive the smallest result budget."""
    for entry in resource_catalog():
        for identifier in (entry["name"], *entry["aliases"], entry["endpoint"]):
            (hit,) = search_catalog(f"  {identifier.swapcase()}  ", 1)
            assert hit["name"] == entry["name"], identifier


def test_exact_priority_preserves_scores_and_only_applies_to_the_whole_query() -> None:
    """The mine operation belongs to timesheet-events, even though events is a command."""
    hits = search_catalog("events", 2)
    assert [(hit["name"], hit["score"]) for hit in hits] == [
        ("events", 130),
        ("timesheet-events", 140),
    ]
    (mine,) = search_catalog("events mine", 1)
    assert mine["name"] == "timesheet-events"
    assert "mine" in mine["matched_operations"]


def test_resource_catalog_distinguishes_collection_and_item_reads() -> None:
    """Expenses has a collection GET even though it has no item route."""
    expenses = next(entry for entry in resource_catalog() if entry["name"] == "expenses")
    assert expenses["capabilities"].startswith("list via GET")
    assert "GET" in expenses["verbs"]


def test_search_and_catalog_share_delete_requirements() -> None:
    entries = {entry["name"]: entry for entry in resource_catalog()}
    assert entries["actions"]["required_delete_params"] == ["ticket_id"]
    assert "required_delete_params" not in entries["tickets"]
    assert search_catalog("actions", 1) == [
        {**entries["actions"], "score": 170, "source": "registry"}
    ]


def test_summary_match_keeps_distinct_operations_on_the_same_route() -> None:
    reports = next(entry for entry in resource_catalog() if entry["name"] == "reports")
    assert "clone" in reports["capabilities"]
    assert "sql" not in reports["capabilities"]
    assert "writes only via raw" not in reports["capabilities"]
    assert reports["verbs"] == ["GET", "POST"]
    assert [
        (op["name"], op["write"])
        for op in reports["operations"]
        if (op["method"], op["path"]) == ("POST", "/Report")
    ] == [("sql", False), ("clone", True)]
    assert search_catalog("_testonly", 1) == [
        {**reports, "score": 10, "source": "registry", "matched_operations": ["sql"]}
    ]


def test_registry_first_then_only_remaining_openapi_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    limits = []
    operation = {"method": "GET", "path": "/Example", "score": 999}

    def search(query: str, limit: int) -> list[dict]:
        limits.append(limit)
        return [operation, operation]

    monkeypatch.setattr(schema, "search_operations", search)
    first = search_catalog("clones", 0)
    assert first[0]["matched_operations"] == ["clone"]
    assert limits == []
    assert search_catalog("clones", 2) == [*first, {**operation, "source": "openapi"}]
    assert limits == [1]
    assert "source" not in operation


@pytest.mark.parametrize(
    ("query", "matched"),
    [
        ("GetS3PresignedURL", ["presign-url"]),
        ("  PRESIGN\tS3Presigned  ", ["presign-url", "presign-complete"]),
    ],
)
def test_operation_name_and_path_matches_keep_both_result_shapes(
    query: str, matched: list[str]
) -> None:
    resource, operation = search_catalog(query, 2)
    assert resource["source"] == "registry"
    assert resource["endpoint"] == "/Attachment"
    assert resource["matched_operations"] == matched
    assert operation["source"] == "openapi"
    assert operation["path"] == "/Attachment/GetS3PresignedURL"
    assert operation["method"] == "POST"


def test_registry_works_without_the_schema_module(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "halocli.schema", None)
    assert search_catalog("   ") == []
    assert search_catalog("_testonly") == search_catalog("_testonly", 1)


def test_schema_failure_keeps_registry_hits_without_retry(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    limits = []

    def broken_search(query: str, limit: int = 20) -> list[dict]:
        limits.append(limit)
        raise TypeError("broken index")

    monkeypatch.setattr(schema, "search_operations", broken_search)
    assert search_catalog("_testonly", 2) == search_catalog("_testonly", 1)
    assert limits == [1]
    captured = capsys.readouterr()
    assert not captured.out
    assert "schema search failed: TypeError: broken index" in captured.err
