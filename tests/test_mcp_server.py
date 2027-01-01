from __future__ import annotations

import io
import json
from typing import Any

from halocli import mcp_server
from halocli.errors import HaloCLIError
from halocli.resources import RESOURCES


class FakeClient:
    """Stands in for HaloClient so tests never touch the network."""

    def __init__(self, response: Any = None, error: BaseException | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def raw(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> Any:
        self.calls.append({"method": method, "path": path, "params": params, "body": body})
        if self.error is not None:
            raise self.error
        return self.response


def run_server(*lines: str) -> list[dict[str, Any]]:
    stdin = io.StringIO("".join(f"{line}\n" for line in lines))
    stdout = io.StringIO()
    mcp_server.main(input_stream=stdin, output_stream=stdout)
    return [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]


def rpc(method: str, params: dict[str, Any] | None = None, *, msg_id: int = 1) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        message["params"] = params
    responses = run_server(json.dumps(message))
    assert len(responses) == 1, responses
    return responses[0]


def call_tool(name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    response = rpc("tools/call", {"name": name, "arguments": arguments})
    assert "result" in response, response
    result = response["result"]
    assert result["content"][0]["type"] == "text"
    return result, json.loads(result["content"][0]["text"])


def install_fake(monkeypatch: Any, fake: FakeClient) -> None:
    monkeypatch.setattr(mcp_server, "_client_for", lambda profile: fake)


# --------------------------------------------------------------------------------------
# initialize / notifications / tools/list
# --------------------------------------------------------------------------------------
def test_initialize_handshake_echoes_client_version() -> None:
    response = rpc(
        "initialize",
        {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1.0"},
        },
    )
    result = response["result"]
    assert response["jsonrpc"] == "2.0"
    assert result["protocolVersion"] == "2024-11-05"
    assert result["capabilities"] == {"tools": {}}
    assert result["serverInfo"]["name"] == "halocli"
    assert result["serverInfo"]["version"]


def test_initialize_defaults_to_latest_protocol_version() -> None:
    response = rpc("initialize", {})
    assert response["result"]["protocolVersion"] == mcp_server.LATEST_PROTOCOL_VERSION


def test_initialize_empty_protocol_version_returns_latest() -> None:
    response = rpc("initialize", {"protocolVersion": ""})
    assert response["result"]["protocolVersion"] == mcp_server.LATEST_PROTOCOL_VERSION


def test_initialize_unsupported_protocol_version_negotiates_to_latest() -> None:
    response = rpc(
        "initialize",
        {
            "protocolVersion": "1999-01-01",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1.0"},
        },
    )
    result = response["result"]
    assert result["protocolVersion"] == mcp_server.LATEST_PROTOCOL_VERSION
    assert result["protocolVersion"] != "1999-01-01"
    # Every other initialize field stays unchanged.
    assert result["capabilities"] == {"tools": {}}
    assert result["serverInfo"]["name"] == "halocli"


def test_latest_protocol_version_is_supported() -> None:
    assert mcp_server.LATEST_PROTOCOL_VERSION in mcp_server.SUPPORTED_PROTOCOL_VERSIONS
    assert "2024-11-05" in mcp_server.SUPPORTED_PROTOCOL_VERSIONS
    assert "2025-03-26" in mcp_server.SUPPORTED_PROTOCOL_VERSIONS


def test_initialized_notification_produces_no_response() -> None:
    responses = run_server(
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
    )
    # Only the initialize request (id 1) and the ping request get responses.
    assert len(responses) == 2
    assert responses[0]["id"] == 1
    assert responses[1]["result"] == {}


def test_tools_list_returns_exactly_five_tools() -> None:
    result = rpc("tools/list")["result"]
    tools = result["tools"]
    assert {tool["name"] for tool in tools} == {
        "halo_search",
        "halo_execute",
        "halo_batch",
        "halo_sql",
        "halo_resources",
    }
    for tool in tools:
        assert tool["description"].strip(), tool["name"]
        assert tool["inputSchema"]["type"] == "object"
    execute = next(tool for tool in tools if tool["name"] == "halo_execute")
    assert execute["inputSchema"]["properties"]["method"]["enum"] == list(
        mcp_server.ALLOWED_METHODS
    )
    assert set(execute["inputSchema"]["required"]) == {"method", "path"}


def test_tools_advertise_read_only_annotations_for_discovery() -> None:
    """Hosts gate writes on readOnlyHint (e.g. Codex's `writes` approval mode).

    Discovery tools must be marked read-only or every halo_search call prompts
    alongside genuine Halo writes.
    """
    tools = {tool["name"]: tool for tool in rpc("tools/list")["result"]["tools"]}

    for name in ("halo_search", "halo_resources"):
        annotations = tools[name]["annotations"]
        assert annotations["readOnlyHint"] is True, name
        assert annotations["destructiveHint"] is False, name
        assert annotations["openWorldHint"] is False, name

    execute = tools["halo_execute"]["annotations"]
    assert execute["readOnlyHint"] is False
    assert execute["destructiveHint"] is True  # DELETE with apply:true can destroy data
    assert execute["openWorldHint"] is True  # results come from the live Halo tenant


# --------------------------------------------------------------------------------------
# halo_search / halo_resources
# --------------------------------------------------------------------------------------
def test_halo_search_finds_tickets() -> None:
    result, payload = call_tool("halo_search", {"query": "tickets"})
    assert "isError" not in result
    assert payload["ok"] is True
    assert payload["results"], payload
    top = payload["results"][0]
    assert top["name"] == "tickets"
    assert top["endpoint"] == "/Tickets"
    assert top["source"] == "registry"
    assert top["capabilities"]
    assert "GET" in top["verbs"]


def test_halo_search_clamps_limit() -> None:
    _, payload = call_tool("halo_search", {"query": "e", "limit": 500})
    assert payload["count"] == mcp_server.MAX_SEARCH_LIMIT
    _, payload = call_tool("halo_search", {"query": "e", "limit": " 0 "})
    assert payload["count"] == 1


def test_halo_search_rejects_boolean_limit() -> None:
    result, payload = call_tool("halo_search", {"query": "tickets", "limit": True})
    assert result["isError"] is True
    assert payload["category"] == "validation"
    assert payload["error"] == "'limit' must be an integer between 1 and 50"


def test_halo_search_requires_query() -> None:
    result, payload = call_tool("halo_search", {})
    assert result["isError"] is True
    assert payload["ok"] is False
    assert payload["category"] == "validation"


def test_halo_resources_dumps_full_catalog() -> None:
    _, payload = call_tool("halo_resources", {})
    assert payload["ok"] is True
    assert payload["count"] == len(RESOURCES)
    assert payload["count"] >= 32
    by_name = {entry["name"]: entry for entry in payload["resources"]}
    assert by_name["tickets"]["endpoint"] == "/Tickets"
    assert by_name["tickets"]["table_fields"]
    assert "GET" in by_name["tickets"]["verbs"]
    assert by_name["quotations"]["aliases"] == ["quotation", "quotes", "quote"]


def test_halo_resources_dumps_all_190_resources_with_operations() -> None:
    """halo_resources lists the whole registry with per-resource operations."""
    _, payload = call_tool("halo_resources", {})
    assert payload["count"] == 190
    by_name = {entry["name"]: entry for entry in payload["resources"]}

    pdf_ops = [op for op in by_name["invoices"]["operations"] if op["name"] == "pdf"]
    assert pdf_ops == [
        {"name": "pdf", "method": "POST", "path": "/Invoice/PDF/{id}", "write": True}
    ]
    assert len(by_name["invoices"]["operations"]) == 5
    assert len(by_name["tickets"]["operations"]) == 7
    assert len(by_name["attachments"]["operations"]) == 10
    # Resources without declared operations keep an empty list, never a missing key.
    assert by_name["clients"]["operations"] == []
    # The catalog dump has no query, so it never carries matched_operations.
    assert all("matched_operations" not in entry for entry in payload["resources"])


def test_halo_resources_operation_entries_have_exact_shape() -> None:
    _, payload = call_tool("halo_resources", {})
    expected_keys = {"name", "method", "path", "write"}
    entries = []
    for entry in payload["resources"]:
        for op in entry["operations"]:
            entries.append(op)
    assert entries, "expected declared operations in the catalog"
    for op in entries:
        assert set(op) == expected_keys, op
        assert isinstance(op["write"], bool), op


def test_halo_search_surfaces_operations_via_matched_terms() -> None:
    """Query terms surface their owning resource: ops when no name matches, names when they do."""
    _, clone_payload = call_tool("halo_search", {"query": "clone"})
    clone_top = clone_payload["results"][0]
    assert clone_top["name"] == "reports"
    assert "clone" in clone_top["matched_operations"]

    # Resource-name matches outrank operation matches: `pdf` now answers with
    # the pdf-templates resource promoted in phase-2 batch 2 (documented
    # ranking, previously pinned to invoices' pdf operation).
    _, pdf_payload = call_tool("halo_search", {"query": "pdf"})
    assert pdf_payload["results"][0]["name"] == "pdf-templates"

    _, void_payload = call_tool("halo_search", {"query": "void"})
    void_top = void_payload["results"][0]
    assert void_top["name"] == "invoices"
    assert "void" in void_top["matched_operations"]

    _, zapier_payload = call_tool("halo_search", {"query": "zapier"})
    zapier_top = zapier_payload["results"][0]
    assert zapier_top["name"] == "tickets"
    assert "zapier" in zapier_top["matched_operations"]
    # Operation match keys describe ops, not the whole entry shape.
    assert set(zapier_top["operations"][0]) == {"name", "method", "path", "write"}


def test_halo_search_omits_matched_operations_for_resource_level_matches() -> None:
    # Queries with no operation-term hits keep the old entry shape (no new key).
    # The fixture must be a resource without declared operations: `quotations`
    # used to serve here, but its new lines/approval/view summaries contain
    # "quotation" and now legitimately match via the summary-stem path.
    _, payload = call_tool("halo_search", {"query": "suppliers"})
    top = payload["results"][0]
    assert top["name"] == "suppliers"
    assert "matched_operations" not in top

    # The flip side, pinned: when op summaries do match, the key appears.
    _, payload = call_tool("halo_search", {"query": "quotations"})
    top = payload["results"][0]
    assert top["name"] == "quotations"
    assert set(top["matched_operations"]) == {"lines", "approval", "view"}


# --------------------------------------------------------------------------------------
# halo_execute: guardrails, execution, truncation, errors
# --------------------------------------------------------------------------------------
def test_execute_get_uses_client_and_returns_ok(monkeypatch: Any) -> None:
    fake = FakeClient(response={"items": [{"id": 7}]})
    install_fake(monkeypatch, fake)
    result, payload = call_tool(
        "halo_execute",
        {"method": "get", "path": "/Tickets", "params": {"take": "5"}},
    )
    assert "isError" not in result
    assert payload["ok"] is True
    assert payload["method"] == "GET"
    assert payload["path"] == "/Tickets"
    assert payload["data"] == {"items": [{"id": 7}]}
    assert fake.calls == [
        {"method": "GET", "path": "/Tickets", "params": {"take": "5"}, "body": None}
    ]


def test_execute_post_without_apply_refuses_without_client_call(monkeypatch: Any) -> None:
    fake = FakeClient(response={"id": 1})
    install_fake(monkeypatch, fake)
    result, payload = call_tool(
        "halo_execute",
        {"method": "POST", "path": "/Tickets", "body": {"summary": "nope"}},
    )
    assert result["isError"] is True
    assert payload["ok"] is False
    assert payload["refused"] is True
    assert payload["category"] == "guardrail"
    assert "apply: true" in payload["hint"]
    assert fake.calls == []


def test_read_only_report_command_does_not_authorize_a_raw_post(monkeypatch: Any) -> None:
    fake = FakeClient()
    install_fake(monkeypatch, fake)
    _, search = call_tool("halo_search", {"query": "_testonly", "limit": 1})
    report = search["results"][0]
    sql = next(op for op in report["operations"] if op["name"] == "sql")
    assert sql["write"] is False
    result, payload = call_tool("halo_execute", {"method": sql["method"], "path": sql["path"]})
    assert result["isError"] is True
    assert payload["refused"] is True
    assert fake.calls == []


def test_execute_post_with_apply_calls_client(monkeypatch: Any) -> None:
    fake = FakeClient(response={"id": 42})
    install_fake(monkeypatch, fake)
    result, payload = call_tool(
        "halo_execute",
        {
            "method": "POST",
            "path": "/Tickets",
            "body": {"summary": "hi"},
            "apply": True,
        },
    )
    assert "isError" not in result
    assert payload["ok"] is True
    assert payload["data"] == {"id": 42}
    assert len(fake.calls) == 1
    assert fake.calls[0]["method"] == "POST"
    assert fake.calls[0]["body"] == {"summary": "hi"}


def test_execute_rejects_disallowed_method(monkeypatch: Any) -> None:
    fake = FakeClient(response={})
    install_fake(monkeypatch, fake)
    result, payload = call_tool("halo_execute", {"method": "TRACE", "path": "/Tickets"})
    assert result["isError"] is True
    assert payload["category"] == "validation"
    assert fake.calls == []


def test_execute_truncates_oversized_payload(monkeypatch: Any) -> None:
    fake = FakeClient(response={"items": ["x" * 60_000]})
    install_fake(monkeypatch, fake)
    _, payload = call_tool("halo_execute", {"method": "GET", "path": "/Tickets"})
    assert payload["truncated"] is True
    assert payload["total_chars"] > mcp_server.MAX_RESPONSE_CHARS
    assert len(payload["preview"]) == mcp_server.MAX_RESPONSE_CHARS
    assert payload["preview"].startswith('{"ok"')


def test_execute_wraps_halo_errors_as_payload(monkeypatch: Any) -> None:
    error = HaloCLIError(
        "HaloPSA not_found error (404) on /api/Tickets/9",
        category="not_found",
        status_code=404,
    )
    fake = FakeClient(error=error)
    install_fake(monkeypatch, fake)
    result, payload = call_tool("halo_execute", {"method": "GET", "path": "/Tickets/9"})
    assert result["isError"] is True
    assert payload["ok"] is False
    assert payload["category"] == "not_found"
    assert payload["status_code"] == 404
    assert "404" in payload["error"]


def test_execute_wraps_unexpected_client_errors(monkeypatch: Any) -> None:
    fake = FakeClient(error=RuntimeError("boom"))
    install_fake(monkeypatch, fake)
    result, payload = call_tool("halo_execute", {"method": "GET", "path": "/Tickets"})
    assert result["isError"] is True
    assert payload["ok"] is False
    assert payload["category"] == "unknown"
    assert "boom" in payload["error"]


def test_tool_crash_is_reported_not_fatal(monkeypatch: Any) -> None:
    async def boom(args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        raise RuntimeError("handler exploded")

    monkeypatch.setitem(mcp_server._TOOL_HANDLERS, "halo_search", boom)
    result, payload = call_tool("halo_search", {"query": "tickets"})
    assert result["isError"] is True
    assert payload["ok"] is False
    assert "handler exploded" in payload["error"]


# --------------------------------------------------------------------------------------
# JSON-RPC protocol errors / robustness
# --------------------------------------------------------------------------------------
def test_unknown_method_returns_method_not_found() -> None:
    response = rpc("does/not/exist")
    assert response["error"]["code"] == -32601


def test_unknown_tool_returns_invalid_params() -> None:
    response = rpc("tools/call", {"name": "halo_nope", "arguments": {}})
    assert response["error"]["code"] == -32602


def test_malformed_json_line_does_not_kill_server() -> None:
    responses = run_server(
        "{this is not json",
        json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}),
        json.dumps({"jsonrpc": "2.0", "id": 10, "method": "tools/list"}),
    )
    assert len(responses) == 3
    assert responses[0]["error"]["code"] == -32700
    assert responses[0]["id"] is None
    assert responses[1]["result"] == {}
    assert len(responses[2]["result"]["tools"]) == 5


def test_blank_lines_are_ignored() -> None:
    responses = run_server(
        "",
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
    )
    assert len(responses) == 1
    assert responses[0]["result"] == {}


# --------------------------------------------------------------------------------------
# halo_batch / halo_sql / serve defaults
# --------------------------------------------------------------------------------------
class EchoClient(FakeClient):
    """Returns a per-path payload so batch ordering is observable."""

    async def raw(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> Any:
        self.calls.append({"method": method, "path": path, "params": params, "body": body})
        if self.error is not None:
            raise self.error
        return {"path": path, "params": params}


def test_batch_runs_gets_in_input_order(monkeypatch: Any) -> None:
    fake = EchoClient()
    install_fake(monkeypatch, fake)
    _, payload = call_tool(
        "halo_batch",
        {
            "calls": [
                {"path": "/Tickets/1"},
                {"path": "/Tickets/2", "params": {"take": "2"}},
                {"path": "/Tickets/3"},
            ],
            "concurrency": 1,
        },
    )
    assert payload["ok"] is True
    assert payload["count"] == 3
    assert payload["errors"] == 0
    assert [entry["index"] for entry in payload["results"]] == [0, 1, 2]
    assert [entry["path"] for entry in payload["results"]] == [
        "/Tickets/1",
        "/Tickets/2",
        "/Tickets/3",
    ]
    assert payload["results"][1]["data"]["params"] == {"take": "2"}
    assert [call["method"] for call in fake.calls] == ["GET", "GET", "GET"]


def test_batch_isolates_a_failing_call(monkeypatch: Any) -> None:
    fake = EchoClient(error=HaloCLIError("boom", category="server", status_code=500))
    install_fake(monkeypatch, fake)
    _, payload = call_tool(
        "halo_batch", {"calls": [{"path": "/Tickets/1"}, {"path": "/Tickets/2"}]}
    )
    assert payload["ok"] is False
    assert payload["errors"] == 2
    assert payload["results"][0]["ok"] is False
    assert payload["results"][0]["category"] == "server"


def test_batch_refuses_writes() -> None:
    _, payload = call_tool("halo_batch", {"calls": [{"method": "POST", "path": "/Tickets"}]})
    assert payload["ok"] is False
    assert payload["category"] == "validation"
    assert "read-only" in payload["error"]


def test_batch_enforces_call_ceiling() -> None:
    calls = [{"path": f"/Tickets/{index}"} for index in range(26)]
    _, payload = call_tool("halo_batch", {"calls": calls})
    assert payload["ok"] is False
    assert "ceiling" in payload["error"]


def test_batch_rejects_bad_params_index(monkeypatch: Any) -> None:
    install_fake(monkeypatch, EchoClient())
    _, payload = call_tool(
        "halo_batch", {"calls": [{"path": "/Tickets/1", "params": {"nested": {"a": 1}}}]}
    )
    assert payload["ok"] is False
    assert "calls[0]" in payload["error"]


def _mirror(tmp_path: Any) -> str:
    from halocli.mirror import connect, replace_rows

    path = tmp_path / "mirror.db"
    conn = connect(path)
    replace_rows(
        conn,
        "tickets",
        [
            {"id": 1, "status_name": "New", "priority_name": "High", "client_name": "A"},
            {"id": 2, "status_name": "New", "priority_name": "Low", "client_name": "B"},
            {"id": 3, "status_name": "Closed", "priority_name": "Low", "client_name": "C"},
        ],
    )
    conn.close()
    return str(path)


def test_sql_reads_the_local_mirror(tmp_path: Any) -> None:
    db = _mirror(tmp_path)
    _, payload = call_tool(
        "halo_sql",
        {"query": "SELECT status_name, COUNT(*) AS n FROM tickets GROUP BY 1 ORDER BY 1", "db": db},
    )
    assert payload["ok"] is True
    assert payload["columns"] == ["status_name", "n"]
    assert payload["row_count"] == 2
    assert payload["truncated"] is False
    assert {row["status_name"]: row["n"] for row in payload["items"]} == {"New": 2, "Closed": 1}


def test_sql_reports_truncation(tmp_path: Any) -> None:
    db = _mirror(tmp_path)
    _, payload = call_tool(
        "halo_sql", {"query": "SELECT id FROM tickets ORDER BY id", "limit": 2, "db": db}
    )
    assert payload["truncated"] is True
    assert payload["row_count"] == 2
    assert "hint" in payload


def test_sql_refuses_mutations(tmp_path: Any) -> None:
    db = _mirror(tmp_path)
    _, payload = call_tool("halo_sql", {"query": "DELETE FROM tickets", "db": db})
    assert payload["ok"] is False
    assert payload["category"] == "validation"


def test_sql_missing_mirror_points_at_sync(tmp_path: Any) -> None:
    _, payload = call_tool("halo_sql", {"query": "SELECT 1", "db": str(tmp_path / "absent.db")})
    assert payload["ok"] is False
    assert payload["category"] == "not_found"
    assert "halocli sync" in payload["hint"]


def test_serve_default_profile_reaches_halo_execute(monkeypatch: Any) -> None:
    seen: list[str] = []
    fake = FakeClient(response={"ok": True})
    monkeypatch.setattr(mcp_server, "_client_for", lambda profile: (seen.append(profile), fake)[1])
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "halo_execute", "arguments": {"method": "GET", "path": "/Tickets"}},
    }
    stdin = io.StringIO(json.dumps(message) + "\n")
    stdout = io.StringIO()
    mcp_server.main(input_stream=stdin, output_stream=stdout, default_profile="midtown")
    assert seen == ["midtown"]
    payload = json.loads(json.loads(stdout.getvalue())["result"]["content"][0]["text"])
    assert payload["ok"] is True


def test_serve_db_option_is_the_sql_default(monkeypatch: Any, tmp_path: Any) -> None:
    db = _mirror(tmp_path)
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "halo_sql", "arguments": {"query": "SELECT COUNT(*) AS n FROM tickets"}},
    }
    stdin = io.StringIO(json.dumps(message) + "\n")
    stdout = io.StringIO()
    mcp_server.main(input_stream=stdin, output_stream=stdout, db_path=db)
    payload = json.loads(json.loads(stdout.getvalue())["result"]["content"][0]["text"])
    assert payload["ok"] is True
    assert payload["db"] == db
    assert payload["items"] == [{"n": 3}]


def test_wire_output_is_ascii_safe_for_non_ascii_tenant_data(monkeypatch: Any) -> None:
    """A cp1252 console must not be able to crash the server mid-session."""
    fake = FakeClient(response={"summary": "Backup ok \u2728", "client_name": "Caf\u00e9 Dental"})
    install_fake(monkeypatch, fake)
    stdin = io.StringIO(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "halo_execute",
                    "arguments": {"method": "GET", "path": "/Tickets/1"},
                },
            }
        )
        + "\n"
    )
    stdout = io.StringIO()
    mcp_server.main(input_stream=stdin, output_stream=stdout)
    raw = stdout.getvalue()
    # Wire bytes stay ASCII, so any console encoding can write them.
    raw.encode("ascii")
    payload = json.loads(json.loads(raw)["result"]["content"][0]["text"])
    assert payload["data"]["summary"] == "Backup ok \u2728"
    assert payload["data"]["client_name"] == "Caf\u00e9 Dental"
