from __future__ import annotations

import json

import httpx
import pytest
from typer.testing import CliRunner

from halocli.cli import app


@pytest.fixture
def mock_api(monkeypatch):
    """Exercise the real CLI/client without profiles or tenant access."""
    real_client = httpx.AsyncClient

    def install(handler):
        calls = []

        def dispatch(request):
            if request.url.path == "/auth/token":
                return httpx.Response(200, json={"access_token": "test", "expires_in": 3600})
            calls.append(request)
            return handler(request)

        monkeypatch.setattr(
            "halocli.client.httpx.AsyncClient",
            lambda *args, **kwargs: real_client(transport=httpx.MockTransport(dispatch)),
        )
        monkeypatch.setenv("HALO_TENANT_URL", "https://halo.example.com")
        monkeypatch.setenv("HALO_CLIENT_ID", "test")
        monkeypatch.setenv("HALO_CLIENT_SECRET", "test")
        return calls

    return install


@pytest.mark.parametrize("shape", ["array", "missing", "null", "invalid"])
def test_list_without_total_walks_pages_and_reports_ceiling(mock_api, shape):
    def handler(request):
        page = int(request.url.params["page_no"])
        rows = [{"id": i} for i in range((page - 1) * 2 + 1, page * 2 + 1)]
        if shape == "array":
            return httpx.Response(200, json=rows)
        body = {"clients": rows}
        if shape != "missing":
            body["record_count"] = None if shape == "null" else "unknown"
        return httpx.Response(200, json=body)

    calls = mock_api(handler)
    result = CliRunner().invoke(
        app, ["clients", "list", "--page-size", "2", "--max-records", "3", "--no-labels"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert [row["id"] for row in payload["items"]] == [1, 2, 3]
    assert payload["truncated"] is True
    assert payload["total_available"] is None
    assert len(calls) == 2


def test_cursor_stall_without_total_reports_incomplete_json(mock_api):
    calls = mock_api(lambda request: httpx.Response(200, json={"feed": [{"id": 2}, {"id": 1}]}))
    result = CliRunner().invoke(
        app, ["feeds", "list", "--page-size", "2", "--max-pages", "4", "--no-labels"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload.get("truncated") is True
    assert payload["total_available"] is None
    assert [row["id"] for row in payload["items"]] == [2, 1]
    assert len(calls) == 2


@pytest.mark.parametrize("page_budget", [2, 3])
def test_cursor_counts_distinct_ids_before_applying_limits(mock_api, page_budget):
    # The second window overlaps the boundary and repeats a new ID with changed data.
    windows = {
        None: [{"id": 5}, {"id": 4}, {"id": 3}],
        "3": [{"id": 3}, {"id": 2, "note": "first"}, {"id": "2", "note": "repeat"}],
        "2": [{"id": 1}],
    }

    def handler(request):
        rows = windows[request.url.params.get("older_than_id")]
        return httpx.Response(200, json={"feed": rows, "record_count": 5})

    calls = mock_api(handler)
    limits = ["--page-size", "3", "--max-records", "5", "--max-pages", str(page_budget)]
    result = CliRunner().invoke(app, ["feeds", "list", "--no-labels", *limits])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    expected = [{"id": 5}, {"id": 4}, {"id": 3}, {"id": 2, "note": "first"}]
    if page_budget == 3:
        expected.append({"id": 1})
        assert "truncated" not in payload
        assert "total_available" not in payload
    else:
        assert payload["truncated"] is True
        assert payload["total_available"] == 5
    assert payload["items"] == expected
    assert payload["count"] == len(expected)
    assert [c.url.params.get("older_than_id") for c in calls] == [None, "3", "2"][:page_budget]


def test_feed_sync_stores_distinct_ids_at_the_default_limit(mock_api, tmp_path):
    from halocli.mirror import DEFAULT_SYNC_LIMIT, load_resource, state_for

    db = tmp_path / "mirror.db"
    ids = list(range(DEFAULT_SYNC_LIMIT, 0, -1))
    stream = [ids[0], *ids]  # one repeat in the first window pushes ID 1 into another

    def handler(request):
        params = request.url.params
        older = int(params.get("older_than_id", DEFAULT_SYNC_LIMIT + 1))
        rows = [{"id": i} for i in stream if i < older][: int(params["count"])]
        return httpx.Response(200, json={"feed": rows, "record_count": len(ids)})

    calls = mock_api(handler)
    result = CliRunner().invoke(app, ["sync", "-r", "feeds", "--no-labels", "--db", str(db)])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert summary["failed"] == 0
    assert summary["truncated"] == []
    assert sorted(row["id"] for row in load_resource(db, "feeds")) == sorted(ids)
    assert state_for(db, "feeds")["truncated"] == 0
    assert calls[-1].url.params["older_than_id"] == "2"


def test_cursor_explicit_count_sets_the_drain_threshold(mock_api):
    def handler(request):
        params = request.url.params
        older = int(params.get("older_than_id", 4))
        rows = [{"id": i} for i in (3, 2, 1) if i < older]
        return httpx.Response(200, json={"feed": rows[: int(params["count"])]})

    calls = mock_api(handler)
    result = CliRunner().invoke(
        app, ["feeds", "list", "--all", "--param", "count=2", "--no-labels"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert [row["id"] for row in payload["items"]] == [3, 2, 1]
    assert "truncated" not in payload
    assert [dict(c.url.params) for c in calls] == [
        {"count": "2"},
        {"count": "2", "older_than_id": "2"},
    ]


@pytest.mark.parametrize("limit", [["--max-records", "0"], ["--param", "count=-1"]])
def test_cursor_rejects_nonpositive_limits_before_fetching(mock_api, limit):
    calls = mock_api(lambda request: httpx.Response(200, json={"feed": [{"id": 1}]}))
    result = CliRunner().invoke(app, ["feeds", "list", "--no-labels", *limit])
    assert result.exit_code == 1
    assert "positive" in json.loads(result.stderr)["error"]
    assert not calls


def test_cursor_discarded_row_outweighs_a_falling_total(mock_api):
    windows = iter([([5, 4, 3], 5), ([2, 1], 4)])

    def handler(request):
        ids, total = next(windows)
        return httpx.Response(200, json={"feed": [{"id": i} for i in ids], "record_count": total})

    calls = mock_api(handler)
    result = CliRunner().invoke(
        app, ["feeds", "list", "--page-size", "3", "--max-records", "4", "--no-labels"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert [row["id"] for row in payload["items"]] == [5, 4, 3, 2]
    assert payload["truncated"] is True
    assert payload["total_available"] is None
    assert len(calls) == 2


@pytest.mark.parametrize("last_total, expected_total", [(4, 4), (1, None)])
def test_cursor_repeated_window_with_missing_ids_cannot_fill_the_limit(
    mock_api, last_total, expected_total
):
    rows = [{"id": 5}, {"note": "one"}, {"id": None, "note": "two"}]
    totals = iter([4, last_total])
    calls = mock_api(
        lambda request: httpx.Response(200, json={"feed": rows, "record_count": next(totals)})
    )
    result = CliRunner().invoke(
        app, ["feeds", "list", "--page-size", "3", "--max-records", "4", "--no-labels"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["items"] == rows
    assert payload["truncated"] is True
    assert payload["total_available"] == expected_total
    assert len(calls) == 2


def test_unknown_total_repeated_page_reports_incomplete_json(mock_api):
    calls = mock_api(lambda request: httpx.Response(200, json={"clients": [{"id": 1}, {"id": 2}]}))
    result = CliRunner().invoke(app, ["clients", "list", "--page-size", "2", "--no-labels"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["paging_ignored"] is True
    assert payload.get("truncated") is True
    assert payload["total_available"] is None
    assert [row["id"] for row in payload["items"]] == [1, 2]
    assert len(calls) == 2


@pytest.mark.parametrize("last_page", [[], [{"id": 3}]])
def test_unknown_total_exhaustion_is_complete(mock_api, last_page):
    def handler(request):
        rows = [{"id": 1}, {"id": 2}] if request.url.params["page_no"] == "1" else last_page
        return httpx.Response(200, json={"clients": rows})

    calls = mock_api(handler)
    result = CliRunner().invoke(
        app, ["clients", "list", "--page-size", "2", "--max-records", "10", "--no-labels"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["count"] == 2 + len(last_page)
    assert "truncated" not in payload
    assert "total_available" not in payload
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("windows", "expected_calls", "expected_ids", "truncated"),
    [
        ([[{"id": "a"}, {"id": "b"}]], 1, ["a", "b"], True),
        ([[{"id": 4}, {"id": 3}], [{"id": 6}, {"id": 5}]], 2, [4, 3, 6, 5], True),
        ([[{"id": 2}, {"id": 1}], []], 2, [2, 1], False),
        ([[{"id": "a"}]], 1, ["a"], False),
    ],
)
def test_cursor_unknown_total_safety_stops_and_drain(
    mock_api, windows, expected_calls, expected_ids, truncated
):
    responses = iter(windows)
    calls = mock_api(lambda request: httpx.Response(200, json={"feed": next(responses)}))
    result = CliRunner().invoke(
        app, ["feeds", "list", "--page-size", "2", "--max-pages", "4", "--no-labels"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert [row["id"] for row in payload["items"]] == expected_ids
    assert payload.get("truncated", False) is truncated
    assert len(calls) == expected_calls


@pytest.mark.parametrize(
    "item_id",
    ["part?active=false", "part#revision", "part/child", "part%2Fchild", ".", "..", "123", "a.b"],
)
def test_get_encodes_identifier_as_one_path_segment(mock_api, item_id):
    from urllib.parse import quote

    calls = mock_api(lambda request: httpx.Response(200, json={"id": item_id}))
    result = CliRunner().invoke(app, ["clients", "get", item_id, "--no-labels"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["id"] == item_id
    encoded = quote(item_id, safe="")
    if item_id in {".", ".."}:
        encoded = encoded.replace(".", "%2E")
    assert calls[0].url.raw_path == f"/api/Client/{encoded}".encode()
    assert not calls[0].url.query


@pytest.mark.parametrize(
    "total",
    [-1, 2.5, True, False, float("inf"), float("-inf"), float("nan"), "-1", "2.5", "inf", "nan"],
)
def test_invalid_numeric_totals_remain_unknown(total):
    from halocli.utils import parse_page_result

    page = parse_page_result({"clients": [{"id": 1}], "record_count": total})
    assert page.record_count is None


@pytest.mark.parametrize("total", [0, 2, "0", "2", " 2 ", "+2", 2.0])
def test_valid_nonnegative_totals_are_preserved(total):
    from halocli.utils import parse_page_result

    page = parse_page_result({"clients": [], "record_count": total})
    assert page.record_count == int(total)


@pytest.mark.parametrize("total", [-1, 2.5, True, False])
def test_invalid_total_does_not_claim_complete_cli_result(mock_api, total):
    def handler(request):
        start = (int(request.url.params["page_no"]) - 1) * 2
        return httpx.Response(
            200, json={"clients": [{"id": start + 1}, {"id": start + 2}], "record_count": total}
        )

    calls = mock_api(handler)
    result = CliRunner().invoke(
        app, ["clients", "list", "--page-size", "2", "--max-records", "3", "--no-labels"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["count"] == 3
    assert payload["truncated"] is True
    assert payload["total_available"] is None
    assert len(calls) == 2


@pytest.mark.parametrize("resource", ["clients", "feeds"])
@pytest.mark.parametrize(
    ("ids", "limit", "truncated"),
    [
        ([3, 2, 1], 3, False),
        ([3, 2, 1], 2, True),
        ([4, 3, 2, 1], 4, True),
        ([7, 6, 5, 4, 3, 2, 1], 7, False),
    ],
)
def test_unknown_total_ceiling_distinguishes_short_drained_page(
    mock_api, resource, ids, limit, truncated
):
    def handler(request):
        if resource == "clients":
            start = (int(request.url.params["page_no"]) - 1) * 4
            window = ids[start : start + 4]
        else:
            cursor = request.url.params.get("older_than_id")
            window = [i for i in ids if cursor is None or i < int(cursor)][:4]
        return httpx.Response(200, json={resource: [{"id": i} for i in window]})

    calls = mock_api(handler)
    result = CliRunner().invoke(
        app, [resource, "list", "--page-size", "4", "--max-records", str(limit), "--no-labels"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["count"] == limit
    assert payload.get("truncated", False) is truncated
    assert len(calls) == (limit + 3) // 4
